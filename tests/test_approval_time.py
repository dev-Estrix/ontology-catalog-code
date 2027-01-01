"""Re-evaluate a curator decision against the current readings and listings."""

from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import catalog, evidence, reading, register
from ontology_catalog.files import save
from tests.practice import LEAF, ROOT, Practice, turtle
from tests.test_evidence import answer


class DecisionTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.trees = self.root / "current"
        self.records = self.trees / "catalog"
        self.data = self.trees / "data"
        self.records.mkdir(parents=True)
        copyfile(catalog.ROOT / "catalog/november-keys.json", self.records / "november-keys.json")
        self.comment = self.root / "reply"
        self.step = 0

    def check(self, address, iri, day, version):
        source = Practice()
        source.routes[address] = 200, turtle(iri, version=version)
        headers = reading.inspect(address, source)
        stamp = f"2020-01-{day:02}T00:00:00Z"
        headers["checked_at"] = stamp
        headers["documents"][0].update(started=stamp, finished=stamp)
        result = evidence.combine(headers, answer(headers["documents"]))
        return evidence.validate(result, address)

    def submit(self, number=1, address=ROOT, iri=ROOT, recorded_at=None):
        result = self.check(address, iri, 2, ROOT + "/v1")
        row = register.pending(number, address, result)
        row["recorded_at"] = recorded_at or result["checked_at"]
        save(self.data / "submissions" / f"{number}.json", row)
        return result["checked_at"]

    def decide(self, when, event, number=1, address=ROOT, trees=None):
        trees = trees or self.trees
        self.step += 1
        marker = self.root / f"marker-{self.step}"
        with patch.dict(os.environ, GITHUB_RUN_ID=str(event), GITHUB_RUN_ATTEMPT=str(self.step)):
            result = register.approve(number, address, trees / "catalog", trees / "data",
                                      self.comment, marker, decided_at=when)
        key = result["listed"]
        self.assertEqual(marker.exists(), bool(key))
        if key:
            self.assertEqual(marker.read_text(), key + "\n")
        return key

    def snapshot(self):
        return {p.relative_to(self.trees): p.read_bytes() for p in self.trees.rglob("*") if p.is_file()}

    def test_stale_then_equal(self):
        stamp = self.submit()
        before = self.snapshot()
        self.assertIsNone(self.decide("2020-01-01T23:59:59Z", 1))
        self.assertIn("after", self.comment.read_text())
        self.assertEqual(self.snapshot(), before)
        self.assertIsNotNone(self.decide(stamp, 2))

    def test_a_label_cannot_choose_a_reading_recorded_after_it(self):
        checked, recorded = self.submit(recorded_at="2020-01-02T00:09:00Z"), "2020-01-02T00:09:00Z"
        before = self.snapshot()
        for when in (checked, "2020-01-02T00:08:59Z"):
            self.assertIsNone(self.decide(when, 1))
            self.assertIn(f"The check of {checked} was recorded after the curator’s decision", self.comment.read_text())
            self.assertIn("review it. Set the label again only if nothing there", self.comment.read_text())
        self.assertEqual(self.snapshot(), before)
        key = self.decide(recorded, 2)
        self.assertIn(f"listed the reading of {checked} for {key}", self.comment.read_text())
        row = register.active(self.records, self.data)[key]
        self.assertEqual(row["history"][0]["recorded_at"], recorded)
        self.assertNotIn("recorded_at", row)
        following = self.check(ROOT, ROOT, 3, ROOT + "/v2")
        register.recheck(self.data, row, following, "2020-01-03T02:00:00Z")
        before = self.snapshot()
        self.assertIsNone(self.decide("2020-01-03T01:59:59Z", 3))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.decide("2020-01-03T02:00:00Z", 4), key)
        self.assertEqual(register.active(self.records, self.data)[key]["listed"], following)

    def test_a_failed_check_after_the_label_asks_for_no_new_label(self):
        source = Practice()
        source.routes[ROOT] = 404, b""
        failed = reading.inspect(ROOT, source)
        stamp = self.submit()
        for listed in (False, True):
            with self.subTest(listed=listed):
                if listed:
                    self.submit()
                    key = self.decide(stamp, 1)
                    row = register.active(self.records, self.data)[key]
                    register.recheck(self.data, row, failed, failed["checked_at"])
                else:
                    row = dict(register.pending(1, ROOT, failed), recorded_at=failed["checked_at"])
                    save(self.data / "submissions/1.json", row)
                before = self.snapshot()
                self.assertIsNone(self.decide(stamp, 2))
                answer = self.comment.read_text()
                self.assertIn("recorded after the curator’s decision", answer)
                self.assertIn("see there why it does not support a listing", answer)
                self.assertNotIn("the label again", answer)
                self.assertIsNone(self.decide(failed["checked_at"], 3))
                self.assertIn("The latest check does not support listing", self.comment.read_text())
                self.assertEqual(self.snapshot(), before)

    def test_an_older_record_goes_by_the_time_of_its_check(self):
        stamp = self.submit()
        path = self.data / "submissions/1.json"
        row = evidence.load(path)
        del row["recorded_at"]
        save(path, row)
        self.assertIsNone(self.decide("2020-01-01T23:59:59Z", 1))
        key = self.decide(stamp, 2)
        self.assertNotIn("recorded_at", register.active(self.records, self.data)[key]["history"][0])
        self.assertIsNone(self.decide("2020-01-01T23:59:59Z", 3))
        self.assertEqual(self.decide(stamp, 4), key)

    def test_a_missing_record_comes_back_at_any_label_and_selects_nothing(self):
        stamp = self.submit()
        key = self.decide(stamp, 1)
        listing = register.active(self.records, self.data)[key]
        register.recheck(self.data, listing, self.check(ROOT, ROOT, 3, ROOT + "/v2"))
        before = self.snapshot()
        (self.records / f"ontologies/{key}.json").unlink()
        self.assertEqual(self.decide(stamp, 2), key)
        self.assertEqual(self.snapshot(), before)

    def test_bad_or_future_decision_time_writes_nothing(self):
        self.submit()
        original = self.snapshot()
        tomorrow = datetime.now(UTC) + timedelta(days=1)
        for value in ("", "2020-02-31T00:00:00Z", "2020-01-02T00:00:00",
                      tomorrow.strftime("%Y-%m-%dT%H:%M:%SZ")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.decide(value, 1)
        self.assertEqual(original, self.snapshot())

    def test_retry_and_new_label_after_recheck(self):
        stamp = self.submit()
        key = self.decide(stamp, 1)
        current = register.active(self.records, self.data)[key]
        next_check = self.check(ROOT, ROOT, 3, ROOT + "/v2")
        register.recheck(self.data, current, next_check, next_check["checked_at"])
        before = self.snapshot()
        self.assertEqual(self.decide(stamp, 1), key)
        self.assertIsNone(self.decide(stamp, 2))
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.decide(next_check["checked_at"], 3), key)
        self.assertEqual(register.active(self.records, self.data)[key]["listed_at"], next_check["checked_at"])
        after = self.snapshot()
        self.assertEqual(self.decide(next_check["checked_at"], 3), key)
        self.assertEqual(after, self.snapshot())
        row = register.active(self.records, self.data)[key]
        self.assertEqual(row["listed"], next_check)
        self.assertEqual(len(row["history"]), 2)

    def test_an_address_of_another_listing_is_named_with_that_listing(self):
        stamp = self.submit()
        key = self.decide(stamp, 1)
        other = ROOT + "/"
        self.submit(2, other, LEAF)
        self.assertIsNone(self.decide(stamp, 2, 2, other))
        self.assertIn(f"The address is that of the listing at #1 ({key}), which has another identity.",
                      self.comment.read_text())

    def test_competing_listing_wins_before_retry(self):
        stamp = self.submit()
        self.submit(2, LEAF, ROOT + "#")
        # A proposed write on an earlier pair of trees never reached the catalog.
        proposed = copytree(self.trees, self.root / "proposal")
        self.assertIsNotNone(self.decide(stamp, 2, 2, LEAF, proposed))
        key = self.decide(stamp, 1)
        self.assertIsNone(self.decide(stamp, 2, 2, LEAF))
        self.assertEqual(catalog.submissions(self.data)[2]["duplicate_of"], 1)
        self.assertEqual(set(register.active(self.records, self.data)), {key})
