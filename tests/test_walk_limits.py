"""Locations and next steps in a reading with several findings."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ontology_catalog import evidence, exchange, pages, register
from ontology_catalog.reading import collect
from tests.practice import LEAF, ORIGIN, ROOT, Practice, turtle
from tests.test_evidence import simulated_reader
from tests.test_pages import Markup, row


class MixedStops(TestCase):
    """The first import returned HTML. The second has its own result at report index 1."""

    second = ORIGIN + "/second"

    @classmethod
    def setUpClass(cls):
        source = Practice()
        source.routes[ROOT] = 200, turtle(ROOT, [LEAF, cls.second])
        source.routes[LEAF] = 200, b"<!doctype html><html><title>Page</title></html>"
        source.routes[cls.second] = 200, (
            f'<Ontology xmlns="http://www.w3.org/2002/07/owl#" ontologyIRI="{cls.second}"/>').encode()
        with TemporaryDirectory() as folder:
            cls.headers = collect(ROOT, Path(folder), source)
            cls.report = simulated_reader(Path(folder), cls.headers["documents"])

    def test_import_after_a_web_page_keeps_its_own_finding(self):
        for code, cause, remedy in (
            ("axiom-scope", "readers disagree", "Compare both headers"),
            ("axiom-xml-limit", "XML safeguard", "Check the XML expansion"),
            ("axiom-parse", "axiom reader could not load it", "Check the reader’s format support"),
        ):
            with self.subTest(code=code):
                report = deepcopy(self.report)
                report["code"] = code
                second = report["documents"][1]
                if code == "axiom-scope":
                    second["ontology_iri"] = ORIGIN + "/different"
                else:
                    second.update(ontology_iri=None, axioms=None, logical_axioms=None, file_names=None,
                                  unparsed=None, guessed=None, guessed_annotations=None)
                    if code == "axiom-xml-limit":
                        report["xml_stop_index"] = 1
                check = evidence.combine(self.headers, report)
                self.assertEqual(check["stop"]["code"], "web-page")
                self.assertEqual(check["document_indices"], [0, 2])
                self.assertEqual(evidence.validate(check, ROOT, stored=False), check)
                waiting = register.pending(12, ROOT, check)
                listed = dict(row(), address=ROOT, listed=check, latest=check, last_successful=None)
                for text in (pages.issue_stop(waiting), Markup(pages.submission(waiting)).text,
                             Markup(pages.listing(listed)).text):
                    opening = text.split("Evidence as read", 1)[0]
                    for phrase in ("HTML", "imported file 2", self.second, cause, remedy, "catalog maintainers"):
                        self.assertIn(phrase.lower(), opening.lower())

    def test_earlier_reader_limit_is_valid_only_in_storage(self):
        prior = evidence.reader_limit(self.headers, "axiom-time")
        self.assertEqual(evidence.validate(prior, ROOT), prior)
        with self.assertRaises(ValueError):
            evidence.validate(prior, ROOT, stored=False)

    def test_unread_statement_survives_an_unrelated_failed_import(self):
        headers = deepcopy(self.headers)
        headers["documents"][2]["syntax"] = "RDF/XML"
        report = deepcopy(self.report)
        report["documents"][1].update(unparsed=1)
        check = evidence.combine(headers, report)
        self.assertEqual(check["document_indices"], [0, 2])
        waiting = register.pending(62, ROOT, check)
        item = dict(row(), listed=check, latest=check, last_successful=None, address=ROOT)
        for text in (pages.issue_stop(waiting), Markup(pages.submission(waiting)).text,
                     Markup(pages.listing(item)).text, Markup(pages.home([item])).text):
            opening = text.split("Evidence as read", 1)[0]
            self.assertIn("imported file 1", opening)
            self.assertIn("server operator", opening)
            self.assertIn("continued checking other files", opening)
            self.assertIn(self.second, opening)
            self.assertIn("1 RDF statement unread", opening)
            self.assertNotIn("Checking the files together", opening)
            self.assertNotIn("this file alone, without its imports", opening)
            self.assertIn("publisher of imported file 2", opening)
            self.assertNotIn("repeat the check with the full set", opening)
            self.assertIn("catalog maintainers", opening)
        note = next(n for n in pages.limitations(check) if n["code"] == "axiom-unparsed")
        self.assertIn("publisher of imported file 2", note["remedy"])
        self.assertNotIn("without its imports", note["cause"])
        one, two = exchange.listing(dict(item, name="Grove", listed_address=ROOT, day_added="2026-01-01", compared_at=check["checked_at"]))["imports"]
        self.assertIs(one["loaded"], False)
        self.assertIs(one["received"]["loaded"], False)
        self.assertIsNone(two["loaded"])
        self.assertIsNone(two["received"]["loaded"])



class FileEvidence(TestCase):
    """Only invented files. Compare publication with the observations behind the recorded stop."""

    def checked(self, counts):
        source = Practice()
        imports = [ORIGIN + f"/import-{i}" for i in range(1, len(counts))]
        source.routes[ROOT] = 200, turtle(ROOT, imports)
        for iri in imports:
            source.routes[iri] = 200, turtle(iri)
        with TemporaryDirectory() as folder:
            headers = collect(ROOT, Path(folder), source)
            report = simulated_reader(Path(folder), headers["documents"])
        for entry, (unread, properties) in zip(report["documents"], counts, strict=True):
            entry.update(unparsed=unread, undeclared_annotations=properties)
        if any(n for n, _ in counts):
            report["code"] = "axiom-unparsed"
        elif any(n for _, n in counts):
            report["code"] = "axiom-guessed"
        return evidence.combine(headers, report)

    def test_depth_limit_does_not_blame_an_earlier_failed_parse(self):
        # The isolated pass can carry on after a parse failure. A later nesting
        # failure leaves the same blank count, without an index for the stop.
        first = self.checked([(0, 0)] * 4)
        headers = evidence.reading(first["documents"], reader=evidence.HEADER)
        report = first["owl"]
        report.update(code="axiom-depth", with_imports=False, closure_axioms=None)
        for i in (1, 3):
            report["documents"][i].update(ontology_iri=None, axioms=None, logical_axioms=None,
                                          file_names=None, unparsed=None, guessed=None, guessed_annotations=None)
        current = evidence.combine(headers, report)
        self.assertEqual(evidence.validate(current, ROOT, stored=False), current)
        prior = evidence.combine(headers, report, earlier=True)
        self.assertEqual(evidence.validate(prior, ROOT), prior)
        for check in (current, prior):
            where = evidence.report_location(check, addresses=True)
            self.assertIn("imported file 3", where)
            self.assertNotIn("imported file 1", where)
            self.assertNotIn("does not identify the file", where)
            message = pages.issue_stop(register.pending(30, ROOT, check))
            self.assertNotIn("does not identify the file", message)
            self.assertIn("could not load it", message)
            self.assertIn("Imported file 1", message)
            self.assertIn("Imported file 3", message)

    def test_file_at_another_address_and_the_recorded_words(self):
        # The submitted file and the one at the ontology IRI can have the same counts.
        for count in (5, 14):
            with self.subTest(unread=count):
                current = self.checked([(count, 1)])
                self.assertEqual(current["stop"]["where"],
                                 f"The check read every file and found this in the main file ({ROOT}).")
                self.assertEqual(evidence.validate(current, ROOT, stored=False), current)
                earlier = deepcopy(current)
                earlier["stop"]["where"] = "The check read every file and found this in the submitted file."
                self.assertEqual(evidence.validate(earlier, ROOT), earlier)
                with self.assertRaises(ValueError):
                    evidence.validate(earlier, ROOT, stored=False)
                other = ORIGIN + "/submission"
                wrong = deepcopy(current)
                wrong["stop"]["where"] = current["stop"]["where"].replace(ROOT, other)
                with self.assertRaises(ValueError):
                    evidence.validate(wrong, ROOT)
                submitted = deepcopy(earlier)
                submitted["documents"][0].update(asked=other, sha256="a" * 64)
                item = dict(row(), listed=earlier, latest=earlier, last_successful=earlier,
                            submitted=submitted, alternate=earlier, address=other, listed_address=ROOT,
                            compared_at=earlier["checked_at"], name="Grove", day_added="2026-01-01")
                before = evidence.digest(item)
                for public in (exchange.public_readings(item), exchange.listing(item)):
                    self.assertEqual(public["submitted"]["stop"], submitted["stop"])
                    for key in ("alternate", "listed", "last_successful", "latest"):
                        restored = deepcopy(public[key])
                        findings = restored.pop("limitations")
                        self.assertEqual([f["code"] for f in findings], ["axiom-unparsed", "axiom-guessed"])
                        self.assertEqual(restored["stop"]["where"], current["stop"]["where"])
                        restored["stop"]["where"] = restored["stop"].pop("where_as_recorded")
                        self.assertEqual(evidence.digest(restored), evidence.digest(earlier))
                self.assertEqual(evidence.digest(item), before)

    def test_distinct_actions_follow_their_files(self):
        check = self.checked([(2, 5), (0, 6), (1, 69)])
        item = register.pending(44, ROOT, check)
        for text in (pages.issue_stop(item), Markup(pages.submission(item)).text):
            self.assertIn("each file with unread statements", text)
            self.assertIn("each file with an annotation property in question can check the reader’s interpretation", text)
            self.assertIn("declare the properties", text)
            self.assertIn("6 annotation properties", text)
            self.assertIn("counts do not tell us", text)
        for n in (1, 560):
            single = self.checked([(n, 1)])
            advice = pages.issue_stop(register.pending(45, ROOT, single))
            self.assertIn("check the unread statements", advice)
            self.assertIn("declare the property", advice)

    def test_two_affected_imports_are_named(self):
        check = self.checked([(0, 0), (0, 3), (0, 0), (0, 8)])
        for i in (1, 3):
            self.assertIn(f"imported file {i} ({ORIGIN}/import-{i})", check["stop"]["where"])
        self.assertNotIn("imported file 2", check["stop"]["where"])
        old = deepcopy(check)
        old["stop"]["where"] = "The check read every file and found this in an imported file."
        self.assertEqual(evidence.validate(old, ROOT), old)
        self.assertEqual(evidence.public_reading(old, ROOT), old)
        self.assertEqual(evidence.public_reading(old, ORIGIN + "/form"), old)

    def test_header_stop_keeps_only_the_recorded_address(self):
        source = Practice()
        source.routes[ROOT] = 200, b"<!doctype html><html><title>Page</title></html>"
        with TemporaryDirectory() as folder:
            check = collect(ROOT, Path(folder), source)
        self.assertIn(f"the main file ({ROOT})", check["stop"]["where"])
        self.assertEqual(evidence.validate(check, ROOT, stored=False), check)
        old = deepcopy(check)
        old["stop"]["where"] = "The check stopped while examining the submitted file."
        self.assertEqual(evidence.validate(old, ROOT), old)
        self.assertEqual(evidence.public_reading(old, ROOT + "#fragment"), old)
        self.assertEqual(evidence.public_reading(old, None), old)
        with self.assertRaises(ValueError):
            evidence.validate(old, ROOT, stored=False)
        # A reading loaded from JSON has two distinct copies of this stop.
        old["documents"][0]["stop"] = dict(old["stop"])
        before = evidence.digest(old)
        other = ORIGIN + "/form"
        result = evidence.public_reading(old, other)
        for stop in (result["stop"], result["documents"][0]["stop"]):
            self.assertEqual(stop["where"], check["stop"]["where"])
            self.assertEqual(stop["where_as_recorded"], old["stop"]["where"])
            stop["where"] = stop.pop("where_as_recorded")
        self.assertEqual(evidence.digest(result), before)
        self.assertEqual(evidence.digest(old), before)
        old["documents"][0]["asked"] += "?private"
        result = evidence.public_reading(old, other)
        self.assertIn("query omitted", result["stop"]["where"])
        self.assertNotIn("private", result["documents"][0]["stop"]["where"])
