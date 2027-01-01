"""Reconstruct the requested work without running any parser or trusting its filenames."""

import re

from .catalog import number, submissions
from . import history, keys, waits
from .disclosure import check_runner, protect
from .evidence import MAX_RESULT, fault, load, packed, require, utc, validate
from .files import comment, save
from .jobs import address_stop, binding, check_plan, plan, secondary
from .reading import target, utc_now
from .register import active, pending, recheck, site_url
from .pages import _outcome
from .stops import place

_COUNT = re.compile(r"result-(0|[1-9][0-9]{0,5})\.json")


def _checked(value, address, start):
    result = validate(protect(value), address)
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


def _package(args):
    folder = args.results
    require(folder.is_dir() and not folder.is_symlink())
    summary = load(folder / "summary.json")
    require(type(summary) is dict and summary.keys() == {"plan", "started", "binding"})
    start = utc(summary["started"])
    require(start <= utc_now() and re.fullmatch(r"[0-9a-f]{64}", summary["plan"]))
    submitted_count = getattr(args, "open_by_account", 0)
    require(submitted_count >= 0)
    if args.kind == "check":
        expected = check_plan(args.records, args.data, args.only, allow_missing=True)
    else:
        expected = plan(args, over=submitted_count > 25)
    wanted = binding(expected)
    sent = summary["binding"]
    require(type(sent) is dict and sent.keys() == wanted.keys())
    require(sent["kind"] == wanted["kind"] and sent["execution"] == wanted["execution"])
    changed = {}
    form_changed = False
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
            if sent["before"] != wanted["before"] or (
                    (sent["requested"] or form_changed) and not wanted["requested"]):
                changed[str(sent["number"])] = "submission-changed"
            elif not form_changed and not sent["requested"] and wanted["requested"]:
                # The retry time passed between planning and the reply.
                expected.update(skip="retry-now", items=[])
    indices = set()
    for path in folder.iterdir():
        if path.name == "summary.json":
            continue
        match = _COUNT.fullmatch(path.name)
        require(match and path.is_file() and not path.is_symlink())
        indices.add(int(match[1]))
    require(indices == set(range(len(indices))) and len(indices) <= len(planned))
    if form_changed and not changed:
        # The writer still wants a check, but the reader saw a different
        # address or daily allowance. Never open its unrelated result.
        return expected, [(expected["items"][0], fault(), None)], changed, len(indices), {}
    current = {item["ref"]: item for item in expected["items"]}
    results, faults = [], {}
    for i in range(len(indices)):
        if args.kind == "check":
            ref, listed, before = planned[i]
            item = current.get(ref)
            if item is None or item["listed"] != listed:
                changed[ref] = "listing-changed" if item else "no-longer-current"
                continue
        elif changed:
            continue
        else:
            item = expected["items"][0]
        try:
            first, alternate = _result(folder / f"result-{i}.json", item, args.kind == "intake", start)
        except (ValueError, KeyError, TypeError, IndexError, OverflowError, AttributeError, RecursionError) as error:
            # Never accept the suspect item. Bind a fresh service fault to what was
            # planned. Keep the independent results from the rest of the run. A
            # submission's waiting period begins with this record.
            first, alternate = fault(), None
            faults[str(item["ref"])] = place(error)
        if args.kind == "check" and (first["checked_at"] < item["latest"] or
                (before != item["before"] and first["checked_at"] == item["latest"])):
            changed[ref] = "same-or-newer-check"
            continue
        results.append((item, first, alternate))
    if args.kind == "intake" and planned and not (results or changed):
        # The reading job ended before it could report. The waiting period begins all the same.
        results.append((expected["items"][0], fault(), None))
    return expected, results, changed, len(faults), faults


def _link(n):
    # The repository identifier comes from the hosted job, never from the form.
    base = site_url()
    route = f"submissions/{number(n)}/"
    return f"{base}/{route}" if base else route


def _intake(args, expected, results):
    n = expected["number"]
    skip = expected["skip"]
    if skip == "edited":
        return "The address changed. The existing submission is unchanged. Use the form for a new address."
    if skip in ("cooldown", "open-limit", "retry-now"):
        message = "We kept the previous check."
        if skip == "retry-now":
            message += " The wait has ended. Close and reopen this issue now to check again."
        if skip == "open-limit":
            message += " Please wait until you have no more than 25 submissions in the last 24 hours."
        if expected["retry_at"]:
            message += (" We can check this issue once every six hours."
                        f" Close and reopen this issue at or after {expected['retry_at']}.")
        return f"{message} [Open submission #{n}]({_link(n)})."
    if skip == "listed":
        if submissions(args.data)[n].get("status") == "withdrawn":
            return f"This listing was withdrawn. [Open the record]({_link(n)})."
        return f"This ontology already has a listing. [Open the record]({_link(n)})."
    if type(skip) is int:
        prior = submissions(args.data)[skip]
        state = "The earlier listing was withdrawn" if prior.get("status") == "withdrawn" else "This address is already listed"
        return f"{state}. [Open submission #{skip}]({_link(skip)})."
    require(len(results) == 1)
    item, first, alternate = results[0]
    row = pending(n, item["address"], first, alternate)
    if first["outcome"] == "error" and item["address"]:
        previous = submissions(args.data).get(n)
        if previous and previous["address"] == item["address"]:
            require(not previous["key"] and not previous.get("duplicate_of"))
            # Keep both original readings. Only the failed attempt starts the
            # next wait and determines whether this submission can be listed.
            row = dict(previous, latest=first)
    save(args.data / "submissions" / f"{n}.json", row)
    latest = row["latest"]
    result = _outcome(latest)
    reason = latest["stop"]
    detail = (" ".join(reason[k] for k in ("where", "cause", "remedy", "actor"))
              if reason else "A curator can now review the reading.")
    message = f"{result}. {detail}\n\n[Open submission #{n}]({_link(n)})."
    if item["address"]:
        for prior in sorted(submissions(args.data).values(), key=lambda p: p["number"]):
            if (prior["number"] < n and prior["address"] and prior["latest"].get("syntax")
                    and target(prior["address"]) == target(item["address"])):
                other = prior["number"]
                message += f" This address was also read for [submission #{other}]({_link(other)})."
                break
    return message


def accept(args):
    expected, results, changed, refused, faults = _package(args)
    if expected["kind"] == "none":
        comment(args.comment, "")
        return {"checked": 0}
    if args.kind == "intake":
        if changed:
            n = expected["number"]
            other = expected["skip"]
            ref = other if type(other) is int else n
            comment(args.comment, "The submission changed during the check. No reading was replaced. "
                                  f"[Open submission #{ref}]({_link(ref)}).")
        else:
            comment(args.comment, _intake(args, expected, results))
    else:
        rows = active(args.records, args.data)
        for item, first, _ in results:
            recheck(args.data, rows[item["ref"]], first)
        checked = [item["ref"] for item, _, _ in results]
        missing = [item["ref"] for item in expected["items"] if item["ref"] not in checked]
        note = {"checked_at": utc_now(), "checked": checked, "not_checked": missing}
        note.update(read=[], not_received=[], other=[])
        for item, first, _ in results:
            received, read = history.progress(first)
            category = "read" if read else "not_received" if received is False else "other"
            note[category].append(item["ref"])
        if changed:
            note["skipped"] = changed
        if not (changed and not checked):
            save(args.data / "runs" / "latest.json", note)
    waits.record(args.data, (r for _, first, second in results for r in (first, second) if r))
    report = {"checked": len(results), "not_checked": len(expected["items"]) - len(results)}
    if changed:
        report["skipped"] = changed
    if refused:
        report["refused"] = refused
    if faults:
        report["faults"] = faults
    return report
