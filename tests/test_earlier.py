import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ontology_catalog.earlier import Conflict, RegisterFault, _load, match
from ontology_catalog.keys import BFO, normalized, place, valid


RECORDS = Path(__file__).resolve().parents[1] / "catalog"
ONE = dict(key="one", former_id="a", ontology_iri="https://example.org/A#",
           submit_first="https://example.org/A#", submit_second="https://files.example.org/one")
TWO = dict(key="two", former_id="b", ontology_iri=None,
           submit_first="http://example.org/B", submit_second="https://files.example.org/two")
THREE = dict(key="three", former_id="c", ontology_iri="https://example.org/C", submit_first=None,
             submit_second="https://files.example.org/three")
OTHER = "https://example.org/unrelated"


def submission(iri, entered, listed=None):
    """What `match` needs of a saved submission. An older one can lack its listed address."""
    row = {"address": entered, "latest": {"ontology_iri": iri, "syntax": "Turtle"}}
    return dict(row, listed_address=listed) if listed else row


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

    def test_damaged_register_is_a_fault_of_the_catalog(self):
        with tempfile.TemporaryDirectory() as folder:
            records = Path(folder)
            with self.assertRaises(RegisterFault):
                match(records, submission(None, OTHER))
            (records / "november-keys.json").write_text(json.dumps([ONE]))
            with self.assertRaises(RegisterFault):
                match(records, submission(None, OTHER))
        with patch("ontology_catalog.earlier.reserved", return_value=frozenset()):
            with self.assertRaises(RegisterFault):
                match(RECORDS, submission(None, OTHER))
        # A caller that asks a curator about a ValueError never takes this for a question about the submission.
        self.assertFalse(issubclass(RegisterFault, ValueError))

    @patch("ontology_catalog.earlier._load", return_value=[ONE, TWO, THREE])
    def test_what_speaks_for_an_entry(self, _):
        one, two = ONE["ontology_iri"], "https://example.org/B-as-the-file-has-it"
        names = {"one": "a", "two": "b", "three": "c"}
        for iri, entered, listed, key, by in (
            # November has an IRI, and the file declares it.
            (one, ONE["submit_second"], None, "one", "both"), (one, OTHER, one, "one", "both"),
            ("http://EXAMPLE.org/A/", OTHER, ONE["submit_first"], "one", "both"),
            (one, "https://example.org/A#Tree", None, "one", "both"),
            # The IRI itself is no recorded address of this entry. Reading the file there is enough.
            (THREE["ontology_iri"], OTHER, THREE["ontology_iri"], "three", "both"),
            (THREE["ontology_iri"] + "/", OTHER, None, "three", "iri"),
            (one, OTHER, None, "one", "iri"), ("http://EXAMPLE.org/A/", OTHER, None, "one", "iri"),
            # One of the two states no IRI.
            (None, "http://FILES.example.org/one/", None, "one", "address"),
            (None, "https://example.org/B#", None, "two", "address"),
            (None, TWO["submit_second"], None, "two", "address"), (two, TWO["submit_first"], None, "two", "address"),
            (two, TWO["submit_second"] + "#Tree", two, "two", "address"),
            (TWO["submit_first"], OTHER, TWO["submit_first"], "two", "address"),
        ):
            with self.subTest(iri=iri, entered=entered, listed=listed):
                found = match(RECORDS, submission(iri, entered, listed))
                self.assertEqual((found.key, found.former_ids, found.by), (key, [names[key]], by))
        for iri in (None, "https://example.org/a"):
            self.assertIsNone(match(RECORDS, submission(iri, OTHER)))

    @patch("ontology_catalog.earlier._load", return_value=[ONE, TWO, THREE])
    def test_differences_name_what_november_recorded_and_nothing_of_the_file(self, _):
        first, second, missing = TWO["submit_first"], TWO["submit_second"], "November recorded no ontology IRI for it."
        elsewhere = f"The recorded address is {second}. The file for listing was read elsewhere, at its ontology IRI."
        for iri, entered, listed, address, facts in (
            (None, ONE["submit_second"], None, ONE["submit_second"], [
                f"November recorded the ontology IRI {ONE['ontology_iri']}, and this file declares none."]),
            (OTHER, second + "#Tree", None, second, [missing]), (None, second, None, second, [missing]),
            # Somebody else may hold the address of the IRI that the file at the recorded address declares.
            (OTHER, second, OTHER, second, [elsewhere, missing]),
            # The listed address is on record itself.
            (first, second, first, first, [missing]),
            ("http://EXAMPLE.org/A/", OTHER, None, None, [
                f"November wrote the ontology IRI as {ONE['ontology_iri']}, and this file writes it another way."]),
            (ONE["ontology_iri"], OTHER, None, None, []),
            (ONE["ontology_iri"], ONE["submit_second"], None, ONE["submit_second"], []),
        ):
            with self.subTest(iri=iri, entered=entered, listed=listed):
                row = submission(iri, entered, listed)
                found = match(RECORDS, row)
                self.assertEqual((found.address, found.differences(row)), (address, facts))
                self.assertNotIn(OTHER, " ".join(facts))
        # A header that could not be read declares neither a name nor its absence.
        row = submission(None, ONE["submit_second"])
        row["latest"]["syntax"] = None
        self.assertEqual(match(RECORDS, row).differences(row), [
            f"November recorded the ontology IRI {ONE['ontology_iri']}. The catalog could not read the header of this file."])
        # Several headers of which the reader chose none: the file declares names, so 'declares none' would be false.
        row = submission(None, ONE["submit_second"])
        row["latest"]["other_headers"] = [{"ontology_iri": OTHER}, {"ontology_iri": OTHER + "/second"}]
        facts = match(RECORDS, row).differences(row)
        self.assertEqual(facts, [
            f"November recorded the ontology IRI {ONE['ontology_iri']}. This file has several ontology headers, "
            "and the catalog’s reader chose none of them."])
        self.assertNotIn(OTHER, " ".join(facts))

    @patch("ontology_catalog.earlier._load", return_value=[ONE, TWO])
    def test_entries_that_do_not_agree_are_named(self, _):
        for iri, entered, listed, names in (
            (OTHER, ONE["submit_first"], None, ["a"]), (OTHER, ONE["submit_second"], OTHER, ["a"]),
            (ONE["submit_second"], OTHER, None, ["a"]), (ONE["ontology_iri"], TWO["submit_first"], None, ["a", "b"]),
            # A file elsewhere declares an address of an entry as its IRI. It was not read there.
            (TWO["submit_first"], OTHER, None, ["b"]), (TWO["submit_second"], OTHER, OTHER, ["b"]),
            (TWO["submit_first"], ONE["submit_second"], None, ["a", "b"]),
        ):
            with self.subTest(iri=iri, entered=entered, listed=listed), self.assertRaises(Conflict) as stop:
                match(RECORDS, submission(iri, entered, listed))
            self.assertEqual(stop.exception.former_ids, names)
        # A name of any form is held against the entry at its address.
        with self.assertRaises(Conflict):
            match(RECORDS, submission("urn:example:a?b", ONE["submit_second"]))
        self.assertIsNone(match(RECORDS, submission("urn:example:a?b", OTHER)))

    def test_name_of_another_form_takes_no_earlier_key(self):
        """No IRI of November has another scheme or a port, so no such name can be one of them."""
        rows = _load(RECORDS)
        names = [row["ontology_iri"] for row in rows if row["ontology_iri"]]
        self.assertTrue(all(name.startswith(("http://", "https://")) for name in names))
        places = {place(a) for row in rows for a in (row["submit_first"], row["submit_second"]) if a}
        self.assertNotIn(place(OTHER), places)
        for name in names:
            scheme, _, rest = name.partition("://")
            host, slash, path = rest.partition("/")
            for other in (f"ftp://{rest}", f"urn:{rest}", f"{scheme}://{host}:8443{slash}{path}",
                          f"{scheme}://{host}:{80 if scheme == 'http' else 443}{slash}{path}", f"{name}?a"):
                with self.subTest(other=other):
                    self.assertIsNone(match(RECORDS, submission(other, OTHER)))

    def test_two_entries_of_one_name(self):
        duplicate = dict(ONE, key="three", former_id="c")
        with patch("ontology_catalog.earlier._load", return_value=[ONE, duplicate]):
            for iri in (ONE["ontology_iri"], None):
                with self.assertRaises(Conflict) as stop:
                    match(RECORDS, submission(iri, ONE["submit_second"]))
                self.assertEqual(stop.exception.former_ids, ["a", "c"])
