"""The listed files, the last complete check and the newest attempt can differ."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import evidence, history
from ontology_catalog.reading import inspect
from tests.practice import LEAF, ROOT, Practice
from tests.test_evidence import answer


class HistoryTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "history" / "entry.jsonl"
        headers = inspect(ROOT, Practice())
        self.listed = evidence.combine(headers, answer(headers["documents"]))

    def test_distinct_checks_with_unchanged_files(self):
        self.assertEqual(history.load_history(self.path), [])
        history.append(self.path, self.listed)
        original = self.path.read_bytes()
        later = dict(self.listed, checked_at="2099-02-01T14:10:00Z")
        history.append(self.path, later)
        history.append(self.path, later)
        self.assertTrue(self.path.read_bytes().startswith(original))
        rows = history.load_history(self.path)
        self.assertEqual([r["ordinal"] for r in rows], [1, 2, 3])
        self.assertIsNone(rows[0]["previous_sha256"])
        self.assertEqual(rows[1]["previous_sha256"], rows[0]["event_sha256"])
        self.assertFalse(history.matches(rows[-1], self.listed))
        self.assertTrue(history.matches(rows[-1], later))
        self.assertNotIn("documents", rows[0])
        self.assertNotIn("owl", rows[0])
        self.assertEqual(history.project(self.listed, later, later), "unchanged")

    def test_address_and_content_changes_survive_a_later_stop(self):
        for index, changed in ((0, "root"), (1, "imports")):
            for field, expected in (("answered", "address"), ("sha256", changed)):
                with self.subTest(index=index, field=field):
                    other = deepcopy(self.listed)
                    document = other["documents"][index]
                    document[field] = document[field] + "/new" if field == "answered" else "0" * 64
                    self.assertEqual(history.project(self.listed, None, other), expected)
                    self.assertEqual(history.project(self.listed, other, evidence.fault()), expected)
        self.assertIsNone(history.project(self.listed, None, evidence.fault()))

    def test_byte_changes_take_precedence_over_moves(self):
        changed = deepcopy(self.listed)
        changed["documents"][0]["answered"] += "/new"
        changed["documents"][1]["sha256"] = "0" * 64
        self.assertEqual(history.project(self.listed, None, changed), "imports")
        changed["documents"][0]["sha256"] = "1" * 64
        self.assertEqual(history.project(self.listed, None, changed), "root")

    def test_version_and_base(self):
        changed = deepcopy(self.listed)
        changed["version_iri"] = ROOT + "/v2"
        self.assertEqual(history.project(self.listed, None, changed), "root")
        changed["documents"][0]["answered"] += "/new"
        self.assertEqual(history.project(self.listed, None, changed), "address")

    def test_identity_alert_applies_even_when_check_stops(self):
        changed = dict(evidence.fault(), ontology_iri=LEAF)
        self.assertEqual(history.project(self.listed, self.listed, changed), "identity")
        unnamed = dict(self.listed, ontology_iri=None)
        self.assertEqual(history.project(self.listed, self.listed, unnamed), "identity-missing")
        self.assertEqual(history.project(unnamed, unnamed, unnamed), "unchanged")
        self.assertEqual(history.project(unnamed, unnamed, self.listed), "identity")

    def test_missing_import(self):
        fixture = Practice()
        fixture.routes.pop(LEAF)
        stopped = inspect(ROOT, fixture)
        history.append(self.path, stopped)
        event, = history.load_history(self.path)
        self.assertEqual(event["code"], "status-not-200")
        self.assertTrue(event["received"])
        self.assertFalse(event["read"])
        self.assertTrue(event["imported"])
        self.assertIn("HTTP 404", event["reason"])
        self.assertIsNone(event["fingerprint"])
        self.assertEqual(event["root_sha256"], stopped["documents"][0]["sha256"])
        stopped["stop"]["cause"] = "untrusted"
        with self.assertRaises(ValueError):
            history.append(self.path, stopped)
        self.assertEqual(history.load_history(self.path), [event])

    def test_broken_history(self):
        history.append(self.path, self.listed)
        history.append(self.path, self.listed)
        first, second = self.path.read_bytes().splitlines(keepends=True)
        for raw in (b"", first[:-1], second, first + first, first + second[:-1],
                    first.replace(b'"ordinal":1', b'"ordinal":true') + second):
            self.path.write_bytes(raw)
            with self.assertRaises(ValueError):
                history.append(self.path, self.listed)
            self.assertEqual(self.path.read_bytes(), raw)

    def test_interrupted_write(self):
        history.append(self.path, self.listed)
        before = self.path.read_bytes()
        with patch("ontology_catalog.history.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                history.append(self.path, self.listed)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
