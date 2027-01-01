"""Reconstruct the requested work without running any parser or trusting its filenames."""

import os
from pathlib import Path
import re

from .catalog import number, submissions
from . import keys, waits
from .evidence import MAX_RESULT, digest, fault, load, packed, require, utc, validate
from .files import comment, save
from .jobs import address_stop, binding, check_plan, plan, secondary
from .reading import target, utc_now
from .register import active, pending, recheck, site_url
from .pages import OUTCOMES

_PATH = re.compile(r"(?i)(?:^|[\s(\"'=])/(?:home|tmp|var/tmp|private/tmp|__w|github/workspace|users)/")
_COUNT = re.compile(r"result-(0|[1-9][0-9]{0,5})\.json")


def _clean(value):
    # Even an escaped string must be checked after JSON decoding.
    paths = {os.environ.get(k, "") for k in ("HOME", "TMPDIR", "RUNNER_TEMP", "GITHUB_WORKSPACE")}
    paths.add(str(Path.cwd()))
    paths = {p.rstrip("/") for p in paths if len(p) > 1}
    stack = [value]
    while stack:
        v = stack.pop()
        if type(v) is dict:
            stack.extend(v.keys())
            stack.extend(v.values())
        elif type(v) is list:
            stack.extend(v)
        elif type(v) is str:
            require(not _PATH.search(v) and not any(p in v for p in paths))
            require("file:/" not in v.lower() and "\x00" not in v)


def _checked(value, address, start):
    result = validate(value, address)
    require(start <= result["checked_at"] <= utc_now())
    require(not result["documents"] or start <= result["documents"][0]["started"])
    return result


def _result(path, item, intake, start):
    row = load(path, 2 * MAX_RESULT)
    _clean(row)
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
            require(sent["form"] == wanted["form"] and type(sent["requested"]) is bool)
            planned = [None] if sent["requested"] else []
            if sent["before"] != wanted["before"] or sent["requested"] != wanted["requested"]:
                changed[str(sent["number"])] = "submission-changed"
    indices = set()
    for path in folder.iterdir():
        if path.name == "summary.json":
            continue
        match = _COUNT.fullmatch(path.name)
        require(match and path.is_file() and not path.is_symlink())
        indices.add(int(match[1]))
    require(indices == set(range(len(indices))) and len(indices) <= len(planned))
    current = {item["ref"]: item for item in expected["items"]}
    results = []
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
        except (ValueError, KeyError, TypeError, IndexError, OverflowError, AttributeError, RecursionError):
            # Never accept the suspect item. Bind a fresh service fault to the
            # planned key. Keep the independent results from the rest of the run.
            if args.kind != "check":
                raise
            first, alternate = fault(), None
        if args.kind == "check" and (first["checked_at"] < item["latest"] or
                (before != item["before"] and first["checked_at"] == item["latest"])):
            changed[ref] = "same-or-newer-check"
            continue
        results.append((item, first, alternate))
    return expected, results, changed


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
    save(args.data / "submissions" / f"{n}.json", row)
    latest = row["latest"]
    result = OUTCOMES[latest["outcome"]]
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
    expected, results, changed = _package(args)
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
        if changed:
            note["skipped"] = changed
        if not (changed and not checked):
            save(args.data / "runs" / "latest.json", note)
    waits.record(args.data, (r for _, first, second in results for r in (first, second) if r))
    report = {"checked": len(results), "not_checked": len(expected["items"]) - len(results)}
    if changed:
        report["skipped"] = changed
    return report
