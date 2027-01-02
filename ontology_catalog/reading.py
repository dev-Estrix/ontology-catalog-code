"""Visit a bounded import graph. Only the transport may obtain documents."""

from collections import deque
from datetime import UTC, datetime, timedelta
from hashlib import file_digest, sha256
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit

from .stops import at_document, collection_stop, explain
from .fetch import shown, WORDS

# The forms of a file that the catalog reads, in the order in which it asks for them.
FORMS = {"RDF/XML": "application/rdf+xml", "Turtle": "text/turtle", "OWL/XML": "application/owl+xml"}
MAX_DOCUMENTS = 100
MAX_DEPTH = 5
MAX_BYTES = 256 * 1024 * 1024
MAX_REDIRECTS = 5
TIMEOUT = 60
MAX_TOTAL = 1024 * 1024 * 1024
MAX_SECONDS = 300
MAX_WAIT_SECONDS = 7 * 24 * 60 * 60


def repository():
    value = os.getenv("GITHUB_REPOSITORY", "")
    if re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", value):
        return "https://github.com/" + value
    return None


def user_agent():
    home = repository()
    return f"OntologyCatalog/1 (+{home}/issues)" if home else "OntologyCatalog/1 (offline tests)"


def accept_header(form=None):
    """Ask for a file in this form first, or else in the fixed order.

    No two weights are equal. A server with two forms of equal weight can send one today and the other tomorrow. Some
    servers only look for a name in the header, and not at its weight. So every header holds the same names.
    """
    names = sorted(FORMS.values(), key=lambda name: name != FORMS.get(form))
    return "{}, {};q=0.9, {};q=0.8, application/xml;q=0.7, */*;q=0.1".format(*names)


# What a stored document can have been asked for with. The last one, with three equal weights, is sent no more.
ACCEPTS = (*map(accept_header, FORMS),
           "application/rdf+xml, text/turtle, application/owl+xml, application/xml;q=0.8, */*;q=0.1")


def form_first(document):
    """The form to ask for first, so that a check sends again the header that brought this file of a listed reading.

    After the header with equal weights, the server's own label tells which form it chose, or else the syntax does. The
    label only selects one of the three headers. No text of a server ever enters a request.
    """
    for form in FORMS:
        if document["accept"] == accept_header(form):
            return form
    return next((form for form, name in FORMS.items() if name == document["media_type"]), document["syntax"])


def target(address):
    return address.partition("#")[0]


class Budget:
    def __init__(self, blocked=None):
        self.remaining = MAX_TOTAL
        self.deadline = monotonic() + MAX_SECONDS
        self.blocked = blocked if blocked is not None else {}

        self.base = None

    def waiting(self):
        now = utc_now()
        return {host for host, until in self.blocked.items() if not isinstance(until, str) or until > now}

    def limit(self, address):
        if self.remaining <= 0:
            return "scope-bytes"
        if monotonic() >= self.deadline:
            return "scope-time"
        return None


# Each reader of the catalog has a version, and every reading names it. A change that makes a reader say something else
# of the same bytes gives it the next number. tests/test_reader_versions.py pins what each version says of a few files.
HEADER_READER = 3
# The encodings besides UTF-8 that Python and Java decode alike, in every byte and every pair of bytes.
ENCODINGS = ("UTF-16LE", "UTF-16BE", *(f"ISO-8859-{n}" for n in (*range(1, 10), 11, 13, 15, 16)),
             *(f"windows-{n}" for n in range(1250, 1259)), "KOI8-R", "KOI8-U", "GB2312",
             *(f"IBM{n}" for n in (437, 775, 850, 852, 855, 857, 860, 861, 862, 863, 865, 866, 869)))


# Why a line that looks like an XML declaration is none.
DECLARATIONS = ("not-first", "no-version", "other-form")


def stop_facts(code, facts):
    """Check what the header reader says of a file beside its stop."""
    values = {"html_tags": lambda value: value is True,
              "xml_declaration": lambda value: code == "xml-declaration" and value in DECLARATIONS,
              "encoding": lambda value: code in ("encoding-conflict", "encoding-not-read") and type(value) is str
              and re.fullmatch("[A-Za-z][A-Za-z0-9._-]{0,39}", value)}
    if type(facts) is not dict or any(key not in values or not values[key](value) for key, value in facts.items()):
        raise ValueError("Invalid facts beside a stop")
    if code == "xml-declaration" and "xml_declaration" not in facts:
        raise ValueError("Missing fact beside a stop")


def header_settings(version):
    return {"name": "RDFLib and XML header reader", "reader_version": HEADER_READER, "rdflib": version,
            "base": "final response address", "max_depth": MAX_DEPTH,
            "max_documents": MAX_DOCUMENTS, "max_bytes": MAX_BYTES,
            "max_redirects": MAX_REDIRECTS, "timeout_seconds": TIMEOUT,
            "total_bytes": MAX_TOTAL, "scope_seconds": MAX_SECONDS,
            "header_seconds": 30, "linux_header_memory_bytes": 2 * 1024**3}


def utc_now():
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def fingerprint(documents):
    """Hash the UTF-8 JSON encoding of ordered address and content digest pairs."""
    pairs = sorted((doc["asked"], doc["sha256"]) for doc in documents)
    return sha256(json.dumps(pairs, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def reading(documents, *, stop=None, fault=False, reader=None):
    root = documents[0] if documents else {}
    return {
        "checked_at": utc_now(),
        "outcome": "error" if fault else "refused" if stop else "header-only",
        "ontology_iri": root.get("ontology_iri"),
        "version_iri": root.get("version_iri"),
        "title": root.get("title"), "title_property": root.get("title_property"),
        "other_headers": root.get("other_headers", []),
        "syntax": root.get("syntax"),
        "imports": root.get("imports", []),
        "documents": documents,
        "fingerprint": fingerprint(documents) if documents and not stop else None,
        "stop": stop,
        "readers": [reader] if reader else [],
        "axioms_checked": False,
    }


def _receive(address, folder, transport, budget=None, form=None):
    budget = budget or Budget()
    accept = accept_header(form)
    # Files live in a fresh directory per document. Paths never enter a reading.
    folder.mkdir(mode=0o700)
    response = transport.fetch(
        address, accept=accept, user_agent=user_agent(), max_redirects=MAX_REDIRECTS,
        max_bytes=min(MAX_BYTES, budget.remaining),
        timeout_seconds=TIMEOUT, seconds_left=budget.deadline - monotonic(),
        out_dir=folder, blocked_hosts=budget.waiting(),
    )
    if response["asked"] != shown(address):
        raise ValueError("Unexpected transfer")
    document = {field: response[field] for field in (
        "asked", "started", "finished", "answered", "status", "media_type", "bytes", "sha256", "etag", "last_modified"
    )}
    document["hops"] = [{key: hop[key] for key in ("address", "scheme", "status", "location")}
                        for hop in response["hops"]]
    document["query_omitted"] = response.get("query_omitted", False)
    for hop, original in zip(document["hops"], response["hops"]):
        if original.get("query_omitted"):
            hop["query_omitted"] = True
    for field in ("etag", "last_modified"):
        value = document[field]
        if value is not None and (len(value) > 2048 or not value.isprintable() or "file:/" in value.lower()
                                  or (field == "etag" and "/" in value)):
            document[field] = None
    document["accept"] = accept
    document["plain_http"] = any(
        url and url.lower().startswith("http:") for url in
        [address, document["answered"], *(h["address"] for h in document["hops"])]
    )
    document.update(syntax=None, ontology_iri=None, version_iri=None, imports=[],
                    other_headers=[], title=None, title_property=None)
    if response["outcome"] == "stopped":
        stop = response["stop"]
        document["stage"] = stop["stage"]
        if stop["code"] in WORDS:
            field, allowed = WORDS[stop["code"]]
            detail = stop["detail"].get(field)
            if detail in allowed:
                document["detail"] = {field: detail}
        delay = stop.get("detail", {}).get("retry_after_seconds")
        if type(delay) is int and 0 <= delay <= 999999999:
            document["retry_after_seconds"] = delay
        if document["status"] == 429 or "retry_after_seconds" in document:
            # HTTP 429 blocks its host, for the rest of the run if it names no time.
            # HTTP 503 blocks it only for a time that it names.
            end = None
            if "retry_after_seconds" in document:
                wait = timedelta(seconds=min(document["retry_after_seconds"], MAX_WAIT_SECONDS))
                end = (datetime.fromisoformat(document["finished"]) + wait).strftime("%Y-%m-%dT%H:%M:%SZ")
            budget.blocked[urlsplit(document["answered"] or address).hostname] = end
        return document, None, stop["code"]

    path = Path(response["body_path"])
    if (response["outcome"] != "received" or response["status"] != 200 or response["stop"]
            or transport.check_address(document["answered"], submitted=False) is not None
            or path.is_symlink() or path.resolve(strict=True).parent != folder.resolve()
            or not path.is_file() or path.stat().st_size != response["bytes"]
            or response["bytes"] > min(MAX_BYTES, budget.remaining)):
        raise ValueError("Invalid transfer evidence")
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != document["sha256"]:
            raise ValueError("File differs from transfer")
    budget.base = response.get("base") or document["answered"]
    if shown(budget.base) != document["answered"]:
        raise ValueError("Inconsistent response base")
    if budget.base != document["answered"] or address != document["asked"]:
        # Temporary inputs for the second reader, removed along with the body.
        (folder / "origins.json").write_text(json.dumps([address, budget.base]), encoding="utf-8")
    budget.remaining -= document["bytes"]
    return document, path, None


def collect(address, folder, transport, budget=None, forms=None):
    """Record the root first. Each distinct requested address counts once.

    `forms` names by its address the form to ask for first, for each file of a listed reading. See form_first.
    """
    from .header import HeaderError
    from .first_reader import isolated_header
    from rdflib import __version__

    reader = header_settings(__version__)
    budget = budget or Budget()
    address = target(address)
    documents = []
    queue = deque([(address, 0, None)])
    seen = {address}
    omitted = {shown(address): address}
    reason = None

    def stopped(code):
        reason = explain(code, imported=bool(documents))
        return reading(documents, reader=reader, stop=collection_stop(reason, documents))

    while queue:
        url, depth, parent = queue.popleft()
        limit = budget.limit(url)
        if limit:
            return stopped(limit)
        if not depth and transport.check_address(url) is not None:
            return stopped("address-not-accepted")
        document, path, code = _receive(url, folder / str(len(documents)), transport, budget,
                                        (forms or {}).get(shown(url)))
        if path is not None:
            path = path.rename(path.parent / "document")
        document.update(depth=depth, imported_by=parent)
        documents.append(document)
        if code:
            detail = document.get("detail")
            if code == "too-many-requests":
                detail = {"retry_after_seconds": document.get("retry_after_seconds")}
            why = explain(
                code, imported=depth > 0, status=document["status"], detail=detail,
                redirected=bool(document["hops"] and not document["answered"]),
                total_limit=budget.remaining < MAX_BYTES,
            )
            document["stop"] = at_document(why, document, len(documents) - 1)
            reason = reason or document["stop"]
            continue
        seconds = max(1, min(30, int(budget.deadline - monotonic())))
        try:
            header = isolated_header(path, budget.base, asked=url, digest=document["sha256"],
                                     seconds=seconds)
            names = [header["ontology_iri"], header["version_iri"], *header["other_headers"]]
            if any(iri and iri != shown(iri) for iri in names):
                raise HeaderError("identity-query")
            requested = sorted(header["imports"], key=shown)
            aliases = [shown(iri) for iri in requested]
            if len(set(aliases)) != len(requested):
                raise HeaderError("import-query")
            for name in requested:
                clean = target(shown(name))
                if omitted.setdefault(clean, target(name)) != target(name):
                    raise HeaderError("import-query")
            document.update(header, imports=aliases)
            if requested != aliases:
                document["imports_query_omitted"] = True
            if document["title"] and len(document["title"]) > 4096:
                document.update(title=None, title_property=None)
        except HeaderError as error:
            code = "scope-time" if error.code == "header-time" and seconds < 30 else error.code
            document.update(error.facts)
            why = explain(code, imported=depth > 0, detail=error.facts)
            document["stop"] = at_document(why, document, len(documents) - 1)
            reason = reason or document["stop"]
            continue
        if depth and shown(url) not in {target(n) for n in (document["ontology_iri"], document["version_iri"]) if n}:
            document["import_note"] = "different-iri" if document["ontology_iri"] else "no-header"
        for iri in requested:
            dependency = target(iri)
            if dependency in seen:
                continue
            if depth >= MAX_DEPTH or len(seen) >= MAX_DOCUMENTS:
                return stopped("import-limit")
            seen.add(dependency)
            queue.append((dependency, depth + 1, shown(url)))
    return reading(documents, reader=reader, stop=reason)


def inspect(address, transport):
    """An exception from a tool is not a finding about an ontology."""
    from .disclosure import protect
    from .evidence import MAX_RESULT, packed, require
    try:
        with TemporaryDirectory() as directory:
            result = protect(collect(address, Path(directory), transport))
            require(len(packed(result)) + 1 <= MAX_RESULT)
            return result
    except Exception:
        return reading([], stop=explain("catalog-error"), fault=True)
