"""The front page identifies the reading chosen for a listing, even after a different check."""

from unittest import TestCase

from tests.practice import turtle
from tests.test_as_entered import CHOICE, Forest, NAME, NEW, OLD, UNREAD, version
from tests.test_evidence import simulated_reader
from tests.test_jobs import OTHER, Patient
from tests.test_pages import Markup


class VersionCard(Forest, TestCase):
    def card(self, key, label):
        page = (self.site(label) / "index.html").read_text()
        entry = page.split(f'href="ontologies/{key}/index.html"', 1)[1].split("</li>", 1)[0]
        return Markup(entry.split("</h3>", 1)[1]).text.split("Latest attempt", 1)[0]

    def test_move_then_a_different_version_at_the_same_address(self):
        key = self.listed()
        self.assertIn("Listed reading · Version IRI as read · " + OLD, self.card(key, "before"))
        self.assertEqual(self.on(2, self.approve, 2, NEW, *CHOICE), key)
        self.source.routes[NEW] = 200, version(OLD, "Beech")
        self.on(3, self.submit, None)
        self.assertEqual(self.row(key)["latest"]["version_iri"], OLD)
        card = self.card(key, "after")
        self.assertIn("Listed reading · Version IRI as read · " + NEW, card)
        self.assertNotIn(OLD, card)

    def test_header_without_a_version(self):
        self.source.routes = {NAME: (200, turtle(NAME))}
        self.on(1, self.submit, 1, NAME)
        key = self.on(1, self.approve, 1, NAME)
        self.assertIn("Listed reading · No version IRI stated", self.card(key, "unversioned"))

    def test_a_later_header_cannot_supply_the_listed_version(self):
        self.source.routes = {NAME: (200, UNREAD)}
        self.on(1, self.submit, 1, NAME)
        key = self.on(1, self.approve, 1, NAME)
        self.both()
        self.on(2, self.submit, None)
        self.assertEqual(self.row(key)["latest"]["version_iri"], OLD)
        card = self.card(key, "unknown")
        self.assertIn("Listed reading · Version IRI unknown", card)
        self.assertNotIn(OLD, card)

    def test_disagreement_is_a_limitation_even_when_comparison_is_unavailable(self):
        def disagree(folder, docs):
            report = simulated_reader(folder, docs)
            report["documents"][0]["version_iri"] = OLD
            return report

        def check(number):
            self.submit(number, OTHER, reader=disagree)

        self.source = Patient()
        self.source.routes = {OTHER: (200, turtle(OTHER))}
        self.on(1, check, 1)
        key = self.on(1, self.approve, 1, OTHER)
        self.on(2, check, None)
        listing = self.row(key)
        self.assertIsNone(listing["listed"]["version_iri"])
        self.assertEqual(listing["listed"]["owl"]["documents"][0]["version_iri"], OLD)
        self.assertEqual([(e["outcome"], e["read"], e["code"]) for e in listing["history"]],
                         [("incomplete", False, "reader-disagreement")] * 2)
        site = self.site("disagreement")
        for path in ("index.html", "submission-order.html"):
            text = Markup((site / path).read_text()).text
            self.assertIn("Listed reading · No version IRI recorded", text)
            self.assertNotIn("No version IRI stated", text)
        for path in (f"ontologies/{key}/index.html", "submissions/1/index.html"):
            text = Markup((site / path).read_text()).text
            self.assertGreaterEqual(text.count("Limitation code reader-disagreement"), 3)
            self.assertNotIn("Stop code reader-disagreement", text)
