"""An earlier writer retries after another scheduled run recorded some listings."""

from datetime import timedelta
import json
import os
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import process
from tests import test_pauses
from tests.practice import turtle


class DailyRetry(TestCase):
    def test_already_covered_changed_and_withdrawn_are_distinct(self):
        j = test_pauses.Pauses()
        self.addCleanup(j.doCleanups)
        j.setUp()
        self.enterContext(patch("ontology_catalog.daily.today", lambda: j.clock()[:10]))
        self.enterContext(patch.dict(os.environ, GITHUB_EVENT_NAME="schedule"))
        addresses = [test_pauses.NEAR + "/" + name for name in "abcd"]
        j.list(*addresses)
        covered, changed, retired, due = j.number
        j.prepare(None)
        earlier = j.accept

        j.now += timedelta(hours=1)
        j.cost = 10
        with patch.object(process, "RUN_SECONDS", 25):
            j.run_day()
        self.assertEqual(j.source.asked[-3:], addresses[:3])
        j.command("withdraw", "--key", retired, "--reason", "retired", *j.common)
        address = addresses[1]
        j.source.routes[address] = 200, turtle(address, version=address + "/v2")
        j.submit(None, only=changed)
        self.assertEqual(j.approve(2, address), changed)

        reasons = {covered: "already-checked-today", changed: "listing-changed", retired: "no-longer-current"}
        self.assertEqual(j.command(*earlier)["skipped"], reasons)
        out = j.folder / "site"
        j.command("build", *j.common, "--out", out, "--base-url", "https://catalog.example.org")
        run = json.loads((out / "api/v1/index.json").read_bytes())["run"]
        self.assertEqual(run["skipped"], reasons)
        self.assertEqual(run["checked"], [due])
