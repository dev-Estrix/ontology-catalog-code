"""The catalog compares ontology names by its three rules and version names exactly."""

from unittest import TestCase

from ontology_catalog import catalog, pages, register
from ontology_catalog.evidence import load
from tests.practice import LEAF
from tests.test_as_entered import Forest, NAME, OLD, version
from tests.test_pages import Markup


class VersionNames(Forest, TestCase):
    def setUp(self):
        super().setUp()
        self.both()
        self.on(1, self.submit, 1, NAME)
        self.key = self.on(1, self.approve, 1, NAME)

    def submit_copy(self, n, name, version_iri):
        address = LEAF + str(n)
        self.source.routes[address] = 200, version(version_iri).replace(NAME.encode(), name.encode())
        self.on(2, self.submit, n, address)
        page = self.site(f"waiting-{n}") / f"submissions/{n}/index.html"
        return self.reply.read_text(), Markup(page.read_text()).text

    def test_earlier_version_matches_every_spelling_of_the_ontology_name(self):
        names = NAME + "#", NAME + "/", NAME.replace("http:", "https:"), NAME.replace("example", "EXAMPLE")
        for n, name in enumerate(names, 2):
            with self.subTest(name=name):
                for text in self.submit_copy(n, name, OLD):
                    self.assertIn(name, text)
                    self.assertIn(OLD, text)
                    self.assertNotIn("do not confirm an earlier sighting", text)
                    self.assertIn("The earliest sighting on record", text)
                    sighting = text.split("The earliest sighting on record", 1)[1]
                    self.assertIn("2099-01-01", sighting)
                    self.assertIn(NAME, sighting)
                    if n == 2:
                        self.assertIn("Different files state this same version IRI", text)

    def test_version_iri_is_not_normalized(self):
        for n, other in enumerate((OLD + "#", OLD.replace("http:", "https:")), 2):
            with self.subTest(version=other):
                for text in self.submit_copy(n, NAME, other):
                    self.assertIn(other, text)
                    self.assertIn("different version IRIs", text)
                    self.assertIn("The saved readings do not confirm an earlier sighting", text)
                    self.assertNotIn("The earliest sighting on record", text)
                    self.assertNotIn("Different files state this same version IRI", text)

    def test_warning_counts_different_files_not_different_spellings(self):
        self.submit_copy(2, NAME + "#", OLD)
        self.assertIsNone(self.on(3, self.approve, 2, LEAF + "2"))
        site = self.site("reviewed")
        html = (site / f"ontologies/{self.key}/index.html").read_text()
        row = load(site / f"api/v1/ontologies/{self.key}.json")
        files = row["versions"]
        self.assertCountEqual([f["ontology_iri"] for f in files], [NAME, NAME + "#"])
        self.assertEqual({f["version_iri"] for f in files}, {OLD})
        self.assertNotEqual(files[0]["sha256"], files[1]["sha256"])
        warning = "Different files state this same version IRI."
        self.assertEqual(html.count(warning), 2)
        # The renderer takes the book's places, before the API splits their sources.
        rows = register.active(self.records, self.data)
        book = catalog.version_book(rows, register.submissions(self.data))
        links = catalog._version_links(self.records, rows)
        row = catalog._with_versions(rows[self.key], book, links[rows[self.key]["practice"]])
        self.assertEqual(pages._versions(row).count(warning), 2)
        # Identical bytes can resolve a relative name differently under two bases.
        row["versions"][1]["sha256"] = row["versions"][0]["sha256"]
        self.assertNotIn(warning, pages._versions(row))
