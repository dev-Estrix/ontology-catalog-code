"""Offline tests of ontology_catalog.fetch, against an invented publisher on loopback.

Everything that the publisher serves is made up, and nothing leaves the machine. `Way` stands in the
place of the module's way out: its lookup gives addresses that look public, which the module checks
like any other, and its connection leads from each of them to the invented publisher. So the rule
against private addresses stays in force in every case here.

The certificates are made anew for each run by the `openssl` program.
"""

import datetime
import errno
import hashlib
import importlib
import inspect
import ipaddress
import json
import os
import re
import socket
import ssl
import stat
import struct
import subprocess
import tempfile
import threading
import time
import unittest
import warnings
from unittest import mock

fetch = importlib.import_module("ontology_catalog.fetch")

MARK = "made-up-mark"                          # stands in hostile texts; no record may hold it
FILE = b"@prefix : <urn:x#> .\n:a :b :c .\n" * 4000                                # 128,000 bytes
OK = b"HTTP/1.1 200 OK\r\n"
ACCEPT, AGENT = "text/turtle, application/rdf+xml;q=0.9", "Invented-Catalog/1.0 (+made up)"
KEYS = ["asked", "query_omitted", "started", "finished", "hops", "answered", "status",
        "media_type", "etag", "last_modified", "bytes", "sha256", "body_path", "base", "outcome",
        "stop"]
# The words that the rest of the program is built on. A change here is a change for all of it.
STAGES = ("address", "lookup", "connect", "tls", "request", "redirect", "status", "body")
CODES = ("address-not-accepted", "retry-later", "host-not-found", "host-not-public", "connect-failed",
         "tls-failed", "timed-out", "answer-not-read", "redirect-limit", "redirect-not-accepted",
         "status-not-200", "too-many-requests", "too-large", "body-cut")


def length(n):
    return b"Content-Length: %d\r\n" % n


def whole(body=FILE, *headers):
    return OK + b"".join(h + b"\r\n" for h in headers) + length(len(body)) + b"\r\n" + body


def chunk(body):
    return b"%x\r\n" % len(body) + body + b"\r\n"


def chunked(*parts):
    return OK + b"Transfer-Encoding: chunked\r\n\r\n" + b"".join(parts)


def moved(to, status=b"302 Found"):
    return b"HTTP/1.1 " + status + b"\r\nLocation: " + to + b"\r\n" + length(0) + b"\r\n"


def then_break_off(data):
    """Sends the data and ends the connection without the close that TLS asks for."""
    return lambda sock: sock.sendall(data)


def then_reset(data):
    def act(sock):
        sock.sendall(data)
        time.sleep(0.1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    return act


def drip(start, seconds):
    """Sends a start and then one byte at a time, for longer than the fetch may take."""
    def act(sock):
        sock.sendall(start)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            sock.sendall(b"x")
            time.sleep(0.05)
    return act


def silent(sock):
    """Reads on and answers nothing, until the other side goes."""
    while sock.recv(1024):
        pass


# What `openssl ca` needs to sign a certificate with its own key, for any pair of dates.
SIGNING = """
[ca]
default_ca = invented
[invented]
database = {0}/index.txt
serial = {0}/serial
new_certs_dir = {0}
default_md = sha256
policy = any
x509_extensions = names
[any]
commonName = supplied
[names]
subjectAltName = {1}
extendedKeyUsage = {2}
[req]
distinguished_name = nothing
[nothing]
"""


class Turn:
    """What one case serves, and what the publisher saw of it."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.requests, self.names, self.protocols = [], [], []


class Publisher:
    """An invented publisher: a plain port, a TLS port, and a port that speaks TLS 1.1 at most.

    Every connection belongs to the turn that opened it, so that a late one takes nothing away from
    the next case.
    """

    def __init__(self, folder):
        self.turns, self.news, self.here = {}, threading.Condition(), threading.local()
        self.trust = os.path.join(folder, "trust.pem")
        contexts = {"good": self._certificate(folder, "good", "files.example", "store.example"),
                    "other": self._certificate(folder, "other", "elsewhere.example"),
                    "expired": self._certificate(folder, "expired", "expired.example", end=2002),
                    "early": self._certificate(folder, "early", "early.example", start=2048),
                    "client": self._certificate(folder, "client", "client.example", use="clientAuth"),
                    "unknown": self._certificate(folder, "unknown", "unknown.example")}
        with open(self.trust, "w") as trust:
            for name in ("good", "other", "expired", "early", "client"):
                with open(os.path.join(folder, name + ".pem")) as certificate:
                    trust.write(certificate.read())

        def by_name(sock, name, _):
            self.here.turn.names.append(name)
            sock.context = contexts.get((name or "").split(".")[0], contexts["good"])

        contexts["good"].sni_callback = by_name
        contexts["good"].set_alpn_protocols(["h2", "http/1.1"])
        old = self._load(folder, "good")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            old.set_ciphers("DEFAULT@SECLEVEL=0")
            old.minimum_version = ssl.TLSVersion.TLSv1
            old.maximum_version = ssl.TLSVersion.TLSv1_1
        self.plain = self._listen(None)
        self.tls = self._listen(contexts["good"])
        self.old = self._listen(old)

    @staticmethod
    def _load(folder, name):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(os.path.join(folder, name + ".pem"), os.path.join(folder, name + ".key"))
        return context

    def _certificate(self, folder, name, *hosts, start=2001, end=2049, use="serverAuth"):
        at = os.path.join(folder, name)
        os.mkdir(at)
        for file, text in (("index.txt", ""), ("serial", "01\n"), ("signing.cnf", SIGNING.format(
                at, ",".join("DNS:" + host for host in hosts), use))):
            with open(os.path.join(at, file), "w") as out:
                out.write(text)
        settings = ["-config", os.path.join(at, "signing.cnf")]
        for command in (
                ["req", "-new", *settings, "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=" + name,
                 "-keyout", at + ".key", "-out", at + ".csr"],
                ["ca", "-batch", "-selfsign", *settings, "-keyfile", at + ".key", "-in", at + ".csr",
                 "-out", at + ".pem", "-notext", "-startdate", f"{start}0101000000Z",
                 "-enddate", f"{end}0101000000Z"]):
            done = subprocess.run(["openssl", *command], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, timeout=60)
            if done.returncode:
                raise RuntimeError("openssl " + command[0] + " failed: " + done.stdout)
        return self._load(folder, name)

    def _listen(self, context):
        listener = socket.create_server(("127.0.0.1", 0), backlog=64)

        def serve():
            while True:
                sock, _ = listener.accept()
                threading.Thread(target=self._answer, args=(sock, context), daemon=True).start()

        threading.Thread(target=serve, daemon=True).start()
        return listener.getsockname()[1]

    def open_for(self, turn, port):
        """Says to which turn the connection from this port belongs."""
        with self.news:
            self.turns[port] = turn
            self.news.notify_all()

    def _answer(self, sock, context):
        """Gives the next answer of the turn: bytes, or an act with the connection."""
        sock.settimeout(10)
        try:
            port = sock.getpeername()[1]
            with self.news:
                self.news.wait_for(lambda: port in self.turns, 10)
                turn = self.here.turn = self.turns.pop(port)
            answer = turn.answers.pop(0) if turn.answers else b""
            if getattr(answer, "before_tls", False):
                answer(sock)
                return
            if context:
                sock = context.wrap_socket(sock, server_side=True)
                turn.protocols.append(sock.selected_alpn_protocol())
            request = b""
            while b"\r\n\r\n" not in request:
                if not (data := sock.recv(4096)):
                    return
                request += data
            turn.requests.append(request)
            if callable(answer):
                answer(sock)
                return
            sock.sendall(answer)
            if context:
                sock.unwrap()                                       # the close that TLS asks for
        except (OSError, KeyError):
            pass
        finally:
            sock.close()


def before_tls(act):
    """The same act, but with the connection as it is before TLS begins."""
    def marked(sock):
        act(sock)
    marked.before_tls = True
    return marked


class Way(fetch._Net):
    """The way out of the tests. Every connection ends at the invented publisher."""

    def __init__(self, publisher, turn, hosts, routes):
        self.publisher, self.turn, self.hosts, self.routes = publisher, turn, hosts, routes
        self.lookups, self.connections, self.limits = [], [], []

    def lookup(self, host, port):
        self.lookups.append(host)
        found = self.hosts.get(host, ["1.2.3.4"])
        if isinstance(found, Exception):
            raise found
        return found() if callable(found) else found

    def connect(self, address, port, seconds):
        self.connections.append((address, port))
        self.limits.append(seconds)
        route = self.routes.get(address, {80: self.publisher.plain, 443: self.publisher.tls}[port])
        if isinstance(route, Exception):
            raise route
        if route == "no answer":
            time.sleep(seconds)
            raise TimeoutError
        sock = super().connect("127.0.0.1", route, seconds)
        self.publisher.open_for(self.turn, sock.getsockname()[1])
        return sock

    def context(self):
        context = super().context()
        context.load_verify_locations(self.publisher.trust)
        return context


class Stubborn(socket.socket):
    """A connection that does not keep its limit of time."""

    def settimeout(self, seconds):
        pass


class StubbornTls(ssl.SSLSocket):
    """The same under TLS. A server that floods session tickets makes any connection behave so."""

    def settimeout(self, seconds):
        pass


class Held(Way):
    """A way out on which only the guard can end a wait."""

    def connect(self, *to):
        sock = super().connect(*to)
        sock.setblocking(True)
        return Stubborn(fileno=sock.detach())

    def context(self):
        context = super().context()
        context.sslsocket_class = StubbornTls
        return context


def setUpModule():
    global FOLDER, PUBLISHER
    FOLDER = tempfile.TemporaryDirectory()
    PUBLISHER = Publisher(FOLDER.name)


def tearDownModule():
    FOLDER.cleanup()


class FetchCase(unittest.TestCase):
    """What all cases share: the act of asking, and what has to hold for every record."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = folder.name
        self.addCleanup(os.umask, os.umask(0))      # so that the mode of a file is the module's act

    def ask(self, *answers, address="https://files.example/file", hosts=None, routes=None,
            way=Way, **options):
        """Serves the answers, one for each connection in turn, and gives the record."""
        self.turn = Turn(answers)
        self.way = way(PUBLISHER, self.turn, hosts or {}, routes or {})
        settings = {"accept": ACCEPT, "user_agent": AGENT, "max_bytes": 1 << 20,
                    "timeout_seconds": 5, "max_redirects": 5, "out_dir": self.out} | options
        record = fetch._fetch(address, net=self.way, **settings)
        self.hold(record, address)
        return record

    def hold(self, record, address):
        """What has to hold for every record, whatever the case."""
        self.assertEqual(list(record), KEYS)
        shown = re.sub(r"\?[^#]*", "", address, count=1) if isinstance(address, str) else address
        self.assertEqual((record["asked"], record["query_omitted"]), (shown, shown != address))
        for name in ("started", "finished"):
            self.assertRegex(record[name], r"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
        self.base = record["base"]                       # for the run alone, query and all
        self.assertNotIn(MARK, json.dumps(record | {"base": None}))
        for hop in record["hops"]:
            self.assertEqual(list(hop), ["address", "scheme", "status", "location", "query_omitted"])
            self.assertIs(type(hop["status"]), int)
            for shown in filter(None, (hop["address"], hop["location"])):
                self.assertIsNone(fetch.check_address(shown))
                self.assertNotIn("?", shown)
            self.assertNotIn("#", hop["address"])
        answered = record["hops"][-1] if record["hops"] else None
        if record["stop"] and STAGES.index(record["stop"]["stage"]) < STAGES.index("redirect"):
            answered = None                                 # the end of the chain gave no answer
        self.assertEqual((record["answered"], record["status"]),
                         (answered["address"], answered["status"]) if answered else (None, None))
        files = os.listdir(self.out)
        if record["outcome"] == "received":
            self.assertIsNone(record["stop"])
            self.assertEqual(record["status"], 200)
            self.assertEqual(record["base"].partition("?")[0], record["answered"])
            self.assertEqual([os.path.join(self.out, name) for name in files], [record["body_path"]])
            with open(record["body_path"], "rb") as file:
                body = file.read()
            self.assertEqual(record["bytes"], len(body))
            self.assertEqual(record["sha256"], hashlib.sha256(body).hexdigest())
            self.assertEqual(stat.S_IMODE(os.stat(record["body_path"]).st_mode), 0o600)
            os.unlink(record["body_path"])
            self.body = body
        else:
            self.assertEqual(record["outcome"], "stopped")
            self.assertEqual(files, [])
            self.assertEqual([record[k] for k in ("bytes", "sha256", "body_path", "base")], [None] * 4)
            stop = record["stop"]
            self.assertEqual(list(stop), ["code", "stage", "detail"])
            self.assertIn(stop["code"], CODES)
            self.assertIn(stop["stage"], STAGES)
            field, words = fetch.WORDS.get(stop["code"], (None, ()))
            for name, value in stop["detail"].items():
                if name == field:
                    self.assertIn(value, words)
                else:
                    self.assertIsInstance(value, (int, float, type(None)))
            self.assertIn(field, [None, *stop["detail"]])

    PLAIN = "http://files.example/a"             # without TLS, so that little time goes by before

    def late(self, stage, *answers, seconds=1.2, **options):
        """Asks with a limit that runs out, and holds the record and the clock to it."""
        start = time.monotonic()
        record = self.ask(*answers, timeout_seconds=seconds, **options)
        self.assertLess(time.monotonic() - start, seconds + 1.4)
        self.assertStop(record, stage or record["stop"]["stage"], "timed-out", seconds=seconds,
                        reason="one-document")
        return record

    def assertStop(self, record, stage, code, **detail):
        self.assertEqual(record["outcome"], "stopped")
        stop = record["stop"]
        self.assertEqual((stop["stage"], stop["code"]), (stage, code))
        self.assertEqual(stop["detail"], stop["detail"] | detail)

    def assertReceived(self, record, body=FILE):
        self.assertEqual((record["outcome"], record["stop"]), ("received", None))
        self.assertEqual(self.body, body)


class Addresses(FetchCase):
    """check_address, and what fetch does with an address that it refuses."""

    ACCEPTED = ["http://files.example/a", "https://files.example", "https://files.example:443/a/../b",
                "HTTP://Files.Example:80/", "https://files.example/%C3%A9;v=1,2/(x)*'$!",
                "https://xn--bcher-kva.example/", "https://files.locals/", "https://files.example/" + "a" * 1978,
                "https://files.example/core#", "https://files.example#a?b", "https://files.example/#/a?b"]
    WITH_QUERY = ["https://files.example/a?b=c", "https://files.example?a", "https://files.example/?",
                  "https://files.example/a?b#c", "https://files.example/a?@elsewhere.example/"]

    def test_accepted(self):
        for address in self.ACCEPTED:
            with self.subTest(address[:60]):
                self.assertIsNone(fetch.check_address(address))
                self.assertIsNone(fetch.check_address(address, submitted=False))
                self.assertEqual(fetch.shown(address), address)

    def test_a_query_is_refused_only_where_a_person_submits_it(self):
        for address in self.WITH_QUERY:
            with self.subTest(address):
                refusal = {"code": "address-not-accepted", "rule": "query"}
                self.assertEqual(fetch.check_address(address), refusal)
                self.assertEqual(fetch.check_address(address, submitted=True), refusal)
                self.assertIsNone(fetch.check_address(address, submitted=False))

    REFUSED = [
        ("https://files.example/" + "a" * 1979, "too-long"),
        ("https://bücher.example/a", "host-not-ascii"), ("https://files.example。/", "host-not-ascii"),
        ("https://files.example/a b", "character"), ("https://files.example/a\n", "character"),
        ("https://files.example/\x00", "character"), ("https://files.example/\x7f", "character"),
        (" https://files.example/", "character"), ("https://files.example/é", "character"),
        ("https://files.example/100%", "character"), ("https://files.example/%zz", "character"),
        ("https://files.example/<b>", "character"), ('https://files.example/"', "character"),
        ("https://files.example\\@elsewhere.example/", "character"),
        ("https://files.example/a[1]", "character"), ("https://files.example/`id`", "character"),
        ("https://files.example/a#b#c", "character"), ("https://files.example/a#é", "character"),
        ("https://[::1]/", "character"), ("https://[::ffff:127.0.0.1]:443/", "character"),
        ("", "not-absolute"), ("files.example/a", "not-absolute"), ("/a", "not-absolute"),
        ("//files.example/a", "not-absolute"), ("https:files.example/a", "not-absolute"),
        ("https:/files.example/a", "not-absolute"), ("#a", "not-absolute"),
        (None, "not-absolute"), (7, "not-absolute"),
        ("ftp://files.example/a", "scheme"), ("file:///etc/hosts", "scheme"),
        ("javascript:alert(1)", "scheme"), ("urn:x", "scheme"), ("files.example:443/a", "scheme"),
        ("https://user@files.example/", "user-name"), ("https://a:b@files.example/", "user-name"),
        ("https://@files.example/", "user-name"),
        ("https:///a", "host-name"), ("https://", "host-name"), ("https://:443/", "host-name"),
        ("https://localhost/", "host-name"), ("https://files/", "host-name"),
        ("https://files.local/", "host-name"), ("https://files.localhost/", "host-name"),
        ("https://127.0.0.1/", "host-name"), ("https://1.2.3.4/", "host-name"),
        ("https://2130706433/", "host-name"), ("https://0x7f.1/", "host-name"),
        ("https://127.1/", "host-name"), ("https://files.example./", "host-name"),
        ("https://.files.example/", "host-name"), ("https://files..example/", "host-name"),
        ("https://-files.example/", "host-name"), ("https://files_1.example/", "host-name"),
        ("https://fil%65s.example/", "host-name"), ("https://files.example.1/", "host-name"),
        ("https://" + "a" * 64 + ".example/", "host-name"),
        ("https://" + "a." * 124 + "example/", "host-name"),
        ("https://files.example:80/", "port"), ("http://files.example:443/", "port"),
        ("https://files.example:8443/", "port"), ("https://files.example:/", "port"),
        ("https://files.example:0443/", "port"), ("https://files.example:443:443/", "port"),
    ]

    def test_refused(self):
        for address, rule in self.REFUSED:
            with self.subTest(str(address)[:60]):
                refusal = {"code": "address-not-accepted", "rule": rule}
                self.assertEqual(fetch.check_address(address), refusal)
                self.assertEqual(fetch.check_address(address, submitted=False), refusal)
        self.assertEqual({rule for _, rule in self.REFUSED} | {"query"}, set(fetch.RULES))

    def test_a_refused_address_is_not_asked(self):
        for address, rule in self.REFUSED:
            with self.subTest(str(address)[:60]):
                record = self.ask(address=address)
                self.assertStop(record, "address", "address-not-accepted", rule=rule)
                self.assertEqual((self.way.lookups, record["hops"], record["answered"]), ([], [], None))

    def test_the_check_makes_no_request(self):
        with mock.patch("socket.getaddrinfo", side_effect=AssertionError), \
                mock.patch("socket.socket", side_effect=AssertionError):
            self.assertIsNone(fetch.check_address("https://files.example/a"))


class Lookups(FetchCase):
    """One lookup for each hop, public addresses alone, and a connection to one of them."""

    NOT_PUBLIC = [
        ("0.0.0.0", "unspecified"), ("0.1.2.3", "unspecified"), ("::", "unspecified"),
        ("127.0.0.1", "loopback"), ("127.9.9.9", "loopback"), ("::1", "loopback"),
        ("10.0.0.1", "private"), ("172.16.0.1", "private"), ("172.31.255.255", "private"),
        ("192.168.1.1", "private"), ("fc00::1", "private"), ("fd12:3456::1", "private"),
        ("100.64.0.1", "shared"), ("100.127.255.255", "shared"),
        ("169.254.169.254", "link-local"), ("fe80::1", "link-local"), ("fe80::1%1", "link-local"),
        ("224.0.0.1", "multicast"), ("239.255.255.255", "multicast"), ("ff02::1", "multicast"),
        ("168.63.129.16", "platform"),
        ("192.0.0.8", "reserved"), ("192.0.2.1", "reserved"), ("198.18.0.1", "reserved"),
        ("198.51.100.1", "reserved"), ("203.0.113.1", "reserved"), ("192.88.99.1", "reserved"),
        ("192.31.196.1", "reserved"), ("192.52.193.1", "reserved"), ("192.175.48.1", "reserved"),
        ("198.19.255.255", "reserved"), ("192.0.0.170", "reserved"), ("2620:4f:8000::1", "reserved"),
        ("240.0.0.1", "reserved"), ("255.255.255.255", "reserved"), ("2001:db8::1", "reserved"),
        ("2001::1", "reserved"), ("2002:7f00:1::1", "reserved"), ("64:ff9b::7f00:1", "reserved"),
        ("3fff::1", "reserved"), ("fec0::1", "reserved"), ("100::1", "reserved"),
        ("4000::1", "reserved"), ("::127.0.0.1", "reserved"), ("no address", "reserved"),
        ("::ffff:127.0.0.1", "loopback"), ("::ffff:10.0.0.1", "private"),
        ("::ffff:169.254.169.254", "link-local"), ("::ffff:100.64.0.1", "shared"),
        ("::ffff:168.63.129.16", "platform"),
    ]
    PUBLIC = ["1.2.3.4", "9.255.255.255", "11.0.0.0", "100.63.255.255", "100.128.0.0", "126.0.0.1",
              "128.0.0.1", "169.253.0.1", "172.15.0.1", "172.32.0.1", "192.167.0.1", "192.169.0.1",
              "223.255.255.255", "168.63.129.15", "168.63.129.17", "2a00::1", "2600::1",
              "::ffff:1.2.3.4"]

    def test_an_address_that_is_not_public_refuses_the_hop(self):
        for address, kind in self.NOT_PUBLIC:
            for found in ([address], ["1.2.3.4", address], [address, "1.2.3.4"]):
                with self.subTest(found):
                    record = self.ask(whole(), hosts={"files.example": found})
                    self.assertStop(record, "lookup", "host-not-public", kind=kind)
                    self.assertEqual((self.way.connections, record["hops"]), ([], []))
        self.assertEqual({kind for _, kind in self.NOT_PUBLIC}, set(fetch.WORDS["host-not-public"][1]))

    def test_a_public_address_is_connected_to_itself(self):
        for address in self.PUBLIC:
            with self.subTest(address):
                self.assertReceived(self.ask(whole(), hosts={"files.example": [address]}))
                self.assertEqual(self.way.connections, [(address, 443)])

    def test_nothing_passes_that_the_standard_library_calls_private(self):
        """A wide net beside the table: a step through the whole of IPv4, and through IPv6."""
        for number in range(0, 1 << 32, 65521 * 13):
            ip = ipaddress.ip_address(number)
            if not ip.is_global or ip.is_multicast or ip.is_reserved:
                self.assertIsNotNone(fetch._not_public(str(ip)), ip)
        for start in range(1 << 16):
            ip = ipaddress.ip_address(start << 112 | 1)
            if not ip.is_global or ip.is_multicast or ip.is_reserved:
                self.assertIsNotNone(fetch._not_public(str(ip)), ip)

    def test_one_lookup_for_each_hop(self):
        """The second answer of this lookup is private. Nobody asks for it."""
        answers = iter([["1.2.3.4"], ["127.0.0.1"]])
        record = self.ask(moved(b"https://store.example/b"), whole(),
                          hosts={"files.example": lambda: next(answers), "store.example": ["5.6.7.8"]})
        self.assertReceived(record)
        self.assertEqual(self.way.lookups, ["files.example", "store.example"])
        self.assertEqual(self.way.connections, [("1.2.3.4", 443), ("5.6.7.8", 443)])

    def test_a_redirect_to_a_host_that_is_not_public(self):
        record = self.ask(moved(b"https://store.example/b"), hosts={"store.example": ["10.0.0.1"]})
        self.assertStop(record, "lookup", "host-not-public", kind="private")
        self.assertEqual(self.way.connections, [("1.2.3.4", 443)])
        self.assertEqual(record["hops"][-1]["location"], "https://store.example/b")
        self.assertEqual([hop["status"] for hop in record["hops"]], [302])

    def test_a_host_that_asked_for_fewer_requests_is_left_alone(self):
        limited = self.ask(b"HTTP/1.1 429 Slow\r\nRetry-After: 60\r\n\r\n", address="https://store.example/a")
        self.assertStop(limited, "status", "too-many-requests", retry_after_seconds=60)
        blocked = {"store.example": 60}                            # as the caller may keep it
        record = self.ask(whole(), address="https://Store.Example/b", blocked_hosts=blocked)
        self.assertStop(record, "lookup", "retry-later")
        self.assertEqual((self.way.lookups, record["hops"]), ([], []))
        record = self.ask(moved(b"HTTPS://Store.Example/b"), whole(), blocked_hosts=blocked)
        self.assertStop(record, "lookup", "retry-later")
        self.assertEqual(self.way.lookups, ["files.example"])
        self.assertEqual([hop["location"] for hop in record["hops"]], ["HTTPS://Store.Example/b"])
        self.assertReceived(self.ask(moved(b"/b"), whole(), blocked_hosts=blocked))

    def test_a_host_that_is_not_found(self):
        for found, reason in (
                (socket.gaierror(socket.EAI_NONAME, MARK), "no-address"), ([], "no-address"),
                (socket.gaierror(socket.EAI_AGAIN, MARK), "lookup-failed"),
                (socket.gaierror(socket.EAI_FAIL, MARK), "lookup-failed"),
                (OSError(errno.ENETUNREACH, MARK), "lookup-failed")):
            with self.subTest(repr(found)):
                record = self.ask(hosts={"files.example": found})
                self.assertStop(record, "lookup", "host-not-found", reason=reason)

    def test_every_argument_is_passed_on(self):
        given = {"accept": "a/b", "user_agent": "c", "max_bytes": 1, "timeout_seconds": 2,
                 "max_redirects": 3, "out_dir": "d", "seconds_left": 4, "blocked_hosts": {"f"}}
        with mock.patch.object(fetch, "_fetch") as inner:
            self.assertIs(fetch.fetch("e", **given), inner.return_value)
        (address,), passed = inner.call_args
        self.assertIs(type(passed.pop("net")), fetch._Net)
        self.assertEqual((address, passed), ("e", given))

    def test_the_module_has_no_switch(self):
        """The function that the program calls takes these arguments alone, and checks the addresses."""
        self.assertEqual(list(inspect.signature(fetch.fetch).parameters),
                         ["address", "accept", "user_agent", "max_bytes", "timeout_seconds",
                          "max_redirects", "out_dir", "seconds_left", "blocked_hosts"])
        row = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        with mock.patch("socket.getaddrinfo", return_value=[row]) as lookup, \
                mock.patch("socket.socket", side_effect=AssertionError):
            record = fetch.fetch("https://files.example/a", accept=ACCEPT, user_agent=AGENT,
                                 max_bytes=9, timeout_seconds=5, max_redirects=0, out_dir=self.out)
        self.hold(record, "https://files.example/a")
        self.assertStop(record, "lookup", "host-not-public", kind="loopback")
        lookup.assert_called_once()
        self.assertEqual(lookup.call_args.args, ("files.example.", 443))     # the whole name alone


class Connections(FetchCase):
    """The connection itself, and the ways in which it fails."""

    HOSTS = {"files.example": ["1.1.1.1", "2.2.2.2", "3.3.3.3", "4.4.4.4", "5.5.5.5"]}

    def test_the_next_address_is_tried(self):
        refused = ConnectionRefusedError(errno.ECONNREFUSED, MARK)
        record = self.ask(whole(), hosts=self.HOSTS, routes={"1.1.1.1": refused, "2.2.2.2": refused})
        self.assertReceived(record)
        self.assertEqual([a for a, _ in self.way.connections], ["1.1.1.1", "2.2.2.2", "3.3.3.3"])

    def test_an_address_that_does_not_answer_leaves_time_for_the_next(self):
        record = self.ask(whole(), hosts={"files.example": ["1.1.1.1", "2.2.2.2"]}, timeout_seconds=2,
                          routes={"1.1.1.1": "no answer"})
        self.assertReceived(record)

    def test_ipv4_comes_first(self):
        refused = ConnectionRefusedError(errno.ECONNREFUSED, MARK)
        hosts = ["2a00::1", "1.1.1.1", "2a00::2", "2.2.2.2"]
        self.ask(hosts={"files.example": hosts}, routes=dict.fromkeys(hosts, refused))
        self.assertEqual([a for a, _ in self.way.connections],
                         ["1.1.1.1", "2.2.2.2", "2a00::1", "2a00::2"])

    def test_ipv6_alone(self):
        six, both = ["2a00::1", "2a00::2"], ["2a00::1", "1.1.1.1"]
        for hosts, number, reason in (
                (six, errno.ENETUNREACH, "only-ipv6"), (six, errno.EADDRNOTAVAIL, "only-ipv6"),
                (six, errno.EACCES, "only-ipv6"), (six, errno.ETIMEDOUT, "only-ipv6"),
                (six, errno.ECONNREFUSED, "refused"), (both, errno.ENETUNREACH, "unreachable")):
            with self.subTest(hosts=hosts, number=number):
                record = self.ask(hosts={"files.example": hosts},
                                  routes=dict.fromkeys(hosts, OSError(number, MARK)))
                self.assertStop(record, "connect", "connect-failed", reason=reason, tried=2)

    def test_ipv6_alone_that_does_not_answer_does_not_take_all_the_time(self):
        with mock.patch.object(fetch, "_FIRST_TRIES", 0.2):
            record = self.ask(hosts={"files.example": ["2a00::1"]}, routes={"2a00::1": "no answer"})
        self.assertStop(record, "connect", "connect-failed", reason="only-ipv6", tried=1)

    def test_four_addresses_at_most(self):
        refused = ConnectionRefusedError(errno.ECONNREFUSED, MARK)
        record = self.ask(hosts=self.HOSTS, routes=dict.fromkeys(self.HOSTS["files.example"], refused))
        self.assertStop(record, "connect", "connect-failed", reason="refused", tried=4)

    def test_why_it_failed(self):
        def error(number):
            return OSError(number, MARK)
        for routes, reason in (((errno.ECONNREFUSED,), "refused"), ((errno.ECONNRESET,), "reset"),
                               ((errno.ENETUNREACH,), "unreachable"), ((errno.EINVAL,), "other"),
                               ((errno.ETIMEDOUT,), "no-answer"),
                               ((errno.ENETUNREACH, errno.ECONNREFUSED), "refused"),
                               ((errno.ETIMEDOUT, errno.ENETUNREACH), "no-answer")):
            with self.subTest(reason):
                hosts = self.HOSTS["files.example"][:len(routes)]
                record = self.ask(hosts={"files.example": hosts},
                                  routes={h: error(n) for h, n in zip(hosts, routes)})
                self.assertStop(record, "connect", "connect-failed", reason=reason, tried=len(routes))

    def test_a_port_that_nobody_serves(self):
        with socket.create_server(("127.0.0.1", 0)) as listener:
            port = listener.getsockname()[1]
        self.assertStop(self.ask(routes={"1.2.3.4": port}), "connect", "connect-failed", reason="refused")


class Tls(FetchCase):
    """TLS 1.2 or later, with the certificate checked against the host's name and the system's store."""

    def test_the_certificate(self):
        for host, reason in (("other.example", "other-name"), ("expired.example", "expired"),
                             ("early.example", "not-yet-valid"), ("client.example", "certificate"),
                             ("unknown.example", "unknown-issuer")):
            with self.subTest(host):
                record = self.ask(whole(), address=f"https://{host}/a")
                self.assertStop(record, "tls", "tls-failed", reason=reason)
                self.assertEqual(self.turn.requests, [])

    def test_the_system_s_trust_store_does_not_know_the_invented_publisher(self):
        class Shipped(Way):
            context = fetch._Net.context
        self.assertStop(self.ask(whole(), way=Shipped), "tls", "tls-failed", reason="unknown-issuer")

    def test_the_system_s_trust_store_is_the_one_that_counts(self):
        """OpenSSL lets this variable name the system's store. With ours in its place, all is well."""
        class Shipped(Way):
            context = fetch._Net.context
        with mock.patch.dict(os.environ, {"SSL_CERT_FILE": PUBLISHER.trust}):
            self.assertReceived(self.ask(whole(), way=Shipped))

    def test_the_shipped_settings(self):
        context = fetch._Net().context()
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertFalse(context.hostname_checks_common_name)

    def test_the_host_s_name_goes_to_the_server(self):
        self.assertReceived(self.ask(whole(), address="https://Store.Example/a"))
        self.assertEqual(self.turn.names, ["store.example"])
        self.assertEqual(self.turn.protocols, ["http/1.1"])

    def test_tls_1_1_alone(self):
        """OpenSSL's own level of security is lowered, so that the module's minimum alone decides."""
        class Lax(Way):
            def context(self):
                context = super().context()
                context.set_ciphers("DEFAULT@SECLEVEL=0")
                return context

        class Older(Lax):
            def context(self):
                context = super().context()
                context.minimum_version = ssl.TLSVersion.TLSv1
                return context

        old = {"1.2.3.4": PUBLISHER.old}
        self.assertStop(self.ask(whole(), routes=old, way=Lax), "tls", "tls-failed", reason="no-agreement")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            if self.ask(whole(), routes=old, way=Older)["outcome"] != "received":
                self.skipTest("this OpenSSL speaks no TLS 1.1 at all, so the case shows little")

    def test_no_tls_at_all(self):
        def act(sock):
            sock.recv(4096)
            sock.sendall(MARK.encode() * 9)
            silent(sock)
        self.assertStop(self.ask(before_tls(act)), "tls", "tls-failed", reason="no-agreement")

    def test_tls_that_breaks_after_it_began(self):
        """The library's number for such an error is also the system's number for a local bar."""
        def act(sock):
            with socket.socket(fileno=os.dup(sock.fileno())) as raw:
                raw.sendall(b"no record of TLS")
                silent(raw)
        self.assertStop(self.ask(act), "request", "answer-not-read", rule="no-answer")

    def test_a_connection_that_is_lost(self):
        for act in (lambda sock: None, lambda sock: sock.recv(1024), then_reset(b"")):
            record = self.ask(before_tls(act))
            self.assertStop(record, "tls", "tls-failed", reason="connection-lost")


class Requests(FetchCase):
    """The exact bytes of a request: four headers, and nothing from the environment or an earlier hop."""

    def request(self, host, target):
        return (f"GET {target} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: {AGENT}\r\nAccept: {ACCEPT}\r\n"
                "Accept-Encoding: identity\r\n\r\n").encode()

    def test_the_bytes(self):
        cookie = moved(b"http://store.example:80").replace(b"\r\n", b"\r\nSet-Cookie: a=1\r\n", 1)
        proxies = dict.fromkeys(("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY"),
                                "http://127.0.0.1:9")
        with mock.patch.dict(os.environ, proxies):
            self.assertReceived(self.ask(moved(b"/b/../c?d=%20e#f"), cookie, whole(),
                                         address="http://Files.Example:80/a?b#c"))
        self.assertEqual(self.turn.requests, [self.request("files.example", "/a?b"),
                                              self.request("files.example", "/c?d=%20e"),
                                              self.request("store.example", "/")])

    def test_an_address_without_a_path(self):
        self.assertReceived(self.ask(whole(), address="https://files.example?a=b"))
        self.assertEqual(self.turn.requests, [self.request("files.example", "/?a=b")])


class Redirects(FetchCase):
    """Each redirect is held to the rules for an address, counted, and recorded."""

    def test_followed_and_recorded(self):
        for status in (b"301 Moved", b"302 Found", b"303 See Other", b"307 X", b"308"):
            with self.subTest(status):
                record = self.ask(moved(b"https://store.example/b", status), whole())
                self.assertReceived(record)
                self.assertEqual(record["hops"], [
                    {"address": "https://files.example/file", "scheme": "https",
                     "status": int(status[:3]), "location": "https://store.example/b",
                     "query_omitted": False},
                    {"address": "https://store.example/b", "scheme": "https", "status": 200,
                     "location": None, "query_omitted": False}])
                self.assertEqual(record["answered"], "https://store.example/b")

    def test_where_it_leads(self):
        for given, address in (
                (b"b", "https://files.example/x/b"), (b"/b", "https://files.example/b"),
                (b"../b", "https://files.example/b"),
                (b"//store.example/b", "https://store.example/b"),
                (b"HTTPS://Store.Example:443/b", "HTTPS://Store.Example:443/b")):
            with self.subTest(given):
                record = self.ask(moved(given), whole(), address="https://files.example/x/a")
                self.assertReceived(record)
                self.assertEqual(record["hops"][0]["location"], address)
                self.assertEqual((record["answered"], record["base"]), (address, address))

    # Every example of RFC 3986, section 5.4, that has no scheme of its own.
    RESOLVED = """
        g>b/c/g ./g>b/c/g g/>b/c/g/ /g>g ?y>b/c/d;p?y g?y>b/c/g?y #s>b/c/d;p?q#s g#s>b/c/g#s
        g?y#s>b/c/g?y#s ;x>b/c/;x g;x>b/c/g;x g;x?y#s>b/c/g;x?y#s >b/c/d;p?q .>b/c/ ./>b/c/ ..>b/
        ../>b/ ../g>b/g ../..> ../../> ../../g>g ../../../g>g ../../../../g>g /./g>g /../g>g
        g.>b/c/g. .g>b/c/.g g..>b/c/g.. ..g>b/c/..g ./../g>b/g ./g/.>b/c/g/ g/./h>b/c/g/h
        g/../h>b/c/h g;x=1/./y>b/c/g;x=1/y g;x=1/../y>b/c/y g?y/./x>b/c/g?y/./x
        g?y/../x>b/c/g?y/../x g#s/./x>b/c/g#s/./x g#s/../x>b/c/g#s/../x"""

    def test_relative_references_as_the_standard_resolves_them(self):
        for given, target in (pair.split(">") for pair in self.RESOLVED.split()):
            with self.subTest(given):
                self.assertEqual(fetch._resolve("http://a/b/c/d;p?q", given), "http://a/" + target)
        self.assertEqual(fetch._resolve("http://a/b/c/d;p?q", "//g"), "http://g")
        for base, given, target in (                        # parts that are there but empty
                ("https://a/b//c/d", "e", "https://a/b//c/e"), ("https://a/b?x", "?", "https://a/b?"),
                ("https://a/b?x", "#", "https://a/b?x#"), ("https://a/b", "/c?", "https://a/c?"),
                ("https://a/b", "/c#", "https://a/c#"), ("https://a/b", "/c;", "https://a/c;"),
                ("https://a?x", "b", "https://a/b"), ("https://a", "..", "https://a/"),
                ("https://a/b", "///c", "https:///c"), ("https://a/b", "//c/../d", "https://c/d")):
            with self.subTest(base=base, given=given):
                self.assertEqual(fetch._resolve(base, given), target)

    def test_a_query_is_sent_and_left_out_of_the_record(self):
        record = self.ask(moved(b"?sig=" + MARK.encode()), moved(b"https://store.example/b?" + MARK.encode()),
                          whole(), address="https://files.example/x/a?" + MARK)
        self.assertEqual([r.split(b" ")[1].decode() for r in self.turn.requests],
                         ["/x/a?" + MARK, "/x/a?sig=" + MARK, "/b?" + MARK])
        self.assertEqual([(h["address"], h["location"], h["query_omitted"]) for h in record["hops"]], [
            ("https://files.example/x/a", "https://files.example/x/a", True),
            ("https://files.example/x/a", "https://store.example/b", True),
            ("https://store.example/b", None, True)])
        self.assertEqual(self.base, "https://store.example/b?" + MARK)
        record = self.ask(moved(b"/b?c"), max_redirects=0)
        self.assertEqual((record["hops"][0]["location"], record["hops"][0]["query_omitted"]),
                         ("https://files.example/b", True))

    def test_a_fragment_is_recorded_as_written_and_never_sent(self):
        record = self.ask(moved(b"/core#"), whole(), address="https://files.example/a")
        self.assertEqual(record["hops"][0]["location"], "https://files.example/core#")
        record = self.ask(moved(b"/b#c"), whole(), address="https://files.example/core#")
        self.assertReceived(record)
        self.assertEqual([r.split(b" ")[1] for r in self.turn.requests], [b"/core", b"/b"])
        self.assertEqual((record["asked"], record["hops"][0]["address"]),
                         ("https://files.example/core#", "https://files.example/core"))
        self.assertEqual((record["hops"][0]["location"], record["answered"], record["base"]),
                         ("https://files.example/b#c", "https://files.example/b", "https://files.example/b"))

    def test_not_accepted(self):
        mark = MARK.encode()
        for given, rule in (
                (b"ftp://files.example/" + mark, "scheme"), (b"file:///etc/" + mark, "scheme"),
                (b"javascript:" + mark, "scheme"), (b"https:" + mark, "not-absolute"),
                (b"https://u:p@files.example/" + mark, "user-name"),
                (b"https://files.example:8443/" + mark, "port"),
                (b"https://127.0.0.1/" + mark, "host-name"), (b"https://[bad/" + mark, "character"),
                (b"//[bad/" + mark, "character"), (b"//" + mark, "host-name"),
                (b"https://b\xc3\xbccher.example/" + mark, "host-not-ascii"),
                (b"/a#b#" + mark, "character"),
                (b"/a " + mark, "character"), (b"/\xc3\xa9" + mark, "character"),
                (b"/a\t" + mark, "character"), (b"/<script>" + mark, "character"),
                (b"/" + b"a" * 2000 + mark, "too-long"), (b"", "location-header")):
            with self.subTest(given[:40]):
                record = self.ask(moved(given), whole())
                self.assertStop(record, "redirect", "redirect-not-accepted", rule=rule)
                self.assertIsNone(record["hops"][0]["location"])
                self.assertEqual(len(self.way.connections), 1)

    def test_a_redirect_s_address_may_be_long_if_the_record_s_is_not(self):
        start = "https://store.example/"
        for path, query, rule in ((9, 7969, None), (1978, 6000, None), (1979, 0, "too-long"),
                                  (1979, 9, "too-long"), (9, 7970, "too-long")):
            with self.subTest(path=path, query=query):
                given = start + "a" * path + ("?" + "b" * (query - 1) if query else "")
                record = self.ask(moved(given.encode()), whole())
                if rule:
                    self.assertStop(record, "redirect", "redirect-not-accepted", rule=rule)
                else:
                    self.assertReceived(record)
                    self.assertEqual(self.base, given)
                    self.assertEqual(record["answered"], start + "a" * path)

    def test_no_location_or_two(self):
        two = moved(b"/a").replace(b"\r\n", b"\r\nLocation: /b\r\n", 1)
        for answer in (b"HTTP/1.1 302 Found\r\n" + length(0) + b"\r\n", two):
            self.assertStop(self.ask(answer), "redirect", "redirect-not-accepted", rule="location-header")

    def test_never_from_https_to_http(self):
        record = self.ask(moved(b"http://files.example/b"), whole())
        self.assertStop(record, "redirect", "redirect-not-accepted", rule="https-to-http")
        self.assertIsNone(record["hops"][0]["location"])
        self.assertEqual(len(self.way.connections), 1)

    def test_a_chain_that_began_over_https_never_leaves_it(self):
        record = self.ask(moved(b"https://store.example/b"), moved(b"http://store.example/c"), whole())
        self.assertStop(record, "redirect", "redirect-not-accepted", rule="https-to-http")
        self.assertEqual(len(self.way.connections), 2)

    def test_a_chain_that_began_over_http_may_come_back_to_it(self):
        """Some servers answer so. The first step was never protected."""
        record = self.ask(moved(b"https://files.example/b"), moved(b"http://files.example/c"),
                          moved(b"https://files.example/c"), whole(), address="http://files.example/b")
        self.assertReceived(record)
        self.assertEqual([hop["scheme"] for hop in record["hops"]], ["http", "https", "http", "https"])

    def test_from_http_to_https(self):
        record = self.ask(moved(b"https://files.example/b"), whole(), address="http://files.example/b")
        self.assertReceived(record)
        self.assertEqual([hop["scheme"] for hop in record["hops"]], ["http", "https"])
        self.assertEqual(self.way.connections, [("1.2.3.4", 80), ("1.2.3.4", 443)])

    def test_the_limit(self):
        for limit in (0, 1, 5):
            with self.subTest(limit):
                self.assertReceived(self.ask(*[moved(b"/b")] * limit, whole(), max_redirects=limit))
                self.assertEqual(len(self.way.connections), limit + 1)
                record = self.ask(*[moved(b"/b")] * (limit + 1), whole(), max_redirects=limit)
                self.assertStop(record, "redirect", "redirect-limit", limit=limit)
                self.assertEqual(len(record["hops"]), limit + 1)

    def test_the_body_of_a_redirect_is_not_awaited(self):
        answer = b"HTTP/1.1 302 Found\r\nLocation: /b\r\n" + length(10**9) + b"\r\n"

        def act(sock):
            sock.sendall(answer)
            silent(sock)
        start = time.monotonic()
        self.assertReceived(self.ask(act, whole()))
        self.assertLess(time.monotonic() - start, 2)


class Statuses(FetchCase):
    """A status other than 200 ends the exchange, and its body is not read."""

    def test_any_other_status(self):
        for status in (201, 204, 206, 300, 304, 400, 401, 403, 404, 410, 500, 503, 599):
            with self.subTest(status):
                answer = b"HTTP/1.1 %d %s\r\nContent-Type: text/turtle\r\nETag: \"a\"\r\n" % (
                    status, MARK.encode()) + length(len(FILE)) + b"\r\n" + FILE
                record = self.ask(answer)
                self.assertStop(record, "status", "status-not-200", status=status)
                self.assertEqual(record["status"], status)
                self.assertEqual(record["answered"], "https://files.example/file")
                self.assertEqual((record["media_type"], record["etag"]), (None, None))

    def test_the_body_of_another_status_is_not_awaited(self):
        for status, code in ((404, "status-not-200"), (429, "too-many-requests")):
            def act(sock):
                sock.sendall(b"HTTP/1.1 %d X\r\n" % status + length(10**9) + b"\r\n")
                silent(sock)
            self.assertStop(self.ask(act), "status", code)

    def test_too_many_requests(self):
        later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)
        later = later.strftime("%a, %d %b %Y %H:%M:%S GMT").encode()
        for header, low, high in ((b"Retry-After: 120\r\n", 120, 120), (b"Retry-After: 0\r\n", 0, 0),
                                  (b"Retry-After: " + later + b"\r\n", 3500, 3600),
                                  (b"Retry-After: Mon, 01 Jan 2001 00:00:00 GMT\r\n", 0, 0),
                                  (b"", None, None), (b"Retry-After: -5\r\n", None, None),
                                  (b"Retry-After: 99999999999\r\n", None, None),
                                  (b"Retry-After: Fri, 31 Dec 9999 23:59:59 GMT\r\n", None, None),
                                  (b"Retry-After: Mon, 99 Jan 2001 00:00:00 GMT\r\n", None, None),
                                  (b"Retry-After: " + MARK.encode() + b"\r\n", None, None)):
            with self.subTest(header):
                record = self.ask(b"HTTP/1.1 429 Slow\r\n" + header + length(0) + b"\r\n")
                self.assertStop(record, "status", "too-many-requests")
                seconds = record["stop"]["detail"]["retry_after_seconds"]
                if low is None:
                    self.assertIsNone(seconds)
                else:
                    self.assertTrue(low <= seconds <= high, seconds)


    def test_service_unavailable_keeps_the_time_it_names(self):
        for status, header, detail in (
                (503, b"Retry-After: 120\r\n", {"status": 503, "retry_after_seconds": 120}),
                (503, b"Retry-After: 0\r\n", {"status": 503, "retry_after_seconds": 0}),
                (503, b"", {"status": 503}), (503, b"Retry-After: soon\r\n", {"status": 503}),
                (500, b"Retry-After: 120\r\n", {"status": 500})):
            with self.subTest(status=status, header=header):
                record = self.ask(b"HTTP/1.1 %d X\r\n" % status + header + length(0) + b"\r\n")
                self.assertStop(record, "status", "status-not-200")
                self.assertEqual(record["stop"]["detail"], detail)


class Heads(FetchCase):
    """Answers that break HTTP, or that the module does not read."""

    def test_heads_that_are_read(self):
        early = b"HTTP/1.1 103 Early Hints\r\nLink: </a>; rel=preload\r\n\r\n"
        for name, answer in (
                ("a plain one", whole()), ("line ends without CR", whole().replace(b"\r\n", b"\n", 2)),
                ("interim answers", early * 5 + whole()), ("no reason", whole().replace(b" OK", b"")),
                ("a continued line", whole(FILE, b"X-A: a\r\n b")), ("HTTP/1.0", whole().replace(b"1.1", b"1.0")),
                ("a length told twice", whole(FILE, length(len(FILE)).strip())),
                ("codings without effect", whole(FILE, b"Content-Encoding: identity",
                                                 b"Transfer-Encoding: identity")),
                ("more than the length", whole() + b"and more")):
            with self.subTest(name):
                self.assertReceived(self.ask(answer))

    def test_answers_that_are_not_valid(self):
        mark, many = MARK.encode(), b"".join(b"X-%d: y\r\n" % n for n in range(9000))
        for rule, *answers in (
                ("no-answer", b""),
                ("cut-head", b"HTTP/1.1 200", OK, OK + b"X-A: a\r\n"),
                ("head-too-large", OK + many, OK + b"X-A: " + b"a" * 70000, b"a" * 70000),
                ("status-line", mark + b"\r\n\r\n", b"HTTP/2 200 OK\r\n\r\n", b"HTTP/1.1  200 OK\r\n\r\n",
                 b"HTTP/1.1 600 X\r\n\r\n", b"HTTP/1.1 999 Denied\r\n\r\n", b"HTTP/1.1 20 OK\r\n\r\n", b"HTTP/1.1 2000 OK\r\n\r\n", b"\r\n" + whole(),
                 b"HTTP/1.1 099 OK\r\n\r\n", b"HTTP/1.1 200OK\r\n\r\n", whole().replace(b"\r\n", b"\r\r\n", 1)),
                ("header-line", whole(FILE, mark), whole(FILE, b"X-A : a"), whole(FILE, b": a"),
                 whole(FILE, b"X-A: a\rContent-Length: 7"), whole(FILE, b"X-A: \0"), whole(FILE, b"X A: a"),
                 OK + b" X-A: a\r\n\r\n", whole(FILE, b"X-A: a\r"), whole(FILE, b"X-A: a\r\n b\0")),
                ("interim-answer", b"HTTP/1.1 100 Continue\r\n\r\n" * 6 + whole(),
                 b"HTTP/1.1 101 Switching Protocols\r\n\r\n" + whole())):
            for answer in answers:
                with self.subTest(rule, answer=answer[:60]):
                    record = self.ask(answer)
                    self.assertStop(record, "request", "answer-not-read", rule=rule)
                    self.assertEqual((record["hops"], record["status"]), ([], None))

    def test_bodies_that_are_not_read(self):
        sized, parts, mark = length(len(FILE)), chunk(FILE) + b"0\r\n\r\n", MARK.encode()
        for rule, *answers in (
                ("content-coding", (b"Content-Encoding: gzip\r\n" + sized, FILE),
                 (b"Content-Encoding: identity, br\r\n" + sized, FILE)),
                ("transfer-coding", (b"Transfer-Encoding: gzip, chunked\r\n", parts),
                 (b"Transfer-Encoding: chunked, chunked\r\n", parts),
                 (b"Transfer-Encoding: chunked\r\nTransfer-Encoding: gzip\r\n", parts),
                 (b"Transfer-Encoding: " + mark + b"\r\n", parts),
                 (b"Transfer-Encoding: chunked\r\n" + length(len(parts)), parts)),
                ("length", (sized + length(7), FILE), (b"Content-Length: 5, 6\r\n", FILE),
                 (b"Content-Length: -5\r\n", FILE), (b"Content-Length: +5\r\n", FILE),
                 (b"Content-Length: 0x5\r\n", FILE), (b"Content-Length: 5 6\r\n", FILE),
                 (b"Content-Length:\r\n", FILE), (b"Content-Length: " + mark + b"\r\n", FILE),
                 (b"Content-Length: " + b"9" * 16 + b"\r\n", FILE))):
            for headers, body in answers:
                with self.subTest(headers):
                    record = self.ask(OK + headers + b"\r\n" + body)
                    self.assertStop(record, "body", "answer-not-read", rule=rule)
        old = (OK + b"Transfer-Encoding: chunked\r\n\r\n" + parts).replace(b"1.1", b"1.0")
        self.assertStop(self.ask(old), "body", "answer-not-read", rule="transfer-coding")

    def test_what_the_headers_say(self):
        date = b"Thu, 31 Dec 2026 23:59:59 GMT"
        record = self.ask(whole(FILE, b"Content-Type: Text/Turtle; charset=utf-8", b'ETag: W/"a-1:b"',
                                b"Last-Modified: " + date))
        self.assertReceived(record)
        self.assertEqual([record[k] for k in ("media_type", "etag", "last_modified")],
                         ["text/turtle", 'W/"a-1:b"', date.decode()])
        mark = MARK.encode()
        for headers in ((), (b"Content-Type: " + mark, b"ETag: " + mark, b"Last-Modified: " + mark),
                        (b"Content-Type: a/<b>", b'ETag: "$(id)' + mark + b'"', b"Last-Modified: " + date + mark),
                        (b"Content-Type: a/" + b"b" * 200, b'ETag: "' + b"b" * 300 + b'"', b"Last-Modified: 1"),
                        (b"Content-Type: a/$b&c", b"ETag: a", b"Last-Modified: " + date.lower()),
                        (b"Content-Type: a/b", b"Content-Type: a/c", b'ETag: "a"', b'ETag: "b"')):
            with self.subTest(headers):
                record = self.ask(whole(FILE, *headers))
                self.assertReceived(record)
                self.assertEqual([record[k] for k in ("media_type", "etag", "last_modified")], [None] * 3)


class Bodies(FetchCase):
    """A body is received only whole and within its limit, and only as a new private file."""

    def test_whole_bodies(self):
        half = len(FILE) // 2
        for name, answer, body in (
                ("by its length", whole(), FILE), ("empty", whole(b""), b""),
                ("in chunks", chunked(chunk(FILE[:half]), chunk(FILE[half:]), b"0\r\n\r\n"), FILE),
                ("in chunks with notes", chunked(b"3 ;a=b\r\nabc\r\n", b"00;x\r\nX-A: a\r\n\r\n"), b"abc"),
                ("in chunks of one byte", chunked(*[chunk(b"a")] * 3000, b"0\r\n\r\n"), b"a" * 3000),
                ("until the close of TLS", OK + b"\r\n" + FILE, FILE)):
            with self.subTest(name):
                self.assertReceived(self.ask(answer), body)

    def test_cut_bodies(self):
        part, stated = FILE[:700], OK + length(len(FILE)) + b"\r\n"
        for name, answer, reason, count in (
                ("shorter than stated", stated + part, "shorter-than-stated", 700),
                ("broken off", then_break_off(stated + part), "shorter-than-stated", 700),
                ("reset", then_reset(stated + part), "shorter-than-stated", 700),
                ("no last chunk", chunked(chunk(part)), "no-last-chunk", 700),
                ("a cut chunk", chunked(b"%x\r\n" % 9999 + part), "no-last-chunk", 700),
                ("a cut size", chunked(chunk(part), b"0000"), "no-last-chunk", 700),
                ("a cut end of a chunk", chunked(chunk(part)[:-2]), "no-last-chunk", 700),
                ("no length, broken off", then_break_off(OK + b"\r\n" + part), "end-not-shown", 700),
                ("no length, reset", then_reset(OK + b"\r\n" + part), "end-not-shown", 700)):
            with self.subTest(name):
                record = self.ask(answer)
                self.assertStop(record, "body", "body-cut", reason=reason, count=count)

    def test_over_plain_http_an_unstated_end_is_not_shown(self):
        record = self.ask(OK + b"\r\n" + FILE, address="http://files.example/a")
        self.assertStop(record, "body", "body-cut", reason="end-not-shown", count=len(FILE), stated=None)
        self.assertReceived(self.ask(whole(), address="http://files.example/a"))

    def test_chunks_that_are_not_valid(self):
        for answer in (b"-1\r\n" + FILE, b"+3\r\nabc\r\n0\r\n\r\n", b"0x3\r\nabc\r\n0\r\n\r\n", b"\r\nabc",
                       b"3_0\r\n" + FILE, b"g\r\n", b"3\r\nabcd\r\n0\r\n\r\n", b"3\r\nabc0\r\n\r\n",
                       b"1" * 13 + b"\r\n", b"3;" + b"a" * 5000 + b"\r\nabc\r\n0\r\n\r\n", b" 3\r\nabc\r\n"):
            with self.subTest(answer[:20]):
                self.assertStop(self.ask(chunked(answer)), "body", "answer-not-read", rule="chunk")

    def test_the_largest_size(self):
        size = len(FILE)
        answers = (whole(), chunked(chunk(FILE[:9]), chunk(FILE[9:]), b"0\r\n\r\n"), OK + b"\r\n" + FILE)
        for name, answer, stated in zip(("length", "chunks", "close"), answers, (size, None, None)):
            with self.subTest(name):
                self.assertReceived(self.ask(answer, max_bytes=size))
                record = self.ask(answer, max_bytes=size - 1)
                self.assertStop(record, "body", "too-large", limit=size - 1, stated=stated)

    def test_an_endless_body_is_left(self):
        def endless(sock):
            sock.sendall(OK + b"Transfer-Encoding: chunked\r\n\r\n")
            while True:
                sock.sendall(chunk(FILE))
        self.assertStop(self.ask(endless), "body", "too-large", limit=1 << 20)

    def test_a_stated_size_that_is_too_large_is_not_awaited(self):
        def act(sock):
            sock.sendall(OK + length(10**12) + b"\r\n")
            silent(sock)
        start = time.monotonic()
        self.assertStop(self.ask(act), "body", "too-large", stated=10**12)
        self.assertLess(time.monotonic() - start, 2)

    def test_a_name_that_is_taken_is_not_written_over(self):
        for make in (lambda at: open(at, "w").close(), lambda at: os.symlink("elsewhere", at)):
            with mock.patch.object(fetch.secrets, "token_hex", return_value="taken"):
                at = os.path.join(self.out, "body-taken")
                make(at)
                with self.assertRaises(FileExistsError):
                    self.ask(whole())
                self.assertEqual(os.listdir(self.out), ["body-taken"])
                os.unlink(at)

    def test_the_file_s_name_is_the_module_s_own(self):
        names = set()
        for _ in range(3):
            record = self.ask(whole(), address="https://files.example/secret-name.ttl")
            names.add(os.path.basename(record["body_path"]))
        self.assertEqual(len(names), 3)
        for name in names:
            self.assertRegex(name, r"\Abody-[0-9a-f]{32}\Z")


class Deadlines(FetchCase):
    """One deadline holds the whole exchange, and not a limit for each read."""

    def test_a_lookup_that_never_ends(self):
        ended = threading.Event()
        self.addCleanup(ended.set)
        self.late("lookup", hosts={"files.example": lambda: ended.wait(9) and []})

    def test_a_connection_that_never_comes(self):
        self.late("connect", routes={"1.2.3.4": "no answer"})

    def test_a_server_that_never_begins_tls(self):
        self.late("tls", before_tls(silent))

    def test_a_server_that_never_answers(self):
        self.late("request", silent, address=self.PLAIN)

    def test_a_head_that_drips(self):
        self.late("request", drip(OK + b"X-A: ", 3), address=self.PLAIN)

    def test_a_body_that_drips(self):
        self.late("body", drip(OK + length(10**6) + b"\r\n", 3), address=self.PLAIN)

    def test_a_body_that_drips_until_the_close(self):
        self.late("body", drip(OK + b"\r\n", 3), address=self.PLAIN)


class DeadlinesOfMore(FetchCase):
    """The deadline over several hops, over a whole listing, and over a wait that does not keep it."""

    def test_the_real_connection_gets_its_limit(self):
        for address, family in (("1.2.3.4", socket.AF_INET), ("2a00::1", socket.AF_INET6)):
            with mock.patch("socket.socket") as made:
                self.assertIs(fetch._Net().connect(address, 443, 0.7), made.return_value)
            self.assertEqual(made.call_args.args[0], family)
            self.assertEqual(made.return_value.mock_calls,
                             [mock.call.settimeout(0.7), mock.call.connect((address, 443))])

    def test_a_wait_that_does_not_keep_its_limit(self):
        def begun(sock):
            sock.sendall(OK + length(9) + b"\r\nabc")
            silent(sock)

        self.late("request", silent, address=self.PLAIN, way=Held)
        self.late("body", begun, address=self.PLAIN, way=Held)

    def test_a_wait_under_tls_that_does_not_keep_its_limit(self):
        self.late("request", silent, way=Held)

    def test_a_handshake_that_does_not_keep_its_limit(self):
        self.late("tls", before_tls(silent), way=Held)

    def slow(self, seconds):
        def act(sock):
            time.sleep(seconds)
            sock.sendall(moved(b"https://store.example/b"))
        return act

    def test_redirects_share_the_deadline(self):
        record = self.late(None, *[self.slow(0.4)] * 6, seconds=1.3)        # in whichever stage
        self.assertTrue(1 <= len(record["hops"]) <= 3, record["hops"])

    def test_the_next_connection_gets_only_the_time_that_is_left(self):
        self.late("connect", self.slow(0.5), hosts={"store.example": ["5.6.7.8"]},
                  routes={"5.6.7.8": "no answer"})
        self.assertLessEqual(self.way.limits[1], 0.7)

    def test_the_next_lookup_gets_only_the_time_that_is_left(self):
        ended = threading.Event()
        self.addCleanup(ended.set)
        start = time.monotonic()
        record = self.ask(self.slow(1.5), hosts={"store.example": lambda: ended.wait(9) and []},
                          timeout_seconds=2)
        self.assertStop(record, "lookup", "timed-out")
        self.assertLess(time.monotonic() - start, 3)

    def test_the_time_that_the_caller_has_left(self):
        for left, seconds, reason in ((1.0123456, 1.0, "whole-listing"), (9, 1.2, "one-document"),
                                      (1.2, 1.2, "one-document")):
            with self.subTest(left):
                record = self.ask(silent, timeout_seconds=1.2, seconds_left=left, address=self.PLAIN)
                self.assertStop(record, "request", "timed-out", seconds=seconds, reason=reason)
        self.assertReceived(self.ask(whole(), seconds_left=5))

    def test_with_no_time_left_nothing_is_asked(self):
        for left in (0, -3.5):
            record = self.ask(whole(), seconds_left=left)
            self.assertStop(record, "lookup", "timed-out", seconds=0, reason="whole-listing")
            self.assertEqual(self.way.lookups, [])


class Disk:
    """An open file whose writing goes wrong in a given way."""

    def __init__(self, file, write):
        self.file, self.write = file, lambda data: write(file, data)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.file.close()

    def __getattr__(self, name):
        return getattr(self.file, name)


class FaultsOfThisMachine(FetchCase):
    """A fault of the machine or of the caller is raised, and never told as the publisher's."""

    def test_a_folder_that_is_not_there(self):
        with self.assertRaises(NotADirectoryError):
            self.ask(whole(), out_dir=os.path.join(self.out, "none"))
        self.assertEqual(self.way.lookups, [])

    def test_a_disk_that_fails(self):
        """A full disk, one that loses a byte without a word, and one that changes a byte."""
        def full(file, data):
            raise OSError(errno.ENOSPC, "no space")

        def lossy(file, data):
            file.write(data[:-1])

        real = os.fdopen
        for write, number in ((full, errno.ENOSPC), (lossy, errno.EIO)):
            with self.subTest(write.__name__), self.assertRaises(OSError) as caught, \
                    mock.patch.object(fetch.os, "fdopen", lambda *to: Disk(real(*to), write)):
                self.ask(whole())
            self.assertEqual((caught.exception.errno, os.listdir(self.out)), (number, []))

        def untrue(file, data):
            file.write(b"?" + data[1:])

        with mock.patch.object(fetch.os, "fdopen", lambda *to: Disk(real(*to), untrue)):
            self.assertEqual(self.ask(whole())["bytes"], len(FILE))    # and the sum is the file's own
        self.assertNotEqual(self.body, FILE)

    def test_a_fault_of_ours_at_any_stage(self):
        """Each of these would otherwise be told as an end at the publisher's."""
        def failing(base, act):
            def fail(self, *_):
                raise OSError(errno.ENOMEM, "ours")
            return type("Failing", (base,), {act: fail})

        class Failing(Way):
            plain, tls = socket.socket, ssl.SSLSocket

            def connect(self, *to):
                sock = super().connect(*to)
                seconds = sock.gettimeout()
                sock = self.plain(fileno=sock.detach())
                sock.settimeout(seconds)
                return sock

            def context(self):
                context = super().context()
                context.sslsocket_class = self.tls
                return context

        plain = [type("Way", (Failing,), {"plain": failing(socket.socket, act)}) for act in ("sendall", "recv")]
        tls = [type("Way", (Failing,), {"tls": failing(ssl.SSLSocket, act)}) for act in ("do_handshake", "recv")]
        for address, ways in (("http://files.example/a", plain), ("https://files.example/a", tls)):
            for way in ways:
                with self.subTest(address), self.assertRaises(OSError) as caught:
                    self.ask(whole(), address=address, way=way)
                self.assertEqual((caught.exception.errno, os.listdir(self.out)), (errno.ENOMEM, []))
        with self.assertRaises(OSError) as caught:
            self.ask(hosts={"files.example": OSError(errno.EMFILE, "ours")})
        self.assertEqual(caught.exception.errno, errno.EMFILE)

    def test_no_descriptors_and_a_local_bar(self):
        for number in (errno.EMFILE, errno.EPERM):
            with self.assertRaises(OSError) as caught:
                self.ask(whole(), routes={"1.2.3.4": OSError(number, "ours")})
            self.assertEqual(caught.exception.errno, number)

    def test_no_trust_store(self):
        for folder in (None, self.out):                                # none at all, or an empty one
            none = mock.Mock(cafile=None, capath=folder)
            with mock.patch("ssl.get_default_verify_paths", return_value=none), \
                    self.assertRaises(RuntimeError):
                self.ask(whole())
            self.assertEqual(self.way.connections, [])

    def test_arguments_out_of_range(self):
        for options in ({"accept": "a\r\nX-A: b"}, {"user_agent": ""}, {"user_agent": "é"},
                        {"user_agent": None}, {"max_bytes": 0}, {"timeout_seconds": 0},
                        {"timeout_seconds": float("inf")}, {"max_redirects": -1},
                        {"seconds_left": float("nan")}, {"seconds_left": float("inf")},
                        {"blocked_hosts": "files.example"}):
            with self.subTest(options), self.assertRaises(ValueError):
                self.ask(whole(), **options)


if __name__ == "__main__":
    unittest.main()
