"""Trusted plans. Only numbered forms and registered addresses may start work."""

from datetime import datetime, timedelta
import os
import re

from .catalog import number, submissions
from .checks import _address, _iri
from .evidence import digest, require, utc
from . import waits
from .fetch import check_address
from .reading import target, utc_now
from .register import active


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


def retry_at(row):
    """Return the first UTC retry time while an unlisted issue is cooling down."""
    # Only an account with write access can start a run by hand. It may repeat a check at once.
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return None
    if not row or not row["address"] or row["key"]:
        return None
    checked = datetime.fromisoformat(utc(row["latest"]["checked_at"]))
    until = (checked + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return until if until > utc_now() else None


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
            if not prior["key"] or prior["number"] == n or prior.get("duplicate_of"):
                continue
            if any(v and target(v) == target(address)
                   for v in (prior["address"], prior.get("listed_address"))):
                reason = prior["number"]
                break
    if row and row.get("duplicate_of"):
        reason = row["duplicate_of"]
    retry = retry_at(row) if reason is None else None
    if reason is None and row and row["address"]:
        if over:
            reason = "open-limit"
        elif retry:
            reason = "cooldown"
    return {
        "execution": execution(), "kind": "intake", "number": n, "skip": reason,
        "retry_at": retry,
        "before": digest(row), "wait": waits.current(data),
        "form": digest([address, code, detail, over]),
        "items": [] if reason else [{"ref": n, "address": None if over else address,
                                     "stop": code or ("open-limit" if over else None),
                                     "rule": detail["rule"] if detail else None}],
    }


def check_plan(records, data, only="", *, allow_missing=False):
    current = active(records, data)
    require(allow_missing or not only or only in current)
    rows = sorted(current.values(), key=lambda row: (row["latest"]["checked_at"], row["key"]))
    return {"execution": execution(), "kind": "check", "only": only, "wait": waits.current(data), "items": [
        {"ref": row["key"], "address": row["listed_address"], "stop": None,
         "before": row["history"][-1]["event_sha256"], "latest": row["latest"]["checked_at"],
         "listed": digest([row["number"], row["listed_address"], row["listed"]])}
        for row in rows if row.get("status") != "withdrawn" and (not only or row["key"] == only)
    ]}


def plan(args, *, over=False):
    if args.kind == "intake":
        return intake_plan(args.data, args.number, form(args.body_file), over)
    return check_plan(args.records, args.data, args.only)
