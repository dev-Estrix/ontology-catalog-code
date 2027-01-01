"""Join the decisions on the main branch to observations on the data branch."""

import os
import re
from urllib.parse import unquote, urlsplit

from . import earlier, history, keys
from .catalog import number, submissions
from .disclosure import WITHHELD
from .evidence import MAX_RESULT, digest, load, packed, require, same_ontology, successful, utc, validate
from .files import comment, replace, save
from .pages import NOTICE, november_notice
from .reading import target, utc_now, repository

READINGS = {"listed": "listed", "last_successful": "last-successful", "latest": "latest"}

WITHDRAWAL_REASONS = {
    "publisher-request": "The publisher requested removal of the listing.",
    "retired": "The publisher retired this address.",
    "rights": "Permission to display the listing needs review.",
    "identity": "The identity of the listed ontology needs review.",
}


def site_url():
    custom = os.getenv("CATALOG_BASE_URL", "").rstrip("/")
    if custom:
        require(re.fullmatch(r"https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9_.-]+)*", custom))
        require(not any(p in (".", "..") for p in custom.split("/")))
        return custom
    home = repository()
    if home:
        owner, project = home.rsplit("/", 2)[1:]
        domain = owner.lower() + ".github.io"
        return f"https://{domain}" if project.lower() == domain else f"https://{domain}/{project}"
    return ""


def practice(address):
    url = urlsplit(address or "")
    host = url.hostname or ""
    if host in ("example.org", "example.com", "example.net") or host.endswith(".example.org"):
        return True
    base = site_url()
    if not base or not address or "?" in target(address):
        return False
    site = urlsplit(base)
    if url.scheme != site.scheme or url.netloc.lower().removesuffix(":443") != site.netloc.lower():
        return False
    path = unquote(url.path)
    return (path.startswith(site.path + "/practice/") and not path.endswith("/")
            and not any(part in (".", "..") for part in path.split("/")))


def candidate(submitted, alternate):
    """Choose an address only when its own document establishes the identity.

    A file elsewhere can write the IRI with another ending. That must not hide the file at the IRI itself.
    """
    if alternate and alternate["syntax"] and same_ontology(alternate["ontology_iri"], submitted["ontology_iri"]):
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
    if listed["title"] and listed["title"] != WITHHELD:
        return listed["title"], listed["title_property"]
    parts = urlsplit(row["listed_address"])
    return parts.path.rstrip("/").split("/")[-1] or parts.hostname, "Address"


def _record(row):
    # The name stays as the decision recorded it. A withdrawal keeps its code and no sentence.
    name, source = row["name"], row["name_source"]
    status = row.get("status", "listed")
    require(status in ("listed", "withdrawn"))
    details = {}
    if "listed_at" in row:
        details["listed_at"] = utc(row["listed_at"])
        require(row["listed"]["checked_at"] <= details["listed_at"])
    if status == "withdrawn":
        code = row.get("withdrawal_code")
        require(type(code) is str and re.fullmatch("[a-z][a-z-]+", code))
        details["withdrawal_code"] = code
    else:
        require("withdrawal_code" not in row)
    return {
        "key": row["key"], "former_ids": row["former_ids"], "name": name, "name_source": source,
        "ontology_iri": row["listed"]["ontology_iri"], "address": row["listed_address"],
        "entered": row["address"], "day_added": row["day_added"], "submission": row["number"],
        "status": status, "reading_sha256": digest(row["listed"]), **details,
    }


def _identity(iri, address):
    return ("iri", keys.normalized(iri)) if iri else ("address", keys.normalized(target(address)))


def current(row, data):
    key = row["key"]
    require(keys.valid(key) and not row.get("duplicate_of") and "withdrawn_reason" not in row)
    folder = data / "readings" / key
    require(not folder.is_symlink())
    # Each reading was validated when it came in, by the rules, the words, and the readers of that day.
    # From then on its digest stands for it, so that a later change of any of these leaves it in place.
    observed = {name: load(folder / f"{stem}.json") for name, stem in READINGS.items()}
    events = history.load_history(data / "history" / f"{key}.jsonl")
    require(events and history.matches(events[-1], observed["latest"]))
    listed = {e["reading_sha256"]: e for e in events}.get(digest(observed["listed"]))
    require(listed and listed["read"])
    require(packed(observed["listed"]) == packed(row["listed"]))
    require(row["decision"]["reading"] == listed["reading_sha256"])
    # The last successful reading is the newest that was read and named the listed ontology. An earlier program
    # held a name written another way for another ontology, and what it recorded stays valid.
    named = [e for e in reversed(events) if e["read"] and same_ontology(e["ontology_iri"], listed["ontology_iri"])]
    newest = named[0], next(e for e in named if e["ontology_iri"] == listed["ontology_iri"])
    require(digest(observed["last_successful"]) in [e["reading_sha256"] for e in newest])
    require(observed["listed"]["checked_at"] <= observed["last_successful"]["checked_at"]
            <= observed["latest"]["checked_at"])
    result = dict(row, **observed, history=events)
    result.setdefault("status", "listed")
    result["change"] = history.project(**observed)
    if result["status"] == "withdrawn":
        result["withdrawn_reason"] = WITHDRAWAL_REASONS.get(row.get("withdrawal_code"), "The listing was withdrawn.")
    return result


def active(records, data, *, repair=None):
    """Verify both trees, including withdrawn entries whose keys stay reserved."""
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
        if row["number"] != repair or ref["status"] == "withdrawn":
            require(ref == other)
        else:
            require(other == ref or digest(other) == listing["decision"]["before"])
        # As they were decided. How two identifiers are compared matters only for a new decision.
        identity = ("iri", ref["ontology_iri"]) if ref["ontology_iri"] else ("address", target(ref["address"]))
        require(identity not in identities)
        identities.add(identity)
        result[key] = listing
    require(not saved)
    return result


def withdraw(key, reason, records, data):
    """Keep evidence in place. The caller commits both trees together."""
    require(keys.valid(key) and type(reason) is str and reason in WITHDRAWAL_REASONS)
    row = active(records, data).get(key)
    require(row is not None)
    result = {"key": key, "status": "withdrawn", "reason": reason}
    if row["status"] == "withdrawn":
        require(row["withdrawal_code"] == reason)
        return result

    # The submission holds the original decision. Never write the projected
    # latest readings or history back over the original submission.
    path = data / "submissions" / f"{row['number']}.json"
    original = load(path, 6 * MAX_RESULT)
    require(original["key"] == key and original.get("status", "listed") == "listed")
    changed = dict(original, status="withdrawn", withdrawal_code=reason)
    reference = _record(changed)
    save(path, changed)
    try:
        save(records / "ontologies" / f"{key}.json", reference)
    except Exception:
        save(path, original)
        raise
    return result


def recheck(data, row, reading, recorded_at=None):
    key = row["key"]
    saved = load(data / "submissions" / f"{number(row['number'])}.json", 6 * MAX_RESULT)
    require(saved.get("status", "listed") == row.get("status", "listed") == "listed")
    require(saved["key"] in (None, key) and keys.valid(key))
    validate(reading, row["listed_address"])
    folder = data / "readings" / key
    history.append(data / "history" / f"{key}.jsonl", reading, recorded_at)
    if successful(reading, row["listed"]["ontology_iri"]):
        save(folder / "last-successful.json", reading)
    save(folder / "latest.json", reading)


class _Taken(ValueError):
    """An earlier listing stands against a new key. The text names it."""


def _holder(listing):
    return f"#{listing['number']} ({listing['key']}{', withdrawn' if listing['status'] == 'withdrawn' else ''})"


def _issue(records, active_rows, row):
    iri = row["latest"]["ontology_iri"]
    address = row["listed_address"]
    identity = _identity(iri, address)
    for other in active_rows.values():
        if identity == _identity(other["listed"]["ontology_iri"], other["listed_address"]):
            require(other["practice"] == row["practice"])
            if other["status"] == "withdrawn":
                # No note of a duplicate. It would outlast a later rule that lets a curator list this again.
                raise _Taken(f"The {'ontology IRI' if iri else 'address'} is that of the listing at {_holder(other)}. "
                             "The catalog cannot list it again yet, and a new label does not change that.")
            return None, [], other["number"], "both"
        if keys.normalized(target(address)) == keys.normalized(target(other["listed_address"])):
            raise _Taken(f"The address is that of the listing at {_holder(other)}, but the two files do not declare the "
                         "same ontology identifier. A curator must check which ontology the address serves.")
    known = earlier.match(records, row)
    if known:
        require(not row["practice"] and keys.valid(known.key))
        if known.key in active_rows:
            raise _Taken(f"This file matches the November entry ‘{known.former_ids[0]}’, and the key of that entry belongs "
                         f"to the listing at {_holder(active_rows[known.key])}. A key cannot move to another listing.")
        return known.key, known.former_ids, None, known.by
    return keys.draw(active_rows), [], None, "both"


def _recorded(row):
    """No page showed the latest reading before this time.

    An older record lacks the time of recording, and the time of its check stands in for it.
    """
    newest = row["history"][-1] if row["key"] else row
    checked = utc(row["latest"]["checked_at"])
    return max(checked, utc(newest.get("recorded_at", checked)))


def approve(n, address, records, data, answer, marker, *, decided_at=None, said=""):
    """A label can select a new reading. It cannot change a listing's identity.

    `said` is the text of the catalog's own comments that stood on the issue when the curator decided.
    """
    n = number(n)
    if decided_at is not None:
        require(type(decided_at) is str and utc(decided_at) <= utc_now())
    event = os.getenv("GITHUB_RUN_ID", "")
    if event:
        require(event.isascii() and event.isdigit() and len(event) <= 24)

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
    if row["duplicate_of"]:
        return finish(f"This ontology already has a reference at #{number(row['duplicate_of'])}.")
    known = active(records, data, repair=n)
    key = row["key"]
    # A retry after a refused push must use both trees as they now stand.
    # For an existing listing, the latest check lives outside the submission.
    before, note = None, ""
    if key:
        row = known[key]
        if row["status"] == "withdrawn":
            return finish(f"The listing for {key} was withdrawn. Its key stays reserved.")
        before = _record(row)
        ref = records / "ontologies" / f"{key}.json"
        repair = not ref.exists() or load(ref) != before
        if not repair and event and event in row["decision"]["runs"]:
            return finish(f"This decision was already recorded for {key}. No newer reading was selected.", key)
    # A repair selects no reading, so it needs no newer label.
    if key and repair:
        save(ref, before)
        return finish(f"The record for {key} is in place. No new key was issued and no newer reading was selected.", key)
    # A check of a listing counts as it was recorded, even if the present program would judge it better.
    supports = successful(row["latest"], row["latest"]["ontology_iri"]) and (not key or row["history"][-1]["read"])
    if decided_at is not None and _recorded(row) > decided_at:
        advice = ("review it. Set the label again only if nothing there speaks against a listing." if supports else
                  "see there why it does not support a listing, and the next step.")
        return finish(f"The check of {row['latest']['checked_at']} was recorded after the curator’s decision. "
                      f"No listing changed. When the page shows that check, {advice}")
    if not supports:
        return finish("The latest check does not support listing. See the reason on the submission page.")
    try:
        # A new decision rests on a reading that the present program would accept.
        result = validate(row["latest"], row["listed_address"])
    except (ValueError, KeyError, TypeError):
        advice = ("The next daily check brings a new one. Set the label again after it." if key else
                  "Start a new check, then set the label again. To start one, close and reopen this issue at least six "
                  "hours after the last check. A maintainer can also start the Intake workflow with this issue’s number.")
        return finish("The catalog’s program does not accept the latest recorded reading. No listing changed. " + advice)
    if key:
        if not same_ontology(result["ontology_iri"], row["listed"]["ontology_iri"]):
            return finish("The ontology identifier changed. A curator must review the identity. No listing changed.")
        if row["listed"] == result and not event:
            return finish(f"The listed reading for {key} is already current.", key)
    else:
        try:
            key, former_ids, duplicate, by = _issue(records, known, row)
        except keys.Incomparable:
            return finish("The catalog cannot compare an identifier or an address of this form with its earlier "
                          "entries yet. No listing changed.")
        except earlier.Conflict as conflict:
            names = " and ".join(f"‘{name}’" for name in conflict.former_ids)
            return finish(f"This file does not agree with an earlier entry of the catalog: {names}. Its address or its "
                          "ontology IRI is on record there, and the rest differs. A curator must check the identity. "
                          "No listing changed.")
        except _Taken as reason:
            return finish(f"{reason} No listing changed.")
        except ValueError:
            return finish("The catalog cannot uniquely match the identifier. A curator must check the identity.")
        if duplicate:
            save(data / "submissions" / f"{n}.json", dict(row, duplicate_of=duplicate))
            return finish(f"Review the existing listing at #{duplicate}. No second key was issued.")
        if by != "both" and (notice := november_notice(records, row)) not in said:
            # A key cannot be taken back. What does not match has to stand on the issue before the label is set.
            return finish(f"{notice} Nothing is listed yet. After that check, set the label again.")
        if by != "both":
            fact = ("Only the address matches that entry" if by == "address" else
                    "Only the ontology IRI matches that entry, and this address is not on record for it")
            note = (f" This key was issued earlier for ‘{former_ids[0]}’. {fact}, "
                    "so check that this file is the same ontology.")
        row.update(key=key, former_ids=former_ids, day_added=utc_now()[:10])
        recheck(data, dict(row, listed=result), result, row.pop("recorded_at", None))
    runs = dict(row.get("decision", {}).get("runs", {}))
    if event:
        runs[event] = digest(result)
    row["decision"] = {"before": digest(before), "reading": digest(result), "runs": runs}
    row.update(status="listed", listed=result, listed_at=decided_at or utc_now(),
               last_successful=result, change="unchanged")
    row.pop("history", None)
    row["name"], row["name_source"] = _name(row)
    save(data / "readings" / key / "listed.json", result)
    save(data / "submissions" / f"{n}.json", row)
    save(records / "ontologies" / f"{key}.json", _record(row))
    return finish(f"The curator listed the reading of {result['checked_at']} for {key}. "
                  f"Submission #{n} remains its reference.{note}", key)
