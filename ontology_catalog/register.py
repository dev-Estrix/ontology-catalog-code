"""Join the decisions on the main branch to observations on the data branch."""

import os
from urllib.parse import urlsplit

from . import history, keys
from .catalog import number, submissions
from .evidence import digest, load, packed, require, successful, validate
from .files import comment, replace, save
from .pages import NOTICE
from .reading import target, utc_now

READINGS = {"listed": "listed", "last_successful": "last-successful", "latest": "latest"}


def practice(address):
    host = urlsplit(address or "").hostname or ""
    return host in ("example.org", "example.com", "example.net") or host.endswith(".example.org")


def candidate(submitted, alternate):
    """Choose an address only when its own document establishes the identity."""
    if alternate and alternate["syntax"] and alternate["ontology_iri"] == submitted["ontology_iri"]:
        return submitted["ontology_iri"], alternate
    return None, submitted


def pending(n, address, submitted, alternate=None):
    chosen, reading = candidate(submitted, alternate)
    return {
        "number": number(n), "address": address, "key": None, "practice": practice(address),
        "listed": None, "last_successful": None, "latest": reading, "change": None,
        "notice": NOTICE, "listed_address": chosen or address, "alternate": alternate,
        "submitted": submitted, "duplicate_of": None,
    }


def _name(row):
    listed = row["listed"]
    if listed["title"]:
        return listed["title"], listed["title_property"]
    parts = urlsplit(row["listed_address"])
    return parts.path.rstrip("/").split("/")[-1] or parts.hostname, "Address"


def _record(row):
    name, source = _name(row)
    return {
        "key": row["key"], "former_ids": row["former_ids"], "name": name, "name_source": source,
        "ontology_iri": row["listed"]["ontology_iri"], "address": row["listed_address"],
        "entered": row["address"], "day_added": row["day_added"], "submission": row["number"],
        "status": "listed", "reading_sha256": digest(row["listed"]),
    }


def _identity(iri, address):
    return ("iri", keys.normalized(iri)) if iri else ("address", keys.normalized(target(address)))


def current(row, data):
    key = row["key"]
    require(keys.valid(key) and not row.get("duplicate_of"))
    folder = data / "readings" / key
    require(not folder.is_symlink())
    observed = {name: validate(load(folder / f"{stem}.json"), row["listed_address"])
                for name, stem in READINGS.items()}
    require(packed(observed["listed"]) == packed(row["listed"]))
    require(row["decision"]["reading"] == digest(observed["listed"]))
    identity = observed["listed"]["ontology_iri"]
    require(observed["listed"]["outcome"] == "complete")
    require(successful(observed["last_successful"], identity))
    events = history.load_history(data / "history" / f"{key}.jsonl")
    require(events and history.matches(events[-1], observed["latest"]))
    references = {e["reading_sha256"] for e in events}
    require(all(digest(v) in references for v in observed.values()))
    require(observed["listed"]["checked_at"] <= observed["last_successful"]["checked_at"]
            <= observed["latest"]["checked_at"])
    if successful(observed["latest"], identity):
        require(observed["latest"] == observed["last_successful"])
    result = dict(row, **observed, history=events)
    result["change"] = history.project(**observed)
    result["name"], result["name_source"] = _name(result)
    return result


def active(records, data, *, repair=None):
    """Reject missing, duplicated and substituted references across the two branches."""
    folder = records / "ontologies"
    require(not folder.is_symlink())
    saved, identities, result = {}, set(), {}
    for path in folder.glob("*.json"):
        key = path.stem
        require(keys.valid(key))
        saved[key] = load(path)
    for row in submissions(data).values():
        key = row["key"]
        if not key:
            continue
        require(key not in result)
        listing = current(row, data)
        ref = _record(listing)
        other = saved.pop(key, None)
        if row["number"] != repair:
            require(ref == other)
        else:
            require(other == ref or digest(other) == listing["decision"]["before"])
        identity = _identity(ref["ontology_iri"], ref["address"])
        require(identity not in identities)
        identities.add(identity)
        result[key] = listing
    require(not saved)
    return result


def recheck(data, row, reading):
    key = row["key"]
    validate(reading, row["listed_address"])
    folder = data / "readings" / key
    history.append(data / "history" / f"{key}.jsonl", reading)
    if successful(reading, row["listed"]["ontology_iri"]):
        save(folder / "last-successful.json", reading)
    save(folder / "latest.json", reading)


def _issue(records, active_rows, row):
    iri = row["latest"]["ontology_iri"]
    address = row["listed_address"]
    identity = _identity(iri, address)
    for other in active_rows.values():
        if identity == _identity(other["listed"]["ontology_iri"], other["listed_address"]):
            require(other["practice"] == row["practice"])
            return None, [], other["number"]
        require(keys.normalized(target(address)) != keys.normalized(target(other["listed_address"])))
    from .earlier import prior
    known = prior(records, iri, address)
    if row["address"] != address:
        require(known == prior(records, iri, row["address"]))
    if known:
        key, former = known
        require(not row["practice"] and keys.valid(key) and key not in active_rows)
        return key, former, None
    return keys.draw(active_rows), [], None


def approve(n, address, records, data, answer, marker):
    """A label can select a new reading. It cannot change a listing's identity."""
    n = number(n)

    def finish(text, key=None):
        comment(answer, text)
        if marker and key:
            replace(marker, (key + "\n").encode("ascii"))
        return {"number": n, "listed": key}

    if marker:
        require(not marker.exists() and not marker.is_symlink())
    row = submissions(data).get(n)
    if not row:
        return finish("There is no submission with this reference. Submit the address using the form.")
    if not address or row["address"] != address:
        return finish("The address on this issue differs from the recorded address. No listing changed.")
    if row.get("duplicate_of"):
        return finish(f"This ontology already has a reference at #{number(row['duplicate_of'])}.")
    known = active(records, data, repair=n)
    key = row["key"]
    event = os.getenv("GITHUB_RUN_ID", "")
    before = None
    if key:
        row = known[key]
        before = _record(row)
        # A retry can repair a missing main-branch record after the data push.
        ref = records / "ontologies" / f"{key}.json"
        if not ref.exists() or load(ref) != _record(row):
            save(ref, _record(row))
            return finish(f"The record for {key} is in place. No new key was issued.", key)
        if event and event in row["decision"]["runs"]:
            return finish(f"This decision was already recorded for {key}. No newer reading was selected.", key)
    if row["latest"]["outcome"] != "complete":
        return finish("The latest check does not support listing. See the reason on the submission page.")
    result = validate(row["latest"], row["listed_address"])
    if key:
        if result["ontology_iri"] != row["listed"]["ontology_iri"]:
            return finish("The ontology identifier changed. A curator must review the identity. No listing changed.")
        if row["listed"] == result and not event:
            return finish(f"The listed reading for {key} is already current.", key)
    else:
        try:
            key, former_ids, duplicate = _issue(records, known, row)
        except ValueError:
            return finish("The catalog cannot uniquely match the identifier. A curator must check the identity.")
        if duplicate:
            save(data / "submissions" / f"{n}.json", dict(row, duplicate_of=duplicate))
            return finish(f"Review the existing listing at #{duplicate}. No second key was issued.")
        row.update(key=key, former_ids=former_ids, day_added=utc_now()[:10])
        recheck(data, dict(row, listed=result), result)
    runs = dict(row.get("decision", {}).get("runs", {}))
    if event:
        require(event.isascii() and event.isdigit() and len(event) <= 24)
        runs[event] = digest(result)
    row["decision"] = {"before": digest(before), "reading": digest(result), "runs": runs}
    row.update(listed=result, last_successful=result, change="unchanged")
    row.pop("history", None)
    row["name"], row["name_source"] = _name(row)
    save(data / "readings" / key / "listed.json", result)
    save(data / "submissions" / f"{n}.json", row)
    save(records / "ontologies" / f"{key}.json", _record(row))
    return finish(f"The curator listed the reading for {key}. Submission #{n} remains its reference.", key)
