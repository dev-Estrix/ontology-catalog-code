"""A repeat depends on the check the catalog schedules, even after a record is reopened."""

import json
from unittest import TestCase

from ontology_catalog import evidence, exchange, pages, reading, register
from ontology_catalog.stops import ONLY_TOGETHER, TOGETHER_REMEDY, collection_stop, explain
from tests import test_limits_sets
from tests.practice import ORIGIN, ROOT, Practice, turtle
from tests.test_pages import Markup, row


class WhichCheck(TestCase):
    def test_unreached_listing_keeps_its_daily_check(self):
        check = reading.reading([], stop=explain("run-limit"))
        item = dict(row(), latest=check)
        note, = exchange.public_readings(item)["latest"]["limitations"]
        self.assertEqual(note["where"], "The catalog made no request.")
        self.assertIn("The daily check ended before it asked for this file.", note["cause"])
        self.assertIn("This says nothing about the file or its address.", note["cause"])
        self.assertEqual(note["remedy"], "The listing remains on the schedule for daily checks.")
        self.assertEqual(note["actor"], "Nobody needs to act: the next daily check asks for this file again.")
        text = Markup(pages.listing(item)).text
        for field in ("where", "cause", "remedy", "actor"):
            self.assertIn(note[field], text)

    def test_time_runs_out_at_the_ontology_iri_before_an_import(self):
        source = Practice()
        mirror = ORIGIN + "/mirror"
        source.routes[mirror] = 200, turtle(ROOT)
        submitted = reading.inspect(mirror, source)
        docs = reading.inspect(ROOT, source)["documents"][:1]
        alternate = reading.reading(docs, stop=collection_stop(explain("scope-time"), docs))
        waiting = register.pending(1, mirror, submitted, alternate)
        self.assertEqual(waiting["listed_address"], ROOT)
        self.assertEqual(waiting["latest"], alternate)
        listed = dict(waiting, key="oc-qvr40m47", listed=alternate)
        for item, fields, step, render in (
            (waiting, ("alternate", "latest"), "Review the response times.", pages.submission),
            (listed, ("alternate", "latest", "listed"),
             "Review the response times and schedule another check.", pages.listing),
        ):
            with self.subTest(key=item["key"]):
                saved = json.loads(json.dumps(item))
                self.assertIsNot(saved["latest"], saved["alternate"])
                records = exchange.public_readings(saved)
                for field in fields:
                    note, = records[field]["limitations"]
                    self.assertEqual(note["remedy"], step)
                texts = [Markup(render(saved)).text]
                if not saved["key"]:
                    texts.append(pages.issue_stop(saved))
                for text in texts:
                    self.assertIn(step, text)
                    self.assertEqual(text.count("Review the response times"), text.count(step))

    def test_an_identity_clash_is_not_a_missing_import(self):
        case = test_limits_sets.SetLimits()
        check = case.check("axiom-scope", {case.a: (200, turtle(case.a)), case.b: (200, turtle(case.a))})
        check["owl"]["documents"][0]["unparsed"] = 1
        evidence.validate(check, ROOT, stored=False)
        item = register.pending(1, ROOT, check)
        notes = exchange.public_readings(item)["latest"]["limitations"]
        note, = [n for n in notes if n["code"] == "axiom-unparsed"]
        self.assertRegex(note["remedy"].lower(), r"identit(y|ies)")
        for text in (pages.issue_stop(item), Markup(pages.submission(item)).text, note["remedy"]):
            self.assertIn(note["remedy"].lower(), text.lower())
            self.assertNotIn("which imports were available", text.lower())

    def test_withdrawal_ends_the_schedule_even_after_a_missed_check(self):
        missed = reading.reading([], stop=explain("run-limit"))
        item = dict(row(), latest=missed, status="withdrawn", withdrawn_reason="The address was retired.")
        note, = exchange.public_readings(item)["latest"]["limitations"]
        self.assertEqual(note["remedy"], "The catalog no longer checks this withdrawn listing.")
        for text in (note["remedy"] + " " + note["actor"], Markup(pages.listing(item)).text,
                     Markup(pages.submission(item)).text):
            self.assertNotIn("remains on the schedule", text)
            self.assertNotIn("the next daily check asks", text)
            self.assertIn("no longer checks", text)

    def test_joint_load_failure_after_all_imports_arrived(self):
        case = test_limits_sets.SetLimits()
        check = case.check("axiom-parse", {case.a: (200, turtle(case.a))})
        check["owl"]["documents"][0]["unparsed"] = 1
        evidence.validate(check, ROOT, stored=False)
        item = register.pending(1, ROOT, check)
        notes = exchange.public_readings(item)["latest"]["limitations"]
        self.assertIn(ONLY_TOGETHER, [n["cause"] for n in notes])
        unread, = [n for n in notes if n["code"] == "axiom-unparsed"]
        self.assertEqual(unread["remedy"], TOGETHER_REMEDY)
        for text in (pages.issue_stop(item), Markup(pages.submission(item)).text):
            self.assertIn(TOGETHER_REMEDY, text)
            self.assertNotIn("which imports were available", text)
