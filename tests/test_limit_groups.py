"""A location names only the files involved. Independent findings stay separate."""

from unittest import TestCase

from ontology_catalog import evidence, exchange, pages, register
from tests import test_limits_sets
from tests.practice import ROOT, turtle
from tests.test_pages import Markup


class JointLimits(TestCase):
    check = test_limits_sets.SetLimits.check
    a, b, c, d, e = (getattr(test_limits_sets.SetLimits, name) for name in "abcde")

    def test_only_the_clashing_or_cyclic_files_enter_a_new_reading(self):
        for code, files in (
            ("axiom-cycle", {self.b: (200, turtle(self.b, [self.c])), self.c: (200, turtle(self.c, [self.b]))}),
            ("axiom-scope", {self.b: (200, turtle(self.b)), self.c: (200, turtle(self.b))}),
        ):
            with self.subTest(code=code):
                check = self.check(code, {self.a: (200, turtle(self.a)), **files})
                current = check["stop"]["where"]
                self.assertNotIn(ROOT, current)
                self.assertNotIn(self.a, current)
                self.assertIn(self.b, current)
                self.assertIn(self.c, current)
                public = exchange.public_readings(register.pending(1, ROOT, check))["latest"]
                self.assertEqual(public["stop"], check["stop"])
                self.assertEqual(current, public["limitations"][0]["where"])
                self.assertEqual(current, evidence.report_location(check, addresses=True))
                # The intermediate form named every file. Verify its exact words only on readback.
                broad = evidence.finding_where(range(4), check["documents"], all_read=False)
                old = dict(check, stop=dict(check["stop"], where=broad))
                self.assertEqual(evidence.validate(old, ROOT), old)
                with self.assertRaises(ValueError):
                    evidence.validate(old, ROOT, stored=False)
                with self.assertRaises(ValueError):
                    evidence.validate(dict(old, stop=dict(old["stop"], where=broad + " ")), ROOT)
                digest = evidence.digest(old)
                published = exchange.public_readings(register.pending(1, ROOT, old))["latest"]
                self.assertEqual(published["stop"], evidence.public_reading(old, ROOT)["stop"])
                self.assertEqual(published["stop"]["where"], current)
                self.assertEqual(published["stop"]["where_as_recorded"], broad)
                published["stop"]["where"] = published["stop"].pop("where_as_recorded")
                del published["limitations"]
                self.assertEqual(evidence.digest(published), digest)
                self.assertEqual(evidence.digest(old), digest)

    def test_two_groups_with_or_without_an_unrelated_transfer_stop(self):
        # An edge from the first cycle into the second does not make them one cycle.
        cycles = {self.a: (200, turtle(self.a, [self.c])), self.c: (200, turtle(self.c, [self.a, self.b])),
                  self.b: (200, turtle(self.b, [self.d])), self.d: (200, turtle(self.d, [self.b]))}
        clashes = {name: (200, turtle(self.a, version=self.b if name in (self.b, self.d) else None))
                   for name in (self.a, self.b, self.c, self.d)}
        for code, routes in (("axiom-cycle", cycles), ("axiom-scope", clashes)):
            for missing in (False, True):
                with self.subTest(code=code, missing=missing):
                    check = self.check(code, {**routes, self.e: (404, b"") if missing else (200, turtle(self.e))})
                    waiting = register.pending(1, ROOT, check)
                    public = exchange.public_readings(waiting)["latest"]
                    notes = [item for item in public["limitations"] if item["code"] == code]
                    self.assertEqual(len(notes), 2)
                    for note, addresses in zip(notes, ((self.a, self.c), (self.b, self.d)), strict=True):
                        self.assertIsNone(note["document_index"])
                        self.assertIsNone(note["asked"])
                        for address in (ROOT, *routes, self.e):
                            self.assertEqual(address in note["where"], address in addresses)
                    if not missing:
                        self.assertEqual(check["stop"]["where"], " ".join(note["where"] for note in notes))
                    if code == "axiom-scope":
                        self.assertIn("no version IRI", notes[0]["cause"])
                        self.assertNotIn("and version IRI", notes[0]["cause"])
                        self.assertIn("and version IRI", notes[1]["cause"])
                        self.assertNotIn("no version IRI", notes[1]["cause"])
                    for text in (pages.issue_stop(waiting), Markup(pages.submission(waiting)).text):
                        for note in notes:
                            self.assertIn(note["cause"], text)
                        if not missing:
                            self.assertIn("imported file 1 and imported file 3", text)
                            self.assertIn("imported file 2 and imported file 4", text)
