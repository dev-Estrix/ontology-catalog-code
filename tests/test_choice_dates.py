"""A duplicate's result belongs to its own check, even after a later daily check succeeds."""

from unittest import TestCase

from ontology_catalog.evidence import load
from tests.practice import LEAF, turtle
from tests.test_as_entered import Forest, NAME, NEW, OLD, version
from tests.test_pages import Markup


class ChoiceDates(Forest, TestCase):
    def test_duplicate_keeps_the_time_before_an_import_recovered(self):
        self.source.routes = {NAME: (200, version(OLD, "Oak", imports=[LEAF]))}
        self.on(1, self.submit, 1, NAME)
        self.on(2, self.submit, 2, NAME)
        key = self.on(3, self.approve, 1, NAME)
        self.assertIsNone(self.on(3, self.approve, 2, NAME))
        self.source.routes[LEAF] = 200, turtle(LEAF)
        self.on(4, self.submit, None)
        site = self.site("recovered")
        earlier = load(site / "api/v1/submissions/2.json")
        later = load(site / f"api/v1/ontologies/{key}.json")["latest"]
        self.assertEqual(earlier["duplicate_of"], 1)
        self.assertEqual(earlier["submitted"]["documents"][0]["sha256"], later["documents"][0]["sha256"])
        listing = Markup((site / f"ontologies/{key}/index.html").read_text()).text
        self.assertIn("Latest attempt · Complete as read · 2099-01-04 05:17:00 UTC", listing)
        duplicate = Markup((site / "submissions/2/index.html").read_text()).text
        self.assertIn("File at the submitted address · Incomplete as read · "
                      f"2099-01-02 05:17:00 UTC · version IRI {OLD}", duplicate)

    def test_both_outcomes_are_dated_on_the_issue_and_the_page(self):
        self.both()
        self.source.routes[NEW] = 200, version(NEW, "Ash", imports=[LEAF])
        self.on(2, self.submit, 1, NEW)
        page = self.site("two") / "submissions/1/index.html"
        for text, stamp in ((self.reply.read_text().replace("`", ""), "2099-01-02T05:17:00Z"),
                            (Markup(page.read_text()).text, "2099-01-02 05:17:00 UTC")):
            with self.subTest(stamp=stamp):
                self.assertIn(f"File at the submitted address · Incomplete as read · {stamp} · version IRI {NEW}", text)
                self.assertIn(f"File at the ontology IRI · Complete as read · {stamp} · version IRI {OLD}", text)
