"""Header isolation uses invented documents and a fresh interpreter."""

from hashlib import sha256
from pathlib import Path
import json
import sys
import resource
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import first_reader
from ontology_catalog.header import HeaderError


class FirstReaderTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "body"
        self.path.write_bytes(
            b"@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
            b"<> a owl:Ontology ; owl:imports <soil> .\n"
        )
        self.base = "https://example.org/trees/leaf"
        self.asked = "https://example.org/archive"
        self.digest = sha256(self.path.read_bytes()).hexdigest()

    def read(self, **options):
        return first_reader.isolated_header(
            self.path, self.base, asked=self.asked, digest=self.digest, **options
        )

    def test_separate_reader_uses_final_address(self):
        with patch("ontology_catalog.header.read_header", side_effect=AssertionError):
            result = self.read()
        self.assertEqual(result["ontology_iri"], self.base)
        self.assertEqual(result["imports"], ["https://example.org/trees/soil"])

    def test_parser_returns_only_a_fixed_code(self):
        self.path.write_bytes(b"<html>unexpected detail</html>")
        self.digest = sha256(self.path.read_bytes()).hexdigest()
        with self.assertRaises(HeaderError) as caught:
            self.read()
        self.assertEqual(caught.exception.code, "web-page")

    def test_copy_change_before_parser_is_a_catalog_fault(self):
        self.path.write_bytes(b"<html>unexpected detail</html>")
        with self.assertRaises(ValueError):
            self.read()

    def test_worker_time_and_memory_limits_are_distinct(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired([], 1)):
            with self.assertRaises(HeaderError) as caught:
                self.read(seconds=1)
            self.assertEqual(caught.exception.code, "header-time")
        ended = subprocess.CompletedProcess([], first_reader._NO_MEMORY, stdout=b"")
        with patch.object(subprocess, "run", return_value=ended):
            with self.assertRaises(HeaderError) as caught:
                self.read()
            self.assertEqual(caught.exception.code, "header-memory")

    def test_worker_installs_a_network_guard_before_parsing(self):
        # Ask the child to create a socket only. Never attempt a connection.
        code = """
import runpy, sys, types, socket
fake = types.ModuleType("ontology_catalog.header")
class HeaderError(Exception):
    pass
fake.HeaderError = HeaderError
def parse(*args, **kwargs):
    try:
        with socket.socket():
            return {"blocked": False}
    except PermissionError:
        return {"blocked": True}
fake.read_header = parse
sys.modules[fake.__name__] = fake
runpy.run_path(sys.argv[1], run_name="__main__")
"""
        call = subprocess.run([sys.executable, "-ISB", "-c", code, str(first_reader.__file__)],
                              input=json.dumps([str(self.path), self.base, self.asked, self.digest, []]).encode(),
                              timeout=10, check=True, capture_output=True)
        self.assertEqual(json.loads(call.stdout), {"header": {"blocked": True}})

    def test_memory_exhaustion_has_its_own_worker_exit(self):
        code = """
import json, runpy, sys
def unavailable(stream):
    raise MemoryError()
json.load = unavailable
runpy.run_path(sys.argv[1], run_name="__main__")
"""
        call = subprocess.run([sys.executable, "-ISB", "-c", code, str(first_reader.__file__)],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        self.assertEqual(call.returncode, first_reader._NO_MEMORY)

    def test_abnormal_exit_is_not_a_memory_finding(self):
        ended = subprocess.CompletedProcess([], -9, stdout=b"unexpected detail")
        with patch.object(subprocess, "run", return_value=ended):
            with self.assertRaises(ValueError) as caught:
                self.read()
            self.assertNotIn("unexpected detail", str(caught.exception))

    def test_facts_beside_a_stop_are_of_a_fixed_kind(self):
        """The worker has read a hostile file. Its parent takes only what the record can hold."""
        for code, facts, allowed in (
            ("encoding-not-read", {"encoding": "Shift_JIS"}, True), ("encoding-not-read", {}, True),
            ("parse-failed", {"html_tags": True}, True), ("xml-declaration", {"xml_declaration": "not-first"}, True),
            *(("encoding-not-read", {"encoding": name}, False) for name in ("<b>", "", 7, None, "a b", "x" * 41)),
            ("parse-failed", {"encoding": "UTF-16"}, False), ("parse-failed", {"html_tags": "yes"}, False),
            ("parse-failed", {"xml_declaration": "not-first"}, False), ("xml-declaration", {}, False),
            ("xml-declaration", {"xml_declaration": "<b>"}, False), ("parse-failed", {"title": "x"}, False),
            ("parse-failed", None, False), ("parse-failed", ["html_tags"], False),
        ):
            reply = json.dumps({"stop": code, "facts": facts}).encode()
            with self.subTest(code=code, facts=facts), patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=reply)
            ), self.assertRaises(HeaderError if allowed else ValueError) as caught:
                self.read()
            if allowed:
                self.assertEqual((caught.exception.code, caught.exception.facts), (code, facts))

    def test_linux_limit_never_raises_a_tighter_existing_limit(self):
        unlimited = resource.RLIM_INFINITY
        cap = 2 * 1024**3
        for limits, expected in (((unlimited, unlimited), cap), ((cap // 2, cap), cap // 2)):
            with patch.object(first_reader.sys, "platform", "linux"), patch.object(
                resource, "getrlimit", return_value=limits
            ), patch.object(resource, "setrlimit") as apply:
                first_reader._limit_memory()
                apply.assert_called_once_with(resource.RLIMIT_AS, (expected, expected))
