"""Reconstruct the requested work without running any parser or trusting its filenames."""

from datetime import datetime, timedelta
import os
from pathlib import Path
import re

from .catalog import number, submissions, version_book
from . import daily, history, keys, waits
from .disclosure import check_runner, protect
from .evidence import MAX_RESULT, digest, fault, has_file, load, packed, require, step_lost, utc, validate
from .files import comment, save
from .jobs import address_stop, approval, binding, check_plan, next_check, plan, secondary, unasked
from .reading import target, utc_now
from .register import active, can_be_listed, candidate, pending, recheck, site_url
from .pages import REVIEW, address_change, attempt_outcome, header_notice, issue_stop, november_notice, separate_result
from .pages import axiom_note, duplicate_advice, version_choice
from .process import _stopped
from .stops import place

_COUNT = re.compile(r"result-(0|[1-9][0-9]{0,5})\.json")


class CheckBatchTooOld(ValueError):
    """A new Check run is needed. Repeating the record job cannot refresh this batch."""


def _intake_origin(wanted, start):
    """Use a clock outside the artifact, before the reader opened a file."""
    if (wanted["execution"] and os.getenv("GITHUB_ACTIONS") == "true"
            and os.getenv("GITHUB_EVENT_NAME") == "issues"):
        # This event belongs to the record job. The fetch may start after a pause ends.
        path = Path(os.environ["GITHUB_EVENT_PATH"])
        require(path.is_absolute())
        issue = load(path)["issue"]
        require(issue["number"] == wanted["number"])
        return utc(issue["updated_at"])
    return start


def _could_have_skipped(previous, data, origin, start, form_changed):
    if not previous or not previous["address"]:
        return False
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        # Manual jobs take fresh copies of both the form and the account count.
        return form_changed
    # An issue job cannot establish that no check was due by its own account
    # of the form or count. A rerun can reuse an event older than the saved
    # reading. Conversely, the fetch can start after a pause ends.
    until = next_check(previous, data)
    checked = utc(previous["latest"]["checked_at"])
    return bool(until) and (checked <= origin < until or checked <= start < until)


def _checked(value, address, start):
    result = validate(protect(value), address, stored=False)
    require(start <= result["checked_at"] <= utc_now())
    require(not result["documents"] or start <= result["documents"][0]["started"])
    return result


def _result(path, item, intake, start):
    # A result is bound to its ordinal in the run. Never decode an oversized
    # reply. Keep an explicit catalog fault for that check and continue.
    # load checks file type and length before opening the result.
    row = load(path, MAX_RESULT)
    check_runner(row)
    require(type(row) is dict and row.keys() == {"ref", "submitted", "alternate"})
    require(packed(row["ref"]) == packed(item["ref"]))
    address = item["address"]
    first = _checked(row["submitted"], address, start)
    require(first.get("address_rule") == item.get("rule"))
    if item["stop"]:
        require(not first["documents"] and first["stop"]["code"] == item["stop"])
    else:
        require((first["stop"] or {}).get("code") not in {"address-query", "open-limit"})
    alternate = row["alternate"]
    iri = secondary(address, first) if intake and address else None
    if iri:
        require(alternate is not None)
        _checked(alternate, iri, start)
        if code := address_stop(iri):
            require(not alternate["documents"] and alternate["stop"]["code"] == code)
    else:
        require(alternate is None)
    return first, alternate


def _writer_result(item):
    # A stop in the writer's plan is known even if the reader supplied no
    # usable evidence. Never reconstruct an address from the reader's reply.
    if item["stop"]:
        return _stopped(item["stop"], item.get("rule"))
    return fault()


def _no_attempt(first):
    code = (first["stop"] or {}).get("code")
    return code == "run-limit" or unasked(first) or (not first["documents"] and code in {
        "address-not-accepted", "address-query", "open-limit", "retry-later", "scope-time", "scope-bytes"})


def _catalog_fault(first):
    return first["outcome"] == "error" or step_lost(first)


def _counts_for_day(reading, *, refused=False):
    # A refused check result is stored as a catalog fault. Use the full
    # reading for an earlier placement too, including its axiom step.
    return not refused and not _no_attempt(reading) and not _catalog_fault(reading)


def _package(args, scheduled):
    folder = args.results
    require(folder.is_dir() and not folder.is_symlink())
    summary = load(folder / "summary.json")
    require(type(summary) is dict and summary.keys() == {"plan", "started", "binding"})
    start = utc(summary["started"])
    now = utc_now()
    require(start <= now and re.fullmatch(r"[0-9a-f]{64}", summary["plan"]))
    # Match the hosted read jobs' time limits. A backdated intake must not
    # silently consume the six-hour wait before the writer even sees it.
    age = datetime.fromisoformat(now) - datetime.fromisoformat(start)
    submitted_count = getattr(args, "open_by_account", 0)
    require(submitted_count >= 0)
    if args.kind == "check":
        if age > timedelta(minutes=190):
            raise CheckBatchTooOld
        # A retry can find a current listing already covered by a later start.
        expected = check_plan(args.records, args.data, args.only, allow_missing=True, include_covered=True)
        current = {item["ref"]: item for item in expected["items"]}
        expected["items"] = daily.remaining(expected["items"], scheduled)
        due = {item["ref"] for item in expected["items"]}
    else:
        expected = plan(args, over=submitted_count > 25)
    wanted = binding(expected)
    sent = summary["binding"]
    require(type(sent) is dict and sent.keys() == wanted.keys())
    require(sent["kind"] == wanted["kind"] and sent["execution"] == wanted["execution"])
    changed = {}
    discard = False
    if args.kind == "check":
        require(sent["only"] == wanted["only"] and type(sent["checks"]) is list)
        planned = sent["checks"]
        for key, listed, before in planned:
            require(keys.valid(key) and (not args.only or args.only == key))
            require(all(re.fullmatch(r"[a-f0-9]{64}", v) for v in (listed, before)))
        require(len({row[0] for row in planned}) == len(planned))
    else:
        require(sent["number"] == wanted["number"])
        if sent["kind"] == "none":
            planned = []
        else:
            require(type(sent["requested"]) is bool and type(sent["form"]) is str
                    and re.fullmatch(r"[0-9a-f]{64}", sent["form"]))
            planned = [None] if sent["requested"] else []
            form_changed = sent["form"] != wanted["form"]
            row_changed = sent["before"] != wanted["before"]
            late = age > timedelta(minutes=60)
            origin = _intake_origin(wanted, start)
            if not wanted["requested"]:
                if row_changed or sent["requested"] or form_changed:
                    changed[str(expected["number"])] = "submission-changed"
            elif start < origin:
                # A claim to predate the run cannot erase the wait, even on a retry.
                discard = True
            elif late and sent["requested"] and expected["number"] in submissions(args.data):
                # The record job may be delayed or repeated after a successful
                # write. An expired result says nothing about the saved reading.
                changed[str(expected["number"])] = "result-too-old"
            elif row_changed and os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
                # Manual checks bypass the wait and can legitimately race.
                changed[str(expected["number"])] = "submission-changed"
            elif not sent["requested"] and not row_changed:
                previous = submissions(args.data).get(expected["number"])
                if _could_have_skipped(previous, args.data, origin, start, form_changed):
                    expected.update(skip="retry-now", items=[])
            else:
                # For an issue event a concurrent check of this address
                # would already be blocking a retry in the writer's plan.
                discard = row_changed or form_changed or late
    indices = set()
    for path in folder.iterdir():
        if path.name == "summary.json":
            continue
        match = _COUNT.fullmatch(path.name)
        require(match and path.is_file() and not path.is_symlink())
        indices.add(int(match[1]))
    require(indices == set(range(len(indices))) and len(indices) <= len(planned))
    report = {}
    applied = 0
    results, faults, overtaken = [], {}, []
    for i in range(len(indices)):
        if args.kind == "check":
            ref, listed, before = planned[i]
            item = current.get(ref)
            if item is None or item["listed"] != listed:
                changed[ref] = "listing-changed" if item else "no-longer-current"
                continue
            if ref not in due:
                changed[ref] = "already-checked-today"
                continue
        elif changed or discard:
            continue
        else:
            item = expected["items"][0]
        try:
            first, alternate = _result(folder / f"result-{i}.json", item, args.kind == "intake", start)
        except (ValueError, KeyError, TypeError, IndexError, OverflowError, AttributeError, RecursionError) as error:
            # Keep the writer's own stop or record a fresh service fault.
            # Other results in this run are independent.
            first, alternate = _writer_result(item), None
            faults[str(item["ref"])] = place(error)
        if args.kind == "check" and (first["checked_at"] < item["latest"] or
                (before != item["before"] and first["checked_at"] == item["latest"])):
            changed[ref] = "same-or-newer-check"
            # Keep the newer history. A sound scheduled attempt for this exact
            # approval still happened, even if every result lost this race.
            if scheduled is not None and _counts_for_day(first, refused=ref in faults):
                overtaken.append(ref)
            continue
        results.append((item, first, alternate))
        if str(item["ref"]) not in faults:
            applied += 1
    if args.kind == "intake" and expected["items"] and not (results or changed):
        item = expected["items"][0]
        results.append((item, _writer_result(item), None))
        if not indices:
            report["missing"] = 1
    if faults:
        report.update(faults=faults, refused=len(faults))
    elif discard and indices:
        report["refused"] = len(indices)
    # Count results whose possible Retry-After values the writer cannot use.
    # Never trust a wait in a refused, superseded or unopened result.
    if len(indices) > applied:
        report["results_excluded_from_waits"] = len(indices) - applied
    batch = digest(summary) if scheduled is not None else None
    return expected, results, changed, report, overtaken, batch


def _link(n):
    # The repository identifier comes from the hosted job, never from the form.
    base = site_url()
    route = f"submissions/{number(n)}/"
    return f"{base}/{route}" if base else route


def _missing_main(check):
    """Keep the last usable pair when the main header could not be read."""
    docs = check["documents"]
    return check["outcome"] == "error" or not docs or not docs[0].get("syntax")


def _main_paused(check):
    """A pause at a redirect destination still prevents a check of the file."""
    docs = check["documents"]
    main = docs[0] if docs else check
    return (main.get("stop") or {}).get("code") == "retry-later"


def _pending_attempt(number, address, first, alternate, previous):
    row = pending(number, address, first, alternate)
    if not previous:
        row["first_checked_at"] = first["checked_at"]
        return row
    if not address or previous["address"] != address:
        return row
    require(not previous["key"] and not previous.get("duplicate_of"))
    # Only retry_submitted identifies latest as a stop at the chosen IRI.
    failed_at = previous.get("pending_iri_stop_at")
    if previous.get("retry_submitted") and not (_main_paused(previous["latest"]) or step_lost(previous["latest"])):
        failed_at = previous["latest"]["checked_at"]
    # An attempt that failed in the axiom step, but not for a cause in the file, replaces no reading with its report.
    lost = step_lost(first) and "owl" in previous["submitted"]
    if lost or _missing_main(first) and not has_file(first):
        # A failed retry must not authorize listing either older reading.
        kept = dict(previous, latest=first)
        kept.pop("retry_submitted", None)
        if failed_at and (_main_paused(first) or first["outcome"] == "error" or lost):
            kept["pending_iri_stop_at"] = failed_at
        else:
            kept.pop("pending_iri_stop_at", None)
        return kept
    iri = first["ontology_iri"]
    chosen = previous.get("alternate")
    lost = bool(alternate and chosen) and step_lost(alternate) and "owl" in chosen
    if (alternate and (_missing_main(alternate) or lost) and chosen and iri
            and iri == previous["listed_address"] == candidate(previous["submitted"], chosen)[0]):
        # Keep the latest stop to block approval. Neither a pause nor a failed axiom step counts as a failure at the
        # ontology IRI, and neither erases the date of an earlier one.
        if _main_paused(alternate) or lost or not failed_at:
            kept = dict(previous, retry_submitted=first, latest=alternate)
            if failed_at:
                kept["pending_iri_stop_at"] = failed_at
            return kept
        # On a second failure use the current submission, just as on a new
        # form. No earlier reading can make this new reading listable.
        row["previous_iri_stop_at"] = failed_at
    if "first_checked_at" in previous:
        row["first_checked_at"] = previous["first_checked_at"]
    return row


def _intake(args, expected, results):
    n = expected["number"]
    skip = expected["skip"]
    if skip == "edited":
        return "The address changed. The existing submission is unchanged. Use the form for a new address."
    if skip in ("cooldown", "open-limit", "retry-now"):
        message = "We kept the previous check."
        if skip == "retry-now":
            message += " Close and reopen this issue now to check again."
        if skip == "open-limit":
            message += " Please wait until you have no more than 25 issues in the last 24 hours."
            if not expected["retry_at"]:
                message += " Then close and reopen this issue."
        if expected["retry_at"]:
            message += (" The server asked the catalog to wait." if expected.get("held_back")
                        else " We can check this issue once every six hours.")
            message += f" Close and reopen this issue at or after {expected['retry_at']}."
        return f"{message} [Open submission #{n}]({_link(n)})."
    if skip == "listed":
        if submissions(args.data)[n].get("status") == "withdrawn":
            return f"This listing was withdrawn. [Open the record]({_link(n)})."
        return f"This ontology already has a listing. [Open the record]({_link(n)})."
    if type(skip) is int:
        saved = submissions(args.data)
        if saved.get(n, {}).get("duplicate_of") == skip:
            if any(move["submission"] == n for move in saved[skip].get("moves", [])):
                return (f"The curator used this submission to change the listing address for "
                        f"[submission #{skip}]({_link(skip)}). Reopening this issue did not check the address again.")
            return (f"This submission was marked as a duplicate of [submission #{skip}]({_link(skip)}). "
                    "Reopening this issue did not check the address again. "
                    f"{duplicate_advice(saved[n], saved.values())}")
        prior = saved[skip]
        state = "The earlier listing was withdrawn" if prior.get("status") == "withdrawn" else "This address is already listed"
        return f"{state}. [Open submission #{skip}]({_link(skip)})."
    require(len(results) == 1)
    item, first, alternate = results[0]
    saved = submissions(args.data)
    previous = saved.get(n)
    row = _pending_attempt(n, item["address"], first, alternate, previous)
    repeated_limit = (previous and not previous["address"] and item.get("stop") == "open-limit"
                      and (previous["latest"]["stop"] or {}).get("code") == "open-limit"
                      and (first["stop"] or {}).get("code") == "open-limit")
    if not repeated_limit:
        # A label cannot choose a reading recorded after it. The page shows the reading only some minutes later.
        save(args.data / "submissions" / f"{n}.json", dict(row, recorded_at=utc_now()))
    latest = row["latest"]
    result = attempt_outcome(row)
    try:
        # A listing's first readable name can be in a later check, outside its submission file.
        assigned = active(args.records, args.data) if args.records is not None and (
            can_be_listed(row) or row.get("retry_submitted")) else {}
        notice = november_notice(args.records, row, assigned)
        other_header = header_notice(args.records, row, assigned)
        # A retry can replace a pending reading. Compare only what remains for the page.
        choice = version_choice(args.records, row, assigned, notice, issue=True,
                                book=version_book(assigned, saved | {n: row}) if assigned else None)
    except (OSError, keys.RegisterFault, ValueError, KeyError, TypeError, IndexError, OverflowError,
            AttributeError, RecursionError):
        # Only the notices are optional. Approval and the catalog still check the records.
        notice = other_header = choice = ""
    if latest["stop"]:
        detail = issue_stop(row, notice=notice)
    else:
        detail = " ".join(filter(None, (axiom_note(latest), notice or (REVIEW if can_be_listed(row) else ""))))
    detail = " ".join(filter(None, (detail, other_header, separate_result(row),
                                    address_change(row, notice=notice))))
    if choice:
        detail += "\n\n" + choice
    # Markdown hides a bare XML declaration and can read underscores in an encoding name as emphasis.
    detail = re.sub(r"<\?xml [^<>`\n]*\?>", r"`\g<0>`", detail)
    detail = re.sub(r"(?<=encoding “)[A-Za-z][A-Za-z0-9._-]*(?=”)", r"`\g<0>`", detail)
    message = f"{result}. {detail}\n\n[Open submission #{n}]({_link(n)})."
    if item["address"]:
        for prior in sorted(saved.values(), key=lambda p: p["number"]):
            check = prior.get("submitted") or prior["latest"]
            if (prior["number"] < n and check.get("syntax") and check.get("documents")
                    and check["documents"][0].get("asked") == target(item["address"])):
                other = prior["number"]
                message += f" This address was also read for [submission #{other}]({_link(other)})."
                break
    return message


def accept(args):
    # Each push retry starts a fresh writer on a fresh pair of branch tips.
    scheduled = daily.progress(args.data, args.only) if args.kind == "check" else None
    if scheduled and scheduled["complete"]:
        return {"checked": 0, "not_checked": 0, "scheduled": "already recorded"}
    expected, results, changed, report, overtaken, batch = _package(args, scheduled)
    # Replaying the same validated read job is not a second scheduled run.
    # In particular, yesterday's results cannot complete today's check.
    if batch and daily.already_placed(args.data, batch):
        return {"checked": 0, "not_checked": 0, "scheduled": "already recorded"}
    if expected["kind"] == "none":
        comment(args.comment, "This issue does not match the submission form, so nothing was checked. "
                              "Please submit a new form with just one address.")
        return {"checked": 0}
    if args.kind == "intake":
        count = len(results)
        if changed:
            n = expected["number"]
            other = expected["skip"]
            ref = other if type(other) is int else n
            if changed[str(n)] == "result-too-old":
                message = ("The check result was too old to record. We kept the previous record. "
                           "Close and reopen this issue to request a new check.")
            else:
                message = "The submission changed during the check. No reading was replaced."
            comment(args.comment, f"{message} [Open submission #{ref}]({_link(ref)}).")
        else:
            comment(args.comment, _intake(args, expected, results))
    else:
        rows = active(args.records, args.data)
        report["catalog_errors"] = sum(_catalog_fault(first) for _, first, _ in results)
        for item, first, _ in results:
            recheck(args.data, rows[item["ref"]], first, utc_now())
        # If the next run could not read what this one recorded, stop here, and nothing is published.
        active(args.records, args.data)
        note = dict(checked_at=utc_now(), checked=[], read=[], not_received=[], other=[])
        # A superseded attempt contributes no finding to this run. Its newer
        # result is already recorded. The skipped map below gives the reason.
        note["checked"].extend(overtaken)
        note["other"].extend(overtaken)
        # A replay can arrive after midnight with no surviving batch record.
        # The latest reading matches the last history line. Its date alone
        # cannot tell whether the newer run reached the listing.
        day = note["checked_at"][:10]
        same_day = [key for key in overtaken
                    if rows[key]["history"][-1]["checked_at"][:10] == day
                    and _counts_for_day(rows[key]["latest"])]
        credit = set(same_day)
        for item, first, _ in results:
            if _no_attempt(first):
                continue
            ref = item["ref"]
            if _counts_for_day(first, refused=ref in report.get("faults", {})):
                credit.add(ref)
            note["checked"].append(ref)
            received, read = history.progress(first)
            category = "read" if read else "not_received" if received is False else "other"
            note[category].append(item["ref"])
        checked = set(note["checked"])
        count = len(checked)
        note["not_checked"] = [item["ref"] for item in expected["items"] if item["ref"] not in checked]
        if changed:
            note["skipped"] = changed
        # A run with no surviving results cannot replace the later run it lost to.
        if results or not changed:
            save(args.data / "runs" / "latest.json", note)
        if scheduled is not None:
            if scheduled["day"] != day:
                scheduled = daily.start(day)
            # Recount against every approval, including the ones an earlier
            # scheduled run covered. At midnight only this batch gains credit.
            all_items = [{"ref": key, "listed": approval(row)} for key, row in rows.items()
                         if row.get("status") != "withdrawn"]
            if not daily.record(args.data, scheduled, all_items, credit, batch, same_day):
                report["scheduled"] = "Could not save daily progress. The next start may repeat checks."
    for item, first, second in results:
        # Only the writer's own plan can say whose pause an unlisted submission may tell.
        submitted = (item["address"] or "") if args.kind == "intake" else None
        waits.record(args.data, filter(None, (first, second)), submitted=submitted)
    waits.drop_ended(args.data)
    report.update(checked=count, not_checked=len(expected["items"]) - count)
    if changed:
        report["skipped"] = changed
    return report
