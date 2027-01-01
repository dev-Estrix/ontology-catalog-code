"""An internally consistent summary still needs the facts it describes."""

from copy import deepcopy
from datetime import datetime, timedelta
from unittest import TestCase

from ontology_catalog import evidence
from ontology_catalog.reading import inspect, reading
from ontology_catalog.stops import explain
from tests.practice import LEAF, ROOT, Practice
from tests.test_evidence import answer


class EvidenceBoundaries(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.headers = inspect(ROOT, Practice())
        cls.good = evidence.combine(cls.headers, answer(cls.headers["documents"]))
        source = Practice()
        del source.routes[LEAF]
        cls.missing = inspect(ROOT, source)

    def test_reference_cases(self):
        self.assertEqual(evidence.validate(self.good, ROOT)["outcome"], "complete")
        missing = evidence.validate(self.missing, ROOT)
        self.assertEqual(missing["stop"]["code"], "status-not-200")
        self.assertEqual(missing["documents"][-1]["status"], 404)

    def test_result_predates_last_transfer(self):
        for original in (self.good, self.missing):
            end = datetime.fromisoformat(original["documents"][-1]["finished"])
            earlier = (end - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            with self.subTest(outcome=original["outcome"]), self.assertRaises(ValueError):
                evidence.validate(dict(original, checked_at=earlier), ROOT)

    def test_scope_count_bounds(self):
        for total in (0, 3):
            changed = deepcopy(self.good)
            changed["owl"]["closure_axioms"] = total
            with self.subTest(total=total), self.assertRaises(ValueError):
                evidence.validate(changed, ROOT)

    def test_scope_loaded_despite_scope_stop(self):
        changed = deepcopy(self.good)
        changed["owl"]["code"] = "axiom-scope"
        changed.update(outcome="incomplete", stop=explain("axiom-scope"))
        with self.assertRaises(ValueError):
            evidence.validate(changed, ROOT)

    def test_scope_cannot_include_an_unavailable_import(self):
        # The header declares one import. Its transfer stopped before any
        # bytes reached the second reader. Only the root could be supplied.
        report = answer(self.missing["documents"][:1])
        with self.assertRaises(ValueError):
            evidence.validate(evidence.combine(self.missing, report), ROOT)

    def test_root_cannot_report_counts_if_it_never_loaded(self):
        changed = deepcopy(self.good)
        changed["owl"].update(code="axiom-parse", root_alone=False,
                              with_imports=False, closure_axioms=None)
        for row in changed["owl"]["documents"]:
            row["undeclared_annotations"] = None
        changed.update(outcome="incomplete", stop=explain("axiom-parse"))
        with self.assertRaises(ValueError):
            evidence.validate(changed, ROOT)

    def test_diagnosis_requires_a_count(self):
        for code in ("axiom-unparsed", "axiom-guessed"):
            changed = deepcopy(self.good)
            changed["owl"]["code"] = code
            changed.update(outcome="incomplete", stop=explain(code))
            with self.subTest(code=code), self.assertRaises(ValueError):
                evidence.validate(changed, ROOT)

    def test_stop_requires_corresponding_transfer_stage(self):
        for code in ("body-cut", "host-not-found", "tls-failed"):
            changed = dict(self.missing, stop=explain(code, imported=True))
            with self.subTest(code=code), self.assertRaises(ValueError):
                evidence.validate(changed, ROOT)

    def test_scope_cannot_stop_after_all_imports_were_read(self):
        for code in ("import-limit", "scope-time", "retry-later"):
            changed = reading(self.headers["documents"], reader=evidence.HEADER,
                              stop=explain(code, imported=True))
            with self.subTest(code=code), self.assertRaises(ValueError):
                evidence.validate(changed, ROOT)

    def test_header_missing_but_version_and_imports_claimed(self):
        changed = deepcopy(self.good)
        changed["ontology_iri"] = None
        changed["documents"][0]["ontology_iri"] = None
        changed["owl"]["documents"][0]["ontology_iri"] = None
        with self.assertRaises(ValueError):
            evidence.validate(changed, ROOT)

    def test_no_local_file_in_title(self):
        changed = deepcopy(self.good)
        for row in (changed, changed["documents"][0]):
            row.update(title="file:" + ROOT.removeprefix("http:"),
                       title_property="http://purl.org/dc/terms/title")
        with self.assertRaises(ValueError):
            evidence.validate(changed, ROOT)

    def test_reader_disagreement_cannot_introduce_user_information(self):
        changed = deepcopy(self.good)
        changed["owl"]["documents"][0]["ontology_iri"] = "https://example.org@other.example.org"
        changed.update(outcome="incomplete", stop=explain("reader-disagreement"))
        with self.assertRaises(ValueError):
            evidence.validate(changed, ROOT)

    def test_repeated_imports_in_the_structural_report(self):
        changed = deepcopy(self.good)
        changed["owl"]["documents"][0]["imports"] = [LEAF, LEAF]
        changed.update(outcome="incomplete", stop=explain("reader-disagreement"))
        with self.assertRaises(ValueError):
            evidence.validate(changed, ROOT)

    def test_fixed_title_provenance(self):
        changed = deepcopy(self.good)
        for row in (changed, changed["documents"][0]):
            row.update(title="Grove", title_property="urn:unexpected")
        with self.assertRaises(ValueError):
            evidence.validate(changed, ROOT)

    def test_metadata_unavailable_as_a_unit(self):
        changed = deepcopy(self.good)
        changed["owl"]["documents"][0].update(guessed=1, guessed_annotations=None)
        with self.assertRaises(ValueError):
            evidence.validate(changed, ROOT)

    def test_closed_structural_fields(self):
        changed = deepcopy(self.good)
        changed["owl"]["documents"][0]["another_count"] = 15
        with self.assertRaises(ValueError):
            evidence.validate(changed, ROOT)
