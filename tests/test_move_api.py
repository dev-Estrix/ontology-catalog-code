"""A submission that moved a listing and one that only matched it."""

from unittest import TestCase

from ontology_catalog import register
from ontology_catalog.evidence import load
from tests.test_as_entered import CHOICE, NAME, NEW, Forest


class MoveAPI(Forest, TestCase):
    def test_submission_identifies_its_own_move_after_the_listing_moves_back(self):
        key = self.listed()
        self.assertEqual(self.on(2, self.approve, 2, NEW, *CHOICE), key)
        self.source.routes[NAME] = self.source.routes[NEW]
        self.on(3, self.submit, 3, NAME)
        self.assertEqual(self.on(4, self.approve, 3, NAME, *CHOICE), key)
        saved = {path: path.read_bytes() for path in (self.data / "submissions").glob("*.json")}
        api = self.site("moves") / "api/v1"
        listing = load(api / f"ontologies/{key}.json")
        self.assertNotIn("move", load(api / "submissions/1.json"))
        self.assertEqual([move["submission"] for move in listing["moves"]], [2, 3])
        for move in listing["moves"]:
            row = load(api / f'submissions/{move["submission"]}.json')
            self.assertEqual(row["duplicate_of"], 1)
            self.assertIsNone(row["key"])
            self.assertIsNone(row["listed"])
            self.assertEqual(row["move"], dict(move, key=key))
        for path, content in saved.items():
            self.assertEqual(path.read_bytes(), content)
            self.assertNotIn("move", load(path))

    def test_a_duplicate_alone_is_not_a_move(self):
        key = self.listed()
        self.assertIsNone(self.on(2, self.approve, 2, NEW))
        api = self.site("duplicate") / "api/v1"
        row = load(api / "submissions/2.json")
        self.assertEqual(row["duplicate_of"], 1)
        self.assertNotIn("move", row)
        self.assertNotIn("moves", load(api / f"ontologies/{key}.json"))
        self.assertEqual(self.on(3, self.approve, 2, NEW, *CHOICE), key)
        register.withdraw(key, "retired", self.records, self.data)
        row = load(self.site("withdrawn") / "api/v1/submissions/2.json")
        self.assertIsNone(row["duplicate_of"])
        self.assertNotIn("move", row)

    def test_api_explains_move_and_limits_of_version_evidence(self):
        key = self.listed()
        api = self.site("about") / "api/v1"
        limits = " ".join(load(api / "about.json")["limits"])
        history = load(api / "index.json")["scope"]["history_imports"]
        self.assertIn("ontology_iri that its file stated, the HTTP status", history)
        self.assertIn("code of its stop, if any. Older events lack these fields.", history)
        self.assertIn(history, limits)
        self.assertIn("duplicate_of", limits)
        self.assertIn("move.key", limits)
        listing = load(api / f"ontologies/{key}.json")
        version, = listing["versions"]
        self.assertNotIn("unreviewed", version)
        self.assertEqual(listing["unreviewed_submissions"], 1)
        self.assertIn("unreviewed_submissions is absent", limits)
        self.assertIn("ontology_iri_check.received", limits)
        self.assertIn("ontology_iri_check.status", limits)
        self.assertIn("does not establish who made the file", limits)
        self.assertIn("ontology_iri_check.code gives the stop code recorded for the check that requested this "
                      "address, or null if none was recorded. The stop can be in an imported file.", limits)
        self.assertIn("see stop.where", limits)
