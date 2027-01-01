"""Submission references and reproducible static pages from the same records."""

import json
import os
from pathlib import Path
from shutil import copyfile
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .reading import inspect, reading, target
from .stops import explain

ROOT = Path(__file__).resolve().parent.parent


def number(value):
    if type(value) is not int or value < 1 or value > 2**63 - 1:
        raise ValueError("Invalid issue number")
    return value


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + "\n"


def add_file(target, value):
    """Publish a complete immutable record. Never replace an earlier submission."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent) as temporary:
        temporary.write(encode(value).encode())
        temporary.flush()
        os.fsync(temporary.fileno())
        os.link(temporary.name, target)


def submissions(data):
    folder = data / "submissions"
    rows = {}
    if folder.is_symlink():
        raise ValueError("Unexpected data directory")
    for path in sorted(folder.glob("*.json")):
        if path.is_symlink() or not path.is_file():
            raise ValueError("Unexpected submission file")
        row = json.loads(path.read_bytes())
        n = number(row["number"])
        if path.name != f"{n}.json" or n in rows or row["key"] is not None:
            raise ValueError("Invalid submission reference")
        rows[n] = row
    return rows


def intake(n, address, data, transport):
    from .pages import NOTICE
    n = number(n)
    existing = submissions(data)
    safe = "?" not in target(address) and transport.check_address(target(address)) is None
    public_address = address if safe else None
    if n in existing:
        if existing[n]["address"] != public_address:
            raise ValueError("Issue already has another address")
        return existing[n]
    if safe:
        for row in existing.values():
            if row["address"] and target(row["address"]) == target(address):
                return row
        latest = inspect(address, transport)
    else:
        latest = reading([], stop=explain("address-query" if "?" in target(address) else "address-not-accepted"))
    row = {
        "number": n, "address": public_address, "key": None,
        "practice": getattr(transport, "practice", False) is True,
        "listed": None, "last_successful": None, "latest": latest,
        "change": None, "notice": NOTICE,
    }
    add_file(data / "submissions" / f"{n}.json", row)
    return row


def _render(rows, site):
    from . import pages

    def emit(route, html, record):
        page = site / route / "index.html"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(html, encoding="utf-8")
        api = site / "api" / "v1" / ((route or "index") + ".json")
        api.parent.mkdir(parents=True, exist_ok=True)
        api.write_text(encode(record), encoding="utf-8")

    (site / "static").mkdir()
    copyfile(ROOT / "static/catalog.css", site / "static/catalog.css")
    listed = [row for row in rows if row["key"]]
    emit("", pages.home(listed), {
        "name": pages.NAME, "notice": pages.NOTICE,
        "count": sum(not r["practice"] for r in listed),
        "listings": listed,
    })
    emit("about", pages.about(), {
        "name": pages.NAME, "notice": pages.NOTICE,
        "standard": "The File Decides", "conformance_claimed": False,
    })
    for row in rows:
        emit(f"submissions/{number(row['number'])}", pages.submission(row), row)
        if row["key"]:
            emit(f"ontologies/{row['key']}", pages.listing(row), row)


def build(data, out):
    """Render into a new directory so a failed build leaves no partial site."""
    rows = list(submissions(data).values())
    if out.is_symlink() or out.exists():
        raise ValueError("Choose a new output directory")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as staging:
        site = Path(staging) / "site"
        site.mkdir()
        _render(rows, site)
        site.rename(out)
    return {"submissions": len(rows), "listings": sum(bool(r["key"]) for r in rows)}
