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
    def read(self, body):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "body"
            path.write_bytes(body if isinstance(body, bytes) else body.encode())
            return read_header(path, BASE)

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

    def test_untrusted_body(self):
        for body, reason in [
            (b"", "empty-body"),
            (b" \n ", "empty-body"),
            ("<!doctype html><html>wait</html>", "web-page"),
            ('<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"/>', "web-page"),
            ('{"@context":"https://example.org/ignore"}', "remote-context"),
            ('{"@context":{"leaf":"https://example.org/leaf"}}', "unsupported-syntax"),
            (b"\xff", "parse-failed"),
            ("<broken></broken>", "parse-failed"),
            ('<?xml version="1.0" encoding="unknown"?><x/>', "parse-failed"),
            (f'<Ontology xmlns="{OWL}" ontologyIRI="leaf">', "parse-failed"),
            (PREFIX + "<> a o:Ontology .\n<> o:imports", "parse-failed"),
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

    def test_no_xml_entities(self):
        for root in ["RDF", "Ontology"]:
            doc = (f'<!DOCTYPE {root} [<!ENTITY e SYSTEM "https://example.org/ignore">]>'
                   f'<{root} xmlns="{OWL}" ontologyIRI="leaf">&e;</{root}>')
            with patch("ontology_catalog.header._rdf", side_effect=AssertionError):
                self.stop(doc, "xml-doctype")
                self.stop(doc.encode("utf-16"), "xml-doctype")

    def test_rdf_header_refusals(self):
        for triples, reason in [
            ("<leaf> a o:Class .", "missing-header"),
            ("<a> a o:Ontology . <b> a o:Ontology .", "multiple-headers"),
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
