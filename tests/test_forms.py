"""Some servers hold an ontology in several forms. The catalog asks so that they answer each check alike."""

import os
import re
from unittest.mock import patch

from ontology_catalog import catalog, evidence, jobs, reading, register
from tests import test_jobs
from tests.practice import LEAF, ORIGIN, ROOT, Practice, turtle

RDF_XML, TURTLE, OWL_XML = (
    "application/rdf+xml, text/turtle;q=0.9, application/owl+xml;q=0.8, application/xml;q=0.7, */*;q=0.1",
    "text/turtle, application/rdf+xml;q=0.9, application/owl+xml;q=0.8, application/xml;q=0.7, */*;q=0.1",
    "application/owl+xml, application/rdf+xml;q=0.9, text/turtle;q=0.8, application/xml;q=0.7, */*;q=0.1",
)
BEFORE = "application/rdf+xml, text/turtle, application/owl+xml, application/xml;q=0.8, */*;q=0.1"
RX, TT, OX = "application/rdf+xml", "text/turtle", "application/owl+xml"
# No reader of the catalog reads this, so the record names no syntax for it.
UNREAD = b"Ontology: <http://example.org/grove>"


def weights(header):
    return {name: float(weight or 1) for name, weight in re.findall(r"([^\s,;]+)(?:;q=([0-9.]+))?", header)}


def rdf_xml(address, imports=()):
    return ('<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
            f'xmlns:owl="http://www.w3.org/2002/07/owl#"><owl:Ontology rdf:about="{address}">'
            + "".join(f'<owl:imports rdf:resource="{name}"/>' for name in imports)
            + "</owl:Ontology></rdf:RDF>").encode()


def owl_xml(address, imports=()):
    return (f'<Ontology xmlns="http://www.w3.org/2002/07/owl#" ontologyIRI="{address}">'
            + "".join(f"<Import>{name}</Import>" for name in imports) + "</Ontology>").encode()


def both(address, imports=()):
    return {RX: rdf_xml(address, imports), TT: turtle(address, imports)}


class Choosing(Practice):
    """It holds some files in several forms, each under a label of its own, which need not be true.

    Of two that are equally welcome, it sends its own first one, or with `turns` another one each time. A `strict`
    server answers only if the first name in the header is one of its own.
    """

    def __init__(self, turns=False, strict=False):
        super().__init__()
        self.turns, self.strict, self.sent, self.turn = turns, strict, {}, 0

    def respond(self, address, accept):
        self.sent[address], self.label = accept, "application/octet-stream"
        forms = self.routes.get(address)
        if type(forms) is not dict:
            return super().respond(address, accept)
        known = weights(accept)
        if self.strict and next(iter(known)) not in forms:
            return 406, b""
        most = max(known.get(name, known["*/*"]) for name in forms)
        welcome = [name for name in forms if known.get(name, known["*/*"]) == most]
        self.turn += self.turns
        self.label = welcome[self.turn % len(welcome)]
        return 200, forms[self.label]

    def fetch(self, address, **options):
        return dict(super().fetch(address, **options), media_type=self.label)


class Forms(test_jobs.Jobs):
    def run(self, result=None):
        # The other tests of this class run in their own module.
        return super().run(result) if self._testMethodName in vars(Forms) else result

    def setUp(self):
        super().setUp()
        self.source = Choosing()

    def check(self, key):
        self.assertEqual(self.submit(None)["checked"], 1)
        row = register.active(self.records, self.data)[key]
        return row["change"], [doc["syntax"] for doc in row["latest"]["documents"]]

    def listed_before(self):
        """List what the former header brought, as the listings of the first day were."""
        with patch.object(reading, "accept_header", return_value=BEFORE):
            self.submit()
        # The label takes a reading from before the change.
        return self.approve()

    def test_every_header_has_the_same_names_in_a_strict_order(self):
        for form, header in (("RDF/XML", RDF_XML), ("Turtle", TURTLE), ("OWL/XML", OWL_XML), (None, RDF_XML)):
            with self.subTest(form=form):
                self.assertEqual(reading.accept_header(form), header)
                stated = list(weights(header).values())
                self.assertEqual(stated, sorted(set(stated), reverse=True))
                # A server that goes by the names alone answers as it did when it was asked with the former header.
                self.assertEqual(weights(header).keys(), weights(BEFORE).keys())

    def test_server_with_two_forms_answers_each_check_alike(self):
        self.source = Choosing(turns=True)
        self.source.routes.update({ROOT: both(ROOT, [LEAF]), LEAF: both(LEAF)})
        self.submit()
        key = self.approve()
        for _ in range(3):
            self.assertEqual(self.check(key), ("unchanged", ["RDF/XML", "RDF/XML"]))
        # With equal weights the same server turned a listing of which its publisher had changed nothing.
        with patch.object(reading, "accept_header", return_value=BEFORE):
            self.assertIn("root", {self.check(key)[0] for _ in range(2)})
        self.assertEqual(self.check(key), ("unchanged", ["RDF/XML", "RDF/XML"]))

    def test_listing_from_before_is_asked_for_in_the_form_that_the_server_chose(self):
        """The publisher changes nothing. So nothing may be told as a change, whatever the server calls its files."""
        for name, forms, imported, header, found in (
            ("Turtle", {TT: turtle(ROOT), RX: rdf_xml(ROOT)}, None, TURTLE, ("unchanged", ["Turtle"])),
            ("RDF/XML", {RX: rdf_xml(ROOT), TT: turtle(ROOT)}, None, RDF_XML, ("unchanged", ["RDF/XML"])),
            ("not read", {TT: UNREAD, RX: rdf_xml(ROOT)}, None, TURTLE, ("main-unchanged", [None])),
            ("false label", {OX: rdf_xml(ROOT), TT: turtle(ROOT)}, None, OWL_XML, ("unchanged", ["RDF/XML"])),
            ("import", {RX: rdf_xml(ROOT, [LEAF])}, {TT: turtle(LEAF), RX: rdf_xml(LEAF)}, TURTLE,
             ("unchanged", ["RDF/XML", "Turtle"])),
            ("import not read", {RX: rdf_xml(ROOT, [LEAF])}, {TT: UNREAD, RX: rdf_xml(LEAF)}, TURTLE,
             ("main-unchanged", ["RDF/XML", None])),
        ):
            with self.subTest(name=name):
                self.setUp()
                self.source.routes.update({ROOT: forms, LEAF: imported or (404, b"")})
                key = self.listed_before()
                for _ in range(2):
                    self.assertEqual(self.check(key), found)
                    self.assertEqual(self.source.sent[LEAF if imported else ROOT], header)

    def test_listing_from_before_without_a_label_goes_by_its_syntax(self):
        """Most files of the first listings came as plain text, by a redirect that had chosen among several."""
        plain = {ROOT: turtle(ROOT, [LEAF]), LEAF: owl_xml(LEAF)}
        self.source.routes.update({address: (200, body) for address, body in plain.items()})
        key = self.listed_before()
        plan = jobs.check_plan(self.records, self.data)
        self.assertEqual(plan["items"][0]["forms"], {ROOT: "Turtle", LEAF: "OWL/XML"})
        self.assertEqual(self.check(key), ("unchanged", ["Turtle", "OWL/XML"]))
        self.assertEqual(self.source.sent, {ROOT: TURTLE, LEAF: OWL_XML})
        latest = register.active(self.records, self.data)[key]["latest"]
        self.assertEqual([doc["accept"] for doc in latest["documents"]], [TURTLE, OWL_XML])

    def test_listing_sends_again_the_header_that_brought_it(self):
        """A server can call a file by another name than its syntax, or hear only the first name in the header."""
        for strict, forms, syntax in ((False, {RX: owl_xml(ROOT), OX: owl_xml(ROOT) + b"\n"}, "OWL/XML"),
                                      (False, {RX: turtle(ROOT), TT: turtle(ROOT) + b"\n"}, "Turtle"),
                                      (True, {RX: turtle(ROOT)}, "Turtle"), (True, {RX: UNREAD}, None)):
            with self.subTest(strict=strict, syntax=syntax):
                self.setUp()
                self.source.strict = strict
                self.source.routes[ROOT] = forms
                self.submit()
                key = self.approve()
                for _ in range(2):
                    self.assertEqual(self.check(key), ("unchanged" if syntax else "main-unchanged", [syntax]))
                    self.assertEqual(self.source.sent[ROOT], RDF_XML)

    def test_header_follows_the_reading_that_the_curator_listed_last(self):
        self.source.routes[ROOT] = {TT: turtle(ROOT)}
        key = self.listed_before()
        self.source.routes[ROOT] = {RX: rdf_xml(ROOT)}
        self.assertEqual(self.check(key), ("root", ["RDF/XML"]))
        # The new label takes the reading that Turtle first had brought, in whatever form. That header goes out again.
        self.assertEqual(self.approve(), key)
        self.assertEqual(self.check(key), ("unchanged", ["RDF/XML"]))
        self.assertEqual(self.source.sent[ROOT], TURTLE)

    def test_file_that_the_listed_reading_does_not_hold_is_asked_for_in_the_fixed_order(self):
        new = f"{ORIGIN}/new"
        self.source.routes.update({ROOT: {TT: turtle(ROOT, [LEAF])}, LEAF: {TT: turtle(LEAF)}})
        key = self.listed_before()
        self.source.routes.update({ROOT: {TT: turtle(ROOT, [LEAF, new])}, new: both(new)})
        self.assertEqual(self.check(key), ("root", ["Turtle", "Turtle", "RDF/XML"]))
        self.assertEqual(self.source.sent, {ROOT: TURTLE, LEAF: TURTLE, new: RDF_XML})

    def test_import_with_a_query_is_found_by_its_address_without_it(self):
        class Discreet(Choosing):
            def fetch(self, address, **options):
                row, short = super().fetch(address, **options), address.partition("?")[0]
                if short != address:
                    row.update(asked=short, answered=short, query_omitted=True, base=address)
                    row["hops"][0].update(address=short, query_omitted=True)
                return row

        self.source, query = Discreet(), LEAF + "?version=1"
        self.source.routes.update({ROOT: {RX: rdf_xml(ROOT, [query])}, query: {TT: turtle(LEAF), RX: rdf_xml(LEAF)}})
        key = self.listed_before()
        self.assertEqual(self.check(key), ("unchanged", ["RDF/XML", "Turtle"]))
        self.assertEqual(self.source.sent, {ROOT: RDF_XML, query: TURTLE})

    def test_plan_of_an_older_program_is_carried_out(self):
        self.source.routes[ROOT] = {TT: turtle(ROOT)}
        key, planned = self.listed_before(), jobs.check_plan

        def older(*args, **options):
            plan = planned(*args, **options)
            for item in plan["items"]:
                del item["forms"]
            return plan

        with patch.object(jobs, "check_plan", older):
            self.assertEqual(self.check(key), ("unchanged", ["Turtle"]))
        self.assertEqual(self.source.sent[ROOT], RDF_XML)

    def test_server_that_pays_no_heed_to_the_header(self):
        self.source.routes[ROOT] = 200, turtle(ROOT)
        key = self.listed_before()
        for body, found in ((rdf_xml(ROOT), ("root", ["RDF/XML"])), (turtle(ROOT), ("unchanged", ["Turtle"]))):
            self.source.routes[ROOT] = 200, body
            self.assertEqual(self.check(key), found)
            self.assertEqual(self.source.sent[ROOT], TURTLE)

    def test_submission_is_asked_for_in_the_fixed_order_at_every_check(self):
        address = f"{ORIGIN}/file"
        self.source.routes.update({address: {TT: turtle(ROOT, [LEAF])}, ROOT: both(ROOT, [LEAF])})
        self.submit(1, address)
        self.source.routes[address] = both(ROOT, [LEAF])
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.assertEqual(self.submit(1, address)["checked"], 1)
        row = catalog.submissions(self.data)[1]
        self.assertEqual([row[name]["syntax"] for name in ("submitted", "alternate")], ["RDF/XML", "RDF/XML"])
        self.assertEqual(self.source.sent, {address: RDF_XML, ROOT: RDF_XML, LEAF: RDF_XML})

    def test_stored_reading_can_name_these_headers_and_no_other(self):
        self.submit()
        latest = catalog.submissions(self.data)[1]["latest"]
        for header in (RDF_XML, TURTLE, OWL_XML, BEFORE):
            latest["documents"][0]["accept"] = header
            self.assertEqual(evidence.validate(latest, ROOT), latest)
        for header in ("text/turtle", RDF_XML.replace("0.9", "0.95"), None, [RDF_XML]):
            latest["documents"][0]["accept"] = header
            with self.subTest(header=header), self.assertRaises(ValueError):
                evidence.validate(latest, ROOT)
