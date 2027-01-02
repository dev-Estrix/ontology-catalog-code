"""Ontology header checks against invented local documents."""

import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from itertools import product
from pathlib import Path
from socketserver import TCPServer
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog.header import HeaderError, _beginning, read_header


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

    def test_mistake_in_a_statement_does_not_take_the_owl_xml_file(self):
        """The axiom reader leaves such a statement out and tells it. This reader needs only the names it records."""
        title = '<Annotation><AnnotationProperty abbreviatedIRI="{}"/><Literal>Trees</Literal></Annotation>'
        label = f'<Prefix name="rdfs" IRI="{LABEL[:-5]}"/>' + title.format("rdfs:label")
        for extra, found in (
            ('<Declaration xml:base="a b"><Class IRI="#a b"/></Declaration>' + label, "Trees"),
            ('<Prefix name="x" IRI="a b"/>' + label, "Trees"),
            ('<Annotation><AnnotationProperty IRI="#a b"/><Literal>Oaks</Literal></Annotation>' + label, "Trees"),
            # An ill-formed base costs only a name that needs it.
            ('<Annotation xml:base="a b"><AnnotationProperty IRI="label"/><Literal>Oaks</Literal></Annotation>' + label,
             "Trees"),
            (label.replace("<Annotation>", '<Annotation xml:base="a b">'), "Trees"),
            ('<Annotation xml:base=" http://www.w3.org/2000/01/ "><AnnotationProperty xml:base="x/" '
             'IRI=" ../rdf-schema#label "/><Literal>Oaks</Literal></Annotation>' + label, "Oaks"),
            (label.replace("Trees", "Oaks<b/>"), None),
            ('<Prefix name="d" IRI="http://purl.org/dc/terms/"/>' + title.format("d:title"), "Trees"),
            ('<Prefix name="d:" IRI="http://purl.org/dc/terms/"/>' + title.format("d:title"), "Trees"),
            (title.format("d:title"), None),
            # A faulty declaration takes nothing from a sound one, before it or behind it. Alone, it gives no name.
            ('<Prefix name="d" IRI="a b"/><Prefix name="d" IRI="http://purl.org/dc/terms/"/>' + title.format("d:title"),
             "Trees"),
            ('<Prefix name="d" IRI="http://purl.org/dc/terms/"/><Prefix name="d" IRI="a b"/>' + title.format("d:title"),
             "Trees"),
            # A file declares every prefix that it uses, those of the standard too, and before it uses them.
            (title.format("rdfs:label"), None),
            (title.format("rdfs:label") + label.replace("Trees", "Oaks"), "Oaks"),
            ('<Prefix name="d" IRI="http://purl.org/dc/terms/"/><Prefix name="d" IRI="urn:example:x#"/>'
             '<Prefix name="d" IRI="http://purl.org/dc/terms/"/>' + title.format("d:title"), None),
            ('<Prefix name="d" IRI="http://purl.org/dc/terms/"/><Prefix name="d" IRI="http://example.org/a b#"/>'
             + title.format("d:title"), "Trees"),
            ('<Prefix name="d" IRI="urn:x#y#"/><Prefix name="d" IRI="http://purl.org/dc/terms/"/>'
             + title.format("d:title"), "Trees"),
            ('<Prefix name="d" IRI=":a"/><Prefix name="d" IRI="http://purl.org/dc/terms/"/>' + title.format("d:title"),
             "Trees"),
            # A full name is no short one.
            (title.format("d:http://purl.org/dc/terms/title"), None),
            ('<Prefix name="d" IRI="http://purl.org/"/>' + title.format("d:dc/terms/title"), None),
            # One prefix for two names is none.
            ('<Prefix name="d" IRI="urn:example:x#"/><Prefix name="d" IRI="http://purl.org/dc/terms/"/>'
             + title.format("d:title"), None),
            (f'<Prefix name="rdfs" IRI="urn:example:x#"/>{label}', None),
        ):
            with self.subTest(extra=extra):
                header = self.read(f'<Ontology xmlns="{OWL}" ontologyIRI="https://example.org/a">{extra}</Ontology>')
                self.assertEqual((header["ontology_iri"], header["title"]), ("https://example.org/a", found))

    def test_title_comes_from_a_statement_that_the_axiom_reader_reads(self):
        """Both hold a prefix to the schema, and an annotation to its two parts."""
        note = '<Annotation{}><AnnotationProperty abbreviatedIRI="{}"{}/><Literal{}>Trees</Literal>{}</Annotation>'
        xsi, name = 'xmlns:x="http://www.w3.org/2001/XMLSchema-instance" ', "http://purl.org/dc/terms/"
        declared = f'<Prefix name="t" IRI="{name}"/>'
        for prefix, short, found in (
            (f'name="t" IRI="{name}"', "t:title", True), (f'name="t:" IRI=" {name} "', "t:title", True),
            (f'name="" IRI="{name}"', ":title", True), (f'name="Bäume.1-2" IRI="{name}"', "Bäume.1-2:title", True),
            (f'name="t" IRI="{name}" xml:lang="" xml:id="a" {xsi} x:type=" o:Prefix "', "t:title", True),
            (f'name="t" IRI="{name}ti"', "t:tle", True), (f'name="1t" IRI="{name}"', "1t:title", False),
            (f'name="_" IRI="{name}"', "_:title", False), (f'name=" t" IRI="{name}"', " t:title", False),
            (f'name="t." IRI="{name}"', "t.:title", False), (f'name="t::" IRI="{name}"', "t::title", False),
            (f'name="b/c" IRI="{name}"', "b/c:title", False), (f'name="t" IRI="{name}" foo="1"', "t:title", False),
            (f'name="t" IRI="{name}" xml:lang="1"', "t:title", False), ('name="t"', "t:title", False),
            (f'name="t" IRI="{name}" {xsi} x:type="Import"', "t:title", False),
        ):
            with self.subTest(prefix=prefix):
                self.assertEqual(self.title(f"<Prefix {prefix}/>{note.format('', short, '', '', '')}"),
                                 "Trees" if found else None)
        for inside, found in (("", True), (" ", True), ("<!-- -->", True), ("x", False), ("<Class/>", False)):
            with self.subTest(inside=inside):
                prefix = f'<Prefix name="t" IRI="{name}">{inside}</Prefix>'
                title = self.title(prefix + note.format("", "t:title", "", "", ""))
                self.assertEqual(title, "Trees" if found else None)
        more = '<Annotation><AnnotationProperty IRI="#n"/><Literal>Oak</Literal></Annotation>'
        sound = note.format("", "t:title", "", "", "")
        for statement, found in (
            (sound.replace("<Annotation>", "<Annotation>" + more), True),
            (sound.replace("<Annotation>", "<Annotation>" + more + more), True),
            (note.format(' foo="1"', "t:title", "", "", ""), False),
            (note.format("", "t:title", ' IRI="#n"', "", ""), False),
            (note.format("", "t:title", "", ' foo="1"', ""), False), (note.format("", "t:title", "", "", more), False),
            (note.format("", "t:title", "", "", "<Literal>Oaks</Literal>"), False),
            (note.format("", "t:title", "", "", "Oaks"), False), (sound.replace("Trees", "Trees<b/>"), False),
            (sound.replace("<Literal>", "<IRI>").replace("</Literal>", "</IRI>"), False),
            (sound.replace('title"/>', 'title"><b/></AnnotationProperty>'), False),
            (sound.replace('title"/>', 'title">b</AnnotationProperty>'), False),
            (sound.replace("<Literal>", '<Literal datatypeIRI="a b">'), False),
            (sound.replace("<Literal>", '<Literal datatypeIRI="urn:x:y">'), True),
            (sound.replace("<Annotation>", '<Annotation xmlns="urn:x:y">'), False),
            ('<Annotation><Literal>Trees</Literal><AnnotationProperty abbreviatedIRI="t:title"/></Annotation>', False),
        ):
            with self.subTest(statement=statement):
                self.assertEqual(self.title(declared + statement), "Trees" if found else None)

        # A statement that gives none does not take over the text of the one before it.
        file = (f'<Ontology xmlns="{OWL}" ontologyIRI="https://example.org/a">{declared}'
                f'<Annotation><AnnotationProperty IRI="{LABEL}"/><Literal>Oaks</Literal></Annotation>'
                '<Annotation><AnnotationProperty abbreviatedIRI="t:title"/><Literal foo=""/></Annotation></Ontology>')
        header = self.read(file)
        self.assertEqual((header["title"], header["title_property"]), ("Oaks", LABEL))

    def title(self, statements):
        file = f'<Ontology xmlns="{OWL}" ontologyIRI="https://example.org/a">{statements}</Ontology>'
        return self.read(file)["title"]

    def test_title_is_the_text_that_the_file_writes(self):
        """In each syntax. Only a literal of rdf:PlainLiteral holds its language in its text."""
        xsd = "http://www.w3.org/2001/XMLSchema#"
        for text, kind, shown in (
            ("Grove@en", RDF + "PlainLiteral", "Grove"), ("Grove@", RDF + "PlainLiteral", "Grove"),
            ("a@b@de-AT", RDF + "PlainLiteral", "a@b"), ("Grove", RDF + "PlainLiteral", "Grove"),
            ("Grove@a b", RDF + "PlainLiteral", "Grove@a b"), ("Grove@12", RDF + "PlainLiteral", "Grove@12"),
            ("@en", RDF + "PlainLiteral", None), ("Grove@en", xsd + "string", "Grove@en"),
            ("007", xsd + "integer", "007"), ("1.10", xsd + "decimal", "1.10"), ("1", xsd + "boolean", "1"),
            ("1e2", xsd + "double", "1e2"), (" a  b ", xsd + "string", " a  b "),
        ):
            rdf = f'<l:label xmlns:l="{LABEL[:-5]}" r:datatype="{kind}">{text}</l:label>'
            for file in (f'{PREFIX} <> a o:Ontology ; <{LABEL}> "{text}"^^<{kind}> .',
                         f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}"><o:Ontology r:about="">{rdf}</o:Ontology></r:RDF>',
                         f'<Ontology xmlns="{OWL}" ontologyIRI=""><Annotation><AnnotationProperty IRI="{LABEL}"/>'
                         f'<Literal datatypeIRI="{kind}">{text}</Literal></Annotation></Ontology>'):
                with self.subTest(text=text, kind=kind, file=file[:9]):
                    self.assertEqual(self.read(file)["title"], shown)

    def test_title_of_a_literal_with_a_language_of_its_own_is_whole(self):
        """Its text is then none of rdf:PlainLiteral. A language that holds around it changes nothing."""
        for text, short in (("mail bo@home", "mail bo"), ("Follow @ontology", "Follow "), ("Handle @", "Handle "),
                            ("Gift@en", "Gift"), ("Gift", "Gift")):
            for around in ("", ' xml:lang="de"'):
                for own, shown in (("", short), (' xml:lang=""', short), (' xml:lang=" de "', text)):
                    with self.subTest(text=text, around=around, own=own):
                        file = (f'<Ontology xmlns="{OWL}" ontologyIRI=""{around}><Annotation><AnnotationProperty '
                                f'IRI="{LABEL}"/><Literal datatypeIRI="{RDF}PlainLiteral"{own}>{text}</Literal>'
                                '</Annotation></Ontology>')
                        self.assertEqual(self.read(file)["title"], shown)

    def places(self, base, name):
        """A file in each syntax for each recorded name: that of the ontology, of its version, and of an import."""
        sound = "https://example.org/a"
        for names in ((name, sound, sound), (sound, name, sound), (sound, sound, name)):
            about = "" if base is None else f' xml:base="{base}"'
            yield f"{PREFIX}" + ("" if base is None else f"@base <{base}> . ") + (
                "<{}> a o:Ontology ; o:versionIRI <{}> ; o:imports <{}> .".format(*names))
            yield (f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}"{about}><o:Ontology r:about="{names[0]}"><o:versionIRI '
                   f'r:resource="{names[1]}"/><o:imports r:resource="{names[2]}"/></o:Ontology></r:RDF>')
            yield (f'<Ontology xmlns="{OWL}"{about} ontologyIRI="{names[0]}" versionIRI="{names[1]}">'
                   f"<Import>{names[2]}</Import></Ontology>")

    def test_name_with_a_scheme_is_no_relative_one(self):
        """RFC 3986, section 5.2.2. Python's urljoin would take 'https:x' for 'x' beside a file with that scheme."""
        path = "/" + "Users/sample/leaf.owl"
        for base, name in ((None, "https:x"), (None, "https:/x"), (None, "HTTPS:x"), (None, "https:?q"),
                           (None, "https:///x"), (None, "https:" + path), ("https:x", "#a"), ("https:/a/", "x"),
                           ("https:" + path, "leaf"), ("HTTPS:", "x")):
            for file in self.places(base, name):
                with self.subTest(base=base, name=name, file=file):
                    self.stop(file, "invalid-iri")

    def test_base_in_rdf_xml_holds_inside_its_element(self):
        rdf = (f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}" xml:base="https://example.org/a/"><o:Class r:about="x" '
               'xml:base="b/"><o:unionOf xml:base="c/" r:resource="y"/></o:Class><o:Ontology r:about="z">'
               '<o:versionIRI xml:base="d/" r:resource="1"/><o:imports r:resource="e"/></o:Ontology></r:RDF>')
        header = self.read(rdf)
        self.assertEqual((header["ontology_iri"], header["version_iri"], header["imports"]),
                         ("https://example.org/a/z", "https://example.org/a/d/1", ["https://example.org/a/e"]))

    def test_path_on_one_computer_is_recorded_in_no_syntax(self):
        """As a name, or as the base that completes one."""
        path = "/" + "Users/sample/"
        for base, name in ((None, path + "leaf.owl"), (None, " " + path + "leaf.owl"), (path, "leaf.owl"),
                           (path + "x.owl", ""), (path + "x.owl", "#a"), ("../.." + path, "leaf.owl")):
            for file in self.places(base, name):
                with self.subTest(base=base, name=name, file=file):
                    with self.assertRaises(HeaderError) as stopped:
                        self.read(file)
                    # A blank in a name of Turtle or RDF/XML stays, and with it the name is none.
                    self.assertIn(stopped.exception.code, ("local-reference", "invalid-iri")[:1 + (" " in name)])

    def test_each_syntax_completes_a_name_by_the_same_rule(self):
        """RFC 3986, section 5.2. What is neither a name in full nor a relative one stays as it is, and is none."""
        for base, name, full in (
            (None, "HTTPS://example.org/x", "HTTPS://example.org/x"),
            (None, "//a.example/b/../c", "https://a.example/c"), (None, "../../../x", "https://example.org/x"),
            (None, "./x/./y/..", "https://example.org/releases/x/"),
            ("urn:example:a", "b", "urn:b"), ("urn:example:a/b#c", "d", "urn:example:a/d"),
            ("sftp:/a/b/", "../c", "sftp:/a/c"), ("//a.example", "b", "https://a.example/b"),
            (None, "x?", "identity-query"), (None, "#", BASE + "#"), (None, "1a:b", None), (None, ":b", None),
            (None, "1a:/b", None), ("1a:b", "x", None), ("a b", "x", "https://example.org/releases/x"),
        ):
            for file in self.places(base, name):
                with self.subTest(base=base, name=name, file=file):
                    if full is None:
                        self.stop(file, "invalid-iri")
                    elif full != "identity-query":
                        header = self.read(file)
                        self.assertIn(full, (header["ontology_iri"], header["version_iri"], *header["imports"]))

    def test_names_in_owl_xml_rest_on_a_base_of_any_scheme(self):
        """Python's own function makes 'b' of the first, and 'sftp:///a/b/c' of another."""
        file = f'<Ontology xmlns="{OWL}" xml:base="{{}}" ontologyIRI="{{}}"><Import>{{}}</Import>{{}}</Ontology>'
        for base, name, full in (
            ("urn:example:a", "b", "urn:b"), ("urn:example:a/b#c", "d", "urn:example:a/d"),
            ("urn:example:a", "?q", "urn:example:a?q"), ("urn:example:a?q", "#b", "urn:example:a?q#b"),
            ("urn:example:a", "//b.example/./c/..", "urn://b.example/"), ("sftp:/a/b/", "c", "sftp:/a/b/c"),
            ("sftp:/a//b/", "../c", "sftp:/a//c"), ("http://a.example", "b", "http://a.example/b"),
            ("urn:example:a", ".././b", "urn:b"), ("urn:example:a", "..?q", "urn:?q"),
            ("urn:example:a?q", "b", "urn:b"), ("http://a.example/b?q", "//c.example/d", "http://c.example/d"),
        ):
            with self.subTest(base=base, name=name):
                # What is wrong with the base of a statement costs only the names in it.
                header = self.read(file.format(base, name, name, '<Declaration xml:base="//["/>'))
                self.assertEqual((header["ontology_iri"], header["imports"]), (full, [full]))
        # A blank counts only where it stays in the name.
        for base, name in (("", "/a b/../leaf"), ("my trees/a", "/leaf"),
                           ("https://example.org/my trees/a", "../leaf")):
            header = self.read(file.format(base, name, name, ""))
            self.assertEqual((header["ontology_iri"], header["imports"]),
                             ("https://example.org/leaf", ["https://example.org/leaf"]))
        self.stop(file.format("my trees/a", "leaf", "https://example.org/a", ""), "invalid-iri")
        # Only the blanks of XML are left out around a name.
        sound = "https://example.org/a"
        self.stop(file.format("", sound, "&#160;" + sound, ""), "invalid-iri")
        # A part with a colon cannot begin a relative name. The axiom reader, too, makes none of it.
        for names in ((":a", sound), (sound, "1:a"), (sound, ":a/b")):
            self.stop(file.format("", *names, ""), "invalid-iri")
        # A very long base is not kept, so that many of them cannot fill the memory. It counts for a name that needs it.
        long = "https://example.org/" + "a" * 8000
        self.assertEqual(self.read(file.format(long, sound, sound, ""))["ontology_iri"], sound)
        for names in (("/a", sound), (sound, "/a")):
            self.stop(file.format(long, *names, ""), "invalid-iri")

    def test_name_like_a_tag_of_html_is_no_page(self):
        imports = f"; <{OWL}imports> <file:///c/leaf> ."
        for text in (f'<v:html xmlns:v="urn:example:v#" xmlns:r="{RDF}" xmlns:o="{OWL}" '
                     'r:about="https://example.org/a"><o:imports r:resource="a b"/></v:html>',
                     f"<html/> a <{OWL}Ontology> {imports}",
                     f"<page/> a <{OWL}Ontology> {imports}"):
            self.fails(text, "invalid-iri")
        self.fails('<h:html xmlns:h="http://www.w3.org/1999/xhtml"><h:p>', "parse-failed", html_tags=True)

    def test_owl_xml_import_of_another_form_is_not_read(self):
        """An import is a name in an element without attributes but those that XML lets stand anywhere."""
        for attributes, extra, found in (
            ("", "", True), ("", "<Class/>", False), ('source="x"', "", False), ('xml:base="a b"', "", True),
            ('x:type="Class"', "", False), ('x:type=" o:Import "', "", True), ("", " ", True),
            ('x:schemaLocation="a b" xml:lang="en" xml:id="i"', "", True), ('xml:lang="a b"', "", True),
            ('x:noNamespaceSchemaLocation="c" xml:space="default"', "", True),
        ):
            with self.subTest(attributes=attributes, extra=extra):
                header = self.read(
                    f'<Ontology xmlns="{OWL}" xmlns:o="{OWL}" xmlns:x="http://www.w3.org/2001/XMLSchema-instance" '
                    f'ontologyIRI="https://example.org/a"><Import {attributes}>https://example.org/leaf{extra}</Import>'
                    '</Ontology>')
                self.assertEqual(header["imports"], ["https://example.org/leaf"] if found else [])

    def test_import_without_a_text_names_the_base(self):
        """RFC 3986, section 5.2.2: an empty reference is the base without its fragment."""
        for element, name in (("<Import/>", BASE),
                              ('<Import xml:base="x#a"> \n</Import>', "https://example.org/releases/x"),
                              ('<Import xml:base="https://example.org/a#b"/>', "https://example.org/a")):
            with self.subTest(element=element):
                file = f'<Ontology xmlns="{OWL}" ontologyIRI="https://example.org/o">{element}</Ontology>'
                self.assertEqual(self.read(file)["imports"], [name])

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
            # What else would stop a reader does not come into it.
            (b"\xef\xbb\xbf" + named("GBK").replace("?>", '?><!DOCTYPE x SYSTEM "a.dtd">').encode(), "GBK"),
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
        # Only as far as its end, or the patterns would go over the whole file.
        self.assertLess(len(_beginning(b"<?xml a>" + b"<!---->" * 20000, None)), 65537)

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
            # XML has four kinds of white space, and these are none of them.
            ('<?xml version="1.0"\vencoding="UTF-16"?>', "other-form"),
            ('<?xml version="1.0"\fencoding="GBK"?>', "other-form"),
        ):
            for codec in ("latin-1", "utf-8", "utf-8-sig", "utf-16", "utf-16-le"):
                with self.subTest(text=text, codec=codec):
                    self.fails((text + body).encode(codec), "xml-declaration", xml_declaration=why)
        # XML has no version but 1 and a number behind it. Some versions of Expat let these pass, and some do not.
        for line in ('<?xml version="2.0"?>', '<?xml version="" encoding="ISO-8859-1"?>', "<?xml version='1.'?>"):
            # So whatever else is wrong with the file is not what the catalog tells.
            for document in (body, f'<r:RDF xmlns:r="{RDF}"/>', f'<Ontology xmlns="{OWL}"/>',
                             body.replace("https", "a b"), '<!DOCTYPE a SYSTEM "b">' + body):
                with self.subTest(line=line, document=document[:12]):
                    self.fails(line + document, "xml-declaration", xml_declaration="other-form")
            # The next one is a line that no version lets pass. Only HTML's own 'html' is one of its tags.
            for first, (name, facts) in product((line, '<?xml version="1,0"?>'),
                                                (("http://www.w3.org/1999/xhtml", {"html_tags": True}),
                                                 ("urn:example:h", {}))):
                self.fails(f'{first}<h:html xmlns:h="{name}"/>', "xml-declaration", xml_declaration="other-form",
                           **facts)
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
        sheet = '<?xml-stylesheet type="text/css" href="a.css"?>\n'
        page = "<!doctype html>\n<title>Nicht gefunden</title><p>Für immer<br>"
        for raw, code, facts in (
            ("<h1>Not found</h1>", "parse-failed", {}), ("<p>gone</p>", "parse-failed", {}),
            ("<div class='x'>Not found</div>", "parse-failed", {}),
            ("<head><title>x</title></head>", "parse-failed", {}),
            ("Warning: x in index.php on line 3\n" + page, "parse-failed", {}),
            ("<br />\n<b>Warning</b>: x<br />\n" + page, "parse-failed", {}),
            ('<div xmlns="http://www.w3.org/1999/xhtml"><p>a<br></div>', "parse-failed", {}),
            # Without a mark the bytes of UTF-16 do not say for certain what they are.
            (page.encode("utf-16-le"), "encoding-conflict", {}),
            (("\n" + page).encode("utf-16-be"), "encoding-conflict", {}),
            ("<h1>Not found</h1>".encode("utf-16-le"), "parse-failed", {}),
            ('<?xml version="1.0" encoding="UTF-16"?><p>gone</p>', "encoding-conflict", {"encoding": "UTF-16"}),
            ('<?xml version="1.0" encoding="x-mine"?><p>für</p>', "encoding-not-read", {"encoding": "x-mine"}),
            # The root tells it where something stands before it, or where it has a prefix.
            (f"{sheet}<html xmlns='http://www.w3.org/1999/xhtml'><p>gone<br></p></html>", "parse-failed", {}),
            (f'<?xml version="1.0"?>{sheet}<html><p>gone</p></html>', "parse-failed", {}),
            ("<h:html xmlns:h='http://www.w3.org/1999/xhtml'><h:br></h:html>", "parse-failed", {}),
            ("<h:main xmlns:h='http://www.w3.org/1999/xhtml'><h:br></h:main>", "parse-failed", {}),
            # An ontology can quote a tag as well.
            (f"# From the <html> version\n{PREFIX}<> a o:Ontology ; o:imports <file:///c/leaf> .", "invalid-iri", {}),
        ):
            with self.subTest(raw=raw[:50]):
                self.fails(raw, code, html_tags=True, **facts)
        for raw, code in (
            ("404 page not found", "parse-failed"), ("<x><y>Oak</y></x>", "parse-failed"),
            ("<h:main xmlns:h='urn:example:x'><h:br></h:main>", "parse-failed"),
            (sheet + "<r:RDF><br>", "parse-failed"),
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
            ("second node without a namespace",
             f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}"><o:Ontology r:about="leaf">'
             "<o:versionInfo><o:Thing/><leaf/></o:versionInfo></o:Ontology></r:RDF>"),
        ]:
            with self.subTest(name=name):
                self.stop(body, "header-reader-stop")
        # An escape beyond the last character is a mistake in the file for certain.
        for body in (PREFIX + "<\\U00110000> a o:Ontology .", note + '"\\U00110000" .'):
            self.stop(body, "parse-failed")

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
