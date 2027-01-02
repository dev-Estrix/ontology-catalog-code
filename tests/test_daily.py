"""The scheduled workflow checks the writer's progress before installing any tools."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import daily
from tests.test_workflows import workflow


class ScheduledStarts(TestCase):
    def setUp(self):
        self.temp = self.enterContext(TemporaryDirectory())
        self.data = Path(self.temp) / "data"
        self.output = Path(self.temp) / "out"
        self.enterContext(patch.dict(os.environ, GITHUB_EVENT_NAME="schedule",
                                     GITHUB_OUTPUT=str(self.output), ONLY=""))
        self.enterContext(patch.object(daily, "today", return_value="2099-08-01"))

    def test_each_start_waits_for_the_previous_writer_then_reads_fresh_tips(self):
        text = workflow("check")
        self.assertEqual(re.findall(r'cron: "([^"]+)"', text),
                         ["17 5 * * *", "43 11 * * *", "29 18 * * *"])
        header, jobs = text.split("\njobs:\n")
        self.assertIn("  group: check-${{ github.event_name }}\n  cancel-in-progress: false", header)
        read, rest = jobs.split("\n  record:\n")
        before, after = read.split("        run: python3 -m ontology_catalog.daily\n")
        self.assertIn('git -C "$data" reset --quiet --hard refs/remotes/tip/data', before)
        self.assertIn("        if: github.event_name == 'schedule'", before)
        self.assertIn("        continue-on-error: true", before)
        self.assertIn("steps.daily.outcome == 'success' && steps.daily.outputs.done == 'true'", before)
        self.assertIn("gate: ${{ steps.daily.outcome }}", before)
        self.assertIn("DAILY_GATE: ${{ steps.daily.outcome }}", after)
        self.assertIn("DAILY_GATE: ${{ needs.read.outputs.gate }}", rest)
        self.assertNotIn("ontology_catalog fetch", before)
        self.assertIn("ontology_catalog fetch", after)
        for step in after.split("      - ")[1:]:
            self.assertIn("(steps.daily.outcome != 'success' || steps.daily.outputs.done != 'true')",
                          step.splitlines()[1])
        self.assertIn("if: always() && needs.read.result != 'cancelled' && needs.read.outputs.done != 'true'", rest)
        self.assertIn("if: always() && needs.record.result == 'success'", rest)
        # A late scheduled run can start only after the first push. Its
        # workspace may be old until the paired refresh tested above.
        self.assertFalse(daily.progress(self.data)["complete"])
        with redirect_stdout(StringIO()):
            daily.gate(self.data)
        self.assertFalse(self.output.exists())
        daily.record(self.data, daily.progress(self.data), [], set(), "a" * 64)
        marker = self.data / "runs/scheduled.json"
        saved = marker.read_bytes()
        with redirect_stdout(StringIO()) as log:
            daily.gate(self.data)
        self.assertIn("already recorded", log.getvalue())
        self.assertEqual(self.output.read_text(), "done=true\n")
        self.assertEqual(marker.read_bytes(), saved)

    def test_old_or_manual_work_never_prevents_the_next_scheduled_day(self):
        daily.record(self.data, daily.progress(self.data), [], set(), "a" * 64)
        with patch.object(daily, "today", return_value="2099-08-02"):
            daily.gate(self.data)
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            daily.gate(self.data)
        self.assertFalse(self.output.exists())

    def test_invalid_progress_never_authorizes_a_skip(self):
        marker = self.data / "runs/scheduled.json"
        marker.parent.mkdir(parents=True)
        for bad in (dict(runs=1, day="2099-08-02", complete=True, checked={}),
                    dict(runs=1, day="2099-08-01", complete="true", checked={}),
                    dict(runs=1, day="2099-08-01", complete=True, checked={"x": "q"})):
            marker.write_text(json.dumps(bad))
            with redirect_stdout(StringIO()) as log:
                daily.gate(self.data)
            self.assertEqual(len(log.getvalue().splitlines()), 1)
            self.assertIn("Checking all listings", log.getvalue())
            self.assertFalse(self.output.exists())
            with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
                self.assertIsNone(daily.progress(self.data))

    def test_missing_and_broken_progress_always_allow_a_check_and_a_new_record(self):
        marker = self.data / "runs/scheduled.json"
        marker.parent.mkdir(parents=True)
        for bad in (None, b"\xff", b"{", b"[" * 3000 + b"]" * 3000,
                    b'{"day":"2099-08-01","complete":false,"complete":true,"checked":{}}',
                    b'{"day":"2099-08-01","complete":true,"checked":{}}' + b" " * daily._LIMIT):
            with self.subTest(size=len(bad or b"")):
                if bad is not None:
                    marker.write_bytes(bad)
                with redirect_stdout(StringIO()) as log:
                    daily.gate(self.data)
                self.assertEqual(len(log.getvalue().splitlines()), 1)
                self.assertIn("Checking all listings", log.getvalue())
                self.assertFalse(self.output.exists())
                self.assertEqual(daily.progress(self.data), daily.start("2099-08-01"))
                self.assertTrue(daily.record(self.data, daily.progress(self.data), [], set(), "a" * 64))
                self.assertTrue(daily.progress(self.data)["complete"])

    def test_neither_the_link_nor_its_target_is_changed(self):
        folder = self.data / "runs"
        folder.mkdir(parents=True)
        target = self.data / "other"
        target.write_bytes(b"unrelated")
        marker = folder / "scheduled.json"
        marker.symlink_to(target)
        self.assertFalse(daily.progress(self.data)["complete"])
        self.assertFalse(daily.record(self.data, daily.progress(self.data), [], set(), "a" * 64))
        self.assertTrue(marker.is_symlink())
        self.assertFalse(daily.progress(self.data)["complete"])
        self.assertEqual(target.read_bytes(), b"unrelated")

    def test_failed_gate_cannot_reopen_a_completed_day_or_add_a_late_listing(self):
        one = {"ref": "oc-test0a20", "listed": "1" * 64}
        two = {"ref": "oc-test0b17", "listed": "2" * 64}
        daily.record(self.data, daily.progress(self.data), [one], {one["ref"]}, "a" * 64)
        with patch.dict(os.environ, DAILY_GATE="failure"):
            state = daily.progress(self.data)
            self.assertFalse(state["complete"])
            daily.record(self.data, state, [one, two], set(), "b" * 64)
        self.assertEqual(daily.summary(self.data), dict(date="2099-08-01", run_count=2,
                                                       total=1, covered=1, complete=True))
        self.assertTrue(daily.progress(self.data)["complete"])

    def test_repeated_work_is_not_new_credit_and_a_changed_approval_is_due(self):
        one = {"ref": "oc-test0a20", "listed": "1" * 64}
        two = {"ref": "oc-test0b17", "listed": "2" * 64}
        for batch, attempted in (("a", {one["ref"]}), ("b", {one["ref"]}), ("c", set())):
            if batch == "c":
                one = dict(one, listed="3" * 64)
            with patch.dict(os.environ, DAILY_GATE="failure"):
                state = daily.progress(self.data)
                daily.record(self.data, state, [one, two], attempted, batch * 64)
            self.assertEqual(daily.summary(self.data)["covered"], 0 if batch == "c" else 1)
        self.assertEqual(daily.remaining([one, two], daily.progress(self.data)), [one, two])

    def test_both_records_contribute_current_approvals_without_double_counting(self):
        one = {"ref": "oc-test0a20", "listed": "1" * 64}
        two = {"ref": "oc-test0b17", "listed": "2" * 64}
        other = self.data.parent / "other"
        for data, item, batch in ((self.data, one, "a"), (other, two, "b")):
            daily.record(data, daily.progress(data), [one, two], {item["ref"]}, batch * 64)
        marker = self.data / "runs/scheduled.json"
        marker.write_bytes((other / "runs/scheduled.json").read_bytes())
        state = daily.progress(self.data)
        self.assertEqual(daily.remaining([one, two], state), [one, two])
        daily.record(self.data, state, [one, two], {one["ref"]}, "c" * 64)
        self.assertEqual(daily.summary(self.data), dict(date="2099-08-01", covered=2, total=2,
                                                       complete=True, run_count=3))

    def test_a_blocked_daily_path_does_not_prevent_marker_recovery(self):
        one = {"ref": "oc-test0a20", "listed": "1" * 64}
        two = {"ref": "oc-test0b17", "listed": "2" * 64}
        path = self.data / "runs/daily.json"
        path.mkdir(parents=True)
        for item, batch in ((one, "a"), (two, "b")):
            state = daily.progress(self.data)
            self.assertEqual(daily.remaining([one, two], state), [one, two])
            self.assertFalse(daily.record(self.data, state, [one, two], {item["ref"]}, batch * 64))
        self.assertTrue(path.is_dir())
        self.assertEqual(daily.summary(self.data), dict(date="2099-08-01", covered=2, total=2,
                                                       complete=True, run_count=2))
        self.assertFalse(daily.progress(self.data)["complete"])

    def test_unreadable_file_starts_a_full_check(self):
        with patch.object(daily, "_read", side_effect=PermissionError), redirect_stdout(StringIO()) as log:
            daily.gate(self.data)
            state = daily.progress(self.data)
        self.assertFalse(self.output.exists())
        self.assertEqual(state, daily.start("2099-08-01"))
        self.assertEqual(log.getvalue(), "Cannot read the scheduled progress file. Checking all listings.\n")
