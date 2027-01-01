"""Compare what the issue and the page say with what the curator can do."""

from unittest import TestCase

from tests.test_as_entered import CHOICE, Forest, NAME, NEW, OLD
from tests.test_pages import Markup


class MoveDisplay(Forest, TestCase):
    def page(self, step):
        return Markup((self.site(step) / "submissions/2/index.html").read_text())

    def test_move_expires_and_a_new_check_can_restore_the_choice(self):
        key = self.listed()
        for text in self.reply.read_text(), self.page("offered").text:
            self.assertIn("before the next check of the listing", text)
        self.on(2, self.submit, None)
        stale = self.page("stale").text
        self.assertEqual(self.choice(2), "")
        self.assertIn("needs a fresh check", stale)
        self.assertIn("close and reopen this issue at least six hours", stale)
        self.assertNotIn("moves this listing", stale)
        self.on(3, self.submit, 2, NEW)
        self.assertIn("moves this listing", self.page("again").text)
        self.assertEqual(self.on(4, self.approve, 2, NEW, *CHOICE), key)

    def test_duplicate_keeps_both_versions_and_names_the_right_way_to_retry(self):
        key = self.listed()
        self.assertIsNone(self.on(2, self.approve, 2, NEW))
        page = self.page("duplicate")
        self.assertIn(f"../../ontologies/{key}/index.html#versions", page.links)
        for phrase in (NEW, OLD, "Their files can differ", "moves this listing"):
            self.assertIn(phrase, page.text)
        self.assertNotIn("Forest 2020", page.text)
        self.on(3, self.submit, None)
        stale = self.page("expired").text
        self.assertIn("enter the address on a new form", stale)
        self.assertNotIn("close and reopen this issue", stale)
        self.assertNotIn("moves this listing", stale)

    def test_day_of_the_submission_check_is_not_the_day_of_the_move(self):
        key = self.listed()
        self.on(4, self.approve, 2, NEW, *CHOICE)
        page = Markup((self.site("moved") / f"ontologies/{key}/index.html").read_text())
        self.assertIn("Listing address since 2099-01-04", page.text)
        self.assertIn("2099-01-01", page.text)
        self.assertIn("submission’s reading in check 2", page.text)
        self.assertIn(NAME, page.text)
        self.assertGreaterEqual(page.text.count("Address for this check"), 4)
        self.assertNotIn("Listing address at this check", page.text)
