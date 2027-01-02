"""Join the decisions on the main branch to observations on the data branch."""

import os
import re
from urllib.parse import unquote, urlsplit

from . import earlier, history, keys
from .catalog import number, submissions
from .disclosure import WITHHELD
from .evidence import MAX_RESULT, digest, has_file, load, packed, require, same_ontology, step_lost
from .evidence import successful, utc, validate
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


def _beside(row):
    """The latest attempt at a submission did not replace its earlier readings, and no label lets it replace them."""
    return not row["key"] and row["latest"] not in (row.get("submitted", row["latest"]), row.get("alternate"))


def at_entered(row):
    """Give an unlisted submission as it stands at the address entered, whatever the file's own ontology IRI returned.

    Both files can state one name and differ in their version. The catalog cannot tell which of them is the right one
    to list. The newest check of the entered address decides, also if it brought no file and an earlier one did.
    """
    latest, alternate = row["latest"], row.get("alternate")
    if row.get("retry_submitted"):
        # At the last check the ontology IRI alone stopped. The newer reading waits beside the pair that was kept.
        row = dict(row, submitted=row["retry_submitted"], alternate=latest)
    elif _beside(row):
        return dict(row, listed_address=row["address"])
    elif not alternate or latest != alternate:
        row = dict(row, submitted=latest)
    row = dict(row, latest=row["submitted"], listed_address=row["address"])
    for note in ("retry_submitted", "pending_iri_stop_at"):
        row.pop(note, None)
    return row


def can_be_listed(row):
    """A curator can list any ontology whose file the latest check received. What the check found is shown, not weighed.

    A row that still waits for its second request at the chosen ontology IRI has no settled address.
    """
    latest = row["latest"]
    return (has_file(latest) and not row.get("retry_submitted") and not _beside(row)
            and latest["documents"][0]["asked"] == target(row.get("listed_address") or row["address"]))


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
    if row.get("moves"):
        details["moves"] = row["moves"]
    return {
        "key": row["key"], "former_ids": row["former_ids"], "name": name, "name_source": source,
        "ontology_iri": row["listed"]["ontology_iri"], "address": row["listed_address"],
        "entered": row["address"], "day_added": row["day_added"], "submission": row["number"],
        "status": status, "reading_sha256": digest(row["listed"]), **details,
    }


def known_iri(listing):
    """The name that a listing holds. Until its listed reading gives one, a later check that read the file can."""
    known = history.named(listing["listed"], None if listing.get("status") == "withdrawn" else listing["last_successful"])
    return known["ontology_iri"] if known else None


def address_at(row, ordinal):
    """Give the address of one check in a listing's history. The listing can have moved since."""
    return next((m["from"] for m in row.get("moves", ()) if ordinal < m["first_check"]), row["listed_address"])


def _check_moves(row, events, listed):
    """Each move leads on to the next, and the listed reading was made at the last address."""
    place, limit = row["listed_address"], len(events) + 1
    for move in reversed(row.get("moves", ())):
        require(move["to"] == place and number(move["submission"]) and utc(move["moved_at"]))
        require(type(move["from"]) is str and target(move["from"]) != target(move["to"]))
        require(type(move["first_check"]) is int and 1 < move["first_check"] < limit)
        place, limit = move["from"], move["first_check"]
    if row.get("moves"):
        require(listed["ordinal"] >= row["moves"][-1]["first_check"])
        require(row["listed"]["documents"][0]["asked"] == target(row["listed_address"]))


def current(row, data):
    key = row["key"]
    require(keys.valid(key) and not row.get("duplicate_of") and "withdrawn_reason" not in row)
    folder = data / "readings" / key
    require(not folder.is_symlink())
    # Each reading was validated when it came in, by the rules, the words, and the readers of that day.
    # From then on its digest stands for it, so that a later change of any of these leaves it in place.
    observed = {name: load(path) if name != "last_successful" or path.exists() else None
                for name, stem in READINGS.items() for path in [folder / f"{stem}.json"]}
    events = history.load_history(data / "history" / f"{key}.jsonl")
    require(events and history.matches(events[-1], observed["latest"]))
    listed = {e["reading_sha256"]: e for e in events}.get(digest(observed["listed"]))
    require(listed and listed["received"])
    require(packed(observed["listed"]) == packed(row["listed"]))
    require(row["decision"]["reading"] == listed["reading_sha256"])
    _check_moves(row, events, listed)
    # The decision left a last successful reading, or none. Each later check that read all the files and found the
    # same name took its place. A stricter rule once held a name written another way for another ontology.
    last, left = observed["last_successful"], row["last_successful"]
    known = history.named(observed["listed"], last)
    later = [e for e in reversed(events) if e["ordinal"] > listed["ordinal"] and e["read"]
             and (not known or same_ontology(e["ontology_iri"], known["ontology_iri"]))]
    exact = [e for e in later if e["ontology_iri"] == listed["ontology_iri"]]
    allowed = [e["reading_sha256"] for e in later[:1] + exact[:1]]
    if not later or left and not exact:
        allowed.append(digest(left))
    require(digest(last) in allowed)
    require(not last or any(e["read"] and e["reading_sha256"] == digest(last) for e in events))
    require(observed["listed"]["checked_at"] <= observed["latest"]["checked_at"])
    result = dict(row, **observed, history=events)
    result.setdefault("status", "listed")
    result["change"], result["compared_at"] = history.compare(**observed, events=events)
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
    active(records, data)
    return result


def recheck(data, row, reading, recorded_at=None):
    key = row["key"]
    saved = load(data / "submissions" / f"{number(row['number'])}.json", 6 * MAX_RESULT)
    require(saved.get("status", "listed") == row.get("status", "listed") == "listed")
    require(saved["key"] in (None, key) and keys.valid(key))
    validate(reading, row["listed_address"])
    folder = data / "readings" / key
    history.append(data / "history" / f"{key}.jsonl", reading, recorded_at)
    # While no check could read a header, the first successful reading says which ontology this is.
    known = history.named(row["listed"], row["last_successful"]) or reading
    if successful(reading, known["ontology_iri"]):
        save(folder / "last-successful.json", reading)
    save(folder / "latest.json", reading)


class _Taken(ValueError):
    """An earlier listing stands against a new key. The text names it."""


def _holder(listing):
    return f"#{listing['number']} ({listing['key']}{', withdrawn' if listing['status'] == 'withdrawn' else ''})"


def frees_its_address(row):
    """A listing that was withdrawn for its identity leaves its address to a file that states another name."""
    return row.get("status") == "withdrawn" and row["withdrawal_code"] == "identity"


def holder(records, rows, iri):
    """Give the listing that holds a name, or None.

    That is the one whose listed reading states it. A listing without a name can read one later. It holds that name only
    while no other listing does and no earlier entry of the catalog keeps it under another key.
    """
    same = [row for row in rows.values() if iri and same_ontology(iri, known_iri(row))]
    return next((row for row in same if row["listed"]["ontology_iri"]), None) or next(
        (row for row in same if not identity_notice(records, rows, dict(row, latest=row["last_successful"]))), None)


def _issue(records, active_rows, row):
    """Give the key that a submission takes, its former ids, the submission of a listing that stands for it, and the match.

    Without a key, a submission that no listing stands for takes a new one. Only the label draws it. A page asks here too.
    """
    iri = row["latest"]["ontology_iri"]
    address = row["listed_address"]
    place = keys.place(target(address))
    held = holder(records, active_rows, iri) if iri else next(
        (other for other in active_rows.values()
         if not known_iri(other) and keys.place(target(other["listed_address"])) == place), None)
    if held:
        require(held["practice"] == row["practice"])
        if held["status"] == "withdrawn":
            # No note of a duplicate. It would outlast a later rule that lets a curator list this again.
            raise _Taken(f"The {'ontology IRI' if iri else 'address'} is that of the listing at {_holder(held)}. "
                         "The catalog cannot list it again yet, and a new label does not change that.")
        return None, [], held["number"], "both"
    for other in active_rows.values():
        if (not iri and other["status"] == "listed"
                and any(place == keys.place(target(move["from"])) for move in other.get("moves", ()))):
            # The address can return that ontology again tomorrow, and a key cannot be taken back.
            raise _Taken(f"The listing at {_holder(other)} stood at this address before it moved, and this file states no "
                         "ontology IRI that the catalog could read. A curator must check which ontology the address serves.")
        if iri and frees_its_address(other):
            continue
        if place == keys.place(target(other["listed_address"])):
            unread = not row["latest"].get("syntax") or not other["listed"].get("syntax")
            difference = ("the catalog could not read the header of at least one of the two files" if unread else
                          "the two files do not declare the same ontology identifier")
            raise _Taken(f"The address is that of the listing at {_holder(other)}, but {difference}. "
                         "A curator must check which ontology the address serves.")
    known = earlier.match(records, row)
    if known:
        require(not row["practice"] and keys.valid(known.key))
        if known.key in active_rows:
            raise _Taken(f"This file matches the November entry ‘{known.former_ids[0]}’, and the key of that entry belongs "
                         f"to the listing at {_holder(active_rows[known.key])}. A key cannot move to another listing.")
        return known.key, known.former_ids, None, known.by
    return None, [], None, "both"


def identity_notice(records, rows, row):
    """Say who holds the name that a listing's file now states, if the listing did not state it itself, or give ''.

    A key can have been given to a file without a name, or to one whose header no check could read. Nobody compared then.
    """
    iri, change = row["latest"]["ontology_iri"], "or the publisher can change the IRI in the file."
    if not iri or row.get("status") == "withdrawn" or same_ontology(iri, row["listed"]["ontology_iri"]):
        return ""
    # The listing that states the name comes before one that only read it later.
    for other in sorted(rows.values(), key=lambda listing: not listing["listed"]["ontology_iri"]):
        if other["key"] != row["key"] and same_ontology(iri, known_iri(other)):
            taken = f"The file now states the ontology IRI of the listing at {_holder(other)}."
            if other["status"] == "withdrawn":
                return f"{taken} The key of that listing stays reserved. The catalog cannot list that ontology again yet."
            return f"{taken} One ontology has one listing. The curator can withdraw this one, {change}"
    try:
        entry = earlier.match(records, row)
    except earlier.Conflict as conflict:
        names = " and ".join(f"‘{name}’" for name in conflict.former_ids)
        return (f"The file now states an ontology IRI that does not agree with an earlier entry of the catalog: {names}. "
                "The curator must check the identity.")
    if entry and entry.key != row["key"]:
        return (f"The file now states the ontology IRI of the November entry ‘{entry.former_ids[0]}’, whose key is "
                f"{entry.key}. A key cannot move to another listing. The curator can withdraw this listing for the reason "
                f"‘identity’ and list a new submission of the file, which then takes that key, {change}")
    return ""


def _recorded(row):
    """No page showed the latest reading before this time.

    An older record lacks the time of recording, and the time of its check stands in for it.
    """
    newest = row["history"][-1] if row["key"] else row
    checked = utc(row["latest"]["checked_at"])
    return max(checked, utc(newest.get("recorded_at", checked)))


_AGAIN = ("Start a new check, then set the label again. To start one, close and reopen this issue at least six hours after "
          "the last check. A maintainer can also start the Intake workflow with this issue’s number.")


def _disagrees(conflict):
    names = " and ".join(f"‘{name}’" for name in conflict.former_ids)
    return (f"This file does not agree with an earlier entry of the catalog: {names}. Its address or its ontology IRI is on "
            "record there, and the rest differs. A curator must check the identity.")


def _moved(records, listings, home, row, result, decided):
    """Let the listing of an ontology stand at the address that another submission entered, or say why it cannot.

    The key, the former ids, and the history stay. The check of that submission becomes the newest line of the history.
    """
    key = home["key"]
    for other in listings.values():
        if (other["key"] != key and not frees_its_address(other)
                and keys.place(target(other["listed_address"])) == keys.place(target(row["address"]))):
            return None, (f"The address entered is that of the listing at {_holder(other)}. A curator must check which "
                          "ontology the address serves.")
    try:
        entry = earlier.match(records, row)
    except earlier.Conflict as conflict:
        return None, _disagrees(conflict)
    if entry and entry.key != key:
        return None, (f"This file matches the November entry ‘{entry.former_ids[0]}’, whose key is {entry.key}. The listing "
                      f"for {key} cannot stand for it.")
    if decided < home["listed_at"]:
        # Runs take turns by chance, and a failed one can be started again days later.
        return None, (f"The listing for {key} was decided again after this label was set. Look at it, and set the label "
                      "again if the listing should still move here.")
    # The intake checks no submission again that was marked as a duplicate.
    advice = "Submit the address on a new form, and set the label there." if row.get("duplicate_of") else _AGAIN
    if result["checked_at"] < home["latest"]["checked_at"]:
        return None, f"The listing for {key} was checked again after the last check of this submission. {advice}"
    if (history.was_read(home["listed"], home["history"]) and not history.progress(result)[1]
            and home["listed"]["documents"][0]["sha256"] == result["documents"][0]["sha256"]):
        return None, (f"The file at this address is the one that the listing for {key} shows, and its latest check read "
                      "less of it. The listing keeps its address and its reading until a check here receives every file. "
                      + advice)
    move = {"from": home["listed_address"], "to": row["address"], "submission": row["number"], "moved_at": decided,
            "first_check": len(home["history"]) + 1}
    return dict(home, listed_address=row["address"], moves=[*home.get("moves", ()), move]), ""


_FIRST = "Nothing is done yet, since no answer on this issue had said so before."


def move_told(home, reading):
    """Say all that a move does, in the words that have to stand on the issue before the label does it, and how long that holds.

    `home` is the listing that moves, and `reading` is that of the address entered. A move enters that reading as the newest
    one of the listing. So it ends the promise on each submission that was read before, as a daily check does.
    """
    last, told = home["last_successful"], ""
    if reading["ontology_iri"] and not home["listed"]["ontology_iri"]:
        told = " With it, the listing takes the ontology IRI that the file states, and keeps it from then on."
    if last and not history.progress(reading)[1] and not same_ontology(last["ontology_iri"], reading["ontology_iri"]):
        told += f" The last successful reading, of {last['checked_at']}, is from before that name, and the listing loses it."
    return (f"The label ‘listed as entered’ moves the listing {home['key']} to the address entered. It then shows the file read there "
            f"at {reading['checked_at']}, and keeps its key and its earlier checks.{told} This submission is then marked as a duplicate "
            f"of submission #{home['number']}. That holds until that listing or this submission is read again, by a daily check, a move, "
            "or a new check, or until the curator decides something else about that listing or the address entered. If that listing was "
            "then read later than this submission, the address entered needs a new check first.")


def _numbered(listings, n):
    return next(row for row in listings.values() if row["number"] == n)


def entered_choice(records, listings, row):
    """Say what the label ‘listed as entered’ would do with an unlisted submission now.

    'list' makes a new listing, and 'move' moves the one of this ontology. 'notice' makes a new one as soon as the issue
    holds november_notice(records, at_entered(row)). If it does not, the label writes it and lists nothing. And '' is
    nothing. For a listing's own submission that is always the answer, and the label takes its newest reading, as ‘listed’ does.
    """
    if row["key"] or not can_be_listed(entered := at_entered(row)):
        return ""
    try:
        validate(entered["latest"], entered["listed_address"])
        _, _, duplicate, by = _issue(records, listings, entered)
    except (ValueError, KeyError, TypeError):
        # Another listing or a November entry stands against it, or the present program does not accept the reading.
        return ""
    if not duplicate:
        return "list" if by == "both" else "notice"
    home, reading = _numbered(listings, duplicate), entered["latest"]
    if target(home["listed_address"]) == target(row["address"]):
        return ""
    return "" if _moved(records, listings, home, entered, reading, utc_now())[1] else "move"


def approve(n, address, records, data, answer, marker, *, decided_at=None, said="", as_entered=False):
    """A label can select a new reading. It cannot change a listing's identity.

    `said` is the text of the catalog's own comments that stood on the issue when the curator decided. Without the sentence
    of a move there, no listing moves. The label then writes that sentence, and set again it goes through.
    With `as_entered`, the listing stands at the address entered and not at the ontology IRI of the file. If the
    ontology has a listing already, that listing moves there.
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
    if row["duplicate_of"] and not as_entered:
        home = _numbered(active(records, data), row["duplicate_of"])
        if target(home["listed_address"]) == target(address):
            return finish(f"The listing for {home['key']} stands at this address, and the daily check asks it there. "
                          "No listing changed.")
        return finish(f"This submission was marked as a duplicate of submission #{number(row['duplicate_of'])}. The catalog "
                      "did not check the address again. If the file now describes a different ontology, submit its "
                      "address on a new form.")
    known = active(records, data, repair=n)
    key = row["key"]
    # A retry after a refused push must use both trees as they now stand.
    # For an existing listing, the latest check lives outside the submission.
    before, note, visitor = None, "", None
    if not key and as_entered:
        row = at_entered(row)
    if key:
        row = known[key]
        if row["status"] == "withdrawn":
            return finish(f"The listing for {key} was withdrawn. Its key stays reserved.")
        if as_entered and target(row["address"]) != target(row["listed_address"]):
            return finish(f"The listing for {key} stands at another address than the one entered here. To let it stand at "
                          "this one, submit the address on a new form, and set the label ‘listed as entered’ there. "
                          "No listing changed.")
        before = _record(row)
        ref = records / "ontologies" / f"{key}.json"
        repair = not ref.exists() or load(ref) != before
        if not repair and event and event in row["decision"]["runs"]:
            return finish(f"This decision was already recorded for {key}. No newer reading was selected.", key)
    # A repair selects no reading, so it needs no newer label.
    if key and repair:
        save(ref, before)
        return finish(f"The record for {key} is in place. No new key was issued and no newer reading was selected.", key)
    # Nor does such an attempt replace the listed reading of a listing, if that one has its report.
    ready = can_be_listed(row) and not (key and step_lost(row["latest"]) and "owl" in row["listed"])
    if decided_at is not None and _recorded(row) > decided_at:
        advice = ("review it, then set the label again." if ready else
                  "see there why it cannot be listed yet, and the next step.")
        return finish(f"The check of {row['latest']['checked_at']} was recorded after the curator’s decision. "
                      f"No listing changed. When the page shows that check, {advice}")
    if not ready:
        why = ("The catalog’s own program stopped at the latest check."
               if row["latest"]["outcome"] == "error" or step_lost(row["latest"]) else
               "The address entered gave no complete ontology file at the latest check."
               if as_entered and not has_file(row["latest"]) else
               "The latest check received no complete ontology file." if not has_file(row["latest"]) else
               "The catalog has not settled yet which address it would check. The next check settles it.")
        return finish(f"{why} {'The listing keeps its reading.' if key else 'Nothing is listed yet.'} "
                      "See the submission page.")
    if (key and history.was_read(row["listed"], row["history"]) and not row["history"][-1]["read"]
            and row["listed"]["documents"][0]["sha256"] == row["latest"]["documents"][0]["sha256"]):
        # An import that is away for a day must not make the listing show less of the same file.
        return finish("The latest check read less of the same main file than the listed reading. The listing keeps its "
                      "reading. Its page shows what the latest check found.")
    try:
        # A new decision rests on a reading that the present program would accept.
        result = validate(row["latest"], row["listed_address"])
    except (ValueError, KeyError, TypeError):
        advice = "The next daily check brings a new one. Set the label again after it." if key else _AGAIN
        return finish("The catalog’s program does not accept the latest recorded reading. No listing changed. " + advice)
    if key:
        held, stated = known_iri(row), result["ontology_iri"]
        if held and not result.get("syntax"):
            return finish("The latest check could not read the header of the file, so the catalog cannot tell whether it "
                          "is still the same ontology. The listing keeps its reading. Its page shows what the check found.")
        # A key that was given without a name takes one here, and keeps it.
        if bar := identity_notice(records, known, row):
            return finish(f"{bar} No listing changed.")
        # The same file cannot have changed its name. If a newer reader finds another one in it, a label takes that.
        same_file = held and history.same_file(history.named(row["listed"], row["last_successful"]), result)
        if same_file and not stated:
            return finish("The catalog’s readers have changed and find no ontology IRI in the same file any more. "
                          "The listing keeps its reading and its name.")
        if held and not (same_file or same_ontology(stated, held)):
            return finish("The ontology identifier changed. A curator must review the identity. If this is another "
                          "ontology, the curator can withdraw this listing for the reason ‘identity’ and list a new "
                          "submission of the file. No listing changed.")
        if row["listed"] == result and not event:
            return finish(f"The listed reading for {key} is already current.", key)
    else:
        try:
            key, former_ids, duplicate, by = _issue(records, known, row)
        except earlier.Conflict as conflict:
            return finish(f"{_disagrees(conflict)} No listing changed.")
        except _Taken as reason:
            return finish(f"{reason} No listing changed.")
        except ValueError:
            return finish("The catalog cannot uniquely match the identifier. A curator must check the identity.")
        if duplicate and not as_entered:
            save(data / "submissions" / f"{n}.json", dict(row, duplicate_of=duplicate))
            return finish(f"Review the existing listing at #{duplicate}. No second key was issued.")
        if duplicate:
            home = _numbered(known, duplicate)
            if target(home["listed_address"]) == target(address):
                again = event and event in home["decision"]["runs"]
                return finish(f"The listing for {home['key']} already stands at the address entered here. No listing "
                              "changed.", home["key"] if again else None)
            visitor, (row, refusal) = row, _moved(records, known, home, row, result, decided_at or utc_now())
            if refusal:
                return finish(f"{refusal} No listing changed.")
            if (told := move_told(home, result)) not in said:
                return finish(f"{told} {_FIRST} If it should be done, set the label again.")
            before, key, stated = _record(home), row["key"], result["ontology_iri"]
            recheck(data, row, result, visitor.get("recorded_at"))
            row["history"] = history.load_history(data / "history" / f"{key}.jsonl")
        elif by != "both":
            # A key cannot be taken back. What does not match has to stand on the issue before the label is set.
            notice = november_notice(records, row)
            require(notice)
            if notice not in said:
                return finish(f"{notice} Nothing is listed yet. After that check, set the label again.")
        if not visitor:
            if by != "both":
                fact = ("Only the address matches that entry" if by == "address" else
                        "Only the ontology IRI matches that entry, and this address is not on record for it")
                note = (f" This key was issued earlier for ‘{former_ids[0]}’. {fact}, "
                        "so check that this file is the same ontology.")
            key = key or keys.draw(known)
            row.update(key=key, former_ids=former_ids, day_added=utc_now()[:10], last_successful=None)
            recheck(data, dict(row, listed=result), result, row.pop("recorded_at", None))
            if successful(result, result["ontology_iri"]):
                row["last_successful"] = result
    if before:
        last = result if row["history"][-1]["read"] else row["last_successful"]
        if last and not same_ontology(last["ontology_iri"], stated):
            # It was read before the file stated its first name, so it says nothing of the ontology with that name.
            last = None
        if last != row["last_successful"]:
            path = data / "readings" / key / "last-successful.json"
            save(path, last) if last else path.unlink()
            row["last_successful"] = last
    runs = dict(row.get("decision", {}).get("runs", {}))
    if event:
        runs[event] = digest(result)
    row["decision"] = {"before": digest(before), "reading": digest(result), "runs": runs}
    row.update(status="listed", listed=result, latest=result, listed_at=decided_at or utc_now(),
               change="unchanged" if row["last_successful"] == result else "main-unchanged")
    for derived in ("history", "compared_at"):
        row.pop(derived, None)
    row["name"], row["name_source"] = _name(row)
    save(data / "readings" / key / "listed.json", result)
    save(data / "submissions" / f"{row['number']}.json", row)
    if visitor:
        save(data / "submissions" / f"{n}.json", dict(visitor, duplicate_of=row["number"]))
    save(records / "ontologies" / f"{key}.json", _record(row))
    # A run publishes nothing if the program stops here. So no decision can leave a record that the next run refuses.
    active(records, data)
    if row["last_successful"] != result:
        note += " The listing shows what the readers found and explains the result of the check."
    if visitor:
        return finish(f"The listing for {key} now stands at the address entered here and shows the reading of "
                      f"{result['checked_at']}. Its key and its history stay. Submission #{row['number']} remains its "
                      f"reference.{note}", key)
    return finish(f"The curator listed the reading of {result['checked_at']} for {key}. "
                  f"Submission #{n} remains its reference.{note}", key)
