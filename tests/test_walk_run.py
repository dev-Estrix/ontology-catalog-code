"""Run totals describe every attempted entry, even when the card is unavailable."""

from unittest import TestCase

from ontology_catalog import pages, register
from ontology_catalog.evidence import load
from ontology_catalog.files import save
from tests import test_jobs
from tests.practice import LEAF, ROOT, turtle
from tests.test_host_display import entry
from tests.test_pages import Markup


class WalkRun(TestCase):
    setUp, command, prepare, submit, approve, site = (getattr(test_jobs.Jobs, name) for name in (
        "setUp", "command", "prepare", "submit", "approve", "site"))

    def test_run_keeps_the_kind_of_each_withdrawn_or_unavailable_entry(self):
        self.source = test_jobs.Patient()
        keys = []
        for n, address in enumerate((test_jobs.OTHER, ROOT, LEAF), 1):
            self.source.routes[address] = 200, turtle(address)
            self.submit(n, address)
            keys.append(self.approve(n, address))
        run = dict(checked_at="2099-01-06T05:17:00Z", checked=keys, read=keys, not_checked=[])
        save(self.data / "runs/latest.json", run)
        heading = "3 attempted (1 listing and 2 practice entries) · 3 read (1 listing and 2 practice entries)"
        for case in ("plain", "withdrawn", "damaged"):
            if case == "withdrawn":
                register.withdraw(keys[1], next(iter(register.WITHDRAWAL_REASONS)), self.records, self.data)
            if case == "damaged":
                path = self.data / "submissions/3.json"
                record = load(path)
                record["submitted"]["documents"][0]["hops"] = 5
                save(path, record)
            site = self.site(case)
            index = load(site / "api/v1/index.json")
            self.assertEqual(index["unavailable_submissions"], [3] if case == "damaged" else [])
            self.assertEqual(index["run"], run)
            for path in ("index.html", "submission-order.html"):
                page = Markup((site / path).read_text()).text
                self.assertIn(heading, page)
                self.assertIn("Listed ontologies 1 listing", page)
                if case == "damaged":
                    self.assertIn("could not display 1 record.", page)

    def test_unidentified_run_keys_do_not_acquire_a_kind(self):
        rows = [entry(1, ROOT), dict(entry(2, LEAF), practice=True)]
        known = [r["key"] for r in rows]
        for missing in ("unknown", {"ref": "x"}):
            run = dict(checked_at="2099-01-06T05:17:00Z", checked=known + [missing], read=known,
                       not_received=[missing], not_checked=1)
            page = Markup(pages.home(rows, run)).text
            self.assertIn("3 attempted · 2 read (1 listing and 1 practice entry) · "
                          "1 not received · 1 not attempted", page)
