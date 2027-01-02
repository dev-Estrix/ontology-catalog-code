"""Evidence from a stopped check, including imports without an axiom count."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ontology_catalog import evidence, exchange, groups, reading
from tests.practice import ORIGIN, ROOT, Practice, turtle
from tests.test_evidence import answer


class WalkPositions(TestCase):
    def test_old_limits_before_the_first_request_reopen_with_the_exact_saved_sentence(self):
        for field in ("remaining", "deadline"):
            with self.subTest(field=field), TemporaryDirectory() as folder:
                budget = reading.Budget()
                setattr(budget, field, 0)
                current = reading.collect(ROOT, Path(folder), Practice(), budget)
                self.assertEqual(current["documents"], [])
                self.assertEqual(evidence.validate(current, ROOT, stored=False), current)
                before = dict(current["stop"], where="The check stopped while examining the submitted file.")
                old = dict(current, stop=before)
                self.assertEqual(evidence.validate(old, ROOT), old)
                with self.assertRaises(ValueError):
                    evidence.validate(old, ROOT, stored=False)
                with self.assertRaises(ValueError):
                    evidence.validate(dict(old, stop=dict(before, actor="Someone else")), ROOT)

    def stopped(self, headers, code, blanks, xml_index=None):
        report = answer([d for d in headers["documents"] if d["syntax"]])
        report.update(with_imports=False, closure_axioms=None, code=code)
        if xml_index is not None:
            report["xml_stop_index"] = xml_index
        for i, doc in enumerate(report["documents"]):
            doc.update(undeclared_annotations=None)
            if i in blanks:
                doc.update(ontology_iri=None, version_iri=None, imports=[], axioms=None, logical_axioms=None,
                           file_names=None, unparsed=None, guessed=None, guessed_annotations=None)
        check = evidence.combine(headers, report)
        self.assertEqual(evidence.validate(check, ROOT, stored=False), check)
        return check

    def assert_loads(self, check, expected):
        direct = exchange._imports(check)
        self.assertEqual([d["loaded"] for d in direct], expected)
        self.assertEqual([d["received"]["loaded"] for d in direct], expected)
        self.assertEqual([member[4] for member in groups._members(check)], expected)

    def test_missing_count_identifies_a_parse_failure_only_in_an_isolated_pass(self):
        headers = reading.inspect(ROOT, Practice())
        self.assert_loads(self.stopped(headers, "axiom-parse", [1]), [False])
        self.assert_loads(self.stopped(headers, "axiom-parse", []), [None])

    def test_earlier_parse_failures_and_unreached_files_follow_the_report_positions(self):
        imports = [f"{ORIGIN}/i{n}" for n in range(1, 6)]
        source = Practice()
        source.routes[ROOT] = 200, turtle(ROOT, imports)
        source.routes[imports[0]] = 200, b"<!doctype html><html><title>Page</title></html>"
        for name in imports[1:]:
            source.routes[name] = 200, (
                f'<Ontology xmlns="http://www.w3.org/2002/07/owl#" ontologyIRI="{name}"/>').encode()
        headers = reading.inspect(ROOT, source)
        for code, xml_index in (("axiom-depth", None), ("axiom-xml-limit", 3)):
            with self.subTest(code=code):
                check = self.stopped(headers, code, [1, 3, 4], xml_index)
                self.assertEqual(check["document_indices"], [0, 2, 3, 4, 5])
                self.assertEqual(evidence.parse_failures(check["owl"]), [1])
                self.assert_loads(check, [False, False, None, False if xml_index else None, None])
                if code == "axiom-depth":
                    self.assertEqual(evidence.affected(code, check["owl"], headers["documents"]), [3, 4])
