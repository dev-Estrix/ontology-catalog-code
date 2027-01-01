"""What the catalog recorded stays readable when its sentences, its readers or its rules change."""

import json
import os
import subprocess
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import evidence, history, register, stops
from ontology_catalog.evidence import digest, load, packed
from tests import test_jobs
from tests.practice import LEAF, ORIGIN, ROOT, turtle
from tests.test_evidence import simulated_reader


def partly(folder, documents):
    report = simulated_reader(folder, documents)
    report["documents"][0].update(unparsed=1, unparsed_examples=["a term"])
    return dict(report, code="axiom-unparsed")


def slow(folder, documents):
    raise subprocess.TimeoutExpired("reader", 90)


class StoredReadings(TestCase):
    # The steps of the hosted jobs, without the tests that stand beside them.
    setUp, command, prepare, submit, approve, site = (getattr(test_jobs.Jobs, name) for name in (
        "setUp", "command", "prepare", "submit", "approve", "site"))

    def test_stored_readings_survive_new_words_releases_and_rules(self):
        self.submit(reader=partly)
        key = self.approve()
        self.submit(None, reader=slow)
        self.submit(None, reader=partly)
        folder = self.data / "readings" / key
        stored = {path: path.read_bytes() for path in folder.iterdir()}
        line = (self.data / "history" / f"{key}.jsonl").read_text().splitlines()[1]
        self.assertNotIn(stops.explain("axiom-time")["cause"], line)
        words = dict.fromkeys(("axiom-time", "axiom-unparsed"), ("A clearer cause.", "A clearer step.", "Nobody needs to act."))
        for name, change in (
            ("words", patch.dict(stops._STOPS, words)),
            ("release", patch.dict(evidence.READER, release="2.0.0")),
            ("rule", patch("ontology_catalog.checks._iri", side_effect=ValueError)),
            *((f"{module.__name__} judges {answer}", patch.object(module, "successful", return_value=answer))
              for module in (history, register) for answer in (True, False)),
            ("retired codes", patch.dict(stops._STOPS, clear=True)),
        ):
            with self.subTest(change=name), change:
                row = register.active(self.records, self.data)[key]
                index = load(self.site(name.replace(" ", "-")) / "api/v1/index.json")
                self.assertEqual((index["practice_count"], index["unavailable_submissions"]), (1, []))
                self.assertEqual(stored, {path: path.read_bytes() for path in folder.iterdir()})
                if name == "words":
                    self.assertEqual(row["history"][1]["reason"], "A clearer cause.")
                if name in ("words", "release"):
                    self.assertEqual(self.submit(None, reader=partly)["checked"], 1)
                    stored = {path: path.read_bytes() for path in folder.iterdir()}
        self.assertEqual(len(register.active(self.records, self.data)[key]["history"]), 5)

    def test_line_of_the_first_version_is_read_with_the_present_sentence(self):
        self.submit()
        key = self.approve()
        del self.source.routes[ROOT]
        self.submit(None)
        path = self.data / "history" / f"{key}.jsonl"
        first, second = map(json.loads, path.read_text().splitlines())
        # Recreate the original event format, including the original chain links.
        first.pop("imports")
        first["reason"] = None
        first["event_sha256"] = digest({k: v for k, v in first.items() if k != "event_sha256"})
        second.pop("imports")
        second["previous_sha256"] = first["event_sha256"]
        second["reason"] = "The words of that day."
        second["event_sha256"] = digest({k: v for k, v in second.items() if k != "event_sha256"})
        path.write_bytes(packed(first) + b"\n" + packed(second) + b"\n")
        original = path.read_bytes()
        row = register.active(self.records, self.data)[key]
        self.assertIn("HTTP 404", row["history"][1]["reason"])
        self.submit(None)
        self.assertTrue(path.read_bytes().startswith(original))
        self.assertIn(b"The words of that day.", path.read_bytes())
        self.assertEqual(len(register.active(self.records, self.data)[key]["history"]), 3)

    def refused(self, path, value):
        with self.subTest(path=path.name):
            original = path.read_bytes()
            path.write_bytes(value if type(value) is bytes else packed(value) + b"\n")
            with self.assertRaises(ValueError):
                register.active(self.records, self.data)
            path.write_bytes(original)
            self.assertTrue(register.active(self.records, self.data))

    def test_altered_reading_or_history_is_refused(self):
        self.submit()
        key = self.approve()
        self.submit(None)
        folder, submission = self.data / "readings" / key, self.data / "submissions/1.json"
        for name in ("listed", "last-successful", "latest"):
            self.refused(folder / f"{name}.json", dict(load(folder / f"{name}.json"), title="Another title"))
        path = self.data / "history" / f"{key}.jsonl"
        for old, new in ((b'"read":true', b'"read":false'), (b'"imported":false', b'"imported":true'), (b'"complete"', b'"refused"')):
            self.refused(path, path.read_bytes().replace(old, new, 1))
        row = load(submission)
        self.refused(submission, dict(row, listed=dict(row["listed"], title="Another title")))
        self.refused(submission, dict(row, decision=dict(row["decision"], reading="0" * 64)))
        # Another reading of the same history cannot stand in for the last successful one.
        self.source.routes[LEAF] = 200, turtle(LEAF, version=LEAF + "/v2")
        self.submit(None)
        self.refused(folder / "last-successful.json", load(folder / "listed.json"))
        del self.source.routes[LEAF]
        self.submit(None)
        for name in ("latest", "listed"):
            self.refused(folder / "last-successful.json", load(folder / f"{name}.json"))
        self.refused(folder / "last-successful.json", dict(load(folder / "last-successful.json"), title="Another title"))

    def test_check_that_was_not_read_then_does_not_replace_a_fuller_reading(self):
        self.submit()
        key = self.approve()
        self.source.routes[LEAF] = 200, turtle(LEAF, version=LEAF + "/v2")
        with patch.object(history, "successful", return_value=False), patch.object(register, "successful", return_value=False):
            self.submit(None, reader=partly)
        self.assertIsNone(self.approve())
        self.assertIn("read less of the same main file", self.reply.read_text())
        self.assertTrue(register.active(self.records, self.data))
        self.submit(None)
        self.assertEqual(self.approve(), key)
        self.assertTrue(register.active(self.records, self.data))

    def test_identifier_of_one_listing_can_be_the_address_of_another(self):
        name = ORIGIN + "/name"
        self.source.routes = {ROOT: (200, turtle(name)), name: (200, b"@prefix : <#> . :a a :b .")}
        self.submit()
        self.submit(2, name)
        self.assertTrue(self.approve() and self.approve(2, name))
        rows = register.active(self.records, self.data).values()
        self.assertEqual(sorted((r["listed"]["ontology_iri"] or "none", r["listed_address"]) for r in rows),
                         [(name, ROOT), ("none", name)])

    def test_new_decision_needs_a_reading_that_the_present_program_accepts(self):
        self.submit()
        with patch.dict(evidence.READER, release="2.0.0"):
            self.assertIsNone(self.approve())
            self.assertIn("Start a new check", self.reply.read_text())
            with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
                self.assertEqual(self.submit()["checked"], 1)
            self.assertTrue(self.approve())
