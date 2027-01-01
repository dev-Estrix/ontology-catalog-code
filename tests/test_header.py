"""Ontology header checks against invented local documents."""

import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import TCPServer
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog.header import HeaderError, read_header


OWL = "http://www.w3.org/2002/07/owl#"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
TITLE = "http://purl.org/dc/terms/title"
DC_TITLE = "http://purl.org/dc/elements/1.1/title"
BASE = "https://example.org/releases/leaf"
PREFIX = f"@prefix o: <{OWL}> .\n"


@contextmanager
def counting_server():
    contacts = []

    class Handler(BaseHTTPRequestHandler):
        def handle(self):
            contacts.append(True)
            super().handle()

        def do_GET(self):
            self.send_response_only(204)
            self.end_headers()

    with TCPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}/other", contacts
        finally:
            server.shutdown()
            thread.join()


class HeaderTests(TestCase):
    def read(self, body, asked=None):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "body"
            path.write_bytes(body if isinstance(body, bytes) else body.encode())
            return read_header(path, BASE, asked=asked)

    def stop(self, body, code):
        with self.assertRaises(HeaderError) as result:
            self.read(body)
        self.assertEqual(result.exception.code, code)
        self.assertEqual(str(result.exception), code)

    def test_equivalent_documents(self):
        documents = {
            "Turtle": PREFIX + """
                <> a o:Ontology ;
                   o:versionIRI <leaf/v2> ;
                   o:imports <z>, <../a>, <z> .
                # <> o:imports <ignore> .
            """,
            "RDF/XML": f"""
                <r:RDF xmlns:r="{RDF}" xmlns:x="{OWL}">
                  <r:Description r:about="">
                    <r:type r:resource="{OWL}Ontology"/>
                    <x:versionIRI r:resource="leaf/v2"/>
                    <x:imports r:resource="z"/>
                    <x:imports r:resource="../a"/>
                  </r:Description>
                </r:RDF>""",
            "OWL/XML": f"""
                <Ontology xmlns="{OWL}" ontologyIRI="{BASE}" versionIRI="leaf/v2">
                  <Import>z</Import><Import>../a</Import>
                  <Declaration><Class IRI="#Leaf"/></Declaration>
                </Ontology>""",
        }
        for syntax, body in documents.items():
            with self.subTest(syntax=syntax):
                self.assertEqual(self.read(body), {
                    "syntax": syntax,
                    "ontology_iri": BASE,
                    "version_iri": BASE + "/v2",
                    "imports": ["https://example.org/a", "https://example.org/releases/z"],
                    "other_headers": [],
                    "title": None,
                    "title_property": None,
                })

    def test_turtle_resolves_against_declared_base(self):
        doc = PREFIX + f"@base <{BASE}#> . <> a o:Ontology ; o:versionIRI <#v1> ."
        result = self.read(doc)
        self.assertEqual(result["ontology_iri"], BASE)
        self.assertEqual(result["version_iri"], BASE + "#v1")

    def test_turtle_variable_first_token(self):
        self.stop(f"[] a <{OWL}Ontology> .", "unnamed-ontology")
        for text, expected in [
            ("<>", BASE),
            ("<leaf>", BASE),
            ("<#leaf>", BASE + "#leaf"),
            ("<https://example.org/>", "https://example.org/"),
            ("<urn:leaf>", "urn:leaf"),
        ]:
            with self.subTest(text=text):
                result = self.read(f"{text} a <{OWL}Ontology> .")
                self.assertEqual(result["ontology_iri"], expected)
                self.assertIsNone(result["version_iri"])
                self.assertEqual(result["imports"], [])

    def test_rdfxml_abbreviated_root(self):
        doc = (f'<o:Ontology xmlns:o="{OWL}" xmlns:r="{RDF}" '
               'xml:base="https://example.org/tree/" r:about="leaf">'
               '<o:imports r:resource="roots"/></o:Ontology>')
        result = self.read(doc)
        self.assertEqual(result["syntax"], "RDF/XML")
        self.assertEqual(result["ontology_iri"], "https://example.org/tree/leaf")
        self.assertEqual(result["imports"], ["https://example.org/tree/roots"])

    def test_owlxml_uses_nested_xml_base_without_rdf_parser(self):
        doc = (f'<o:Ontology xmlns:o="{OWL}" ontologyIRI="leaf" xml:base="../tree/">'
               '<o:Import xml:base="roots/">nut</o:Import></o:Ontology>')
        with patch("ontology_catalog.header._rdf", side_effect=AssertionError):
            result = self.read(doc.encode("utf-16"))
        self.assertEqual(result["ontology_iri"], "https://example.org/tree/leaf")
        self.assertEqual(result["imports"], ["https://example.org/tree/roots/nut"])
        self.assertIsNone(result["version_iri"])

    def test_xml_is_read_in_the_encoding_that_it_states(self):
        """By its byte order mark, then by its XML declaration, and otherwise in UTF-8."""
        name = "https://example.org/Bäume"
        for stated, mark, codec in (
            (None, b"", "utf-8"), (None, b"\xef\xbb\xbf", "utf-8"), ("UTF-8", b"\xef\xbb\xbf", "utf-8"),
            ("utf8", b"", "utf-8"), (None, b"\xff\xfe", "utf-16-le"), (None, b"\xfe\xff", "utf-16-be"),
            ("UTF-16", b"\xff\xfe", "utf-16-le"), ("UTF-16", b"", "utf-16-be"), ("UTF-16LE", b"\xff\xfe", "utf-16-le"),
            ("ISO-8859-1", b"", "latin-1"), ("latin1", b"", "latin-1"), ("windows-1252", b"", "cp1252"),
            ("ISO-8859-1", b"", "utf-8"),
        ):
            declaration = f'<?xml version="1.0" encoding="{stated}"?>' if stated else ""
            for body in (f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}"><o:Ontology r:about="{name}"/></r:RDF>',
                         f'<Ontology xmlns="{OWL}" ontologyIRI="{name}"/>'):
                with self.subTest(stated=stated, mark=mark, codec=codec, body=body[:8]):
                    header = self.read(mark + (declaration + body).encode(codec))
                    latin = stated in ("ISO-8859-1", "latin1")
                    garbled = name.encode().decode("latin-1")
                    self.assertEqual(header["ontology_iri"], garbled if latin and codec == "utf-8" else name)
                    self.assertEqual(header.get("encoding"), {
                        "utf-16-le": "UTF-16LE", "utf-16-be": "UTF-16BE", "cp1252": "windows-1252",
                        "latin-1": "ISO-8859-1"}.get(codec, "ISO-8859-1" if latin else None))

    def fails(self, raw, code, **facts):
        """The stop, and what the record says of the file beside it."""
        with self.assertRaises(HeaderError) as result:
            self.read(raw)
        self.assertEqual((result.exception.code, result.exception.facts), (code, facts))

    def test_file_that_is_not_in_the_encoding_it_states(self):
        body = f'<Ontology xmlns="{OWL}" ontologyIRI="https://example.org/Bäume"/>'
        named = lambda name: f'<?xml version="1.0" encoding="{name}"?>' + body
        lone = named("UTF-16").replace("ä", "\ud800").encode("utf-16-le", "surrogatepass")
        for raw, name in (
            (b"\xef\xbb\xbf" + named("ISO-8859-1").encode(), "ISO-8859-1"),
            (b"\xef\xbb\xbf" + named("US-ASCII").encode(), "US-ASCII"),
            (b"\xef\xbb\xbf" + named("GBK").encode(), "GBK"),
            (b"\xef\xbb\xbf" + named("Shift_JIS").replace("ä", "a").encode(), "Shift_JIS"),
            (b"\xff\xfe" + named("Shift_JIS").encode("utf-16-le"), "Shift_JIS"),
            (b"\xff\xfe" + named("UTF-8").encode("utf-16-le"), "UTF-8"),
            (b"\xff\xfe" + named("UTF-16BE").encode("utf-16-le"), "UTF-16BE"),
            (named("UTF-16").encode(), "UTF-16"),
            (named("ISO-8859-1").encode("utf-16-le"), "ISO-8859-1"), (named("UTF-8").encode("latin-1"), "UTF-8"),
            (b"\xff\xfe" + lone, "UTF-16"), (b"\xff\xfe" + body.encode("utf-16-le") + b"\n", "UTF-16"),
            (named("windows-1252").encode("latin-1").replace(b"\xe4", b"\x81"), "windows-1252"),
            (b"\xef\xbb\xbf" + body.encode("latin-1"), "UTF-8"),
        ):
            with self.subTest(raw=raw[:60]):
                self.fails(raw, "encoding-conflict", encoding=name)
        for raw in (body.encode("utf-16-le"), body.encode("utf-16-be"), body.encode("latin-1"),
                    ("\n" + body).encode("utf-16-le"), (" " + body).encode("utf-16-be"),
                    (PREFIX + "<> a o:Ontology . # für").encode("utf-16-le"),
                    (PREFIX + '<> a o:Ontology ; <#note> "Bäume </b>" .').encode("latin-1"),
                    "<https://example.org/a> <https://example.org/b> 'ä' .".encode("latin-1"),
                    "<x><y>für</y></x>".encode("latin-1"), "<!-- für --><x/>".encode("latin-1")):
            with self.subTest(raw=raw[:60]):
                self.fails(raw, "encoding-conflict")
        # A mark states an encoding that Turtle does not have, and the file is in it. So the general stop is the true
        # one, as it is for what is no text at all.
        for raw in ((PREFIX + "<> a o:Ontology .").encode("utf-16"), (PREFIX + "<> a o:Ontology .").encode("utf-32"),
                    "\ufeff<x/>".encode("utf-32-be"), b"PK\x03\x04\x14\0\xe4", b"\x1f\x8b\x08\0\xff"):
            with self.subTest(raw=raw[:60]):
                self.fails(raw, "parse-failed")

    def test_zeros_without_a_mark_state_no_encoding(self):
        """UTF-8 has that sign as well, and a comment in Turtle can hold it."""
        turtle = f"<https://example.org/a> a <{OWL}Ontology> ."
        for start in (b"#\0\n", b"#\0 note\n", b"# \0\n", b"\xef\xbb\xbf#\0\n"):
            with self.subTest(start=start):
                self.assertEqual(self.read(start + turtle.encode())["ontology_iri"], "https://example.org/a")
        xml = f'<Ontology xmlns="{OWL}" ontologyIRI="https://example.org/a"/>'
        for raw in (xml.encode("utf-16-le"), xml.encode("utf-16-be"), turtle.encode("utf-16-le"),
                    ('<?xml version="1.0"?>' + xml).encode("utf-16-le"), xml.encode("utf-32-le"), b"\0asm\1\0\0\0"):
            with self.subTest(raw=raw[:60]):
                # Each byte is UTF-8. So no one can say that the encoding is at fault.
                self.fails(raw, "parse-failed")
        # They still tell how to look for a declaration.
        raw = ('<?xml version="1.0" encoding="UTF-16"?>' + xml).encode("utf-16-le")
        self.assertEqual(self.read(raw)["encoding"], "UTF-16LE")

    def test_xml_declaration_is_read_to_its_end(self):
        body = f'<Ontology xmlns="{OWL}" ontologyIRI="https://example.org/Bäume"/>'
        wide = '<?xml version="1.0"' + " " * 70000
        for name, codec in (("ISO-8859-1", "latin-1"), ("UTF-16", "utf-16-le"), ("UTF-16", "utf-16")):
            with self.subTest(codec=codec):
                header = self.read((f'{wide}encoding="{name}"?>' + body).encode(codec))
                self.assertEqual(header["ontology_iri"], "https://example.org/Bäume")
        self.fails(wide + body, "parse-failed")

    def test_mark_and_declaration_agree_under_any_name_of_one_encoding(self):
        name = "https://example.org/Bäume"
        for mark, codec, stated in (
            (b"\xef\xbb\xbf", "utf-8", ("UTF-8", "utf8", "utf-8-sig", "csUTF8", "UTF_8", "u8")),
            (b"\xff\xfe", "utf-16-le", ("UTF-16", "utf16", "csUTF16", "UTF-16LE", "csUTF16LE")),
            (b"\xfe\xff", "utf-16-be", ("UTF-16", "UTF-16BE", "csUTF16BE")),
            (b"", "latin-1", ("ISO-8859-1", "latin1", "csISOLatin1", "l1", "IBM819", "ISO_8859-1")),
            (b"", "cp1252", ("windows-1252", "cp1252", "cswindows1252")), (b"", "koi8-r", ("KOI8-R", "csKOI8R")),
        ):
            for other in stated:
                with self.subTest(codec=codec, stated=other):
                    text = f'<?xml version="1.0" encoding="{other}"?><Ontology xmlns="{OWL}" ontologyIRI="{{}}"/>'
                    letter = name if codec != "koi8-r" else name.replace("ä", "ж")
                    self.assertEqual(self.read(mark + text.format(letter).encode(codec))["ontology_iri"], letter)

    def test_line_that_looks_like_an_xml_declaration_and_is_none(self):
        body = f'<Ontology xmlns="{OWL}" ontologyIRI="https://example.org/Bäume"/>'
        sound = '<?xml version="1.0" encoding="ISO-8859-1"?>'
        for text, why in (
            ("\n" + sound, "not-first"), (" " + sound, "not-first"), ("<!-- für -->" + sound, "not-first"),
            (sound.replace(' version="1.0"', ""), "no-version"), ("<?xml ?>", "no-version"),
            ('<?xml encoding="ISO-8859-1" version="1.0"?>', "other-form"),
            ('<?xml version="1.0" standalone="yes" encoding="ISO-8859-1"?>', "other-form"),
            (sound.replace("ISO-8859-1", "8859-1"), "other-form"), (sound.replace("?>", ">"), "other-form"),
            (sound.replace("ISO-8859-1", "ISO_8859-1:1987"), "other-form"),
            (sound.replace("ISO-8859-1", "ISO 8859-1"), "other-form"), (sound.replace("ISO-8859-1", ""), "other-form"),
            # XML counts none of these as a declaration. So no encoding is stated, and none is told.
            ('<?XML version="1.0" encoding="UTF-16"?>', "other-form"),
            ('<?xml VERSION="1.0" ENCODING="GBK"?>', "no-version"),
            ('<?xml version="1,0" encoding="UTF-16"?>', "other-form"),
            ('<?xml version="1.0" encoding="GBK" standalone="Yes"?>', "other-form"),
        ):
            for codec in ("latin-1", "utf-8", "utf-8-sig", "utf-16", "utf-16-le"):
                with self.subTest(text=text, codec=codec):
                    self.fails((text + body).encode(codec), "xml-declaration", xml_declaration=why)
        # XML has no other version than 1 and a number behind it. Some versions of Expat let these pass, and some do not.
        for line in ('<?xml version="2.0"?>', '<?xml version="" encoding="ISO-8859-1"?>', "<?xml version='1.'?>"):
            for document in (body, f'<r:RDF xmlns:r="{RDF}"/>'):
                with self.subTest(line=line, document=document[:6]):
                    self.fails(line + document, "xml-declaration", xml_declaration="other-form")
        self.assertEqual(self.read('<?xml version="1.1"?>' + body)["ontology_iri"], "https://example.org/Bäume")
        # A sound declaration is not to blame for a mistake further on.
        self.fails(sound + '<x:x xmlns:x="urn:example:x">', "parse-failed")

    def test_encoding_that_the_two_readers_do_not_read_alike(self):
        body = f'<Ontology xmlns="{OWL}" ontologyIRI="https://example.org/木"/>'
        for name, codec in (("Shift_JIS", "shift_jis"), ("EUC-JP", "euc_jp"), ("GB18030", "gb18030"), ("Big5", "big5"),
                            ("ISO-2022-JP", "iso2022_jp"), ("UTF-7", "utf-7"), ("UTF-32", "utf-32"),
                            ("UTF-32", "utf-32-le"), ("UTF-32", "utf-32-be"), ("ISO-10646-UCS-2", "utf-16"),
                            ("x-mine", "utf-8"), ("hex", "utf-8")):
            text = f'<?xml version="1.0" encoding="{name}"?>{body}'
            with self.subTest(name=name):
                self.fails(text.encode(codec), "encoding-not-read", encoding=name)
                if name in ("Shift_JIS", "EUC-JP", "GB18030", "Big5"):
                    # Where every letter is ASCII, it makes no difference.
                    header = self.read(text.replace("木", "tree").encode(codec))
                    self.assertEqual(header["ontology_iri"], "https://example.org/tree")
                    self.assertNotIn("encoding", header)
        for name, raw in (
            ("UTF-32", '\ufeff<?xml version="1.0" encoding="UTF-32"?><x/>'.encode("utf-32-be")),
            # No one can say that this name and the mark mean two encodings.
            ("x-mine", b'\xef\xbb\xbf<?xml version="1.0" encoding="x-mine"?><x/>'),
            ("ISO-10646-UCS-2", b'<?xml version="1.0" encoding="ISO-10646-UCS-2"?><x/>'),
            ("IBM037", b'<?xml version="1.0" encoding="IBM037"?><x/>'),
            ("hex", b'<?xml version="1.0" encoding="hex"?><x/>'),
            ("csUTF", b'<?xml version="1.0" encoding="csUTF"?><x/>'),
            ("unicode_escape", b'<?xml version="1.0" encoding="unicode_escape"?><x/>'),
        ):
            with self.subTest(raw=raw[:12]):
                self.fails(raw, "encoding-not-read", encoding=name)
        # Python could read this one alone. Java has its own table for it, and nobody has compared the two.
        text = f'<?xml version="1.0" encoding="macintosh"?>{body}'
        self.fails(text.replace("木", "Bäume").encode("mac-roman"), "encoding-not-read", encoding="macintosh")
        # No registered name is so long, and the record does not repeat it.
        self.fails(f'<?xml version="1.0" encoding="{"n" * 41}"?>{body}', "encoding-not-read")

    def test_web_page_is_called_one_only_where_that_is_certain(self):
        page = "<!doctype html>\n<title>Nicht gefunden</title><p>Für immer<br>"
        for text in (page, page.replace("<!doctype html>", "<HTML lang='de'>"), "\n \xa0" + page, "<!-- x -->\n" + page,
                     '<?xml version="1.0"?>\n<!-- x -->\n'
                     + page.replace("<!doctype html>", '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Strict//EN">'),
                     '<div xmlns="http://www.w3.org/1999/xhtml"><p>Nicht gefunden</p></div>',
                     '<x:p xmlns:x="http://www.w3.org/1999/xhtml">gone</x:p>'):
            for codec in ("utf-8", "utf-8-sig", "utf-16"):
                with self.subTest(text=text[:40], codec=codec):
                    self.fails(text.encode(codec), "web-page")
        for raw in (page.encode("latin-1"), ('<?xml version="1.0" encoding="UTF-16"?>' + page).encode(),
                    b"\xef\xbb\xbf" + ('<?xml version="1.0" encoding="x-mine"?>' + page).encode()):
            self.fails(raw, "web-page")
        for codec in ("utf-8-sig", "utf-16"):
            self.fails(" \n ".encode(codec), "empty-body")
        for raw in ("<html><p>gone</p></html>", "<!-- x --><HTML>gone",
                    '<html xmlns="http://www.w3.org/TR/REC-html40"/>',
                    '<?xml version="1.0"?><html xmlns="http://www.w3.org/TR/REC-html40"><p>gone<br></html>'):
            self.fails(raw, "web-page")
        # An instruction can quote such a tag. The file begins with its root all the same.
        name = "https://example.org/a"
        for line in ('<?xml-stylesheet href="a.xsl" title="tree -> <html>"?>', "<?xml-note a > <!DOCTYPE html > ?>"):
            for body in (f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}"><o:Ontology r:about="{name}"/></r:RDF>',
                         f'<Ontology xmlns="{OWL}" ontologyIRI="{name}"></Ontology>'):
                with self.subTest(line=line, body=body[:8]):
                    self.assertEqual(self.read(line + body)["ontology_iri"], name)
                    self.fails(line + body[:-4], "parse-failed")
        # Another vocabulary can have such a name, and a name of Turtle can begin with these letters.
        for raw in ('<x:html xmlns:x="urn:example:x"/>', '<?xml version="1.0"?><html xmlns="urn:example:x"/>'):
            self.assertIsNone(self.read(raw)["ontology_iri"])
        self.assertEqual(self.read(f"<html/tree> a <{OWL}Ontology> .")["ontology_iri"],
                         "https://example.org/releases/html/tree")
        self.fails(f"<html/tree> a <{OWL}Ontology> . <a", "parse-failed")

    def test_tags_of_html_are_told_beside_the_stop(self):
        """The file stays a file, since nobody can be sure. A curator sees what was found."""
        page = "<!doctype html>\n<title>Nicht gefunden</title><p>Für immer<br>"
        for raw, code, facts in (
            ("<h1>Not found</h1>", "parse-failed", {}), ("<p>gone</p>", "parse-failed", {}),
            ("<div class='x'>Not found</div>", "invalid-iri", {}),
            ("<head><title>x</title></head>", "parse-failed", {}),
            ("Warning: x in index.php on line 3\n" + page, "parse-failed", {}),
            ("<br />\n<b>Warning</b>: x<br />\n" + page, "invalid-iri", {}),
            ('<div xmlns="http://www.w3.org/1999/xhtml"><p>a<br></div>', "invalid-iri", {}),
            # Without a mark the bytes of UTF-16 do not say for certain what they are.
            (page.encode("utf-16-le"), "encoding-conflict", {}),
            (("\n" + page).encode("utf-16-be"), "encoding-conflict", {}),
            ("<h1>Not found</h1>".encode("utf-16-le"), "parse-failed", {}),
            ('<?xml version="1.0" encoding="UTF-16"?><p>gone</p>', "encoding-conflict", {"encoding": "UTF-16"}),
            ('<?xml version="1.0" encoding="x-mine"?><p>für</p>', "encoding-not-read", {"encoding": "x-mine"}),
            # An ontology can quote a tag as well.
            (f"# From the <html> version\n{PREFIX}<> a o:Ontology ; o:imports <file:///c/leaf> .", "invalid-iri", {}),
        ):
            with self.subTest(raw=raw[:50]):
                self.fails(raw, code, html_tags=True, **facts)
        for raw, code in (
            ("404 page not found", "parse-failed"), ("<x><y>Oak</y></x>", "parse-failed"),
            # In Turtle these are names. Nothing closes them.
            (f"<main> a <{OWL}Ontology> ; <note> 'x", "header-reader-stop"),
            (f"<title> a <{OWL}Ontology> . <a", "parse-failed"),
            (PREFIX + '<> a o:Ontology ; <#note> "<p>x</p>" ; .\n<> o:imports', "header-reader-stop"),
            # To look behind many comments must not take longer than to read them.
            ("<!-- x -->\n" * 5000 + f'<r:RDF xmlns:r="{RDF}"><broken', "parse-failed"),
        ):
            with self.subTest(raw=raw[:50]):
                self.fails(raw, code)
        self.fails("<!-- x -->\n" * 5000 + page, "web-page")
        self.fails("<!-- x -->\n" * 7000 + page, "parse-failed")

    def test_untrusted_body(self):
        for body, reason in [
            (b"", "empty-body"),
            (b" \n ", "empty-body"),
            ("<!doctype html><html>wait</html>", "web-page"),
            ('<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"/>', "web-page"),
            ('{"@context":"https://example.org/ignore"}', "remote-context"),
            ('{"@context":{"leaf":"https://example.org/leaf"}}', "unsupported-syntax"),
            (b"\xff", "parse-failed"),
            ("<broken></broken>", "header-reader-stop"),
            ('<?xml version="1.0" encoding="unknown"?><x/>', "encoding-not-read"),
            (f'<Ontology xmlns="{OWL}" ontologyIRI="leaf">', "parse-failed"),
            (PREFIX + "<> a o:Ontology .\n<> o:imports", "header-reader-stop"),
        ]:
            with self.subTest(reason=reason):
                self.stop(body, reason)

    def test_remote_context_never_contacted(self):
        with counting_server() as (address, contacts):
            for doc in [
                {"@context": address},
                [{"@graph": [{"@context": [None, address]}]}],
                {"@context": {"leaf": {"@context": {"@import": address}}}},
            ]:
                self.stop(json.dumps(doc), "remote-context")
        self.assertEqual(contacts, [])

    def test_external_entity_never_contacted(self):
        with counting_server() as (address, contacts):
            doc = (f'<!DOCTYPE r:RDF [<!ENTITY e SYSTEM "{address}">]>'
                   f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}">'
                   '<o:Ontology r:about=""><o:versionInfo>&e;</o:versionInfo></o:Ontology>'
                   '</r:RDF>')
            self.stop(doc, "xml-doctype")
        self.assertEqual(contacts, [])

    def test_external_xml_declarations(self):
        for declaration in [
            'SYSTEM "https://example.org/external"',
            'PUBLIC "catalog" "https://example.org/external"',
            '[<!ENTITY % e SYSTEM "https://example.org/external">]',
        ]:
            self.stop(f'<!DOCTYPE Ontology {declaration}>'
                      f'<Ontology xmlns="{OWL}" ontologyIRI="leaf"/>', "xml-doctype")
        for root in ["RDF", "Ontology"]:
            doc = (f'<!DOCTYPE {root} [<!ENTITY e SYSTEM "https://example.org/ignore">]>'
                   f'<{root} xmlns="{OWL}" ontologyIRI="leaf">&e;</{root}>')
            with patch("ontology_catalog.header._rdf", side_effect=AssertionError):
                self.stop(doc, "xml-doctype")
                self.stop(doc.encode("utf-16"), "xml-doctype")

    def test_bounded_internal_entities(self):
        declarations = '<!ENTITY prefix "https://example.org/"><!ENTITY name "&prefix;forest">'
        for doc in [
            (f'<!DOCTYPE Ontology [{declarations}]>'
             f'<Ontology xmlns="{OWL}" ontologyIRI="&name;">'
             '<Import>&prefix;leaf</Import></Ontology>'),
            (f'<!DOCTYPE r:RDF [{declarations}]>'
             f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}">'
             '<o:Ontology r:about="&name;"><o:imports r:resource="&prefix;leaf"/>'
             '</o:Ontology></r:RDF>'),
        ]:
            with self.subTest(doc=doc):
                result = self.read(doc)
                self.assertEqual(result["ontology_iri"], "https://example.org/forest")
                self.assertEqual(result["imports"], ["https://example.org/leaf"])

    def test_internal_entity_limits(self):
        for value in ["&e;", "x" * 65536]:
            self.stop(f'<!DOCTYPE Ontology [<!ENTITY e "{value}">]>'
                      f'<Ontology xmlns="{OWL}" ontologyIRI="leaf"/>', "xml-entity-limit")
        # A single short declaration can also be invoked too many times.
        self.stop(f'<!DOCTYPE Ontology [<!ENTITY e "{"x" * 4096}">]>'
                  f'<Ontology xmlns="{OWL}" ontologyIRI="leaf">{"&e;" * 257}</Ontology>',
                  "xml-entity-limit")

    def test_no_header_keeps_identity_absent(self):
        for doc in [
            PREFIX + f'<leaf> a o:Class ; <{TITLE}> "Class, not ontology" .',
            f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}"><o:Class r:about="leaf"/></r:RDF>',
        ]:
            result = self.read(doc)
            self.assertIsNone(result["ontology_iri"])
            self.assertIsNone(result["version_iri"])
            self.assertIsNone(result["title"])
            self.assertIsNone(result["title_property"])
            self.assertEqual(result["other_headers"], [])

    def test_header_priority(self):
        asked = "https://example.org/asked"
        for triples, selected in [
            ('<> a o:Ontology . <a> a o:Ontology ; o:versionIRI <v> .', BASE),
            (f'<{asked}> a o:Ontology . <leaf#> a o:Ontology .', asked),
            (f'<{asked}/> a o:Ontology . <a> a o:Ontology ; o:versionIRI <v> .', asked + "/"),
            ('<leaf#> a o:Ontology . <a> a o:Ontology ; o:versionIRI <v> .', BASE + "#"),
            ('<z> a o:Ontology ; o:versionIRI <v> . <a> a o:Ontology ; <p> 1, 2, 3 .',
             "https://example.org/releases/z"),
            ('<z> a o:Ontology ; <p> 1, 2 . <a> a o:Ontology ; <p> 1, 1, 1 .',
             "https://example.org/releases/z"),
            ('<z> a o:Ontology . <a> a o:Ontology .', "https://example.org/releases/a"),
        ]:
            with self.subTest(triples=triples):
                result = self.read(PREFIX + triples, asked=asked)
                self.assertEqual(result["ontology_iri"], selected)
                self.assertEqual(len(result["other_headers"]), 1)

    def test_imported_header_is_excluded_from_selection(self):
        doc = PREFIX + f"""
            <> a o:Ontology ; o:versionIRI <other> ; <{TITLE}> "Other" .
            <z> a o:Ontology ; <{LABEL}> "Third" .
            <main> a o:Ontology ; o:imports <> ; <{LABEL}> "Main" .
        """
        result = self.read(doc)
        self.assertEqual(result["ontology_iri"], "https://example.org/releases/main")
        self.assertIsNone(result["version_iri"])
        self.assertEqual(result["imports"], [BASE])
        self.assertEqual(result["other_headers"], [BASE, "https://example.org/releases/z"])
        self.assertEqual((result["title"], result["title_property"]), ("Main", LABEL))

    def test_title_source_order(self):
        for triple, title, prop in [
            (f'<{LABEL}> "Tree" ; <{DC_TITLE}> "Oak" ; <{TITLE}> "Leaf"@en', "Leaf", TITLE),
            (f'<{LABEL}> "Tree" ; <{DC_TITLE}> "Oak" ; <{TITLE}> "  "', "Oak", DC_TITLE),
            (f'<{LABEL}> "Tree" ; <{TITLE}> <not-a-literal>', "Tree", LABEL),
        ]:
            result = self.read(PREFIX + f"<> a o:Ontology ; {triple} .")
            self.assertEqual((result["title"], result["title_property"]), (title, prop))

    def test_xml_title_sources(self):
        rdf = (f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}" xmlns:t="http://purl.org/dc/terms/">'
               '<o:Ontology r:about="other"><t:title>Other</t:title></o:Ontology>'
               '<o:Ontology r:about=""><t:title>Leaf</t:title></o:Ontology></r:RDF>')
        owl = (f'<Ontology xmlns="{OWL}" ontologyIRI="{BASE}">'
               '<Prefix name="t:" IRI="http://purl.org/dc/terms/"/>'
               '<Annotation><AnnotationProperty abbreviatedIRI="rdfs:label"/>'
               '<Literal>Label</Literal></Annotation>'
               f'<Annotation><AnnotationProperty IRI="{DC_TITLE}"/><Literal>Other</Literal></Annotation>'
               '<Annotation><AnnotationProperty abbreviatedIRI="t:title"/>'
               '<Literal xml:lang="en">Leaf</Literal></Annotation></Ontology>')
        for doc in [rdf, owl]:
            result = self.read(doc)
            self.assertEqual((result["title"], result["title_property"]), ("Leaf", TITLE))

    def test_rdf_header_refusals(self):
        for triples, reason in [
            ("[] a o:Ontology .", "unnamed-ontology"),
            ("<> a o:Ontology ; o:versionIRI <a>, <b> .", "invalid-version"),
            ('<> a o:Ontology ; o:versionIRI "v1" .', "invalid-version"),
            ('<> a o:Ontology ; o:imports "leaf" .', "invalid-import"),
            ("<> a o:Ontology . <other> o:imports <a> .", "invalid-import"),
            ("<https://example.org/a%00%zz> a o:Ontology .", "invalid-iri"),
        ]:
            with self.subTest(reason=reason):
                self.stop(PREFIX + triples, reason)

    def test_owlxml_header_refusals(self):
        self.stop(f'<Ontology xmlns="{OWL}"/>', "unnamed-ontology")
        self.stop(f'<Ontology xmlns="{OWL}" ontologyIRI="leaf"><Import/></Ontology>',
                  "invalid-import")
        self.stop(f'<Ontology xmlns="{OWL}" ontologyIRI="leaf"><Ontology/></Ontology>',
                  "multiple-headers")

    def test_tool_fault_stays_a_fault(self):
        with patch("ontology_catalog.header._rdf", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.read(PREFIX + "<> a o:Ontology .")
        for fault in (RuntimeError, OSError, MemoryError):
            with self.subTest(fault=fault), patch("ontology_catalog.header._TurtleReader", side_effect=fault):
                with self.assertRaises(fault):
                    self.read(PREFIX + "<> a o:Ontology .")

    def test_reader_exceptions_do_not_diagnose_the_document(self):
        for fault in (IndexError, AssertionError, AttributeError, TypeError, Exception):
            with self.subTest(fault=fault), patch("ontology_catalog.header._HeaderGraph.add",
                                                  side_effect=fault("private message")):
                self.stop(PREFIX + "<> a o:Ontology .", "header-reader-stop")

    def test_broken_files_can_trigger_the_same_reader_exceptions(self):
        note = PREFIX + "<> a o:Ontology ; o:versionInfo "
        for name, body in [
            ("ends inside a string", note + '"leaf'),
            ("ends inside a long string", note + '"""leaf'),
            ("variable", note + "?leaf ."),
            ("escape beyond the last character", PREFIX + "<\\U00110000> a o:Ontology ."),
            ("second node without a namespace",
             f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}"><o:Ontology r:about="leaf">'
             "<o:versionInfo><o:Thing/><leaf/></o:versionInfo></o:Ontology></r:RDF>"),
        ]:
            with self.subTest(name=name):
                self.stop(body, "header-reader-stop")

    def test_version_of_a_header_not_chosen_cannot_bring_in_a_query(self):
        two = PREFIX + "<part> a o:Ontology ; o:versionIRI <part?v=2> . <leaf> a o:Ontology ."
        self.stop(two, "identity-query")
        self.assertEqual(self.read(two.replace("?v=2", "/v2"))["ontology_iri"], BASE)
        # No record names the imports of that header with their queries.
        self.assertEqual(self.read(two.replace("versionIRI", "imports"))["ontology_iri"], BASE)

    def test_fragment_completes_a_base_that_is_no_web_address(self):
        turtle = "@base <urn:example:onto#old> . <> a o:Ontology ; o:versionIRI <#v1> ; o:imports <#a> ."
        rdf = (f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}" xml:base="urn:example:onto#old"><o:Ontology r:about="">'
               '<o:versionIRI r:resource="#v1"/><o:imports r:resource="#a"/></o:Ontology></r:RDF>')
        owl = (f'<Ontology xmlns="{OWL}" xml:base="urn:example:onto#old" ontologyIRI="" versionIRI="#v1">'
               "<Import>#a</Import></Ontology>")
        # Two slashes later in the name do not make it a web address.
        for base in ("urn:example:onto", "urn:example:a//b"):
            for body in (PREFIX + turtle, rdf, owl):
                with self.subTest(base=base, body=body[:9]):
                    row = self.read(body.replace("urn:example:onto", base))
                    self.assertEqual((row["ontology_iri"], row["version_iri"]), (base, base + "#v1"))
                    self.assertEqual(row["imports"], [base + "#a"])

    def test_names_of_a_header_not_chosen_are_held_to_the_same_rules(self):
        """The axiom reader reports the imports of every header, and it can choose another one."""
        local, drive = "/" + "Users/a/x.owl", "C:/" + "Users/a/x.owl"
        chosen = f"<{BASE}> a o:Ontology . "
        cases = {
            "another header": chosen + "<part> a o:Ontology ; o:{0} <{1}> .",
            "headers that import each other": ("<part> a o:Ontology ; o:imports <root> ; o:{0} <{1}> . "
                                              "<root> a o:Ontology ; o:imports <part> ."),
            "no header": "<part> o:{0} <{1}> .",
        }
        for label, body in cases.items():
            for predicate in ("imports", "versionIRI"):
                for name, code in ((local, "local-reference"), (drive, "invalid-iri"),
                                   ("mailto:a@example.org", "invalid-iri")):
                    with self.subTest(label=label, predicate=predicate, name=name[:3]):
                        self.stop(PREFIX + body.format(predicate, name), code)
                with self.subTest(label=label, predicate=predicate):
                    self.read(PREFIX + body.format(predicate, "leaf"))
            self.stop(PREFIX + body.format("versionIRI", "leaf?v=2"), "identity-query")
            self.read(PREFIX + body.format("imports", "leaf?v=2"))
        # A name without a type can become the ontology IRI as well.
        self.stop(PREFIX + f"<{local}> o:imports <leaf> .", "local-reference")

    def test_null_in_a_title_is_a_header_limit(self):
        self.stop(PREFIX + f'<> a o:Ontology ; <{TITLE}> "leaf\\u0000" .', "header-limit")
