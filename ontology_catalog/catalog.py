"""Submission references and reproducible static pages from the same records."""

from copy import deepcopy
import json
import os
from pathlib import Path
from shutil import copyfile
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .reading import inspect, reading, repository, target
from .stops import explain
from .evidence import load, MAX_RESULT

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
        row = load(path, 6 * MAX_RESULT)
        n = number(row["number"])
        if path.name != f"{n}.json" or n in rows:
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
        if existing[n]["key"] or not existing[n]["latest"]["stop"] or existing[n].get("duplicate_of"):
            return existing[n]
    if safe:
        for row in existing.values():
            if row["number"] != n and row["address"] and target(row["address"]) == target(address):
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
    path = data / "submissions" / f"{n}.json"
    if n in existing:
        from .files import replace
        replace(path, encode(row).encode())
    else:
        add_file(path, row)
    return row


def _visible(row):
    """A waiting submission shows identifiers, never text quoted from the file."""
    if row["key"]:
        return row
    public = deepcopy(row)
    for k in ("submitted", "alternate", "latest"):
        reading = public.get(k)
        if not reading:
            continue
        for item in [reading, *reading["documents"]]:
            item.update(title=None, title_property=None)
        for doc in reading.get("owl", {}).get("documents", []):
            doc.update(guessed_examples=[], undeclared_examples=[], unparsed_examples=[])
    return public


def _render(rows, site, run, base_url):
    from . import exchange, pages

    def emit(route, html, record):
        page = site / route / "index.html"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(html, encoding="utf-8")
        api = site / "api" / "v1" / ((route or "index") + ".json")
        api.parent.mkdir(parents=True, exist_ok=True)
        api.write_text(encode(record), encoding="utf-8")

    (site / "static").mkdir()
    copyfile(ROOT / "static/catalog.css", site / "static/catalog.css")
    listed, unavailable = [], []
    for raw in rows:
        row = _visible(raw)
        n = number(row["number"])
        route = f"submissions/{n}"
        key = row["key"]
        try:
            submission = pages.submission(row)
            encode(row).encode()
            if key:
                record, detail = exchange.listing(row), pages.listing(row)
                exchange.index([row], None, base_url)
                pages.home([row])
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
            unavailable.append(n)
            message = "The catalog could not display this record. The maintainers can check the reading."
            fallback = pages._frame("Record unavailable", "../../", f"<p>{message}</p>", noindex=True)
            status = {"number": n, "notice": pages.NOTICE, "error": message}
            emit(route, fallback, status)
            if key:
                emit(f"ontologies/{key}", fallback, status)
            continue
        emit(route, submission, row)
        if key:
            listed.append(row)
            emit(f"ontologies/{key}", detail, record)
    index = exchange.index(listed, run, base_url)
    index["unavailable_submissions"] = unavailable
    project = repository()
    url = project + "/issues/new?template=add-an-ontology.yml" if project else None
    home = pages.home(listed, run, submit_url=url)
    if unavailable:
        warning = f'<p class="notice">The catalog could not display {len(unavailable)} records. Counts exclude them.</p>'
        home = home.replace('<main class="wrap" id="main">', '<main class="wrap" id="main">' + warning)
    emit("", home, index)
    emit("about", pages.about(), exchange.about())
    return unavailable


def build(data, out, *, records=None, base_url=""):
    """Render into a new directory so a failed build leaves no partial site."""
    rows = list(submissions(data).values())
    if records is not None:
        from .register import active
        by_key = active(records, data)
        rows = [by_key[row["key"]] if row["key"] else row for row in rows]
    elif any(row["key"] for row in rows):
        raise ValueError("Listing records are required")
    path = data / "runs" / "latest.json"
    run = load(path) if path.exists() else None
    if out.is_symlink() or out.exists():
        raise ValueError("Choose a new output directory")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as staging:
        site = Path(staging) / "site"
        site.mkdir()
        unavailable = _render(rows, site, run, base_url)
        site.rename(out)
    return {"submissions": len(rows), "listings": sum(bool(r["key"]) for r in rows),
            "unavailable_submissions": unavailable}
