"""Show the result of each check before a curator can choose the submitted address."""

from unittest import TestCase

from ontology_catalog.evidence import load
from tests.practice import LEAF
from tests.test_as_entered import CHOICE, Forest, NAME, NEW, OLD, version
from tests.test_evidence import simulated_reader
from tests.test_pages import Markup


class ChoiceOutcomes(Forest, TestCase):
    def messages(self, number):
        site = self.site("waiting")
        opening = (site / f"submissions/{number}/index.html").read_text().split("</aside>", 1)[0]
        return self.reply.read_text(), Markup(opening).text

    def incomplete_at_entered(self, existing):
        self.both()
        if existing:
            self.on(1, self.submit, 1, NAME)
            key = self.on(1, self.approve, 1, NAME)
        n = 2 if existing else 1
        self.source.routes[NEW] = 200, version(NEW, "Ash", imports=[LEAF])
        self.on(2, self.submit, n, NEW)
        for text in self.messages(n):
            self.assertIn("Complete as read at the ontology IRI", text)
            first = text.split("File at the submitted address · Incomplete as read", 1)[1]
            entered, other = first.split("File at the ontology IRI · Complete as read", 1)
            self.assertIn(NEW, entered)
            self.assertIn("did not receive an imported file", entered)
            self.assertIn("HTTP 404", entered)
            self.assertIn(OLD, other)
            self.assertNotIn("Every file was retrieved and read", text)
        selected = self.on(3, self.approve, n, NEW, *CHOICE)
        if existing:
            self.assertEqual(selected, key)
        record = load(self.site("chosen") / f"api/v1/ontologies/{selected}.json")
        self.assertEqual(record["listed"]["version_iri"], NEW)
        self.assertEqual(record["listed"]["outcome"], "incomplete")
        self.assertEqual(record["listed"]["stop"]["code"], "status-not-200")

    def test_chosen_on_a_new_listing(self):
        self.incomplete_at_entered(False)

    def test_chosen_on_a_move(self):
        self.incomplete_at_entered(True)

    def test_only_the_file_at_the_ontology_iri_has_a_missing_import(self):
        self.both()
        self.source.routes[NAME] = 200, version(OLD, "Oak", imports=[LEAF])
        self.on(1, self.submit, 1, NEW)
        for text in self.messages(1):
            self.assertIn("Incomplete as read at the ontology IRI", text)
            self.assertIn("File at the submitted address · Complete as read", text)
            self.assertIn("File at the ontology IRI · Incomplete as read", text)
            self.assertIn("HTTP 404", text)

    def test_axiom_stop_at_submitted_address_explains_who_can_act(self):
        def reader(folder, documents):
            report = simulated_reader(folder, documents)
            if documents[0]["asked"] == NEW:
                report.update(root_alone=False, with_imports=False, closure_axioms=None, code="axiom-parse")
                report["documents"][0].update(axioms=None, logical_axioms=None, file_names=None,
                                              unparsed=None, guessed=None, guessed_annotations=None,
                                              undeclared_annotations=None)
            return report

        self.both()
        self.on(1, lambda: self.submit(1, NEW, reader=reader))
        for text in self.messages(1):
            entered, other = text.split("File at the ontology IRI · Complete as read", 1)
            self.assertIn("stopped while examining the submitted file", entered)
            self.assertIn("the axiom reader could not load it", entered)
            self.assertIn("Check the reader’s format support and XML limits", entered)
            self.assertIn("The catalog maintainers can investigate", entered)
            self.assertNotIn("could not load it", other)

    def duplicate_with_missing_import(self, at_iri):
        self.both()
        self.on(1, self.submit, 1, NAME)
        self.on(1, self.approve, 1, NAME)
        if at_iri:
            self.source.routes[NAME] = 200, version(OLD, "Oak", imports=[LEAF])
        else:
            del self.source.routes[NAME]
            self.source.routes[NEW] = 200, version(NEW, "Ash", imports=[LEAF])
        self.on(2, self.submit, 2, NEW)
        self.assertIsNone(self.on(3, self.approve, 2, NEW))
        page = self.site("duplicate") / "submissions/2/index.html"
        text = Markup(page.read_text()).text
        place = "ontology IRI" if at_iri else "submitted address"
        stopped = text.split(f"File at the {place} · Incomplete as read", 1)[1]
        self.assertIn("did not receive an imported file", stopped)
        self.assertIn("HTTP 404", stopped)
        self.assertIn("its publisher can restore it", stopped)
        self.assertIn("the publisher can correct the import declaration", stopped)

    def test_duplicate_explains_a_stop_at_the_ontology_iri(self):
        self.duplicate_with_missing_import(True)

    def test_duplicate_explains_a_stop_at_the_only_address_that_returned_a_file(self):
        self.duplicate_with_missing_import(False)

    def test_both_checks_finished(self):
        self.both()
        self.on(1, self.submit, 1, NEW)
        for text in self.messages(1):
            self.assertIn("File at the submitted address · Complete as read", text)
            self.assertIn("File at the ontology IRI · Complete as read", text)
