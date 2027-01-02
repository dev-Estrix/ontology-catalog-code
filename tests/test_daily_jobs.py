"""Exercise the daily guard through the offline plan, read and record jobs."""

from datetime import timedelta
import json
import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import accept, daily, jobs, process, register
from ontology_catalog.evidence import load
from tests import test_pauses

A, B, C = test_pauses.NEAR + "/a", test_pauses.NEAR + "/b", test_pauses.FAR + "/c"


class DailyJobs(TestCase):
    def setUp(self):
        self.job = test_pauses.Pauses()
        self.addCleanup(self.job.doCleanups)
        self.job.setUp()
        self.marker = self.job.data / "runs/scheduled.json"
        self.enterContext(patch("ontology_catalog.daily.today", lambda: self.job.clock()[:10]))
        self.enterContext(patch.dict(os.environ, GITHUB_EVENT_NAME="schedule"))

    def left(self):
        return [item["address"] for item in jobs.check_plan(self.job.records, self.job.data)["items"]]

    def histories(self):
        return {r["listed_address"]: len(r["history"])
                for r in register.active(self.job.records, self.job.data).values()}

    def snapshot(self):
        return {p.relative_to(self.job.data): p.read_bytes() for p in self.job.data.rglob("*") if p.is_file()}

    def site(self, name):
        out = self.job.folder / name
        self.job.command("build", *self.job.common, "--out", out, "--base-url", "https://catalog.example.org")
        return {p.relative_to(out): p.read_bytes() for p in out.rglob("*") if p.is_file()}

    def test_dropped_start_then_recorded_check_then_no_work_even_after_manual_run(self):
        j = self.job
        j.list(A)
        # The first scheduled start never happened. A manual check cannot replace it.
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            j.submit(None)
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.left(), [A])
        j.now += timedelta(hours=6)
        j.source.routes[A] = 404, b""
        self.assertEqual(j.submit(None)["checked"], 1)
        recorded = self.marker.read_bytes()
        self.assertTrue(load(self.marker)["complete"])
        self.assertEqual(load(j.data / "runs/latest.json")["not_received"], list(j.number))
        batch = j.accept
        j.now += timedelta(minutes=1)
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.assertEqual(self.left(), [A])
            self.assertEqual(j.submit(None)["checked"], 1)
        self.assertEqual(self.marker.read_bytes(), recorded)
        before = self.site("before")
        saved = self.snapshot()
        self.assertEqual(self.left(), [])
        j.command(*batch)  # A delayed writer sees the already committed schedule.
        self.assertEqual(self.snapshot(), saved)
        self.assertEqual(self.site("after"), before)
        self.assertEqual(self.histories(), {A: 4})
        self.assertEqual(j.source.asked, [A, A, A])

    def test_day_is_the_day_recorded_even_across_midnight(self):
        j = self.job
        j.list(A)
        j.now = j.now.replace(hour=23, minute=59, second=55)
        j.prepare(None)
        j.now += timedelta(seconds=10)
        j.command(*j.accept)
        self.assertEqual(load(self.marker)["day"], j.clock()[:10])
        self.assertEqual(self.left(), [])
        j.now += timedelta(days=1)
        self.assertEqual(self.left(), [A])
        self.assertEqual(j.submit(None)["checked"], 1)
        self.assertEqual(self.histories(), {A: 3})

    def test_midnight_during_placement_drops_yesterdays_partial_credit(self):
        j = self.job
        j.list(A, B)
        j.cost = 10
        with patch.object(process, "RUN_SECONDS", 5):
            j.run_day()
        self.assertEqual(self.left(), [B])
        j.now = j.now.replace(hour=23, minute=59, second=20)
        j.prepare(None)
        recheck = accept.recheck

        def across_midnight(*args):
            recheck(*args)
            j.now += timedelta(minutes=1)

        with patch.object(accept, "recheck", across_midnight):
            j.command(*j.accept)
        self.assertEqual(load(self.marker)["day"], load(j.data / "runs/latest.json")["checked_at"][:10])
        self.assertEqual(self.left(), [A])

    def test_partial_batch_resumes_only_unrecorded_listing(self):
        j = self.job
        j.list(A, B)
        j.cost = 10
        with patch.object(process, "RUN_SECONDS", 5):
            j.run_day()
        self.assertEqual(j.source.asked, [A])
        self.assertFalse(load(self.marker)["complete"])
        self.assertEqual(self.left(), [B])
        j.now += timedelta(hours=4)
        j.run_day()
        self.assertEqual(j.source.asked, [A, B])
        self.assertEqual(self.histories(), {A: 2, B: 2})
        self.assertEqual(self.left(), [])

    def test_run_limit_history_is_not_a_completed_attempt(self):
        j = self.job
        j.list(A, B, C)
        j.source.routes[A] = 429, 90
        with patch.object(process, "sleep", side_effect=test_pauses.Interrupted):
            self.assertEqual(j.run_day()[1][B], "run-limit")
        self.assertEqual(j.source.asked, [A, C])
        self.assertEqual(self.left(), [B])
        j.now += timedelta(hours=4)
        j.run_day()
        self.assertEqual(j.source.asked, [A, C, B])
        self.assertEqual(self.histories(), {A: 2, B: 3, C: 2})
        self.assertEqual(self.left(), [])

    def test_damaged_progress_does_not_cost_a_day_or_a_result(self):
        j = self.job
        j.list(A, B)
        self.marker.parent.mkdir(parents=True, exist_ok=True)
        self.marker.write_text("{")
        self.assertEqual(set(self.left()), {A, B})
        self.assertEqual(j.submit(None)["checked"], 2)
        self.assertTrue(load(self.marker)["complete"])
        self.assertEqual(self.left(), [])
        j.now += timedelta(hours=2)
        with patch.dict(os.environ, DAILY_GATE="failure"):
            self.assertEqual(set(self.left()), {A, B})
            self.assertEqual(j.submit(None)["checked"], 2)
        self.assertEqual(self.histories(), {A: 3, B: 3})
        self.assertEqual(self.left(), [])

    def test_an_unrepairable_marker_cannot_hold_back_the_results(self):
        j = self.job
        j.list(A)
        self.marker.mkdir(parents=True)
        unrelated = self.marker / "other"
        unrelated.write_bytes(b"keep")
        report = j.submit(None)
        self.assertIn("Could not save", report["scheduled"])
        self.assertEqual(self.histories(), {A: 2})
        self.assertEqual(load(j.data / "runs/latest.json")["checked"], list(j.number))
        self.assertEqual(unrelated.read_bytes(), b"keep")
        self.assertEqual(self.left(), [A])

    def test_the_day_and_the_last_run_are_two_different_counts(self):
        j = self.job
        j.list(A, B)
        index = Path("api/v1/index.json")
        self.assertIsNone(json.loads(self.site("initial")[index])["daily_check"])
        j.cost = 10
        with patch.object(process, "RUN_SECONDS", 5):
            j.run_day()
        first = self.site("first")
        day = j.clock()[:10]
        totals = dict(date=day, run_count=1, covered=1, total=2, complete=False)
        self.assertEqual(json.loads(first[index])["daily_check"], totals)
        self.assertIn("1 of 2 covered in 1 scheduled run", first[Path("index.html")].decode())
        j.now += timedelta(hours=6)
        j.run_day()
        site = self.site("second")
        latest = json.loads(site[index])
        totals.update(run_count=2, covered=2, complete=True)
        self.assertEqual(latest["daily_check"], totals)
        self.assertEqual(len(latest["run"]["checked"]), 1)
        self.assertIn("2 of 2 covered in 2 scheduled runs", site[Path("index.html")].decode())
        self.assertNotIn(b'"placed"', site[index])
        j.now += timedelta(days=1)
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            j.submit(None)
        latest = json.loads(self.site("manual")[index])
        self.assertEqual(latest["daily_check"], totals)
        self.assertEqual(len(latest["run"]["checked"]), 2)
        self.assertNotEqual(latest["run"]["checked_at"][:10], totals["date"])

    def test_a_pause_before_the_first_request_leaves_the_listing_due(self):
        j = self.job
        j.list(A, B)
        j.source.routes[A] = 429, 900
        j.run_day()
        self.assertEqual(j.source.asked, [A])
        self.assertEqual(self.left(), [B])
        self.assertEqual(daily.summary(j.data)["covered"], 1)
        j.now += timedelta(hours=6)
        j.run_day()
        self.assertEqual(j.source.asked, [A, B])
        self.assertTrue(daily.summary(j.data)["complete"])

    def test_a_newer_manual_check_keeps_its_history_and_the_schedule_keeps_credit(self):
        j = self.job
        j.list(A, B)
        j.prepare(None)
        batch = j.accept
        j.now += timedelta(seconds=5)
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            j.submit(None)
        latest = j.data / "runs/latest.json"
        before = latest.read_bytes()
        report = j.command(*batch)
        self.assertEqual(self.histories(), {A: 2, B: 2})
        self.assertEqual(self.left(), [])
        skipped = dict.fromkeys(j.number, "same-or-newer-check")
        self.assertEqual(report["skipped"], skipped)
        self.assertEqual(latest.read_bytes(), before)
        saved = load(j.data / "runs/daily.json")
        self.assertEqual(list(saved["skipped"].values()), [skipped])
        self.assertEqual(daily.summary(j.data)["covered"], 2)

    def test_one_newer_check_is_named_in_the_partial_run(self):
        j = self.job
        j.list(A, B)
        j.prepare(None)
        batch = j.accept
        key = next(iter(j.number))
        j.now += timedelta(seconds=5)
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            j.submit(None, only=key)
        j.command(*batch)
        site = self.site("mixed")
        note = json.loads(site[Path("api/v1/index.json")])["run"]
        self.assertEqual(note["other"], [key])
        self.assertEqual(note["skipped"], {key: "same-or-newer-check"})
        self.assertIn(b"1 superseded by a newer check", site[Path("index.html")])
        self.assertNotIn(b"1 other attempt", site[Path("index.html")])
        self.assertEqual(daily.summary(j.data)["covered"], 2)

    def test_early_finish_after_a_restart_keeps_credit_for_the_first_attempts(self):
        j = self.job
        j.list(A, B, C)
        j.cost = 10
        with patch.object(process, "RUN_SECONDS", 15):
            j.run_day()
        self.assertEqual(daily.summary(j.data)["covered"], 2)
        j.now += timedelta(hours=6)
        self.marker.write_bytes(b"")
        self.assertEqual(set(self.left()), {A, B, C})
        with patch.object(process, "RUN_SECONDS", 5):
            j.run_day()
        self.assertEqual(j.source.asked, [A, B, C])
        self.assertEqual(daily.summary(j.data), dict(date=j.clock()[:10], run_count=2,
                                                   covered=3, total=3, complete=True))
        self.assertEqual(self.left(), [])

    def late_batch(self):
        j = self.job
        j.list(A, B, C)
        j.now = j.now.replace(hour=23, minute=40)
        j.prepare(None)
        batch = j.accept
        j.now += timedelta(minutes=25)
        j.source.asked.clear()
        return batch

    def check_next_start(self, batch):
        j = self.job
        j.now += timedelta(minutes=15)
        j.command(*batch)
        self.assertEqual(daily.summary(j.data)["covered"], 2)
        self.assertEqual(self.left(), [B])
        j.now = j.now.replace(hour=5, minute=17)
        j.source.asked.clear()
        j.run_day()
        self.assertEqual(j.source.asked, [B])
        self.assertTrue(daily.summary(j.data)["complete"])

    def test_a_newer_pause_cannot_give_the_older_batch_credit_for_an_unasked_listing(self):
        batch = self.late_batch()
        j = self.job
        j.source.routes[A] = 429, 900
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            j.submit(None)
        self.assertEqual(j.source.asked, [A, C])
        self.check_next_start(batch)

    def test_a_newer_damaged_result_does_not_earn_credit(self):
        batch = self.late_batch()
        j = self.job
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            j.prepare(None)
            (j.out / "result-1.json").write_bytes(b"{")
            self.assertEqual(j.command(*j.accept)["refused"], 1)
        self.check_next_start(batch)

    def test_a_newer_failed_axiom_step_does_not_earn_credit(self):
        batch = self.late_batch()
        j = self.job

        def reader(folder, documents):
            if any(doc["asked"] == B for doc in documents):
                raise RuntimeError("The axiom reader stopped")
            return j.reader(folder, documents)

        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.assertEqual(j.submit(None, reader=reader)["catalog_errors"], 1)
        self.check_next_start(batch)

    def test_a_refused_result_cannot_finish_the_day_and_replaying_it_changes_nothing(self):
        j = self.job
        j.list(A, B)
        j.prepare(None)
        (j.out / "result-0.json").write_bytes(b"x")
        self.assertEqual(j.command(*j.accept)["refused"], 1)
        self.assertEqual(self.left(), [A])
        self.assertEqual(daily.summary(j.data)["covered"], 1)
        before = self.snapshot()
        j.now += timedelta(seconds=30)
        j.command(*j.accept)
        self.assertEqual(self.snapshot(), before)
        j.now += timedelta(hours=6)
        j.submit(None)
        self.assertEqual(self.histories(), {A: 3, B: 2})
        self.assertTrue(daily.summary(j.data)["complete"])

    def test_the_catalogs_own_fault_leaves_work_for_the_next_start(self):
        j = self.job
        j.list(A)

        def lost(folder, documents):
            raise ValueError("The reader stopped")

        self.assertEqual(j.submit(None, reader=lost)["catalog_errors"], 1)
        self.assertEqual(self.left(), [A])
        self.assertFalse(daily.summary(j.data)["complete"])

    def test_a_second_placement_of_yesterdays_result_cannot_complete_today(self):
        j = self.job
        j.list(A)
        j.now = j.now.replace(hour=23, minute=30)
        j.submit(None)
        before = self.snapshot()
        j.now += timedelta(minutes=45)
        j.command(*j.accept)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.left(), [A])

    def test_midnight_replay_with_only_the_marker_cannot_close_the_new_day(self):
        j = self.job
        j.list(A, B)
        j.now = j.now.replace(hour=23, minute=40)
        j.submit(None)
        day = j.clock()[:10]
        (j.data / "runs/daily.json").write_bytes(b"")
        j.now += timedelta(minutes=40)
        self.assertEqual(j.command(*j.accept)["scheduled"], "already recorded")
        self.assertEqual(daily.summary(j.data)["date"], day)
        self.assertEqual(set(self.left()), {A, B})
        self.assertEqual(self.histories(), {A: 2, B: 2})

    def test_only_todays_newer_check_counts_when_both_progress_files_are_lost(self):
        j = self.job
        j.list(A, B)
        j.now = j.now.replace(hour=23, minute=40)
        j.submit(None)
        batch = j.accept
        j.now += timedelta(minutes=40)
        second = next(key for key, address in j.number.items() if address == B)
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            j.submit(None, only=second)
        self.marker.unlink()
        (j.data / "runs/daily.json").unlink()
        j.command(*batch)
        self.assertEqual(self.histories(), {A: 2, B: 3})
        self.assertEqual(self.left(), [A])
        saved = load(j.data / "runs/daily.json")
        self.assertEqual(saved["daily_check"], dict(date=j.clock()[:10], covered=1, total=2,
                                                   complete=False, run_count=1))
        self.assertEqual(list(saved["skipped"].values()), [{second: "same-or-newer-check"}])

    def test_replay_with_no_batch_record_cannot_count_yesterdays_results_again(self):
        j = self.job
        j.list(A)
        j.now = j.now.replace(hour=23, minute=40)
        j.submit(None)
        j.now += timedelta(minutes=40)
        self.marker.write_bytes(b"")
        (j.data / "runs/daily.json").write_bytes(b"")
        self.assertIsNone(daily.summary(j.data))
        j.command(*j.accept)
        self.assertEqual(self.histories(), {A: 2})
        self.assertEqual(self.left(), [A])
        self.assertEqual(daily.summary(j.data)["covered"], 0)
        self.assertFalse(daily.summary(j.data)["complete"])
        j.run_day()
        self.assertEqual(self.histories(), {A: 3})
        self.assertEqual(self.left(), [])

    def test_a_damaged_daily_record_leaves_full_coverage_after_a_short_repeat(self):
        j = self.job
        j.list(A, B, C)
        j.submit(None)
        (j.data / "runs/daily.json").write_bytes(b"")
        self.assertEqual(set(self.left()), {A, B, C})
        self.assertEqual(daily.summary(j.data)["covered"], 3)
        j.now += timedelta(hours=6)
        j.cost = 10
        with patch.object(process, "RUN_SECONDS", 5):
            j.run_day()
        self.assertEqual(j.accepted["checked"], 1)
        self.assertEqual(daily.summary(j.data), dict(date=j.clock()[:10], covered=3, total=3,
                                                   complete=True, run_count=2))
        self.assertEqual(self.left(), [])

    def test_a_future_record_cannot_skip_a_day_or_appear_as_a_completed_check(self):
        j = self.job
        j.list(A)
        j.submit(None)
        j.now -= timedelta(days=1)
        self.assertIsNone(daily.summary(j.data))
        self.assertEqual(self.left(), [A])
        j.submit(None)
        self.assertEqual(daily.summary(j.data)["date"], j.clock()[:10])
