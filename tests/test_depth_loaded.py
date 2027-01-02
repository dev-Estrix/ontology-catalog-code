"""A nesting stop proves a failed isolated load only at a unique position."""

from unittest import TestCase

from ontology_catalog import evidence, exchange, groups, reading
from tests.practice import ORIGIN, ROOT, Practice, turtle
from tests.test_limits_restore import isolated


class DepthLoaded(TestCase):
    def check_loads(self, headers, blanks, expected):
        counted = [doc for doc in headers["documents"] if doc["syntax"]]
        report = isolated({"documents": counted}, "axiom-depth", blanks)
        check = evidence.combine(headers, report)
        self.assertEqual(evidence.validate(check, ROOT, stored=False), check)
        row = dict(key="wood", name="Wood", listed=check, practice=False)
        groups.attach([row])
        for items in (exchange._imports(check), row["connections"]["import_closure"]):
            self.assertEqual([item["loaded"] for item in items], expected)
            self.assertEqual([item["received"]["loaded"] for item in items], expected)

    def test_unique_trailing_blank_and_ambiguous_or_joint_stops(self):
        source = Practice()
        targets = [ORIGIN + "/a", ORIGIN + "/b"]
        source.routes[ROOT] = 200, turtle(ROOT, targets)
        for iri in targets:
            source.routes[iri] = 200, turtle(iri)
        headers = reading.inspect(ROOT, source)
        for blanks, expected in (([2], [None, False]), ([1, 2], [None, None]), ([], [None, None])):
            with self.subTest(blanks=blanks):
                self.check_loads(headers, blanks, expected)

    def test_earlier_parse_failure_and_skipped_header_do_not_shift_the_limit(self):
        source = Practice()
        targets = [ORIGIN + "/" + suffix for suffix in "abcd"]
        source.routes[ROOT] = 200, turtle(ROOT, targets)
        source.routes[targets[0]] = 404, b""
        for iri in targets[1:]:
            source.routes[iri] = 200, turtle(iri)
        headers = reading.inspect(ROOT, source)
        self.check_loads(headers, [1, 3], [False, False, None, False])
