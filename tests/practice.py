"""Test transport for one invented origin. It connects only to its own loopback server."""

from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from ontology_catalog.reading import utc_now

ORIGIN = "http://example.org"
LEAF = ORIGIN + "/leaf"
ROOT = ORIGIN + "/grove"


def turtle(address, imports=(), version=None):
    lines = ["@prefix owl: <http://www.w3.org/2002/07/owl#> .",
             f"<{address}> a owl:Ontology ."]
    if version:
        lines.append(f"<{address}> owl:versionIRI <{version}> .")
    for target in imports:
        lines.append(f"<{address}> owl:imports <{target}> .")
    lines.append(f"<{address}#Tree> a owl:Class .")
    return ("\n".join(lines) + "\n").encode()


class Practice:
    practice = True

    def __init__(self):
        self.routes = {
            ROOT: (200, turtle(ROOT, [LEAF], ROOT + "/v1")),
            LEAF: (200, turtle(LEAF)),
        }
        self.asked = []
        self.bodies = []

    @staticmethod
    def check_address(address, *, submitted=True):
        if (not address.startswith(ORIGIN + "/") or "#" in address
                or any(ord(c) <= 32 for c in address)):
            return {"code": "address-not-accepted", "rule": "test-origin"}

    def respond(self, address, accept):
        return self.routes.get(address, (404, b"no such file"))

    def fetch(self, address, *, accept, out_dir, **limits):
        assert self.check_address(address) is None
        self.asked.append(address)
        start = utc_now()
        status, body = self.respond(address, accept)
        arrived = status == 200
        path = None
        if arrived:
            path = out_dir / "document"
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
                file.write(body)
            self.bodies.append(path)
        return {
            "asked": address, "started": start, "finished": utc_now(),
            "hops": [{"address": address, "scheme": "http", "status": status, "location": None}],
            "answered": address, "status": status, "media_type": "application/octet-stream",
            "etag": None, "last_modified": None, "bytes": len(body) if arrived else None,
            "sha256": sha256(body).hexdigest() if arrived else None, "body_path": path,
            "outcome": "received" if arrived else "stopped",
            "stop": None if arrived else {"code": "status-not-200", "stage": "status", "detail": {}},
        }


@contextmanager
def server():
    class Local(Practice):
        def respond(self, address, accept):
            connection = HTTPConnection("127.0.0.1", site.server_port, timeout=3)
            try:
                connection.request("GET", urlsplit(address).path, headers={"Accept": accept})
                response = connection.getresponse()
                return response.status, response.read()
            finally:
                connection.close()

    fixture = Local()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status, body = fixture.routes.get(ORIGIN + self.path, (404, b""))
            if "text/turtle" not in self.headers.get("Accept", ""):
                status, body = 406, b""
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as site:
        thread = Thread(target=site.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield fixture
        finally:
            site.shutdown()
            thread.join(timeout=3)


if __name__ == "__main__":
    from ontology_catalog.__main__ import main

    with server() as source:
        raise SystemExit(main(transport=source))
