"""The guidance after a duplicate follows the address used for daily checks."""

from unittest import TestCase

from ontology_catalog import jobs, pages, register
from tests.practice import ORIGIN, turtle
from tests.test_as_entered import Forest, NAME, NEW
from tests.test_pages import Markup


class DuplicateAddress(Forest, TestCase):
    def messages(self, address):
        before = list(self.source.asked)
        self.on(4, self.submit, 2, address)
        page = self.site("reopened") / "submissions/2/index.html"
        self.assertEqual(self.source.asked, before)
        return self.reply.read_text(), Markup(page.read_text()).text

    def test_two_forms_for_one_address_refer_to_the_daily_check(self):
        self.both()
        self.on(1, self.submit, 1, NAME)
        self.on(1, self.submit, 2, NAME)
        self.on(2, self.approve, 1, NAME)
        self.assertIsNone(self.on(3, self.approve, 2, NAME))
        for text in self.messages(NAME):
            self.assertIn("This address is already listed", text)
            self.assertIn("daily check", text)
            self.assertNotIn("new form", text)
        self.assertEqual(jobs.intake_plan(self.data, 3, NAME)["skip"], 1)
        self.assertEqual([item["address"] for item in jobs.check_plan(self.records, self.data)["items"]], [NAME])

    def test_a_duplicate_at_another_address_can_use_a_new_form(self):
        self.listed()
        self.assertIsNone(self.on(2, self.approve, 2, NEW))
        for text in self.messages(NEW):
            self.assertIn("submit its address on a new form", text)
            self.assertNotIn("This address is already listed", text)
        self.assertIsNone(jobs.intake_plan(self.data, 3, NEW)["skip"])

    def list_other_ontology(self):
        self.listed()
        self.assertIsNone(self.on(2, self.approve, 2, NEW))
        self.source.routes[NEW] = 200, turtle(ORIGIN + "/meadow")
        self.on(3, self.submit, 3, NEW)
        return self.on(4, self.approve, 3, NEW)

    def withdraw_other_listing(self, reason):
        register.withdraw(self.list_other_ontology(), reason, self.records, self.data)

    def test_the_daily_check_at_the_duplicate_address_is_for_another_listing(self):
        other = self.list_other_ontology()
        for text in self.messages(NEW):
            self.assertIn("submission #1", text)
            self.assertIn("This address is already listed. The daily check uses this address "
                          f"for submission #3 ({other}).", text)
            self.assertNotIn("new form", text)
        self.assertEqual(jobs.intake_plan(self.data, 4, NEW)["skip"], 3)
        pending = dict(register.submissions(self.data)[2], duplicate_of=None)
        self.assertIn(f"submission #3 ({other})", pages.duplicate_advice(pending, [self.row(other)]))

    def test_retired_address_accepts_neither_a_new_form_nor_a_daily_check(self):
        self.withdraw_other_listing("retired")
        for text in self.messages(NEW):
            self.assertIn("The earlier listing at this address (submission #3) was withdrawn", text)
            self.assertNotIn("new form", text)
            self.assertNotIn("daily check", text)
        self.assertEqual(jobs.intake_plan(self.data, 4, NEW)["skip"], 3)
        self.assertNotIn(NEW, [item["address"] for item in jobs.check_plan(self.records, self.data)["items"]])
        before = list(self.source.asked)
        self.on(5, self.submit, 4, NEW)
        self.assertIn("The earlier listing was withdrawn", self.reply.read_text())
        self.assertEqual(self.source.asked, before)

    def test_withdrawal_for_identity_leaves_the_address_available(self):
        self.withdraw_other_listing("identity")
        for text in self.messages(NEW):
            self.assertIn("submit its address on a new form", text)
        self.assertIsNone(jobs.intake_plan(self.data, 4, NEW)["skip"])
