"""Trusted plans. Only numbered forms and registered addresses may start work."""

from datetime import datetime, timedelta
import os
import re

from .catalog import number, submissions
from .checks import _address, _iri
from .evidence import digest, require, utc
from . import daily, waits
from .fetch import check_address
from .reading import form_first, target, utc_now
from .register import active, frees_its_address


def execution():
    """GitHub keeps the run number and increments the attempt on a retry."""
    value = os.getenv("GITHUB_RUN_ID", "")
    require(not value or re.fullmatch(r"[0-9]{1,24}", value))
    return value


def form(path):
    require(not path.is_symlink() and path.is_file() and path.stat().st_size <= 1024 * 1024)
    body = path.read_text(encoding="utf-8").strip()
    match = re.fullmatch(r"### Address[ \t]*\n+([^\n]+)", body)
    return match[1].strip() if match else None


def address_stop(value):
    refusal = check_address(value)
    if refusal:
        return "address-query" if refusal["rule"] == "query" else "address-not-accepted"
    try:
        _iri(value)
        _address(target(value))
    except (ValueError, UnicodeError):
        return "address-not-accepted"
    return None


def secondary(first, submitted):
    iri = submitted["ontology_iri"]
    if iri and target(iri) != target(first):
        return iri
    return None


def binding(job):
    """Store only the part of the plan needed to identify its owner and its readings."""
    base = {"execution": job["execution"], "kind": job["kind"]}
    if job["kind"] == "check":
        return dict(base, only=job["only"], checks=[
            [item["ref"], item["listed"], item["before"]] for item in job["items"]
        ])
    if job["kind"] == "none":
        return dict(base, number=job["number"])
    return dict(base, number=job["number"], form=job["form"],
                before=job["before"], requested=bool(job["items"]))


def unasked(reading):
    """Tell whether a pause kept the catalog from asking any server for the main file of this reading.

    A redirect is an answer. The server that gave it was asked, and only its six hours protect it.
    """
    docs = reading["documents"]
    return bool(docs and not docs[0]["hops"] and (docs[0].get("stop") or {}).get("code") == "retry-later")


def held_back(row):
    """Tell whether a pause kept the catalog from asking any server for the submitted address."""
    latest = row["latest"]
    return unasked(latest) and latest["documents"][0]["asked"] == target(row["address"])


def next_check(row, data):
    """Return the first UTC time at which an unlisted issue may be checked again, whether it has come or not."""
    if not row or not row["address"] or row["key"]:
        return None
    checked = utc(row["latest"]["checked_at"])
    if held_back(row):
        # It can be checked when that pause has ended. If a pause holds back only an import or
        # the ontology's own IRI, other servers were asked as usual, and the six hours stay.
        # They stay as well if no record of the catalog shows a pause at that time.
        doc = row["latest"]["documents"][0]
        until = waits.end(data, waits.way(doc)[0], doc["started"])
        if until:
            return until
    return (datetime.fromisoformat(checked) + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")


def retry_at(row, data):
    """Return the first UTC retry time while an unlisted issue is cooling down."""
    # Only an account with write access can start a run by hand. It may repeat a check at once.
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return None
    until = next_check(row, data)
    return until if until and until > utc_now() else None


def intake_plan(data, n, address, over=False):
    n = number(n)
    if address is None:
        return {"execution": execution(), "kind": "none", "number": n, "items": []}
    code = address_stop(address)
    detail = check_address(address) if code == "address-not-accepted" else None
    if code:
        address = None
    old = submissions(data)
    row = old.get(n)
    reason = None
    if row and row["address"] and row["address"] != address:
        reason = "edited"
    elif row and row["key"]:
        reason = "listed"
    elif address:
        for prior in old.values():
            if not prior["key"] or prior["number"] == n or prior.get("duplicate_of") or frees_its_address(prior):
                continue
            # A listing can stand at another address than the one that was entered for it.
            if target(prior.get("listed_address") or prior["address"]) == target(address):
                reason = prior["number"]
                break
    if row and row.get("duplicate_of"):
        reason = row["duplicate_of"]
    retry = retry_at(row, data) if reason is None else None
    if reason is None and row and row["address"]:
        if over:
            reason = "open-limit"
        elif retry:
            reason = "cooldown"
    return {
        "execution": execution(), "kind": "intake", "number": n, "skip": reason,
        "retry_at": retry, "held_back": bool(retry) and held_back(row),
        "before": digest(row), "wait": waits.current(data, submissions=True),
        "form": digest([address, code, detail, over]),
        "items": [] if reason else [{"ref": n, "address": None if over else address,
                                     "stop": code or ("open-limit" if over else None),
                                     "rule": detail["rule"] if detail else None}],
    }


def approval(row):
    return digest([row["number"], row["listed_address"], row["listed"]])


def check_plan(records, data, only="", *, allow_missing=False, include_covered=False):
    current, waiting = active(records, data), waits.current(data)
    require(allow_missing or not only or only in current)

    # The last readings show which hosts lie on the way from an address to its file.
    hosts = {key: {host for r in (row["latest"], row["last_successful"]) if r and r["documents"]
                   for host in waits.way(r["documents"][0])} for key, row in current.items()}

    def turn(row):
        # Listings of a waiting host come last, when its pause is most likely over.
        # Among the others, the longest without a request comes first. If only an import was held back, it was asked.
        asked = (event["checked_at"] for event in reversed(row["history"])
                 if event["imported"] or event["code"] not in ("retry-later", "run-limit"))
        return not hosts[row["key"]].isdisjoint(waiting), next(asked, ""), row["key"]

    rows = sorted(current.values(), key=turn)
    items = [
        {"ref": row["key"], "address": row["listed_address"], "stop": None, "hosts": sorted(hosts[row["key"]]),
         "before": row["history"][-1]["event_sha256"], "latest": row["latest"]["checked_at"],
         "listed": approval(row),
         "forms": {doc["asked"]: form for doc in row["listed"]["documents"] if (form := form_first(doc))}}
        for row in rows if row.get("status") != "withdrawn" and (not only or row["key"] == only)
    ]
    if not include_covered:
        items = daily.remaining(items, daily.progress(data, only))
    return {"execution": execution(), "kind": "check", "only": only, "wait": waiting,
            "items": items}


def plan(args, *, over=False):
    if args.kind == "intake":
        return intake_plan(args.data, args.number, form(args.body_file), over)
    return check_plan(args.records, args.data, args.only)
