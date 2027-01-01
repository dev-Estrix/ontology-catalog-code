"""Boundary cases for the header process, submitted addresses and saved readings."""

from pathlib import Path
import os
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import accept, catalog, evidence, jobs, reading
from ontology_catalog.stops import explain
from tests.practice import LEAF, ROOT, Practice, turtle, ORIGIN


def names(count, padding=0):
    return [f"{LEAF}/{i:04}/" + "x" * padding for i in range(count)]


class Limits(TestCase):
    def test_only_the_runner_directory_is_a_hard_stop(self):
        from ontology_catalog.disclosure import check_runner, protect, WITHHELD
        folder = "/tmp/active-job"
        with patch.dict(os.environ, RUNNER_TEMP=folder):
            for value in (folder, folder + "/copy", "document " + folder + "/2"):
                with self.assertRaises(ValueError):
                    check_runner({"title": value})
            for value in (folder + "-example", "/tmp/other"):
                doc = {"title": "See " + value}
                result = protect(dict(doc, documents=[doc]))
                self.assertEqual(result["title"], WITHHELD)
                self.assertEqual(result["withheld_values"], 1)
            title = "See https://example.org/tmp/ontology"
            doc = {"title": title}
            self.assertEqual(protect(dict(doc, documents=[doc]))["title"], title)

    def test_stored_email_identifiers_are_rejected_by_both_validators(self):
        from ontology_catalog import checks, header
        for scheme in ("mailto", "mAiLtO"):
            value = scheme + ":user@example.org"
            with self.assertRaises(header.HeaderError):
                header._iri(value)
            with self.assertRaises(ValueError):
                checks._iri(value)

    def test_identifiers_of_one_computer_are_rejected_by_both_validators(self):
        from ontology_catalog import checks, header
        for value in ("C:/" + "Users/a/x.owl", "d:/x.owl", "C:%5Cx.owl", "file:x", "jar:file:/C:/x.jar!/x.owl",
                      "ZIP:File:/x", "jar:C:/x.owl", "git+file:///x.owl", "jar:file:%2Fx.owl"):
            with self.subTest(value=value):
                with self.assertRaises(header.HeaderError):
                    header._iri(value)
                with self.assertRaises(ValueError):
                    checks._iri(value)
        for value in ("urn:x:y", "x:y", ORIGIN + "/C:/x", ORIGIN + "/profile:/x", "tag:example.org,2026:x",
                      "urn:example:file:formats", "urn:example:File:1", "profile:x", ORIGIN + "/a#file:x"):
            with self.subTest(value=value):
                self.assertEqual(header._iri(value), value)
                checks._iri(value)

    def test_excerpts_withhold_paths_and_mail_addresses_but_no_web_address(self):
        from ontology_catalog.disclosure import protect, WITHHELD
        for text, hidden in (("source:/" + "home/a/x", True), ("[/tmp/x]", True), ("Trees, user@example.org", True),
                             ("user@example.org-2026", True), ("<us\u00e9r@example.xn--p1ai>", True),
                             ("Trees @ 2026", False), ("See https://example.org/home/x", False), ("v1.0@beta", False),
                             ("See https://example.org/shapes@next.dist/x", False), ('"Trees"@en', False)):
            with self.subTest(text=text):
                doc = {"title": text}
                self.assertEqual(protect(dict(doc, documents=[doc]))["title"], WITHHELD if hidden else text)

    def test_direct_command_cannot_evade_the_hosted_plan(self):
        from ontology_catalog.__main__ import parse, run
        options = parse(["intake", "--number", "1", "--address", ROOT, "--data", str(self.data)])
        with patch.dict(os.environ, GITHUB_ACTIONS="true", GITHUB_REPOSITORY="example/site"):
            code, reply = run(options, None)
        self.assertEqual(code, 1)
        self.assertEqual(reply["error"], "use-plan-fetch-isolated-read-and-accept")
        self.assertFalse(catalog.submissions(self.data))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.source = Practice()

    def check_stop(self, result, code):
        self.assertEqual(result["outcome"], "refused")
        self.assertEqual(result["stop"]["code"], code)
        self.assertIsNone(result["fingerprint"])
        self.assertEqual(evidence.validate(result, ROOT), result)

    def test_refused_addresses_never_reach_the_transport_or_record(self):
        suffixes = ("?hidden=value", "#hidden value", "#hidden\nvalue",
                    "#hidden#again", "#hidden%zz", "#hidden" + "x" * 2000)
        for number, suffix in enumerate(suffixes, 1):
            with self.subTest(number=number):
                address = ROOT + suffix
                code = "address-query" if suffix.startswith("?") else "address-not-accepted"
                item, = jobs.intake_plan(self.data, number, address)["items"]
                self.assertEqual(item["stop"], code)
                self.assertIsNone(item["address"])
                row = catalog.intake(number, address, self.data, self.source)
                self.assertIsNone(row["address"])
                self.assertEqual(row["latest"]["stop"]["code"], code)
                self.assertNotIn("hidden", catalog.encode(catalog.submissions(self.data)[number]))
        self.assertEqual(self.source.asked, [])

    def test_unencodable_label_still_has_a_saved_result(self):
        body = turtle(ROOT) + br'<> <http://www.w3.org/2000/01/rdf-schema#label> "x\uD800" .'
        self.source.routes[ROOT] = 200, body
        row = catalog.intake(1, ROOT, self.data, self.source)
        self.assertEqual(catalog.submissions(self.data)[1], row)
        self.check_stop(row["latest"], "header-limit")

    def test_deep_import_preserves_root_and_later_evidence(self):
        later = LEAF + "/next"
        last = LEAF + "/third"
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF, later, last])
        self.source.routes[LEAF] = 200, b"<s> <p> " + b"[ <p> " * 600 + b"<o>" + b" ]" * 600 + b" ."
        self.source.routes[last] = 200, turtle(last)
        result = reading.inspect(ROOT, self.source)
        self.check_stop(result, "header-depth")
        self.assertEqual(self.source.asked, [ROOT, LEAF, later, last])
        root, nested, absent, final = result["documents"]
        self.assertEqual(root["ontology_iri"], ROOT)
        self.assertEqual(nested["stop"]["code"], "header-depth")
        self.assertEqual(absent["stop"]["code"], "status-not-200")
        self.assertEqual(final["ontology_iri"], last)

    def test_header_size_stops_before_following_any_import(self):
        huge = turtle(ROOT) + b"".join(f"<{iri}> a owl:Ontology .\n".encode() for iri in names(1025))
        for body in (huge, turtle(ROOT, names(1025)), turtle(ROOT, names(60, 1100)),
                     turtle(ROOT, [LEAF.ljust(2001, "x")]),
                     turtle(ROOT, [LEAF + "#fragment?" + "x" * 2001])):
            with self.subTest(size=len(body)):
                source = Practice()
                source.routes[ROOT] = 200, body
                result = reading.inspect(ROOT, source)
                self.check_stop(result, "header-limit")
                self.assertEqual(source.asked, [ROOT])
                self.assertEqual(result["imports"], [])
                self.assertEqual(result["other_headers"], [])

    def test_scope_budget_is_checked_before_transfer(self):
        for field, code in (("remaining", "scope-bytes"), ("deadline", "scope-time")):
            with self.subTest(code=code):
                budget = reading.Budget()
                setattr(budget, field, 0)
                result = reading.collect(ROOT, self.data, self.source, budget)
                self.check_stop(result, code)
                self.assertEqual(self.source.asked, [])

    def test_scope_counts_distinct_requested_documents(self):
        self.source.routes[ROOT] = 200, turtle(ROOT, names(100))
        result = reading.inspect(ROOT, self.source)
        self.check_stop(result, "import-limit")
        self.assertEqual(self.source.asked, [ROOT])
        self.assertEqual(len(result["imports"]), 100)
        root, = result["documents"]
        for count in (1, 99):
            shortened = dict(root, imports=names(count))
            altered = reading.reading([shortened], stop=result["stop"], reader=evidence.HEADER)
            with self.assertRaises(ValueError):
                evidence.validate(altered, ROOT)

    def test_reader_limits_also_apply_to_reconstructed_results(self):
        self.source.routes[ROOT] = 200, turtle(ROOT)
        root, = reading.inspect(ROOT, self.source)["documents"]
        for field, values in (("imports", names(1025)), ("other_headers", names(1025)),
                              ("other_headers", names(60, 1100))):
            with self.subTest(field=field, size=len(values)):
                stop = explain("import-limit", imported=True) if field == "imports" else None
                document = dict(root, **{field: values})
                altered = reading.reading([document], stop=stop, reader=evidence.HEADER)
                with self.assertRaises(ValueError):
                    evidence.validate(altered, ROOT, headers_allowed=True)

    def test_accept_rejects_a_future_check_time(self):
        self.source.routes.pop(LEAF)
        result = reading.inspect(ROOT, self.source)
        start = result["documents"][0]["started"]
        self.assertEqual(accept._checked(result, ROOT, start), result)
        future = dict(result, checked_at="2099-02-01T14:10:00Z")
        with self.assertRaises(ValueError):
            accept._checked(future, ROOT, start)
