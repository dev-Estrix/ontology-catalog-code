"""One compact event per check. The caller handles replay of listing decisions."""

import fcntl
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from .evidence import decode, digest, packed, require, same_ontology, successful, utc, validate
from .stops import explain


def project(listed, last_successful, latest):
    """Compare the last successful files, even if a more recent attempt stopped."""
    if not listed:
        return None
    identity = listed["ontology_iri"]
    if latest and not same_ontology(latest["ontology_iri"], identity) and (
        latest.get("syntax") or latest["ontology_iri"] or latest["outcome"] == "complete"
    ):
        return "identity-missing" if latest["ontology_iri"] is None else "identity"
    current = latest if latest and latest["outcome"] == "complete" else last_successful
    if not current:
        return None
    if not same_ontology(current["ontology_iri"], identity):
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


# Lines are never rewritten. A later version may add fields but must not
# remove a field or require a new one of older lines. Programs before
# 'imports' refuse a line that holds it, and then every run stops. If the
# program is ever set back that far, this file has to stay.
_FIELDS = {
    "ordinal", "previous_sha256", "event_sha256", "checked_at", "outcome", "code", "status", "imported",
    "received", "read", "root_sha256", "fingerprint", "answered_sha256", "reading_sha256", "ontology_iri", "version_iri",
}

_IMPORT_FIELDS = {"asked", "version_iri", "sha256", "header_read", "query_omitted"}
# As many as one check can have beside its main file. It may rise and never fall.
MOST_IMPORTS = 99
# A longer list stays out of its line, so that a file with an import that
# changes at every check cannot fill the data branch. 99 usual imports need half.
MOST_IMPORT_BYTES = 64 * 1024


def reason(row):
    """Say why a check stopped. A line keeps the code and no sentence, so that a sentence can be corrected later.

    Nor does it keep the detail of a stop, so it cannot say on which side a broken connection broke.
    """
    try:
        words = explain(row["code"], status=row["status"], imported=row["imported"])
    except KeyError:
        # No stop, or a code that the program has retired since.
        return None
    cause = words["cause"].removesuffix(" The problem could be on either side.")
    return f"{words['where']} {cause}" if row["code"] == "status-not-200" else cause


def progress(reading):
    """A transfer, a usable reading and a matching identity are separate facts."""
    if reading["outcome"] == "error":
        return None, False
    docs = reading["documents"]
    received = bool(docs and docs[0]["sha256"])
    return received, successful(reading, reading["ontology_iri"])


def _main_facts(reading):
    docs = reading["documents"]
    return {
        "checked_at": reading["checked_at"],
        "outcome": reading["outcome"],
        "code": reading["stop"]["code"] if reading["stop"] else None,
        "root_sha256": docs[0].get("sha256") if docs else None,
        "reading_sha256": digest(reading),
        "ontology_iri": reading["ontology_iri"],
        "version_iri": reading["version_iri"],
    }


def _event(reading, earlier, recorded_at):
    docs = reading["documents"]
    root = docs[0] if docs else {}
    received, read = progress(reading)
    stop = reading["stop"]
    source = next((d for d in docs if stop and d.get("stop") == stop), root)
    status = source.get("status")
    imported = bool(source.get("depth"))
    imports = [
        {"asked": doc["asked"], "version_iri": doc["version_iri"], "sha256": doc["sha256"],
         "header_read": bool(doc["syntax"]), "query_omitted": doc["query_omitted"]}
        for doc in docs[1:]
    ]
    # Imports seldom change from one day to the next. Name the newest line that
    # holds the same list, so that the history does not repeat it every day.
    same = next((e["ordinal"] for e in reversed(earlier) if imports and e.get("imports") == imports), None)
    if same:
        kept = {"imports_as_in": same}
    else:
        kept = {"imports": imports} if len(packed(imports)) <= MOST_IMPORT_BYTES else {}
    row = {
        "ordinal": len(earlier) + 1,
        "previous_sha256": earlier[-1]["event_sha256"] if earlier else None,
        **_main_facts(reading),
        **({"recorded_at": recorded_at} if recorded_at else {}),
        "status": status, "imported": imported,
        "received": received, "read": read,
        **kept,
        "fingerprint": None if reading["stop"] else reading["fingerprint"],
        "answered_sha256": digest(sorted((d["asked"], d["answered"]) for d in docs)),
    }
    return dict(row, event_sha256=digest(row))


def matches(history_row, reading) -> bool:
    """The newest line must name the exact check and copy its main facts."""
    # The reading digest covers the import facts. Their summary may evolve.
    return all(history_row[field] == value for field, value in _main_facts(reading).items())


def _verify_imports(row):
    # The bounds on saved imports and identifier lengths may rise but must
    # never fall. Earlier lines must survive tighter rules for new checks.
    imports = row["imports"]
    require(type(imports) is list and len(imports) <= MOST_IMPORTS)
    require(not imports or row["root_sha256"])
    require(not row["imported"] or imports)
    seen = set()
    for item in imports:
        require(type(item) is dict and item.keys() >= _IMPORT_FIELDS)
        asked = item["asked"]
        require(type(asked) is str and 0 < len(asked) <= 2000 and asked not in seen)
        require("?" not in asked and "#" not in asked and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9.+-]*:\S*", asked))
        seen.add(asked)
        require(type(item["query_omitted"]) is bool and type(item["header_read"]) is bool)
        checksum, version = item["sha256"], item["version_iri"]
        require(checksum is None or type(checksum) is str and re.fullmatch("[0-9a-f]{64}", checksum))
        require(version is None or type(version) is str and 0 < len(version) <= 2000
                and "?" not in version.partition("#")[0] and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9.+-]*:\S*", version))
        require(not item["header_read"] or checksum)
        require(version is None or item["header_read"])
        require(row["outcome"] != "complete" or item["header_read"])


def _verify(row, earlier):
    require(type(row) is dict and row.keys() >= _FIELDS)
    if "imports_as_in" in row:
        n = row["imports_as_in"]
        require("imports" not in row and type(n) is int and 0 < n <= len(earlier) and earlier[n - 1].get("imports"))
        _verify_imports(dict(row, imports=earlier[n - 1]["imports"]))
    elif "imports" in row:
        _verify_imports(row)
    require(type(row["ordinal"]) is int and row["ordinal"] == len(earlier) + 1)
    require(row["previous_sha256"] == (earlier[-1]["event_sha256"] if earlier else None))
    require(type(row["checked_at"]) is str)
    stamp = utc(row["checked_at"])
    require(not earlier or earlier[-1]["checked_at"] <= stamp)
    if "recorded_at" in row:
        require(type(row["recorded_at"]) is str and utc(row["recorded_at"]))
    for field in ("root_sha256", "fingerprint", "answered_sha256", "reading_sha256"):
        value = row[field]
        if field in ("root_sha256", "fingerprint") and value is None:
            continue
        require(type(value) is str and re.fullmatch("[0-9a-f]{64}", value))
    for field in ("ontology_iri", "version_iri"):
        # The rule for identifiers applied when the check came in. A stricter one later does not undo the line.
        require(row[field] is None or type(row[field]) is str and 0 < len(row[field]) <= 2000)
    if row["outcome"] == "complete":
        require(row["code"] is None and row["fingerprint"] and row["root_sha256"])
    else:
        require(row["outcome"] in ("refused", "incomplete", "error"))
        require(row["fingerprint"] is None and type(row["code"]) is str and re.fullmatch("[a-z][a-z0-9-]+", row["code"]))
        require((row["outcome"] == "error") == (row["code"] == "catalog-error"))
    status = row["status"]
    require(status is None or (type(status) is int and 100 <= status <= 599))
    require(type(row["imported"]) is bool and type(row["read"]) is bool)
    require(row["received"] is (None if row["outcome"] == "error" else bool(row["root_sha256"])))
    require(not row["read"] or row["received"] and row["outcome"] in ("complete", "incomplete"))
    require(row["outcome"] != "complete" or row["read"])
    require(row["event_sha256"] == digest({k: v for k, v in row.items() if k != "event_sha256"}))


def load_history(history_file: Path) -> list[dict]:
    """Give each line of the checked chain with the present sentence for its stop."""
    return [dict(row, reason=reason(row)) for row in _stored(history_file)]


def _stored(history_file):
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


def append(history_file: Path, reading: dict, recorded_at=None) -> bool:
    """Atomically add one observation, including a repeat with the same result.

    Leave recorded_at out where nobody knows when the catalog recorded the reading.
    """
    docs = reading["documents"]
    validate(reading, docs[0].get("asked") if docs else None)
    folder = history_file.parent
    folder.mkdir(parents=True, exist_ok=True)
    lock = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        events = _stored(history_file)
        row = _event(reading, events, recorded_at)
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
