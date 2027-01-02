"""Static catalog pages with links to the current project's GitHub issues."""

from datetime import datetime
from html import escape
import re
from urllib.parse import urlsplit

from .checks import _name
from .disclosure import WITHHELD
from .evidence import (XML_STOPS, affected, conflicts_in, digest, finding_where, has_file, headers_disagree,
                       joint_stops, parse_failures, report_location, step_lost, successful)
from .fetch import shown
from .reading import repository, target
from .stops import IMPORT_SERVICE, IMPORT_WEB, ONLY_TOGETHER, TOGETHER_REMEDY, at_document, explain, file_role


NAME = "Ontology Catalog"
NOTICE = "Inclusion in the catalog does not imply NCOR endorsement or certification."
CC0_NAME = "CC0 1.0 Universal"
CC0_URL = "https://creativecommons.org/publicdomain/zero/1.0/"
COMPLETE = "Every file was retrieved and read. This says nothing about the ontology’s quality or consistency."
RUN_ENDED = "The daily check ended before it asked for this file."
ANNOTATION_LIMIT = explain("axiom-guessed")["cause"]
LIMITED_REVIEW = "A curator can now review this submission with that limitation. It has not been listed."
REVIEW = "A curator can now review this submission for listing."
INCLUSION = ("A curator can list a submission once its file arrives, even if the catalog cannot read its format. "
             "The catalog reports the results without rating the file.")
OUTCOMES = {
    "complete": "Complete as read",
    "incomplete": "Incomplete as read",
    "refused": "No axioms read",
    "error": "Catalog error",
    "header-only": "Header only",
}
CHANGES = {
    "unchanged": "At that check, the files matched the listed reading.",
    "address": (
        "The same bytes came from a different final address for at least one file. "
        "Relative identifiers may now point elsewhere. A curator needs to review the change."
    ),
    "root": "The main file or its version IRI as read has changed since listing. A curator needs to review the change.",
    "identity": (
        "The file declares a different ontology identifier, as read. "
        "A curator needs to check which ontology this address serves."
    ),
    "identity-missing": (
        "The file now declares no ontology identifier, as read. "
        "A curator needs to check which ontology this address serves."
    ),
}


def _plain(value):
    # Keep untrusted directional controls from changing the order of surrounding text.
    if re.search(r"\bfile:/", str(value), re.I):
        return "Local reference withheld"
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]",
                  "\ufffd", str(value))


def _text(value):
    return escape(_plain(value))


def _value(value):
    if value is None or value == "":
        return "Not recorded"
    return f"<bdi>{_text(value)}</bdi>"


def _number(row):
    n = row["number"]
    if type(n) is not int or n < 1:
        raise ValueError("Invalid submission number")
    return n


def _key(row):
    key = row["key"]
    if not isinstance(key, str) or not re.fullmatch(r"oc-[a-z0-9]{8}", key):
        raise ValueError("Invalid listing key")
    return key


def _date(reading):
    if not reading or not reading.get("checked_at"):
        return "No check recorded"
    stamp = reading["checked_at"]
    when = datetime.fromisoformat(stamp)
    if not stamp.endswith("Z"):
        raise ValueError("Expected a UTC date")
    return f'<time datetime="{_text(stamp)}">{when:%Y-%m-%d %H:%M:%S} UTC</time>'


def _frame(title, base, body, current="", *, noindex=False):
    def nav(target, label):
        active = ' aria-current="page"' if current == label else ""
        return f'<a href="{base}{target}"{active}>{label}</a>'

    robots = '<meta name="robots" content="noindex">' if noindex else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
{robots}
<meta http-equiv="Content-Security-Policy" content="script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'">
<title>{_text(title)} · {NAME}</title>
<link rel="stylesheet" href="{base}static/catalog.css">
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header>
  <div class="wrap bar">
    <a class="brand" href="{base}index.html">{NAME}</a>
    <nav aria-label="Main">
      {nav("index.html", "Catalog")}
      {nav("index.html#submit", "Submit")}
      {nav("about/index.html", "About")}
    </nav>
  </div>
</header>
<main class="wrap" id="main">{body}</main>
<footer><div class="wrap"><p>{NOTICE}</p></div></footer>
</body>
</html>
"""


def _address_not_requested(reading):
    return (reading.get("documents") == []
            and (reading.get("stop") or {}).get("code") in ("address-not-accepted", "address-query"))


def _outcome(reading):
    if not reading:
        return "No check recorded"
    if reading["outcome"] == "refused":
        code = reading.get("code") if "code" in reading else (reading.get("stop") or {}).get("code")
        if code == "run-limit" or ("reading_sha256" not in reading and _address_not_requested(reading)):
            return "No request made"
        if reading.get("received") is False or (
                "reading_sha256" not in reading and "documents" in reading and not _main_digest(reading)) or (
                reading.get("code") == "status-not-200" and not reading.get("root_sha256")):
            if code == "answer-not-read" and reading.get("documents"):
                if (reading["documents"][0].get("detail") or {}).get("rule") == "no-answer":
                    return "No file received"
            if code in ("body-cut", "too-large", "answer-not-read"):
                return "No complete file confirmed"
            return "No file received"
        # A reader can finish counting and still lose its report. A recorded zero is different.
        if (reading.get("axiom_stop") or reading.get("axiom_code")
                or code in ("axiom-time", "axiom-memory", "axiom-reader-stop")):
            return "No axiom count"
    return OUTCOMES[reading["outcome"]]


def axiom_note(reading):
    """A failed import and a failed axiom step can belong to the same check."""
    step = reading.get("axiom_stop")
    if step and step != reading.get("stop"):
        # Earlier limits could call the file at the ontology IRI the submitted file.
        where = step["where"] if "submitted file" not in step["where"] else ""
        return " ".join(filter(None, (where, step["cause"], step["remedy"], step["actor"])))
    if (reading.get("owl") or {}).get("examples_left_out"):
        return "The catalog kept the counts. It left out the examples to keep the record within the size limit."
    return ""


def _explanation(reading, row=None):
    if reading and reading["outcome"] == "complete":
        extra = axiom_note(reading)
        note = f"<p>{_text(extra)}</p>" if extra else ""
        if row and not row.get("key") and reading == row.get("alternate"):
            return ("<p>The catalog read the file at the ontology IRI and any imports of that file. "
                    "This says nothing about the ontology’s quality or consistency.</p>") + note
        if row and _separate_stop(row):
            return ("<p>The catalog read the file at the submitted address and any imports. "
                    "This says nothing about the ontology’s quality or consistency.</p>") + note
        return f'<p>{COMPLETE}</p>' + note
    return ""


def _listed_note(row):
    if not row.get("listed"):
        return ""
    when = ""
    if row.get("listed_at"):
        when = " on " + _date({"checked_at": row["listed_at"]})
    result = row["listed"]
    choice = f"The curator, who decides what the catalog lists, chose it{when}"
    if not row.get("identity_notice") and (result["outcome"] == "complete" or _limitation(result)):
        choice += " as the reference for later checks"
    else:
        choice += f" with the result “{_outcome(result)}”"
    return (f'<p class="muted">The listed reading was made on {_date(result)}. '
            f'{choice}. The choice does not endorse the ontology.</p>')


def _simulation(row):
    if row.get("simulated"):
        return ('<p class="notice">The ontology files, addresses, dates and check scenarios are invented. '
                'The header reader ran on the example files. It looks for identifiers and imports. '
                'The axiom reports are simulated. '
                '“Complete as read” describes the simulated result in this preview.</p>')
    if row.get("practice"):
        return '<p class="notice">This practice submission is excluded from the catalog count.</p>'
    return ""


def _practice(row):
    if row.get("simulated"):
        return "Practice · Simulated axiom report · "
    return "Practice · " if row.get("practice") else ""


def _withdrawn(row):
    return row.get("status") == "withdrawn"


def _withdrawal(row):
    if not _withdrawn(row):
        return ""
    return ('<aside class="notice warning"><h2>Withdrawn listing</h2>'
            f'<p>{_value(row["withdrawn_reason"])}</p>'
            '<p>The catalog no longer checks this listing. Its earlier readings remain available below.</p></aside>')


def _event_reason(event):
    if event.get("code") == "axiom-guessed":
        # The compact history does not distinguish a guess from a missing declaration.
        return ANNOTATION_LIMIT
    if event.get("code") == "run-limit":
        return RUN_ENDED
    # The history code does not distinguish the per-file and total limits.
    if event.get("code") == "too-large":
        return explain("too-large")["cause"]
    return event.get("reason")


def _event_words(event, retained):
    """Use the detail of this exact reading only. Compact events do not keep response details."""
    reading = retained.get(event.get("reading_sha256"))
    code = event.get("code")
    outcome, reason = _outcome(event), _event_reason(event)
    if reading and code == (reading.get("stop") or {}).get("code"):
        if code == "answer-not-read":
            doc = _stopped_document(reading, reading["stop"])
            outcome, reason = _outcome(reading), explain(code, detail=doc.get("detail"))["cause"]
        if code == "axiom-parse" and reading["stop"]["cause"] == ONLY_TOGETHER:
            outcome, reason = _outcome(reading), ONLY_TOGETHER
    if event.get("axiom_code") != code and event.get("axiom_reason"):
        reason = " ".join(filter(None, (reason, event["axiom_reason"])))
    return outcome, reason


def _code_label(check):
    """The outcome describes the reading. History's read flag says whether it supports comparison."""
    return "Limitation code" if check.get("outcome") == "incomplete" else "Stop code"


def _event_summary(row, event, ordinal, retained):
    from .register import address_at

    outcome, reason = _event_words(event, retained)
    if not reason:
        if event["outcome"] == "complete":
            reason = COMPLETE
        elif event.get("code"):
            reason = f'The check recorded the {_code_label(event).lower()} {event["code"]}.'
    summary = f'{outcome} · {_date(event)}'
    if row.get("moves"):
        summary += f'<br>Address for this check · {_value(address_at(row, ordinal))}'
    if reason:
        summary += f'<br>{_text(reason)}'
    return (f'{summary} <a href="#check-{ordinal}">Evidence for check {ordinal}</a>')


def _timeline(row, retained):
    events = row.get("history", [])
    if len(events) < 2:
        return ""
    entries = []
    for ordinal, event in reversed(list(enumerate(events, 1))):
        entries.append(f'<li>{_event_summary(row, event, ordinal, retained)}</li>')
    return (f'<details><summary>Recorded listing checks, newest first ({len(events)})</summary>'
            f'<ol>{"".join(entries)}</ol></details>')


def _import_facts(event, retained):
    if earlier := event.get("imports_as_in"):
        return _fact("Recorded import details", f'The same record as at <a href="#check-{earlier}">check {earlier}</a>.')
    imports = event.get("imports")
    if "documents" in event and "reading_sha256" not in event:
        imports = [dict(doc, header_read=bool(doc.get("syntax"))) for doc in event["documents"][1:]]
    if imports is None:
        # An old line can use a full reading only if its exact digest matches.
        check = retained.get(event.get("reading_sha256"))
        if not check:
            return _fact("Imported files", "This earlier check record did not keep individual import details.")
        imports = [dict(doc, header_read=bool(doc.get("syntax"))) for doc in check["documents"][1:]]
    if not imports:
        return _fact("Imported files", "No import request recorded.")
    facts = []
    for i, doc in enumerate(imports, 1):
        version = _value(doc["version_iri"]) if doc.get("version_iri") else (
            "None recorded" if doc.get("header_read") else "Unknown. No header reading.")
        checksum = _value(doc["sha256"]) if doc.get("sha256") else "No complete file confirmed."
        details = _requested(doc)
        if doc.get("status") is not None:
            details += f'<br>HTTP status · {_value(doc["status"])}'
        if code := doc.get("code") or (doc.get("stop") or {}).get("code"):
            details += f'<br>Stop code · {_value(code)}'
        if doc.get("ontology_iri"):
            details += f'<br>Ontology IRI as read · {_value(doc["ontology_iri"])}'
        facts.append(_fact(f"Imported file {i}", f'{details}<br>Version IRI as read · {version}'
                           f'<br>SHA-256 · {checksum}'))
    return "".join(facts)


def _retained_readings(row):
    retained = {}
    if any(event.get("code") in ("answer-not-read", "axiom-parse")
           or ("imports" not in event and "imports_as_in" not in event) for event in row.get("history", [])):
        for field in ("listed", "last_successful", "latest", "alternate", "submitted"):
            reading = row.get(field)
            if reading and "documents" in reading:
                retained[digest(reading)] = reading
    return retained


def _event_evidence(row, retained):
    from .register import address_at

    events = row.get("history", [])
    if len(events) < 2:
        return ""
    sections = []
    for ordinal, event in reversed(list(enumerate(events, 1))):
        outcome, reason = _event_words(event, retained)
        facts = [_fact("Outcome", outcome)]
        if row.get("moves"):
            facts.append(_fact("Address for this check", _value(address_at(row, ordinal))))
        for field, label in (("reason", "What happened"), ("status", "HTTP status"),
                             ("code", _code_label(event)), ("ontology_iri", "Main file ontology IRI as read"),
                             ("version_iri", "Main file version IRI as read"),
                             ("root_sha256", "Main file SHA-256"),
                             ("reading_sha256", "SHA-256 of this check’s record")):
            value = reason if field == "reason" else event.get(field)
            if value is not None:
                note = (" This digest changes with the check time, even when the files are the same."
                        if field == "reading_sha256" else "")
                facts.append(_fact(label, _value(value) + note))
        facts.append(_import_facts(event, retained))
        sections.append(f'<details><summary id="check-{ordinal}">Check {ordinal} · {_date(event)}</summary>'
                        f'<dl>{"".join(facts)}</dl></details>')
    return '<h3>Check records</h3>' + "".join(sections)


def _records_import(check, changed):
    # A reference to another event's imports always points back to the earlier, explicit list.
    imports = check["documents"][1:] if "documents" in check else check.get("imports") or ()
    return any(doc["asked"] == changed["asked"] and doc["sha256"] == changed["sha256"] for doc in imports)


def _first_seen(listed, current, events, changed):
    """Compare fingerprints, since older events do not hold the digest of each import."""
    fingerprint = current.get("fingerprint")
    if not events or not fingerprint or fingerprint == listed.get("fingerprint"):
        return f"The catalog saw this change at the check on {_date(current)}"
    known = True
    for event in events:
        if event["checked_at"] > current["checked_at"]:
            break
        if event.get("fingerprint") == fingerprint:
            if changed and known:
                # A combined fingerprint can predate the first separate record of this import.
                if _records_import(event, changed):
                    return f"This listing’s checks first recorded the changed file’s bytes on {_date(event)}"
                first = next((e for e in events if e["checked_at"] <= current["checked_at"]
                              and _records_import(e, changed)), None)
                match = f"The first matching fingerprint for this set of files was on {_date(event)}."
                if first is None:
                    # The retained reading can change each day while the history omits large import lists.
                    return (match + " The match covers all the files together. "
                            "The check history has no separate record of the import’s new digest")
                return (match + " From that match the catalog can infer that the import already had these bytes then. "
                        f"This listing’s first separate record of the import’s new digest is from {_date(first)}")
            return f"The earliest recorded match for this set of files was on {_date(event)}"
        if not listed.get("fingerprint") or event.get("fingerprint") != listed["fingerprint"]:
            known = False
    return f"The catalog saw this change at the check on {_date(current)}"


def _import_change(listed, current, events):
    before, after = listed["documents"], current["documents"]
    old = {doc["asked"]: doc for doc in before[1:]}
    new = {doc["asked"]: doc for doc in after[1:]}
    changed = sorted(address for address in old.keys() & new.keys()
                     if old[address].get("sha256") and new[address].get("sha256")
                     and old[address]["sha256"] != new[address]["sha256"])
    unavailable = sorted(address for address in old.keys() & new.keys()
                         if not old[address].get("sha256") or not new[address].get("sha256"))
    added = sorted(new.keys() - old.keys())
    removed = sorted(old.keys() - new.keys())
    moved = before[0].get("answered") != after[0].get("answered")
    items = []
    for address in changed:
        first = old[address].get("version_iri")
        last = new[address].get("version_iri")
        if not first and not last:
            items.append(f"{_requested(new[address])} · Neither check recorded a version IRI")
            continue
        then = f"version IRI {_value(first)}" if first else "no recorded version IRI"
        now = f"version IRI {_value(last)}" if last else "no version IRI"
        items.append(f"{_requested(new[address])} · The listed copy had {then}. "
                     f"The check on {_date(current)} recorded {now}")
    items.extend(f"New in this check · {_requested(new[a])}" for a in added)
    items.extend(f"Only in the listed reading · {_requested(old[a])}" for a in removed)
    for address in unavailable:
        when = "at listing" if not old[address].get("sha256") else "at the later check"
        items.append(f"{_requested(new[address])} · No copy received {when}. The contents could not be compared")
    subject = "One imported file" if len(items) == 1 and changed else "The imports"
    text = f"{subject} changed since the listed reading of {_date(listed)}"
    if items:
        text += ". " + "<br>".join(items)
    single = new[changed[0]] if len(changed) == len(items) == 1 else None
    text += ". " + _first_seen(listed, current, events, single)
    if moved:
        text += ". The main file has the same bytes but came from a different final address."
    elif listed.get("imports") is not None and listed["imports"] == current.get("imports"):
        text += ". The main file and its list of imports are the same."
    else:
        text += ". The main file has the same bytes."
    return text + " A curator needs to review the imports."


def _separate_stop(row):
    """A failed pre-listing check is separate from daily checks at the entered address."""
    alternate = row.get("alternate")
    if alternate and row.get("listed_address") == row.get("address"):
        return alternate.get("stop")


def _iri_web_page(reading):
    if (reading.get("stop") or {}).get("code") != "web-page":
        return False
    return not _stopped_document(reading, reading["stop"]).get("depth")


def _unrequested_iri(row, reading):
    if reading["stop"]["code"] == "address-query":
        reason = "The ontology IRI contains a query."
    elif reading.get("address_rule") == "scheme":
        reason = "The catalog requests files only over HTTP or HTTPS."
    else:
        reason = reading["stop"]["cause"].replace("The address ", "The ontology IRI ", 1)
    note = next(item for item in limitations(reading, row) if item["code"] == reading["stop"]["code"])
    return " ".join(("The catalog did not request the ontology IRI.", reason, _action(note)))


def _disagreement_advice(reading, conflicts):
    """Several headers may explain a disagreement only if they occur in a file in question."""
    words = explain("reader-disagreement")
    several = [i for i in conflicts if reading["documents"][i].get("other_headers")]
    if not several:
        reports = (reading.get("owl") or {}).get("documents", [])
        indices = reading.get("document_indices", range(len(reports)))
        fields = {"ontology_iri": "the ontology IRI", "version_iri": "the version IRI", "imports": "the imports"}
        differences = {field for i, report in zip(indices, reports, strict=True) if i in conflicts
                       for field in fields if report.get(field) != reading["documents"][i].get(field)}
        if len(differences) == 1:
            words["cause"] = f"The two readers disagree on {fields[differences.pop()]}."
        words["cause"] += " The catalog’s readers may have resolved a relative name differently."
        return words
    if len(several) == 1:
        which = f"Imported file {several[0]}" if several[0] else "The main file"
        clue = f"{which} has several ontology headers."
    else:
        clue = f"{len(several)} of the files where the readers disagree have several ontology headers."
    if any(not reading["documents"][i].get("ontology_iri") for i in several):
        place = "that file" if len(several) == 1 else "at least one of those files"
        clue += f" The header reader did not select a header in {place}."
    else:
        clue += " The readers may have used different headers."
    if len(several) < len(conflicts):
        others = "the other affected file" if len(several) + 1 == len(conflicts) else "the other affected files"
        clue += f" In {others}, the readers may have resolved a relative name differently."
    return dict(words,
                cause=f"{words['cause']} {clue}",
                remedy="The catalog maintainers can compare how the readers handled the headers.",
                actor="The publisher can check which identifiers and imports belong to each ontology.")


def _remedy(stop):
    # Earlier records kept the single-file advice even when all files loaded separately.
    if stop["code"] == "axiom-parse" and stop["cause"] == ONLY_TOGETHER:
        return TOGETHER_REMEDY
    return stop["remedy"]


def _separate_advice(reading, doc):
    """One next step and actor for the issue, the page and the separate check's list."""
    if _address_not_requested(reading):
        return "This is not an error in the ontology.", "Nobody needs to act."
    conflicts = _disagreements(reading)
    stop = _disagreement_advice(reading, conflicts) if conflicts else reading["stop"]
    if stop["code"] == "axiom-guessed":
        stop = explain("axiom-guessed")
    code, status = stop["code"], doc.get("status")
    if code == "status-not-200" and type(status) is int and status >= 500:
        return "The server reported a problem.", "The publisher can check the server."
    if code == "host-not-found" and (doc.get("detail") or {}).get("reason") == "lookup-failed":
        return stop["actor"], ""
    if not doc.get("depth"):
        if code == "web-page":
            return "The publisher can choose whether to serve the ontology file there.", ""
        if code in _ADDRESS_STOPS or code in ("redirect-limit", "redirect-not-accepted"):
            return "The ontology’s publisher can say whether this address should lead to the ontology file.", ""
    elif code == "web-page":
        return IMPORT_WEB, IMPORT_SERVICE
    elif code == "status-not-200" and status != 404:
        return "The publisher can check the import declaration and the server’s response.", ""
    if code == "retry-later":
        return "The server asked the catalog to wait.", "The catalog maintainers can review the pause."
    remedy = _remedy(stop)
    if code == "scope-time":
        remedy = "Review the response times."
    elif code == "timed-out":
        remedy = "Review the time limit."
    elif code == "catalog-error":
        remedy = "Check the service before drawing a conclusion about the file."
    elif code == "too-many-requests" or (code in _CONNECTION_STOPS and remedy.startswith(("Try again", "Repeat "))):
        return stop["actor"], ""
    return remedy, stop["actor"]


def _separate_files(reading, note):
    """A single limitation can concern a whole group, even when its index is null."""
    if note["document_index"] is not None:
        return [note["document_index"]]
    for indices, stop in _set_stops(reading, note["code"]):
        if stop["where"] == note["where"]:
            return indices
    return []


def _separate_label(reading, note, issue):
    files = _separate_files(reading, note)
    labels = []
    for i in files[:3]:
        doc = reading["documents"][i]
        label = f"Imported file {i}" if i else "Requested file at the ontology IRI"
        if doc.get("asked"):
            if issue:
                address = _requested(doc, issue=True)
            else:
                address = _plain(note["asked"] or shown(doc["asked"]))
                if doc.get("query_omitted") or shown(doc["asked"]) != doc["asked"]:
                    address += " · A query was omitted from the recorded address."
            label += " · " + address
        labels.append(label)
    if len(files) > 3:
        labels.append(f"{len(files) - 3} more files on the submission page")
    return " · ".join(labels)


def separate_result(row, *, issue=True):
    """Summarize the separate check on cards and issues without quoting file text."""
    stop = _separate_stop(row)
    if not stop or (not row.get("key") and row["latest"] != row.get("submitted")):
        return ""
    alternate = row["alternate"]
    prefix = ""
    if not row.get("key") and row["latest"]["outcome"] == "complete":
        prefix = "The catalog read the file at the submitted address. "
    if _address_not_requested(alternate):
        return prefix + _unrequested_iri(row, alternate)
    if alternate["outcome"] == "error":
        result = "A catalog error left the separate check at the ontology IRI without a reliable result."
    elif _iri_web_page(alternate):
        result = ("The ontology IRI is the identifier in the submitted file. That identifier returned a web page. "
                  "This alone does not indicate an error in the ontology.")
    elif _outcome(alternate) == "No file received":
        result = "The separate check at the ontology IRI received no ontology file."
    elif _outcome(alternate) == "No complete file confirmed":
        result = "The catalog could not confirm a complete file at the ontology IRI."
    else:
        if _limitation(alternate):
            result = "The separate check at the ontology IRI finished with a limitation."
        elif conflicts := _disagreements(alternate):
            result = ("The separate check at the ontology IRI found a problem. "
                      + _disagreement_advice(alternate, conflicts)["cause"])
        elif _all_read(alternate):
            result = "The separate check at the ontology IRI read every file but found a problem."
        else:
            result = "The separate check at the ontology IRI stopped."
        original = (row.get("submitted") or {}).get("ontology_iri")
        if original and alternate.get("ontology_iri") and alternate["ontology_iri"] != original:
            result += " The file there declares a different ontology identifier."
    # Keep the issue reply, listing opening and card short. The panel has every entry.
    parts = [prefix + result]
    notes = limitations(alternate, row)
    # The collection and one file can stop with the same code. Prefer the
    # deciding stop's own position (None for the collection) before cutting.
    matches = [note for note in notes if note["code"] == stop["code"]]
    if matches:
        position = next((i for i, doc in enumerate(alternate.get("documents", []))
                         if doc.get("stop") == stop), None)
        primary = next((note for note in matches if note["document_index"] == position), matches[0])
        notes.remove(primary)
        notes.insert(0, primary)
    for note in notes[:3]:
        label = _separate_label(alternate, note, issue)
        if label:
            parts.append(label + " ·")
        if note["cause"] not in result:
            parts.append(note["cause"])
        parts.append(_action(note))
    if len(notes) > 3:
        extra = len(notes) - 3
        noun = "limitation" if extra == 1 else "limitations"
        parts.append(f"The submission page gives {extra} more {noun} from this check.")
    if not alternate.get("axiom_stop"):
        parts.append(axiom_note(alternate))
    return " ".join(filter(None, parts))


def _action(note):
    """Keep the separate actor field for the API without repeating a name in prose."""
    remedy, actor = note["remedy"], note["actor"]
    if actor == "The publisher." and "publisher" in remedy.lower():
        return remedy
    if actor.startswith("The publisher") and actor.endswith("."):
        parties = actor[:-1].lower().split(" and ")
        if all(party in remedy.lower() for party in parties):
            return remedy
    if actor == "The catalog maintainers." and "catalog maintainers" in remedy:
        return remedy
    return " ".join(filter(None, (remedy, actor)))


def _only_listed_reading(row, previous):
    if previous != row.get("listed"):
        return False
    # Two checks in the same second can have identical records. Both still
    # count in the history. A newly selected reading can also follow older ones.
    events = row.get("history", [])
    if len(events) < 2:
        return True
    checksum = row.get("decision", {}).get("reading") or digest(previous)
    return sum(e.get("reading_sha256") == checksum for e in events) < 2


def _only_listed_file(row, when):
    from .history import _main_file

    if when != row["listed"]["checked_at"] or has_file(row["latest"]):
        return False
    # A second receipt can share the listed reading's timestamp.
    events = row.get("history", [])
    checksum = row.get("decision", {}).get("reading") or digest(row["listed"])
    start = next((i + 1 for i, e in enumerate(events) if e.get("reading_sha256") == checksum), len(events))
    return _main_file(None, events[start:])[0] is None


def _reader_counts(reading):
    """Compare each import by its address, even when the files arrived in another order."""
    from .evidence import count

    report = reading.get("owl") or {}
    files = report.get("documents", [])
    total = report.get("closure_axioms")
    if (not count(total) or not files or len(files) != len(reading["documents"])
            or not report.get("with_imports") or not report.get("root_alone")):
        return None
    fields = ("axioms", "logical_axioms", "unparsed", "guessed", "guessed_annotations",
              "undeclared_annotations", "file_names")
    counts = {}
    for i, doc in enumerate(files):
        source = reading["documents"][i]
        if any(doc.get(k) != source.get(k) for k in ("ontology_iri", "version_iri")):
            return None
        key = source["asked"] if i else None
        values = tuple(doc.get(field) for field in fields)
        if key in counts or not all(count(value) for value in values):
            return None
        counts[key] = values
    return total, counts


def _main_report(reading):
    reports = (reading.get("owl") or {}).get("documents", [])
    indices = reading.get("document_indices", [0])
    return reports[0] if reports and indices and indices[0] == 0 else {}


def _version_disputed(reading):
    """A different choice of header is not itself a disagreement about the version."""
    report = _main_report(reading)
    if not report:
        return False
    main = reading["documents"][0]
    # Leave the header choice to the readers’ rule. An import dispute alone cannot decide this.
    return (report.get("version_iri") != main.get("version_iri")
            and headers_disagree(dict(report, imports=main.get("imports")), main))


def _format_change(row):
    from .history import _main_file, matches

    before, after = row["listed"], row["latest"]
    if not after or not has_file(after):
        # The comparison may predate the latest attempt. A timestamp alone cannot identify a reading.
        after = row.get("last_successful")
        event = next((e for e in reversed(row.get("history", []))
                      if e.get("received") and _main_file(None, [e])[0]), None)
        if not after or not event or not matches(event, after):
            return ""
    first, second = before.get("syntax"), after.get("syntax")
    version = before.get("version_iri")
    left, right = _main_digest(before), _main_digest(after)
    if (after["checked_at"] != row["compared_at"] or not first or not second or first == second
            or not version or version != after.get("version_iri")
            or not left or not right or left == right
            or _version_disputed(before) or _version_disputed(after)):
        return ""
    text = (f" The file received at this check was in {_text(second)}. The listed copy was in {_text(first)}. "
            f"Both files state the same version IRI, as read · {_value(version)}.")
    counts = _reader_counts(before)
    if counts and counts == _reader_counts(after):
        text += " The axiom reader reported the same counts for both."
    return text


def _change(row):
    from .history import read_otherwise
    from .register import known_iri

    code = row.get("change")
    previous = row.get("last_successful")
    latest = row.get("latest")
    separate = _separate_stop(row)
    if code is None:
        return ""
    collision = row.get("identity_notice")
    difference = read_otherwise(row) if row["listed"].get("readers") and (latest or {}).get("readers") else ""
    if code in ("main-unchanged", "read-since-listing", "root") and row.get("compared_at"):
        when = row["compared_at"]
        stamp = _date({"checked_at": when})
        if code == "root":
            # A different interpretation of the version IRI can also give 'root' for identical bytes.
            version = (previous and when == previous["checked_at"]
                       and _main_digest(previous) == _main_digest(row["listed"])
                       and previous.get("version_iri") != row["listed"].get("version_iri"))
            finding = ("The recorded version IRI changed." if version
                       else "The catalog received different bytes from those in the listed reading.")
            if not version:
                finding += _format_change(row)
            text = f"Main file · {stamp}<br>{finding}"
            if not collision:
                text += " A curator needs to review the change."
        elif code == "read-since-listing":
            text = (f"Check on {stamp}<br>The main file matched the listed copy. "
                    "Both readers read the files at that check. A curator can review the result.")
        elif _only_listed_reading(row, latest):
            text = "This is the listed reading. There is no later check to compare with it."
        elif _only_listed_file(row, when):
            text = "No later check has received the main file."
        else:
            text = (f"Main file · {stamp}<br>The bytes matched the listed copy. "
                    "This comparison covers the main file alone.")
    elif code == "identity" and not known_iri(row) and latest.get("ontology_iri"):
        text = "The listed reading recorded no ontology IRI."
        if not collision:
            text += " A curator can review the new identifier."
    else:
        text = (_import_change(row["listed"], previous, row.get("history", []))
                if code == "imports" else CHANGES[code])
    incomplete = previous and previous.get("outcome") == "incomplete"
    label = "Last successful check" + (" · Incomplete as read" if incomplete else "")
    heading = f"{label} · {_date(previous)}" if previous else ""
    if not previous:
        text += " No successful reading yet."
    elif previous["checked_at"] < row["listed"]["checked_at"]:
        text += f"<br>{heading}<br>This check was before the listed reading."
    elif code == "unchanged" and difference:
        text = heading
    elif code in ("imports", "address", "unchanged") or (code == "root" and not row.get("compared_at")):
        if latest != previous:
            why = {
                "No file received": "The latest attempt received no file, so nothing could be compared.",
                "No complete file confirmed": "The catalog could not confirm that the whole file arrived, "
                                              "so it could not compare the files.",
            }.get(_outcome(latest), "The latest attempt did not give a reliable comparison.")
            if code == "unchanged" and not incomplete:
                if _only_listed_reading(row, previous):
                    text = (f"The last successful check, on {_date(previous)}, produced the listed reading. "
                            "No later check has succeeded yet.")
                else:
                    text = f"At the last successful check, on {_date(previous)}, the files matched the listed reading."
            else:
                if code == "unchanged" and _only_listed_reading(row, previous):
                    text = "This check produced the listed reading. No later check has succeeded yet."
                text = f"{heading}<br>{text}"
            text = f"{why} {text}"
        else:
            if code == "unchanged" and _only_listed_reading(row, previous):
                text = ("This is the listed reading. No later check is recorded, "
                        "so there is no later reading to compare with it.")
            elif separate and code == "unchanged":
                text = "The file at the submitted address matched the listed reading."
            text = f'{heading}<br>{text}'
            if (not separate and not collision and code == "unchanged"
                    and latest["outcome"] == "complete" and not latest.get("stop")):
                text += " Nobody needs to act."
    elif incomplete:
        text += f"<br>{heading}"
    if difference:
        text += ("<br>For at least one file, the latest check and the listed reading give different results "
                 "for the same bytes at the same final address.")
        if difference == "unnamed":
            text += " At least one reading did not record every reader version."
        else:
            text += " The catalog used different reader settings or versions."
        text += " A curator can compare the reader settings in the evidence."
    if collision:
        text += (f'<br>The latest check found the ontology IRI {_value(latest["ontology_iri"])}. '
                 f'{_text(collision)} The listed reading stays in place.')
    elif code == "identity" and latest.get("ontology_iri"):
        text += f'<br>The latest check found the ontology IRI {_value(latest["ontology_iri"])}.'
    elif not row["listed"].get("syntax") and latest.get("ontology_iri"):
        text += (f'<br>The listed check could not read the header. The latest check found the ontology IRI '
                 f'{_value(latest["ontology_iri"])}. Before replacing the listed reading, '
                 'a curator needs to check whether this identifier belongs to another entry.')
    if separate:
        text += f'<br>At submission · {_date(row["alternate"])}<br>{_text(separate_result(row, issue=False))}'
    return f"<p>{text}</p>"


def _anchor(title):
    return "evidence-" + title.lower().replace(" ", "-")


def _reading_card(title, reading, listed_iri=None):
    warning = " warning" if reading and reading.get("stop") else ""
    limited = title == "Last successful reading" and reading and reading.get("outcome") == "incomplete"
    label = f"{title} · Incomplete as read" if limited else title
    parts = [f'<article class="panel{warning}"><h3>{label}</h3>']
    if reading:
        parts.append(f"<p>{_date(reading)}</p>")
        if not limited:
            parts.append(f"<p><strong>{_outcome(reading)}</strong></p>")
        if reading.get("ontology_iri"):
            if title != "Listed reading" and reading["ontology_iri"] != listed_iri:
                parts.append(f'<p><span class="label">Ontology IRI as read</span><br>{_value(reading["ontology_iri"])}</p>')
            version = _value(reading["version_iri"]) if reading.get("version_iri") else "No version identifier recorded"
            parts.append(f'<p><span class="label">Main file version as read</span><br>{version}</p>')
        parts.append(f'<p><a href="#{_anchor(title)}">Evidence for this {title.lower()}</a></p>')
    else:
        parts.append("<p>No successful reading yet.</p>")
    return "".join(parts) + "</article>"


def _all_read(reading):
    """A completed read can still leave a disagreement or no usable axioms."""
    return (reading.get("stop") or {}).get("where", "").startswith("The check read every file")


def _limitation(reading):
    if (reading.get("outcome") != "incomplete" or
            (reading.get("stop") or {}).get("code") not in ("axiom-guessed", "axiom-unparsed")):
        return False
    return successful(reading, reading["ontology_iri"])


def _disagreements(reading):
    """A reported axiom limitation can hide a disagreement in the same reading."""
    code = (reading.get("stop") or {}).get("code")
    if code not in ("axiom-guessed", "axiom-unparsed", "reader-disagreement"):
        return set()
    return conflicts_in(reading)


def _import_was_read(events, event, address):
    # A line can name the earlier one that holds the same list.
    earlier = event.get("imports_as_in")
    imports = (events[earlier - 1] if earlier else event).get("imports", [])
    return any(d.get("asked") == address and not d.get("query_omitted")
               and d.get("sha256") and d.get("header_read") for d in imports)


def _prior_file(row, reading, doc):
    """A digest alone could be the hash of an empty response or an HTML page."""
    from .register import address_at

    address = doc.get("asked")
    if not address or doc.get("query_omitted"):
        return None
    earlier = []
    for key in ("listed", "last_successful", "submitted", "alternate"):
        check = row.get(key)
        if not check:
            continue
        for i, old in enumerate(check.get("documents", [])):
            if (old.get("asked") == address and old.get("sha256") and not old.get("query_omitted")
                    and (has_file(check) if i == 0 else old.get("syntax"))):
                earlier.append(check)
                break
    if doc.get("depth"):
        events = row.get("history", [])
        earlier.extend(e for e in events if _import_was_read(events, e, address))
    elif row.get("listed_address"):
        earlier.extend(e for n, e in enumerate(row.get("history", []), 1)
                       if target(address_at(row, n)) == address and e.get("read") and e.get("root_sha256"))
    return max((r for r in earlier if r["checked_at"] < reading["checked_at"]),
               key=lambda r: r["checked_at"], default=None)


def _at_ontology_iri(row, reading):
    """The separate IRI request can also become the address for later checks."""
    from .register import known_iri

    if reading == row.get("alternate"):
        return True
    if reading == row.get("submitted") or not row.get("listed_address"):
        return False
    if row.get("moves"):
        docs = reading.get("documents")
        if docs and docs[0].get("query_omitted"):
            return False
        asked = docs[0].get("asked") if docs else row["listed_address"]
        return bool(asked) and target(asked) == target(known_iri(row) or "")
    if reading.get("documents"):
        asked = reading["documents"][0].get("asked")
        if asked == target(row.get("address") or ""):
            return False
    return row["listed_address"] != row.get("address")


_ADDRESS_STOPS = {"address-not-accepted", "address-query", "host-not-found",
                  "host-not-public", "web-page", "status-not-200"}
_CONNECTION_STOPS = {"connect-failed", "tls-failed", "answer-not-read", "body-cut"}


def _stopped_document(reading, stop):
    docs = reading.get("documents", [])
    # Some earlier readings only identify a failed transfer at the top level.
    # Never attribute an unlocated import stop to a successful main request.
    root = docs[0] if docs and not docs[0].get("sha256") else {}
    return next((d for d in docs if d.get("stop") == stop), root)


def _stop_words(stop, row, reading, doc, limitation=False):
    """Give the page and issue a subject appropriate to the actual request."""
    code, status = stop.get("code"), doc.get("status")
    imported = bool(doc.get("depth"))
    documents = reading.get("documents", [])
    position = next((i for i, item in enumerate(documents) if item is doc), None)
    primary = stop == reading.get("stop")
    if ((code == "status-not-200" and type(status) is int and status > 200)
            or code in _CONNECTION_STOPS or code in ("too-many-requests", "header-reader-stop", "retry-later",
                                                     "host-not-found", "host-not-public", "web-page")):
        detail = ({"retry_after_seconds": doc.get("retry_after_seconds")}
                  if code == "too-many-requests" else doc.get("detail"))
        stop = explain(code, status=status, imported=imported, detail=detail,
                       redirected=bool(doc.get("hops") and not doc.get("answered")))
    if code == "axiom-guessed":
        stop = dict(explain(code), where=stop["where"])
    where, cause = stop["where"], stop["cause"]
    remedy, actor = _remedy(stop), stop["actor"]
    conflicts = _disagreements(reading) if primary else set()
    if primary and not doc:
        if groups := _set_stops(reading, code, addresses=False):
            detail = groups[0][1]
            where, cause = detail["where"], detail["cause"]
            for _, other in groups[1:]:
                cause += f' {other["where"]} {other["cause"]}'
            if code == "axiom-parse":
                remedy = detail["remedy"]
        else:
            where = report_location(reading, addresses=False) or where.replace("the submitted file", "the main file")
    if code == "reader-disagreement" or conflicts:
        if conflicts:
            where = finding_where(conflicts, documents, all_read=_all_read(reading), addresses=False)
        disagreement = _disagreement_advice(reading, conflicts)
        cause = disagreement["cause"]
        remedy, actor = disagreement["remedy"], disagreement["actor"]
    if code == "too-large":
        # Keep the recorded cause, which distinguishes the file limit from the total limit.
        where = explain(code, imported=imported)["where"]
    if code == "empty-ontology":
        remedy, actor = "The publisher can check whether the file was meant to contain only a header.", ""
    if where in ("The check stopped before a file arrived.", "The check stopped before an imported file arrived."):
        where = ("The catalog did not receive an imported file." if imported
                 else "The catalog received no ontology file.")
    if position is not None and doc.get("stop") and code not in ("run-limit", "catalog-error"):
        # The address appears beside the file label. Keep it out of prose, especially on GitHub.
        where = at_document(stop, doc, position, addresses=False)["where"]
    if limitation and not where.startswith("The check read every file"):
        where = "Both readers finished, with a limitation."
    if _address_not_requested(reading):
        where = "The catalog made no request."
    if code == "run-limit":
        # The saved words are part of the validated reading. An interrupted run has the same code.
        where = "The catalog made no request."
        cause = RUN_ENDED + " This says nothing about the file or its address."
        if _withdrawn(row):
            remedy = "The catalog no longer checks this withdrawn listing."
            actor = "Nobody needs to act on the missed check."
        else:
            remedy = "The listing remains on the schedule for daily checks."
            actor = "Nobody needs to act: the next daily check asks for this file again."
    if code == "catalog-error":
        where = "This attempt gives no reliable result about the file."
    if code == "answer-not-read" and (doc.get("detail") or {}).get("rule") == "no-answer":
        remedy = "If this happens again, the catalog maintainers can check the connection with the publisher."
        actor = ""
    if (code == "host-not-found" and (doc.get("detail") or {}).get("reason") == "no-address"
            and not imported and not doc.get("hops") and not row.get("key")):
        remedy = "Check the spelling of the host name in the submitted address."
        actor = "If the address is wrong, the submitter can send a new form with the correct address."
    if code == "web-page":
        cause = "The reader recognized HTML, the format used for web pages, in the response."
        if doc.get("media_type") == "application/octet-stream":
            cause += " The server used the general file label application/octet-stream."
    transient = (code == "host-not-found" and (doc.get("detail") or {}).get("reason") == "lookup-failed"
                 or code == "status-not-200" and type(status) is int and status >= 500)
    if not imported and _at_ontology_iri(row, reading):
        where = where.replace("examining the main file", "examining the file at the ontology IRI")
        where = where.replace("found this in the main file", "found this in the file at the ontology IRI")
        if where in ("The catalog received no ontology file.", "The catalog did not receive the main file."):
            where = "The catalog received no ontology file at the ontology IRI."
        elif code in ("body-cut", "too-large", "answer-not-read"):
            where = "The check stopped while requesting the file at the ontology IRI."
        if code == "address-query":
            cause = "The ontology IRI contains a query."
        if code in _ADDRESS_STOPS and not transient:
            remedy = "The ontology’s publisher can say whether this address should lead to the ontology file."
            if code == "web-page":
                remedy = ("A web page there is not by itself an error in the ontology. "
                          "If the publisher wants this address to return the ontology file, "
                          "the publisher can change what it returns.")
            actor = ""
    elif not imported and row.get("moves") and reading.get("documents"):
        main = reading["documents"][0]
        if not main.get("query_omitted") and main.get("asked") == target(row["listed_address"]):
            where = where.replace("examining the main file", "examining the file at the listing address")
            where = where.replace("found this in the main file", "found this in the file at the listing address")
    if (not imported and not transient and code in _ADDRESS_STOPS
            and row.get("moves") and row.get("listed_address") != row.get("address")
            and reading is not row.get("submitted") and reading is not row.get("retry_submitted")
            and not _at_ontology_iri(row, reading)):
        remedy = "The publisher can check whether this address should lead to the ontology file."
        actor = ""
    prior = _prior_file(row, reading, doc) if code in _ADDRESS_STOPS else None
    # Reopening a duplicate cannot request another check. Keep the publisher's remedy.
    if prior and not transient and not row.get("duplicate_of"):
        events = row.get("history", [])
        before = events[-2] if len(events) >= 2 else {}
        once = (_import_was_read(events, before, doc["asked"]) if imported else before.get("read"))
        if (once and code == "status-not-200" and status == 404 and not reading.get("axiom_stop")
                and reading is row.get("latest") and row.get("key") and not _withdrawn(row)
                and row.get("change") == "unchanged" and not _separate_stop(row)
                and before.get("read") and before.get("outcome") == "complete"
                and "ontology_iri" in before and before["ontology_iri"] == row["listed"].get("ontology_iri")
                and not any(d is not doc and d.get("stop") for d in reading["documents"])):
            remedy = ("Nobody needs to act yet. If the next check also finds no file, "
                      "you can ask the catalog maintainers to check the address with the publisher. "
                      "See About to request a review.")
            actor = ""
        else:
            when = "If this continues" if row.get("key") else "If another check also fails"
            remedy, actor = f"{when}, the catalog maintainers can check the response with the publisher.", ""
    if imported and code == "web-page":
        remedy, actor = IMPORT_WEB, IMPORT_SERVICE
    # After a JSON round trip the same reading can be present under several keys.
    alternate = reading == row.get("alternate")
    repeated = (row.get("key") and not _withdrawn(row)
                and row.get("listed_address") == (row.get("submitted") or {}).get("ontology_iri"))
    if code == "retry-later":
        if _separate_stop(row) and alternate:
            remedy, actor = "The server asked the catalog to wait.", "The catalog maintainers can review the pause."
        else:
            actor = "Nobody needs to act during the pause. The server asked the catalog to wait."
            if row.get("key") and not _withdrawn(row) and reading == row.get("latest"):
                remedy = "The catalog will check again after the pause."
    # A group's corrected location may differ from the saved stop's location.
    if (alternate and (primary or (not doc and code == (reading.get("stop") or {}).get("code")))
            and not _iri_web_page(reading)
            and (_address_not_requested(reading) or (code == "scope-time" and not repeated)
                 or (row.get("key") and _separate_stop(row)))):
        remedy, actor = _separate_advice(reading, doc)
    if code == "axiom-unparsed" and any(
            documents[i].get("syntax") == "OWL/XML" and report.get("unparsed")
            for i, report in _file_limits(reading)):
        # The saved generic step is for RDF. Each affected file gets its
        # own step alongside the count.
        remedy, actor = "", ""
    return where, cause, prior, remedy, actor


def _paused(reading, doc):
    """Tell whether a server asked for a pause. HTTP 503 can do so too, and a pause can lack a named end."""
    delay = doc.get("retry_after_seconds")
    return reading["stop"]["code"] == "retry-later" or (type(delay) is int and delay > 0)


def _retry_advice(row):
    if row.get("key") or not row.get("address"):
        return ""
    latest = row["latest"]
    if _limitation(latest):
        return ""
    doc = _stopped_document(latest, latest["stop"])
    wait = "wait six hours after this check."
    if _paused(latest, doc):
        wait = "wait at least six hours and until the server’s pause is over."
        if (latest["stop"]["code"] == "retry-later" and not doc.get("depth")
                and not doc.get("hops") and doc.get("asked") == target(row["address"])):
            # No server was asked. Only the pause counts, and the catalog's own record of it can end earlier.
            wait = ("wait until the server’s pause is over. If you reopen the issue too early, "
                    "the catalog answers with the time of the next check.")
    return ("The catalog does not automatically retry unlisted submissions. "
            f"To retry the same address, {wait} Whoever opened the GitHub issue can then close and reopen it.")


def attempt_outcome(row):
    reading = row.get("latest")
    outcome = _outcome(reading)
    if row.get("retry_submitted") or (reading and not row.get("key") and reading == row.get("alternate")):
        return outcome + " at the ontology IRI"
    return outcome


def _kept_after_fault(row):
    """The check at the submitted address failed. Its header can differ from the saved pair."""
    return (not row.get("key") and not row.get("retry_submitted") and step_lost(row["latest"])
            and row["latest"] not in (row.get("submitted"), row.get("alternate")))


def address_change(row, *, notice=""):
    if row.get("key") or _kept_after_fault(row):
        return ""
    if row.get("previous_iri_stop_at"):
        return ("After two checks at the ontology IRI gave no usable header, the candidate address for listing "
                "changed to the submitted address.")
    iri = row["latest"]["ontology_iri"]
    listed = row.get("listed_address") or row["address"]
    if iri and listed != row["address"] and target(listed) != target(iri):
        difference = "The file at the ontology IRI writes that IRI another way than the submitted file."
        if notice:
            return difference
        return (difference + " The daily check would ask for the submitted file’s spelling. "
                "The IRI as the file there writes it can be submitted instead.")
    return ""


def _has_counted_step(reading, stop):
    """The per-file counts already give the action for this stop, even at zero axioms."""
    if stop.get("code") not in ("axiom-unparsed", "axiom-guessed") or _disagreements(reading):
        return False
    return any(r.get("axioms") is not None and
               (r.get("unparsed") if stop["code"] == "axiom-unparsed" else _properties(r))
               for r in (reading.get("owl") or {}).get("documents", []))


def _check_advice(row, reading, *, issue):
    stop = reading["stop"]
    where, cause, prior, remedy, actor = _stop_words(
        stop, row, reading, _stopped_document(reading, stop), _limitation(reading))
    show = _plain if issue else _text
    parts = []
    # A duplicate has no evidence panel. Use the same file numbers as the waiting page.
    docs = reading.get("documents", [])
    affected = _affected_indices(reading)
    if heading := _step_heading(reading):
        parts.append(heading + " ·")
    elif docs and (0 in affected or not affected) and docs[0].get("asked"):
        parts.append("Main file · " + _requested(docs[0], issue=issue))
    imports = sorted(i for i in affected if i and docs[i].get("asked"))
    shorten = issue and len(imports) > 3 and not _set_stop(reading, stop["code"])
    for i in imports[:3] if shorten else imports:
        address = _requested(docs[i], issue=issue)
        parts.append(f"Imported file {i} · {address.rstrip('.')}.")
    if shorten:
        parts.append(f"Other affected imports · {len(imports) - 3}.")
    parts.extend((show(where), show(cause)))
    if prior:
        then = _text(prior["checked_at"]) if issue else _date(prior)
        now = _text(reading["checked_at"]) if issue else _date(reading)
        parts.append(f"This address returned a file on {then}. The result changed on {now}.")
    if not _has_counted_step(reading, stop):
        parts.extend(show(word) for word in (remedy, actor) if word)
    if more := _other_findings(row, reading, issue=issue, inline=True):
        parts.append(more)
    if note := axiom_note(reading):
        parts.append("Axiom check · " + show(note))
    return " ".join(parts)


def _submission_context(row, *, issue=False):
    if _kept_after_fault(row):
        return ("The axiom check stopped at the submitted address. The catalog kept the earlier reading "
                "as evidence. A new check is needed before a curator can list this submission.")
    retry = row.get("retry_submitted")
    if retry:
        first = "The catalog read the file at the submitted address."
        if retry.get("stop"):
            if _limitation(retry):
                first = "The catalog read the submitted file with a limitation."
            elif _all_read(retry):
                first = "The submitted file arrived. Both readers finished."
            else:
                first = "The file at the submitted address arrived, but its check also stopped."
            first += " " + _check_advice(row, retry, issue=issue)
        latest = row["latest"]
        if step_lost(latest):
            return (f"{first} The axiom check stopped at the ontology IRI. The catalog kept the earlier reading "
                    "there. This does not count as a failed request at that address. The curator needs "
                    "a new check to use the label ‘listed’.")
        if latest["stop"]["code"] == "retry-later":
            paused = ("A server pause prevented the next request after a redirect."
                      if latest["documents"] and latest["documents"][0]["hops"]
                      else "A server pause prevented a request at the ontology IRI.")
            return (f"{first} {paused} The catalog kept that address. "
                    "This pause does not count as a failed request.")
        return (first + " The check at the previously chosen ontology IRI stopped. "
                "The catalog kept that address for the label ‘listed’. If the next check also fails there, "
                "that label can use the submitted address if its file arrives.")
    submitted = row.get("submitted") or {}
    iri = submitted.get("ontology_iri")
    latest = row["latest"]
    if (row.get("key") or not iri or not latest.get("stop") or latest != row.get("alternate")
            or latest.get("ontology_iri") != iri or row.get("listed_address") != iri):
        return ""
    if submitted["outcome"] == "complete":
        first = "The catalog read the submitted file completely."
    elif _limitation(submitted):
        first = "The catalog read the submitted file with a limitation."
    else:
        first = f"At the submitted address the result was “{_outcome(submitted)}”."
    return (first + " This result concerns the file at the ontology IRI, the identifier in the submitted file. "
            "The catalog would check that address if a curator listed this submission with the label ‘listed’.")


def _property_names(report):
    """Take only complete property IRIs, never an omitted name or a guess about another entity type."""
    names = list(report.get("undeclared_examples", []))
    for example in report.get("guessed_examples", []):
        name, _, kind = example.rpartition(" as ")
        if kind == "OWLAnnotationProperty":
            names.append(name)
    for name in names:
        if name.startswith("<") and name.endswith(">"):
            name = name[1:-1]
        if name.endswith("…"):
            continue
        try:
            _name(name)
        except ValueError:
            continue
        yield name


def _limitation_file(doc, index, *, issue, listed, page):
    label = f"Imported file {index}" if index else "Main file"
    # Use the actual filename when a title is unavailable. Never infer a title from an IRI.
    answered = _without_query(doc.get("answered"))
    filename = urlsplit(answered or "").path.rsplit("/", 1)[-1]
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,119}\.(?:ttl|owl|rdf|xml)", filename, re.I):
        filename = ""
    title = doc.get("title") if listed and not issue else None
    if title == WITHHELD:
        title = None
    if issue:
        heading = label
        shown = f"`{filename}`" if filename else ""
    else:
        heading = (f'<a href="{page}#evidence-latest-attempt-file-{index}">{label}</a>'
                   if page is not None else f"<strong>{label}</strong>")
        shown = _value(title or filename) if title or filename else ""
    address = _requested(doc, issue=issue)
    if answered and answered != _without_query(doc["asked"]):
        if filename and not title:
            return f"{heading} · Requested {address} · File name after redirect {shown}"
        address = "Requested " + address
    return " · ".join(filter(None, (heading, shown, address)))


def _properties(report):
    return (report.get("undeclared_annotations") or 0) + (report.get("guessed_annotations") or 0)


_ALONE = "The axiom reader counted this file alone, without its imports."
_RECHECK = "Check which imports were available and repeat the check with the full set before asking for changes."
_MAINTAINERS = "The catalog maintainers can do this."


def _file_action(publisher, statements, count, *, xml=False):
    if xml:
        return (f"{publisher} can check the OWL/XML spelling and structure. "
                "The catalog maintainers can check how the reader handled the statements it left unread.")
    if statements:
        return (f"{publisher} can check the unread statements and the declarations they depend on. "
                "The catalog maintainers can check how the reader interpreted the file.")
    noun, pronoun = ("the property", "it") if count == 1 else ("the properties", "them")
    return (f"{publisher} can check the reader’s interpretation. "
            f"If it is correct, the publisher can declare {noun} in that file "
            f"or import a file that declares {pronoun}.")


_XML_UNIT = "An unread OWL/XML statement is one the catalog could not read as written."


def _tag_count(report):
    return " The count includes the opening tag once." if report.get("unparsed_includes_opening_tag") is True else ""


_WHOLE_XML = ("The statement count covers the whole file. "
              "The axiom reader then stopped without recording an axiom count.")


def _count_sentences(doc, report, together):
    parts = []
    if count := report.get("unparsed"):
        axioms = report["axioms"]
        unit = "OWL/XML" if doc.get("syntax") == "OWL/XML" else "RDF"
        left = f"1 {unit} statement" if count == 1 else f"{count} {unit} statements"
        if axioms is None and report.get("unparsed_covers_file") is False:
            text = f"Before it stopped, the catalog left {left} unread. The count covers only that part of the file."
        elif axioms is None:
            text = f"The catalog left {left} unread."
            if report.get("unparsed_covers_file") is True:
                text += " " + _WHOLE_XML
        else:
            read = "1 axiom" if axioms == 1 else f"{axioms} axioms"
            if unit == "OWL/XML":
                text = f"The axiom reader counted {read} in this file. The XML check left {left} unread."
            else:
                text = f"The axiom reader counted {read} in this file and left {left} unread."
        parts.append(text + (_tag_count(report) if unit == "OWL/XML" else ""))
    missing = report.get("undeclared_annotations") or 0
    guesses = report.get("guessed_annotations") or 0
    if guesses:
        what = ("1 property is an annotation property" if guesses == 1
                else f"{guesses} properties are annotation properties")
        parts.append(f"The reader guessed that {what}.")
    if missing:
        what = "1 annotation property" if missing == 1 else f"{missing} annotation properties"
        verb = "also identified" if guesses else "identified"
        scope = "neither this file nor its imports declare" if together and doc.get("imports") else "this file does not declare"
        parts.append(f"The reader {verb} {what} that {scope}.")
    return parts


def _limitation_opening(row, *, issue=False, page=""):
    """Report unread statements and annotation limits separately, with counts for each file."""
    reading = row["latest"]
    if not _limitation(reading) or _disagreements(reading):
        return ""
    return _report_limits(row, reading, issue=issue, page=page, primary=True)


def _counted_alone(owl, doc, report):
    # A partial OWL/XML check can report unread statements before it has any axiom count.
    return (report.get("axioms") is not None and not owl.get("with_imports")
            and bool(doc.get("imports") or report.get("imports")))


def _recheck(owl, docs, indices):
    code = owl.get("code")
    if code == "axiom-cycle":
        return explain(code)["remedy"]
    if indices is None:
        indices = range(len(owl.get("documents", ())))
    reports = owl["documents"]
    if code == "axiom-parse" and len(reports) > 1 and all(r["axioms"] is not None for r in reports):
        return TOGETHER_REMEDY
    if code == "axiom-scope" and docs and joint_stops(code, docs, owl["documents"], indices, addresses=False):
        return "Review the clashing ontology identities before checking these files together."
    return _RECHECK


def _file_limits(reading):
    """Pair each report with its own file. A stopped OWL/XML check can still record unread statements."""
    docs = reading.get("documents") or []
    reports = (reading.get("owl") or {}).get("documents", [])
    indices = reading.get("document_indices", range(len(reports)))
    for i, report in zip(indices, reports, strict=True):
        if i >= len(docs):
            continue
        if docs[i].get("syntax") == "OWL/XML":
            # Property types are explicit even without a separate declaration.
            report = dict(report, undeclared_annotations=None, guessed_annotations=None)
        elif report.get("axioms") is None:
            continue
        if report.get("unparsed") or _properties(report):
            yield i, report


def _report_limits(row, reading, *, issue=False, page="", primary=False, inline=False):
    docs = reading["documents"]
    affected = list(_file_limits(reading))
    unread = {"OWL/XML" if docs[i].get("syntax") == "OWL/XML" else "RDF"
              for i, report in affected if report.get("unparsed")}
    if not affected or (reading["stop"]["code"] == "axiom-unparsed" and not unread):
        return ""
    listed = not issue and row.get("key") and reading == row.get("listed")
    verb = "loaded" if unread else "read"
    scope = {1: "1 file", 2: "both files"}.get(len(docs), f"all {len(docs)} files")
    lead = f"The catalog {verb} {scope}."
    if unread:
        # Even the short view should locate a file with unread statements.
        affected.sort(key=lambda pair: not pair[1].get("unparsed"))
    if len(affected) > 1:
        lead += f" It found a limitation in {len(affected)} files. The counts apply to each file separately."
    parts = [lead] if primary else []
    # Keep the issue and the home card short even when many imports share the same property.
    limit = 3 if issue or page else len(affected)
    explain_xml = True
    for i, report in affected[:limit]:
        doc = docs[i]
        parts.append(_limitation_file(doc, i, issue=issue, listed=listed, page=page if primary else None))
        together = not _counted_alone(reading["owl"], doc, report)
        if not together:
            parts.append(_ALONE)
        parts.extend(_count_sentences(doc, report, together))
        if explain_xml and doc.get("syntax") == "OWL/XML":
            parts.append(_XML_UNIT)
            explain_xml = False
        missing, guesses = report.get("undeclared_annotations") or 0, report.get("guessed_annotations") or 0
        if listed and (missing or guesses) and not doc.get("local_names"):
            names = list(_property_names(report))
            if names:
                caption = "Property IRI" if missing + guesses == 1 else "Property IRIs from this reading"
                shown = ", ".join(f"<code>{_value(name)}</code>" for name in names[:3])
                more = " · More examples in the evidence." if len(names) > 3 else ""
                parts.append(f"{caption} · {shown}{more}")
    if len(affected) > limit:
        parts.append("The submission’s evidence gives the counts for the remaining files.")
    properties = [(i, r) for i, r in affected if _properties(r)]
    if "RDF" in unread:
        parts.append("An RDF statement is a triple (subject, property, value). "
                     "It can take several triples to express one axiom.")
    if properties:
        parts.append("An annotation property records information such as a title or note.")
        if "RDF" in unread:
            parts.append("The counts do not tell us whether a missing declaration explains an unread statement.")
    for selected, statements in (([(i, r) for i, r in affected if r.get("unparsed")], True), (properties, False)):
        # XML statements are checked in each file even if its imports cannot be loaded.
        whole = [(i, r) for i, r in selected if docs[i].get("syntax") == "OWL/XML"
                 or not _counted_alone(reading["owl"], docs[i], r)]
        if not whole:
            continue
        if len(whole) != len(selected) or any(docs[i].get("syntax") == "OWL/XML" for i, _ in whole):
            for i, r in whole:
                label = f"imported file {i}" if i else "the main file"
                parts.append(_file_action(f"The publisher of {label}", statements, _properties(r),
                                          xml=docs[i].get("syntax") == "OWL/XML"))
            continue
        if len(selected) == 1:
            index, item = selected[0]
            publisher = f"The publisher of imported file {index}" if index else "The publisher of the main file"
        elif statements:
            publisher = "The publisher of each file with unread statements"
        else:
            publisher = "The publisher of each file with an annotation property in question"
        parts.append(_file_action(publisher, statements, sum(_properties(r) for _, r in selected)))
    alone = [docs[i].get("syntax") for i, r in affected if _counted_alone(reading["owl"], docs[i], r)]
    if alone:
        remedy = _recheck(reading["owl"], docs, reading.get("document_indices"))
        # Only XML statements have been checked independently of the imports.
        scope = ("the next step concerns the axiom count. " + remedy
                 if all(syntax == "OWL/XML" for syntax in alone) else remedy[0].lower() + remedy[1:])
        parts.append("For files counted without their imports, " + scope + " " + _MAINTAINERS)
    if inline:
        return " ".join(parts)
    if not primary:
        return "\n\n".join(parts) if issue else "".join(f"<p>{part}</p>" for part in parts)
    if note := axiom_note(reading):
        parts.append(note)
    elif not listed:
        examples = "examples of unread statements" if unread else "property names"
        parts.append(f"The catalog page shows {examples} only for the listed reading.")
    return "\n\n".join(parts) if issue else "".join(f"<p>{part}</p>" for part in parts)


def _reviewable(row):
    """An unsuccessful retry at the chosen IRI cannot select an older file."""
    from .register import can_be_listed
    return not (row.get("key") or row.get("duplicate_of")) and can_be_listed(row)


def _review_step(row, invitation):
    """Approval checks the original reading. Compare the readers and public stop words, never redacted text."""
    from . import evidence

    readers = row["latest"].get("readers")
    stop = row["latest"].get("stop") or {}
    changed = (stop.get("code") == "axiom-parse" and stop.get("cause") == ONLY_TOGETHER
               and stop.get("remedy") != TOGETHER_REMEDY)
    if stop.get("code") == "axiom-guessed":
        current = explain("axiom-guessed")
        changed = any(stop.get(field) != current[field] for field in ("cause", "remedy", "actor"))
    if readers is not None and readers not in ([evidence.HEADER], [evidence.HEADER, evidence.READER]):
        reason = "The recorded reader settings differ from those required for a new listing."
    elif changed:
        reason = "The catalog has changed how it explains this limitation."
    else:
        reason = ""
    if reason:
        return (f"{reason} A curator needs a new check "
                "before listing this submission. Once six hours have passed since the check shown here, "
                "close and reopen the same GitHub issue. A maintainer can also run Intake by hand "
                "with the issue number.")
    if stop and not _limitation(row["latest"]) and (advice := _retry_advice(row)):
        return f"{invitation} Another check is optional. {advice}"
    return invitation


def _progress(reading):
    """Report observed counts separately. A missing count tells us nothing about the number of axioms."""
    if not _main_digest(reading) or not has_file(reading):
        return ""
    docs = reading["documents"]
    reports = (reading.get("owl") or {}).get("documents", [])
    indices = reading.get("document_indices", range(len(reports)))
    counts = {i: report.get("axioms") for i, report in zip(indices, reports, strict=True)}
    words = ["The catalog received the main file."]
    if (count := counts.get(0)) is not None:
        unit = "axiom" if count == 1 else "axioms"
        words.append(f"The axiom reader reported {count} {unit} in that file.")
    elif reading.get("syntax"):
        words.append("The header reader finished. There is no axiom count for the main file.")
    else:
        words.append("The check did not establish the file’s identifiers or imports.")
    if len(docs) > 1:
        read = sum(i > 0 and n is not None for i, n in counts.items())
        if len(docs) == 2:
            words.append("The reader also counted axioms in the imported file." if read
                         else "There is no axiom count for the imported file.")
        elif not read:
            words.append(f"The catalog recorded no axiom counts for the {len(docs) - 1} imports it checked.")
        else:
            words.append(f"The catalog recorded axiom counts for {read} of the {len(docs) - 1} imports it checked.")
    return " ".join(words)


def issue_stop(row, *, notice=""):
    """Give the same advice on GitHub, without quoting titles or examples from the files."""
    reading = row["latest"]
    context = _submission_context(row, issue=True)
    if opening := _limitation_opening(row, issue=True):
        followup = notice or (_review_step(row, LIMITED_REVIEW) if _reviewable(row) else "")
        return "\n\n".join(filter(None, (context, opening, followup)))
    followup = notice or (_review_step(row, REVIEW) if _reviewable(row) else _retry_advice(row))
    return " ".join(filter(None, (context, _progress(reading), _check_advice(row, reading, issue=True), followup)))


def _stop_text(stop, *, row, reading, doc=None, limitation=False, recorded=False):
    if doc is None:
        doc = _stopped_document(reading, stop)
    where, cause, prior, remedy, actor = _stop_words(stop, row, reading, doc, limitation)
    heading = _step_heading(reading) if stop == reading.get("stop") and not doc else ""
    prefix = f"<strong>{heading}</strong> · " if heading else ""
    if recorded:
        # A legacy location may point to the wrong file. Locate it by the
        # evidence today and label the record's own words separately.
        text = f"<p>{prefix}{_text(where)}</p>"
        if stop["code"] == "run-limit":
            # A missed request alone cannot distinguish interruption from timeout.
            return text + f"<p>{_text(cause)}</p>"
        if stop["code"] == "axiom-guessed" and stop["cause"] != explain("axiom-guessed")["cause"]:
            # The old claim that a guess was necessary was withdrawn.
            return text + f"<p>{_text(cause)} The JSON record keeps the earlier wording.</p>"
        text += f'<p><strong>Recorded at this check</strong> · {_text(stop["cause"])}</p>'
    else:
        text = f'<p>{prefix}{_text(where)} {_text(cause)}</p>'
    if prior:
        text += (f'<p>This address returned a file on {_date(prior)}. '
                 f'The catalog cannot tell why the result changed on {_date(reading)}.</p>')
    if recorded:
        # A saved instruction can refer to a different address or an old
        # schedule. Only show it here when still applicable to this file.
        recorded_advice = " ".join((stop["remedy"], stop["actor"]))
        if (remedy or actor) and (_has_counted_step(reading, stop) or (stop["remedy"], stop["actor"]) == (remedy, actor)):
            text += f'<p><strong>Advice recorded at this check</strong> · {_text(recorded_advice)}</p>'
        return text
    if _has_counted_step(reading, stop):
        return text
    action = " ".join(filter(None, (remedy, actor)))
    if not action:
        return text
    optional = (stop.get("code") == "web-page" and not doc.get("depth")
                and _at_ontology_iri(row, reading) and not prior)
    label = "Optional for the publisher" if optional else "Next step"
    return text + f'<p><strong>{label}</strong> · {_text(action)}</p>'


def _header_note(data):
    if data.get("other_headers") and not data.get("ontology_iri"):
        return "The file has several ontology headers. The reader did not select one."
    if data.get("import_note") == "no-header":
        return "The imported file has no ontology header, as read."
    if data.get("other_headers"):
        note = "The file has several ontology headers. The evidence identifies the header used and the others, as read."
        reports = (data.get("owl") or {}).get("documents")
        if data.get("ontology_iri") and reports and reports[0].get("ontology_iri") in data["other_headers"]:
            note += " The axiom reader took another one. So the identifier and version rest on the header reader alone."
        return note
    if data.get("syntax") and not data.get("ontology_iri"):
        return "The file has no ontology header, as read."
    return ""


def _step_heading(reading):
    """Collection limits and reader faults do not belong to an earlier failed document."""
    stop = reading.get("stop") or {}
    if not stop or _stopped_document(reading, stop):
        return ""
    if stop["code"] in ("scope-time", "scope-bytes", "import-limit"):
        return "Collecting the files"
    if stop["code"] in ("axiom-time", "axiom-memory", "axiom-reader-stop"):
        return "Axiom check"
    if stop["code"] == "axiom-cycle" and not _affected_cycle(reading):
        return "Checking the files together"
    return ""


def _affected_indices(reading):
    """Identify only the files of this finding. Additional stops get their own labels."""
    stop, docs = reading["stop"], reading.get("documents", [])
    code = stop["code"]
    if primary := _stopped_document(reading, stop):
        return {i for i, doc in enumerate(docs) if doc is primary}
    if code == "import-limit" and docs:
        return {len(docs) - 1}
    if group := _set_stop(reading, code):
        return set(group[0])
    if _step_heading(reading):
        return set()
    if conflicts := _disagreements(reading):
        return conflicts
    owl = reading.get("owl") or {}
    reports = owl.get("documents", [])
    indices = reading.get("document_indices", range(len(reports)))
    if not reports or any(type(i) is not int or not 0 <= i < len(docs) for i in indices):
        return set()
    return {indices[j] for j in affected(code, owl, [docs[i] for i in indices])}


def _affected_files(reading, evidence_url="#evidence"):
    affected = _affected_indices(reading)
    if not affected:
        return ""
    lines = []
    group = _set_stop(reading, reading["stop"]["code"])
    for i in sorted(affected):
        if evidence_url and evidence_url != "#evidence" and len(lines) >= 3 and not group:
            break
        label = "Main file" if i == 0 else f"Imported file {i}"
        address = _requested(reading["documents"][i])
        lines.append(f"<p><strong>{label}</strong> · {address}</p>")
    more = ""
    if len(affected) > 1 and not group:
        message = "The check stopped for"
        if reading["stop"]["code"] == "axiom-depth":
            message = "The axiom reader gave no count for"
        elif _limitation(reading):
            message = "The reader reported a limitation for"
        elif _all_read(reading):
            message = "The check found a problem in"
        link = f' <a href="{evidence_url}">See the evidence for each file</a>.' if evidence_url else ""
        more = f'<p>{message} {len(affected)} files.{link}</p>'
    return "".join(lines) + more


def _missing_input(reading):
    """A partial set of inputs already explains a failure to load the whole set."""
    docs = reading["documents"]
    available = {doc.get("asked") for doc in docs if doc.get("syntax")}
    return (len(available) < len(docs) or bool(reading.get("not_requested"))
            or any(target(iri) not in available for doc in docs for iri in doc.get("imports", [])))


def _affected_cycle(reading):
    return any(files for files, _ in _set_stops(reading, "axiom-cycle"))


def _set_stop(reading, code):
    """The single saved location and the union of files to link beside it."""
    groups = _set_stops(reading, code)
    if len(groups) < 2:
        return groups[0] if groups else None
    files = sorted(i for group, _ in groups for i in group)
    where = " ".join(note["where"] for _, note in groups)
    return files, dict(explain(code), where=where)


def _set_stops(reading, code, *, addresses=True):
    """Keep separate cycles and separate clashes of identity apart."""
    if code not in ("axiom-cycle", "axiom-scope", "axiom-parse", "axiom-depth", "empty-ontology"):
        return []
    reports = (reading.get("owl") or {}).get("documents", [])
    if not reports:
        return []
    files = list(reading.get("document_indices", range(len(reports))))
    note = explain(code)
    if any(report["axioms"] is None for report in reports):
        if code != "axiom-depth":
            return []
        # Several uncounted files can follow the last successful isolated read.
        # Name the candidates, without claiming that every one reached the limit.
        trailing = affected(code, reading["owl"], [reading["documents"][i] for i in files])
        if len(trailing) < 2:
            return []
        files = [files[i] for i in trailing]
        note["where"] = finding_where(files, reading["documents"], all_read=False,
                                      addresses=addresses, uncertain=True)
        return [(files, note)]
    if groups := joint_stops(code, reading["documents"], reports, files, addresses=addresses):
        return groups
    if code == "axiom-scope" and _missing_input(reading):
        return []
    elif code == "axiom-parse" and len(files) > 1:
        note.update(cause=ONLY_TOGETHER, remedy=TOGETHER_REMEDY)
    note["where"] = finding_where(files, reading["documents"], all_read=code == "empty-ontology",
                                  addresses=addresses)
    return [(files, note)]


def _continued(reading, stop, index=None):
    if stop["code"] == "axiom-parse":
        report = reading.get("owl") or {}
        rows = report.get("documents", [])
        indices = reading.get("document_indices", range(len(rows)))
        # A later attempt can also have failed. parse_failures excludes unreached files.
        return any((index is None or indices[j] == index) and j + 1 < len(rows)
                   for j in parse_failures(report))
    return index is not None and index + 1 < len(reading["documents"])


def _secondary_stops(reading):
    """A first stop at an import can mask a separate problem in the surviving reports."""
    if not reading.get("stop"):
        return
    primary = reading["stop"]["code"]
    owl = reading.get("owl") or {}
    if not owl.get("documents"):
        return
    if primary != "reader-disagreement" and not _disagreements(reading):
        conflicts = conflicts_in(reading)
        if conflicts:
            yield sorted(conflicts), _disagreement_advice(reading, conflicts)
    code = owl.get("code")
    indices = reading.get("document_indices", range(len(owl["documents"])))
    if code in ("axiom-depth", *XML_STOPS):
        for i in parse_failures(owl):
            yield [indices[i]], explain("axiom-parse")
    if code != primary and (groups := _set_stops(reading, code)):
        yield from groups
        return
    if code == "axiom-scope" and _missing_input(reading):
        return
    if code != primary and code in ("axiom-scope", "axiom-cycle", "axiom-depth", "axiom-parse", *XML_STOPS):
        docs = [reading["documents"][i] for i in indices]
        positions = affected(code, owl, docs)
        stop = explain(code)
        yield [indices[i] for i in positions], stop


def limitations(reading, row=None):
    """The build's account of each finding. No part of this list goes into the saved reading."""
    docs = reading.get("documents") or []
    stop = reading.get("stop") or {}
    result = []
    seen = set()

    def add(i, note):
        key = (note["where"] if i is None and note["code"] in ("axiom-cycle", "axiom-scope") else i, note["code"])
        if key in seen:
            return
        seen.add(key)
        asked = docs[i].get("asked") if i is not None else None
        where = note["where"]
        if i == 0 and row and _at_ontology_iri(row, reading):
            where = where.replace("examining the main file", "examining the file at the ontology IRI", 1)
        if i is not None and _continued(reading, note, i) and (
                note["code"] == "axiom-parse" or docs[i].get("stop")):
            where += " The catalog continued checking other files."
        result.append(dict(document_index=i, asked=shown(asked) if asked else None, where=where,
                           **{key: note[key] for key in ("code", "cause", "remedy", "actor")}))

    def advice(note, doc):
        # The page sometimes names the actor in the remedy itself. Keep that
        # sentence intact and identify the same party in the separate field.
        where, cause, _, remedy, actor = _stop_words(note, row or {}, reading, doc)
        if note["code"] == "run-limit" or _address_not_requested(reading):
            note = dict(note, where=where)
        if not actor:
            if remedy.startswith("Nobody"):
                actor = "Nobody needs to act yet."
            elif "maintainers" in remedy:
                actor = "The catalog maintainers."
            elif "publisher" in remedy:
                actor = "The publisher."
            else:
                actor = note["actor"]
        return dict(note, cause=cause, remedy=remedy, actor=actor)

    for i, doc in enumerate(docs):
        if isinstance(doc.get("stop"), dict):
            add(i, at_document(advice(doc["stop"], doc), doc, i))

    owl = reading.get("owl") or {}
    explain_xml = True
    for i, report in _file_limits(reading):
        for code, count in (("axiom-unparsed", report.get("unparsed")), ("axiom-guessed", _properties(report))):
            if not count:
                continue
            statements = code == "axiom-unparsed"
            together = not _counted_alone(owl, docs[i], report)
            details = _count_sentences(docs[i], report, together)
            if report.get("unparsed"):
                details = details[:1] if statements else details[1:]
            publisher = f"The publisher of imported file {i}" if i else "The publisher of the main file"
            if not together:
                details.insert(0, _ALONE)
            xml = docs[i].get("syntax") == "OWL/XML"
            if xml and explain_xml:
                details.append(_XML_UNIT)
                explain_xml = False
            if together or xml:
                remedy = _file_action(publisher, statements, count, xml=xml)
                actor = (publisher + " and the catalog maintainers." if statements else publisher + ".")
            else:
                remedy, actor = _recheck(owl, docs, reading.get("document_indices")), _MAINTAINERS
            add(i, dict(code=code, where=f"The reader reported a limitation in {file_role(i, docs[i])}.",
                        cause=" ".join(details), remedy=remedy, actor=actor))

    if not stop:
        return result
    for i in sorted(conflicts_in(reading)):
        detail = _disagreement_advice(reading, {i})
        add(i, dict(detail, where=f"The readers disagree about {file_role(i, docs[i])}."))

    def reader_problem(files, detail):
        if detail["code"] in ("axiom-cycle", "axiom-scope") or _set_stop(reading, detail["code"]):
            add(files[0] if len(files) == 1 else None, detail)
        elif files:
            for i in files:
                where = finding_where([i], docs, all_read=_all_read(reading))
                add(i, dict(detail, where=where))
        else:
            add(None, detail)

    for files, detail in _secondary_stops(reading):
        reader_problem(files, detail)
    for positions, note in _set_stops(reading, stop["code"]):
        add(positions[0] if len(positions) == 1 else None, advice(note, {}))
    for item in (stop, reading.get("previous_stop"), reading.get("axiom_stop")):
        if not item:
            continue
        # A header timeout and a later exhaustion of the collection budget can share a code.
        budget = item["code"] in ("scope-time", "scope-bytes") and not any(
            doc.get("stop") == item for doc in docs)
        if not budget and any(code == item["code"] for _, code in seen):
            continue
        detail = dict(item)
        if item == stop or item["code"] in _ADDRESS_STOPS or item["code"] == "retry-later":
            detail = advice(item, _stopped_document(reading, item))
        if (item == stop or budget or item["code"] == "import-limit") and not (
                item["code"] == "run-limit" or _address_not_requested(reading)):
            detail["where"] = report_location(dict(reading, stop=item), addresses=True) or item["where"]
        detail["where"] = detail["where"].replace("the submitted file", "the main file")
        if item["code"] in ("axiom-depth", "axiom-parse", *XML_STOPS):
            reader_problem(sorted(_affected_indices(reading)), detail)
        elif item["code"] == "import-limit" and docs:
            add(len(docs) - 1, detail)
        else:
            add(None, detail)
    return result


def _also_found(reading, *, issue=False, short=False, evidence=False):
    parts = []
    for indices, stop in _secondary_stops(reading):
        files = []
        shorten = short and len(indices) > 3 and not _set_stop(reading, stop["code"])
        for i in indices[:3] if shorten else indices:
            name = f"Imported file {i}" if i else "Main file"
            address = _requested(reading["documents"][i], issue=issue)
            files.append(f"{name} · {address}")
        if len(indices) > len(files):
            files.append(f"{len(indices) - len(files)} more files in the evidence")
        place = " · ".join(files) if files else "Checking the files together"
        show = _plain if issue else _text
        if stop["code"] == "axiom-depth" and len(indices) > 1:
            place += " · The record does not identify which file reached the limit."
        fields = ("cause",) if evidence else ("cause", "remedy", "actor")
        parts.append(place + " · " + " ".join(show(stop[k]) for k in fields))
        if stop["code"] == "axiom-parse" and _continued(reading, stop):
            parts.append("The catalog continued checking other files.")
    return " ".join(parts)


def _other_findings(row, reading, *, issue=False, page="", inline=False):
    """The first failure supplies the code. Later files and surviving axiom reports still count."""
    parts = []
    show = _plain if issue else _text
    docs = reading.get("documents", [])
    first = _stopped_document(reading, reading["stop"])
    extras = 0
    short = bool(issue or page)
    continued = "The catalog continued checking other files."
    if reading["stop"]["code"] == "axiom-parse" and _continued(reading, reading["stop"]):
        parts.append(continued if issue or inline else f"<p>{continued}</p>")
    for i, doc in enumerate(docs):
        if doc is first:
            if i + 1 < len(docs):
                note = "The catalog continued checking other files."
                parts.append(note if issue or inline else f"<p>{note}</p>")
        elif isinstance(doc.get("stop"), dict):
            extras += 1
            if short and extras > 2:
                continue
            where, cause, _, remedy, actor = _stop_words(doc["stop"], row, reading, doc)
            address = _requested(doc, issue=issue)
            words = " ".join(show(s) for s in (where, cause, remedy, actor) if s)
            label = f"Imported file {i}" if i else "Main file"
            text = f"{label} · {address} · {words}"
            if i + 1 < len(docs):
                text += " " + continued
            parts.append(text if issue or inline else f"<p>{text}</p>")
    if short and extras > 2:
        note = f"Other stops in the evidence · {extras - 2}."
        parts.append(note if issue or inline else f"<p>{note}</p>")
    if other := _also_found(reading, issue=issue, short=short):
        parts.append(other if issue or inline else f"<p>{other}</p>")
    if reading.get("owl"):
        parts.append(_report_limits(row, reading, issue=issue, page=page, inline=inline))
    return " ".join(filter(None, parts))


def _stop_summary(row, other=None, *, page=""):
    latest = row["latest"]
    text = _stop_text(latest["stop"], row=row, reading=latest, limitation=_limitation(latest))
    text += _other_findings(row, latest, page=page)
    if note := axiom_note(latest):
        text += f"<p><strong>Axiom check</strong> · {_text(note)}</p>"
    if other and not row.get("key"):
        return text
    stopped = _stopped_document(latest, latest["stop"])
    missing_import = stopped.get("depth") and not stopped.get("sha256")
    if not row.get("key") and not _reviewable(row):
        advice = _retry_advice(row)
        if advice:
            text += f"<p>{_text(advice)}</p>"
    elif row.get("key") and (missing_import or _outcome(latest) in ("No file received", "No complete file confirmed")):
        if _paused(latest, stopped):
            text += ("<p>A later daily check asks for this file again, once the server’s pause is over, "
                     "or after seven days if it is longer.</p>")
        else:
            text += ("<p>The catalog schedules this address for daily checks. "
                     "A server’s request to wait or a time limit can delay the next attempt.</p>")
    return text


def _latest(row, other=None, *, retained, notice=""):
    if _withdrawn(row):
        return ""
    latest = row.get("latest")
    parts = ['<aside class="notice']
    if latest and latest.get("stop"):
        parts.append(" warning")
    parts.append(f'"><h2>Latest attempt · {attempt_outcome(row)}</h2>')
    if latest:
        if not row.get("key") and not row.get("alternate") and latest.get("checked_at"):
            if row.get("first_checked_at") == latest["checked_at"] and row.get("submitted") == latest:
                parts.append("<p>This is the first check of this submission.</p>")
            elif not row.get("first_checked_at") and row.get("submitted") == latest:
                parts.append("<p>Only one check is shown for this submission.</p>")
        if change := address_change(row, notice=notice):
            parts.append(f"<p>{change}</p>")
        context = _submission_context(row)
        if context:
            if row.get("retry_submitted"):
                context += ' <a href="#evidence-submitted-address-on-retry">See the new reading at the submitted address</a>.'
            parts.append(f"<p>{context}</p>")
        parts.append(_explanation(latest, row))
        parts.append(f"<p>{_date(latest)}</p>")
        stop = latest.get("stop")
        opening = _limitation_opening(row) if stop else ""
        if opening:
            parts.append(opening)
        elif stop:
            if progress := _progress(latest):
                parts.append(f"<p>{progress}</p>")
            parts.extend([_affected_files(latest), _stop_summary(row, other)])
        if other and not row.get("key"):
            label = "withdrawn listing" if _withdrawn(other) else "listing"
            key = _key(other)
            parts.append(f'<p>The submitted address already has a {label}. '
                         f'<a href="../../ontologies/{key}/index.html">Open {key} for its checks</a>.</p>')
        note = _header_note(latest)
        if note and latest.get("documents") and not (latest.get("other_headers") and 0 in _disagreements(latest)):
            parts.append(f"<p>{note}</p>")
        if latest["outcome"] == "header-only":
            parts.append(
                "<p>Only the headers have been read. The catalog still needs to check the axioms.</p>"
            )
        elif not notice and not other and _reviewable(row):
            invitation = LIMITED_REVIEW if opening else REVIEW
            parts.append(f"<p>{_review_step(row, invitation)}</p>")
    else:
        parts.append("<p>The catalog has no result for this address yet.</p>")
    if row.get("key"):
        parts.append(_change(row))
        events = row.get("history", [])
        if len(events) > 1 and latest and latest.get("outcome") == "complete" and events[-2]["outcome"] != "complete":
            parts.append(f'<p>Previous attempt · {_event_summary(row, events[-2], len(events) - 1, retained)}</p>')
        changes = ("root", "imports", "identity", "identity-missing", "address")
        if (latest and latest != row.get("listed") and not row.get("identity_notice")
                and (latest.get("stop") or row.get("change") in changes)):
            parts.append("<p>The listed reading stays in place.</p>")
    return "".join(parts) + "</aside>"


def _fact(label, html):
    return f"<dt>{label}</dt><dd>{html}</dd>"


def _imports(iris, omitted=False):
    if iris is None:
        return "Not recorded"
    declared = "".join(f"<li>{_value(_without_query(item) if omitted else item)}</li>" for item in iris)
    note = "<p>A query was omitted from one or more import addresses.</p>" if omitted else ""
    return f"{note}<ul>{declared}</ul>" if declared else "None declared"


def _load(value):
    if value is None:
        return "Not recorded"
    return "Loaded" if value is True else "No successful load recorded"


def _owl_evidence(report, show_examples, document_indices=None, originals=(), *, simulated=False, anchor=""):
    reader = "Simulated axiom report" if simulated else "OWL API"
    version = report.get("owlapi_version")
    source = reader if simulated or not version else f"{reader} {_text(version)}"

    def amount(count, unit, *, catalog=False):
        if count is None:
            return "Not recorded"
        plural = "properties" if unit == "property" else unit + "s"
        by = "the catalog" if catalog else f"the {source}"
        suffix = " (simulated)" if simulated else f", as read by {by}"
        return f"{_value(count)} {unit if count == 1 else plural}{suffix}"

    docs = report.get("documents", [])
    indices = list(range(len(docs)) if document_indices is None else document_indices)
    if any(type(i) is not int or i < 0 for i in indices):
        raise ValueError("Invalid document index")
    rdf = any(i >= len(originals) or originals[i].get("syntax") != "OWL/XML" for i in indices)
    overview = [
        _fact("Main file alone", _load(report.get("root_alone"))),
        _fact("With imports", _load(report.get("with_imports"))),
        _fact("Axioms with imports", amount(report.get("closure_axioms"), "axiom")),
    ]
    sections = [
        f'<h3>{source}</h3>' if simulated else f'<h3>{source} · Axioms as read</h3>',
        '<p>Loading files does not establish consistency. File counts below exclude imported axioms. '
        'A missing count means the reader did not report one.</p>',
        '<p>Logical axioms make assertions or set constraints. The count excludes declarations and annotations.</p>',
        ('<p>Guessed declarations count the entity types the reader inferred from RDF. '
         'Unparsed triples count the RDF statements it left unread.</p>' if rdf else ''),
        ('<p>Annotation properties mark information such as titles and notes. Additional undeclared properties '
         'exclude built-in properties and guesses already counted. The reader looks for declarations in the imports '
         'only when it loads the files together.</p>' if rdf else ''),
        (f'<p>{_XML_UNIT}</p>' if any(i < len(originals) and originals[i].get("syntax") == "OWL/XML"
                                     and item.get("unparsed") is not None
                                     for i, item in zip(indices, docs, strict=True)) else ''),
        f'<dl>{"".join(overview)}</dl>',
    ]
    for i, doc in zip(indices, docs, strict=True):
        heading = "Main file" if i == 0 else f"Imported file {i}"
        original = originals[i] if i < len(originals) else {}
        parsed = doc.get("axioms") is not None
        version = doc.get("version_iri")
        facts = [
            _fact("Ontology IRI", _value(doc.get("ontology_iri"))),
            _fact("Version IRI", "None found" if parsed and version is None else _value(version)),
            _fact("Direct imports", _imports(doc.get("imports") if parsed else None,
                                             original.get("imports_query_omitted"))),
            _fact("Axioms", amount(doc.get("axioms"), "axiom")),
            _fact("Logical axioms", amount(doc.get("logical_axioms"), "logical axiom")),
            _fact("Guessed declarations", amount(doc.get("guessed"), "declaration")),
            _fact("Additional undeclared annotation properties",
                  amount(doc.get("undeclared_annotations"), "property")),
        ]
        xml = original.get("syntax") == "OWL/XML"
        if xml:
            total = amount(doc.get("unparsed"), "statement", catalog=True)
            tag = _tag_count(doc)
            facts.append(_fact("Unread OWL/XML statements", total + ("." + tag if tag else "")))
            if not parsed and doc.get("unparsed") is not None:
                if doc.get("unparsed_covers_file") is False:
                    facts.append(_fact("Count limit", "The count covers only what the catalog reached before it stopped."))
                elif doc.get("unparsed_covers_file") is True:
                    facts.append(_fact("Count scope", _WHOLE_XML))
            if count := doc.get("name_uses_resolved_otherwise"):
                where = "one place" if count == 1 else f"{count} places"
                facts.append(_fact("Names read differently",
                                   f"In {_text(where)} OWL API alone would have given a different name. "
                                   "The catalog follows XML Base and RFC 3986 when resolving relative names. "
                                   "This counts uses of names, including the ontology IRI and version IRI."))
        else:
            facts.append(_fact("Unparsed triples", amount(doc.get("unparsed"), "triple")))
        if doc.get("file_names"):
            facts.append(_fact("Local file names", amount(doc["file_names"], "name")
                               + ". The report omits these names because a path on a computer can reveal private information."))
        if xml and parsed:
            if doc.get("unparsed") is None:
                facts.append(_fact("Reading limit", "For OWL/XML the reader reports no count of statements "
                                   "left unread in this reading. That question remains open."))
            if doc.get("undeclared_annotations"):
                facts.append(_fact("Property types", "OWL/XML names the type of each annotation property "
                                   "even when it has no separate declaration."))
        if parsed and not xml and (doc.get("unparsed") or _properties(doc)):
            facts.append(_fact("Requested", _requested(original)))
        if show_examples:
            for field, label in (("guessed_examples", "Names used without a declaration"),
                                 ("undeclared_examples", "Additional undeclared annotation properties"),
                                 ("unparsed_examples", "Statements left unread")):
                examples = doc.get(field)
                if examples:
                    items = "".join(f"<li><code>{_value(s)}</code></li>" for s in examples[:20])
                    caption = "Element and attribute names" if xml and field == "unparsed_examples" else "Examples as read"
                    facts.append(_fact(label, f"<p>{caption}</p><ul>{items}</ul>"))
        marker = f' id="{anchor}-file-{i}"' if anchor else ""
        sections.append(f'<h4{marker}>{reader} · {heading}</h4><dl>{"".join(facts)}</dl>')
    return "".join(sections)


def _header_facts(data, show_title, imports_query_omitted=False):
    facts = []
    note = _header_note(data)
    if note:
        facts.append(_fact("Header", note))
    if data.get("import_note") == "different-iri":
        facts.append(_fact("Import", "As read, the imported file declares a different ontology IRI "
                           "from the IRI in the import statement."))
    if data.get("ontology_iri"):
        facts.append(_fact("Ontology IRI as read", _value(data["ontology_iri"])))
        version = _value(data["version_iri"]) if data.get("version_iri") else "None declared on this header"
        facts.append(_fact("Version IRI as read", version))
    if data.get("other_headers"):
        facts.append(_fact("Other headers as read", _imports(data["other_headers"])))
    if show_title and data.get("title"):
        facts.append(_fact("Title as read", _value(data["title"])))
        facts.append(_fact("Title property", _value(data.get("title_property"))))
    elif show_title:
        facts.append(_fact("Title", "Not recorded in this check"))
    if data.get("syntax"):
        facts.append(_fact("File syntax", _value(data["syntax"])))
        facts.append(_fact("Direct imports as read", _imports(
            data.get("imports"), imports_query_omitted or data.get("imports_query_omitted"))))
    return facts


def _without_query(address):
    if not address:
        return address
    base, separator, fragment = address.partition("#")
    return base.partition("?")[0] + separator + fragment


def _requested(doc, *, issue=False):
    asked = _without_query(doc.get("asked"))
    # Keep a verified single-line address inert in the issue's Markdown.
    address = "`" + _plain(asked).replace("`", "%60") + "`" if issue else _value(asked)
    if doc.get("query_omitted") or asked != doc.get("asked"):
        address += " · A query was omitted from the recorded address."
    return address


def _responses(doc):
    hops = doc.get("hops", [])
    result = []
    for hop in hops:
        address = _value(_without_query(hop.get("address")))
        text = f'{address} · HTTP {_value(hop.get("status"))}'
        if hop.get("location"):
            text += f'<br>Redirected to {_value(_without_query(hop["location"]))}'
        if hop.get("query_omitted"):
            text += "<br>A query was left out of an address in this step."
        result.append(_fact("Response", text))
    answered = _value(_without_query(doc.get("answered")))
    if doc.get("answered") and hops and hops[-1].get("query_omitted") and not hops[-1].get("location"):
        answered += " · A query was omitted from the recorded address."
    result.append(_fact("Answered", answered))
    return result


def _reader_settings(readers):
    labels = (
        ("reader_version", "Version of the catalog’s reader"),
        ("rdflib", "RDFLib version"), ("distribution", "Distribution"), ("release", "Release"),
        ("sha256", "Distribution SHA-256"), ("base", "Base for relative identifiers"),
        ("network", "Network access"), ("imports", "Import sources"),
        ("max_depth", "Maximum import depth"), ("max_documents", "Maximum files"),
        ("max_bytes", "Bytes per file"), ("total_bytes", "Bytes per reading"),
        ("max_redirects", "Maximum redirects"), ("timeout_seconds", "Time limit in seconds"),
        ("scope_seconds", "Seconds per reading"), ("header_seconds", "Seconds per header"),
        ("linux_header_memory_bytes", "Header memory limit on Linux in bytes"),
        ("heap_megabytes", "Java heap limit in megabytes"),
        ("xml_entity_expansions", "Maximum XML entity expansions"),
        ("xml_entity_characters", "Maximum XML entity characters"),
    )
    sections = []
    for reader in readers:
        facts = "".join(_fact(label, _value(reader[key])) for key, label in labels if key in reader)
        sections.append(f'<h4>{_value(reader.get("name"))}</h4><dl>{facts}</dl>')
    if not sections:
        return ""
    return '<details><summary>Reader settings and limits</summary>' + "".join(sections) + '</details>'


def _document_stop(row, reading, doc):
    stop = doc["stop"]
    if isinstance(stop, str):
        return _text(stop)
    message = _stop_text(stop, row=row, reading=reading, doc=doc, recorded=True)
    if stop.get("code"):
        message += f'<p>Stop code · <code>{_text(stop["code"])}</code></p>'
    return message


def _evidence_steps(reading, row):
    """Show the API's advice here only for readings without their own panel."""
    if reading == row.get("alternate") or (reading == row.get("latest") and not _withdrawn(row)):
        return ""
    notes = limitations(reading, row)
    if not notes:
        return ""
    steps = "".join(
        f'<li><p>{_text(note["where"])} {_text(note["cause"])}</p>'
        f'<p><strong>Next step</strong> · {_text(_action(note))}</p></li>'
        for note in notes
    )
    return f'<h3>Limitations of this reading</h3><ul>{steps}</ul>'


def _evidence(reading, listed, *, row, show_title, simulated, anchor="", import_keys=None):
    from .keys import normalized

    facts = []
    docs = reading.get("documents", [])
    if reading.get("outcome") == "refused":
        outcome = _outcome(reading)
        if outcome in ("No file received", "No complete file confirmed"):
            outcome += ", so no axioms were read"
        facts.append(_fact("Outcome", outcome))
    if reading.get("withheld_values"):
        facts.append(_fact("Values withheld", _value(reading["withheld_values"])))
    if docs or reading.get("ontology_iri"):
        facts.extend(_header_facts(reading, show_title, docs and docs[0].get("imports_query_omitted")))
    elif show_title:
        facts.append(_fact("Title", "Not recorded in this check"))
    if reading.get("not_requested"):
        facts.append(_fact("Imports not requested in this check", _imports(reading["not_requested"])))
    if reading.get("fingerprint"):
        facts.append(_fact("Fingerprint", f'<code>{_text(reading["fingerprint"])}</code> '
                           'Equal fingerprints mean the same bytes were received for the same requested addresses.'))
    if reading.get("stop"):
        label = _code_label(reading)
        facts.append(_fact(label, f'<code>{_text(reading["stop"]["code"])}</code>'))
    if note := axiom_note(reading):
        if step := reading.get("axiom_stop"):
            facts.append(_fact("Axiom check as recorded", f'<code>{_text(step["code"])}</code> · {_text(note)}'))
        else:
            facts.append(_fact("Examples", _text(note)))
    body = f'<dl>{"".join(facts)}</dl>' if facts else ""
    # Every reading has its own file list. The earlier submission may have
    # stopped at a file that the listed copy does not even import.
    if _address_not_requested(reading) and _at_ontology_iri(row, reading):
        stop = reading["stop"]
        if stop["code"] == "address-query":
            # The saved sentence calls the ontology IRI the submitted address.
            body += "<p>The ontology IRI contains a query. The JSON record keeps the earlier wording.</p>"
        else:
            body += f'<p><strong>Recorded at this check</strong> · {_text(stop["cause"])}</p>'
    elif reading.get("stop") and not any(doc.get("stop") == reading["stop"] for doc in docs):
        body += _affected_files(reading, evidence_url=None)
        body += _stop_text(reading["stop"], row=row, reading=reading, limitation=_limitation(reading),
                           recorded=True)
    body += _evidence_steps(reading, row)
    readers = reading.get("readers", [])
    if simulated:
        readers = [reader for reader in readers if reader.get("rdflib")]
    if any(doc.get("sha256") and not doc.get("stage") for doc in docs):
        body += _reader_settings(readers)
    if reading.get("owl"):
        if more := _also_found(reading, evidence=True):
            body += f"<p>{more}</p>"
        body += _owl_evidence(reading["owl"], listed, reading.get("document_indices"), docs,
                              simulated=simulated, anchor=anchor)
    for i, doc in enumerate(docs):
        heading = f"Document {i + 1}"
        if doc.get("depth") is not None:
            heading = "Main file" if i == 0 else f"Imported file {i}"
        items = [_fact("Requested", _requested(doc))]
        for address in _http_steps(doc):
            items.append(_fact("Limit of the evidence", f'Plain HTTP at {_value(address)}. '
                               'The connection did not verify the server’s identity.'))
        if doc.get("imported_by"):
            items.append(_fact("Imported by", _value(doc["imported_by"])))
        if doc.get("stop"):
            items.append(_fact("Import stopped" if i else "Check stopped", _document_stop(row, reading, doc)))
        items.extend(_header_facts(doc, show_title and i > 0))
        if i and import_keys and doc.get("syntax") and doc.get("ontology_iri"):
            if found := import_keys.get(normalized(doc["ontology_iri"])):
                key = _key({"key": found})
                link = f'<a href="../../ontologies/{key}/index.html#versions">Versions of {key}</a>'
                items.append(_fact("Compare the catalog listing", link))
        items.extend(_responses(doc))
        for label, name in (("Request started", "started"), ("Request finished", "finished"),
                            ("HTTP status", "status"), ("Media type", "media_type"),
                            ("Accept header", "accept"), ("Bytes", "bytes"), ("SHA-256", "sha256")):
            if doc.get(name) is not None:
                items.append(_fact(label, _value(doc[name])))
        body += f'<h3>{heading}</h3><dl>{"".join(items)}</dl>'
    return body


def _http_steps(doc):
    steps = doc.get("hops", [])
    addresses = [hop.get("address") for hop in steps if hop.get("scheme") == "http"]
    if doc.get("stage") not in ("address", "lookup", "connect"):
        addresses.extend(doc.get(field) for field in ("asked", "answered"))
    return list(dict.fromkeys(_without_query(url) for url in addresses
                              if url and url.lower().startswith("http://")))


def _http_warning(readings):
    for name, reading in reversed(readings):
        for i, doc in enumerate((reading or {}).get("documents", [])):
            steps = _http_steps(doc)
            if steps:
                subject = "main file" if not i else f"imported file {i}"
                return (f'<p class="notice warning"><strong>Limit of the evidence</strong> · {name}, {subject}. '
                        f'A request used plain HTTP at {_value(steps[0])}. '
                        'The connection did not verify the server’s identity. '
                        'The evidence marks each such request.</p>')
    return ""


def _address_note(row):
    listed = row.get("listed_address")
    if row.get("moves"):
        label = "Last listing address" if _withdrawn(row) else "Listing address"
        stamp = _date({"checked_at": row["moves"][-1]["moved_at"]})
        return f'<p><strong>{label} since {stamp}</strong> · {_value(listed)}</p>'
    if row.get("key") and listed and listed != row["address"]:
        if _withdrawn(row):
            return f'<p>Address checked before withdrawal · {_value(listed)}</p>'
        label = "the ontology IRI" if listed == row["listed"].get("ontology_iri") else "the listed address"
        return (
            f'<p><strong>The catalog checks this listing at {label}</strong> · {_value(listed)}</p>'
            '<p>The latest attempt refers to that address.</p>'
        )
    return ""


def _main_digest(reading):
    documents = reading.get("documents")
    return documents[0].get("sha256") if documents else None


def _file_comparison(submitted, alternate):
    left, right = _main_digest(submitted), _main_digest(alternate)
    if _iri_web_page(alternate):
        return ("<p>The submitted address returned the ontology file. The ontology IRI returned a web page, "
                "so there was no second copy to compare.</p>")
    if not right:
        return "<p>The catalog could not confirm a complete document at the ontology IRI during this check.</p>"
    if not left:
        return "<p>The catalog could not compare the two main files.</p>"
    data = "The two addresses returned the same bytes." if left == right else "The two addresses returned different bytes."
    if not all(r.get("syntax") and r.get("ontology_iri") and not _version_disputed(r)
               for r in (submitted, alternate)):
        return f"<p>{data} The catalog could not compare their stated versions.</p>"
    first, second = submitted.get("version_iri"), alternate.get("version_iri")
    if not first and not second:
        version = "Neither file states a version IRI, as read."
    elif first == second:
        version = f"Both files state the same version IRI, as read · {_value(first)}"
    elif first and second:
        version = (
            f"The files state different version IRIs, as read. The submitted file states {_value(first)}. "
            f"The file at the ontology IRI states {_value(second)}."
        )
    else:
        origin = "submitted address" if first else "ontology IRI"
        version = f"Only the file at the {origin} states a version IRI, as read · {_value(first or second)}"
    return f"<p>{data} {version}</p>"


def _alternate_note(row, alternate, submitted):
    parts = [
        '<aside class="notice"><h2>Check at the ontology IRI</h2>',
        f'<p>{_outcome(alternate)} · {_date(alternate)}</p>',
        _explanation(alternate),
    ]
    if row.get("moves"):
        parts.append("<p>This comparison concerns the first submission, before the listing moved.</p>")
    elif row.get("latest") not in (submitted, alternate):
        parts.append("<p>This panel shows the earlier submission check. "
                     "See Latest attempt for the later result.</p>")
    original = (submitted or {}).get("ontology_iri")
    if original:
        parts.append(f'<p>Identifier in the submitted file · {_value(original)}</p>')
    if _address_not_requested(alternate):
        parts.append(f"<p>{_text(_unrequested_iri(row, alternate))}</p>")
        parts.append('<p><a href="#evidence-check-at-the-ontology-iri">See the recorded reason</a></p>')
        return "".join(parts) + "</aside>"
    if alternate.get("ontology_iri"):
        if alternate["ontology_iri"] == original:
            parts.append("<p>The file at that address declares the same ontology IRI.</p>")
        else:
            parts.append(f'<p>Ontology IRI as read at that address · {_value(alternate["ontology_iri"])}</p>')
    parts.append(_file_comparison(submitted or {}, alternate))
    if _separate_stop(row) and row.get("key") and not _withdrawn(row) and not row.get("moves"):
        parts.append("<p>The catalog checked the ontology IRI at submission. "
                     "Daily checks use the submitted address. The catalog does not repeat this separate check.</p>")
    if alternate.get("stop"):
        named = set()
        for note in limitations(alternate, row):
            where = note["where"]
            if note["code"] == alternate["stop"]["code"] and (heading := _step_heading(alternate)):
                where = f"{heading} · {where}"
            for i in _separate_files(alternate, note):
                doc = alternate["documents"][i]
                role = f"imported file {i}" if i else "the file at the ontology IRI"
                location = file_role(i, doc)
                where = where.replace(location, role, 1)
                if not i:
                    # The API already names this copy for some header stops.
                    where = where.replace(location.replace("the main file", role, 1), role, 1)
                if i not in named and (i or doc.get("asked") != original or doc.get("query_omitted")):
                    heading = f"Imported file {i}" if i else "Main file"
                    parts.append(f"<p><strong>{heading}</strong> · {_requested(doc)}</p>")
                named.add(i)
            parts.append(f'<p>{_text(where)} {_text(note["cause"])}</p>')
            label = ("Optional for the publisher" if note["code"] == "web-page"
                     and not note["document_index"] else "Next step")
            parts.append(f'<p><strong>{label}</strong> · {_text(_action(note))}</p>')
        if not alternate.get("axiom_stop") and (extra := axiom_note(alternate)):
            parts.append(f"<p>{_text(extra)}</p>")
    parts.append('<p><a href="#evidence-check-at-the-ontology-iri">Evidence from the ontology IRI</a></p>')
    return "".join(parts) + "</aside>"


def duplicate_advice(row, listings):
    """Match the intake decision for a new form at the duplicate’s address."""
    from .register import frees_its_address

    address = row.get("address")
    for listing in listings:
        if not listing.get("key") or listing.get("duplicate_of") or frees_its_address(listing):
            continue
        if not address or target(listing.get("listed_address") or listing["address"]) != target(address):
            continue
        if _withdrawn(listing):
            return (f"The earlier listing at this address (submission #{_number(listing)}) was withdrawn. "
                    "The catalog no longer accepts this address.")
        if row.get("duplicate_of") != _number(listing):
            return ("This address is already listed. The daily check uses this address "
                    f"for submission #{_number(listing)} ({_key(listing)}).")
        return "This address is already listed. The daily check requests the file at this address."
    return "If the file now describes a different ontology, submit its address on a new form."


def _duplicate(row, *, comparison="", listings=()):
    n = _number(row)
    original = _number({"number": row["duplicate_of"]})
    if n == original:
        raise ValueError("A submission cannot refer to itself")
    body = f"""
<div class="flow">
  {_simulation(row)}
  <p class="eyebrow">{_practice(row)}Existing submission</p>
  <h1>Submission #{n}</h1>
  {comparison}
  <p>The catalog marked this submission as a duplicate of submission #{original}. The two submissions
  share one listing. Their files can differ.</p>
  <p><a href="../../submissions/{original}/index.html">Open the {"first " if original < n else ""}submission #{original}</a></p>
  <p>If you reopen this issue, the catalog does not check the address again.
  {duplicate_advice(row, listings)}</p>
  <p><a href="../../api/v1/submissions/{n}.json">View this record as JSON</a></p>
</div>"""
    return _frame(f"Submission #{n}", "../../", body, noindex=True)


def _listing_notice(records, row, assigned):
    """Compare the same identities and candidate addresses as the key decision."""
    from . import keys
    from .register import frees_its_address, holder, known_iri
    iri = row["latest"]["ontology_iri"]
    address = row.get("listed_address") or row["address"]
    held = holder(records, assigned, iri) if iri else None
    for other in (held,) if held else assigned.values():
        if not held:
            if (not iri and other["status"] == "listed"
                    and any(keys.place(target(address)) == keys.place(target(move["from"]))
                            for move in other.get("moves", ()))):
                return (f"The listing at #{_number(other)} ({_key(other)}) stood at this address before it moved, "
                        "and this file states no ontology IRI that the catalog could read. "
                        "A curator must check which ontology the address serves.")
            if iri and frees_its_address(other):
                continue
            if keys.place(target(address)) != keys.place(target(other["listed_address"])):
                continue
        other_iri = known_iri(other)
        ref = f"submission #{_number(other)} ({_key(other)})"
        if not held and (iri or other_iri):
            state = "withdrawn listing" if _withdrawn(other) else "listing"
            if not row["latest"].get("syntax") or not other["listed"].get("syntax"):
                difference = "at least one check could not establish the ontology identifier"
            else:
                difference = ("only one of the two files declares an ontology identifier"
                              if iri is None or other_iri is None else "the ontology identifiers differ")
            return (f"This address matches the {state} for {ref}, but {difference}. "
                    "A curator must check which ontology the address serves.")
        if _withdrawn(other):
            return (f"The catalog withdrew the listing for {ref}. Its key stays reserved. "
                    "The catalog cannot list this ontology again yet.")
        return f"This ontology already has a listing under {ref}. The catalog will not issue a second key."
    return ""


def november_notice(records, row, assigned=None):
    """Give the issue and the waiting submission the same warning before a curator chooses."""
    from . import earlier
    latest = row["latest"]
    if records is None or not row.get("address") or not _reviewable(row):
        return ""
    try:
        if assigned and (notice := _listing_notice(records, row, assigned)):
            return notice
        match = earlier.match(records, row)
    except earlier.Conflict as conflict:
        names = ", ".join(f"‘{name}’" for name in conflict.former_ids)
        return (f"The submission conflicts with the November catalog ({names}). "
                "The catalog cannot list it as it stands. The curator can check the earlier records.")
    if not match:
        return ""
    entry = f"the November entry ‘{match.former_ids[0]}’ ({match.key})"
    if assigned and match.key in assigned:
        return (f"The key for {entry} already belongs to a listing. "
                "The curator can compare the two records. This submission cannot take that key for a separate listing.")
    if match.by == "both":
        return ""
    if match.by == "iri":
        reason = (f"The ontology IRI matches {entry}. The address where the catalog read this file "
                  "is not among the addresses recorded for that entry.")
    else:
        reason = f"Only the address matches {entry}."
    # A label counts only after the catalog has written exactly this on the issue, so it names the check.
    return " ".join((reason, *match.differences(row),
                     f"Before listing, the curator must check that the file read at {latest['checked_at']} "
                     "describes the same ontology."))


def header_notice(records, row, assigned=None):
    """Tell the curator if another header of the file names a listing or a November entry.

    The key follows the chosen header alone. A file can also type an ontology that it imports, which is no news.
    """
    from . import earlier, keys
    from .register import known_iri
    latest = row["latest"]
    if records is None or not _reviewable(row):
        return ""

    others = {keys.normalized(iri) for iri in latest["documents"][0].get("other_headers") or ()}
    imports = latest["documents"][0].get("imports") or ()
    others -= {keys.normalized(iri) for iri in (latest["ontology_iri"], *imports) if iri}
    if not others:
        return ""
    named = ""
    for listing in (assigned or {}).values():
        if keys.normalized(known_iri(listing)) in others:
            state = "withdrawn listing" if _withdrawn(listing) else "listing"
            named = f"the ontology of the {state} for submission #{_number(listing)} ({_key(listing)})"
            break
    else:
        for entry in earlier._load(records):
            if keys.normalized(entry["ontology_iri"]) in others:
                named = f"the November entry ‘{entry['former_id']}’ ({entry['key']})"
                break
    return named and (f"Another ontology header in this file names {named}. "
                      "The curator must check that this submission is a different ontology.")


def _seen_before(book, match, first, issue, number):
    """Match ontology names as for a listing, version IRIs exactly, and files without version IRIs by bytes."""
    from .evidence import same_ontology

    if book is None:
        return "The catalog could not compare earlier checks."
    version, checksum = first.get("version_iri"), _main_digest(first)
    what = "this version IRI for this ontology" if version else "these bytes for this ontology"
    seen = []
    for item in book.seen(match):
        if not same_ontology(item["ontology_iri"], first["ontology_iri"]) or item["version_iri"] != version:
            continue
        if not version and item["sha256"] != checksum:
            continue
        for place in item["places"]:
            when = place["first_seen"]
            if when < first["checked_at"]:
                seen.append((when, item, place))
    if not seen:
        return f"The saved readings do not confirm an earlier sighting of {what}."
    when, item, place = min(seen, key=lambda found: found[0])
    where = "at " + _requested(dict(place, asked=place["address"]), issue=issue)
    if place["how"] in ("submission", "submitted-import") and place["by"] == [number]:
        where = f"in an earlier check of this submission (#{number}) " + where
    elif item["unreviewed"]:
        where = "in a submission awaiting review " + where
    stamp = _text(when) if issue else _date({"checked_at": when})
    result = f"The earliest sighting on record of {what} was {where} on {stamp}."
    if version and item["sha256"] != checksum:
        result += " That file and this one have different SHA-256 digests."
    return result


def version_choice(records, row, assigned, notice, *, issue=False, book=None):
    """Describe this attempt. An older pair of readings may survive a failed retry."""
    from .evidence import same_ontology
    from .register import at_entered, entered_choice, holder, move_told

    if row.get("key") or not row.get("address") or not row.get("submitted") or _kept_after_fault(row):
        return ""
    entered = at_entered(row)
    first, second = entered["submitted"], entered.get("alternate")
    iri = first.get("ontology_iri")
    choice = entered_choice(records, assigned, row) if records is not None and assigned is not None else ""
    warning = november_notice(records, entered) if choice in ("notice", "list") else ""
    if warning == notice:
        warning = ""
    if not iri or not has_file(first):
        return warning if issue else _text(warning)
    match = holder(records, assigned, iri) if records is not None and assigned else None
    if not second and not match and not warning:
        return ""

    def name(value):
        return "`" + _plain(value).replace("`", "%60") + "`" if issue else _value(value)

    def version(check):
        value = check.get("version_iri")
        if value:
            description = "version IRI " + name(value)
        elif check.get("ontology_iri"):
            description = "no version IRI recorded"
        else:
            return "version unknown"
        if check["ontology_iri"] != iri:
            description = "ontology IRI " + name(check["ontology_iri"]) + ", " + description
        if checksum := _main_digest(check):
            description += f" (SHA-256 {name(checksum[:12])}…)"
        return description

    def result(label, check):
        stamp = _text(check["checked_at"]) if issue else _date(check)
        words = f"File at the {label} · {_outcome(check)} · {stamp} · {version(check)}."
        # A duplicate has no latest-attempt panel. Elsewhere that panel and the issue
        # already explain the latest stop and any submitted file kept beside a failed retry.
        if check.get("stop") and (row.get("duplicate_of") or check not in (row["latest"], row.get("retry_submitted"))):
            words += " " + _check_advice(row, check, issue=issue)
        elif not check.get("stop") and (row.get("duplicate_of") or check != row["latest"]):
            if note := axiom_note(check):
                words += " " + note
        return words

    parts = [f"Ontology IRI as read at the submitted address · {name(iri)}."]
    both = second and same_ontology(iri, second.get("ontology_iri"))
    if both:
        if first.get("version_iri") and second.get("version_iri"):
            if first["version_iri"] != second["version_iri"]:
                parts.append("The two files state different version IRIs, as read.")
            elif _main_digest(first) != _main_digest(second):
                parts.append("Different files state this same version IRI, as read.")
    parts.append(result("submitted address", first))
    if match and not _withdrawn(match):
        parts.append(_seen_before(book, match, first, issue, _number(row)))
    if both:
        parts.append(result("ontology IRI", second))
    if match and not _withdrawn(match):
        parts.append(f"Listed reading for {_key(match)} · {version(match['listed'])}.")
    if choice == "move":
        # The label asks for this very sentence on the issue. The page is no answer there.
        parts.append(move_told(match, entered["latest"]))
        if not issue:
            parts.append("Where an answer on the issue holds these sentences, the label acts at once. Otherwise it first writes "
                         "them there, and acts when it is set again.")
    elif (match and not _withdrawn(match) and target(match["listed_address"]) != target(row["address"])
          and first["checked_at"] < match["latest"]["checked_at"]
          and not any(target(item["listed_address"]) == target(row["address"]) for item in assigned.values())):
        parts.append("The catalog checked the listing again after this submission. "
                     "The curator needs a fresh check of the submitted address before considering a move.")
        if row.get("duplicate_of"):
            parts.append("To request that check, enter the address on a new form.")
        else:
            parts.append("To request that check, close and reopen this issue at least six hours after "
                         "the last check of this submission.")
    elif choice in ("list", "notice"):
        if both and not notice and not warning and not row.get("retry_submitted"):
            parts.append("The curator can choose either address. The label ‘listed’ selects the file at "
                         "the ontology IRI. The label ‘listed as entered’ selects the file at the submitted address.")
        elif second:
            parts.append("The curator can use ‘listed as entered’ to select the file at the submitted address.")
        if warning:
            parts.append("For the submitted address, the curator must also review the earlier record. " +
                         (warning if issue else _text(warning)))
    return " ".join(parts)


def _last_iri_check(row):
    from .evidence import same_ontology
    from .register import known_iri

    name = known_iri(row)
    if not name or (not row["versions"] and not row["ontology_iri_check"]):
        return "The catalog could not establish an ontology IRI for grouping versions under this listing."
    check = row["ontology_iri_check"]
    if not check:
        return f"The saved readings show no result for the ontology IRI {_value(name)}."
    iri, version = check.get("ontology_iri"), check.get("version_iri")
    if check.get("code") == "web-page":
        result = "The address returned a web page."
    elif check.get("code") == "empty-body":
        result = "The response was empty."
    elif not check["received"] and check.get("code"):
        try:
            result = _text(explain(check["code"], status=check.get("status"))["cause"])
        except KeyError:
            result = f'The check recorded the stop code {_value(check["code"])}.'
    elif not check["received"]:
        result = "The catalog could not confirm that a file arrived."
    elif not iri:
        result = "The catalog could not identify an ontology in the response."
    elif not same_ontology(name, iri):
        result = f"The file named a different ontology, as read · {_value(iri)}."
    elif version:
        chosen = row["listed"].get("version_iri")
        if chosen and chosen != version:
            result = (f"The files state different version IRIs, as read.<br>Listed reading · {_value(chosen)}"
                      f"<br>At the ontology IRI · {_value(version)}")
        else:
            result = f"The file at this address stated version IRI {_value(version)}, as read."
    else:
        result = "The reader recorded no version IRI for this ontology."
    status = check.get("status")
    if status is not None and check.get("code") not in ("status-not-200", "too-many-requests"):
        result = f"HTTP {_text(status)} · {result}"
    if check.get("sha256") and iri:
        result += f'<br>SHA-256 at this address · <code>{_text(check["sha256"][:12])}…</code>'
    return (f'<strong>Last check at the ontology IRI in the catalog’s records</strong> · {_date(check)}<br>'
            'The catalog may have checked this address for an import of another listing.<br>'
            f'{_value(check["address"])}<br>{result}')


def _version_place(place):
    source = {"submission": "Submission", "import": "Imported by", "listing": "Listing",
              "submitted-import": "Imported in submission"}[place["how"]]
    refs = []
    for value in place["by"]:
        if place["how"] in ("submission", "submitted-import"):
            number = _number({"number": value})
            refs.append(f'<a href="../../submissions/{number}/index.html">#{number}</a>')
        elif place["how"] == "import":
            key = _key({"key": value})
            refs.append(f'<a href="../{key}/index.html">{key}</a>')
        else:
            refs.append(_key({"key": value}))
    when = _date({"checked_at": place["last_seen"]})
    dates = f"Last seen {when}"
    if place["how"] in ("import", "submitted-import") and place["first_seen"] != place["last_seen"]:
        first = _date({"checked_at": place["first_seen"]})
        dates = f"First recorded here {first} · {dates}"
    if len(refs) > 1:
        if place["how"] in ("submission", "submitted-import"):
            source += "s"
        dates = "Across these checks · " + dates
    return f'<li>{_requested(dict(place, asked=place["address"]))}<br>{source} {", ".join(refs)} · {dates}</li>'


def _versions(row):
    from .keys import normalized

    if "versions" not in row:
        return ""
    files = row["versions"]
    if files is None:
        return ('<section><h2 id="versions">Versions</h2><p>The catalog could not compare the version records. '
                'The maintainers can check the saved readings.</p></section>')
    digests = {}
    for item in files:
        pair = normalized(item["ontology_iri"]), item["version_iri"]
        digests.setdefault(pair, set()).add(item["sha256"])
    pieces = ['<section class="flow"><h2 id="versions">Versions</h2>', f'<p>{_last_iri_check(row)}</p>']
    if pending := row.get("unreviewed_submissions"):
        label = "submission" if pending == 1 else "submissions"
        pieces.append(f"<p>The catalog left out files seen only in {pending} unreviewed {label} "
                      "away from the ontology IRI.</p>")
    if files:
        if any(item["listed"] for item in files):
            choice = '“Listed reading” marks the curator’s choice.'
        elif not row["listed"].get("ontology_iri"):
            choice = ('The catalog could not read an ontology IRI in the file the curator chose. '
                      'That file does not appear below.')
        else:
            choice = 'The catalog could not match the file the curator chose to any entry below.'
        pieces.append('<p>Each file appears here because the file itself states this ontology’s IRI, as read. '
                      'The address shows where the catalog found it. The catalog does not establish who made it.</p>'
                      f'<p>{choice} The dates are the times of checks that identify each file. '
                      'They do not establish which version the publisher released last.</p><ul class="entries">')
        for item in files:
            ontology, version = item["ontology_iri"], item["version_iri"]
            name = f"Version IRI · {_value(version)}" if version else "No version IRI recorded"
            chosen = '<strong>Listed reading</strong> · ' if item["listed"] else ""
            stamp = _date({"checked_at": item["last_seen"]})
            repeated = ("<p>Different files state this same version IRI.</p>"
                        if version and len(digests[normalized(ontology), version]) > 1 else "")
            if not version:
                repeated = ("<p>As read, this header states no version IRI. The catalog distinguishes files "
                            "by their SHA-256 digests.</p>")
            places = "".join(_version_place(place) for place in item["places"])
            latest = item["places"][0]
            address = _requested(dict(latest, asked=latest["address"]))
            pieces.append(f'<li class="panel"><h3>{name}</h3><p>Ontology IRI · {_value(ontology)}<br>'
                          f'SHA-256 · <code>{_text(item["sha256"][:12])}…</code></p>'
                          f'<p>{chosen}Last seen {stamp}</p>{repeated}'
                          f'<p>Address · {address}</p>'
                          f'<details><summary>Sources and file digest</summary><ul>{places}</ul>'
                          f'<p>SHA-256 · {_value(item["sha256"])}</p></details></li>')
        pieces.append("</ul>")
    return "".join(pieces) + "</section>"


def _moves(row):
    if not row.get("moves"):
        return ""
    lines = []
    for move in reversed(row["moves"]):
        number = _number({"number": move["submission"]})
        first = _number({"number": move["first_check"]})
        stamp = _date({"checked_at": move["moved_at"]})
        lines.append(f'<li>{stamp} · <a href="../../submissions/{number}/index.html">Submission #{number}</a>'
                     f'<br>From {_value(move["from"])}<br>To {_value(move["to"])} '
                     f'using the submission’s reading in <a href="#check-{first}">check {first}</a>.</li>')
    return '<h3>Changes of listing address</h3><ol>' + "".join(lines) + '</ol>'


def _group_host(file):
    from .groups import host

    name = file.get("ontology_iri")
    if not name:
        return "No ontology IRI recorded"
    hostname = host(name)
    return _value(hostname) if hostname else "Ontology IRI without a host"


def _identifier_lines(file):
    return (f'<p>Ontology IRI · {_value(file.get("ontology_iri"))}</p>'
            f'<p>Version IRI · {_value(file.get("version_iri"))}</p>')


_MATCH = {
    "same-bytes": "Same bytes",
    "same-declared-version": "Same version IRI",
    "same-ontology-other-version": "Different version IRIs",
    "named-not-retrieved": "Name matches only",
    "ambiguous": "Several possible listings",
    None: "Same ontology IRI only",
}


def _peer(key, name):
    return f'<a href="../{_key({"key": key})}/index.html">{_value(name)}</a>'


def _member_line(kind, name, host, note, more):
    return (f'<li><span class="label">{kind}</span><div><strong>{name}</strong>'
            f'<div class="muted">{host}</div></div><div>{note}{more}</div></li>')


def _file_name(doc, fallback):
    title = doc.get("title")
    if not title or title == WITHHELD:
        title = doc.get("ontology_iri") or fallback
    return _value(title)


def _self_import(reading):
    root = (reading.get("documents") or [{}])[0]
    return any(target(iri) == root.get("asked") for iri in root.get("imports") or ())


def _arrival(doc, loaded):
    if not doc:
        return "Check stopped before this request. No file received."
    code = (doc.get("stop") or {}).get("code")
    if code == "web-page":
        return "Web page received instead of a file."
    if code == "empty-body":
        return "Empty response. No file received."
    if not has_file({"documents": [doc]}):
        return _outcome({"outcome": "refused", "documents": [doc], "stop": doc.get("stop")}) + "."
    if not loaded:
        return "File received. Loading with the main file is unconfirmed."
    return ""


def _import_summary(row):
    """Use the same evidence for the count links and the import section."""
    reading = row["listed"]
    if not reading.get("syntax"):
        return "Imports unknown", "The catalog recorded no header for the main file. Its imports are unknown.", set()

    members = row["connections"]["import_closure"]
    n = len(members)
    itself = _self_import(reading)
    docs = reading["documents"]
    owl = reading.get("owl") or {}
    reports = owl.get("documents", [])
    indices = reading.get("document_indices", range(len(reports)))
    # A report row may have no axiom count. Match each read file to the
    # address asked, even when other requests failed or were never made.
    agreed, different = set(), set()
    for i, report in zip(indices, reports, strict=True):
        if report.get("axioms") is not None:
            doc = docs[i]
            addresses = agreed if report["imports"] == doc["imports"] else different
            addresses.add(doc["asked"])
    known = docs[0]["asked"] in agreed and all(target(item["iri"]) in agreed for item in members)
    disputed = reports and headers_disagree(reports[0], docs[0])
    count = f'{n} {"import" if n == 1 else "imports"} recorded'
    notes = []
    if disputed:
        count = "The readers disagree on the main file’s header"
        note = count + "."
        if docs[0]["asked"] in different:
            note += " They recorded different imports for the main file."
        notes.append(note + " The list follows the header reader.")
    if itself:
        if not disputed:
            count = f'Imports itself · {n} other {"import" if n == 1 else "imports"}'
        notes.append("The header reader recorded that the main file imports itself." if disputed else
                     "The main file imports itself. The count excludes the main file.")
    if not known:
        if n or itself or different:
            count += " · Further imports unknown"
            if different:
                notes.append("The check could not confirm the full list of imports. There may be more.")
            else:
                notes.append("The check could not confirm the whole set. These are the imports it recorded, "
                             "directly or through other files. There may be more.")
        else:
            count = "Imports unknown"
            notes.append("The header reader recorded no imports. The axiom reader could not confirm that.")
    elif n:
        if owl.get("with_imports"):
            notes.append("The reader loaded these files together. Direct imports come from the main file. "
                         "Indirect imports come through other files.")
        else:
            notes.append("The check read each file separately. Loading them together is unconfirmed.")
    elif not itself and not disputed:
        notes.append("The header reader recorded no imports for the main file.")
    return count, " ".join(notes), different


def _import_list(row, pairs):
    graph, reading = row["connections"], row["listed"]
    _, scope, different = _import_summary(row)
    main = (reading.get("documents") or [reading])[0]
    root = _member_line("Main file", _file_name(main, row["name"]), _group_host(reading), "",
                        '<details><summary>Identifiers</summary>' + _identifier_lines(reading) + '</details>')
    lines = [root]
    for item, detail in zip(graph["import_closure"], graph["details"], strict=True):
        doc, peer, disputed, peer_disputed, masked = detail
        link = item["link"]
        level = link["level"]
        name = _file_name(doc, item["iri"])
        note = _arrival(doc, item["loaded"])
        if peer:
            listing = _peer(link["entry"], link["entry_name"])
            note += f'<div>Listing · {listing}</div>{_MATCH[level]}'
        elif level:
            note += (" " if note else "") + _MATCH[level]
        if level == "same-ontology-other-version":
            pairs.add((doc["ontology_iri"], doc["version_iri"], peer["version_iri"]))
        if doc.get("asked") in different:
            note += "<p>The readers disagree on this file’s imports.</p>"
        elif disputed:
            note += "<p>The readers disagree on the header of this import.</p>"
        if peer_disputed:
            note += "<p>The readers disagree on the main file’s header in the linked listing.</p>"
        if doc.get("import_note") == "different-iri":
            note += " The file gives a different identifier from the requested one."
        details = f'<p>Import IRI · {_value(item["iri"])}</p>'
        if masked:
            details += "<p>The record omits a query from this group of imports.</p>"
        if item["imported_by"]:
            details += f'<p>Imported from · {_value(item["imported_by"])}</p>'
        if doc.get("syntax"):
            details += _identifier_lines(doc)
        if peer:
            details += f'<p>Listed reading · {_date(peer)}</p>'
        more = f'<details><summary>Identifiers and path</summary>{details}</details>'
        kind = "Direct" if item["depth"] == 1 else "Indirect"
        lines.append(_member_line(kind, name, _group_host(doc), note, more))
    return f'<p>{scope}</p><ul class="relations">{"".join(lines)}</ul>'


def _version_pairs(pairs):
    if not pairs:
        return ""
    lines = "".join(f'<p>Ontology IRI · {_value(iri)}<br>In the import · {_value(source)}<br>'
                    f'In the listing · {_value(listed)}</p>' for iri, source, listed in sorted(pairs))
    return ('<div class="notice"><strong>Different version IRIs</strong>'
            '<p>These identifiers alone do not tell us whether the releases differ or which came first.</p>'
            + lines + '</div>')


def _importer_line(kind, item, source, note):
    more = (f'<details><summary>Import IRI and date</summary><p>{_value(item["iri"])}</p>'
            f'<p>Listed reading · {_date(source)}</p></details>')
    return _member_line(kind, _peer(item["id"], item["name"]), _group_host(source), note, more)


def _connections(row):
    graph = row.get("connections")
    if not graph:
        return ""
    reading = row["listed"]
    pairs = set()
    forward = _import_list(row, pairs)
    parts = ['<section class="flow"><h2 id="imports">Files in the listed reading</h2>',
             f'<p class="muted">Listed reading · {_date(reading)}</p>', forward, _version_pairs(pairs),
             '</section><section class="flow"><h2 id="imported-by">Listings that import this ontology</h2>']
    lines = []
    pairs = set()
    for field, kind in (("imported_by", "Direct"), ("imported_by_closure", "Indirect")):
        for item in graph[field]:
            source, doc = graph["sources"][item["id"]]
            if item["level"] == "same-ontology-other-version":
                pairs.add((doc["ontology_iri"], doc["version_iri"], reading["version_iri"]))
            lines.append(_importer_line(kind, item, source, _MATCH[item["level"]]))
    if lines:
        parts.append("<p>Each listed reading below loaded a file with this ontology IRI. "
                     "An indirect import goes through another file.</p>")
        parts.extend(['<ul class="relations">', *lines, '</ul>', _version_pairs(pairs)])
    elif not reading.get("ontology_iri"):
        parts.append("<p>No ontology IRI was recorded for this file, so the catalog cannot identify importers.</p>")
    elif not graph.get("uncounted"):
        parts.append("<p>No other listing qualifies for the confirmed importer count.</p>")
    if graph.get("uncounted"):
        parts.append('<h3>Same ontology IRI, outside the count</h3>'
                     '<p>These listings loaded a file with this ontology IRI. The bytes differ. '
                     'At least one file has no version IRI to compare.</p><ul class="relations">')
        for item, depth in graph["uncounted"]:
            source, doc = graph["sources"][item["id"]]
            if doc.get("version_iri"):
                reason = "The main file on this page states no version IRI."
            elif reading.get("version_iri"):
                reason = "The import states no version IRI."
            else:
                reason = "Neither file states a version IRI."
            parts.append(_importer_line("Direct" if depth == 1 else "Indirect", item, source, reason))
        parts.append("</ul>")
    parts.append('</section>')
    return "".join(parts)


def _detail(row, is_listing, other=None, records=None, assigned=None, book=None, import_keys=None):
    number = _number(row)
    key = _key(row) if is_listing or row.get("key") else None
    path = f"ontologies/{key}" if is_listing else f"submissions/{number}"
    retained = _retained_readings(row)
    entry = "Practice entry" if row.get("practice") else "Listing"
    label = f"{entry} {key}" if is_listing else f"Submission #{number}"
    if _withdrawn(row):
        label = f"Withdrawn · {label}"
    reference = row.get("listed") or row.get("latest") or {}
    name = row.get("name") if key and row.get("listed") else None
    title = name or reference.get("ontology_iri")
    if not key and title == row.get("address"):
        title = None
    source = ""
    if name:
        prop = reference.get("title_property") if name == reference.get("title") else None
        origin = prop or row.get("name_source")
        if origin in ("dcterms:title", "dc:title", "http://purl.org/dc/terms/title",
                      "http://purl.org/dc/elements/1.1/title"):
            note = "Name taken from the title in the ontology file."
        elif origin in ("rdfs:label", "http://www.w3.org/2000/01/rdf-schema#label"):
            note = "Name taken from the label in the ontology file."
        elif origin == "Address":
            note = "Name taken from the address of the ontology file."
        else:
            note = f"Recorded source of the name · {_value(origin)}"
        source = f'<p class="muted">{note}</p>'
    link = ""
    if is_listing:
        link = f'<a href="../../submissions/{number}/index.html">Submission #{number}</a>'
        if "versions" in row:
            link += ' <a href="#versions">Versions</a>'
    elif key:
        link = f'<a href="../../ontologies/{key}/index.html">Open {entry.lower()} {key}</a>'
    elif not row.get("simulated") and (project := repository()) and _project_url(project):
        link = f'<a href="{escape(project)}/issues/{number}">Open GitHub issue #{number}</a>'
    readings = []
    if key:
        readings.extend([("Listed reading", row.get("listed")), ("Last successful reading", row.get("last_successful"))])
    readings.append(("Latest attempt", row.get("latest")))
    banner = label if is_listing else _practice(row) + (label if title or key else "Submission")
    if not key:
        banner += " · Not listed"
    notice = november_notice(records, row, assigned)
    warning = "".join(f'<p class="notice">{_text(words)}</p>'
                      for words in (notice, header_notice(records, row, assigned)) if words)
    if choice := version_choice(records, row, assigned, notice, book=book):
        warning += f'<p class="notice">{choice}</p>'
    body = f"""
<div class="flow">
  {_simulation(row)}
  <p class="eyebrow">{banner}</p>
  <h1>{_value(title or label)}</h1>
  {_import_counts(row, key, here=True) if is_listing else ""}
  {source}
  {_withdrawal(row)}
  {_listed_note(row)}
  <p class="muted">Submitted address · {_value(row["address"])}</p>
  {_address_note(row)}
  {warning}
</div>
{_latest(row, other, notice=notice, retained=retained)}
<div class="links">{link}
  <a href="#evidence">Check the evidence</a>
  <a href="../../api/v1/{path}.json">View this record as JSON</a>
</div>"""
    if is_listing:
        body += _connections(row) + _versions(row)
    if key:
        cards = "".join(_reading_card(title, r, row["listed"].get("ontology_iri")) for title, r in readings)
        note = ""
        complete = [name for name, r in readings if r and r["outcome"] == "complete"]
        if complete and (_withdrawn(row) or "Latest attempt" not in complete):
            note = f'<p>“Complete as read” describes one check. {COMPLETE}</p>'
        body += f'<section><h2>Reading history</h2>{note}<div class="readings">{cards}</div></section>'
        body += _moves(row) + _timeline(row, retained)
    submitted = row.get("submitted")
    if row.get("retry_submitted"):
        readings.insert(0, ("Submitted address on retry", row["retry_submitted"]))
    if submitted and not any(submitted == check for _, check in readings):
        readings.insert(0, ("Earlier reading at the submitted address", submitted))
    alternate = row.get("alternate")
    if alternate:
        body += _alternate_note(row, alternate, submitted)
        readings.insert(0, ("Check at the ontology IRI", alternate))
    body += _http_warning(readings)
    body += '<section id="evidence" class="flow"><h2>Evidence as read</h2>'
    body += '<p>An IRI is an identifier. A version IRI identifies a particular version of the ontology. '
    body += 'An import names another document this ontology uses. '
    body += 'An axiom is a statement in the ontology.</p>'
    for name, reading in reversed(readings):
        if reading:
            opened = " open" if name == "Latest attempt" else ""
            summary = f'{name} · {_outcome(reading)} · {_date(reading)}'
            listed = bool(key and reading == row.get("listed"))
            link_files = opened and _limitation(reading)
            evidence = _evidence(reading, listed, row=row, show_title=bool(key),
                                 import_keys=import_keys,
                                 simulated=row.get("simulated"), anchor=_anchor(name) if link_files else "")
            body += f'<details{opened}><summary id="{_anchor(name)}">{summary}</summary>{evidence}</details>'
    if key:
        body += _event_evidence(row, retained)
    return _frame(label, "../../", body + "</section>", noindex=not is_listing)


def submission(row, *, other=None, records=None, assigned=None, book=None, import_keys=None):
    from .catalog import submission_move

    if row.get("duplicate_of") is not None:
        if move := submission_move(row, assigned):
            key, number = _key(move), _number(row)
            stamp = _date({"checked_at": move["moved_at"]})
            body = (f'<div class="flow">{_simulation(row)}<h1>Submission #{number}</h1>'
                    f'<p>On {stamp} the curator moved listing {key} from {_value(move["from"])} '
                    f'to {_value(move["to"])}. The listing kept its key and earlier checks.</p>'
                    f'<p><a href="../../ontologies/{key}/index.html">Open listing {key}</a></p>'
                    f'<p><a href="../../api/v1/submissions/{number}.json">View this record as JSON</a></p></div>')
            return _frame(f"Submission #{number}", "../../", body, noindex=True)
        for listing in (assigned or {}).values():
            if listing["number"] != row["duplicate_of"]:
                continue
            key = _key(listing)
            comparison = version_choice(records, row, assigned, "", book=book)
            note = f"<p>{comparison}</p>" if comparison else ""
            link = f'<p><a href="../../ontologies/{key}/index.html#versions">Versions of {key}</a></p>'
            return _duplicate(row, comparison=note + link, listings=assigned.values())
        return _duplicate(row)
    return _detail(row, False, other, records, assigned, book, import_keys)


def listing(row):
    if row.get("duplicate_of") is not None:
        raise ValueError("Duplicate submissions have no separate listing")
    return _detail(row, True, import_keys=row.get("import_keys"))


def _import_counts(row, key, *, here=False):
    connections = row.get("connections")
    if not connections or _withdrawn(row):
        return ""
    listed = row["listed"]
    importers = {item["id"] for field in ("imported_by", "imported_by_closure")
                 for item in connections[field]}
    outgoing, _, _ = _import_summary(row)
    m = len(importers)
    incoming = f'{m} confirmed {"importer" if m == 1 else "importers"}'
    if not listed.get("ontology_iri") and not m:
        incoming = "Importers unknown"
    page = "" if here else f"ontologies/{key}/index.html"
    context = "" if here else f' aria-describedby="name-{key}"'
    return ('<p class="import-counts">'
            f'<a href="{page}#imports"{context}>{outgoing}</a>'
            f'<a href="{page}#imported-by"{context}>{incoming}</a></p>')


def header_identifiers_read(reading):
    """A read file can lack a header. Unselected headers can have versions of their own."""
    unselected = reading.get("other_headers") and not reading.get("ontology_iri")
    return bool(reading.get("syntax") and not unselected)


def _entries(rows):
    cards = []
    for row in rows:
        key = _key(row)
        listed = row["listed"]
        title = row.get("name") or listed.get("ontology_iri") or key
        if listed.get("version_iri"):
            version = "Version IRI as read · " + _value(listed["version_iri"])
        elif header_identifiers_read(listed):
            # The other reader may have found a version, even under a different header.
            version = "No version IRI recorded" if _main_report(listed).get("version_iri") else "No version IRI stated"
        else:
            version = "Version IRI unknown"
        latest = row.get("latest")
        if _withdrawn(row):
            status = f'<p><strong>Withdrawn</strong> · {_value(row["withdrawn_reason"])}</p>'
            status += f'<p>Last recorded check · {_outcome(latest)} · {_date(latest)}</p>'
            status += '<p>The catalog no longer checks this listing.</p>'
        else:
            status = f'<p>Latest attempt · {_outcome(latest)} · {_date(latest)}</p>'
        status += _explanation(latest, row)
        if not _withdrawn(row):
            if (latest or {}).get("stop") and (opening := _limitation_opening(row, page=f"ontologies/{key}/index.html")):
                status += opening
            elif (latest or {}).get("stop"):
                address = _affected_files(latest, f"ontologies/{key}/index.html#evidence")
                if not address:
                    address = f'<p>Listing address · {_value(row.get("listed_address") or row["address"])}</p>'
                status += address + _stop_summary(row, page=f"ontologies/{key}/index.html")
            status += _listed_note(row) + _change(row)
        cards.append(f"""
<li class="panel">
  <div class="row-heading">
    <h3 id="name-{key}"><a href="ontologies/{key}/index.html">{_value(title)}</a></h3>
    <span class="label">{_practice(row)}{key}</span>
  </div>
  <p>Listed reading · {version} · {_date(listed)}</p>
  {_import_counts(row, key)}
  {status}
  <p><a href="ontologies/{key}/index.html#evidence">Check the evidence for {key}</a></p>
</li>""")
    return '<ul class="entries">' + "".join(cards) + "</ul>"


def _host_groups(listings):
    from . import groups

    hosts, hostless, unnamed = {}, [], []
    for row in listings:
        iri = row["listed"].get("ontology_iri")
        if not iri:
            unnamed.append(row)
        elif host := groups.host(iri):
            hosts.setdefault(host, []).append(row)
        else:
            hostless.append(row)

    sets = [(_value(host), hosts[host]) for host in sorted(hosts)]
    if hostless:
        sets.append(("Ontology IRI without a host", hostless))
    if unnamed:
        sets.append(("No ontology IRI in the listed reading", unnamed))
    sections, links = [], []
    for i, (label, members) in enumerate(sets, 1):
        count = len(members)
        opened = " open" if count <= 10 else ""
        links.append(f'<li><a href="#host-{i}">{label} ({count})</a></li>')
        sections.append(f'<details class="host-group"{opened}><summary id="host-{i}">{label}'
                        f' <span class="count">{count} {"listing" if count == 1 else "listings"}</span>'
                        f'</summary>{_entries(members)}</details>')
    if len(sets) > 4:
        sections.insert(0, '<details class="host-menu"><summary>Jump to a group</summary>'
                        f'<ul>{"".join(links)}</ul></details>')
    return "".join(sections)


def _daily_summary(check):
    if not check:
        return ""
    runs = "1 scheduled run" if check["run_count"] == 1 else f'{check["run_count"]} scheduled runs'
    status = "Complete" if check["complete"] else "Incomplete"
    return (f'<p class="muted">Daily check · {check["date"]} UTC · {status} · '
            f'{check["covered"]} of {check["total"]} covered in {runs}. '
            'These totals include practice entries. Coverage counts attempts, even when a file did not arrive.</p>')


def _run_summary(run, records):
    if not run:
        return '<p class="muted">No catalog run recorded yet.</p>'
    # A run can include entries whose cards are unavailable or have since been withdrawn.
    kinds = {r["key"]: r["practice"] for r in records
             if r.get("key") and r.get("duplicate_of") is None and type(r.get("practice")) is bool}

    def identified(keys):
        return isinstance(keys, list) and all(isinstance(k, str) and k in kinds for k in keys)

    values = []
    checked = run.get("checked")
    present = {kinds[k] for field in ("checked", "not_checked") if isinstance(run.get(field), list)
               for k in run[field] if isinstance(k, str) and k in kinds}
    mixed = len(present) == 2
    attempts = "attempted"
    if not mixed and checked and identified(checked) and all(kinds[k] for k in checked):
        attempts = "practice entry attempted" if len(checked) == 1 else "practice entries attempted"
    other, skipped = run.get("other"), run.get("skipped")
    if isinstance(other, list) and isinstance(skipped, dict) and all(isinstance(k, str) for k in other):
        newer = {key for key, reason in skipped.items() if reason == "same-or-newer-check"}
        run = dict(run, other=[k for k in other if k not in newer],
                   superseded=[k for k in other if k in newer])
    for field, label in (("checked", attempts), ("read", "read"),
                         ("not_received", "not received"), ("other", "other attempts"),
                         ("superseded", "superseded by a newer check"),
                         ("not_checked", "not attempted")):
        value = run.get(field)
        split = ""
        if isinstance(value, list):
            if mixed and value and identified(value):
                n = sum(kinds[key] for key in value)
                m = len(value) - n
                parts = []
                if m:
                    parts.append(f'{m} {"listing" if m == 1 else "listings"}')
                if n:
                    parts.append(f'{n} practice {"entry" if n == 1 else "entries"}')
                split = f' ({" and ".join(parts)})'
            value = len(value)
        if type(value) is int and value >= 0 and (value or field not in ("other", "superseded", "not_checked")):
            if field == "other" and value == 1:
                label = "other attempt"
            values.append(f"{value} {label}{split}")
    return f'<p class="muted">Latest catalog run · {" · ".join([_date(run), *values])}</p>'


def _project_url(url):
    match = re.fullmatch(r"https://github\.com/([a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*)/([a-zA-Z0-9._-]{1,100})", url)
    return bool(match and len(match[1]) <= 39 and match[2] not in (".", ".."))


def _submission_form(url):
    if url is None:
        return "<p>Open a submission issue in the catalog’s GitHub repository.</p>"
    suffix = "/issues/new?template=add-an-ontology.yml"
    if not isinstance(url, str) or not url.endswith(suffix) or not _project_url(url.removesuffix(suffix)):
        raise ValueError("Invalid submission form URL")
    return f'<p><a href="{escape(url)}">Open the submission form on GitHub</a></p>'


def home(rows, run=None, submit_url=None, *, grouped=True, run_records=None, daily_check=None):
    listings, withdrawn, practice = [], [], []
    for row in rows:
        if row.get("key") and row.get("duplicate_of") is None:
            if row.get("practice"):
                practice.append(row)
            elif _withdrawn(row):
                withdrawn.append(row)
            else:
                listings.append(row)
    count = len(listings)
    cards = ""
    if listings:
        if grouped:
            cards = ('<p class="group-switch"><strong>Grouped by IRI host</strong>'
                     '<a href="submission-order.html#listings">Show in submission order</a></p>'
                     '<p>The host is the part like example.org in an ontology IRI. A shared host does not imply a common project, '
                     'publisher or owner.</p>')
        else:
            cards = ('<p class="group-switch"><strong>Submission order</strong>'
                     '<a href="index.html#listings">Group by IRI host</a></p>')
        cards += ('<p class="muted">Counts cover direct and indirect imports in the listed readings. '
                  'Recorded imports include failed requests. A confirmed importer loaded the ontology, '
                  'possibly with a different version IRI.</p>')
        cards += _host_groups(listings) if grouped else _entries(listings)
    elif not withdrawn:
        cards = '<p class="muted">No real ontologies are listed yet.</p>'
    past = ""
    if withdrawn:
        past = f"""
<section class="flow">
  <h2>Withdrawn listings ({len(withdrawn)})</h2>
  <p>The catalog no longer checks these listings. They are excluded from the current count.</p>
  {_entries(withdrawn)}
</section>"""
    examples = ""
    if practice:
        examples = f"""
<section class="flow">
  <h2>Practice entries</h2>
  <p>These invented examples are excluded from the listing count.</p>
  {_entries(practice)}
</section>"""
    body = f"""
<div class="flow">
  <h1>{NAME}</h1>
  <p class="intro">Find ontologies and see which files the catalog read, when it checked them and what changed.</p>
  <p>An ontology IRI identifies an ontology. A version IRI identifies a particular version of it.</p>
  <div class="links"><a href="#listings">Browse listings</a>
    <a href="#submit">How to submit an ontology</a>
    <a href="api/v1/index.json">View the catalog as JSON</a></div>
  {_run_summary(run, rows if run_records is None else run_records)}{_daily_summary(daily_check)}
</div>
<section class="flow">
  <div class="row-heading">
    <h2 id="listings">Listed ontologies</h2>
    <span class="count">{count} {"listing" if count == 1 else "listings"}</span>
  </div>
  {cards}
</section>
{past}
{examples}
<section class="notice" id="submit">
  <h2>Submit an ontology</h2>
  <p>{INCLUSION}</p>
  {_submission_form(submit_url)}
  <p>Enter the public address of the ontology file once. Leave out passwords and access tokens.
  Keep the GitHub issue number to follow the check.</p>
</section>"""
    return _frame("Browse" if grouped else "Submission order", "", body, "Catalog")


def about(*, preview=False):
    reporting = ("This preview simulates the axiom reader’s report." if preview
                 else "OWL API reports the axioms it read.")
    project = repository()
    action = "Open an issue in the catalog’s GitHub repository"
    if project and _project_url(project):
        action = (f'<a href="{escape(project)}/issues/new">Open a GitHub issue</a> in the '
                  f'<a href="{escape(project)}">catalog repository</a>')
    return _frame("About", "../", f"""
<div class="flow">
  <h1>About the catalog</h1>
  <p class="intro">This catalog is a service to the ontology community.
  Inclusion in it does not imply endorsement or certification by the National Center for Ontological Research (NCOR).
  Each reading describes an ontology file at the time of a check. A publisher can change that file later.</p>
  <a href="../api/v1/about.json">View the catalog information as JSON</a>
</div>
<section class="flow">
  <h2>Using the catalog’s records</h2>
  <p>The catalog’s own records are under <a href="{CC0_URL}">{CC0_NAME}</a>.
  To the extent possible under law, all copyright and related or neighboring rights to them are waived.
  Words that a record quotes from an ontology’s file, such as its title
  and its identifiers, remain its publisher’s.</p>
</section>
<section class="flow">
  <h2>Request a correction or removal</h2>
  <p>The catalog maintainers are the people who run the checks and look into reported problems.</p>
  <p>{action}. Include the listing link and describe what needs to change.</p>
</section>
<section class="flow">
  <h2>Reading a listing</h2>
  <h3 id="glossary">Glossary</h3>
  <dl>
    <dt>Ontology IRI</dt><dd>An identifier for an ontology across its versions.</dd>
    <dt>Version IRI</dt><dd>An identifier for one version. A file can omit it.</dd>
    <dt>Ontology series</dt><dd>OWL 2’s term for the versions of an ontology that share its ontology IRI.
    Under Versions, a listing shows files in the saved readings that state its ontology’s IRI.
    The catalog does not establish who made them.</dd>
    <dt>Unreviewed submission</dt><dd>A submission the curator has yet to decide on.
    Versions leaves out files seen only in such submissions unless the catalog found them at the ontology IRI.</dd>
  </dl>
  <p>{INCLUSION} RDF is a way to describe things and the relationships between them.
  A curator checks the record and the identity of the submission before listing it.</p>
  <p>The catalog uses two programs. The header reader looks for identifiers and imports in each file.
  It reads RDF/XML, Turtle and OWL/XML. Files in other formats go unread.
  The other program reads the axioms, the statements in the ontology.</p>
  <p>Two ontology IRIs count as the same if they are equal after three changes: HTTP or HTTPS at the start is dropped,
  the host name is put in lowercase, and any / or # at the end is dropped.</p>
  <p>The catalog can finish reading a submission before the curator decides whether to list it.
  In its JSON record,
  <code>latest</code> gives the result. Until listing, <code>listed_address</code> is a candidate address
  and <code>key</code>, <code>listed</code> and <code>last_successful</code> are null.</p>
  <p>The curator is the person who decides what the catalog lists.
  The curator chooses which check to show as the listed reading. That check may have stopped after
  the main file arrived. Later checks do not replace it automatically.
  The latest attempt records what happened even if the check stopped.</p>
  <p>For an ontology that has no listing yet, the label “listed” lets the listing stand at the ontology’s
  own IRI, where that returns the ontology. The label “listed as entered” lets it stand at the address
  that was entered. For an ontology that has a listing already, only “listed as entered” changes where
  the listing stands. A move keeps the listing’s key and history.</p>
  <p>The last successful reading is the latest check in which both readers loaded all the files
  and agreed on each file’s imports. They must also agree on the ontology and version identifiers
  unless the axiom reader chose another ontology declared in the same file.
  If the listed check read the header, the main file’s ontology identifier must match the listing,
  including when both have none. If the header was unreadable, a later check can supply an identifier
  for comparison. That check alone cannot assign the identifier to this listing.
  Until a check meets these conditions the record shows no successful reading.
  The last successful reading may predate the one the curator chose.
  A successful check can still be incomplete as read. The axiom reader may have left statements
  unread or found a property whose declaration it could not confirm.</p>
  <p>The code <code>axiom-guessed</code> concerns an annotation property, a property used for information
  such as a title or a note. The axiom reader inferred that use or found no declaration for the property
  in the file or its imports. The second case can occur even when the reader reported no guesses.</p>
  <p>Even if a reader stopped, the catalog can compare the bytes of two copies of the main file.
  That comparison alone says nothing about changes to imports.</p>
  <p>A file can import another file. An import can change while the main file stays the same.
  A SHA-256 digest identifies the bytes the catalog received. The fingerprint combines the addresses and digests of the files checked.</p>
  <p>A withdrawn listing keeps its identifier, the reason for withdrawal and the history of earlier checks.
  The catalog stops checking it.</p>
  <p>The JSON link on a record opens the machine-readable evidence. Dates use coordinated universal time (UTC).</p>
</section>
<section class="flow">
  <h2>How far the checks go</h2>
  <p>The catalog ties each claim to the files it read. It never edits a file.
  “As read” means the claim describes what the reader found in those particular files at that time.</p>
  <p>For each request, the evidence shows the address requested, any recorded redirects,
  the address that answered and the HTTP response code where available. For a file it received,
  the catalog records the byte count and SHA-256 digest. It marks any query it omitted from a recorded address.</p>
  <dl>
    <dt>Complete as read</dt>
    <dd>{COMPLETE} See the evidence for limits on what each reader understood.</dd>
    <dt>Incomplete as read</dt>
    <dd>The reader reported some axioms, but at least one of the following applies.
      <ul><li>A check stopped.</li><li>The readers disagreed.</li>
      <li>The reader reported a limitation, such as a statement it could not read.</li></ul></dd>
    <dt>No request made</dt>
    <dd>The catalog did not ask for the file. Its address rules prevented the request,
    or the daily check ended before it reached this file.</dd>
    <dt>No file received, no complete file confirmed or no axioms read</dt>
    <dd>The check returned no usable axiom reading. The record gives the reason and a next step.</dd>
    <dt>No axiom count</dt>
    <dd>The catalog has no usable report from the axiom reader. The number of axioms is unknown.</dd>
    <dt>Catalog error</dt>
    <dd>The catalog could not produce a reliable result. This tells you nothing about the file.</dd>
  </dl>
  <p>“Header only” means the catalog checked the header and has yet to check the axioms.</p>
  <p>OWL 2 expects one ontology header in an RDF document. When a file has none or has several,
  the catalog reports what it found as read. Where several remain after excluding imports,
  the reader chooses by address, then version identifier, then number of statements, then identifier order.</p>
  <p>{reporting} Guessed declarations and statements left unread
  can limit that reading. The evidence shows available counts and up to twenty examples per group
  from the listed reading. A missing count leaves that question open.</p>
  <p>For OWL/XML the catalog counts statements it leaves unread. An opening tag with one or more
  unread attributes counts once. If the XML check stops, the count covers only the part it reached.
  If the XML check finishes and the axiom reader then stops, the statement count covers the whole file
  even though the reader recorded no axiom count.
  Earlier checks may have no count. OWL/XML gives annotation properties their type directly,
  even when the file omits a separate declaration.</p>
  <p>The catalog accepts two spellings that go beyond the OWL/XML schema. It reads a prefix
  written <code>x:</code> as <code>x</code>. Within one file, <code>nodeID="a"</code> and
  <code>nodeID="_:a"</code> identify the same anonymous individual. The name after
  <code>_:</code> must still meet the schema’s rule.</p>
  <p>The catalog does not check whether a literal’s text has a form allowed by its datatype.
  The allowed forms make up the datatype’s lexical space. For example, counting a statement
  does not establish that a value marked as an integer is written as one.</p>
  <p>A header alone cannot establish that every import was read, that every axiom was understood
  or that the ontology is consistent.</p>
</section>
<section class="flow">
  <h2>Which files go together?</h2>
  <p>The main file and the files it imports, directly or through other files, form its import closure.
  Each file keeps its own name and identifiers. The catalog follows up to five import steps and checks
  up to 100 files, including the main file. It shows a known import even when a check stops short of it.</p>
  <p>For each listing, look under “Files in the listed reading”. The catalog compares the exact ontology
  IRIs in the two files. It reports matching file digests as “Same bytes”. Otherwise it compares version
  IRIs when both are available. Different IRIs alone cannot tell us whether releases differ.</p>
  <p>The count of confirmed importers includes each listing once, whether it imports the file directly
  or through another file. Its reader must have loaded the file. The catalog must also match the bytes
  or compare both version IRIs. Practice entries link only to each other.</p>
  <p>Under Versions, “Imported by” shows where the catalog saw a file as an import.
  It can include checks that did not confirm loading the files together.</p>
</section>
<section class="flow">
  <h2>What is still missing</h2>
  <p>The site has no search box for ontologies yet. The site and API do not yet offer term search,
  comparisons, statistics beyond basic axiom counts, classification or reasoning.</p>
</section>""", "About")
