"""The hosted log identifies a broken test without printing values from the check."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from unittest import FunctionTestCase, TestCase, TestSuite, defaultTestLoader
from unittest.mock import patch

from ontology_catalog.__main__ import main


class Selftest(TestCase):
    def run_suite(self, suite, expected):
        out, err = StringIO(), StringIO()
        with patch.object(defaultTestLoader, "discover", return_value=suite), redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(["selftest"]), expected)
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn("hidden", out.getvalue())
        return json.loads(out.getvalue())

    def test_error_failure_and_skip(self):
        class Probe(TestCase):
            __qualname__ = "Probe"

            def test_error(self):
                with self.subTest(address="hidden"):
                    raise ValueError("hidden")

            def test_failure(self):
                self.fail("hidden")

            def test_skip(self):
                self.skipTest("hidden")

        self.assertEqual(self.run_suite(defaultTestLoader.loadTestsFromTestCase(Probe), 1), {
            "tests": 3, "failures": 1, "errors": 1, "skipped": ["reason withheld"],
            "problems": [
                {"outcome": "error", "test": __name__ + ".Probe.test_error", "exception": "ValueError"},
                {"outcome": "failure", "test": __name__ + ".Probe.test_failure", "exception": "AssertionError"},
            ],
        })

    def test_unexpected_identifiers(self):
        class Probe(TestCase):
            def id(self):
                return "hidden/data"

            def runTest(self):
                raise type("hidden/data", (Exception,), {})()

        report = self.run_suite(TestSuite([Probe()]), 1)
        self.assertEqual(report["problems"], [{"outcome": "error", "test": "unknown", "exception": "Exception"}])

    def test_fixture_error_and_success(self):
        class Broken(TestCase):
            __qualname__ = "Broken"

            @classmethod
            def setUpClass(cls):
                raise OSError("hidden")

        report = self.run_suite(TestSuite([Broken()]), 1)
        self.assertEqual(report["problems"], [{
            "outcome": "error", "test": f"setUpClass ({__name__}.Broken)", "exception": "OSError",
        }])
        self.assertEqual(self.run_suite(TestSuite([FunctionTestCase(lambda: None)]), 0),
                         {"tests": 1, "failures": 0, "errors": 0, "skipped": []})
