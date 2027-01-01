"""Compare identity and content using invented files and an offline transport."""

from copy import deepcopy
from unittest import TestCase

from ontology_catalog import evidence, history
from ontology_catalog.reading import inspect
from tests.practice import LEAF, ROOT, Practice, turtle
from tests.test_evidence import answer


PLAIN = b"@prefix owl: <http://www.w3.org/2002/07/owl#> .\n<#Tree> a owl:Class .\n"


class ImportHeaders(TestCase):
    def test_unnamed_different_and_versioned(self):
        other = LEAF + "/other"
        for body, name, note in (
            (PLAIN, None, "no-header"),
            (turtle(other), other, "different-iri"),
            (turtle(other, version=LEAF), other, None),
        ):
            with self.subTest(note=note):
                source = Practice()
                source.routes[LEAF] = 200, body
                result = inspect(ROOT, source)
                self.assertEqual(result["outcome"], "header-only")
                self.assertIsNone(result["stop"])
                self.assertEqual(source.asked, [ROOT, LEAF])
                _, imported = result["documents"]
                self.assertEqual(imported["ontology_iri"], name)
                self.assertEqual(imported.get("import_note"), note)
                self.assertEqual(evidence.validate(result, ROOT, headers_allowed=True), result)
                edited = deepcopy(result)
                edited["documents"][1]["import_note"] = "different-iri" if not name else "no-header"
                with self.assertRaises(ValueError):
                    evidence.validate(edited, ROOT, headers_allowed=True)

    def test_headerless_import_does_not_prevent_the_next_request(self):
        source = Practice()
        later = LEAF + "/next"
        source.routes[ROOT] = 200, turtle(ROOT, [LEAF, later])
        source.routes[LEAF] = 200, PLAIN
        source.routes[later] = 200, turtle(later)
        result = inspect(ROOT, source)
        self.assertEqual(source.asked, [ROOT, LEAF, later])
        self.assertEqual(result["outcome"], "header-only")
        self.assertEqual(evidence.validate(result, ROOT, headers_allowed=True), result)

    def test_a_missing_identifier_requires_a_read_header_check(self):
        source = Practice()
        headers = inspect(ROOT, source)
        listed = evidence.combine(headers, answer(headers["documents"]))
        source.routes[ROOT] = 200, PLAIN
        unnamed = inspect(ROOT, source)
        self.assertEqual(history.project(listed, listed, unnamed), "identity-missing")
        source.routes[ROOT] = 404, b""
        failed = inspect(ROOT, source)
        self.assertEqual(history.project(listed, listed, failed), "unchanged")


class AddressChanges(TestCase):
    def test_redirect_can_change_the_version_without_changing_any_bytes(self):
        class Moved(Practice):
            def fetch(self, address, **options):
                transfer = super().fetch(address, **options)
                if address == ROOT:
                    moved = ROOT + "/new/place"
                    transfer["hops"][0].update(status=302, location=moved)
                    transfer["hops"].append(dict(address=moved, scheme="http", status=200, location=None))
                    transfer["answered"] = moved
                return transfer

        def read(source):
            source.routes[ROOT] = 200, turtle(ROOT, [LEAF], "v1")
            headers = inspect(ROOT, source)
            result = evidence.combine(headers, answer(headers["documents"]))
            return evidence.validate(result, ROOT)

        listed, moved = read(Practice()), read(Moved())
        self.assertEqual(listed["fingerprint"], moved["fingerprint"])
        self.assertNotEqual(listed["version_iri"], moved["version_iri"])
        self.assertEqual(history.project(listed, moved, moved), "address")
