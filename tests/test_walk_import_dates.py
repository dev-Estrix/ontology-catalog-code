"""Repeated checks whose individual import digests do not fit in the history."""

from unittest import TestCase

from ontology_catalog import history, pages
from ontology_catalog.reading import fingerprint
from tests.test_pages import Markup, matching_report, reading, row


class LongImportHistory(TestCase):
    def test_first_match_stays_put_when_import_lists_exceed_the_history_limit(self):
        addresses = ["https://example.org/" + "p" * 900 + str(i) for i in range(40)]
        item = row()
        events = []
        match_lines = []
        for day in range(1, 6):
            check = reading(day, item["listed"]["version_iri"])
            check["imports"] = addresses
            for i, iri in enumerate(addresses):
                digest = ("b" if i == 0 and day >= 3 else "a") * 64
                check["documents"].append(dict(asked=iri, answered=iri, depth=1, status=200,
                                               ontology_iri=iri, version_iri=None, syntax="Turtle",
                                               sha256=digest, imports=[], query_omitted=False))
            check["owl"] = matching_report(check)
            check["fingerprint"] = fingerprint(check["documents"])
            events.append(history._event(check, events, None))
            self.assertTrue(events[-1]["read"])
            self.assertNotIn("imports", events[-1])
            self.assertNotIn("imports_as_in", events[-1])
            if day == 1:
                item["listed"] = check
            if day < 3:
                continue
            item.update(history=events, latest=check, last_successful=check, change="imports")
            page = Markup(pages.home([item])).text
            start = page.index("The first matching fingerprint")
            match_lines.append(page[start:].split("The main file", 1)[0])
        first, second, third = match_lines
        self.assertEqual(first, second)
        self.assertEqual(first, third)
        self.assertIn("2026-01-03 10:00:00 UTC", first)
        self.assertNotIn("first separate record", first)
        self.assertEqual(first.count(" UTC"), 1)
