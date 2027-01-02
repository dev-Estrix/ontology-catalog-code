"""The actor follows the actual request. Historical advice stays in the saved stop."""

from copy import deepcopy
from unittest import TestCase

from ontology_catalog import exchange, pages, reading
from ontology_catalog.stops import explain
from tests.practice import ORIGIN, ROOT, Practice


class CheckAdvice(TestCase):
    def test_page_and_list_name_publisher_for_a_web_page_at_an_unentered_address(self):
        source = Practice()
        source.routes[ROOT] = 200, b"<!doctype html><html><title>Page</title></html>"
        check = reading.inspect(ROOT, source)
        saved = deepcopy(check)
        entered = ORIGIN + "/entered"
        submitted = dict(ontology_iri=ORIGIN + "/other")
        for field, values in (("alternate", dict(submitted=submitted, listed_address=entered)),
                              ("latest", dict(moves=[dict(first_check=2)], listed_address=ROOT,
                                              last_successful=None, listed=dict(check, **submitted)))):
            with self.subTest(field=field):
                row = dict(values, key="oc-qvr40m47", address=entered, **{field: check})
                note, = exchange.public_readings(row)[field]["limitations"]
                self.assertIn("publisher", note["actor"])
                self.assertIn("publisher", note["remedy"])
                self.assertNotIn("submitter", str(note))
                self.assertIn(note["remedy"], pages._stop_text(check["stop"], row=row, reading=check))
                self.assertEqual(check, saved)
        direct = exchange.public_readings(dict(address=ROOT, submitted=check))
        self.assertIn("submitter", direct["submitted"]["limitations"][0]["actor"])

    def test_no_request_at_an_ontology_iri_with_a_query(self):
        check = reading.reading([], stop=explain("address-query"))
        row = dict(address=ROOT, submitted=dict(ontology_iri=ROOT + "?q"), alternate=check)
        note, = exchange.public_readings(row)["alternate"]["limitations"]
        self.assertIn("Nobody needs to act", note["actor"])
        self.assertNotIn("submitter", str(note))

    def test_a_pause_requires_no_action_and_only_a_listing_gets_a_scheduled_retry(self):
        check = reading.reading([], stop=explain("retry-later"))
        for key in ("oc-qvr40m47", None):
            row = dict(address=ROOT, key=key, latest=check)
            public = exchange.public_readings(row)["latest"]
            note, = public["limitations"]
            self.assertIn("Nobody needs to act", note["actor"])
            self.assertIn("server", note["actor"])
            self.assertEqual("catalog will check again" in note["remedy"], bool(key))
            self.assertEqual(public["stop"], check["stop"])

    def test_interrupted_run_has_no_known_timeout_and_needs_no_action(self):
        check = reading.reading([], stop=explain("run-limit"))
        saved = deepcopy(check)
        row = dict(address=ROOT, latest=check)
        public = exchange.public_readings(row)["latest"]
        note, = public["limitations"]
        self.assertEqual(note["where"], "The catalog made no request.")
        self.assertEqual(note["cause"], "The daily check ended before it asked for this file. "
                                        "This says nothing about the file or its address.")
        self.assertIn("Nobody needs to act", note["actor"])
        text = pages._stop_text(check["stop"], row=row, reading=check)
        for key in ("where", "cause", "remedy", "actor"):
            self.assertIn(note[key], text)
        self.assertEqual(saved, check)
        self.assertEqual(saved["stop"], public["stop"])

    def test_separate_check_uses_one_step_across_the_page_answer_and_list(self):
        from tests.test_limits_sets import SetLimits

        empty = SetLimits().check("empty-ontology", {})
        empty["stop"]["where"] = "The check stopped before a file arrived."
        refused = reading.reading([], stop=explain("address-not-accepted", detail={"rule": "scheme"}))
        refused["address_rule"] = "scheme"
        for check, step, who in (
                (reading.reading([], stop=explain("scope-time")), "Review the response times.", "maintainers"),
                (empty, "intended to contain only a header", "curator"),
                (refused, "not an error in the ontology", "Nobody needs to act")):
            with self.subTest(code=check["stop"]["code"]):
                row = dict(address=ROOT, listed_address=ROOT, key="oc-qvr40m47",
                           submitted=dict(ontology_iri="urn:x:y" if check is refused else ORIGIN), alternate=check)
                note, = exchange.public_readings(row)["alternate"]["limitations"]
                self.assertIn(step, note["remedy"])
                self.assertIn(who, note["actor"])
                for text in (pages.separate_result(row), pages._stop_text(check["stop"], row=row, reading=check)):
                    self.assertIn(note["remedy"], text)
                    self.assertIn(note["actor"], text)
                    self.assertNotIn("schedule another check", text)

    def test_import_seen_by_the_axiom_reader_alone_and_a_complete_cycle(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from ontology_catalog import evidence, register
        from tests.practice import LEAF, turtle
        from tests.test_evidence import answer
        from tests.test_pages import Markup

        for index, cycle in ((0, False), (1, False), (1, True)):
            with self.subTest(index=index, cycle=cycle), TemporaryDirectory() as folder:
                source = Practice()
                source.routes[ROOT] = 200, turtle(ROOT, [LEAF] if index else [])
                source.routes[LEAF] = 200, turtle(LEAF, [ROOT] if cycle else [])
                headers = reading.collect(ROOT, Path(folder), source)
                report = answer(headers["documents"])
                report.update(code="axiom-cycle" if cycle else "axiom-scope", with_imports=False, closure_axioms=None)
                for doc in report["documents"]:
                    doc["undeclared_annotations"] = None
                report["documents"][index]["unparsed"] = 1
                if not cycle:
                    report["documents"][index]["imports"] = [ORIGIN + "/other"]
                check = evidence.combine(headers, report)
                evidence.validate(check, ROOT, stored=False)
                row = register.pending(12, ROOT, check)
                note, = [n for n in pages.limitations(check, row) if n["code"] == "axiom-unparsed"]
                self.assertEqual(note["document_index"], index)
                for text in (pages.issue_stop(row), Markup(pages.submission(row)).text, str(note)):
                    self.assertIn("this file alone, without its imports", text)
                    self.assertNotIn("can check the unread statements", text)
                    if cycle:
                        self.assertIn("support for cyclic imports", text)
                        self.assertNotIn("which imports were available", text)
