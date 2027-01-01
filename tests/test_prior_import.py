"""A duplicate keeps the earlier response on which its advice rests."""

from datetime import UTC, datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

from tests.practice import LEAF
from tests.test_as_entered import Forest, NAME, NEW, OLD, version
from tests.test_evidence import simulated_reader
from tests.test_pages import Markup


class PriorImport(Forest, TestCase):
    def test_shared_import_disappears_between_the_two_checks(self):
        self.source.routes[NAME] = 200, version(OLD, imports=[LEAF])
        self.source.routes[NEW] = 200, version(NEW, imports=[LEAF])
        self.on(1, self.submit, 1, NAME)
        self.on(1, self.approve, 1, NAME)
        routes = self.source.routes
        responses = [routes[NEW], routes[LEAF], routes[NAME], (404, b"")]

        def read(folder, documents):
            if documents[0]["asked"] == NAME:
                clock.now.return_value += timedelta(seconds=1)
            return simulated_reader(folder, documents)

        with patch("ontology_catalog.reading.datetime") as clock, patch.object(
                self.source, "respond", side_effect=responses):
            clock.now.return_value = datetime(2099, 1, 2, 5, 0, 18, tzinfo=UTC)
            self.submit(2, NEW, reader=read)
        self.assertEqual(self.source.asked[-4:], [NEW, LEAF, NAME, LEAF])
        self.assertIsNone(self.on(3, self.approve, 2, NEW))
        page = self.site("duplicate") / "submissions/2/index.html"
        text = Markup(page.read_text()).text
        self.assertIn("HTTP 404", text)
        self.assertIn("This address returned a file on 2099-01-02 05:00:18 UTC", text)
        self.assertIn("result changed on 2099-01-02 05:00:19 UTC", text)
        self.assertNotIn("If another check also fails", text)
