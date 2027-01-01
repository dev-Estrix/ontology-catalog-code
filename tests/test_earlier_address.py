"""An entry without an earlier IRI is known by its addresses. The register and the earlier keys work together here."""

from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import keys, register
from tests import test_jobs
from tests.practice import ORIGIN, ROOT, turtle

NAME, MIRROR = ORIGIN + "/name", "https://files.example.org/copy"


class EarlierAddress(TestCase):
    setUp, command, prepare, submit, approve, site = (getattr(test_jobs.Jobs, name) for name in (
        "setUp", "command", "prepare", "submit", "approve", "site"))

    def entries(self, *rows):
        """Put invented entries on record, each with its former name, its IRI and its two addresses."""
        made = [dict(key=keys.draw({}), former_id=name, ontology_iri=iri, submit_first=first, submit_second=second)
                for name, iri, first, second in rows]
        for change in (patch("ontology_catalog.earlier._load", return_value=made),
                       patch.object(register, "practice", return_value=False)):
            change.start()
            self.addCleanup(change.stop)
        return [row["key"] for row in made]

    def listed(self, *, own=True):
        """Submit one address. The file names itself, and its own address gives the same file if `own` is true."""
        self.source.routes = {ROOT: (200, turtle(NAME))} | ({NAME: (200, turtle(NAME))} if own else {})
        self.submit()
        self.before_approval = self.reply.read_text()
        self.page = (self.site("waiting") / "submissions/1/index.html").read_text()
        key = self.approve()
        return key and register.active(self.records, self.data)[key]

    def keeps_by_the_entered_address(self, own, address):
        key, = self.entries(("trees", None, None, ROOT))
        row = self.listed(own=own)
        self.assertIn("Only the address matches the November entry", self.before_approval)
        self.assertIn(key, self.before_approval)
        self.assertIn("Before listing", self.before_approval)
        self.assertIn("Only the address matches the November entry", self.page)
        self.assertIn(key, self.page)
        self.assertNotIn("Only the address matches", (self.site("approved") / "submissions/1/index.html").read_text())
        self.assertEqual((row["key"], row["former_ids"]), (key, ["trees"]))
        self.assertEqual((row["listed"]["ontology_iri"], row["listed_address"]), (NAME, address))
        # A home page may one day serve one part of a family. The curator has to see whose key goes to it.
        self.assertIn("issued earlier for ‘trees’. Only the address matches", self.reply.read_text())

    def test_entry_without_an_iri_keeps_its_key_by_the_entered_address(self):
        self.keeps_by_the_entered_address(False, ROOT)

    def test_it_also_keeps_it_when_the_listing_takes_the_name_as_its_address(self):
        self.keeps_by_the_entered_address(True, NAME)

    def test_entry_without_an_iri_keeps_its_key_by_the_name_of_the_file(self):
        key, = self.entries(("trees", None, NAME, MIRROR))
        self.assertEqual(self.listed()["key"], key)
        self.assertIn("Only the address matches the November entry", self.before_approval)

    def test_entry_with_the_same_iri_needs_no_remark(self):
        key, = self.entries(("trees", NAME, None, ROOT))
        self.assertEqual(self.listed()["key"], key)
        self.assertNotIn("issued earlier", self.reply.read_text())
        self.assertNotIn("Only the address matches", self.before_approval)
        self.assertNotIn("Only the address matches", self.page)

    def test_entry_with_another_iri_needs_a_curator(self):
        self.entries(("trees", ORIGIN + "/earlier", None, ROOT))
        self.assertIsNone(self.listed())
        self.assertIn("A curator must check the identity", self.reply.read_text())

    def test_two_entries_need_a_curator(self):
        self.entries(("trees", None, None, ROOT), ("shrubs", None, NAME, None))
        self.assertIsNone(self.listed())
        self.assertIn("A curator must check the identity", self.reply.read_text())

    def test_no_entry_draws_a_new_key(self):
        earlier, = self.entries(("trees", None, None, MIRROR))
        row = self.listed()
        self.assertTrue(keys.valid(row["key"]))
        self.assertNotEqual(row["key"], earlier)
        self.assertEqual(row["former_ids"], [])
        self.assertNotIn("issued earlier", self.reply.read_text())
