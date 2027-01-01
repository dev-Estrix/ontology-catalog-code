"""Withdrawal leaves the evidence and identifiers in place in both trees."""

import os
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import catalog, evidence, reading, register
from ontology_catalog.files import save
from tests.practice import LEAF, ROOT, Practice, turtle
from tests.test_evidence import answer


class WithdrawalTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.data, self.records = self.folder / "data", self.folder / "catalog"
        self.records.mkdir()
        copyfile(catalog.ROOT / "catalog/november-keys.json", self.records / "november-keys.json")
        self.comment = self.folder / "reply"
        env = patch.dict(os.environ, GITHUB_RUN_ID="317", GITHUB_RUN_ATTEMPT="1")
        env.start()
        self.addCleanup(env.stop)
        self.key = self.listing(1, ROOT)
        self.main = self.records / "ontologies" / f"{self.key}.json"
        self.submission = self.data / "submissions/1.json"

    def listing(self, number, address):
        source = Practice()
        source.routes[address] = 200, turtle(ROOT)
        headers = reading.inspect(address, source)
        checked = evidence.combine(headers, answer(headers["documents"]))
        row = register.pending(number, address, checked)
        save(self.data / "submissions" / f"{number}.json", row)
        return register.approve(number, address, self.records, self.data, self.comment, None)["listed"]

    def snapshot(self):
        return {p: p.read_bytes() for tree in (self.records, self.data) for p in tree.rglob("*") if p.is_file()}

    def withdraw(self):
        return register.withdraw(self.key, "retired", self.records, self.data)

    def test_keeps_the_original_decision_and_all_checks(self):
        row = register.active(self.records, self.data)[self.key]
        source = Practice()
        source.routes.pop(ROOT)
        register.recheck(self.data, row, reading.inspect(ROOT, source))
        before = self.snapshot()
        result = self.withdraw()
        self.assertEqual(result, {"key": self.key, "status": "withdrawn", "reason": "retired"})
        after = self.snapshot()
        self.assertEqual(before.keys(), after.keys())
        self.assertEqual({p for p in before if before[p] != after[p]}, {self.submission, self.main})
        for path in (self.submission, self.main):
            self.assertEqual(evidence.load(path), dict(evidence.decode(before[path]), status="withdrawn",
                             withdrawal_code="retired"))
        with patch.dict(register.WITHDRAWAL_REASONS, retired="Clearer words."):
            self.assertEqual(register.active(self.records, self.data)[self.key]["withdrawn_reason"], "Clearer words.")
        kept = register.active(self.records, self.data)[self.key]
        self.assertEqual(kept["withdrawn_reason"], register.WITHDRAWAL_REASONS["retired"])
        self.assertEqual(kept["decision"], row["decision"])
        self.assertEqual(len(kept["history"]), 2)
        self.assertEqual(kept["latest"]["stop"]["code"], "status-not-200")
        self.assertEqual(self.withdraw(), result)
        self.assertEqual(after, self.snapshot())

    def test_no_reactivation_by_old_check_replayed_label_or_new_address(self):
        stale = register.active(self.records, self.data)[self.key]
        self.withdraw()
        before = self.snapshot()
        with self.assertRaises(ValueError):
            register.recheck(self.data, stale, stale["latest"])
        for event in ("317", "318"):
            with patch.dict(os.environ, GITHUB_RUN_ID=event):
                result = register.approve(1, ROOT, self.records, self.data, self.comment, None)
                self.assertIsNone(result["listed"])
                self.assertIn("withdrawn", self.comment.read_text())
        self.assertEqual(before, self.snapshot())
        self.assertIsNone(self.listing(2, LEAF))
        self.assertEqual(set(register.active(self.records, self.data)), {self.key})
        self.assertIn(f"The ontology IRI is that of the listing at #1 ({self.key}, withdrawn).", self.comment.read_text())
        self.assertIsNone(catalog.submissions(self.data)[2]["duplicate_of"])

    def test_note_of_a_duplicate_ends_with_the_listing_that_it_names(self):
        self.assertIsNone(self.listing(2, LEAF))
        self.assertEqual(catalog.submissions(self.data)[2]["duplicate_of"], 1)
        for withdrawn in (False, True):
            if withdrawn:
                self.withdraw()
            result = register.approve(2, LEAF, self.records, self.data, self.comment, None)
            self.assertIsNone(result["listed"])
            self.assertEqual("marked as a duplicate of submission #1" in self.comment.read_text(), not withdrawn)
            self.assertEqual(f"#1 ({self.key}, withdrawn)" in self.comment.read_text(), withdrawn)

    def test_unknown_or_changed_reason_and_tampering(self):
        before = self.snapshot()
        for key, reason in ((self.key, "free text"), ("unknown", "rights")):
            with self.assertRaises(ValueError):
                register.withdraw(key, reason, self.records, self.data)
        self.assertEqual(before, self.snapshot())
        self.withdraw()
        after = self.snapshot()
        with self.assertRaises(ValueError):
            register.withdraw(self.key, "rights", self.records, self.data)
        self.assertEqual(after, self.snapshot())
        self.main.write_bytes(before[self.main])
        with self.assertRaises(ValueError):
            register.active(self.records, self.data, repair=1)
        for path in (self.main, self.submission):
            save(path, dict(evidence.decode(after[path]), withdrawn_reason="free text"))
        with self.assertRaises(ValueError):
            register.active(self.records, self.data)

    def test_free_text_never_stands_in_for_a_reason(self):
        for step in ("listed", "withdrawn"):
            with self.subTest(step=step):
                original = self.submission.read_bytes()
                save(self.submission, dict(evidence.decode(original), withdrawn_reason="free text"))
                with self.assertRaises(ValueError):
                    register.active(self.records, self.data)
                self.submission.write_bytes(original)
                self.withdraw()

    def test_second_write_failure_restores_original_submission(self):
        before = self.snapshot()

        def interrupted(path, value):
            if path == self.main:
                raise OSError
            save(path, value)

        with patch.object(register, "save", interrupted), self.assertRaises(OSError):
            self.withdraw()
        self.assertEqual(before, self.snapshot())


class PracticePaths(TestCase):
    def test_site_directory(self):
        base = "https://catalog.example/collection"
        with patch.dict(os.environ, CATALOG_BASE_URL=base):
            for suffix in ("/practice/new.ttl", "/practice/set/other.rdf#top"):
                self.assertTrue(register.practice(base + suffix))
            for suffix in ("/practices/new.ttl", "/practice/../other", "/practice/%2E%2E/other",
                           "/practice/other?copy=1"):
                self.assertFalse(register.practice(base + suffix))
            self.assertFalse(register.practice("https://other.example/collection/practice/new.ttl"))
