"""Read the declared header from local bytes. No import is opened here."""

import codecs
from encodings.aliases import aliases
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
from .reading import ENCODINGS


class HeaderError(Exception):
    """A fixed refusal code. Parser messages are never public evidence."""

    def __init__(self, code: str, **facts):
        self.code = code
        # What the record of the file says beside the stop: 'encoding', 'xml_declaration', or 'html_tags'.
        self.facts = facts
        super().__init__(code)


_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_BAD = re.compile(r'[\s\x00-\x1f\x7f-\x9f\ud800-\udfff<>"{}|^\x60\\]|%(?![0-9a-fA-F]{2})')
_HIERARCHICAL = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://")
_BASE = "http://www.w3.org/XML/1998/namespace base"
_OWL = str(OWL) + " "
_XHTML = "http://www.w3.org/1999/xhtml "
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
    # By now the bytes are in UTF-8, whatever their declaration names.
    parser = expat.ParserCreate("utf-8", namespace_separator=" ")
    definitions = _guard_entities(parser)
    depth = 0
    rdf = page = False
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
        nonlocal depth, ontology, version, root_base, parts, child_base, rdf, page, prop, annotation, local_iri
        if definitions:
            account(1 + sum(len(value) for value in attrs.values()))
        depth += 1
        # A property outside the header can appear in an axiom example.
        if depth > 1 and not rdf and not local_iri:
            local_iri = any(local._path(attrs[key]) for key in ("IRI", _BASE) if key in attrs)
        if depth == 1:
            if name.startswith(_XHTML):
                page = True
                return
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
        elif rdf or page:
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
    if page:
        raise HeaderError("web-page")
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


# Comments, or nothing. This pattern always fits. With more behind it in one pattern, a file of many comments would
# take it forever to find that the rest does not fit.
_COMMENTS = re.compile(r"(?:\s*<!--.*?-->)*\s*", re.S)
# What can stand before a web page begins. Its first tag then says for certain that it is one.
_BEFORE_PAGE = re.compile(r"(?:\s*<\?xml\s[^<>]*>)?" + _COMMENTS.pattern, re.S)
_PAGE = re.compile(r"<(?:!doctype\s+html|html)(?=[\s>])", re.I)
# Another first tag of HTML is a hint and no more. In Turtle '<main>' is a name, but there nothing closes it.
_TAGS = re.compile(r"""[^<]*<(?:(?:!doctype\s+)?html(?=[\s>])|(?:head|body|title|meta|link|script|style|noscript
    |iframe|base|h[1-6]|p|div|span|center|font|a|b|i|u|strong|em|small|br|hr|img|table|form|ul|ol|dl|pre|blockquote
    |header|footer|main|nav|section|article|aside)(?:[\s/][^<>]*>|>(?=.*</[a-z][a-z0-9]*\s*>)))""", re.I | re.S | re.X)

_CODECS = {codecs.lookup(name).name: name for name in ENCODINGS}
_MARKS = {b"\xff\xfe\0\0": "utf-32-le", b"\0\0\xfe\xff": "utf-32-be",
          b"\xff\xfe": "utf-16-le", b"\xfe\xff": "utf-16-be", b"\xef\xbb\xbf": "utf-8"}
# An XML declaration as XML defines it (XML 1.0, section 2.8). Any other line states nothing, however like it looks.
_DECLARED = re.compile(r"""<\?xml\s+version\s*=\s*(?:"1\.[0-9]+"|'1\.[0-9]+')"""
                       r"""(?:\s+encoding\s*=\s*(["'])([A-Za-z][A-Za-z0-9._-]*)\1)?"""
                       r"""(?:\s+standalone\s*=\s*(?:"(?:yes|no)"|'(?:yes|no)'))?\s*\?>""", re.ASCII)
_LIKE_ONE = re.compile(r"<\?xml\s[^<>]*>", re.I)


def _codec(name):
    """Python's name for an encoding under any of its names, or None."""
    plain = lambda text: re.sub("[^a-z0-9]", "", text.lower())
    names = {plain(alias): module for alias, module in aliases.items()}
    # Each of these is registered under another name too, which begins with 'cs'.
    names |= {start + plain(known): known for known in (*ENCODINGS, "UTF-8", "UTF-16") for start in ("", "cs")}
    try:
        codec = codecs.lookup(names.get(plain(name), name)).name
    except LookupError:
        return None
    # This one only adds the mark.
    return "utf-8" if codec == "utf-8-sig" else codec


def _mark(raw):
    """The encoding that a file states by its byte order mark, if any."""
    return next((codec for lead, codec in _MARKS.items() if raw.startswith(lead)), None)


def _start(raw):
    """How the first signs of a file are written: as its mark says, or as zeros beside them suggest.

    Zeros alone state nothing. A comment in Turtle can hold one. They only tell how to look for a declaration.
    """
    if mark := _mark(raw):
        return mark
    for lead, codec in ((rb"<\0\0\0", "utf-32-le"), (rb"\0\0\0<", "utf-32-be"),
                        (rb"[\t\n\r -~]\0", "utf-16-le"), (rb"\0[\t\n\r -~]", "utf-16-be")):
        if re.match(lead, raw):
            return codec
    return None


def _only_ascii(raw, codec):
    """Whether every byte is ASCII and stands for the same sign with this codec."""
    every = bytes(range(128)) + rb"\u0041"
    try:
        return raw.isascii() and b"\x1b" not in raw and every.decode(codec) == every.decode()
    except (LookupError, UnicodeError):
        return False


def _about_encoding(code, name):
    # No registered name is longer than 40 signs. The record does not repeat a longer one.
    return HeaderError(code, **({"encoding": name} if name and len(name) <= 40 else {}))


def _stated(raw):
    """Give Python's name for the encoding that a file states, and the file's own name for it.

    Its byte order mark comes first, then its XML declaration. Without either it is in UTF-8. Where mark and declaration
    name two encodings, or the bytes contradict them, the file is read in neither (XML 1.0, section 4.3.3).
    """
    mark, start = _mark(raw), _start(raw)
    found = _DECLARED.match(_beginning(raw, start))
    name = found and found[2]
    if not name:
        codec = mark or "utf-8"
        if codec.startswith("utf-32"):
            raise HeaderError("parse-failed")
        return codec, mark and mark.upper()[:6].rstrip("-")
    codec = _codec(name)
    if codec and not (start.startswith(codec) if start else not codec.startswith(("utf-16", "utf-32"))):
        raise _about_encoding("encoding-conflict", name)
    if codec == "utf-16":
        codec = start
    if not codec or codec not in (*_CODECS, "utf-8", "ascii") and not _only_ascii(raw, codec):
        raise _about_encoding("encoding-not-read", name)
    return codec, name


def _no_declaration(text):
    """Why a line that looks like an XML declaration is none by XML's rules, or nothing if it is one."""
    before = _COMMENTS.match(text).end()
    found = _LIKE_ONE.match(text, before)
    if not found or not before and _DECLARED.match(text):
        return None
    return "not-first" if before else "other-form" if re.search(r"\bversion\s*=", found[0]) else "no-version"


def read_header(path: Path, base: str, asked: str | None = None) -> dict:
    """Use the final response address as the fallback base, never the file path."""
    raw = path.read_bytes()
    name = None
    try:
        codec, name = _stated(raw)
        plain = codec == "utf-8" or _only_ascii(raw, codec)
        if not plain:
            # From here on every check sees the same text, in UTF-8.
            try:
                raw = raw.decode(codec).encode()
            except UnicodeDecodeError:
                raise _about_encoding("encoding-conflict", name) from None
        header = _read_header(raw, base, asked)
        if header["syntax"] != "Turtle" and _no_declaration(_beginning(raw, None)):
            # Expat lets a line with another version of XML pass up to its own version 2.8.4, and then no more.
            raise HeaderError("parse-failed")
        if not plain:
            if header["syntax"] == "Turtle":
                # Turtle has no other encoding than UTF-8.
                raise HeaderError("parse-failed")
            header["encoding"] = _CODECS[codec]
        return header
    except HeaderError as error:
        raise _explained(error, raw, name) from None


def _beginning(raw, codec):
    """The text in which a declaration or a tag is looked for. A declaration can be longer than that."""
    text = raw[:65536].decode(codec or "utf-8", "replace").removeprefix("\ufeff")
    if text.startswith("<?xml") and "?>" not in text:
        text = raw.decode(codec or "utf-8", "replace").removeprefix("\ufeff")
    return text


def _page(raw):
    """Whether the text certainly begins a web page. That shows even where its encoding does not fit."""
    text = _beginning(raw, _mark(raw))
    return _PAGE.match(text, _BEFORE_PAGE.match(text).end()) is not None


def _explained(error, raw, name):
    """Say of a file that was not read what else is certain of it."""
    if error.code in ("web-page", "empty-body"):
        return error
    if _page(raw):
        return HeaderError("web-page")
    text = _beginning(raw, _start(raw))
    if error.code == "parse-failed":
        if fault := _no_declaration(text):
            error = HeaderError("xml-declaration", xml_declaration=fault)
        elif _mark(raw) in (None, "utf-8") and re.match(r"\s*(?:[<@#]|prefix\b|base\b)", text, re.I):
            # It begins like XML or Turtle, so it is text. Perhaps its encoding alone is wrong.
            try:
                raw.decode()
            except UnicodeDecodeError:
                error = _about_encoding("encoding-conflict", name)
    if _TAGS.match(text, _BEFORE_PAGE.match(text).end()):
        error = HeaderError(error.code, **error.facts, html_tags=True)
    return error


def _read_header(raw, base, asked):
    lead = raw.removeprefix(b"\xef\xbb\xbf").lstrip()
    if not lead:
        raise HeaderError("empty-body")
    if re.match(rb"(?:<!doctype\s+html|<html)(?:\s|>)", lead, re.I):
        raise HeaderError("web-page")
    if lead.startswith(b"<\0"):
        # No syntax has a zero there. Expat would read the file as UTF-16, which it does not state.
        raise HeaderError("parse-failed")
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
        if lead.startswith(b"<"):
            return _xml(raw, base, asked)
        return _rdf(raw, base, "Turtle", asked)
    except RecursionError:
        raise HeaderError("header-depth") from None
    except (ParserError, SyntaxError, ValueError, SAXException, expat.ExpatError):
        raise HeaderError("parse-failed") from None
