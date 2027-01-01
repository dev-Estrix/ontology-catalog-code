"""Work area of the read-only job. It never writes catalog decisions."""

from contextlib import nullcontext
import shutil
import subprocess
from time import monotonic

from . import evidence
from .axioms import StructuralReader, check_isolation
from .evidence import digest, load, require
from .files import save
from .jobs import address_stop, secondary
from .reading import Budget, collect, reading, utc_now
from .stops import explain

RUN_SECONDS = 100 * 60


def _stopped(code):
    return reading([], stop=explain(code))


def _collect(folder, address, transport, budget):
    if code := address_stop(address):
        return _stopped(code)
    folder.mkdir(mode=0o700)
    return collect(address, folder, transport, budget)


def _transfer(folder, item, intake, transport, blocked):
    folder.mkdir(mode=0o700)
    address = item["address"]
    budget = Budget(blocked)
    alternate = None
    if item["stop"]:
        first = _stopped(item["stop"])
    else:
        first = _collect(folder / "source", address, transport, budget)
        if intake and (iri := secondary(address, first)):
            alternate = _collect(folder / "alternate", iri, transport, budget)
    return {"submitted": first, "alternate": alternate}


def fetch(job, work, transport):
    """Leave a valid empty summary if this step is interrupted."""
    start = monotonic()
    work.mkdir(parents=True, mode=0o700)
    out = work / "out"
    items = job["items"]
    summary = {"plan": digest(job), "kind": job["kind"], "started": utc_now(),
               "open_limit": bool(items and items[0]["stop"] == "open-limit")}
    save(out / "summary.json", summary)
    save(work / "job.json", job)
    blocked = {k: v for k, v in job.get("wait", {}).items() if v > summary["started"]}
    count = 0
    for i, item in enumerate(items):
        if monotonic() - start >= RUN_SECONDS:
            break
        folder = work / str(i)
        try:
            header = _transfer(folder, item, job["kind"] == "intake", transport, blocked)
        except Exception:
            header = {"submitted": evidence.fault(), "alternate": None}
        save(folder / "headers.json", header)
        count += 1
    return {"started": count, "not_checked": len(items) - count}


def _read(folder, headers, reader):
    if headers is None or not headers["documents"]:
        return headers
    docs = [doc for doc in headers["documents"] if doc["syntax"]]
    if not docs:
        return headers
    try:
        result = evidence.combine(headers, reader(folder, headers["documents"]))
    except subprocess.TimeoutExpired:
        result = evidence.reader_limit(headers, "axiom-time")
    except MemoryError:
        result = evidence.reader_limit(headers, "axiom-memory")
    return dict(result, checked_at=utc_now())


def read(work, robot, *, fixture_reader=None):
    """The injected reader exists only for offline tests. No CLI flag selects it."""
    job = load(work / "job.json")
    out = work / "out"
    summary = load(out / "summary.json")
    require(summary["plan"] == digest(job))
    items = job["items"]
    completed = 0
    if items:
        if fixture_reader is None:
            check_isolation()
        context = nullcontext(fixture_reader) if fixture_reader else StructuralReader(robot)
        with context as reader:
            for i, item in enumerate(items):
                folder = work / str(i)
                if not (folder / "headers.json").exists():
                    break
                headers = load(folder / "headers.json", 2 * evidence.MAX_RESULT)
                try:
                    first = _read(folder / "source", headers["submitted"], reader)
                    alternate = _read(folder / "alternate", headers["alternate"], reader)
                except Exception:
                    first, alternate = evidence.fault(), None
                finally:
                    # Paths are ordinal numbers in this job's temporary directory.
                    for name in ("source", "alternate"):
                        path = folder / name
                        if path.is_dir() and not path.is_symlink():
                            shutil.rmtree(path)
                save(out / f"result-{i}.json", {"ref": item["ref"], "submitted": first, "alternate": alternate})
                completed += 1
    save(out / "summary.json", summary)
    return {"checked": completed, "not_checked": len(items) - completed}
