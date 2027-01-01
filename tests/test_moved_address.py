"""After a move, the address checked can differ from both the first submission and the ontology IRI."""

from unittest import TestCase

from ontology_catalog.evidence import load
from tests.practice import LEAF
from tests.test_as_entered import CHOICE, Forest, NAME, NEW, version
from tests.test_pages import Markup


class MovedAddress(Forest, TestCase):
    def test_web_page_at_the_new_address_is_located_on_every_page(self):
        key = self.listed()
        self.assertEqual(self.on(2, self.approve, 2, NEW, *CHOICE), key)
        html = b"<!doctype html><html><title>Forest</title></html>"
        self.source.routes[NEW] = 200, html
        self.on(3, self.submit, None)
        site = self.site("moved")
        row = load(site / f"api/v1/ontologies/{key}.json")
        self.assertEqual(row["latest"]["documents"][0]["asked"], NEW)
        self.assertEqual(row["latest"]["stop"]["code"], "web-page")
        self.assertEqual(row["latest"]["stop"], self.row(key)["latest"]["stop"])
        listing = f"ontologies/{key}/index.html"
        for path in ("index.html", "submissions/1/index.html", listing):
            text = Markup((site / path).read_text()).text
            if path == listing:
                self.assertIn(f"Submitted address · {NAME}", text)
            self.assertIn(NEW, text)
            self.assertIn("while examining the file at the listing address", text)
            self.assertNotIn("while examining the submitted file", text)
            self.assertNotIn("while examining the file at the ontology IRI", text)

        self.source.routes[NEW] = 200, version(NEW, imports=[LEAF])
        self.source.routes[LEAF] = 200, html
        self.on(4, self.submit, None)
        page = self.site("import") / listing
        text = Markup(page.read_text()).text
        self.assertIn("while examining an imported file", text)
        self.assertNotIn("while examining the file at the listing address", text)
