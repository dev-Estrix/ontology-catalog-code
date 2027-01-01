"""Read the declared header from local bytes. No import is opened here."""

import json
import re
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlsplit
from xml.parsers import expat
from xml.sax import SAXException

from rdflib import Graph, Literal, OWL, RDF, RDFS, URIRef
from rdflib.exceptions import ParserError
from rdflib.namespace import DC, DCTERMS
from rdflib.parser import create_input_source
from rdflib.plugins.parsers.notation3 import RDFSink, SinkParser
from rdflib.plugins.parsers.rdfxml import BASE, RDFXMLHandler, create_parser

from .disclosure import plain, private_iri
from .fetch import _resolve as resolve_web, shown


class HeaderError(Exception):
    """A fixed refusal code. Parser messages are never public evidence."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_BAD = re.compile(r'[\s\x00-\x1f\x7f-\x9f\ud800-\udfff<>"{}|^\x60\\]|%(?![0-9a-fA-F]{2})')
_HIERARCHICAL = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://")
_BASE = "http://www.w3.org/XML/1998/namespace base"
_OWL = str(OWL) + " "
_TITLES = (DCTERMS.title, DC.title, RDFS.label)
# A reference that is a path on one computer. Joined to a web address, it looks like a public name.
_DRIVE = re.compile(r"(?i)^/*file:|(?:^|/)(?:file|[a-z]):/")
# One that starts at the root or steps out of the file's own folder can lead to the folder of the computer's people.
# In 'home/core.ttl' that is a folder beside the file, and a web site can have one of that name.
_AWAY = re.compile(r"/|(?:[^/]*/)*\.\./")
# Two slashes and a host with a dot begin a web address like any other.
_HOST = re.compile(r"//[^/?#:]+\.[^/?#:]")


def _iri(value: str) -> str:
    if len(shown(value)) > 2000 or len(value) > 8000:
        raise HeaderError("header-limit")
    if not _SCHEME.match(value) or _BAD.search(value) or value.count("#") > 1:
        raise HeaderError("invalid-iri")
    try:
        parsed = urlsplit(value)
        if private_iri(value) or parsed.username is not None:
            raise HeaderError("invalid-iri")
        if parsed.scheme in ("http", "https", "ftp", "ftps") and not parsed.hostname:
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
    if _HIERARCHICAL.match(base):
        return resolve_web(base.partition("#")[0], value)
    if value.startswith("#"):
        # Python's urljoin leaves the base out if its scheme is one such as 'urn:'.
        return base.partition("#")[0] + value
    result = urljoin(base.partition("#")[0], value)
    if value.endswith("#") and not result.endswith("#"):
        result += "#"
    return result


class _Local(set):
    """The names and bases that a file makes of a path on one computer. They matter only if one would be recorded."""

    def __init__(self, site):
        super().__init__()
        self.site = site

    def _path(self, value):
        """Recognize such a path. A web site that has the same folder itself may name it."""
        path = plain(re.split("[?#]", value, maxsplit=1)[0]).lower()
        if _DRIVE.search(path):
            return True
        if _HOST.match(value) or not _AWAY.match(path):
            return False
        # What stands before the folder has to be the site's own too. So '/mnt/c/users/' is not its folder '/users/'.
        path = "/" + re.sub(r"^(?:\.{0,2}/)+", "", path)
        site = plain(urlsplit(self.site).path).lower()
        ends = (path.find(f"/{people}/") + len(people) + 2 for people in ("users", "home") if f"/{people}/" in path)
        return any(path[:end] not in site for end in ends)

    def note(self, value, base, name):
        """Keep a resolved name if its reference is such a path, or the declared base that completes it."""
        if not _SCHEME.match(value) and (str(base) in self or self._path(value)):
            self.add(str(name))
        return name

    def recorded(self, name):
        if str(name) in self:
            raise HeaderError("local-reference")
        return _iri(name)


class _TurtleReader(SinkParser):
    """Let the Turtle grammar identify IRI tokens, then resolve relative ones."""

    def uri_ref2(self, source, pos, result):
        start = self.skipSpace(source, pos)
        end = super().uri_ref2(source, pos, result)
        local = self._store.graph.local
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
                result[-1] = local.note(value, self._baseURI, URIRef(_resolve(self._baseURI, value)))
        elif local and end > start >= 0 and str(self._bindings.get(source[start:end].partition(":")[0])) in local:
            # A short name takes its beginning from such a path.
            local.add(str(result[-1]))
        return end


class _XmlReader(RDFXMLHandler):
    def startElementNS(self, name, qname, attrs):
        if attrs.get(BASE) is not None:
            # RDFLib counts the element before this one as the current one until the next line.
            outer = self.current.base if self.current and self.current.base else self.store.local.site
            base = urldefrag(attrs.get(BASE))[0]
            self.store.local.note(base, outer, urljoin(outer, base))
        super().startElementNS(name, qname, attrs)

    def absolutize(self, uri):
        base, name = self.current.base, super().absolutize(uri)
        if uri.startswith("#") and not _HIERARCHICAL.match(base):
            name = URIRef(_resolve(base, uri))
        return self.store.local.note(uri, base, name)


def _result(syntax, ontology=None, version=None, imports=(), others=(), titles=(), *, local=False):
    # Literal order is immaterial in an RDF graph. Break a same-property tie
    # by text so a change in serialization cannot silently rename a listing.
    choices = [(str(prop), str(value)) for prop, value in titles if str(value).strip()]
    title = source = None
    for prop in _TITLES:
        title = min((v for p, v in choices if p == str(prop)), default=None)
        if title is not None:
            source = str(prop)
            break
    if title and (len(title) > 4096 or re.search(r"[\x00\ud800-\udfff]", title)):
        raise HeaderError("header-limit")
    imports, others = sorted(set(imports)), sorted(others)
    if len(imports) > 1024 or len(others) > 1024 or sum(map(len, imports + others)) > 65536:
        raise HeaderError("header-limit")
    result = {
        "syntax": syntax,
        "ontology_iri": ontology,
        "version_iri": version,
        "imports": imports,
        "other_headers": others,
        "title": title,
        "title_property": source,
    }
    if local:
        result["local_names"] = True
    return result


class _HeaderGraph(Graph):
    """Keep statements needed for selection, plus all facts about tied nodes."""

    def __init__(self, site, tied=()):
        super().__init__()
        self.tied = tied
        self.local = _Local(site)

    def parse(self, *, data, publicID, format):
        # RDFLib's own RDF/XML parser, with the handler that notes bare local paths.
        source = create_input_source(data=data, publicID=publicID, format=format)
        parser, handler = create_parser(source, self), _XmlReader(self)
        handler.setDocumentLocator(source)
        parser.setContentHandler(handler)
        parser.parse(source)
        return self

    def add(self, triple):
        subject, predicate, obj = triple
        if (
            subject in self.tied or predicate in (OWL.imports, OWL.versionIRI)
            or (predicate == RDF.type and obj == OWL.Ontology)
            or (predicate in _TITLES and isinstance(obj, Literal))
        ):
            super().add(triple)
        return self


def _graph(raw, base, syntax, tied=()):
    graph = _HeaderGraph(base, tied)
    try:
        if syntax == "Turtle":
            _TurtleReader(RDFSink(graph), baseURI=base, turtle=True).loadBuf(raw)
        else:
            graph.parse(data=raw, publicID=base, format="xml")
    except Exception as error:
        # RDFLib can raise these on malformed input, including a bare Exception
        # on an out-of-range escape. A reader bug can raise the same exceptions.
        if type(error) is Exception or isinstance(error, (IndexError, AssertionError, AttributeError, TypeError)):
            raise HeaderError("header-reader-stop") from None
        raise
    return graph


def _match_name(iri):
    return iri[:-1] if iri.endswith(("#", "/")) else iri


def _rdf(raw: bytes, base: str, syntax: str, asked: str | None) -> dict:
    graph = _graph(raw, base, syntax)
    headers = set(graph.subjects(RDF.type, OWL.Ontology))
    # The axiom reader can choose another header, and it reports the imports of each. So every such name is checked,
    # also in a file without a header. A version must not bring a query into the record.
    for predicate in (OWL.versionIRI, OWL.imports):
        for owner, obj in graph.subject_objects(predicate):
            for node in (owner, obj):
                if isinstance(node, URIRef):
                    graph.local.recorded(node)
            if predicate == OWL.versionIRI and str(obj) != shown(str(obj)):
                raise HeaderError("identity-query")
    if not headers:
        return _result(syntax, local=graph.local)
    if any(not isinstance(h, URIRef) for h in headers):
        raise HeaderError("unnamed-ontology")

    names = {h: graph.local.recorded(h) for h in headers}
    imported = set(graph.objects(None, OWL.imports))
    candidates = headers - imported if len(headers) > 1 else headers
    if not candidates:
        return _result(syntax, others=names.values(), local=graph.local)

    addresses = {base, asked or base}
    short = {_match_name(a) for a in addresses}

    def rank(node):
        name = names[node]
        return (name in addresses, _match_name(name) in short,
                (node, OWL.versionIRI, None) in graph)

    best = max(map(rank, candidates))
    tied = {node for node in candidates if rank(node) == best}
    if len(tied) > 1:
        # Re-read only on a tie. Identical statements count once.
        graph = _graph(raw, base, syntax, tied)
    root = min(tied, key=lambda n: (-sum(1 for _ in graph.predicate_objects(n)), names[n]))

    def targets(predicate, code):
        names = []
        for owner, obj in graph.subject_objects(predicate):
            if owner not in headers:
                raise HeaderError(code)
            if owner != root:
                continue
            if not isinstance(obj, URIRef):
                raise HeaderError(code)
            names.append(str(obj))
        return sorted(names)

    versions = targets(OWL.versionIRI, "invalid-version")
    if len(versions) > 1:
        raise HeaderError("invalid-version")
    return _result(
        syntax, names[root], versions[0] if versions else None,
        targets(OWL.imports, "invalid-import"),
        (names[h] for h in headers if h != root),
        ((p, v) for p, v in graph.predicate_objects(root)
         if p in _TITLES and isinstance(v, Literal)),
        local=graph.local,
    )


class _OtherSyntax(Exception):
    pass


def _guard_entities(parser):
    """Accept bounded text entities and reject external declarations before use."""
    definitions = {}

    def external(*args):
        raise HeaderError("xml-doctype")

    def doctype(name, system, public, internal):
        if name.lower() == "html":
            raise HeaderError("web-page")
        if system is not None or public is not None:
            external()

    def entity(name, parameter, value, base, system, public, notation):
        if system is not None or public is not None or value is None:
            external()
        if parameter:
            # Parameter entities can introduce further declarations.
            raise HeaderError("xml-entity-limit")
        definitions[name] = value

    def bounds():
        # Limit even unused replacement graphs before Expat expands them.
        # Count references as well as text to bound repeated empty strings.
        costs = {}

        def cost(name, depth=0):
            if depth > 16:
                raise HeaderError("xml-entity-limit")
            if name not in costs:
                value = definitions.get(name, "")
                total = len(value) + 1
                height = 0
                if total > 65536:
                    raise HeaderError("xml-entity-limit")
                for match in re.finditer(r"&([^;&]+);", value):
                    size, levels = cost(match.group(1), depth + 1)
                    total += size
                    height = max(height, levels + 1)
                    if total > 65536 or height > 16:
                        raise HeaderError("xml-entity-limit")
                costs[name] = total, height
            return costs[name]

        for name in definitions:
            cost(name)

    parser.StartDoctypeDeclHandler = doctype
    parser.EntityDeclHandler = entity
    parser.EndDoctypeDeclHandler = bounds
    parser.ExternalEntityRefHandler = external
    parser.UnparsedEntityDeclHandler = external
    parser.NotationDeclHandler = external
    if hasattr(parser, "SetBillionLaughsAttackProtectionMaximumAmplification"):
        parser.SetBillionLaughsAttackProtectionActivationThreshold(1 << 20)
        parser.SetBillionLaughsAttackProtectionMaximumAmplification(8.0)
    return definitions


def _xml(raw: bytes, base: str, asked: str | None) -> dict:
    """Recognize XML by its root, and read OWL/XML without the RDF parser."""
    parser = expat.ParserCreate(namespace_separator=" ")
    definitions = _guard_entities(parser)
    depth = 0
    rdf = False
    parts = None
    imports = set()
    prefixes = {"rdfs:": str(RDFS)}
    titles = []
    annotation = False
    prop = ontology = version = None
    root_base = child_base = base
    local = _Local(base)
    local_iri = False
    # Some Python builds have no setter for the parser's amplification limit.
    output_left = max(1 << 20, 8 * len(raw))

    def account(length):
        nonlocal output_left
        output_left -= length
        if output_left < 0:
            raise HeaderError("xml-entity-limit")

    def based(outer, attrs):
        value = attrs.get(_BASE, "")
        return local.note(value, outer, _resolve(outer, value))

    def named(inside, value):
        return local.recorded(local.note(value, inside, _resolve(inside, value)))

    def start(name, attrs):
        nonlocal depth, ontology, version, root_base, parts, child_base, rdf, prop, annotation, local_iri
        if definitions:
            account(1 + sum(len(value) for value in attrs.values()))
        depth += 1
        # A property outside the header can appear in an axiom example.
        if depth > 1 and not rdf and not local_iri:
            local_iri = any(local._path(attrs[key]) for key in ("IRI", _BASE) if key in attrs)
        if depth == 1:
            if name.split(" ")[-1].lower() == "html":
                raise HeaderError("web-page")
            if " " not in name:
                # A Turtle subject such as <meadow> can look like a start tag.
                raise _OtherSyntax("Turtle")
            if name != _OWL + "Ontology" or any(a.startswith(str(RDF) + " ") for a in attrs):
                if not definitions:
                    raise _OtherSyntax("RDF/XML")
                # Check the entire expansion under the same limits as OWL/XML
                # before handing any RDF document with entities to RDFLib.
                rdf = True
                return
            if "ontologyIRI" not in attrs:
                raise HeaderError("unnamed-ontology")
            root_base = based(base, attrs)
            ontology = named(root_base, attrs["ontologyIRI"])
            if "versionIRI" in attrs:
                version = named(root_base, attrs["versionIRI"])
        elif rdf:
            return
        elif depth == 2:
            child_base = based(root_base, attrs)
            annotation = name == _OWL + "Annotation"
            prop = None
            if name == _OWL + "Import":
                parts = []
            elif name == _OWL + "Prefix" and "name" in attrs and "IRI" in attrs:
                prefixes[attrs["name"]] = _resolve(child_base, attrs["IRI"])
            elif name == _OWL + "Ontology":
                raise HeaderError("multiple-headers")
        elif depth == 3 and annotation:
            if name == _OWL + "AnnotationProperty":
                if "IRI" in attrs:
                    prop = _resolve(_resolve(child_base, attrs.get(_BASE, "")), attrs["IRI"])
                elif "abbreviatedIRI" in attrs:
                    prefix, colon, suffix = attrs["abbreviatedIRI"].partition(":")
                    prop = prefixes.get(prefix + colon, "") + suffix
            elif name == _OWL + "Literal" and prop in map(str, _TITLES):
                parts = []
        elif parts is not None:
            raise HeaderError("invalid-import" if not annotation else "parse-failed")

    def text(value):
        if definitions:
            account(len(value))
        if parts is not None:
            parts.append(value)

    def end(name):
        nonlocal depth, parts
        if parts is not None:
            value = "".join(parts)
            if depth == 2:
                if not value.strip():
                    raise HeaderError("invalid-import")
                imports.add(named(child_base, value.strip()))
            elif depth == 3:
                titles.append((prop, value))
            parts = None
        depth -= 1

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text
    try:
        parser.Parse(raw, True)
    except LookupError:
        # Expat could not find the declared character encoding.
        raise HeaderError("parse-failed") from None
    except _OtherSyntax as other:
        return _rdf(raw, base, other.args[0], asked)
    except expat.ExpatError as error:
        if error.code in (
            expat.errors.codes[expat.errors.XML_ERROR_AMPLIFICATION_LIMIT_BREACH],
            expat.errors.codes[expat.errors.XML_ERROR_RECURSIVE_ENTITY_REF],
        ):
            raise HeaderError("xml-entity-limit") from None
        if ontology is not None or rdf or definitions or raw.lstrip(b"\xef\xbb\xbf \t\r\n")[:2] in (b"<?", b"<!"):
            # Turtle never begins with '<?' or '<!'. An XML declaration behind an empty line ends here too.
            raise HeaderError("parse-failed") from None
        # An angle-bracketed IRI can also be the first token of Turtle.
        return _rdf(raw, base, "Turtle", asked)
    if rdf:
        return _rdf(raw, base, "RDF/XML", asked)
    return _result("OWL/XML", ontology, version, imports, titles=titles, local=local or local_iri)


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


# What can stand before the first tag of a web page, and the tags that can come first. Many pages leave some out.
_BEFORE_PAGE = re.compile(rb"(?:\s*<\?xml[^>]*>)?(?:\s*<!--.*?-->)*\s*", re.S)
_PAGE = re.compile(rb"<(?:!doctype\s+html|html|head|body|title|meta|link|script|style)(?=[\s/>])", re.I)


def read_header(path: Path, base: str, asked: str | None = None) -> dict:
    """Use the final response address as the fallback base, never the file path."""
    raw = path.read_bytes()
    try:
        return _read_header(raw, base, asked)
    except HeaderError as error:
        # Turtle can begin with a name such as '<title>'. So look for a web page only where the reading failed.
        start = raw.removeprefix(b"\xef\xbb\xbf")[:65536]
        if (error.code in ("parse-failed", "invalid-iri", "header-reader-stop")
                and _PAGE.match(start, _BEFORE_PAGE.match(start).end())):
            raise HeaderError("web-page") from None
        raise


def _read_header(raw, base, asked):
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
    first = re.sub(rb"^(?:#[^\r\n]*(?:\r?\n|\r)\s*)+", b"", lead)
    if re.match(rb"(?:Prefix\s*\(|Ontology\s*\(|Prefix:|Ontology:|format-version:|\[Term\])", first):
        raise HeaderError("unsupported-syntax")
    if lead.startswith(b"@context"):
        raise HeaderError("unsupported-syntax")
    base = _iri(base)
    try:
        if lead.startswith((b"<", b"\xff\xfe", b"\xfe\xff", b"\x00<")):
            return _xml(raw, base, asked)
        return _rdf(raw, base, "Turtle", asked)
    except RecursionError:
        raise HeaderError("header-depth") from None
    except (ParserError, SyntaxError, ValueError, SAXException, expat.ExpatError):
        raise HeaderError("parse-failed") from None
