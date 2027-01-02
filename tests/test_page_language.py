"""Read invented records as a visitor would see them."""

from copy import deepcopy
import unittest

from ontology_catalog import evidence, pages
from tests.test_pages import Markup, failure, reading, row


class PageLanguage(unittest.TestCase):
    def setUp(self):
        self.entry = row()
        self.entry.update(day_added="2026-01-01", listed_at="2026-01-02T12:35:00Z")
        self.entry["listed"].update(title="Trees", title_property="dcterms:title")

    def test_missing_main_file_is_distinct_from_a_reader_stop(self):
        missing = reading(3, None, "refused")
        missing.update(documents=[{"status": 404, "sha256": None, "asked": self.entry["address"]}],
                       syntax=None, ontology_iri=None, imports=[], fingerprint=None,
                       stop=dict(failure(), where="The check stopped before a file arrived.",
                                 cause="The server answered HTTP 404 for this address.",
                                 remedy="The catalog cannot tell why the server had no file at this address.",
                                 actor="If the address was entered wrongly, the submitter can submit the right one."))
        self.entry.update(latest=missing)
        for render in (pages.submission, pages.listing):
            text = Markup(render(self.entry)).text
            self.assertIn("Latest attempt · No file received", text)
            self.assertIn("The catalog received no ontology file.", text)
            self.assertIn("This address returned a file on 2026-01-01", text)
            self.assertNotIn("submit the right one", text)
            self.assertIn("Outcome No file received, so no axioms were read", text)
            self.assertIn("Title Not recorded in this check", text)
            self.assertNotIn("Reading refused", text)
            self.assertLess(text.index("The server answered HTTP 404"), text.index("Reading history"))
        missing["documents"][0].update(status=200, sha256="d" * 64)
        missing["stop"] = dict(failure(), code="axiom-parse", cause="The reader could not read this file.")
        self.assertIn("Latest attempt · No axioms read", Markup(pages.listing(self.entry)).text)

    def test_import_comparison_and_per_check_titles(self):
        old = self.entry["listed"]
        address = old["imports"][0]
        old["documents"].append({"asked": address, "version_iri": address + "/v1", "sha256": "a" * 64})
        current = deepcopy(old)
        current.update(title="Trees and shrubs", checked_at="2026-01-03T10:00:00Z", withheld_values=3)
        current["documents"][1].update(version_iri=address + "/v2", sha256="b" * 64)
        self.entry.update(latest=current, last_successful=current, change="imports")
        for html in (pages.home([self.entry]), pages.submission(self.entry), pages.listing(self.entry)):
            text = Markup(html).text
            self.assertIn("chose it on 2026-01-02 12:35:00 UTC", text)
            self.assertIn("One imported file changed since the listed reading of 2026-01-01", text)
            self.assertIn("The main file and its list of imports are the same.", text)
            self.assertIn(address + "/v1", text)
            self.assertIn(address + "/v2", text)
            self.assertIn("Every file was retrieved and read.", text)
            self.assertIn("quality or consistency", text)
        text = Markup(pages.listing(self.entry)).text
        self.assertEqual(text.count("Title as read Trees and shrubs"), 2)
        self.assertEqual(text.count("Values withheld 3"), 2)

    def test_legacy_import_evidence_needs_the_exact_earlier_reading(self):
        old = self.entry["listed"]
        version = "https://example.org/wind/v1"
        old["documents"].append(dict(asked="https://example.org/wind", version_iri=version,
                                     sha256="e" * 64, syntax="Turtle"))
        self.entry["history"] = [
            dict(checked_at=old["checked_at"], outcome="complete", reading_sha256=checksum)
            for checksum in (evidence.digest(old), "a" * 64)
        ]
        html = pages.listing(self.entry)
        for n, present in ((1, True), (2, False)):
            record = html.split(f'id="check-{n}"')[1].split("</details>")[0]
            self.assertEqual(version in record, present)
            self.assertEqual("e" * 64 in record, present)
            self.assertEqual("did not keep individual import details" in record, not present)

    def test_http_warning_names_the_step_and_marks_the_import(self):
        self.entry["listed"]["documents"].append({
            "asked": "https://example.org/leaves", "sha256": "c" * 64,
            "hops": [{"scheme": "http", "address": "http://example.org/step?private", "status": 302}]})
        page = Markup(pages.listing(self.entry)).text
        self.assertIn("Limit of the evidence", page)
        self.assertIn("Latest attempt, imported file 1", page)
        self.assertIn("plain HTTP at http://example.org/step", page)
        self.assertNotIn("?private", page)

    def test_history_shows_reason_and_links_to_its_own_evidence(self):
        reason = "The catalog received no ontology file. The server answered HTTP 404, which means “not found”."
        middle = {"ordinal": 2, "outcome": "refused", "received": False, "code": "status-not-200",
                  "checked_at": "2026-01-02T13:00:00Z", "status": 404,
                  "reason": reason, "reading_sha256": "a" * 64, "root_sha256": None}
        current = reading(3, None)
        self.entry.update(latest=current, last_successful=current,
                          history=[self.entry["listed"], middle, current])
        page = Markup(pages.listing(self.entry))
        self.assertIn("Previous attempt · No file received", page.text)
        self.assertIn("HTTP 404, which means “not found”", page.text.split("Reading history")[0])
        self.assertIn("HTTP status 404", page.text)
        self.assertIn("SHA-256 of this check’s record " + "a" * 64, page.text)
        for ordinal in range(1, 4):
            anchor = f"check-{ordinal}"
            self.assertIn("#" + anchor, page.links)
            self.assertEqual(page.ids.count(anchor), 1)

    def test_run_counts_and_simulated_practice(self):
        self.entry.update(practice=True, simulated=True)
        self.entry["latest"].update(
            owl={"owlapi_version": "5.5.1", "closure_axioms": 11, "documents": [{"axioms": 6}]},
            readers=[{"name": "OWL API", "release": "example"}])
        for html in (pages.listing(self.entry), pages.submission(self.entry)):
            page = Markup(html)
            self.assertIn("The ontology files, addresses, dates and check scenarios are invented.", page.text)
            self.assertIn("The header reader ran on the example files.", page.text)
            self.assertIn("The axiom reports are simulated.", page.text)
            self.assertIn("11 axioms (simulated)", page.text)
            self.assertIn("6 axioms (simulated)", page.text)
            self.assertNotIn("OWL API", page.text)
        self.assertIn("Practice entry oc-qw234567", Markup(pages.listing(self.entry)).text)
        run = dict(checked_at="2026-01-04T12:02:00Z", checked=list("abcd"), read=list("abc"),
                   not_received=["d"], other=[], not_checked=[])
        text = Markup(pages.home([self.entry], run)).text
        self.assertIn("No real ontologies are listed yet.", text)
        self.assertIn("4 attempted · 3 read · 1 not received", text)
        self.assertNotIn("4 checked", text)
        self.assertIn("a service to the ontology community", Markup(pages.about()).text)
        self.assertNotIn("kept for", Markup(pages.about()).text)

    def test_xml_stop_index_follows_the_sparse_report(self):
        check = reading(3, None, "incomplete")
        check["documents"].extend([{"asked": f"https://example.org/import-{n}"} for n in (1, 2)])
        check.update(owl={"documents": [{"axioms": None}, {"axioms": None}], "xml_stop_index": 1},
                     document_indices=[0, 2])
        self.entry["latest"] = check
        for code in ("axiom-xml-limit", "axiom-external-xml"):
            check["stop"] = dict(failure(), code=code)
            first = Markup(pages.listing(self.entry)).text.split("Reading history")[0]
            self.assertIn("Imported file 2 · https://example.org/import-2", first)
            self.assertNotIn("Main file ·", first)
