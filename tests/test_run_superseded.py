"""The latest run distinguishes superseded attempts from other recorded outcomes."""

from copy import deepcopy
from unittest import TestCase

from ontology_catalog import pages
from tests.test_pages import Markup


class Superseded(TestCase):
    def summary(self, **fields):
        run = dict(checked_at="2027-01-02T05:17:00Z", **fields)
        saved = deepcopy(run)
        rows = [dict(key=k, practice=k.startswith("p")) for k in run["checked"]]
        text = Markup(pages._run_summary(run, rows)).text
        self.assertEqual(run, saved)
        return text.split("UTC · ")[1]

    def test_only_superseded_attempts_in_other_are_split_out(self):
        text = self.summary(checked=["a", "b", "p"], read=["a"], not_received=[], other=["b", "p"],
                            skipped={"p": "same-or-newer-check", "x": "same-or-newer-check"})
        self.assertEqual(text, "3 attempted (2 listings and 1 practice entry) · 1 read (1 listing) · "
                         "0 not received · 1 other attempt (1 listing) · 1 superseded by a newer check (1 practice entry)")

    def test_practice_run_with_no_other_results(self):
        text = self.summary(checked=["p1", "p2"], read=["p1"], not_received=[], other=["p2"],
                            skipped={"p2": "same-or-newer-check"})
        self.assertEqual(text, "2 practice entries attempted · 1 read · 0 not received · 1 superseded by a newer check")

    def test_old_counts_and_unrelated_skips_keep_their_labels(self):
        for fields in (dict(other=1), dict(other=["b"]), dict(other=["b"], skipped={"x": "result-too-old"})):
            text = self.summary(checked=["a", "b"], read=["a"], not_received=[], **fields)
            self.assertEqual(text, "2 attempted · 1 read · 0 not received · 1 other attempt")
