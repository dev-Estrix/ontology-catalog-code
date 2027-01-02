"""Submission references and reproducible static pages from the same records."""

from copy import deepcopy
import json
import os
from pathlib import Path
from shutil import copyfile
from tempfile import NamedTemporaryFile, TemporaryDirectory

from . import daily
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
    # A duplicate points to a listing only while that listing stands. Use
    # the same current view for planning, recording, approval and display.
    # Leave the original submission on disk until its own next check.
    for row in rows.values():
        original = row.get("duplicate_of")
        if original and not row["key"] and rows.get(original, {}).get("status") == "withdrawn":
            row["duplicate_of"] = None
    return rows


def intake(n, address, data, transport):
    from .pages import NOTICE
    n = number(n)
    existing = submissions(data)
    from .fetch import check_address
    refusal = check_address(address)
    safe = refusal is None and transport.check_address(target(address)) is None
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
        code = "address-query" if "?" in target(address) else "address-not-accepted"
        latest = reading([], stop=explain(code, detail=refusal))
        if refusal and code == "address-not-accepted":
            latest["address_rule"] = refusal["rule"]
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
    # Build navigation only from verified listings in this edition.
    derived = {"identity_notice", "move", "connections"}
    if derived.intersection(row):
        row = {key: value for key, value in row.items() if key not in derived}
    if row["key"]:
        return row
    public = deepcopy(row)
    for k in ("submitted", "alternate", "latest", "retry_submitted"):
        reading = public.get(k)
        if not reading:
            continue
        for item in [reading, *reading["documents"]]:
            item.update(title=None, title_property=None)
        for doc in reading.get("owl", {}).get("documents", []):
            doc.update(guessed_examples=[], undeclared_examples=[], unparsed_examples=[])
    return public


def submission_move(row, assigned):
    """A duplicate reference alone does not establish that a curator moved a listing."""
    original = row.get("duplicate_of")
    if original is None:
        return None
    for listing in (assigned or {}).values():
        if listing["number"] == number(original):
            for move in reversed(listing.get("moves", ())):
                if move["submission"] == number(row["number"]):
                    return dict(move, key=listing["key"])
    return None


def version_book(assigned, submitted):
    """A damaged record elsewhere must not take other listings off the site."""
    from . import versions

    try:
        return versions.Book(assigned, submitted)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError):
        return None


def _version_links(records, assigned):
    """Link only to an unambiguous, active holder in the same catalog."""
    from .keys import normalized
    from .register import holder, known_iri

    links = {True: {}, False: {}}
    for practice, names in links.items():
        group = {k: v for k, v in assigned.items() if v.get("practice") is practice}
        for key, listing in group.items():
            try:
                iri = known_iri(listing)
                if not iri or listing.get("status") == "withdrawn":
                    continue
                if not listing["listed"]["ontology_iri"] and holder(records, group, iri) is not listing:
                    continue
                name = normalized(iri)
                names[name] = None if name in names else key
            except (ValueError, TypeError, KeyError, AttributeError, IndexError):
                continue
    return links


def _with_versions(row, book, links):
    """Use one snapshot for the page, the listing record and its digest in the index."""
    from .keys import normalized
    from .register import known_iri

    if book is None:
        return dict(row, versions=None, ontology_iri_check=None)
    if row.get("status") != "withdrawn" and links.get(normalized(known_iri(row))) != row["key"]:
        return dict(row, versions=[], ontology_iri_check=None)
    files, pending = [], set()
    for item in book.seen(row):
        if item["unreviewed"]:
            pending.update(n for place in item["places"] for n in place["by"])
        else:
            files.append({field: value for field, value in item.items() if field != "unreviewed"})
    return dict(row, versions=files, unreviewed_submissions=len(pending), ontology_iri_check=book.returned(row))


def _render(rows, site, run, base_url, preview, records=None, submitted=None, daily_check=None):
    from . import exchange, groups, pages
    from .register import frees_its_address, identity_notice

    def emit(route, html, record):
        if preview and route in ("", "about", "submission-order.html"):
            banner = ('<p class="notice"><strong>Practice preview</strong> · '
                      'The ontologies, addresses, dates and check scenarios are invented. '
                      'The header reader ran on the example files. It looks for identifiers and imports. '
                      'The axiom reports are simulated. '
                      '“Complete as read” describes the simulated result in this preview. '
                      'The preview shows selected days. It skips some daily checks. '
                      'The run count excludes submissions awaiting review and entries listed after that run.</p>')
            html = html.replace('<main class="wrap" id="main">', '<main class="wrap" id="main">' + banner, 1)
        if route == "submission-order.html":
            (site / route).write_text(html, encoding="utf-8")
            return
        page = site / route / "index.html"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(html, encoding="utf-8")
        api = site / "api" / "v1" / ((route or "index") + ".json")
        api.parent.mkdir(parents=True, exist_ok=True)
        api.write_text(encode(record), encoding="utf-8")

    (site / "static").mkdir()
    copyfile(ROOT / "static/catalog.css", site / "static/catalog.css")
    (site / "practice").mkdir()
    for name in ("grove.ttl", "leaf.ttl"):
        copyfile(ROOT / "practice" / name, site / "practice" / name)
    listed, unavailable = [], []
    # Match the form's duplicate test. Never put a link into the stored reading.
    owners = {}
    assigned = {}
    if submitted is None:
        submitted = {row["number"]: row for row in rows}
    for row in rows:
        if row.get("key") and not row.get("duplicate_of"):
            assigned[row["key"]] = row
            if frees_its_address(row):
                continue
            address = row.get("listed_address") or row.get("address")
            if isinstance(address, str) and address:
                owners.setdefault(target(address), row)
    book = version_book(assigned, submitted)
    links = _version_links(records, assigned)
    for raw in rows:
        n = number(raw["number"])
        route = f"submissions/{n}"
        key = raw["key"]
        try:
            row = _visible(raw)
            # A conflict depends on the other listings at build time. Never save it in the reading.
            if (key and row.get("status") != "withdrawn" and records is not None
                    and row["latest"].get("ontology_iri")):
                if notice := identity_notice(records, assigned, row):
                    row = dict(row, identity_notice=notice)
            other = owners.get(target(row["address"])) if not key and row.get("address") else None
            import_keys = links[row.get("practice", False)]
            submission = pages.submission(row, other=other, records=records, assigned=assigned,
                                          book=book, import_keys=import_keys)
            move = submission_move(row, assigned)
            submission_record = exchange.public_readings(dict(row, move=move) if move else row)
            encode(submission_record).encode()
            if key:
                row = _with_versions(row, book, import_keys)
                row["import_keys"] = import_keys
                # Exclude unavailable records before building links in either direction.
                pages.listing(row)
                exchange.index([row], None, base_url)
                pages.home([row])
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError):
            unavailable.append(n)
            message = "The catalog could not display this record. The maintainers can check the reading."
            fallback = pages._frame("Record unavailable", "../../", f"<p>{message}</p>", noindex=True)
            status = {"number": n, "notice": pages.NOTICE, "error": message}
            emit(route, fallback, status)
            if key:
                emit(f"ontologies/{key}", fallback, status)
            continue
        emit(route, submission, submission_record)
        if key:
            listed.append(row)
    # Keep submission order in the index and within each group.
    listed.sort(key=lambda row: row["number"])
    groups.attach(listed)
    for row in listed:
        emit(f'ontologies/{row["key"]}', pages.listing(row), exchange.listing(row))
    index = exchange.index(listed, run, base_url, daily_check=daily_check)
    index["unavailable_submissions"] = unavailable
    project = repository()
    url = project + "/issues/new?template=add-an-ontology.yml" if project else None
    options = dict(submit_url=url, run_records=assigned.values(), daily_check=daily_check)
    home = pages.home(listed, run, **options)
    ordered = None
    if any(not row["practice"] and "connections" in row for row in listed):
        ordered = pages.home(listed, run, grouped=False, **options)
    warning = hub = ""
    if unavailable:
        missing = "1 record" if len(unavailable) == 1 else f"{len(unavailable)} records"
        warning = (f'<p class="notice">The catalog could not display {missing}. '
                   'The listing count covers the listings shown. '
                   'The totals for the latest run come from its own record.</p>')
    if preview:
        links = []
        for row in sorted(rows, key=lambda r: r["number"]):
            n = row["number"]
            timeline = row.get("history", [])
            if not row["key"]:
                label = "Waiting for review"
            elif pages._outcome(row["latest"]) == "No file received":
                label = "No file received at the latest check"
            elif not row.get("last_successful"):
                label = "Listed with no successful reading yet"
            elif row["latest"]["stop"]:
                label = "Latest check stopped"
            elif (len(timeline) >= 3 and timeline[-3].get("received")
                  and pages._outcome(timeline[-2]) == "No file received" and timeline[-1].get("received")):
                label = "File received again after one attempt that received none"
            elif len(timeline) > 1 and timeline[-2]["outcome"] != "complete":
                label = "The latest check finished after an earlier check stopped"
            elif run and row.get("listed_at") and row["listed_at"] > run["checked_at"]:
                label = "Listed after the latest run"
            elif row["change"] == "read-since-listing":
                label = "The readers finished on a later check"
            elif row["change"] == "imports":
                label = "Only the imported file changed"
            elif row["change"] == "unchanged" and pages._only_listed_reading(row, row["last_successful"]):
                label = "Listed, not checked again yet"
            elif row["change"] == "unchanged":
                label = "Matches the listed reading"
            else:
                label = "Review the latest check"
            links.append(f'<li><a href="submissions/{n}/index.html">{label} · submission #{n}</a></li>')
        hub = ('<section class="notice"><h2>Try the examples</h2>'
               f'<ul>{"".join(links)}</ul></section>')

    def annotated(page):
        page = page.replace('<main class="wrap" id="main">', '<main class="wrap" id="main">' + warning)
        return page.replace('<section class="flow">', hub + '<section class="flow">', 1)

    if ordered:
        emit("submission-order.html", annotated(ordered), None)
    emit("", annotated(home), index)
    emit("about", pages.about(preview=preview), exchange.about())
    return unavailable


def build(data, out, *, records=None, base_url="", preview=False):
    """Render into a new directory so a failed build leaves no partial site."""
    if not base_url and not preview:
        from .register import site_url
        base_url = site_url()
    submitted = submissions(data)
    rows = list(submitted.values())
    if records is not None:
        from .register import active
        by_key = active(records, data)
        rows = [by_key[row["key"]] if row["key"] else row for row in rows]
    elif any(row["key"] for row in rows):
        raise ValueError("Listing records are required")
    if any(bool(row.get("simulated")) != preview or (preview and not row["practice"]) for row in rows):
        raise ValueError("Simulated records belong in the practice preview only")
    path = data / "runs" / "latest.json"
    run = load(path) if path.exists() else None
    if out.is_symlink() or out.exists():
        raise ValueError("Choose a new output directory")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as staging:
        site = Path(staging) / "site"
        site.mkdir()
        unavailable = _render(rows, site, run, base_url, preview, records, submitted, daily.summary(data))
        site.rename(out)
    return {"submissions": len(rows), "listings": sum(bool(r["key"]) for r in rows),
            "unavailable_submissions": unavailable}
