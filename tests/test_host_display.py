"""Exercise the grouped and ungrouped catalog with invented listed readings."""

from unittest import TestCase

from ontology_catalog import pages
from tests.test_pages import Markup, matching_report, reading, row


def entry(number, iri):
    item = dict(row(), number=number, key=f"oc-{number:08d}", name=f"Entry {number}")
    item["listed"].update(ontology_iri=iri, imports=[])
    item["connections"] = {"import_closure": [], "imported_by": [], "imported_by_closure": []}
    return item


class HostDisplay(TestCase):
    def test_groups_follow_the_listed_identifier_only(self):
        items = [entry(1, "https://WWW.example.org/tree"), entry(2, None),
                 entry(3, "http://Example.org/elm"), entry(4, "urn:tree:cedar"),
                 entry(5, "https://example.org/fir")]
        later = reading(2, None)
        items[1]["listed"].update(syntax=None, version_iri=None, outcome="refused")
        items[1].update(latest=later, last_successful=later, change="read-since-listing",
                        compared_at=later["checked_at"])
        grouped = Markup(pages.home(items))
        self.assertEqual(grouped.tags.count("summary"), 4)
        self.assertIn("example.org 2 listings", grouped.text)
        self.assertIn("www.example.org 1 listing", grouped.text)
        self.assertIn("Ontology IRI without a host 1 listing", grouped.text)
        self.assertIn("No ontology IRI in the listed reading 1 listing", grouped.text)
        self.assertIn("Imports unknown", grouped.text)
        self.assertIn("Importers unknown", grouped.text)
        self.assertIn("does not imply a common project", grouped.text)
        self.assertIn("submission-order.html#listings", grouped.links)
        flat = Markup(pages.home(items, grouped=False))
        self.assertNotIn("summary", flat.tags)
        self.assertIn("index.html#listings", flat.links)
        for page, order in ((grouped, [3, 5, 1, 4, 2]), (flat, [1, 2, 3, 4, 5])):
            self.assertNotIn("script", page.tags)
            self.assertIn("listings", page.ids)
            self.assertEqual([url for url in page.links if url.startswith("ontologies/") and "#" not in url],
                             [f"ontologies/oc-{n:08d}/index.html" for n in order])

    def test_large_groups_collapse_without_losing_cards(self):
        items = [entry(n, f"https://many.example.org/{n}") for n in range(1, 82)]
        many = pages.home(items)
        self.assertIn('<details class="host-group">', many)
        self.assertIn("many.example.org 81 listings", Markup(many).text)
        self.assertIn("Entry 81", many)
        self.assertIn('<details class="host-group" open>', pages.home(items[:10]))

    def test_practice_and_withdrawal_are_outside_groups(self):
        practice = dict(entry(1, "https://practice.example.org/item"), practice=True)
        former = dict(entry(2, "https://old.example.org/item"), status="withdrawn", withdrawn_reason="Moved")
        page = Markup(pages.home([practice, former]))
        self.assertIn("Practice entries", page.text)
        self.assertIn("Withdrawn listings (1)", page.text)
        self.assertNotIn("summary", page.tags)
        self.assertNotIn("submission-order.html#listings", page.links)
        self.assertNotIn("ontologies/oc-00000002/index.html#imports", page.links)
        self.assertIn("ontologies/oc-00000001/index.html#imports", page.links)

    def test_counts_include_failed_requests_but_count_each_importer_once(self):
        item = entry(1, "https://example.org/elm")
        item["connections"].update(
            import_closure=[{"iri": "urn:plant"}, {"iri": "urn:missing"}],
            imported_by=[{"id": "oc-00000002"}],
            imported_by_closure=[{"id": "oc-00000002"}, {"id": "oc-00000003"}],
        )
        for grouped in (True, False):
            page = Markup(pages.home([item], grouped=grouped))
            self.assertIn("2 imports recorded · Further imports unknown", page.text)
            self.assertIn("2 confirmed importers", page.text)
            self.assertIn("2026-01-01", page.text)
            for anchor in ("imports", "imported-by"):
                self.assertIn(f"ontologies/oc-00000001/index.html#{anchor}", page.links)
        item["connections"]["imported_by_closure"].clear()
        item["connections"]["import_closure"].pop()
        item["listed"]["imports"] = ["urn:plant"]
        item["listed"]["documents"].append(dict(asked="urn:plant", ontology_iri="urn:plant", version_iri=None, imports=[]))
        item["listed"]["owl"] = matching_report(item["listed"])
        page = Markup(pages.home([item]))
        self.assertIn("1 confirmed importer", page.text)
        self.assertIn("1 import recorded", page.text)
        self.assertNotIn("Further imports unknown", page.text)
