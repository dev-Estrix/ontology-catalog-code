"""Read the declared header from local bytes. No import is opened here."""

import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from xml.parsers import expat
from xml.sax import SAXException

from rdflib import Graph, OWL, RDF, URIRef
from rdflib.exceptions import ParserError
from rdflib.plugins.parsers.notation3 import RDFSink, SinkParser


class HeaderError(Exception):
    """A fixed refusal code. Parser messages are never public evidence."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_BAD = re.compile(r'[\s\x00-\x1f\x7f-\x9f\ud800-\udfff<>"{}|^\x60\\]|%(?![0-9a-fA-F]{2})')
_BASE = "http://www.w3.org/XML/1998/namespace base"
_OWL = str(OWL) + " "


def _iri(value: str) -> str:
    if not _SCHEME.match(value) or _BAD.search(value) or value.count("#") > 1:
        raise HeaderError("invalid-iri")
    try:
        parsed = urlsplit(value)
        if parsed.scheme == "file" or parsed.username is not None:
            raise HeaderError("invalid-iri")
        if parsed.scheme in ("http", "https") and not parsed.hostname:
            raise HeaderError("invalid-iri")
    except ValueError:
        raise HeaderError("invalid-iri") from None
    return str(value)


def _resolve(base: str, value: str) -> str:
    if _SCHEME.match(value):
        return value
    if _BAD.search(value):
        raise HeaderError("invalid-iri")
    # A base's fragment is never inherited, even for an empty reference.
    result = urljoin(base.partition("#")[0], value)
    if value.endswith("#") and not result.endswith("#"):
        result += "#"
    return result


class _TurtleReader(SinkParser):
    """Let the Turtle grammar identify IRI tokens, then resolve relative ones."""

    def uri_ref2(self, source, pos, result):
        start = self.skipSpace(source, pos)
        end = super().uri_ref2(source, pos, result)
        if start >= 0 and end > start and source[start] == "<":
            # RDFLib can append a second fragment to a base ending in '#'.
            # Resolve at the token boundary, never by rewriting the document.
            value = source[start + 1:end - 1]
            if "\\" in value:
                value = re.sub(
                    r"\\(?:u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8})",
                    lambda m: chr(int(m.group()[2:], 16)), value,
                )
            if not _SCHEME.match(value):
                result[-1] = URIRef(_resolve(self._baseURI, value))
        return end


class _HeaderGraph(Graph):
    """Parse the whole RDF document, retaining only header statements."""

    def add(self, triple):
        _, predicate, obj = triple
        if predicate in (OWL.imports, OWL.versionIRI) or (
            predicate == RDF.type and obj == OWL.Ontology
        ):
            super().add(triple)
        return self


def _rdf(raw: bytes, base: str, syntax: str) -> dict:
    graph = _HeaderGraph()
    if syntax == "Turtle":
        try:
            _TurtleReader(RDFSink(graph), baseURI=base, turtle=True).loadBuf(raw)
        except IndexError:
            # RDFLib can read beyond the last token on an unfinished statement.
            raise HeaderError("parse-failed") from None
    else:
        graph.parse(data=raw, publicID=base, format="xml")
    headers = list(graph.subjects(RDF.type, OWL.Ontology))
    if not headers:
        raise HeaderError("missing-header")
    if len(headers) != 1:
        raise HeaderError("multiple-headers")
    root = headers[0]
    if not isinstance(root, URIRef):
        raise HeaderError("unnamed-ontology")

    def targets(predicate, code):
        names = []
        for owner, obj in graph.subject_objects(predicate):
            if owner != root or not isinstance(obj, URIRef):
                raise HeaderError(code)
            names.append(_iri(obj))
        return sorted(names)

    versions = targets(OWL.versionIRI, "invalid-version")
    if len(versions) > 1:
        raise HeaderError("invalid-version")
    return {
        "syntax": syntax,
        "ontology_iri": _iri(root),
        "version_iri": versions[0] if versions else None,
        "imports": targets(OWL.imports, "invalid-import"),
    }


class _OtherSyntax(Exception):
    pass


def _xml(raw: bytes, base: str) -> dict:
    """Recognize XML by its root, and read OWL/XML without the RDF parser."""
    parser = expat.ParserCreate(namespace_separator=" ")
    depth = 0
    parts = None
    imports = set()
    ontology = version = None
    root_base = import_base = base

    def reject_doctype(name, *args):
        if name.lower() == "html":
            raise HeaderError("web-page")
        raise HeaderError("xml-doctype")

    def start(name, attrs):
        nonlocal depth, ontology, version, root_base, parts, import_base
        depth += 1
        if depth == 1:
            if name.split(" ")[-1].lower() == "html":
                raise HeaderError("web-page")
            if " " not in name:
                # A Turtle subject such as <meadow> can look like a start tag.
                raise _OtherSyntax("Turtle")
            if name != _OWL + "Ontology" or any(a.startswith(str(RDF) + " ") for a in attrs):
                raise _OtherSyntax("RDF/XML")
            if "ontologyIRI" not in attrs:
                raise HeaderError("unnamed-ontology")
            root_base = _resolve(base, attrs.get(_BASE, ""))
            ontology = _iri(_resolve(root_base, attrs["ontologyIRI"]))
            if "versionIRI" in attrs:
                version = _iri(_resolve(root_base, attrs["versionIRI"]))
        elif parts is not None:
            raise HeaderError("invalid-import")
        elif depth == 2 and name == _OWL + "Import":
            parts = []
            import_base = _resolve(root_base, attrs.get(_BASE, ""))
        elif depth == 2 and name == _OWL + "Ontology":
            raise HeaderError("multiple-headers")

    def text(value):
        if parts is not None:
            parts.append(value)

    def end(name):
        nonlocal depth, parts
        if depth == 2 and parts is not None:
            value = "".join(parts).strip()
            if not value:
                raise HeaderError("invalid-import")
            imports.add(_iri(_resolve(import_base, value)))
            parts = None
        depth -= 1

    parser.StartDoctypeDeclHandler = reject_doctype
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text
    try:
        parser.Parse(raw, True)
    except LookupError:
        # Expat could not find the declared character encoding.
        raise HeaderError("parse-failed") from None
    except _OtherSyntax as other:
        return _rdf(raw, base, other.args[0])
    except expat.ExpatError:
        if ontology is not None:
            raise HeaderError("parse-failed") from None
        # An angle-bracketed IRI can also be the first token of Turtle.
        return _rdf(raw, base, "Turtle")
    return {
        "syntax": "OWL/XML",
        "ontology_iri": ontology,
        "version_iri": version,
        "imports": sorted(imports),
    }


def _check_context(pairs):
    """Inspect each JSON object, including scoped contexts, without expanding it."""
    for key, value in pairs:
        if key == "@context":
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, str) or (
                    isinstance(item, dict) and isinstance(item.get("@import"), str)
                ):
                    raise HeaderError("remote-context")
    return dict(pairs)


def read_header(path: Path, base: str) -> dict:
    """Use the final response address as the fallback base, never the file path."""
    raw = path.read_bytes()
    lead = raw.removeprefix(b"\xef\xbb\xbf").lstrip()
    if not lead:
        raise HeaderError("empty-body")
    if re.match(rb"(?:<!doctype\s+html|<html)(?:\s|>)", lead, re.I):
        raise HeaderError("web-page")
    if lead.startswith((b"{", b"[")):
        try:
            json.loads(lead, object_pairs_hook=_check_context)
        except (ValueError, RecursionError):
            # A Turtle statement can start with a blank node in brackets.
            if lead.startswith(b"{") or re.match(rb"\[\s*\{", lead):
                raise HeaderError("unsupported-syntax") from None
        else:
            raise HeaderError("unsupported-syntax")
    if lead.startswith(b"@context"):
        raise HeaderError("unsupported-syntax")
    base = _iri(base)
    try:
        if lead.startswith((b"<", b"\xff\xfe", b"\xfe\xff", b"\x00<")):
            return _xml(raw, base)
        return _rdf(raw, base, "Turtle")
    except (ParserError, SyntaxError, ValueError, SAXException, expat.ExpatError):
        raise HeaderError("parse-failed") from None
