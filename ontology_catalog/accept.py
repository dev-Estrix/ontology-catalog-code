"""Reconstruct the requested work without running any parser or trusting its filenames."""

from datetime import datetime, timedelta
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from .catalog import number
from .evidence import MAX_RESULT, digest, load, packed, require, utc, validate
from .files import comment, save
from .jobs import address_stop, plan, secondary
from .reading import target, utc_now
from .register import active, pending, recheck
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
    summary = load(folder / "summary.json", 2048)
    require(type(summary) is dict and summary.keys() == {"plan", "kind", "started", "open_limit"})
    start = utc(summary["started"])
    require(start <= utc_now() and type(summary["open_limit"]) is bool)
    require(not summary["open_limit"] or args.kind == "intake")
    submitted_count = getattr(args, "open_by_account", 0)
    require(submitted_count >= 0)
    expected = plan(args, over=submitted_count > 25)
    restricted = bool(expected["items"] and expected["items"][0]["stop"] == "open-limit")
    require(restricted == summary["open_limit"])
    require(summary["kind"] == expected["kind"] and summary["plan"] == digest(expected))
    indices = set()
    for path in folder.iterdir():
        if path.name == "summary.json":
            continue
        match = _COUNT.fullmatch(path.name)
        require(match and path.is_file() and not path.is_symlink())
        indices.add(int(match[1]))
    require(indices == set(range(len(indices))) and len(indices) <= len(expected["items"]))
    results = []
    for i in range(len(indices)):
        item = expected["items"][i]
        first, alternate = _result(folder / f"result-{i}.json", item, args.kind == "intake", start)
        results.append((item, first, alternate))
    return expected, results


def _link(n):
    # The repository identifier comes from the hosted job, never from the form.
    value = os.getenv("GITHUB_REPOSITORY", "")
    route = f"submissions/{number(n)}/"
    custom = os.getenv("CATALOG_BASE_URL", "").rstrip("/")
    if re.fullmatch(r"https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9_-]+)*", custom):
        return f"{custom}/{route}"
    if re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", value):
        owner, repo = value.split("/")
        return f"https://{owner.lower()}.github.io/{repo}/{route}"
    return route


def _intake(args, expected, results):
    n = expected["number"]
    skip = expected["skip"]
    if skip == "edited":
        return "The address changed. The existing submission is unchanged. Use the form for a new address."
    if skip == "listed":
        return f"This ontology already has a listing. [Open the record]({_link(n)})."
    if type(skip) is int:
        return (f"The address already has a reference. [Open submission #{skip}]({_link(skip)}). "
                "If it still needs a check, close that issue and reopen it.")
    require(len(results) == 1)
    item, first, alternate = results[0]
    row = pending(n, item["address"], first, alternate)
    save(args.data / "submissions" / f"{n}.json", row)
    latest = row["latest"]
    result = OUTCOMES[latest["outcome"]]
    reason = latest["stop"]
    detail = (" ".join(reason[k] for k in ("where", "cause", "remedy", "actor"))
              if reason else "A curator can now review the reading.")
    return f"{result}. {detail}\n\n[Open submission #{n}]({_link(n)})."


def _wait(data, expected, results):
    now = utc_now()
    pending_hosts = {host: end for host, end in expected["wait"].items() if end > now}
    for _, first, alternate in results:
        for value in (first, alternate):
            for doc in (value or {}).get("documents", []):
                delay = doc.get("retry_after_seconds")
                if doc["status"] == 429 and delay:
                    require(delay <= 2**31 - 1)
                    host = urlsplit(doc["answered"]).hostname
                    end = datetime.fromisoformat(doc["finished"]) + timedelta(seconds=delay)
                    pending_hosts[host] = max(end.strftime("%Y-%m-%dT%H:%M:%SZ"), pending_hosts.get(host, ""))
    if pending_hosts != expected["wait"]:
        save(data / "runs" / "wait.json", pending_hosts)


def accept(args):
    expected, results = _package(args)
    if expected["kind"] == "none":
        comment(args.comment, "")
        return {"checked": 0}
    if args.kind == "intake":
        comment(args.comment, _intake(args, expected, results))
    else:
        rows = active(args.records, args.data)
        for item, first, _ in results:
            require(first["checked_at"] >= rows[item["ref"]]["latest"]["checked_at"])
        for item, first, _ in results:
            recheck(args.data, rows[item["ref"]], first)
        save(args.data / "runs" / "latest.json", {
            "checked_at": utc_now(), "checked": [item["ref"] for item, _, _ in results],
            "not_checked": [item["ref"] for item in expected["items"][len(results):]],
        })
    _wait(args.data, expected, results)
    return {"checked": len(results), "not_checked": len(expected["items"]) - len(results)}
