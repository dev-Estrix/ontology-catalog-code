"""Each reading explains the limits of the files that it actually checked."""

from copy import deepcopy
from unittest import TestCase

from ontology_catalog import pages, stops
from tests.practice import ORIGIN, ROOT, turtle
from tests.test_as_entered import Forest
from tests.test_pages import Markup, matching_report, row


def evidence_text(html, anchor):
    panel = html.split(f'<summary id="evidence-{anchor}">', 1)[1].split("</details>", 1)[0]
    return Markup(panel).text


class SubmittedImport(Forest, TestCase):
    def test_import_limit_at_the_submitted_address_survives_listing_elsewhere(self):
        entered = ORIGIN + "/entered"
        imports = [ORIGIN + f"/copy-{i}" for i in range(1, 7)]
        self.source.routes = {entered: (200, turtle(ROOT, imports[:1])), ROOT: (200, turtle(ROOT))}
        for left, right in zip(imports, imports[1:]):
            self.source.routes[left] = 200, turtle(left, [right])
        self.on(1, self.submit, 1, entered)
        key = self.on(1, self.approve, 1, entered)
        item = self.row(key)
        self.assertEqual(item["listed_address"], ROOT)
        stop = item["submitted"]["stop"]
        self.assertEqual(stop["code"], "import-limit")
        finding, = pages.limitations(item["submitted"])
        self.assertEqual((finding["document_index"], finding["asked"]), (5, imports[4]))
        site = self.site("limited")
        for path in (f"ontologies/{key}", "submissions/1"):
            html = (site / path / "index.html").read_text()
            early = evidence_text(html, "earlier-reading-at-the-submitted-address")
            for phrase in ("Imported file 5 · " + imports[4], "listing the imports of imported file 5",
                           stop["cause"], stop["remedy"], stop["actor"]):
                self.assertIn(phrase, early)
            self.assertNotIn(stop["cause"], evidence_text(html, "listed-reading"))


class TwoCopies(TestCase):
    def test_each_finding_names_the_copy_and_the_request_in_its_own_panel(self):
        # Like 38 and 46, two different sets of bytes with the same limitation.
        item = row()
        alternate = item["listed"]
        iri, entered = item["address"], ORIGIN + "/entered"
        alternate.update(outcome="incomplete", imports=[], stop=stops.explain("axiom-unparsed"))
        alternate["stop"]["where"] = "The check read every file and found this in the submitted file."
        alternate["owl"] = matching_report(alternate)
        alternate["owl"]["documents"][0].update(unparsed=5)
        submitted = deepcopy(alternate)
        submitted["documents"][0].update(asked=entered, answered=entered, sha256="a" * 64)
        item.update(address=entered, listed_address=iri, submitted=submitted, alternate=alternate)
        for render in (pages.submission, pages.listing):
            html = render(item)
            panel = html.split("<h2>Check at the ontology IRI</h2>", 1)[1].split("</aside>", 1)[0]
            for section in (Markup(panel).text, evidence_text(html, "check-at-the-ontology-iri"),
                            evidence_text(html, "listed-reading")):
                self.assertIn("Main file · " + iri, section)
                self.assertIn("found this in the file at the ontology IRI", section)
                self.assertNotIn("Main file · " + entered, section)
            earlier = evidence_text(html, "earlier-reading-at-the-submitted-address")
            self.assertIn("Main file · " + entered, earlier)
            self.assertNotIn("found this in the file at the ontology IRI", earlier)
