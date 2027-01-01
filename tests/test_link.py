"""Exercise the transfer, header reader and evidence validator together on loopback."""

from functools import partial
from hashlib import sha256
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from ontology_catalog import evidence, reading
from tests import test_fetch as wire


ADDRESS = "https://files.example/start"
TURTLE = b"@prefix owl: <http://www.w3.org/2002/07/owl#> .\n<tree> a owl:Ontology .\n"
STAMP = "Sun, 06 Nov 1994 08:49:37 GMT"
GOOD = wire.whole(TURTLE, b"Content-Type: text/turtle; charset=UTF-8",
                  b'ETag: "tree-1"', b"Last-Modified: " + STAMP.encode())


class TransferEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.publisher = wire.Publisher(folder.name)

    def inspect(self, *answers, address=ADDRESS, stop=None):
        turn = wire.Turn(answers)
        way = wire.Way(self.publisher, turn, {}, {})
        transport = SimpleNamespace(check_address=wire.fetch.check_address,
                                    fetch=partial(wire.fetch._fetch, net=way))
        result = reading.inspect(address, transport)
        self.assertEqual(result["outcome"], "refused" if stop else "header-only")
        self.assertEqual((result["stop"] or {}).get("code"), stop)
        self.assertEqual(len(result["documents"]), 1)
        self.assertNotIn(wire.MARK, json.dumps(result))
        self.assertEqual(evidence.validate(result, address, headers_allowed=True), result)
        self.requests = [request.split(b" ")[1] for request in turn.requests]
        return result["documents"][0]

    def test_turtle(self):
        doc = self.inspect(GOOD)
        self.assertEqual(doc["asked"], ADDRESS)
        self.assertEqual(doc["answered"], ADDRESS)
        self.assertEqual(doc["ontology_iri"], "https://files.example/tree")
        self.assertEqual(doc["syntax"], "Turtle")
        self.assertEqual(doc["accept"], reading.accept_header())
        self.assertEqual(doc["media_type"], "text/turtle")
        self.assertEqual(doc["etag"], '"tree-1"')
        self.assertEqual(doc["last_modified"], STAMP)
        self.assertEqual(doc["bytes"], len(TURTLE))
        self.assertEqual(doc["sha256"], sha256(TURTLE).hexdigest())

    def test_redirect_uses_final_base_and_omits_fragments_on_wire(self):
        to = "https://store.example/data/file#label"
        doc = self.inspect(wire.moved(to.encode()), GOOD, address=ADDRESS + "#part")
        self.assertEqual(self.requests, [b"/start", b"/data/file"])
        self.assertEqual(doc["hops"][0]["location"], to)
        self.assertEqual(doc["answered"], "https://store.example/data/file")
        self.assertEqual(doc["ontology_iri"], "https://store.example/data/tree")

    def test_redirect_query_is_sent_but_not_saved(self):
        path = b"/data/file?token=" + wire.MARK.encode()
        doc = self.inspect(wire.moved(path), GOOD)
        self.assertEqual(self.requests, [b"/start", path])
        self.assertTrue(doc["hops"][0]["query_omitted"])
        self.assertTrue(doc["hops"][1]["query_omitted"])
        self.assertEqual(doc["answered"], "https://files.example/data/file")
        self.assertEqual(doc["ontology_iri"], "https://files.example/data/tree")

    def test_not_found(self):
        doc = self.inspect(b"HTTP/1.1 404 Absent\r\nContent-Length: 0\r\n\r\n",
                           stop="status-not-200")
        self.assertEqual((doc["status"], doc["stage"]), (404, "status"))

    def test_no_evidence_of_end(self):
        doc = self.inspect(wire.OK + b"\r\n" + TURTLE, address="http://files.example/start",
                           stop="body-cut")
        self.assertEqual(doc["detail"], {"reason": "end-not-shown"})
        self.assertTrue(doc["plain_http"])
        self.assertIsNone(doc["sha256"])

    def test_import_query_would_hide_a_distinct_address(self):
        imported = ("<tree> owl:imports <" + ADDRESS + "?key=" + wire.MARK + "> .").encode()
        self.inspect(wire.whole(TURTLE + imported), stop="import-query")
        self.assertEqual(self.requests, [b"/start"])

    def test_redirect_respects_a_wait_from_a_previous_transfer(self):
        turn = wire.Turn([wire.moved(b"https://store.example/again")])
        way = wire.Way(self.publisher, turn, {}, {})
        source = SimpleNamespace(check_address=wire.fetch.check_address,
                                 fetch=partial(wire.fetch._fetch, net=way))
        with TemporaryDirectory() as folder:
            result = reading.collect(ADDRESS, Path(folder), source, reading.Budget({"store.example": 60}))
        self.assertEqual(result["stop"]["code"], "retry-later")
        self.assertEqual(len(turn.requests), 1)
        self.assertEqual(evidence.validate(result, ADDRESS, headers_allowed=True), result)

    def test_path_like_etag_is_omitted(self):
        doc = self.inspect(wire.whole(TURTLE, b'ETag: "/folder/term-1"'))
        self.assertIsNone(doc["etag"])

    def test_bad_import_does_not_hide_a_later_file(self):
        for invalid in ("ftp://store.example/data", "http://store.example:8888/data"):
            imports = f"<tree> owl:imports <{invalid}>, <https://files.example/leaf> .".encode()
            turn = wire.Turn([wire.whole(TURTLE + imports), GOOD])
            way = wire.Way(self.publisher, turn, {}, {})
            source = SimpleNamespace(check_address=wire.fetch.check_address,
                                     fetch=partial(wire.fetch._fetch, net=way))
            result = reading.inspect(ADDRESS, source)
            first, refused, later = result["documents"]
            self.assertEqual(refused["stage"], "address")
            self.assertIn(refused["detail"]["rule"], ("scheme", "port"))
            self.assertEqual(later["status"], 200)
            self.assertEqual(len(turn.requests), 2)
            self.assertEqual(evidence.validate(result, ADDRESS, headers_allowed=True), result)

    def test_query_order_is_the_display_order(self):
        content = TURTLE + b"<tree> owl:imports </x/core>, </x?m=base> ."
        turn = wire.Turn([wire.whole(content), GOOD, GOOD])
        way = wire.Way(self.publisher, turn, {}, {})
        source = SimpleNamespace(check_address=wire.fetch.check_address,
                                 fetch=partial(wire.fetch._fetch, net=way))
        result = reading.inspect(ADDRESS, source)
        self.assertEqual(result["imports"], ["https://files.example/x", "https://files.example/x/core"])
        self.assertNotIn("?m=base", json.dumps(result))
        self.assertTrue(result["documents"][0]["imports_query_omitted"])
        self.assertEqual(evidence.validate(result, ADDRESS, headers_allowed=True), result)

    def test_wait_expires_without_restarting_the_job(self):
        budget = reading.Budget({"a.example": "2001-01-01T00:00:00Z", "b.example": "2099-01-01T00:00:00Z"})
        self.assertEqual(budget.waiting(), {"b.example"})

    def test_retry_after(self):
        doc = self.inspect(b"HTTP/1.1 429 Wait\r\nRetry-After: 90\r\nContent-Length: 0\r\n\r\n",
                           stop="too-many-requests")
        self.assertEqual((doc["status"], doc["retry_after_seconds"]), (429, 90))

    def test_gzip(self):
        doc = self.inspect(wire.whole(gzip.compress(TURTLE), b"Content-Encoding: gzip"),
                           stop="answer-not-read")
        self.assertEqual(doc["detail"], {"rule": "content-coding"})
        self.assertIsNone(doc["sha256"])

    def test_tls_name_mismatch(self):
        doc = self.inspect(GOOD, address="https://other.example/start", stop="tls-failed")
        self.assertEqual(self.requests, [])
        self.assertEqual(doc["detail"], {"reason": "other-name"})
        self.assertIsNone(doc["answered"])

    def test_received_a_web_page(self):
        body = b"<html><body>" + wire.MARK.encode() + b"</body></html>"
        doc = self.inspect(wire.whole(body, b"Content-Type: text/html"), stop="web-page")
        self.assertEqual(doc["sha256"], sha256(body).hexdigest())
        self.assertIsNone(doc["syntax"])
        self.assertNotIn("stage", doc)
