"""Static catalog pages. Only catalog routes become links."""

from datetime import datetime
from html import escape
import re


NAME = "Ontology Catalog"
NOTICE = "Inclusion in the catalog does not imply NCOR endorsement or certification."
OUTCOMES = {
    "complete": "Complete as read",
    "incomplete": "Incomplete as read",
    "refused": "Reading refused",
    "error": "Catalog error",
    "header-only": "Header only",
}
CHANGES = {
    "unchanged": "The checked files match the approved reading.",
    "root": "The main file has changed since approval. A curator needs to review the change.",
    "imports": (
        "Only the imports changed. The main file is unchanged. "
        "A curator needs to review the imports."
    ),
    "identity": (
        "The file declares a different ontology identifier. "
        "A curator needs to check which ontology this address serves."
    ),
}


def _text(value):
    # Keep untrusted directional controls from changing the order of surrounding text.
    text = re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "\ufffd", str(value))
    return escape(text)


def _value(value):
    if value is None or value == "":
        return "Not recorded"
    return f"<bdi>{_text(value)}</bdi>"


def _number(row):
    n = row["number"]
    if type(n) is not int or n < 1:
        raise ValueError("Invalid submission number")
    return n


def _key(row):
    key = row["key"]
    if not isinstance(key, str) or not re.fullmatch(r"oc-[a-z0-9]{8}", key):
        raise ValueError("Invalid listing key")
    return key


def _date(reading):
    if not reading or not reading.get("checked_at"):
        return "No check recorded"
    stamp = reading["checked_at"]
    when = datetime.fromisoformat(stamp)
    if not stamp.endswith("Z"):
        raise ValueError("Expected a UTC date")
    return f'<time datetime="{_text(stamp)}">{when:%Y-%m-%d %H:%M:%S} UTC</time>'


def _frame(title, base, body, current="", *, noindex=False):
    def nav(target, label):
        active = ' aria-current="page"' if current == label else ""
        return f'<a href="{base}{target}"{active}>{label}</a>'

    robots = '<meta name="robots" content="noindex">' if noindex else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
{robots}
<meta http-equiv="Content-Security-Policy" content="script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'">
<title>{_text(title)} · {NAME}</title>
<link rel="stylesheet" href="{base}static/catalog.css">
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header>
  <div class="wrap bar">
    <a class="brand" href="{base}index.html">{NAME}</a>
    <nav aria-label="Main">
      {nav("index.html", "Catalog")}
      {nav("index.html#submit", "Submit")}
      {nav("about/index.html", "About")}
    </nav>
  </div>
</header>
<main class="wrap" id="main">{body}</main>
<footer><div class="wrap"><p>{NOTICE}</p></div></footer>
</body>
</html>
"""


def _outcome(reading):
    return OUTCOMES[reading["outcome"]] if reading else "No check recorded"


def _practice(row):
    return "Practice · " if row.get("practice") else ""


def _change(row):
    code = row.get("change")
    if code is None:
        return ""
    text = CHANGES[code]
    if code in ("root", "imports", "unchanged") and row.get("last_successful"):
        text = f'Last successful check · {_date(row["last_successful"])}<br>{text}'
    return f"<p>{text}</p>"


def _reading_card(title, reading):
    warning = " warning" if reading and reading.get("stop") else ""
    parts = [f'<article class="panel{warning}"><h3>{title}</h3>']
    if reading:
        parts.extend([
            f"<p>{_date(reading)}</p>",
            f"<p><strong>{_outcome(reading)}</strong></p>",
        ])
        if reading.get("ontology_iri"):
            version = _value(reading["version_iri"]) if reading.get("version_iri") else "No version identifier declared"
            parts.append(f'<p><span class="label">Version as read</span><br>{version}</p>')
    else:
        parts.append("<p>None recorded.</p>")
    return "".join(parts) + "</article>"


def _stop_text(stop):
    return (
        f'<p>{_text(stop["where"])} {_text(stop["cause"])}</p>'
        f'<p><strong>Next step</strong> · {_text(stop["remedy"])} {_text(stop["actor"])}</p>'
    )


def _latest(row):
    latest = row.get("latest")
    parts = ['<aside class="notice']
    if latest and latest.get("stop"):
        parts.append(" warning")
    parts.append(f'"><h2>Latest attempt · {_outcome(latest)}</h2>')
    if latest:
        parts.append(f"<p>{_date(latest)}</p>")
        stop = latest.get("stop")
        if stop:
            parts.append(_stop_text(stop))
        if latest["outcome"] == "header-only":
            parts.append(
                "<p>Only the headers have been read. The catalog still needs to check the axioms. "
                "This reading cannot be approved yet.</p>"
            )
        elif not stop and latest["outcome"] == "complete" and not row.get("key"):
            parts.append("<p>A curator can now review this submission for listing.</p>")
    else:
        parts.append("<p>The catalog has no result for this address yet.</p>")
    if row.get("key"):
        parts.append(_change(row))
        if latest and (latest.get("stop") or row.get("change") in ("root", "imports", "identity")):
            parts.append("<p>The approved reading remains listed.</p>")
    return "".join(parts) + "</aside>"


def _fact(label, html):
    return f"<dt>{label}</dt><dd>{html}</dd>"


def _imports(iris):
    if iris is None:
        return "Not recorded"
    declared = "".join(f"<li>{_value(item)}</li>" for item in iris)
    return f"<ul>{declared}</ul>" if declared else "None declared"


def _load(value):
    if value is None:
        return "Not recorded"
    return "Loaded" if value is True else "No successful load recorded"


def _owl_evidence(report):
    overview = [
        _fact("Main file alone", _load(report.get("root_alone"))),
        _fact("With imports", _load(report.get("with_imports"))),
        _fact("Axioms with imports", _value(report.get("closure_axioms"))),
    ]
    sections = [
        f'<h3>OWL API {_value(report.get("owlapi_version"))} · Axioms as read</h3>',
        '<p>Loading files does not establish consistency. File counts below exclude imported axioms. '
        'A missing count means the reader did not report one.</p>',
        '<p>Guessed declarations count the entity types the reader inferred. '
        'Unparsed triples count the RDF statements it left unread.</p>',
        f'<dl>{"".join(overview)}</dl>',
    ]
    for i, doc in enumerate(report.get("documents", [])):
        heading = "Main file" if i == 0 else f"Imported file {i}"
        parsed = doc.get("axioms") is not None
        version = doc.get("version_iri")
        facts = [
            _fact("Ontology IRI", _value(doc.get("ontology_iri"))),
            _fact("Version IRI", "None found" if parsed and version is None else _value(version)),
            _fact("Direct imports", _imports(doc.get("imports") if parsed else None)),
            _fact("Axioms", _value(doc.get("axioms"))),
            _fact("Guessed declarations", _value(doc.get("guessed"))),
            _fact("Unparsed triples", _value(doc.get("unparsed"))),
        ]
        sections.append(f'<h4>OWL API · {heading}</h4><dl>{"".join(facts)}</dl>')
    return "".join(sections)


def _evidence(reading):
    facts = []
    if reading.get("ontology_iri"):
        facts.append(_fact("Ontology IRI", _value(reading["ontology_iri"])))
        facts.append(_fact("Version IRI", _value(reading.get("version_iri")) if reading.get("version_iri") else "None declared"))
        facts.append(_fact("Syntax", _value(reading.get("syntax"))))
        facts.append(_fact("Direct imports", _imports(reading.get("imports"))))
    if reading.get("fingerprint"):
        facts.append(_fact("Fingerprint", f'<code>{_text(reading["fingerprint"])}</code>'))
    if reading.get("stop"):
        facts.append(_fact("Stop code", f'<code>{_text(reading["stop"]["code"])}</code>'))
    body = f'<dl>{"".join(facts)}</dl>' if facts else ""
    if reading.get("owl"):
        body += _owl_evidence(reading["owl"])
    for i, doc in enumerate(reading.get("documents", [])):
        heading = f"Document {i + 1}"
        if doc.get("depth") is not None:
            heading = "Main file" if i == 0 else f"Imported file {i}"
        items = [_fact("Requested", _value(doc.get("asked")))]
        if doc.get("imported_by"):
            items.append(_fact("Imported by", _value(doc["imported_by"])))
        if doc.get("ontology_iri"):
            items.append(_fact("Ontology IRI as read", _value(doc["ontology_iri"])))
            version = _value(doc.get("version_iri")) if doc.get("version_iri") else "None declared"
            items.append(_fact("Version IRI as read", version))
            items.append(_fact("File syntax", _value(doc.get("syntax"))))
        for hop in doc.get("hops", []):
            items.append(_fact("Response", f'{_value(hop.get("address"))} · HTTP {_value(hop.get("status"))}'))
        items.append(_fact("Answered", _value(doc.get("answered"))))
        for label, name in (("HTTP status", "status"), ("Media type", "media_type"), ("Bytes", "bytes"), ("SHA-256", "sha256")):
            if doc.get(name) is not None:
                items.append(_fact(label, _value(doc[name])))
        body += f'<h3>{heading}</h3><dl>{"".join(items)}</dl>'
    return body


def _plain_http(reading):
    for doc in reading.get("documents", []):
        if any((doc.get(field) or "").lower().startswith("http://") for field in ("asked", "answered")):
            return True
        if any(hop.get("scheme") == "http" for hop in doc.get("hops", [])):
            return True
    return False


def _address_note(row):
    listed = row.get("listed_address")
    if row.get("key") and listed and listed != row["address"]:
        label = "the ontology IRI" if listed == row["approved"].get("ontology_iri") else "the listed address"
        return (
            f'<p><strong>The catalog checks this listing at {label}</strong> · {_value(listed)}</p>'
            '<p>The latest attempt and last successful reading refer to that address.</p>'
        )
    return ""


def _alternate_note(alternate, submitted):
    parts = [
        '<aside class="notice"><h2>Check at the ontology IRI</h2>',
        f'<p>{_outcome(alternate)} · {_date(alternate)}</p>',
    ]
    original = (submitted or {}).get("ontology_iri")
    if original:
        parts.append(f'<p>Identifier in the submitted file · {_value(original)}</p>')
    if alternate.get("ontology_iri"):
        if alternate["ontology_iri"] == original:
            parts.append("<p>The file at that address declares the same ontology IRI.</p>")
        else:
            parts.append(f'<p>Ontology IRI as read at that address · {_value(alternate["ontology_iri"])}</p>')
    if alternate.get("stop"):
        parts.append(_stop_text(alternate["stop"]))
    return "".join(parts) + "</aside>"


def _detail(row, is_listing):
    number = _number(row)
    key = _key(row) if is_listing or row.get("key") else None
    path = f"ontologies/{key}" if is_listing else f"submissions/{number}"
    label = f"Listing {key}" if is_listing else f"Submission #{number}"
    reference = row.get("approved") or row.get("latest") or {}
    title = reference.get("ontology_iri")
    link = ""
    if is_listing:
        link = f'<a href="../../submissions/{number}/index.html">Submission #{number}</a>'
    elif key:
        link = f'<a href="../../ontologies/{key}/index.html">Open listing {key}</a>'
    readings = []
    if key:
        readings.extend([("Approved reading", row.get("approved")), ("Last successful reading", row.get("last_successful"))])
    readings.append(("Latest attempt", row.get("latest")))
    banner = _practice(row) + (label if title else "Intake")
    if not key:
        banner += " · Not listed"
    body = f"""
<div class="flow">
  <p class="eyebrow">{banner}</p>
  <h1>{_value(title or label)}</h1>
  <p class="muted">Submitted address · {_value(row["address"])}</p>
  {_address_note(row)}
</div>
{_latest(row)}
<div class="links">{link}
  <a href="#evidence">Check the evidence</a>
  <a href="../../api/v1/{path}.json">View this record as JSON</a>
</div>"""
    if key:
        cards = "".join(_reading_card(title, r) for title, r in readings)
        body += f'<section><h2>Reading history</h2><div class="readings">{cards}</div></section>'
    submitted = row.get("submitted")
    if submitted and submitted != row.get("latest"):
        readings.insert(0, ("First reading at the submitted address", submitted))
    alternate = row.get("alternate")
    if alternate:
        body += _alternate_note(alternate, submitted)
        readings.insert(0, ("Check at the ontology IRI", alternate))
    if any(r and _plain_http(r) for _, r in readings):
        body += '<p class="notice warning">A request used plain HTTP. The connection did not verify the server’s identity.</p>'
    body += '<section id="evidence" class="flow"><h2>Evidence as read</h2>'
    body += '<p>An IRI is an identifier. An import names another document this ontology uses. '
    body += 'An axiom is a statement in the ontology.</p>'
    for name, reading in reversed(readings):
        if reading:
            opened = " open" if name == "Latest attempt" else ""
            summary = f'{name} · {_outcome(reading)} · {_date(reading)}'
            body += f'<details{opened}><summary>{summary}</summary>{_evidence(reading)}</details>'
    return _frame(label, "../../", body + "</section>", noindex=not is_listing)


def submission(row):
    return _detail(row, False)


def listing(row):
    return _detail(row, True)


def _entries(rows):
    cards = []
    for row in rows:
        key = _key(row)
        iri = row["approved"].get("ontology_iri") or key
        latest = row.get("latest")
        cards.append(f"""
<li class="panel">
  <div class="row-heading">
    <h3><a href="ontologies/{key}/index.html">{_value(iri)}</a></h3>
    <span class="label">{_practice(row)}{key}</span>
  </div>
  <p>Latest attempt · {_outcome(latest)} · {_date(latest)}</p>
  {_change(row)}
</li>""")
    return '<ul class="entries">' + "".join(cards) + "</ul>"


def _run_summary(run):
    if not run:
        return '<p class="muted">No catalog run recorded yet.</p>'
    values = []
    for field, label in (("checked", "checked"), ("not_checked", "not checked")):
        value = run.get(field)
        if isinstance(value, list):
            value = len(value)
        if type(value) is int and value >= 0:
            values.append(f"{value} {label}")
    return f'<p class="muted">Latest catalog run · {" · ".join([_date(run), *values])}</p>'


def home(rows, run=None):
    listings, practice = [], []
    for row in rows:
        if row.get("key"):
            (practice if row.get("practice") else listings).append(row)
    count = len(listings)
    cards = _entries(listings) if listings else '<p class="muted">No ontologies are listed yet.</p>'
    examples = ""
    if practice:
        examples = f"""
<section class="flow">
  <h2>Practice entries</h2>
  <p>These invented examples are excluded from the listing count.</p>
  {_entries(practice)}
</section>"""
    body = f"""
<div class="flow">
  <h1>{NAME}</h1>
  <p class="intro">Find ontologies and see which files the catalog read, when it checked them and what changed.</p>
  {_run_summary(run)}
  <div class="links"><a href="#submit">How to submit an ontology</a>
    <a href="api/v1/index.json">View the catalog as JSON</a></div>
</div>
<section class="flow">
  <div class="row-heading">
    <h2>Listed ontologies</h2>
    <span class="count">{count} {"listing" if count == 1 else "listings"}</span>
  </div>
  {cards}
</section>
{examples}
<section class="notice" id="submit">
  <h2>Submit an ontology</h2>
  <p>Open a submission issue in the catalog’s GitHub repository. Enter the address of the ontology file once.
  Keep the issue number as your reference. The result page stays at the same link after approval.</p>
</section>"""
    return _frame("Browse", "", body, "Catalog")


def about():
    return _frame("About", "../", """
<div class="flow">
  <h1>About the catalog</h1>
  <p class="intro">The catalog records what an ontology file said when it was checked. A publisher can change that file later.</p>
  <a href="../api/v1/about.json">View the catalog information as JSON</a>
</div>
<section class="flow">
  <h2>Reading a listing</h2>
  <p>The approved reading is the one a curator accepted. A later check cannot change it.
  The last successful reading is the most recent complete check of that same ontology.
  The latest attempt records what happened even if the check stopped.</p>
  <p>A file can import another file. An import can change while the main file stays the same.
  A SHA-256 digest identifies the bytes the catalog received. The fingerprint combines the addresses and digests of the files checked.</p>
  <p>The JSON link on a record opens the machine-readable evidence. Dates use coordinated universal time (UTC).</p>
</section>
<section class="flow">
  <h2>How far the checks go</h2>
  <p>Under the draft standard <cite>The File Decides</cite>, a claim needs to be traceable to the files read.
  The catalog gives the source address, the identifiers stated in the file and the limits of the check where available.</p>
  <p>A header alone cannot establish that every import was read, that every axiom was understood
  or that the ontology is consistent. The catalog makes no claim of conformance to the standard.</p>
</section>""", "About")
