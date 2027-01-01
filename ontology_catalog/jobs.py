"""Trusted plans. Only numbered forms and registered addresses may start work."""

import os
import re

from .catalog import number, submissions
from .checks import _address, _iri
from .evidence import digest, load, require
from .fetch import check_address
from .reading import target
from .register import active


def execution():
    """GitHub keeps the run number and increments the attempt on a retry."""
    values = [os.getenv(name, "") for name in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")]
    require(all(re.fullmatch(r"[0-9]{1,24}", value) for value in values) or values == ["", ""])
    return values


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


def _wait(data):
    path = data / "runs" / "wait.json"
    return load(path) if path.exists() else {}


def intake_plan(data, n, address, over=False):
    n = number(n)
    if address is None:
        return {"execution": execution(), "kind": "none", "items": []}
    code = address_stop(address)
    if code:
        address = None
    old = submissions(data)
    row = old.get(n)
    reason = None
    if row and row["address"] != address:
        reason = "edited"
    elif row and row["key"]:
        reason = "listed"
    elif address:
        for prior in old.values():
            if prior["number"] == n or prior.get("duplicate_of"):
                continue
            if any(v and target(v) == target(address)
                   for v in (prior["address"], prior.get("listed_address"))):
                reason = prior["number"]
                break
    if row and row.get("duplicate_of"):
        reason = row["duplicate_of"]
    return {
        "execution": execution(), "kind": "intake", "number": n, "skip": reason,
        "before": digest(row), "wait": _wait(data),
        "items": [] if reason else [{"ref": n, "address": address,
                                     "stop": code or ("open-limit" if over else None)}],
    }


def check_plan(records, data, only=""):
    current = active(records, data)
    require(not only or only in current)
    rows = sorted(current.values(), key=lambda row: (row["latest"]["checked_at"], row["key"]))
    return {"execution": execution(), "kind": "check", "wait": _wait(data), "items": [
        {"ref": row["key"], "address": row["listed_address"], "stop": None,
         "before": row["history"][-1]["event_sha256"]}
        for row in rows if not only or row["key"] == only
    ]}


def plan(args, *, over=False):
    if args.kind == "intake":
        return intake_plan(args.data, args.number, form(args.body_file), over)
    return check_plan(args.records, args.data, args.only)
