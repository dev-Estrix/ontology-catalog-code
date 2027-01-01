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

    def test_web_page_without_its_first_tags_is_still_a_web_page(self):
        page = "<title>Trees</title>\n<p>a<br>b"
        for before in ("", '<meta charset="utf-8">\n', "<!-- a -->\n<!doctype html>\n", "<BODY>",
                       '\n<?xml version="1.0"?>\n<!DOCTYPE html>\n', "<script>var a = 1 < 2;</script>\n<html>",
                       "<!-- a -- b --><!DOCTYPE html>", "\ufeff<!-- a -->\n<!-- b -->\n<head>"):
            with self.subTest(before=before):
                self.stop(before + page, "web-page")
        # Turtle can begin with such a name. And a page that a file only mentions is none.
        row = self.read(f"<title> a <{OWL}Ontology> .")
        self.assertEqual(row["ontology_iri"], "https://example.org/releases/title")
        for body in ("<titles>Trees</titles>", f"<!-- <html> -->\n<r:RDF xmlns:r='{RDF}'><a></r:RDF>"):
            with self.subTest(body=body):
                self.stop(body, "parse-failed")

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
            ('<?xml version="1.0" encoding="unknown"?><x/>', "parse-failed"),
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
