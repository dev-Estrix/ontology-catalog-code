"""Old stop locations, the history digest and the actual file that failed."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ontology_catalog import evidence, exchange, groups, reading
from tests.practice import ORIGIN, ROOT, Practice, turtle
from tests.test_evidence import answer


ENTERED = ORIGIN + "/entered.ttl"


def isolated(headers, code, blanks):
    report = answer(headers["documents"])
    report.update(code=code, root_alone=0 not in blanks, with_imports=False, closure_axioms=None)
    for i, doc in enumerate(report["documents"]):
        doc.update(undeclared_annotations=None)
        if i in blanks:
            doc.update(ontology_iri=None, version_iri=None, imports=[], axioms=None, logical_axioms=None,
                       unparsed=None, guessed=None, guessed_annotations=None, file_names=None)
    return report


class RestoreLimits(TestCase):
    @classmethod
    def setUpClass(cls):
        source = Practice()
        imports = [ORIGIN + "/first", ORIGIN + "/second"]
        source.routes[ROOT] = 200, turtle(ROOT, imports)
        for name in imports:
            source.routes[name] = 200, (
                f'<Ontology xmlns="http://www.w3.org/2002/07/owl#" ontologyIRI="{name}"/>').encode()
        cls.headers = reading.inspect(ROOT, source)

    def check_correction(self, old, where):
        self.assertEqual(evidence.validate(old, ROOT), old)
        digest = evidence.digest(old)
        result = evidence.public_reading(old, ENTERED, ROOT)
        self.assertEqual(result["stop"]["where"], where)
        result["stop"]["where"] = result["stop"].pop("where_as_recorded")
        self.assertEqual(evidence.digest(result), digest)
        self.assertEqual(evidence.digest(old), digest)

    def test_later_count_rules_out_the_main_file_for_the_nesting_limit(self):
        for blanks in ([0, 2], [0, 1, 2]):
            with self.subTest(blanks=blanks):
                report = isolated(self.headers, "axiom-depth", blanks)
                old = evidence.combine(self.headers, report, earlier=True)
                self.assertIn("the submitted file", old["stop"]["where"])
                where = evidence.combine(self.headers, report)["stop"]["where"]
                if 1 in blanks:
                    self.assertIn("does not identify the file", where)
                else:
                    self.assertIn("imported file 2", where)
                    self.assertNotIn("main file", where)
                self.check_correction(old, where)

    def test_an_old_cycle_among_imports_excludes_the_main_file(self):
        source = Practice()
        first, second = ORIGIN + "/a", ORIGIN + "/b"
        for address, dependency in ((ROOT, first), (first, second), (second, first)):
            source.routes[address] = 200, turtle(address, [dependency])
        headers = reading.inspect(ROOT, source)
        old = evidence.combine(headers, isolated(headers, "axiom-cycle", []), earlier=True)
        self.assertEqual(evidence.validate(old, ROOT), old)
        row = dict(key="oc-qvr40m47", address=ENTERED, listed_address=ROOT, latest=old)
        public = exchange.public_readings(row)["latest"]
        self.assertEqual(public["stop"]["where_as_recorded"], old["stop"]["where"])
        where = public["stop"]["where"]
        self.assertEqual(where, public["limitations"][0]["where"])
        self.assertNotIn(ROOT, where)
        self.assertIn(first, where)
        self.assertIn(second, where)

    def test_another_address_before_the_first_request(self):
        for field in ("remaining", "deadline"):
            with self.subTest(field=field), TemporaryDirectory() as folder:
                budget = reading.Budget()
                setattr(budget, field, 0)
                check = reading.collect(ROOT, Path(folder), Practice(), budget)
                saved = "The check stopped while examining the submitted file."
                old = dict(check, stop=dict(check["stop"], where=saved))
                self.check_correction(old, "The check stopped before requesting the main file.")
                self.assertEqual(evidence.public_reading(old, ROOT, ROOT), old)
                row = dict(key="oc-qvr40m47", address=ENTERED, listed_address=ROOT, latest=old)
                public = exchange.public_readings(row)["latest"]
                self.assertEqual(public["stop"]["where"], check["stop"]["where"])
                self.assertEqual(public["stop"]["where_as_recorded"], old["stop"]["where"])

    def test_xml_stop_distinguishes_the_failed_import_from_the_unreached_one(self):
        for code, blanks, position, expected in (
                ("axiom-external-xml", [1, 2], 1, [False, None]),
                ("axiom-xml-limit", [0, 2], 2, [None, False])):
            with self.subTest(code=code):
                report = isolated(self.headers, code, blanks)
                report["xml_stop_index"] = position
                check = evidence.combine(self.headers, report)
                self.assertEqual(evidence.validate(check, ROOT, stored=False), check)
                direct = exchange._imports(check)
                self.assertEqual([i["loaded"] for i in direct], expected)
                self.assertEqual([i["received"]["loaded"] for i in direct], expected)
                self.assertEqual([m[4] for m in groups._members(check)], expected)
