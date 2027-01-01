"""Catalog identifiers and duplicate review using invented examples."""

from unittest import TestCase
from unittest.mock import patch

from ontology_catalog.keys import BFO, Incomparable, RegisterFault, draw, normalized, valid, reserved


def choices(sequence):
    symbols = iter(sequence)
    return lambda alphabet: next(symbols)


class KeyTests(TestCase):
    def test_reserved_keys_of_every_kind(self):
        self.assertEqual(len(reserved()), 193)
        for body in reserved():
            self.assertEqual(draw([], choices(body + "0000g0")), "oc-0000g017")

    def test_check_digits_and_alphabet(self):
        self.assertEqual(BFO, "oc-bf000088")
        for key in (BFO, "oc-zzzzzz02", "oc-qvr40m47", "oc-00ms0038"):
            self.assertTrue(valid(key), key)
        for bad in (None, 3, "", "oc-zzzzzz2", "oc-zzzzzz02\n", " oc-zzzzzz02",
                    "oc-zzzzzz٠٢", "OC-ZZZZZZ02", "oc-zzzzzz03", "ocf-bf000088",
                    "ocv-zzzzzz02", "oc-bf000087"):
            self.assertFalse(valid(bad), bad)

    def test_all_single_substitutions_and_body_transpositions(self):
        key = "oc-qvr40m47"
        for i in range(3, len(key)):
            for char in "0123456789abcdefghijklmnopqrstuvwxyz":
                if char != key[i]:
                    self.assertFalse(valid(key[:i] + char + key[i+1:]))
        for i in range(3, 8):
            self.assertFalse(valid(key[:i] + key[i+1] + key[i] + key[i+2:]))

    def test_a_damaged_table_of_reservations_is_a_fault_of_the_catalog(self):
        unreadable = UnicodeDecodeError("ascii", b"\xc3", 0, 1, "no ASCII")
        for answer in (dict(return_value="bf0000\n"), dict(side_effect=unreadable), dict(side_effect=FileNotFoundError)):
            with self.subTest(answer=answer), patch("pathlib.Path.read_text", **answer):
                for use in (reserved, lambda: draw({})):
                    with self.assertRaises(RegisterFault):
                        use()

    def test_draw_avoids_reserved_held_and_hexadecimal_suffixes(self):
        self.assertFalse(valid("oc-abcdff24"))
        self.assertFalse(valid("oc-g0000097"))
        choose = choices("bf0000" "zzzzzz" "abcdff" "g00000" "0000g0")
        self.assertEqual(draw(["oc-zzzzzz02"], choose), "oc-0000g017")
        with self.assertRaises(RegisterFault):
            draw([], choices("bf0000" * 128))
        with self.assertRaises(RegisterFault):
            draw(["oc-zzzzzz42"], choices("0000g0"))

    def test_comparison_only_discards_scheme_host_case_and_trailing_separators(self):
        base = normalized("http://EXAMPLE.org/Leaf/#")
        self.assertEqual(base, normalized("https://example.org/Leaf"))
        for iri in ("https://example.org/leaf", "https://example.org//Leaf",
                    "https://example.org/Leaf#green", "https://example.org/%4Ceaf"):
            self.assertNotEqual(base, normalized(iri))

    def test_written_default_port_says_nothing_new(self):
        for iri in ("https://example.org:443/Leaf", "HTTP://example.org:80/Leaf#", "https://example.org:443/Leaf/"):
            self.assertEqual(normalized(iri), normalized("https://example.org/Leaf"))
        self.assertEqual(normalized("https://example.org:443"), normalized("https://example.org"))

    def test_unsupported_inputs_do_not_bypass_review(self):
        for iri in ("", None, "urn:leaf", "https://example.org:80/Leaf", "http://example.org:443/Leaf",
                    "https://example.org:8443/Leaf", "https://example.org:4430/Leaf", "https://example.org:/Leaf",
                    "https://example.org/Leaf?q=1", "https://a:443@example.org/Leaf", "https://example.org/a#b#c"):
            with self.subTest(iri=iri), self.assertRaises(Incomparable):
                normalized(iri)
