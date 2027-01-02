"""Run the structural reader with no external interfaces and a fixed classpath."""

from base64 import b64encode
from errno import ENETUNREACH, EHOSTUNREACH
from hashlib import file_digest
import os
from pathlib import Path
import resource
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from .checks import is_name
from .evidence import MAX_RESULT, READER, READER_SHA256, decode, load, packed, require
from .fetch import shown

SOURCE = Path(__file__).with_name("ReadAxioms.java")
# More than a report can hold: 100 files, with 60 examples each. The record has a limit of its own.
MAX_REPORT = 16 * MAX_RESULT
# javac needs a few seconds for the reader. On one hosted machine it did not end in 60, and that cost every listing its check.
# So a start that reaches its limit is given up for another one, which gets more time.
START_SECONDS = 60, 120, 240


class StepFault(Exception):
    """The axiom step failed through the catalog's own doing. The word of stops.STEP_FAULTS says how."""


def _processor_seconds():
    used = resource.getrusage(resource.RUSAGE_CHILDREN)
    return used.ru_utime + used.ru_stime


def check_isolation():
    # The hosted job first creates an empty Linux network namespace.
    require(sys.platform == "linux")
    require({name for _, name in socket.if_nameindex()} == {"lo"})
    with socket.socket() as probe:
        probe.settimeout(1)
        require(probe.connect_ex(("192.0.2.1", 443)) in (ENETUNREACH, EHOSTUNREACH))


def _check_jar(jar):
    require(jar.is_file() and not jar.is_symlink())
    with jar.open("rb") as source:
        require(file_digest(source, "sha256").hexdigest() == READER_SHA256)


def _field(value):
    return b64encode(value.encode()).decode("ascii")


def payload(directory, documents):
    lines = []
    for index, doc in enumerate(documents):
        if not doc["syntax"]:
            continue
        path = directory / str(index) / "document"
        require(path.is_file() and not path.is_symlink() and not path.parent.is_symlink())
        require(path.resolve().parent.parent == directory.resolve())
        require(not any(c in str(path.resolve()) for c in "\n\r\t"))
        require(doc["syntax"] in ("Turtle", "RDF/XML", "OWL/XML"))
        with path.open("rb") as stream:
            require(file_digest(stream, "sha256").hexdigest() == doc["sha256"])
        asked, answered = doc["asked"], doc["answered"]
        extra = path.parent / "origins.json"
        if extra.exists():
            asked, answered = load(extra, 32768)
            require(shown(asked) == doc["asked"] and shown(answered) == doc["answered"])
        lines.append("\t".join([str(path.resolve()), _field(asked), _field(answered),
                                 doc["syntax"], doc["sha256"], doc.get("encoding", "UTF-8")]))
    return ("\n".join(lines) + "\n").encode()


class StructuralReader:
    def __init__(self, jar):
        self.jar = jar.resolve()
        self.workspace = None
        self.starts = []

    def __enter__(self):
        check_isolation()
        _check_jar(self.jar)
        self.workspace = TemporaryDirectory()
        home = Path(self.workspace.name)
        self.environment = {"PATH": os.environ["PATH"], "HOME": str(home), "TZ": "UTC"}
        self.classpath = os.pathsep.join((str(home), str(self.jar)))
        try:
            self._compile(home)
        except BaseException:
            self.workspace.cleanup()
            raise
        return self

    def _compile(self, home):
        """Compile the reader. Note for the log how long each start took, and how much of a processor it got."""
        # Java's first compiler and its plain collector do for one small file, and take far less of the processor.
        # Without its performance file, no start waits for the disk under /tmp.
        command = ["javac", "-J-XX:TieredStopAtLevel=1", "-J-XX:+UseSerialGC", "-J-XX:-UsePerfData",
                   "-encoding", "UTF-8", "-proc:none", "-cp", str(self.jar), "-d", str(home), str(SOURCE.resolve())]
        for limit in START_SECONDS:
            began, used = monotonic(), _processor_seconds()
            try:
                subprocess.run(
                    command, cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, env=self.environment, check=True, timeout=limit,
                )
                return
            except subprocess.TimeoutExpired as error:
                last = error
            finally:
                self.starts.append({"seconds": round(monotonic() - began, 1),
                                    "processor_seconds": round(_processor_seconds() - used, 1)})
        last.reader_starts = self.starts
        raise last

    def __exit__(self, *args):
        self.workspace.cleanup()

    def __call__(self, directory, documents):
        try:
            check_isolation()
        except Exception:
            raise StepFault("not-isolated") from None
        try:
            files = payload(directory, documents)
        except Exception:
            raise StepFault("copy-lost") from None
        try:
            result = subprocess.run(
                ["java", "-Xmx1500m", "-XX:+ExitOnOutOfMemoryError", "-XX:-UsePerfData", "-Djava.awt.headless=true",
                 "-cp", self.classpath, "ReadAxioms"],
                input=files, cwd=self.workspace.name,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=self.environment,
                timeout=READER["timeout_seconds"], check=False,
            )
        except OSError:
            raise StepFault("not-started") from None
        if result.returncode == 3:
            raise MemoryError
        require(result.returncode == 0)
        if len(result.stdout) > MAX_REPORT:
            raise StepFault("report-too-large")
        report = decode(result.stdout)
        if report.get("code") == "axiom-input":
            raise StepFault("input-refused")
        # Its own word for a fault that it cannot name.
        require(report.get("code") != "axiom-reader")
        try:
            return self._checked(report)
        except Exception:
            raise StepFault("report-refused") from None

    def _checked(self, report):
        # This fails for half of a sign, which no record can hold.
        packed(report)
        for row in report["documents"]:
            # OWL API can make of an ill-formed reference a name that no record can hold, where the header reader makes
            # another one of it. It is left out here, and is no fault of the catalog. The two readers then disagree. Or
            # their rows are equal without it, and the reading says 'axiom-scope'.
            # The imports are those of every header in a file. Two of them can differ in their queries alone.
            row["imports"] = sorted({shown(name) for name in row["imports"] if is_name(shown(name))})
            for name in ("ontology_iri", "version_iri"):
                if row[name] is not None and not is_name(row[name]):
                    row[name] = None
        return report
