"""One compact event per check. The caller handles replay of listing decisions."""

import fcntl
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from .checks import _iri
from .evidence import decode, digest, packed, require, successful, utc, validate
from .stops import explain


def project(listed, last_successful, latest):
    """Compare the last successful files, even if a more recent attempt stopped."""
    if not listed:
        return None
    identity = listed["ontology_iri"]
    if latest and latest["ontology_iri"] != identity and (
        latest.get("syntax") or latest["ontology_iri"] or latest["outcome"] == "complete"
    ):
        return "identity-missing" if latest["ontology_iri"] is None else "identity"
    current = latest if latest and latest["outcome"] == "complete" else last_successful
    if not current:
        return None
    if current["ontology_iri"] != identity:
        return "identity-missing" if current["ontology_iri"] is None else "identity"

    def imports(documents):
        return sorted((d["asked"], d["sha256"]) for d in documents[1:])

    def addresses(documents):
        return sorted((d["asked"], d["answered"]) for d in documents)

    before, after = listed["documents"], current["documents"]
    if before[0]["sha256"] != after[0]["sha256"]:
        return "root"
    if imports(before) != imports(after):
        return "imports"
    # Another final address can change the base for a relative version IRI.
    if addresses(before) != addresses(after):
        return "address"
    return "root" if listed["version_iri"] != current["version_iri"] else "unchanged"


_FIELDS = {
    "ordinal", "previous_sha256", "event_sha256", "checked_at", "outcome", "code",
    "root_sha256", "fingerprint", "answered_sha256", "reading_sha256", "ontology_iri", "version_iri",
}
_DETAIL = {"reason", "received", "read", "status", "imported"}


def _reason(code, status, imported):
    if not code:
        return None
    if imported and code == "status-not-200":
        return f"The server answered HTTP {status} for an imported file."
    return explain(code, status=status, imported=imported)["cause"]


def progress(reading):
    """A transfer, a usable reading and a matching identity are separate facts."""
    if reading["outcome"] == "error":
        return None, False
    docs = reading["documents"]
    received = bool(docs and docs[0]["sha256"])
    return received, successful(reading, reading["ontology_iri"])


def _event(reading, ordinal, previous):
    docs = reading["documents"]
    root = docs[0] if docs else {}
    validate(reading, root.get("asked"))
    received, read = progress(reading)
    stop = reading["stop"]
    code = stop["code"] if stop else None
    source = next((d for d in docs if stop and d.get("stop") == stop), root)
    status = source.get("status")
    imported = bool(source.get("depth"))
    row = {
        "ordinal": ordinal,
        "previous_sha256": previous,
        "checked_at": reading["checked_at"],
        "outcome": reading["outcome"],
        "code": code, "status": status, "imported": imported,
        "received": received, "read": read, "reason": _reason(code, status, imported),
        "root_sha256": root.get("sha256"),
        "fingerprint": None if reading["stop"] else reading["fingerprint"],
        "answered_sha256": digest(sorted((d["asked"], d["answered"]) for d in docs)),
        "reading_sha256": digest(reading),
        "ontology_iri": reading["ontology_iri"],
        "version_iri": reading["version_iri"],
    }
    return dict(row, event_sha256=digest(row))


def matches(history_row, reading) -> bool:
    """The newest event must agree with the exact check, including its time."""
    expected = _event(reading, history_row["ordinal"], history_row["previous_sha256"])
    if history_row.keys() == _FIELDS:
        expected = {k: v for k, v in expected.items() if k not in _DETAIL and k != "event_sha256"}
        expected["event_sha256"] = digest(expected)
    return packed(history_row) == packed(expected)


def _verify(row, earlier):
    require(type(row) is dict and row.keys() in (_FIELDS, _FIELDS | _DETAIL))
    require(type(row["ordinal"]) is int and row["ordinal"] == len(earlier) + 1)
    require(row["previous_sha256"] == (earlier[-1]["event_sha256"] if earlier else None))
    require(type(row["checked_at"]) is str)
    stamp = utc(row["checked_at"])
    require(not earlier or earlier[-1]["checked_at"] <= stamp)
    for field in ("root_sha256", "fingerprint", "answered_sha256", "reading_sha256"):
        value = row[field]
        if field in ("root_sha256", "fingerprint") and value is None:
            continue
        require(type(value) is str and re.fullmatch("[0-9a-f]{64}", value))
    for field in ("ontology_iri", "version_iri"):
        if row[field] is not None:
            _iri(row[field])
    if row["outcome"] == "complete":
        require(row["code"] is None and row["fingerprint"] and row["root_sha256"])
    else:
        require(row["outcome"] in ("refused", "incomplete", "error"))
        require(row["fingerprint"] is None and type(row["code"]) is str)
        require((row["outcome"] == "error") == (row["code"] == "catalog-error"))
        try:
            explain(row["code"])
        except KeyError:
            raise ValueError("Unknown stop code") from None
    if "reason" in row:
        status = row["status"]
        require(status is None or (type(status) is int and 100 <= status <= 599))
        require(type(row["imported"]) is bool and type(row["read"]) is bool)
        require(row["received"] is (None if row["outcome"] == "error" else bool(row["root_sha256"])))
        require(not row["read"] or row["received"] and row["outcome"] in ("complete", "incomplete"))
        require(row["outcome"] != "complete" or row["read"])
        require(row["reason"] == _reason(row["code"], status, row["imported"]))
    require(row["event_sha256"] == digest({k: v for k, v in row.items() if k != "event_sha256"}))


def load_history(history_file: Path) -> list[dict]:
    """Check the chain from the first line. Authentication needs an outside witness."""
    require(not history_file.is_symlink() and not history_file.parent.is_symlink())
    if not history_file.exists():
        return []
    require(history_file.is_file())
    events = []
    with history_file.open("rb") as stream:
        for line in stream:
            row = decode(line)
            require(line == packed(row) + b"\n")
            _verify(row, events)
            events.append(row)
    require(events)
    return events


def append(history_file: Path, reading: dict) -> bool:
    """Atomically add one observation, including a repeat with the same result."""
    folder = history_file.parent
    folder.mkdir(parents=True, exist_ok=True)
    lock = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        events = load_history(history_file)
        row = _event(reading, len(events) + 1, events[-1]["event_sha256"] if events else None)
        _verify(row, events)
        temp = NamedTemporaryFile(dir=folder, delete=False)
        try:
            with temp:
                for event in events:
                    temp.write(packed(event) + b"\n")
                temp.write(packed(row) + b"\n")
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(temp.name, history_file)
        finally:
            Path(temp.name).unlink(missing_ok=True)
        return True
    finally:
        os.close(lock)
