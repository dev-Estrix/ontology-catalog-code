import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ontology_catalog.earlier import _load, prior
from ontology_catalog.keys import BFO, valid


RECORDS = Path(__file__).resolve().parents[1] / "catalog"
ONE = dict(key="one", former_id="a", ontology_iri="https://example.org/A#",
           submit_first="https://example.org/A#", submit_second="https://files.example.org/one")
TWO = dict(key="two", former_id="b", ontology_iri=None,
           submit_first="http://example.org/B", submit_second="https://files.example.org/two")
OTHER = "https://example.org/unrelated"


class EarlierTests(unittest.TestCase):
    def test_register_is_complete(self):
        rows = _load(RECORDS)
        self.assertEqual(len(rows), 184)
        self.assertEqual(len({r["key"] for r in rows}), 184)
        self.assertEqual(len({r["former_id"] for r in rows}), 184)
        self.assertTrue(all(valid(r["key"]) and (r["key"] == BFO) == (r["former_id"] == "bfo")
                            for r in rows))
        self.assertTrue(all(set(r) == set(ONE) for r in rows))
        self.assertEqual(sum(r["ontology_iri"] is not None for r in rows), 165)
        self.assertEqual(sum(r["submit_first"] is not None for r in rows), 166)
        self.assertEqual(sum(r["submit_second"] is not None for r in rows), 109)

    def test_absent_changed_or_unreserved_stops(self):
        with tempfile.TemporaryDirectory() as folder:
            records = Path(folder)
            with self.assertRaises(ValueError):
                prior(records, None, OTHER)
            (records / "november-keys.json").write_text(json.dumps([ONE]))
            with self.assertRaises(ValueError):
                prior(records, None, OTHER)
        with patch("ontology_catalog.earlier.reserved", return_value=frozenset()):
            with self.assertRaises(ValueError):
                prior(RECORDS, None, OTHER)

    @patch("ontology_catalog.earlier._load", return_value=[ONE, TWO])
    def test_matches(self, _):
        self.assertEqual(prior(RECORDS, "http://EXAMPLE.org/A/", OTHER), ("one", ["a"], False))
        self.assertEqual(prior(RECORDS, ONE["ontology_iri"], ONE["submit_second"]), ("one", ["a"], False))
        self.assertEqual(prior(RECORDS, None, "http://FILES.example.org/one/"), ("one", ["a"], True))
        self.assertEqual(prior(RECORDS, None, "https://example.org/B#"), ("two", ["b"], True))
        self.assertEqual(prior(RECORDS, None, TWO["submit_second"]), ("two", ["b"], True))
        self.assertIsNone(prior(RECORDS, None, OTHER))
        self.assertIsNone(prior(RECORDS, "https://example.org/a", OTHER))
        # November recorded no IRI for this entry. One that the file declares now contradicts nothing.
        for iri, address in ((OTHER, TWO["submit_first"]), (OTHER, TWO["submit_second"]), (TWO["submit_first"], OTHER)):
            with self.subTest(iri=iri, address=address):
                self.assertEqual(prior(RECORDS, iri, address), ("two", ["b"], True))

    @patch("ontology_catalog.earlier._load", return_value=[ONE, TWO])
    def test_conflicting_leads(self, _):
        for iri, address in [(OTHER, ONE["submit_first"]), (OTHER, ONE["submit_second"]), (ONE["submit_second"], OTHER),
                             (ONE["ontology_iri"], TWO["submit_first"]), (TWO["submit_first"], ONE["submit_second"]),
                             ("", OTHER)]:
            with self.subTest(iri=iri, address=address), self.assertRaises(ValueError):
                prior(RECORDS, iri, address)

    def test_ambiguous(self):
        duplicate = dict(ONE, key="three", former_id="c")
        with patch("ontology_catalog.earlier._load", return_value=[ONE, duplicate]):
            for iri in (ONE["ontology_iri"], None):
                with self.assertRaises(ValueError):
                    prior(RECORDS, iri, ONE["submit_second"])
