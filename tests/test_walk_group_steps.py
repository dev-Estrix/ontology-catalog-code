"""Keep whole-check limits apart from individual file stops."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ontology_catalog import evidence, pages, reading, register
from tests.practice import ORIGIN, ROOT, Practice, turtle
from tests.test_evidence import answer
from tests.test_pages import Markup, row


class GroupSteps(TestCase):
    continued = "The catalog continued checking other files."

    def headers(self, failure=None, limit=None):
        imports = [ORIGIN + f"/import-{n}" for n in range(1, 4)]
        source = Practice()
        source.routes[ROOT] = 200, turtle(ROOT, imports)
        for iri in imports:
            source.routes[iri] = 200, turtle(iri)
        if failure:
            source.routes[imports[0]] = failure
        budget = reading.Budget()
        budget.limit = lambda url: limit if url == imports[-1] else None
        with TemporaryDirectory() as folder:
            return reading.collect(ROOT, Path(folder), source, budget)

    def openings(self, check):
        self.assertEqual(evidence.validate(check, ROOT, stored=False), check)
        waiting = register.pending(1, ROOT, check)
        item = dict(row(), latest=check, listed=check, last_successful=None, address=ROOT)
        yield pages.issue_stop(waiting)
        for html in (pages.submission(waiting), pages.home([item])):
            yield Markup(html).text.split("Evidence as read", 1)[0]

    def test_budget_before_an_import_does_not_belong_to_an_earlier_web_page(self):
        check = self.headers((200, b"<!doctype html><html><title>Page</title></html>"), "scope-time")
        limits = {item["code"]: item for item in pages.limitations(check)}
        self.assertEqual(limits["web-page"]["document_index"], 1)
        self.assertIsNone(limits["scope-time"]["document_index"])
        self.assertIn(self.continued, limits["web-page"]["where"])
        self.assertNotIn(self.continued, limits["scope-time"]["where"])
        for text in self.openings(check):
            self.assertIn("Collecting the files · The check stopped before requesting the next import.", text)
            self.assertLess(text.index("Imported file 1"), text.index(self.continued))

    def test_the_separate_panel_locates_the_limit_after_a_failed_import(self):
        for limit in ("scope-time", "scope-bytes"):
            check = self.headers((404, b""), limit)
            note, = (n for n in pages.limitations(check) if n["code"] == limit)
            panel = Markup(pages._alternate_note({}, check, {})).text
            self.assertIn("Collecting the files · " + note["where"], panel)
            self.assertEqual(panel.count("Collecting the files"), 1)

    def test_continuation_follows_the_404_not_the_axiom_timeout(self):
        check = evidence.step_failed(self.headers((404, b"")), "axiom-time")
        for text in self.openings(check):
            self.assertLess(text.index("HTTP 404"), text.index(self.continued))
            self.assertLess(text.index(self.continued), text.index("Axiom check ·"))
            self.assertEqual(text.count(self.continued), 1)

    def test_isolated_parse_failure_did_not_stop_the_next_file(self):
        headers = self.headers()
        report = answer(headers["documents"])
        report.update(with_imports=False, closure_axioms=None, code="axiom-parse")
        for doc in report["documents"]:
            doc.update(undeclared_annotations=None)
        for failed in ([1], [2, 3]):
            with self.subTest(failed=failed):
                reports = [dict(doc) for doc in report["documents"]]
                for i in failed:
                    reports[i].update(ontology_iri=None, axioms=None, logical_axioms=None,
                                      file_names=None, unparsed=None, guessed=None, guessed_annotations=None)
                check = evidence.combine(headers, dict(report, documents=reports))
                limits = pages.limitations(check)
                self.assertEqual([item["document_index"] for item in limits], failed)
                for item in limits:
                    self.assertEqual(self.continued in item["where"], item["document_index"] < 3)
                for text in self.openings(check):
                    self.assertLess(text.index(f"imported file {failed[0]}"), text.index(self.continued))

    def test_unread_statements_do_not_belong_to_an_import_that_returned_html(self):
        headers = self.headers((200, b"<!doctype html><html><title>Page</title></html>"))
        report = answer([doc for doc in headers["documents"] if doc["syntax"]])
        report.update(with_imports=False, closure_axioms=None, code="axiom-scope")
        for i, doc in enumerate(report["documents"]):
            doc.update(undeclared_annotations=None, unparsed=int(i > 0))
        check = evidence.combine(headers, report)
        self.assertEqual([(item["document_index"], item["code"]) for item in pages.limitations(check)],
                         [(1, "web-page"), (2, "axiom-unparsed"), (3, "axiom-unparsed")])
        for text in self.openings(check):
            self.assertNotIn("publisher of each affected file", text)
            self.assertIn("Imported file 2", text)
            self.assertIn("Imported file 3", text)
            self.assertNotIn("without its imports", text)
            self.assertIn("publisher of each file with unread statements", text)

    def test_previous_stop_uses_the_position_in_the_collection(self):
        for code in ("scope-time", "scope-bytes"):
            earlier = self.headers(limit=code)
            earlier["stop"]["where"] = "The check stopped while examining the submitted file."
            check = evidence.reader_limit(earlier, "axiom-time")
            note = next(item for item in pages.limitations(check) if item["code"] == code)
            self.assertEqual(note["where"], "The check stopped before requesting the next import.")
            self.assertIn("submitted file", check["previous_stop"]["where"])

    def test_only_a_file_with_imports_needs_a_new_count_with_them(self):
        headers = self.headers((404, b""))
        report = answer([doc for doc in headers["documents"] if doc["syntax"]])
        report.update(with_imports=False, closure_axioms=None, code="axiom-scope")
        for doc in report["documents"]:
            doc.update(undeclared_annotations=None, unparsed=1)
        check = evidence.combine(headers, report)
        notes = {n["document_index"]: n for n in pages.limitations(check)}
        self.assertIn("repeat the check with the full set", notes[0]["remedy"])
        for i in (2, 3):
            self.assertIn(f"publisher of imported file {i}", notes[i]["remedy"])
            self.assertNotIn("without its imports", notes[i]["cause"])
        for text in self.openings(check):
            self.assertEqual(text.count("without its imports"), 1)
            self.assertIn("publisher of imported file 2", text)
            self.assertIn("publisher of imported file 3", text)
