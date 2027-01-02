"""Check document evidence without contacting any host or reading the source again."""

from collections import deque
from datetime import datetime
from ipaddress import ip_address
import re
from urllib.parse import urlsplit

from .disclosure import private_iri
from .reading import ACCEPTS, ENCODINGS, MAX_BYTES, MAX_DEPTH, MAX_DOCUMENTS, MAX_REDIRECTS, MAX_TOTAL, stop_facts


_FIELDS = frozenset((
    "asked", "started", "finished", "hops", "answered", "status", "media_type",
    "bytes", "sha256", "accept", "plain_http", "syntax", "ontology_iri",
    "query_omitted", "etag", "last_modified", "title", "title_property", "other_headers",
    "version_iri", "imports", "depth", "imported_by",
))
_STAGES = ("address", "lookup", "connect", "tls", "request", "redirect", "status", "body")
_REDIRECTS = (301, 302, 303, 307, 308)
_UNSAFE = re.compile(r'[\s\x00-\x1f\x7f-\x9f\ud800-\udfff<>"{}|^\x60\\]|%(?![0-9a-fA-F]{2})')
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_MEDIA = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]{0,126}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}")


def _check(ok):
    if not ok:
        raise ValueError("Invalid document evidence")


def _stamp(value):
    _check(type(value) is str and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value))
    datetime.fromisoformat(value)


def _iri(value, limit=2000):
    _check(type(value) is str and 0 < len(value) <= limit and not _UNSAFE.search(value))
    _check(value.count("#") <= 1)
    parts = urlsplit(value)
    _check(parts.scheme and not private_iri(value) and parts.username is None)
    if parts.scheme in ("http", "https", "ftp", "ftps"):
        _check(parts.hostname)
    return parts


def _name(value):
    # No reader records a query, which can hide a token. Refuse one here, where the fault stays with one result.
    _iri(value)
    _check("?" not in value.partition("#")[0])


def is_name(value):
    """Whether a record can hold this as a name that a file states."""
    try:
        _name(value)
    except ValueError:
        return False
    return True


def _address(value, limit=2000):
    parts = _iri(value, limit)
    _check(parts.scheme in ("http", "https") and "#" not in value and "?" not in value)
    host = parts.hostname
    plain = parts.scheme == "http"
    default = "80" if plain else "443"
    authority = "[" + host + "]" if ":" in host else host
    _check(parts.netloc.lower() in (authority, authority + ":" + default))
    _check("%" not in host)
    try:
        ip = ip_address(host)
    except ValueError:
        dns = host.removesuffix(".").encode("idna").decode("ascii").lower()
        _check(len(dns) <= 253 and all(_LABEL.fullmatch(s) for s in dns.split(".")))
        _check(not dns.endswith((".localhost", ".local")) and dns not in ("localhost", "local"))
        _check(not re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", dns))
    else:
        ip = getattr(ip, "ipv4_mapped", None) or ip
        _check(ip.is_global and not ip.is_multicast and not ip.is_reserved)
    return plain


def _transfer(doc, failed):
    stage = doc.get("stage")
    _check(doc["accept"] in ACCEPTS and type(doc["query_omitted"]) is bool)
    _stamp(doc["started"])
    _stamp(doc["finished"])
    _check(doc["started"] <= doc["finished"])
    media = doc["media_type"]
    _check(media is None or (type(media) is str and _MEDIA.fullmatch(media)))
    for field in ("etag", "last_modified"):
        value = doc[field]
        _check(value is None or (type(value) is str and len(value) <= 2048 and value.isprintable()))
    url = doc["asked"]
    if stage == "address":
        _check(doc["depth"] > 0 and not doc["hops"])
        plain = _iri(url).scheme == "http"
    else:
        plain = _address(url)
    hops = doc["hops"]
    _check(type(hops) is list and len(hops) <= MAX_REDIRECTS + 1)
    for i, hop in enumerate(hops):
        fields = {"address", "scheme", "status", "location"}
        _check(type(hop) is dict and hop.keys() in (fields, fields | {"query_omitted"}))
        _check(hop.get("query_omitted", True) is True)
        _check(hop["address"] == url and hop["scheme"] == urlsplit(url).scheme)
        status = hop["status"]
        _check(type(status) is int and 100 <= status <= 599)
        location = hop["location"]
        if location is None:
            _check(i == len(hops) - 1)
        else:
            _check(status in _REDIRECTS)
            _iri(location, 8000)
            location = location.partition("#")[0]
            next_plain = _address(location, 8000)
            _check(not next_plain or plain)
            url = location
    _check(doc["plain_http"] is plain)
    if stage in ("address", "lookup", "connect", "tls", "request"):
        _check(doc["answered"] is None and doc["status"] is None and media is None)
        _check(not hops or (len(hops) <= MAX_REDIRECTS and hops[-1]["location"] is not None))
    else:
        _check(hops and hops[-1]["address"] == doc["answered"])
        _check(type(doc["status"]) is int and doc["status"] == hops[-1]["status"])
        if stage == "redirect":
            _check(doc["status"] in _REDIRECTS)
        else:
            _check(hops[-1]["location"] is None)
            _check((doc["status"] == 200) == (stage != "status"))
    if failed:
        _check(stage in _STAGES and doc["bytes"] is None and doc["sha256"] is None)
        if "retry_after_seconds" in doc:
            delay = doc["retry_after_seconds"]
            _check(doc["status"] in (429, 503) and type(delay) is int and 0 <= delay <= 999999999)
    else:
        _check(type(doc["bytes"]) is int and 0 <= doc["bytes"] <= MAX_BYTES)
        _check(type(doc["sha256"]) is str and re.fullmatch(r"[0-9a-f]{64}", doc["sha256"]))


def validate_documents(documents: list, address: str, *, partial=False):
    """Require the complete breadth-first scope or an uninterrupted prefix at a stop.

    The caller checks the reason for a stop and the reported outcome. This test
    establishes internal agreement only. It cannot verify DNS or source bytes.
    """
    _check(type(partial) is bool and type(documents) is list and len(documents) <= MAX_DOCUMENTS)
    if not documents:
        _check(partial)
        if address is not None:
            _address(address)
        return
    _address(address)
    queue = deque([(address, 0, None)])
    seen = {address}
    total = 0
    for i, doc in enumerate(documents):
        _check(queue and type(doc) is dict)
        target, depth, parent = queue.popleft()
        final = partial and i == len(documents) - 1
        failed = "stage" in doc
        stopped = "stop" in doc
        if stopped:
            _check(partial and doc["syntax"] is None)
        if failed:
            _check((stopped or final) and doc.keys() - {"detail", "stop"} in (
                _FIELDS | {"stage"}, _FIELDS | {"stage", "retry_after_seconds"}))
        else:
            facts = {key: doc[key] for key in ("encoding", "xml_declaration", "html_tags") if key in doc}
            _check(doc.keys() - facts.keys()
                   - {"stop", "import_note", "imports_query_omitted", "local_names"} == _FIELDS)
            if doc["syntax"]:
                _check(not facts or facts.keys() == {"encoding"} and facts["encoding"] in ENCODINGS
                       and doc["syntax"] in ("RDF/XML", "OWL/XML"))
            else:
                stop_facts(doc["stop"]["code"] if stopped else None, facts)
            if "local_names" in doc:
                _check(doc["local_names"] is True and doc["syntax"] is not None)
        _check(type(doc["depth"]) is int and doc["depth"] == depth)
        _check(doc["asked"] == target and doc["imported_by"] == parent)
        _transfer(doc, failed)
        if i:
            _check(documents[i - 1]["finished"] <= doc["started"])
        total += doc["bytes"] or 0
        _check(total <= MAX_TOTAL)
        others = doc["other_headers"]
        _check(type(others) is list)
        for other in others:
            _name(other)
        _check(others == sorted(set(others)) and doc["ontology_iri"] not in others)
        title = doc["title"]
        if title is None:
            _check(doc["title_property"] is None)
        else:
            _check(type(title) is str and title.strip() and len(title) <= 4096 and "file:/" not in title.lower())
            _check(doc["title_property"] in (
                "http://purl.org/dc/terms/title", "http://purl.org/dc/elements/1.1/title",
                "http://www.w3.org/2000/01/rdf-schema#label",
            ))
        names = doc["imports"]
        if "imports_query_omitted" in doc:
            _check(doc["imports_query_omitted"] is True and names)
        _check(type(names) is list and all(type(name) is str for name in names))
        _check(len(names) <= 1024 and len(others) <= 1024 and sum(map(len, names + others)) <= 65536)
        if failed or doc["syntax"] is None:
            _check(not others and title is None)
            _check((stopped or final) and doc["ontology_iri"] is doc["version_iri"] is doc["syntax"] is None and not names)
            _check("import_note" not in doc)
            continue
        _check(doc["bytes"] > 0 and doc["syntax"] in ("Turtle", "RDF/XML", "OWL/XML"))
        if doc["ontology_iri"] is not None:
            _name(doc["ontology_iri"])
        elif doc["syntax"] != "OWL/XML":
            _check(not names and doc["version_iri"] is title is None)
        if doc["version_iri"] is not None:
            _name(doc["version_iri"])
        if depth and target not in {n.partition("#")[0] for n in (doc["ontology_iri"], doc["version_iri"]) if n}:
            _check((final and "import_note" not in doc) or
                   doc.get("import_note") == ("different-iri" if doc["ontology_iri"] else "no-header"))
        else:
            _check("import_note" not in doc)
        for name in names:
            _name(name)
        _check(names == sorted(set(names)))
        for name in names:
            name = name.partition("#")[0]
            if name in seen:
                continue
            if depth == MAX_DEPTH or len(seen) == MAX_DOCUMENTS:
                _check(final)
                return "limit"
            seen.add(name)
            queue.append((name, depth + 1, target))
    _check(partial or not queue)
    return "pending" if queue else "complete"
