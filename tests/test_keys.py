"""Catalog identifiers and duplicate review using invented examples."""

from itertools import product
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog.keys import BFO, RegisterFault, draw, normalized, place, valid, reserved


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

    def test_two_names_count_as_one_after_three_changes_and_no_other(self):
        """Each name is put together from parts. The parts alone decide which names have to be equal."""
        schemes = {"http://": "web", "https://": "web", "HTTP://": "web", "ftp://": "ftp", "FTP://": "FTP", "//": ""}
        groups, forms = {}, {}
        for scheme, user, host, port, path, query, end in product(
            schemes, ("", "Me@"), ("example.org", "EXAMPLE.org", "example.org.", "bäume.example", "BÄUME.example",
                                   "[2001:DB8::1]", "[2001:db8::1]", "ex%4Dple.org"),
            ("", ":80", ":443", ":8443", ":"), ("", "/Leaf", "/leaf", "/a b", "/a#b#c"), ("", "?Q"), ("", "/", "#/")
        ):
            if query and "#" in path:
                continue
            name = scheme + user + host + port + path + query + end
            groups.setdefault((schemes[scheme], user, host.lower(), port, path, query), set()).add(name)
            forms.setdefault(normalized(name), set()).add(name)
        self.assertCountEqual(map(frozenset, groups.values()), map(frozenset, forms.values()))

    def test_name_without_a_host_is_compared_as_written_but_for_its_end(self):
        for one, other in (("urn:example:Leaf", "urn:example:Leaf/#"), ("doi:10.1000/1", "doi:10.1000/1/"),
                           ("https:Leaf", "http:Leaf#"), ("urn:", "urn:#"), ("urn:a?b", "urn:a?b/"),
                           ("urn:a b", "urn:a b#")):
            self.assertEqual(normalized(one), normalized(other))
        for one, other in (("urn:example:Leaf", "URN:example:Leaf"), ("urn:example:Leaf", "urn:example:leaf"),
                           ("urn:a?b", "urn:a"), ("urn:81/Leaf", "http://urn:81/Leaf"), ("http:", "urn:"),
                           ("urn:https:Leaf", "urn:http:Leaf")):
            self.assertNotEqual(normalized(one), normalized(other))
        self.assertIsNone(normalized(None))

    def test_name_without_a_scheme_never_equals_one_with_a_scheme(self):
        bare = ("", "/", "#", "Leaf", ":Leaf", "//example.org/Leaf", "://example.org/Leaf", "example.org/Leaf", "http",
                "https")
        named = [scheme + rest for scheme in ("http:", "https:", "HTTPS:", "urn:", "x:") for rest in bare]
        self.assertFalse({normalized(name) for name in bare} & {normalized(name) for name in named})

    def test_written_default_port_leads_to_the_same_place(self):
        """In a name it is a part like any other. Two addresses with and without it are one place."""
        for iri, same in (("https://Example.org:443/Leaf", True), ("HTTP://example.org:80/Leaf#", True),
                          ("https://example.org:80/Leaf", False), ("http://example.org:443/Leaf", False),
                          ("https://example.org:4430/Leaf", False), ("https://example.org/a:443/Leaf", False)):
            with self.subTest(iri=iri):
                self.assertEqual(place(iri), normalized("https://example.org/Leaf" if same else iri))
                self.assertNotEqual(normalized(iri), normalized("https://example.org/Leaf"))
        self.assertEqual(place("https://example.org:443"), place("https://example.org"))
