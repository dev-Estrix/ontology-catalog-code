"""From the address to the public evidence, with no external network."""

from contextlib import redirect_stdout, redirect_stderr
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ontology_catalog import catalog
from ontology_catalog.__main__ import main
from ontology_catalog.reading import inspect
from tests.practice import Practice, ROOT, LEAF, ORIGIN, server, turtle


class IntakeTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name) / "data"
        self.out = Path(temporary.name) / "site"
        self.source = Practice()

    def invoke(self, address=ROOT, n=17):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            exit_code = main(["intake", "--number", str(n), "--address", address,
                              "--data", str(self.data), "--out", str(self.out)], transport=self.source)
        self.assertEqual(exit_code, 0)
        self.assertFalse(stderr.getvalue())
        self.assertEqual(len(stdout.getvalue().splitlines()), 1)
        return json.loads(stdout.getvalue())

    def test_loopback_through_page_and_api(self):
        with server() as self.source:
            self.assertEqual(self.invoke(), {"number": 17, "path": "submissions/17/",
                                             "outcome": "header-only", "stop": None})
        self.assertEqual(self.source.asked, [ROOT, LEAF])
        self.assertTrue(all(not path.exists() for path in self.source.bodies))
        saved = (self.data / "submissions/17.json").read_bytes()
        record = json.loads((self.out / "api/v1/submissions/17.json").read_bytes())
        self.assertEqual(record["latest"].pop("limitations"), [])
        self.assertEqual(saved, catalog.encode(record).encode())
        self.assertTrue(record["practice"])
        self.assertIsNone(record["key"])
        self.assertIsNone(record["listed"])
        reading = record["latest"]
        self.assertEqual(reading["ontology_iri"], ROOT)
        self.assertEqual(reading["version_iri"], ROOT + "/v1")
        self.assertFalse(reading["axioms_checked"])
        self.assertEqual(reading["imports"], [LEAF])
        self.assertEqual([d["ontology_iri"] for d in reading["documents"]], [ROOT, LEAF])
        html = (self.out / "submissions/17/index.html").read_text()
        for word in ("Practice", "Header only", ROOT, ROOT + "/v1", LEAF, "Turtle", "plain HTTP",
                     "api/v1/submissions/17.json", "not imply NCOR endorsement"):
            self.assertIn(word, html)
        for target in [ROOT, LEAF]:
            body = self.source.routes[target][1]
            self.assertIn(sha256(body).hexdigest(), html)
            self.assertNotIn(body, saved)
        self.assertNotIn(str(self.data.parent).encode(), saved)
        self.assertEqual(json.loads((self.out / "api/v1/index.json").read_bytes())["count"], 0)
        self.assertNotIn(ROOT, (self.out / "index.html").read_text())

    def test_duplicate_keeps_first_number_after_reopen(self):
        catalog.intake(17, ROOT, self.data, self.source)
        duplicate = Practice()
        for num in (17, 22):
            self.assertEqual(catalog.intake(num, ROOT, self.data, duplicate)["number"], 17)
        self.assertEqual(duplicate.asked, [])
        self.assertEqual(len(catalog.submissions(self.data)), 1)
        with self.assertRaises(ValueError):
            catalog.intake(17, LEAF, self.data, self.source)

    def test_page_and_api_identify_failed_import(self):
        self.source.routes.pop(LEAF)
        self.assertEqual(self.invoke()["stop"], "status-not-200")
        row = json.loads((self.out / "api/v1/submissions/17.json").read_bytes())
        latest = row["latest"]
        self.assertIsNone(latest["fingerprint"])
        self.assertEqual(latest["documents"][-1]["status"], 404)
        page = (self.out / "submissions/17/index.html").read_text()
        for k in ("cause", "remedy", "actor"):
            self.assertIn(latest["stop"][k], page)
        self.assertIn(f"imported file 1 ({LEAF})", latest["stop"]["where"])
        self.assertIn("did not receive imported file 1", page)
        self.assertIn(LEAF, page)
        self.assertIn("HTTP 404", page)

    def test_no_submission_secret(self):
        self.assertEqual(self.invoke("http://token@example.org/file")["stop"], "address-not-accepted")
        self.assertFalse(self.source.asked)
        for root in [self.data, self.out]:
            for p in root.rglob("*"):
                if p.is_file():
                    self.assertNotIn(b"token@example", p.read_bytes())

    def test_service_fault_is_separate(self):
        def unable(*args):
            raise RuntimeError("hidden technical details")
        self.source.respond = unable
        response = self.invoke()
        self.assertEqual(response["outcome"], "error")
        self.assertEqual(response["stop"], "catalog-error")
        self.assertNotIn("hidden technical details", (self.out / "submissions/17/index.html").read_text())
        self.assertEqual(catalog.intake(18, ROOT, self.data, Practice())["number"], 17)
        self.assertEqual(catalog.intake(19, LEAF, self.data, Practice())["latest"]["outcome"], "header-only")

    def test_cycle_and_import_only_change(self):
        first = inspect(ROOT, self.source)
        self.source.routes[LEAF] = (200, turtle(LEAF, [ROOT]))
        other = inspect(ROOT, self.source)
        self.assertEqual(self.source.asked, [ROOT, LEAF, ROOT, LEAF])
        self.assertEqual(first["documents"][0]["sha256"], other["documents"][0]["sha256"])
        self.assertNotEqual(first["fingerprint"], other["fingerprint"])

    def test_import_by_version_and_wrong_import(self):
        self.source.routes[LEAF] = (200, turtle(ORIGIN + "/plant", version=LEAF))
        self.assertEqual(inspect(ROOT, self.source)["outcome"], "header-only")
        self.source.routes[LEAF] = (200, turtle(ORIGIN + "/other"))
        self.assertEqual(inspect(ROOT, self.source)["documents"][1]["import_note"], "different-iri")

    def test_limit_is_checked_before_next_request(self):
        for i in range(7):
            self.source.routes[LEAF + str(i)] = (200, turtle(LEAF + str(i), [LEAF + str(i + 1)]))
        result = inspect(LEAF + "0", self.source)
        self.assertEqual(result["stop"]["code"], "import-limit")
        self.assertEqual(len(self.source.asked), 6)

    def test_fragment_recorded_and_omitted_on_the_wire(self):
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF + "#", LEAF + "#Tree"])
        row = catalog.intake(4, ROOT + "#title", self.data, self.source)
        self.assertEqual(row["address"], ROOT + "#title")
        self.assertEqual(self.source.asked, [ROOT, LEAF])
        self.assertEqual(row["latest"]["imports"], [LEAF + "#", LEAF + "#Tree"])
        self.assertEqual(catalog.intake(8, ROOT, self.data, self.source)["number"], 4)
        self.assertEqual(self.source.asked, [ROOT, LEAF])

    def test_query_kept_out_of_the_records(self):
        response = self.invoke(ROOT + "?token=example")
        self.assertEqual(response["stop"], "address-query")
        self.assertFalse(self.source.asked)
        self.assertNotIn("token=example", (self.data / "submissions/17.json").read_text())

    def test_retry_rechecks_a_stopped_submission(self):
        self.source.routes.pop(LEAF)
        before = catalog.intake(4, ROOT, self.data, self.source)
        self.assertEqual(before["latest"]["outcome"], "refused")
        after = catalog.intake(4, ROOT, self.data, Practice())
        self.assertEqual(after["latest"]["outcome"], "header-only")
        self.assertEqual(list(catalog.submissions(self.data)), [4])

    def test_other_syntax_is_a_catalog_limit(self):
        for body in (b"Ontology(<urn:test>)", b"Prefix: ex: <urn:test>", b"format-version: 1.2"):
            self.source.routes[LEAF] = 200, body
            stop = inspect(LEAF, self.source)["stop"]
            self.assertEqual(stop["code"], "unsupported-syntax")
            self.assertIn("maintainers", stop["actor"])

    def test_page_is_not_an_ontology(self):
        self.source.routes[ROOT] = (200, b"<html>hidden technical details</html>")
        self.assertEqual(self.invoke()["stop"], "web-page")
        self.assertNotIn("hidden technical details", (self.out / "submissions/17/index.html").read_text())
