"""Parallel transfers may record independent waits for the same host."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import reading, waits
from tests.practice import Practice, ROOT
from ontology_catalog.evidence import MAX_PLAN, digest, packed


_ROOT = Path(__file__).resolve().parents[1]
_FINISHED = "2026-01-01T00:00:00Z"
_HOST = "files.example.org"


def _response(seconds, host=_HOST, finished=_FINISHED):
    return {"status": 429, "asked": "https://source.example.org/ontology",
            "answered": "https://" + host + "/item", "finished": finished,
            "retry_after_seconds": seconds}


def _readings(*docs):
    yield {"documents": list(docs)}


class Waits(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.data = self.home / "data"
        self.runs = self.data / "runs"
        self.root = self.runs / "waits"
        self.now = self.enterContext(patch.object(waits, "utc_now", return_value=_FINISHED))

    def test_independent_trees_merge_without_a_shared_tip(self):
        first, other = self.home / "first", self.home / "other"
        waits.record(first, _readings(_response(120), _response(30, "second.example.org")))
        waits.record(other, _readings(_response(60)))
        left = {p.relative_to(first) for p in first.rglob("*.json")}
        right = {p.relative_to(other) for p in other.rglob("*.json")}
        self.assertEqual((len(left), len(right)), (2, 1))
        self.assertFalse(left & right)
        for tree in (first, other):
            copytree(tree, self.data, dirs_exist_ok=True)
        self.assertEqual(waits.current(self.data), {
            _HOST: "2026-01-01T00:02:00Z", "second.example.org": "2026-01-01T00:00:30Z"})
        self.now.return_value = "2026-01-01T00:00:30Z"
        self.assertEqual(waits.current(self.data), {_HOST: "2026-01-01T00:02:00Z"})
        self.now.return_value = "2026-01-01T00:02:00Z"
        self.assertEqual(waits.current(self.data), {})
        self.assertEqual(len(list(self.root.rglob("*.json"))), 3)

    def test_simultaneous_writers_and_repeated_results(self):
        def add(seconds):
            waits.record(self.data, _readings(_response(seconds)))
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(add, (90, 10, 10, 90, 25, 25)))
        folder = self.root / digest(_HOST)
        files = {p: p.stat().st_ino for p in folder.iterdir()}
        self.assertEqual(len(files), 3)
        add(90)
        self.assertEqual({p: p.stat().st_ino for p in folder.iterdir()}, files)
        self.assertEqual(waits.current(self.data), {_HOST: "2026-01-01T00:01:30Z"})

    def test_longest_deadline_is_measured_from_each_response(self):
        waits.record(self.data, iter([
            {"documents": [{"status": 200}, _response(65)]},
            {"documents": [_response(20, "FILES.example.org:443", "2026-01-01T00:01:00Z")]},
        ]))
        self.assertEqual(waits.current(self.data), {_HOST: "2026-01-01T00:01:20Z"})
        self.assertEqual(len(list(self.root.iterdir())), 1)
        for path in self.root.rglob("*.json"):
            self.assertNotIn("/item", path.read_text())

    def test_seven_day_ceiling_preserves_the_requested_duration_across_runs(self):
        source = Practice()
        source.routes[ROOT] = 429, b""
        original = source.fetch
        def delayed(*args, **kwargs):
            response = original(*args, **kwargs)
            response.update(started=_FINISHED, finished=_FINISHED)
            response["stop"] = {"code": "too-many-requests", "stage": "status",
                                "detail": {"retry_after_seconds": 999999999}}
            return response
        source.fetch = delayed
        budget = reading.Budget()
        doc, _, code = reading._receive(ROOT, self.home / "transfer", source, budget)
        self.assertEqual(code, "too-many-requests")
        self.assertEqual(doc["retry_after_seconds"], 999999999)
        expected = {"example.org": "2026-01-08T00:00:00Z"}
        self.assertEqual(budget.blocked, expected)
        waits.record(self.data, _readings(doc))
        path, = self.root.rglob("*.json")
        self.assertEqual(json.loads(path.read_text())["seconds"], 999999999)
        self.now.return_value = "2026-01-07T23:59:59Z"
        self.assertEqual(waits.current(self.data), expected)
        self.now.return_value = "2026-01-08T00:00:00Z"
        self.assertEqual(waits.current(self.data), {})

    def test_every_pause_that_a_listing_met_is_kept(self):
        """Its page promises that the next daily check respects it, also at the last of a hundred files."""
        root = {"status": 200, "asked": "https://source.example.org/x", "answered": "https://store.example.org/x"}
        many = [_response(60, f"h{i}.example.org") for i in range(99)]
        waits.record(self.data, _readings(root, *many, _response(90, "h0.example.org")))
        current = waits.current(self.data)
        self.assertEqual(len(current), 99)
        self.assertEqual(current["h0.example.org"], "2026-01-01T00:01:30Z")

    def test_plan_names_only_the_hosts_whose_waits_end_last(self):
        for i in range(7):
            waits.record(self.data, _readings(_response(60 + i % 5, f"h{i}.example.org")))
        with patch.object(waits, "MOST_WAITS", 3):
            self.assertEqual(waits.current(self.data), {
                "h4.example.org": "2026-01-01T00:01:04Z", "h3.example.org": "2026-01-01T00:01:03Z",
                "h2.example.org": "2026-01-01T00:01:02Z"})
        self.assertEqual(len(waits.current(self.data)), 7)
        longest = {"h" * 249 + str(1000 + i)[1:]: "2026-01-01T00:00:00Z" for i in range(100)}
        self.assertLess(len(packed(longest)) * waits.MOST_WAITS // 100, MAX_PLAN // 4)

    def test_no_explicit_pause_needs_no_file(self):
        self.assertEqual(waits.current(self.data), {})
        waits.record(self.data, _readings({"status": 200}, {"status": 429},
                                          _response(None), _response(0)))
        self.assertFalse(self.data.exists())

    def test_host_and_observation_names_are_checked(self):
        waits.record(self.data, _readings(_response(45)))
        path, = self.root.rglob("*.json")
        other = self.root / digest("other.example.org")
        other.mkdir()
        moved = path.rename(other / path.name)
        with self.assertRaises(ValueError):
            waits.current(self.data)
        moved.rename(path)
        row = json.loads(path.read_text())
        path.write_text(json.dumps(dict(row, seconds=3)))
        with self.assertRaises(ValueError):
            waits.current(self.data)
        with self.assertRaises(ValueError):
            waits.record(self.data, _readings(_response(45)))

    def test_unusable_inputs_are_rejected(self):
        for doc in (_response(True), _response(-1), _response(10**9),
                    _response(30, ".."), _response(30, "name@example.org"),
                    _response(30, finished="later")):
            with self.subTest(doc=doc), self.assertRaises(ValueError):
                waits.record(self.data, _readings(doc))
        self.assertFalse(self.root.exists())

    def test_host_that_the_present_rules_refuse_stops_nothing(self):
        waits.record(self.data, _readings(_response(60, "old.example.org"), _response(60)))
        rule, asked = waits.check_address, []

        def stricter(address):
            asked.append(address)
            return {"rule": "host-name"} if "//old" in address else rule(address)

        with patch.object(waits, "check_address", stricter):
            self.assertEqual(waits.current(self.data), {_HOST: "2026-01-01T00:01:00Z"})
            self.assertEqual(len(asked), 2)
            # An ended pause is dropped without a look at its host.
            self.now.return_value = "2026-01-01T00:01:00Z"
            self.assertEqual(waits.current(self.data), {})
            self.assertEqual(len(asked), 2)
            before = sorted(self.root.rglob("*.json"))
            waits.record(self.data, _readings(_response(70, "old.example.org")))
            self.assertEqual(sorted(self.root.rglob("*.json")), before)

    def test_host_that_only_the_evidence_check_accepts_stops_no_other_record(self):
        """Only a reading job that was taken over can name one. The rest of the day's results are sound."""
        odd = [_response(70, host) for host in ("8.8.8.8", "trees.example.org.", "[2001:4860:4860::8888]")]
        waits.record(self.data, _readings(*odd, _response(60)))
        self.assertEqual(len(list(self.root.rglob("*.json"))), 1)
        self.assertEqual(waits.current(self.data), {_HOST: "2026-01-01T00:01:00Z"})

    def test_service_unavailable_with_a_time_is_a_pause(self):
        busy, broken = dict(_response(60), status=503), dict(_response(60, "b.example.org"), status=500)
        waits.record(self.data, _readings(busy, broken))
        self.assertEqual(waits.current(self.data), {_HOST: "2026-01-01T00:01:00Z"})

    def test_submission_tells_only_the_pause_of_its_own_address_and_for_an_hour(self):
        made_up = [_response(604800, host) for host in ("victim.example.org", _HOST, "other.example.org")]
        waits.record(self.data, _readings({"status": 200}, *made_up), submitted="https://" + _HOST + "/mine")
        # No listing is held back by it, and no other host is named at all.
        self.assertEqual(waits.current(self.data), {})
        self.assertEqual(waits.current(self.data, submissions=True), {_HOST: "2026-01-01T01:00:00Z"})
        self.assertEqual(waits.end(self.data, _HOST, _FINISHED), "2026-01-01T01:00:00Z")
        # A daily check has the host from a listing. What it learns binds both.
        waits.record(self.data, _readings(_response(7200)))
        for submissions in (False, True):
            self.assertEqual(waits.current(self.data, submissions=submissions), {_HOST: "2026-01-01T02:00:00Z"})
        waits.record(self.data, _readings({"status": 200}), submitted=None)
        waits.record(self.data, _readings(), submitted="")

    def test_end_of_a_pause_as_it_was_known_at_one_moment(self):
        later = "2026-01-01T00:00:30Z"
        waits.record(self.data, _readings(_response(20), _response(60), _response(600, finished=later)))
        self.assertEqual(waits.end(self.data, _HOST, _FINISHED), "2026-01-01T00:01:00Z")
        self.assertEqual(waits.end(self.data, _HOST, later), "2026-01-01T00:10:30Z")
        self.assertIsNone(waits.end(self.data, _HOST, "2025-12-31T23:59:59Z"))
        # Nothing was held back once the last pause was over.
        self.assertIsNone(waits.end(self.data, _HOST, "2026-01-01T00:10:30Z"))
        self.assertIsNone(waits.end(self.data, "other.example.org", later))

    def test_file_of_a_pause_goes_two_weeks_after_its_end(self):
        waits.drop_ended(self.data)
        self.assertFalse(self.data.exists())
        waits.record(self.data, _readings(_response(60), _response(604800, "second.example.org")))
        # A submission's pause ends after an hour, whatever the server named.
        waits.record(self.data, _readings(_response(604800)), submitted="https://" + _HOST + "/mine")
        for now, left in (("15T00:01:00", 3), ("15T00:01:01", 2), ("15T01:00:00", 2), ("15T01:00:01", 1),
                          ("22T00:00:00", 1), ("22T00:00:01", 0)):
            with self.subTest(now=now):
                self.now.return_value = f"2026-01-{now}Z"
                waits.drop_ended(self.data)
                self.assertEqual(len(list(self.runs.rglob("*.json"))), left)
        waits.record(self.data, _readings(_response(60, finished="2026-01-22T00:00:01Z")))
        self.assertEqual(waits.current(self.data), {_HOST: "2026-01-22T00:01:01Z"})

    def test_file_of_a_pause_outlives_every_result_that_can_ask_for_its_end(self):
        """A repeated job reads the result of its run again, for as long as GitHub keeps it."""
        texts = [path.read_text(encoding="utf-8") for path in (_ROOT / ".github/workflows").glob("*.yml")]
        kept = [int(days) for text in texts for days in re.findall(r"retention-days: ([0-9]+)", text)]
        self.assertTrue(kept)
        self.assertEqual(len(kept), sum(text.count("uses: actions/upload-artifact@") for text in texts))
        self.assertLess(max(kept), waits.KEEP_DAYS)

    def test_directory_and_record_links_are_refused(self):
        self.root.mkdir(parents=True)
        outside = self.home / "elsewhere"
        outside.mkdir()
        host = self.root / digest(_HOST)
        host.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            waits.record(self.data, _readings(_response(35)))
        with self.assertRaises(ValueError):
            waits.current(self.data)
        self.assertEqual(list(outside.iterdir()), [])
        host.unlink()
        waits.record(self.data, _readings(_response(35)))
        path, = host.iterdir()
        target = path.rename(outside / path.name)
        path.symlink_to(target)
        with self.assertRaises(ValueError):
            waits.record(self.data, _readings(_response(35)))
        with self.assertRaises(ValueError):
            waits.current(self.data)
