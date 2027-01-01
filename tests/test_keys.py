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
        # A full stop after the host names the same host.
        self.assertEqual(normalized("https://example.org./Leaf"), normalized("https://example.org/Leaf"))

    def test_any_other_port_is_a_part_of_the_name(self):
        base = normalized("http://EXAMPLE.org:8443/Leaf#")
        self.assertEqual(base, normalized("https://example.org:8443/Leaf"))
        for iri in ("https://example.org/Leaf", "https://example.org:4430/Leaf", "https://example.org:08443/Leaf",
                    "https://example.org/8443/Leaf"):
            self.assertNotEqual(base, normalized(iri))
        # The port of the other scheme is not the one that the scheme means.
        for one, other in (("https://example.org:80/Leaf", "http://example.org:80/Leaf"),
                           ("http://example.org:443/Leaf", "https://example.org:443/Leaf")):
            self.assertNotEqual(normalized(one), normalized(other))

    def test_name_of_another_scheme_is_compared_as_written(self):
        for one, other in (("urn:example:Leaf", "URN:example:Leaf/#"), ("doi:10.1000/1", "doi:10.1000/1/"),
                           ("ftp://FILES.example.org/Leaf", "ftp://files.example.org/Leaf#"),
                           ("tag:me@example.org,2026:Leaf", "tag:me@example.org,2026:Leaf")):
            self.assertEqual(normalized(one), normalized(other))
        for one, other in (("urn:example:Leaf", "urn:example:leaf"), ("urn:example:Leaf", "urn:Example:Leaf"),
                           ("ftp://example.org/Leaf", "https://example.org/Leaf"),
                           ("ftp://example.org:21/Leaf", "ftp://example.org/Leaf"),
                           # Without its scheme, the web address would read like the name of another scheme.
                           ("urn:81/Leaf", "http://urn:81/Leaf")):
            self.assertNotEqual(normalized(one), normalized(other))

    def test_unsupported_inputs_do_not_bypass_review(self):
        for iri in ("", None, "leaf", "urn:", "urn:/#", "http:", "http:leaf", "http:///leaf",
                    "https://example.org:/Leaf", "https://example.org/Leaf?q=1", "urn:leaf?q",
                    "https://a:443@example.org/Leaf",
                    "ftp://me@example.org/Leaf", "https://example.org/a#b#c", "urn:a#b#c", "https://example.org/a b",
                    "urn:a b", "https://bäume.example.org/Leaf", "ftp://bäume.example.org/Leaf", "http://[::1]/Leaf",
                    "https://ex%61mple.org/Leaf"):
            with self.subTest(iri=iri), self.assertRaises(Incomparable):
                normalized(iri)
