"""Work area of the read-only job. It never writes catalog decisions."""

from contextlib import contextmanager, ExitStack, nullcontext
from datetime import datetime
import shutil
import subprocess
from time import monotonic, sleep

from . import evidence
from .disclosure import protect
from .axioms import StepFault, StructuralReader, check_isolation
from .evidence import digest, load, require
from .files import save
from .fetch import check_address
from .jobs import address_stop, binding, secondary
from .reading import Budget, collect, reading, utc_now
from .stops import explain, place

RUN_SECONDS = 100 * 60
# No record of a run is public before its end. Never let one server's pauses hold back all the others for long.
PAUSE_SECONDS = 10 * 60
# What a failed axiom step can add to both readings of a record. So the header's facts stay, however many they are.
RESERVE = 8 * 1024


def _stopped(code, rule=None):
    result = reading([], stop=explain(code, detail={"rule": rule}))
    if rule:
        result["address_rule"] = rule
    return result


def _collect(folder, address, transport, budget, forms=None):
    if code := address_stop(address):
        detail = check_address(address) if code == "address-not-accepted" else None
        return _stopped(code, detail["rule"] if detail else None)
    folder.mkdir(mode=0o700)
    return protect(collect(address, folder, transport, budget, forms))


def _transfer(folder, item, intake, transport, blocked):
    # A listing that was set aside has its folder already.
    folder.mkdir(mode=0o700, exist_ok=True)
    address = item["address"]
    alternate = None
    if item["stop"]:
        first = _stopped(item["stop"], item.get("rule"))
    else:
        # Every reading states the limits for a whole check, so each has a budget of its own.
        first = _collect(folder / "source", address, transport, Budget(blocked), forms=item.get("forms"))
        if intake and (iri := secondary(address, first)):
            alternate = _collect(folder / "alternate", iri, transport, Budget(blocked))
    return {"submitted": first, "alternate": alternate}


def _pause(item, blocked):
    """Return the seconds until the pauses on a listing's way end.

    A pause without a named end lasts for the whole run. Nothing is gained by asking later.
    """
    now = utc_now()
    ends = [end for host in item.get("hosts", ()) if (end := blocked.get(host)) and end > now]
    return max((int((datetime.fromisoformat(end) - datetime.fromisoformat(now)).total_seconds())
                for end in ends), default=0)


def _report(name, done, items, faults):
    report = {name: done, "not_checked": len(items) - done}
    if faults:
        report["faults"] = faults
    return report


def fetch(job, work, transport):
    """Leave a valid empty summary if this step is interrupted.

    A listing that a pause would hold back is set aside. It is asked when the pause has ended, or else at the end.
    """
    start = monotonic()
    work.mkdir(parents=True, mode=0o700)
    out = work / "out"
    items = job["items"]
    summary = {"plan": digest(job), "started": utc_now(), "binding": binding(job)}
    save(out / "summary.json", summary)
    save(work / "job.json", job)
    blocked = {k: v for k, v in job.get("wait", {}).items() if v > summary["started"]}
    count, faults, aside, set_aside, rest = 0, {}, [], 0, PAUSE_SECONDS

    def check(i, item):
        folder = work / str(i)
        try:
            header = _transfer(folder, item, job["kind"] == "intake", transport, blocked)
            require(_fits(header, RESERVE))
        except Exception as error:
            header = {"submitted": evidence.fault(), "alternate": None}
            faults[str(item["ref"])] = place(error)
        save(folder / "headers.json", header)

    while (left := RUN_SECONDS - (monotonic() - start)) > 0:
        ready = next((turn for turn in aside if not _pause(turn[1], blocked)), None)
        if ready:
            aside.remove(ready)
            check(*ready)
        elif count < len(items):
            i, item = count, items[count]
            count += 1
            if _pause(item, blocked):
                # This record stands if the run ends before the listing's turn. The reader stops at the first gap.
                save(work / str(i) / "headers.json", {"submitted": _stopped("run-limit"), "alternate": None})
                aside.append((i, item))
                set_aside += 1
            else:
                check(i, item)
        elif not aside:
            break
        elif (pause := _pause(aside[0][1], blocked)) <= min(rest, left):
            sleep(pause)
            rest -= pause
        else:
            check(*aside.pop(0))
    report = _report("started", count, items, faults)
    if set_aside:
        report.update(set_aside=set_aside, seconds_slept=PAUSE_SECONDS - rest)
    return report


def _fits(result, reserve=0):
    return len(evidence.packed(result)) + 1 + reserve <= evidence.MAX_RESULT


class _Part:
    """One address of a submission or a listing. What its header reader found stays, whatever then fails."""

    def __init__(self, folder, headers, reader):
        self.headers, self.report, self.failure, self.faults = headers, None, None, []
        self.read = bool(headers) and any(doc["syntax"] for doc in headers["documents"])
        if self.read:
            try:
                self.report = reader(folder, headers["documents"])
            except subprocess.TimeoutExpired:
                self.failure = "axiom-time", None
            except MemoryError:
                self.failure = "axiom-memory", None
            except Exception as error:
                self.fail(error, error.args[0] if isinstance(error, StepFault) else None)
            self.checked_at = utc_now()

    def fail(self, error, fault):
        self.faults.append(place(error))
        self.report, self.failure = None, ("axiom-reader-stop", fault)

    def _dated(self, result):
        result.pop("withheld_values", None)
        return protect(dict(result, checked_at=self.checked_at))

    def reading(self):
        if not self.read:
            return self.headers
        if self.report is not None:
            try:
                return self._dated(evidence.combine(self.headers, self.report))
            except Exception as error:
                self.fail(error, "report-refused")
        return self._dated(evidence.step_failed(self.headers, *self.failure))

    def shorten(self, examples):
        """Give up the examples of the report, or all of it."""
        if examples:
            self.report = evidence.without_examples(self.report)
        else:
            self.report, self.failure = None, ("axiom-reader-stop", "record-too-large")


def _readings(ref, parts):
    """Both readings as one record. If it is too large, examples go first, and only then a report."""
    while True:
        result = {"ref": ref} | {name: part.reading() for name, part in parts.items()}
        if _fits(result):
            return result
        reports = {name: result[name]["owl"] for name, part in parts.items() if part.report is not None}
        wordy = [name for name, report in reports.items() if evidence.has_examples(report)]
        # The larger one is shortened first. Then the other one can perhaps stay as it is.
        longest = max(wordy or reports, key=lambda name: len(evidence.packed(reports[name])))
        parts[longest].shorten(bool(wordy))


@contextmanager
def _prepared(robot):
    """The axiom reader. Where it cannot be prepared, each file is told so, and the run still fails at its end."""
    fault, failure = "not-isolated", None
    with ExitStack() as stack:
        try:
            check_isolation()
            fault = "not-started"
            reader = stack.enter_context(StructuralReader(robot))
        except Exception as error:
            failure = error

            def reader(folder, documents):
                raise StepFault(fault)
        yield reader
    if failure:
        raise failure


def read(work, robot, *, fixture_reader=None):
    """The injected reader exists only for offline tests. No CLI flag selects it."""
    job = load(work / "job.json", evidence.MAX_PLAN)
    out = work / "out"
    summary = load(out / "summary.json")
    require(summary["plan"] == digest(job) and summary["binding"] == binding(job))
    items = job["items"]
    completed, faults, starts = 0, {}, []
    if items:
        with nullcontext(fixture_reader) if fixture_reader else _prepared(robot) as reader:
            starts = getattr(reader, "starts", starts)
            for i, item in enumerate(items):
                folder, parts, places = work / str(i), {}, []
                if not (folder / "headers.json").exists():
                    break
                try:
                    headers = load(folder / "headers.json")
                    for name, files in (("submitted", "source"), ("alternate", "alternate")):
                        parts[name] = _Part(folder / files, headers[name], reader)
                    result = _readings(item["ref"], parts)
                except Exception as error:
                    result = {"ref": item["ref"], "submitted": evidence.fault(), "alternate": None}
                    places.append(place(error))
                finally:
                    # Paths are ordinal numbers in this job's temporary directory.
                    for name in ("source", "alternate"):
                        path = folder / name
                        if path.is_dir() and not path.is_symlink():
                            shutil.rmtree(path)
                save(out / f"result-{i}.json", result)
                if places := places or [found for part in parts.values() for found in part.faults]:
                    faults[str(item["ref"])] = places[0]
                completed += 1
    save(out / "summary.json", summary)
    return _report("checked", completed, items, faults) | ({"reader_starts": starts} if starts else {})
