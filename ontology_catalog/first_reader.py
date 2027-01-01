"""Read one verified document in a fresh Python process."""

from dataclasses import dataclass
from errno import ENOMEM
from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import resource
import stat
import subprocess
import sys

MAX_MEMORY = 2 * 1024**3
MAX_SECONDS = 30
_MAX_REPLY = 16 * 1024**2
_NO_MEMORY = 73


def _limit_memory():
    # On macOS an address-space limit can stop the runtime itself at startup.
    if sys.platform == "linux":
        limits = resource.getrlimit(resource.RLIMIT_AS)
        cap = min([MAX_MEMORY] + [n for n in limits if n != resource.RLIM_INFINITY])
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))


@dataclass(frozen=True)
class _Source:
    contents: bytes

    def read_bytes(self):
        return self.contents


def _deny_network(event, args):
    if event in ("socket.__new__", "socket.getaddrinfo", "socket.gethostbyname",
                 "socket.gethostbyaddr", "socket.getnameinfo", "subprocess.Popen"):
        raise PermissionError("Operation unavailable to the header reader")


def _worker():
    _limit_memory()
    sys.addaudithook(_deny_network)
    filename, base, asked, digest, libraries = json.load(sys.stdin.buffer)
    with os.fdopen(os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Expected an ordinary file")
        raw = stream.read()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("The temporary copy changed")

    sys.path.extend([str(Path(__file__).resolve().parents[1]), *libraries])
    from ontology_catalog.header import HeaderError, read_header

    try:
        # Pass the very bytes we just checked. Never reopen the input by name.
        reply = {"header": read_header(_Source(raw), base, asked=asked)}
    except HeaderError as exc:
        reply = {"stop": exc.code, "facts": exc.facts}
    data = json.dumps(reply, allow_nan=False).encode()
    if len(data) > _MAX_REPLY:
        raise ValueError("Header result too large")
    sys.stdout.buffer.write(data)


def _libraries():
    # Use only the installed parser directories, including in isolated environments.
    folders = set()
    for package in ("rdflib", "pyparsing"):
        spec = find_spec(package)
        if spec and spec.origin:
            folders.add(str(Path(spec.origin).resolve().parents[1]))
    return sorted(folders)


def isolated_header(path: Path, base: str, *, asked: str, digest: str, seconds=MAX_SECONDS) -> dict:
    """Return a header or a fixed stop. A worker fault never becomes a parse finding."""
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file() or not 0 < seconds <= MAX_SECONDS:
        raise ValueError("Invalid header request")
    from .header import HeaderError
    from .reading import stop_facts

    request = [str(path.resolve()), base, asked, digest, _libraries()]
    facts = {}
    try:
        process = subprocess.run(
            [sys.executable, "-ISB", str(Path(__file__).resolve())],
            input=json.dumps(request).encode(), env={"TZ": "UTC"}, timeout=seconds,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
        )
    except subprocess.TimeoutExpired:
        code = "header-time"
    except OSError:
        raise ValueError("Header reader could not start") from None
    else:
        if process.returncode == _NO_MEMORY:
            code = "header-memory"
        elif process.returncode or not 0 < len(process.stdout) <= _MAX_REPLY:
            raise ValueError("Header reader did not finish")
        else:
            message = json.loads(process.stdout)
            if type(message) is not dict:
                raise ValueError("Invalid header reply")
            if message.keys() == {"header"} and type(message["header"]) is dict:
                return message["header"]
            if message.keys() != {"stop", "facts"} or type(message["stop"]) is not str:
                raise ValueError("Invalid header reply")
            code, facts = message["stop"], message["facts"]
            if not re.fullmatch("[a-z][a-z0-9-]{0,63}", code):
                raise ValueError("Invalid header stop")
            stop_facts(code, facts)
    raise HeaderError(code, **facts)


if __name__ == "__main__":
    try:
        _worker()
    except MemoryError:
        os._exit(_NO_MEMORY)
    except OSError as error:
        if error.errno == ENOMEM:
            os._exit(_NO_MEMORY)
        raise
