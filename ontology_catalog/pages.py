"""Static pages with internal links and an optional GitHub submission form."""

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
    "unchanged": "The checked files match the listed reading.",
    "address": (
        "The same bytes came from a different final address. "
        "Relative identifiers may now point elsewhere. A curator needs to review the change."
    ),
    "root": "The main file has changed since listing. A curator needs to review the change.",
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
    if re.search(r"\bfile:/", str(value), re.I):
        return "Local reference withheld"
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
    if code in ("root", "imports", "address", "unchanged") and row.get("last_successful"):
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


def _header_note(data):
    if data.get("import_note") == "no-header":
        return "The imported file has no ontology header, as read."
    if data.get("other_headers"):
        return "The file has several ontology headers. The evidence identifies the header used and the others, as read."
    if data.get("syntax") and not data.get("ontology_iri"):
        return "The file has no ontology header, as read."
    return ""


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
        note = _header_note(latest)
        if note and latest.get("documents"):
            parts.append(f"<p>{note}</p>")
        if latest["outcome"] == "header-only":
            parts.append(
                "<p>Only the headers have been read. The catalog still needs to check the axioms. "
                "This reading cannot be listed yet.</p>"
            )
        elif not stop and latest["outcome"] == "complete" and not row.get("key"):
            parts.append("<p>A curator can now review this submission for listing.</p>")
    else:
        parts.append("<p>The catalog has no result for this address yet.</p>")
    if row.get("key"):
        parts.append(_change(row))
        if latest and (latest.get("stop") or row.get("change") in ("root", "imports", "identity", "address")):
            parts.append("<p>The listed reading stays in place.</p>")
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


def _owl_count(report, count, unit):
    if count is None:
        return "Not recorded"
    version = report.get("owlapi_version")
    reader = "OWL API" + (f" {_text(version)}" if version else "")
    return f"{_value(count)} {unit if count == 1 else unit + 's'}, as read by the {reader}"


def _owl_evidence(report, show_examples, document_indices=None):
    overview = [
        _fact("Main file alone", _load(report.get("root_alone"))),
        _fact("With imports", _load(report.get("with_imports"))),
        _fact("Axioms with imports", _owl_count(report, report.get("closure_axioms"), "axiom")),
    ]
    sections = [
        f'<h3>OWL API {_value(report.get("owlapi_version"))} · Axioms as read</h3>',
        '<p>Loading files does not establish consistency. File counts below exclude imported axioms. '
        'A missing count means the reader did not report one.</p>',
        '<p>Guessed declarations count the entity types the reader inferred. '
        'Unparsed triples count the RDF statements it left unread.</p>',
        f'<dl>{"".join(overview)}</dl>',
    ]
    docs = report.get("documents", [])
    if document_indices is None:
        document_indices = range(len(docs))
    for i, doc in zip(document_indices, docs, strict=True):
        if type(i) is not int or i < 0:
            raise ValueError("Invalid document index")
        heading = "Main file" if i == 0 else f"Imported file {i}"
        parsed = doc.get("axioms") is not None
        version = doc.get("version_iri")
        facts = [
            _fact("Ontology IRI", _value(doc.get("ontology_iri"))),
            _fact("Version IRI", "None found" if parsed and version is None else _value(version)),
            _fact("Direct imports", _imports(doc.get("imports") if parsed else None)),
            _fact("Axioms", _owl_count(report, doc.get("axioms"), "axiom")),
            _fact("Logical axioms", _owl_count(report, doc.get("logical_axioms"), "logical axiom")),
            _fact("Guessed declarations", _owl_count(report, doc.get("guessed"), "declaration")),
            _fact("Undeclared annotation properties beyond those guesses",
                  _owl_count(report, doc.get("undeclared_annotations"), "property")),
            _fact("Local names withheld", _owl_count(report, doc.get("file_names"), "name")),
            _fact("Unparsed triples", _owl_count(report, doc.get("unparsed"), "triple")),
        ]
        if show_examples:
            for field, label in (("guessed_examples", "Names used without a declaration"),
                                 ("undeclared_examples", "Additional undeclared annotation properties"),
                                 ("unparsed_examples", "Statements left unread")):
                examples = doc.get(field)
                if examples:
                    items = "".join(f"<li><code>{_value(s)}</code></li>" for s in examples[:20])
                    facts.append(_fact(label, f"<p>Examples as read</p><ul>{items}</ul>"))
        sections.append(f'<h4>OWL API · {heading}</h4><dl>{"".join(facts)}</dl>')
    return "".join(sections)


def _header_facts(data, show_title):
    facts = []
    note = _header_note(data)
    if note:
        facts.append(_fact("Header", note))
    if data.get("import_note") == "different-iri":
        facts.append(_fact("Import", "As read, the imported file declares a different ontology IRI "
                           "from the IRI in the import statement."))
    if data.get("ontology_iri"):
        facts.append(_fact("Ontology IRI as read", _value(data["ontology_iri"])))
        version = _value(data["version_iri"]) if data.get("version_iri") else "None declared"
        facts.append(_fact("Version IRI as read", version))
    if data.get("other_headers"):
        facts.append(_fact("Other headers as read", _imports(data["other_headers"])))
    if show_title and data.get("title"):
        facts.append(_fact("Title as read", _value(data["title"])))
        facts.append(_fact("Title property", _value(data.get("title_property"))))
    if data.get("syntax"):
        facts.append(_fact("File syntax", _value(data["syntax"])))
        facts.append(_fact("Direct imports as read", _imports(data.get("imports"))))
    return facts


def _response_address(response, field):
    address = response.get(field)
    if response.get("query_omitted"):
        address = address.partition("?")[0] if address else None
        return f'{_value(address)} · A query was omitted from the recorded address.'
    return _value(address)


def _document_stop(stop):
    if isinstance(stop, str):
        return _text(stop)
    message = _stop_text(stop)
    if stop.get("code"):
        message += f'<p>Stop code · <code>{_text(stop["code"])}</code></p>'
    return message


def _evidence(reading, listed):
    facts = []
    if reading.get("documents") or reading.get("ontology_iri"):
        facts.extend(_header_facts(reading, listed))
    if reading.get("fingerprint"):
        facts.append(_fact("Fingerprint", f'<code>{_text(reading["fingerprint"])}</code>'))
    if reading.get("stop"):
        facts.append(_fact("Stop code", f'<code>{_text(reading["stop"]["code"])}</code>'))
    body = f'<dl>{"".join(facts)}</dl>' if facts else ""
    if reading.get("owl"):
        body += _owl_evidence(reading["owl"], listed, reading.get("document_indices"))
    for i, doc in enumerate(reading.get("documents", [])):
        heading = f"Document {i + 1}"
        if doc.get("depth") is not None:
            heading = "Main file" if i == 0 else f"Imported file {i}"
        items = [_fact("Requested", _value(doc.get("asked")))]
        if doc.get("imported_by"):
            items.append(_fact("Imported by", _value(doc["imported_by"])))
        if doc.get("stop"):
            items.append(_fact("Import stopped" if i else "Check stopped", _document_stop(doc["stop"])))
        items.extend(_header_facts(doc, listed))
        for hop in doc.get("hops", []):
            address = _response_address(hop, "address")
            items.append(_fact("Response", f'{address} · HTTP {_value(hop.get("status"))}'))
        items.append(_fact("Answered", _response_address(doc, "answered")))
        for label, name in (("HTTP status", "status"), ("Media type", "media_type"),
                            ("Accept header", "accept"), ("Bytes", "bytes"), ("SHA-256", "sha256")):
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
        label = "the ontology IRI" if listed == row["listed"].get("ontology_iri") else "the listed address"
        return (
            f'<p><strong>The catalog checks this listing at {label}</strong> · {_value(listed)}</p>'
            '<p>The latest attempt and last successful reading refer to that address.</p>'
        )
    return ""


def _main_digest(reading):
    documents = reading.get("documents")
    return documents[0].get("sha256") if documents else None


def _file_comparison(submitted, alternate):
    left, right = _main_digest(submitted), _main_digest(alternate)
    if not right:
        return "<p>The catalog obtained no complete document at the ontology IRI during this check.</p>"
    if not left:
        return "<p>The catalog could not compare the two main files.</p>"
    data = "The two addresses returned the same bytes." if left == right else "The two addresses returned different bytes."
    if not all(r.get("syntax") for r in (submitted, alternate)):
        return f"<p>{data} The catalog could not compare their stated versions.</p>"
    first, second = submitted.get("version_iri"), alternate.get("version_iri")
    if not first and not second:
        version = "Neither file states a version IRI, as read."
    elif first == second:
        version = f"Both files state the same version IRI, as read · {_value(first)}"
    elif first and second:
        version = (
            f"The files state different version IRIs, as read. The submitted file states {_value(first)}. "
            f"The file at the ontology IRI states {_value(second)}."
        )
    else:
        origin = "submitted address" if first else "ontology IRI"
        version = f"Only the file at the {origin} states a version IRI, as read · {_value(first or second)}"
    return f"<p>{data} {version}</p>"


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
    parts.append(_file_comparison(submitted or {}, alternate))
    if alternate.get("stop"):
        parts.append(_stop_text(alternate["stop"]))
    return "".join(parts) + "</aside>"


def _duplicate(row):
    n = _number(row)
    original = _number({"number": row["duplicate_of"]})
    if n == original:
        raise ValueError("A submission cannot refer to itself")
    body = f"""
<div class="flow">
  <p class="eyebrow">{_practice(row)}Already submitted</p>
  <h1>Submission #{n}</h1>
  <p>This submission has an earlier reference. It creates no additional listing.</p>
  <p><a href="../../submissions/{original}/index.html">Open the first submission #{original}</a></p>
  <p>If the first submission is still waiting, close its issue and reopen it to request another check.</p>
  <p><a href="../../api/v1/submissions/{n}.json">View this record as JSON</a></p>
</div>"""
    return _frame(f"Submission #{n}", "../../", body, noindex=True)


def _detail(row, is_listing):
    number = _number(row)
    key = _key(row) if is_listing or row.get("key") else None
    path = f"ontologies/{key}" if is_listing else f"submissions/{number}"
    label = f"Listing {key}" if is_listing else f"Submission #{number}"
    reference = row.get("listed") or row.get("latest") or {}
    name = row.get("name") if key and row.get("listed") else None
    title = name or reference.get("ontology_iri")
    source = ""
    if name:
        prop = reference.get("title_property") if name == reference.get("title") else None
        origin = _value(prop) if prop else _value(row.get("name_source"))
        source = f'<p class="muted">Name source · {origin}</p>'
    link = ""
    if is_listing:
        link = f'<a href="../../submissions/{number}/index.html">Submission #{number}</a>'
    elif key:
        link = f'<a href="../../ontologies/{key}/index.html">Open listing {key}</a>'
    readings = []
    if key:
        readings.extend([("Listed reading", row.get("listed")), ("Last successful reading", row.get("last_successful"))])
    readings.append(("Latest attempt", row.get("latest")))
    banner = _practice(row) + (label if title else "Intake")
    if not key:
        banner += " · Not listed"
    body = f"""
<div class="flow">
  <p class="eyebrow">{banner}</p>
  <h1>{_value(title or label)}</h1>
  {source}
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
            listed = bool(key and reading == row.get("listed"))
            body += f'<details{opened}><summary>{summary}</summary>{_evidence(reading, listed)}</details>'
    return _frame(label, "../../", body + "</section>", noindex=not is_listing)


def submission(row):
    if row.get("duplicate_of") is not None:
        return _duplicate(row)
    return _detail(row, False)


def listing(row):
    if row.get("duplicate_of") is not None:
        raise ValueError("Duplicate submissions have no separate listing")
    return _detail(row, True)


def _entries(rows):
    cards = []
    for row in rows:
        key = _key(row)
        title = row.get("name") or row["listed"].get("ontology_iri") or key
        latest = row.get("latest")
        cards.append(f"""
<li class="panel">
  <div class="row-heading">
    <h3><a href="ontologies/{key}/index.html">{_value(title)}</a></h3>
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


def _submission_form(url):
    if url is None:
        return "<p>Open a submission issue in the catalog’s GitHub repository.</p>"
    pattern = (
        r"https://github\.com/([a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*)/"
        r"([a-zA-Z0-9._-]{1,100})/issues/new\?template=add-an-ontology\.yml"
    )
    match = re.fullmatch(pattern, url) if isinstance(url, str) else None
    if not match or len(match[1]) > 39 or match[2] in (".", ".."):
        raise ValueError("Invalid submission form URL")
    return f'<p><a href="{escape(url)}">Open the submission form on GitHub</a></p>'


def home(rows, run=None, submit_url=None):
    listings, practice = [], []
    for row in rows:
        if row.get("key") and row.get("duplicate_of") is None:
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
  {_submission_form(submit_url)}
  <p>Enter the public address of the ontology file once. Leave out passwords and access tokens.
  Keep the GitHub issue number to follow the check.</p>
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
  <p>The listed reading is the one a curator chose. A later check cannot change it.
  The last successful reading is the most recent check in which both readers read every file
  and the main file’s ontology identifier matched the listing, including when both lacked an identifier.
  The latest attempt records what happened even if the check stopped.</p>
  <p>A file can import another file. An import can change while the main file stays the same.
  A SHA-256 digest identifies the bytes the catalog received. The fingerprint combines the addresses and digests of the files checked.</p>
  <p>The JSON link on a record opens the machine-readable evidence. Dates use coordinated universal time (UTC).</p>
</section>
<section class="flow">
  <h2>How far the checks go</h2>
  <p>The catalog ties each claim to the files it read. It never edits a file.
  “As read” means the claim describes what the reader found in those particular files at that time.</p>
  <p>For each request, the evidence shows the address requested, any recorded redirects,
  the address that answered and the HTTP response code where available. For a file it received,
  the catalog records the byte count and SHA-256 digest. It marks any query it omitted from a recorded address.</p>
  <dl>
    <dt>Complete as read</dt>
    <dd>Both readers read the main file and its imports. See the evidence for limits on what each reader understood.</dd>
    <dt>Incomplete as read</dt>
    <dd>The catalog has some evidence but could not finish all the checks. The record explains what is missing.</dd>
    <dt>Stopped</dt>
    <dd>A reading was refused or the catalog encountered an error. The record gives the reason and a next step.</dd>
  </dl>
  <p>“Header only” means the catalog checked the header and has yet to check the axioms.</p>
  <p>OWL 2 expects one ontology header in an RDF document. When a file has none or has several,
  the catalog reports what it found as read. Where several remain after excluding imports,
  the reader chooses by address, then version identifier, then number of statements, then identifier order.</p>
  <p>OWL API reports the axioms it read. Guessed declarations and statements left unread
  can limit that reading. The evidence shows available counts and up to twenty examples per group
  from the listed reading. A missing count leaves that question open.</p>
  <p>A header alone cannot establish that every import was read, that every axiom was understood
  or that the ontology is consistent. The catalog makes no claim of conformance.</p>
</section>
<section class="flow">
  <h2>What is still missing</h2>
  <p>The site and API do not yet offer comparisons, ontology family information,
  statistics beyond basic axiom counts, term search, classification or reasoning.</p>
</section>""", "About")
