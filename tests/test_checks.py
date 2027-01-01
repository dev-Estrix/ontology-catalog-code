"""Check document claims using only local examples and the standard library."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ontology_catalog.checks import validate_documents
from ontology_catalog.reading import MAX_BYTES, MAX_DEPTH, MAX_DOCUMENTS, _receive
from tests.practice import LEAF, ROOT, Practice, turtle


class Documents(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.transport = Practice()
        self.sequence = 0
        self.root = self.example(ROOT, [LEAF])
        self.leaf = self.example(LEAF, [], 1, ROOT)

    def example(self, url, imports, depth=0, parent=None):
        self.sequence += 1
        self.transport.routes[url] = 200, turtle(url, imports)
        record, _, _ = _receive(url, self.folder / str(self.sequence), self.transport)
        record.update(syntax="Turtle", ontology_iri=url, imports=imports, depth=depth, imported_by=parent)
        return record

    def reject(self, docs, *, address=ROOT, partial=False):
        with self.assertRaises(ValueError):
            validate_documents(docs, address, partial=partial)

    def test_no_recorded_name_holds_a_query(self):
        for field, value in (("ontology_iri", ROOT + "?a"), ("version_iri", ROOT + "?a#v"),
                             ("other_headers", [ROOT + "?a"]), ("imports", [LEAF, LEAF + "?a"])):
            with self.subTest(field=field):
                validate_documents([self.root, self.leaf], ROOT)
                self.reject([dict(self.root, **{field: value}), self.leaf], partial=True)
        validate_documents([dict(self.root, version_iri=ROOT + "#v?a"), self.leaf], ROOT)

    def test_scope(self):
        validate_documents([self.root, self.leaf], ROOT)
        self.reject([self.root])
        self.reject([self.leaf, self.root])
        self.reject([self.root, self.leaf, self.leaf], partial=True)
        self.reject([self.root, self.leaf], address=LEAF)
        self.reject([])
        validate_documents([], ROOT, partial=True)
        validate_documents([self.root], ROOT, partial=True)
        self.leaf["ontology_iri"] = LEAF + "/ontology"
        self.reject([self.root, self.leaf])
        validate_documents([self.root, self.leaf], ROOT, partial=True)
        self.leaf["version_iri"] = LEAF
        validate_documents([self.root, self.leaf], ROOT)
        self.leaf["imports"] = [ROOT]
        validate_documents([self.root, self.leaf], ROOT)

    def test_breadth_first_first_parent_and_no_skips(self):
        b = LEAF + "2"
        c = LEAF + "3"
        self.root["imports"].append(b)
        self.leaf["imports"].append(c)
        second = self.example(b, [c], 1, ROOT)
        child = self.example(c, [], 2, LEAF)
        docs = [self.root, self.leaf, second, child]
        validate_documents(docs, ROOT)
        validate_documents(docs[:3], ROOT, partial=True)
        self.reject([self.root, self.leaf, child], partial=True)
        self.reject([self.root, second], partial=True)
        child["imported_by"] = b
        self.reject(docs, partial=True)

    def test_max_depth(self):
        docs = []
        parent, url = None, ROOT
        for n in range(MAX_DEPTH + 1):
            next_url = LEAF + str(n)
            docs.append(self.example(url, [next_url], n, parent))
            parent, url = url, next_url
        self.reject(docs)
        validate_documents(docs, ROOT, partial=True)
        self.reject(docs + [self.example(url, [], MAX_DEPTH + 1, parent)], partial=True)
        docs[-1]["imports"] = []
        validate_documents(docs, ROOT)

    def test_max_documents(self):
        imports = sorted(LEAF + str(i) for i in range(MAX_DOCUMENTS - 1))
        self.root["imports"] = imports
        docs = [self.root] + [self.example(url, [], 1, ROOT) for url in imports]
        validate_documents(docs, ROOT)
        self.root["imports"].append(LEAF + "z")
        self.reject(docs, partial=True)
        self.reject(docs + [docs[-1]], partial=True)
        validate_documents([self.root], ROOT, partial=True)

    def test_bad_shapes(self):
        for k in self.root:
            bad = self.root.copy()
            del bad[k]
            self.reject([bad, self.leaf])
        for key, bad in (
            ("unrecognized", True), ("bytes", True), ("bytes", MAX_BYTES + 1),
            ("bytes", 0), ("sha256", "xx"), ("media_type", "unknown value"),
            ("media_type", "text/turtle;charset=utf-8"), ("started", "2027-02-30T10:20:30Z"),
            ("finished", "2027-02-01T10:20:30"), ("finished", "0001-01-01T00:00:00Z"),
            ("syntax", "xml"), ("version_iri", "urn:space here"), ("ontology_iri", "path"),
            ("imports", [LEAF, LEAF]), ("imports", [{}]), ("imports", LEAF), ("depth", False),
            ("plain_http", 1), ("status", 404), ("status", 200.0), ("answered", LEAF),
            ("hops", []), ("accept", "text/html"), ("retry_after_seconds", 1),
            ("stage", "body"), ("body_path", "body"),
        ):
            with self.subTest(field=key):
                self.reject([dict(self.root, **{key: bad}), self.leaf])

    def test_addresses(self):
        for url in (
            "http://example.org:443/", "http://example.org:/", "https://example.org:80/",
            "https://example.org/#", "https://example.org/a#b", "https://example.org/a b",
            "https://example.org/a\n", "http://user@example.org/", "urn:example",
            "https://", "https://localhost/", "https://127.0.0.1/", "https://[::1]/",
            "https://example.org/%xx", "https://example.org/" + "x"*2000,
        ):
            with self.subTest(url=url[:35]):
                bad = deepcopy(self.root)
                bad.update(asked=url, answered=url, plain_http=url.startswith("http:"), imports=[])
                bad["hops"][0].update(address=url, scheme=url.partition(":")[0])
                self.reject([bad], address=url)

    def test_redirect(self):
        target = "https://example.org:443/new"
        r = self.root
        r["hops"][0].update(status=301, location=target)
        r["hops"].append(dict(address=target, scheme="https", status=200, location=None))
        r["answered"] = target
        validate_documents([r, self.leaf], ROOT)
        for key, bad in (("status", "301"), ("location", None), ("scheme", "https"),
                         ("address", LEAF), ("extra", None)):
            d = deepcopy(r)
            d["hops"][0][key] = bad
            self.reject([d, self.leaf])
        r["hops"][1].update(location=LEAF, status=302)
        r["hops"].append(dict(address=LEAF, scheme="http", status=200, location=None))
        r["answered"] = LEAF
        validate_documents([r, self.leaf], ROOT)       # it began over http, so no step was protected
        secure, r = "https://example.org/a", self.example(ROOT, [])
        for scheme in ("https", "http"):
            to = scheme + "://example.org/b"
            d = dict(r, asked=secure, answered=to, ontology_iri=secure, plain_http=False, hops=[
                dict(address=secure, scheme="https", status=301, location=to),
                dict(address=to, scheme=scheme, status=200, location=None)])
            if scheme == "https":
                validate_documents([d], secure)
            else:                                       # a chain that began over https never leaves it
                self.reject([d], address=secure)
                self.reject([dict(d, plain_http=True)], address=secure)

    def test_partial_headers_and_failed_transfers(self):
        d = self.leaf
        d.update(ontology_iri=None, syntax=None)
        validate_documents([self.root, d], ROOT, partial=True)
        self.reject([self.root, d])
        d.update(sha256=None, bytes=None, stage="status", status=429, retry_after_seconds=60)
        d["hops"][0]["status"] = 429
        validate_documents([self.root, d], ROOT, partial=True)
        self.reject([self.root, d])
        self.reject([self.root, dict(d, retry_after_seconds=True)], partial=True)
        for status in (503, 500):
            hops = [dict(d["hops"][0], status=status)]
            other = dict(d, status=status, hops=hops)
            if status == 503:
                validate_documents([self.root, other], ROOT, partial=True)
            else:
                self.reject([self.root, other], partial=True)
        self.reject([self.root, dict(d, sha256="1"*64)], partial=True)
        self.reject([self.root, dict(d, ontology_iri=LEAF)], partial=True)
        self.reject([self.root, d, self.root], partial=True)
        del d["retry_after_seconds"]
        d.update(hops=[], answered=None, status=None, media_type=None, stage="lookup")
        validate_documents([self.root, d], ROOT, partial=True)

    def test_redirect_bound(self):
        r = self.root
        for i in range(6):
            r["answered"] = ROOT + str(i)
            r["hops"][-1].update(status=302, location=r["answered"])
            r["hops"].append(dict(address=r["answered"], scheme="http", status=200, location=None))
            if i < 5:
                validate_documents([r, self.leaf], ROOT)
        self.reject([r, self.leaf])

    def test_body_stop_and_early_stop(self):
        d = dict(self.root, bytes=None, sha256=None, stage="body", syntax=None,
                 ontology_iri=None, imports=[])
        validate_documents([d], ROOT, partial=True)
        d["stage"] = "status"
        self.reject([d], partial=True)
        d.update(hops=[], answered=None, status=None, media_type=None, stage="connect")
        validate_documents([d], ROOT, partial=True)
        self.reject([dict(d, stage="unknown")], partial=True)
        self.reject([dict(d, stage=None)], partial=True)

    def test_attempt_times_in_order(self):
        d = dict(self.leaf, started="0001-01-01T00:00:00Z")
        self.reject([self.root, d])
