"""Visit a bounded import graph. Only the transport may obtain documents."""

from collections import deque
from datetime import UTC, datetime
from hashlib import file_digest, sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .stops import explain

ACCEPT = "application/rdf+xml, text/turtle, application/owl+xml, application/xml;q=0.8, */*;q=0.1"
MAX_DOCUMENTS = 100
MAX_DEPTH = 5
MAX_BYTES = 256 * 1024 * 1024
MAX_REDIRECTS = 5
TIMEOUT = 60


def header_settings(version):
    return {"name": "RDFLib and XML header reader", "rdflib": version,
            "base": "final response address", "max_depth": MAX_DEPTH,
            "max_documents": MAX_DOCUMENTS, "max_bytes": MAX_BYTES,
            "max_redirects": MAX_REDIRECTS, "timeout_seconds": TIMEOUT}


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
        "syntax": root.get("syntax"),
        "imports": root.get("imports", []),
        "documents": documents,
        "fingerprint": fingerprint(documents) if documents and not stop else None,
        "stop": stop,
        "readers": [reader] if reader else [],
        "axioms_checked": False,
    }


def _receive(address, folder, transport):
    # Files live in a fresh directory per document. Paths never enter a reading.
    folder.mkdir(mode=0o700)
    response = transport.fetch(
        address, accept=ACCEPT, user_agent="OntologyCatalog/1",
        max_bytes=MAX_BYTES, timeout_seconds=TIMEOUT, max_redirects=MAX_REDIRECTS,
        out_dir=folder,
    )
    if response["asked"] != address:
        raise ValueError("Unexpected transfer")
    document = {field: response[field] for field in (
        "asked", "started", "finished", "answered", "status", "media_type", "bytes", "sha256"
    )}
    document["hops"] = [{key: hop[key] for key in ("address", "scheme", "status", "location")}
                        for hop in response["hops"]]
    document["accept"] = ACCEPT
    document["plain_http"] = any(
        url and url.lower().startswith("http:") for url in
        [address, document["answered"], *(h["address"] for h in document["hops"])]
    )
    document.update(syntax=None, ontology_iri=None, version_iri=None, imports=[])
    if response["outcome"] == "stopped":
        stop = response["stop"]
        document["stage"] = stop["stage"]
        delay = stop.get("detail", {}).get("retry_after_seconds")
        if type(delay) is int and delay >= 0:
            document["retry_after_seconds"] = delay
        return document, None, stop["code"]

    path = Path(response["body_path"])
    if (response["outcome"] != "received" or response["status"] != 200 or response["stop"]
            or transport.check_address(document["answered"]) is not None
            or path.is_symlink() or path.resolve(strict=True).parent != folder.resolve()
            or not path.is_file() or path.stat().st_size != response["bytes"]
            or response["bytes"] > MAX_BYTES):
        raise ValueError("Invalid transfer evidence")
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != document["sha256"]:
            raise ValueError("File differs from transfer")
    return document, path, None


def collect(address, folder, transport):
    """Record the root first. Each distinct requested address counts once."""
    from .header import HeaderError, read_header
    from rdflib import __version__

    reader = header_settings(__version__)
    documents = []
    queue = deque([(address, 0, None)])
    seen = {address}

    def stopped(code, status=None):
        return reading(documents, reader=reader,
                       stop=explain(code, imported=depth > 0, status=status))

    while queue:
        target, depth, parent = queue.popleft()
        if transport.check_address(target) is not None:
            return stopped("address-not-accepted")
        document, path, code = _receive(target, folder / str(len(documents)), transport)
        if path is not None:
            path = path.rename(path.parent / "document")
        document.update(depth=depth, imported_by=parent)
        documents.append(document)
        if code:
            return stopped(code, document["status"])
        try:
            document.update(read_header(path, document["answered"]))
        except HeaderError as error:
            return stopped(error.code)
        if depth and target not in (document["ontology_iri"], document["version_iri"]):
            return stopped("import-identity")
        for dependency in document["imports"]:
            if dependency in seen:
                continue
            if depth >= MAX_DEPTH or len(seen) >= MAX_DOCUMENTS:
                return reading(documents, reader=reader, stop=explain("import-limit", imported=True))
            seen.add(dependency)
            queue.append((dependency, depth + 1, target))
    return reading(documents, reader=reader)


def inspect(address, transport):
    """An exception from a tool is not a finding about an ontology."""
    try:
        with TemporaryDirectory() as directory:
            return collect(address, Path(directory), transport)
    except Exception:
        return reading([], stop=explain("catalog-error"), fault=True)
