"""The daily run sets a listing aside while its server pauses, and asks it at the end. The clock is invented."""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import jobs, pages, process, register
from ontology_catalog.evidence import load
from tests import test_jobs
from tests.practice import ORIGIN, turtle
from tests.test_evidence import simulated_reader

NEAR, FAR = ORIGIN, "http://other.example.net"


class Interrupted(BaseException):
    pass


class Pauses(TestCase):
    command, prepare, submit, approve = (getattr(test_jobs.Jobs, name) for name in (
        "command", "prepare", "submit", "approve"))

    def setUp(self):
        test_jobs.Jobs.setUp(self)
        self.now, self.slept, self.cost = datetime.fromisoformat("2026-05-01T00:00:00Z"), [], 0
        modules = [f"ontology_catalog.{name}" for name in ("accept", "jobs", "process", "reading", "register", "waits")]
        for name in (*modules, "tests.practice", "tests.test_jobs"):
            self.enterContext(patch(name + ".utc_now", self.clock))
        self.enterContext(patch.object(process, "monotonic", lambda: self.now.timestamp()))
        self.enterContext(patch.object(process, "sleep", self.sleep))
        self.source = test_jobs.Patient()
        anywhere = staticmethod(lambda address, submitted=True: None)
        self.enterContext(patch.object(test_jobs.Patient, "check_address", anywhere))
        respond = self.source.respond

        def slow(address, accept):
            self.now += timedelta(seconds=self.cost)
            return respond(address, accept)

        self.source.respond = slow

    def clock(self):
        return self.now.strftime("%Y-%m-%dT%H:%M:%SZ")

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += timedelta(seconds=seconds)

    def reader(self, folder, documents):
        self.now += timedelta(seconds=1)
        return simulated_reader(folder, documents)

    def list(self, *addresses):
        """List one sound file at each address. The daily run asks them in this order."""
        self.number = {}
        for n, address in enumerate(addresses, 1):
            self.source.routes[address] = 200, turtle(address)
            self.submit(n, address)
            self.number[self.approve(n, address)] = address
            self.now += timedelta(seconds=1)
        self.now += timedelta(days=1)
        self.source.asked.clear()

    def run_day(self):
        """Run the three steps of one day. Return the report of the first and the stop of each listing."""
        plan = jobs.check_plan(self.records, self.data)
        self.i += 1
        work = self.folder / str(self.i) / "work"
        try:
            report = process.fetch(plan, work, self.source)
        except Interrupted:
            report = None
        process.read(work, None, fixture_reader=self.reader)
        self.accepted = self.command("accept", "check", "--only", "", *self.common, "--from", work / "out")
        rows = register.active(self.records, self.data)
        return report, {self.number[key]: (row["latest"]["stop"] or {}).get("code") for key, row in rows.items()}

    def test_listing_held_back_in_the_middle_is_asked_at_the_end(self):
        first, second, other = NEAR + "/a", NEAR + "/b", FAR + "/c"
        self.list(first, second, other)
        self.source.routes[first] = 429, 90
        report, stops = self.run_day()
        self.assertEqual(self.source.asked, [first, other, second])
        self.assertEqual(stops, {first: "too-many-requests", second: None, other: None})
        self.assertEqual(self.slept, [90])
        self.assertEqual(report, {"started": 3, "not_checked": 0, "set_aside": 1, "seconds_slept": 90})

    def test_one_run_sleeps_ten_minutes_at_most_and_asks_the_rest_first_the_next_day(self):
        addresses = [host + name for name in ("/a", "/b") for host in (NEAR, FAR)]
        self.list(*addresses)
        self.source.routes[addresses[0]], self.source.routes[addresses[1]] = (429, 400), (503, 900)
        report, stops = self.run_day()
        self.assertEqual(self.slept, [400])
        # The other pause has 500 seconds left, and only 200 may still be slept.
        self.assertEqual(self.source.asked, [*addresses[:2], addresses[2]])
        self.assertEqual(stops[addresses[3]], "retry-later")
        self.assertEqual(report["seconds_slept"], 400)
        self.now += timedelta(hours=23)
        # The plan alone decides this order. The listing that was held back was checked last of all.
        self.source.routes.update({address: (200, turtle(address)) for address in addresses[:2]})
        self.source.asked.clear()
        self.assertEqual(set(self.run_day()[1].values()), {None})
        self.assertEqual(self.source.asked[0], addresses[3])

    def test_every_pause_on_the_way_to_a_file_counts(self):
        near, far, moved = NEAR + "/a", FAR + "/b", NEAR + "/moved"
        self.list(near, far, moved)
        self.source.routes.update({moved: (302, FAR + "/c"), FAR + "/c": (200, turtle(moved))})
        self.run_day()
        self.now += timedelta(days=1)
        self.source.asked.clear()
        self.source.routes.update({near: (429, 100), far: (429, 200)})
        self.assertEqual(self.run_day()[1], {near: "too-many-requests", far: "too-many-requests", moved: None})
        self.assertEqual((self.source.asked, self.slept), ([near, far, moved, FAR + "/c"], [200]))

    def test_sleep_never_outlasts_the_time_of_the_run(self):
        first, second = NEAR + "/a", NEAR + "/b"
        self.list(first, second)
        self.source.routes[first] = 429, 90
        self.cost = 20
        with patch.object(process, "RUN_SECONDS", 100):
            self.assertEqual(self.run_day()[1], {first: "too-many-requests", second: "retry-later"})
        self.assertEqual((self.source.asked, self.slept), ([first], []))

    def test_listing_that_was_set_aside_is_asked_as_soon_as_its_pause_has_ended(self):
        first, second, *rest = NEAR + "/a", NEAR + "/b", *(FAR + f"/{n}" for n in range(4))
        self.list(first, second, *rest)
        self.source.routes[first] = 429, 50
        self.cost = 30
        # The run has time for five files. In the order of the plan the second would be the last.
        with patch.object(process, "RUN_SECONDS", 130):
            report, stops = self.run_day()
        self.assertEqual(self.source.asked, [first, rest[0], rest[1], second, rest[2]])
        self.assertEqual(stops[second], None)
        self.assertEqual(report, {"started": 5, "not_checked": 1, "set_aside": 1, "seconds_slept": 0})

    def test_listing_that_was_not_asked_keeps_its_place_in_the_order(self):
        first, between, second, other = NEAR + "/a", FAR + "/b", NEAR + "/c", FAR + "/d"
        self.list(first, between, second, other)
        # The pause is over when the last file arrives. So is the time of the run.
        self.source.routes[first] = 429, 70
        self.cost = 60
        with patch.object(process, "RUN_SECONDS", 170):
            self.assertEqual(self.run_day()[1][second], "run-limit")
        row = next(row for row in register.active(self.records, self.data).values() if row["listed_address"] == second)
        # Keep the exact recorded words for validation, even when the page uses a broader explanation.
        self.assertEqual(row["latest"]["stop"]["where"], "The catalog received no ontology file.")
        # The true cause is the time of the run. The pause was over when it ended.
        self.assertIn("reached its time limit before it asked for this file", row["latest"]["stop"]["cause"])
        self.assertNotIn("server", " ".join(row["latest"]["stop"].values()))
        self.now += timedelta(hours=23)
        self.source.asked.clear()
        self.cost = 0
        self.source.routes[first] = 200, turtle(first)
        self.run_day()
        self.assertEqual(self.source.asked[0], second)

    def test_listing_whose_import_was_held_back_was_asked(self):
        alone, both, shared = FAR + "/b", FAR + "/a", NEAR + "/shared"
        self.list(both, alone)
        self.source.routes.update({both: (200, turtle(both, [shared])), shared: (429, 7 * 86400)})
        self.cost, asked, stops = 60, [], []
        for _ in range(4):
            self.source.asked.clear()
            # Each day has time for one listing.
            with patch.object(process, "RUN_SECONDS", 50):
                stops.append(self.run_day()[1][both])
            asked.append(self.source.asked[0])
            self.now += timedelta(hours=23)
        self.assertEqual(stops, ["too-many-requests"] * 2 + ["retry-later"] * 2)
        self.assertEqual(asked, [both, alone, both, alone])

    def test_listing_whose_pause_has_ended_keeps_its_place(self):
        first, other, second, last = NEAR + "/a", FAR + "/b", NEAR + "/c", FAR + "/d"
        self.list(first, other, second, last)
        self.source.routes[first] = 429, 50
        self.cost = 60
        report, stops = self.run_day()
        self.assertEqual(self.source.asked, [first, other, second, last])
        self.assertEqual(report, {"started": 4, "not_checked": 0})
        self.assertEqual(stops[second], None)

    def costs_no_sleep(self, delay):
        first, second = NEAR + "/a", NEAR + "/b"
        self.list(first, second)
        self.source.routes[first] = 429, delay
        report, stops = self.run_day()
        self.assertEqual(stops, {first: "too-many-requests", second: "retry-later"})
        self.assertEqual((self.source.asked, self.slept), ([first], []))
        self.assertEqual(report.get("set_aside", 0), 1 if delay else 0)

    def test_pause_without_an_end_costs_no_sleep(self):
        self.costs_no_sleep(None)

    def test_pause_that_ends_too_late_costs_no_sleep(self):
        self.costs_no_sleep(601)

    def test_run_that_ends_early_keeps_a_record_for_each_listing(self):
        first, second, other = NEAR + "/a", NEAR + "/b", FAR + "/c"
        self.list(first, second, other)
        self.source.routes[first] = 429, 90
        with patch.object(process, "sleep", side_effect=Interrupted):
            self.assertEqual(self.run_day()[1], {first: "too-many-requests", second: "run-limit", other: None})
        self.assertEqual(self.source.asked, [first, other])
        self.assertEqual(self.accepted, {"checked": 2, "not_checked": 1, "catalog_errors": 0})
        run = load(self.data / "runs/latest.json")
        self.assertEqual([self.number[k] for k in run["checked"]], [first, other])
        self.assertEqual([self.number[k] for k in run["not_received"]], [first])
        self.assertEqual([self.number[k] for k in run["not_checked"]], [second])
        rows = register.active(self.records, self.data)
        row = rows[run["not_checked"][0]]
        self.assertFalse(jobs.unasked(row["latest"]))
        home = pages.home(list(rows.values()), run)
        self.assertIn("2 attempted (1 listing and 1 practice entry) · 1 read (1 listing) · "
                      "1 not received (1 practice entry) · 1 not attempted (1 practice entry)", home)
        for page in (home, pages.listing(row), pages.submission(row)):
            self.assertIn("Latest attempt · No request made", page)
            self.assertIn("The daily check ended before it asked for this file.", page)
            self.assertNotIn("reached its time limit before it asked", page)
        listing = pages.listing(row)
        self.assertNotIn("The catalog schedules this address", listing)
        self.assertNotIn("No file received", listing)
        self.assertNotIn("The catalog received no ontology file.", listing)
        self.assertIn("<dt>No request made</dt>", pages.about())

    def test_run_that_ends_during_the_second_turn_loses_no_other_result(self):
        first, second, other = NEAR + "/a", NEAR + "/b", FAR + "/c"
        self.list(first, second, other)
        self.source.routes[first] = 429, 90
        fetch = self.source.fetch

        def interrupted(address, **options):
            if address == second:
                raise Interrupted
            return fetch(address, **options)

        with patch.object(self.source, "fetch", interrupted):
            self.assertEqual(self.run_day()[1], {first: "too-many-requests", second: "run-limit", other: None})
        self.assertEqual(self.slept, [90])

    def test_no_request_begins_after_the_time_of_the_run(self):
        first, second, other = NEAR + "/a", NEAR + "/b", FAR + "/c"
        self.list(first, second, other)
        # The pause is over when the other listing has been asked. So is the time of the run.
        self.source.routes[first] = 429, 50
        self.cost = 60
        with patch.object(process, "RUN_SECONDS", 100):
            self.assertEqual(self.run_day()[1], {first: "too-many-requests", second: "run-limit", other: None})
        self.assertEqual((self.source.asked, self.slept), ([first, other], []))
