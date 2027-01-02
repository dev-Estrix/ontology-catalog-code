"""Some findings concern a set of files, even beside an unrelated transfer failure."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ontology_catalog import evidence, exchange, pages, reading, register
from tests.practice import ORIGIN, ROOT, Practice, turtle
from tests.test_evidence import answer
from tests.test_pages import Markup, row


class SetLimits(TestCase):
    a, b, c, d, e = [ORIGIN + f"/file-{n}" for n in range(1, 6)]

    def check(self, code, routes, blanks=()):
        source = Practice()
        source.routes[ROOT] = 200, turtle(ROOT, routes)
        source.routes.update(routes)
        with TemporaryDirectory() as folder:
            headers = reading.collect(ROOT, Path(folder), source)
        report = answer([d for d in headers["documents"] if d["syntax"]])
        if code == "empty-ontology":
            report["closure_axioms"] = 0
            for doc in report["documents"]:
                doc["axioms"] = 0
        else:
            report.update(code=code, with_imports=False, closure_axioms=None)
            for doc in report["documents"]:
                doc["undeclared_annotations"] = None
            for i in blanks:
                report["documents"][i].update(ontology_iri=None, axioms=None, logical_axioms=None,
                                              file_names=None, unparsed=None, guessed=None,
                                              guessed_annotations=None)
        result = evidence.combine(headers, report)
        return evidence.validate(result, ROOT, stored=False)

    def verify_set(self, check, code, positions, cause):
        waiting = register.pending(1, ROOT, check)
        listing = dict(row(), address=ROOT, listed=check, latest=check, last_successful=None)
        public = exchange.public_readings(waiting)["latest"]
        note, = [n for n in public["limitations"] if n["code"] == code]
        index = positions[0] if len(positions) == 1 else None
        self.assertEqual(note["document_index"], index)
        self.assertEqual(note["asked"], check["documents"][index]["asked"] if index is not None else None)
        self.assertIn(cause, note["cause"])
        for i, doc in enumerate(check["documents"]):
            role = f"imported file {i}" if i else "the main file"
            self.assertEqual(role in note["where"], i in positions)
            self.assertEqual(doc["asked"] in note["where"], i in positions)
        for text in (pages.issue_stop(waiting), Markup(pages.submission(waiting)).text,
                     Markup(pages.listing(listing)).text, Markup(pages.home([listing])).text):
            opening = text.split("Evidence as read", 1)[0].replace("`", "")
            self.assertIn(cause, opening)
            for i in positions:
                role = f"Imported file {i}" if i else "Main file"
                self.assertIn(role + " · " + check["documents"][i]["asked"], opening)
            if 0 not in positions:
                self.assertNotIn("while examining the main file", opening)
            if check["stop"]["code"] == "status-not-200":
                self.assertIn("HTTP 404", opening)
            if check["stop"]["code"] == "web-page":
                self.assertIn("HTML", opening)

    def test_only_the_files_on_the_cycle_with_or_without_another_missing_file(self):
        for first in ((404, b""), (200, turtle(self.a, [self.b]))):
            check = self.check("axiom-cycle", {
                self.a: first, self.b: (200, turtle(self.b, [self.c + "#fragment"])),
                self.c: (200, turtle(self.c, [self.b]))})
            self.verify_set(check, "axiom-cycle", [2, 3], "imports form a cycle")

    def test_an_independent_identity_collision_survives_a_missing_import(self):
        for first in ((404, b""), (200, turtle(self.a))):
            check = self.check("axiom-scope", {
                self.a: first, self.b: (200, turtle(self.b)), self.c: (200, turtle(self.b))})
            self.verify_set(check, "axiom-scope", [2, 3], "same ontology IRI")

    def test_a_different_version_does_not_establish_an_independent_failure(self):
        check = self.check("axiom-scope", {
            self.a: (404, b""), self.b: (200, turtle(self.b)),
            self.c: (200, turtle(self.b, version=self.c))})
        self.assertEqual([n["code"] for n in pages.limitations(check)], ["status-not-200"])

    def test_same_version_identity_alongside_a_web_page(self):
        same = 200, turtle(self.a, version=self.a + "/v1")
        check = self.check("axiom-scope", {self.a: same, self.b: same,
                           self.c: (200, b"<!doctype html><html><title>Page</title></html>")})
        self.verify_set(check, "axiom-scope", [1, 2], "same ontology IRI and version IRI")

    def test_single_file_findings_keep_the_position_and_address(self):
        self.verify_set(self.check("empty-ontology", {}), "empty-ontology", [0], "no axioms")
        check = self.check("axiom-cycle", {self.a: (200, turtle(self.a, [self.a]))})
        self.verify_set(check, "axiom-cycle", [1], "imports form a cycle")

    def test_uncertain_nesting_limit_names_only_the_trailing_files(self):
        routes = {i: (200, turtle(i)) for i in [self.b, self.c, self.d, self.e]}
        check = self.check("axiom-depth", {self.a: (404, b""), **routes}, blanks=[1, 2, 3, 4])
        self.verify_set(check, "axiom-depth", [2, 3, 4, 5], "nesting limit")
        self.assertIn("does not identify", pages.limitations(check)[-1]["where"])

    def test_joint_failure_lists_every_supplied_file_only(self):
        routes = {i: (200, turtle(i)) for i in [self.a, self.b, self.c, self.d, self.e]}
        for code, phrase in (("axiom-parse", "could not load them together"),
                             ("axiom-scope", "could not load the expected set of imports"),
                             ("axiom-depth", "nesting limit"), ("empty-ontology", "no axioms")):
            with self.subTest(code=code):
                self.verify_set(self.check(code, routes), code, range(6), phrase)
                if code not in ("empty-ontology", "axiom-scope"):
                    missing = {**routes, self.a: (404, b"")}
                    self.verify_set(self.check(code, missing), code, [0, 2, 3, 4, 5], phrase)
