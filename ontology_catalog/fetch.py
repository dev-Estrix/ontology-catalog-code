"""Ask one address once, and give one record of what came back.

The module runs on a hosted Linux runner with the standard library alone. It reads no ontology and
decides nothing about one.

`fetch` never raises for anything that the network, a server, or an address does. Each such end is
a stop: a fixed code, the stage that the exchange was in, and a few fixed words and numbers. It does
raise for a fault of the caller or of this machine, such as a missing folder, a full disk, or a
machine without a trust store, so that such a fault is not told as a fault of the publisher. Two
stops can be the fault of either side, and whoever explains them has to say so: 'host-not-found'
with the reason 'lookup-failed', and 'connect-failed' with the reason 'unreachable'.

What a server sends can show in a record as an address (in `hops` and `answered`) and as
`media_type`, `etag`, and `last_modified`. Each is kept in a strict form and is null otherwise. Each
can still hold characters that mean something to a shell or to a page, such as " $ ( ) ' & and ; so
whoever writes one into either has to quote it there.

No address in a record holds its query, which can be a secret; `query_omitted` says that there was
one. Two fields belong to the run alone and not to a published record: `body_path`, and `base`, the
whole address that answered, against which the names in the file resolve. `asked` is the caller's
own text. After the stop 'address-not-accepted' it is unchecked: it can have any character and any
length, and even hold a password.
"""

import contextlib
import datetime
import errno
import hashlib
import ipaddress
import math
import os
import re
import secrets
import socket
import ssl
import threading
import time

__all__ = ["CODES", "RULES", "STAGES", "WORDS", "check_address", "fetch", "shown"]

# The fixed words. Whoever explains a stop can hold a table of sentences against them.
STAGES = ("address", "lookup", "connect", "tls", "request", "redirect", "status", "body")
CODES = ("address-not-accepted", "retry-later", "host-not-found", "host-not-public", "connect-failed",
         "tls-failed", "timed-out", "answer-not-read", "redirect-limit", "redirect-not-accepted",
         "status-not-200", "too-many-requests", "too-large", "body-cut")
RULES = ("too-long", "host-not-ascii", "character", "not-absolute", "scheme", "user-name",
         "host-name", "port", "query")          # the last one where a person submits the address
# For each code whose detail holds a word: the name of its field, and every word that can stand there.
# `_connect` tells the reason that comes first in its row, so that order is from the most telling on.
WORDS = {
    "address-not-accepted": ("rule", RULES),
    "host-not-found": ("reason", ("no-address", "lookup-failed")),
    "host-not-public": ("kind", ("unspecified", "loopback", "private", "shared", "link-local",
                                 "multicast", "platform", "reserved")),
    "connect-failed": ("reason", ("refused", "reset", "no-answer", "only-ipv6", "unreachable",
                                  "other")),
    "tls-failed": ("reason", ("expired", "not-yet-valid", "other-name", "unknown-issuer",
                              "certificate", "no-agreement", "connection-lost")),
    "timed-out": ("reason", ("one-document", "whole-listing")),
    "answer-not-read": ("rule", ("no-answer", "cut-head", "head-too-large", "status-line",
                                 "header-line", "interim-answer", "content-coding",
                                 "transfer-coding", "length", "chunk")),
    "redirect-not-accepted": ("rule", RULES[:-1] + ("location-header", "https-to-http")),
    "body-cut": ("reason", ("shorter-than-stated", "no-last-chunk", "end-not-shown")),
}

_REDIRECTS = (301, 302, 303, 307, 308)
_PORTS = {"http": 80, "https": 443}
_LONGEST = 2000               # characters of an address that is typed, named by a file, or recorded
_LONGEST_REDIRECT = 8000      # characters of a redirect's address, whose query can be a long signature
_MOST_ADDRESSES = 4           # of one host that are tried in turn
_FIRST_TRIES = 10             # seconds at most for an IPv6 address, or while another one is left
_MOST_INTERIM = 5             # answers with a status from 100 to 199 before the one that counts
_MOST_HEAD = 65536            # bytes of header lines in one exchange
_BLOCK = 65536                # bytes taken from a connection at a time


# --- Addresses -------------------------------------------------------------------------------

# The characters that RFC 3986 allows in an address, but for the brackets around a number.
_ADDRESS = re.compile(r"(?:[A-Za-z0-9._~:/?#@!$&'()*+,;=-]|%[0-9A-Fa-f]{2})*")
_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*):")
# At least two labels, the last of which begins with a letter: so neither a number nor 'localhost'.
# No public name ends in 'local' or 'localhost'.
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = re.compile(rf"(?=.{{4,253}}\Z)(?:{_LABEL}\.)+(?!local(?:host)?\Z)"
                   r"[a-z](?:[a-z0-9-]{0,61}[a-z0-9])")


class _Refused(Exception):
    """An address that a rule refuses. The one argument is the rule's word."""


def _parts(address, longest=_LONGEST):
    """The scheme, the host in small letters, and the request target of an accepted address.

    The target has the path and the query. The fragment is for the reader of the address alone.
    """
    if not isinstance(address, str):
        raise _Refused("not-absolute")
    if len(address) > longest:
        raise _Refused("too-long")
    if not re.match("(?:[^:/?#]+:)?(?://[^/?#]*)?", address)[0].isascii():
        raise _Refused("host-not-ascii")
    if not _ADDRESS.fullmatch(address) or address.count("#") > 1:
        raise _Refused("character")
    address = address.partition("#")[0]
    found = _SCHEME.match(address)
    if not found:
        raise _Refused("not-absolute")
    scheme, rest = found[1].lower(), address[found.end():]
    if scheme not in _PORTS:
        raise _Refused("scheme")
    if not rest.startswith("//"):
        raise _Refused("not-absolute")
    authority, target = re.fullmatch(r"//([^/?]*)(.*)", rest).groups()
    if "@" in authority:
        raise _Refused("user-name")
    host, colon, port = authority.lower().partition(":")
    if not _HOST.fullmatch(host):
        raise _Refused("host-name")
    if colon and port != str(_PORTS[scheme]):
        raise _Refused("port")
    return scheme, host, target if target.startswith("/") else "/" + target


def check_address(address, *, submitted=True):
    """None for an address that can be asked, or the word of the rule that refuses it.

    An address that a person submitted may have no query. One that a file names, or that a server
    redirects to, may: pass `submitted=False` for it. The check makes no request.
    """
    try:
        _, _, target = _parts(address)
        if submitted and "?" in target:
            raise _Refused("query")
    except _Refused as refusal:
        return {"code": "address-not-accepted", "rule": refusal.args[0]}
    return None


def shown(address):
    """An address as a record gives it: as written, but without its query."""
    rest, mark, fragment = address.partition("#")
    return rest.partition("?")[0] + mark + fragment


def _resolve(base, given):
    """The absolute form of a reference without a scheme, by RFC 3986, sections 5.2.2 to 5.2.4.

    urllib's urljoin leaves out parts that are there but empty, and so names other addresses.
    """
    origin, scheme, path, query = re.fullmatch(
        r"(([^:/?#]+:)//[^/?#]*)([^?#]*)((?:\?[^#]*)?)", base).groups()
    host, new, new_query, fragment = re.fullmatch(
        r"(?s)(//[^/?#]*)?([^?#]*)(\?[^#]*)?((?:#.*)?)", given).groups()
    if host is None and not new:
        return origin + path + (new_query or query) + fragment
    if host is not None:
        origin = scheme + host
    elif not new.startswith("/"):
        new = path.rpartition("/")[0] + "/" + new
    kept, parts = [], new.split("/")[1:]
    for part in parts:
        if part == "..":
            del kept[-1:]
        elif part != ".":
            kept.append(part)
    if parts and parts[-1] in (".", ".."):
        kept.append("")
    return origin + "".join("/" + part for part in kept) + (new_query or "") + fragment


# Networks in which no publisher of a file stands: those of IANA's two registries of special-purpose
# addresses, even the few that are marked there as reachable; multicast; and 168.63.129.16, which
# looks public, but at which the platform under a hosted runner answers from the inside.
_NOT_PUBLIC = [(ipaddress.ip_network(network), kind) for kind, networks in {
    "unspecified": "0.0.0.0/8 ::/128",
    "loopback": "127.0.0.0/8 ::1/128",
    "private": "10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 fc00::/7",
    "shared": "100.64.0.0/10",
    "link-local": "169.254.0.0/16 fe80::/10",
    "multicast": "224.0.0.0/4 ff00::/8",
    "platform": "168.63.129.16/32",
    "reserved": "192.0.0.0/24 192.0.2.0/24 192.31.196.0/24 192.52.193.0/24 192.88.99.0/24 "
                "192.175.48.0/24 198.18.0.0/15 198.51.100.0/24 203.0.113.0/24 240.0.0.0/4 "
                "2001::/23 2001:db8::/32 2002::/16 2620:4f:8000::/48 3fff::/20",
}.items() for network in networks.split()]
_PUBLIC_V6 = ipaddress.ip_network("2000::/3")


def _not_public(text):
    """The kind of a network address that is not public, or None for a public one."""
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return "reserved"
    ip = getattr(ip, "ipv4_mapped", None) or ip
    for network, kind in _NOT_PUBLIC:
        if ip in network:
            return kind
    if ip.version == 6 and ip not in _PUBLIC_V6 or not ip.is_global:
        return "reserved"
    return None


# --- One exchange ----------------------------------------------------------------------------

class _Stop(Exception):
    """An end without a file. The one argument is the record's `stop`."""


class _TooLong(Exception):
    """A line that is longer than it may be."""


class _Net:
    """The way out to the network. The tests put another one in its place.

    No method here decides whether an address is public. `_look_up` does, whatever the way out is.
    """

    def lookup(self, host, port):
        """The network addresses of a host. The dot keeps out the machine's own search domains."""
        rows = socket.getaddrinfo(host + ".", port, type=socket.SOCK_STREAM,
                                  proto=socket.IPPROTO_TCP)
        return [row[4][0] for row in rows]

    def connect(self, address, port, seconds):
        """A connection to one network address."""
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM, socket.IPPROTO_TCP)
        try:
            sock.settimeout(seconds)
            sock.connect((address, port))
        except BaseException:
            sock.close()
            raise
        return sock

    def context(self):
        """TLS 1.2 or later, with the system's trust store and the host's name checked."""
        paths = ssl.get_default_verify_paths()
        if not (paths.cafile or paths.capath and os.listdir(paths.capath)):
            raise RuntimeError("this machine has no trust store")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        context.hostname_checks_common_name = False
        context.load_default_certs()
        context.set_alpn_protocols(["http/1.1"])
        return context


class _Run:
    """One fetch: the stage it is in, its one deadline, the hosts it leaves alone, and its way out."""

    def __init__(self, timeout_seconds, seconds_left, blocked_hosts, net):
        self.blocked_hosts, self.net, self.stage = blocked_hosts, net, "address"
        self.seconds, self.limited_by = timeout_seconds, "one-document"
        if seconds_left is not None and seconds_left < timeout_seconds:
            self.seconds, self.limited_by = max(0, seconds_left), "whole-listing"
        self.end = time.monotonic() + self.seconds

    def stop(self, code, **detail):
        return _Stop({"code": code, "stage": self.stage, "detail": detail})

    def late(self):
        return self.stop("timed-out", reason=self.limited_by, seconds=round(self.seconds, 1))

    def left(self):
        """The seconds until the deadline. Every wait asks here first."""
        left = self.end - time.monotonic()
        if left <= 0:
            raise self.late()
        return left


def _ours(error):
    """Whether an error is this machine's own: too few descriptors, no memory, a local bar."""
    return not isinstance(error, ssl.SSLError) and error.errno in (
        errno.EMFILE, errno.ENFILE, errno.ENOBUFS, errno.ENOMEM, errno.EPERM)


_NO_ADDRESS = {getattr(socket, name) for name in ("EAI_NONAME", "EAI_NODATA")
               if hasattr(socket, name)}


def _look_up(run, host, port):
    """The network addresses of a host, asked for once. Every one of them has to be public."""
    run.stage, box = "lookup", []
    if host in run.blocked_hosts:
        raise run.stop("retry-later")
    run.left()                                  # with no time left, nothing is asked

    def ask():
        try:
            box.append(run.net.lookup(host, port))
        except Exception as error:              # handed over, and judged below
            box.append(error)

    # A lookup cannot be given a limit of time, so it runs beside us and is left behind when late.
    thread = threading.Thread(target=ask, daemon=True)
    thread.start()
    thread.join(run.left())
    if not box:
        raise run.late()
    found = box[0]
    if isinstance(found, socket.gaierror):
        reason = "no-address" if found.errno in _NO_ADDRESS else "lookup-failed"
        raise run.stop("host-not-found", reason=reason)
    if isinstance(found, OSError) and not _ours(found):
        raise run.stop("host-not-found", reason="lookup-failed")
    if isinstance(found, Exception):
        raise found
    if not found:
        raise run.stop("host-not-found", reason="no-address")
    for address in found:
        kind = _not_public(address)
        if kind:
            raise run.stop("host-not-public", kind=kind)
    return list(dict.fromkeys(found))


_BY_NUMBER = {errno.ECONNREFUSED: "refused", errno.ECONNRESET: "reset",
              errno.ECONNABORTED: "reset",
              errno.ENETUNREACH: "unreachable", errno.EHOSTUNREACH: "unreachable",
              errno.ENETDOWN: "unreachable", errno.EHOSTDOWN: "unreachable",
              errno.EADDRNOTAVAIL: "unreachable", errno.EAFNOSUPPORT: "unreachable",
              errno.EACCES: "unreachable"}        # Linux gives it for a router's refusal over IPv6


def _connect(run, addresses, port):
    """A connection to one of the checked addresses itself. If one fails, the next is tried.

    IPv4 comes first, since a hosted runner has no way out over IPv6.
    """
    run.stage, reasons = "connect", []
    addresses = sorted(addresses, key=lambda address: ":" in address)[:_MOST_ADDRESSES]
    for place, address in enumerate(addresses):
        others, seconds = len(addresses) - place - 1, run.left()
        if others or ":" in address:
            seconds = min(seconds / (others + 1), _FIRST_TRIES)
        try:
            return run.net.connect(address, port, seconds)
        except TimeoutError:
            reasons.append("no-answer")
        except OSError as error:
            if _ours(error):
                raise
            reasons.append(_BY_NUMBER.get(error.errno, "other"))
    run.left()
    reason = min(reasons, key=WORDS["connect-failed"][1].index)
    if ":" in addresses[0] and reason in ("no-answer", "unreachable"):
        reason = "only-ipv6"
    raise run.stop("connect-failed", reason=reason, tried=len(reasons))


# The numbers under which OpenSSL reports a certificate that it does not accept.
_CERTIFICATE = {9: "not-yet-valid", 10: "expired", 18: "unknown-issuer", 19: "unknown-issuer",
                20: "unknown-issuer", 21: "unknown-issuer", 62: "other-name"}


def _secure(run, sock, host, context):
    """TLS over a connection, with the certificate checked against the host's name."""
    run.stage = "tls"
    try:
        sock.settimeout(run.left())
        sock = context.wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False,
                                   suppress_ragged_eofs=False)
        sock.do_handshake()
        return sock
    except BaseException as error:
        sock.close()
        if isinstance(error, OSError):
            run.left()                          # the guard's end is a late one, and told as such
        if isinstance(error, TimeoutError):
            raise run.late() from None
        if isinstance(error, ssl.SSLCertVerificationError):
            reason = _CERTIFICATE.get(error.verify_code, "certificate")
        elif isinstance(error, ssl.SSLError) and not isinstance(
                error, (ssl.SSLEOFError, ssl.SSLZeroReturnError, ssl.SSLSyscallError)):
            reason = "no-agreement"
        elif isinstance(error, OSError) and not _ours(error):
            reason = "connection-lost"
        else:
            raise
        raise run.stop("tls-failed", reason=reason) from None


def _end(twin):
    """The guard's one act."""
    with contextlib.suppress(OSError):
        twin.shutdown(socket.SHUT_RDWR)


@contextlib.contextmanager
def _open(run, scheme, host):
    """A connection to a host, under TLS for https. At the deadline a guard ends it from outside.

    Each wait has the time that is left as its limit, but TLS takes in some messages without coming
    back to us. A server that sends them without a break could hold one read for as long as it likes.
    """
    context = run.net.context() if scheme == "https" else None         # raises if the fault is ours
    sock = _connect(run, _look_up(run, host, _PORTS[scheme]), _PORTS[scheme])
    try:
        with contextlib.closing(sock.dup()) as twin:
            guard = threading.Timer(max(0, run.end - time.monotonic()), _end, [twin])
            guard.daemon = True
            guard.start()
            try:
                if context:
                    sock = _secure(run, sock, host, context)
                yield sock
            finally:
                guard.cancel()
                guard.join()
    finally:
        sock.close()


class _Reader:
    """What a server sends, taken in under the run's one deadline."""

    def __init__(self, run, sock):
        self.run, self.sock, self.buffer = run, sock, bytearray()
        self.head_left = _MOST_HEAD
        self.anything = False         # whether one byte has come
        self.closed_by_tls = False    # whether the server itself said, under TLS, that it was done

    def _more(self):
        """Takes in what has come. False once the connection has ended, in whatever way."""
        try:
            self.sock.settimeout(self.run.left())
            data = self.sock.recv(_BLOCK)
        except TimeoutError:
            raise self.run.late() from None
        except OSError as error:
            if _ours(error):
                raise
            self.run.left()                     # the guard's end is a late one, and told as such
            return False
        if not data:
            self.run.left()
            self.closed_by_tls = isinstance(self.sock, ssl.SSLSocket)
            return False
        self.anything = True
        self.buffer += data
        return True

    def line(self, most):
        """One line without its end, or None if the connection ends first."""
        seen = 0
        while (end := self.buffer.find(b"\n", seen)) < 0 and len(self.buffer) <= most:
            seen = len(self.buffer)
            if not self._more():
                return None
        if not 0 <= end <= most:
            raise _TooLong
        line = bytes(self.buffer[:end])
        del self.buffer[:end + 1]
        return line.removesuffix(b"\r")

    def some(self, most):
        """At most this many bytes of a body, or none once the connection has ended."""
        if not self.buffer and not self._more():
            return b""
        block = bytes(self.buffer[:most])
        del self.buffer[:most]
        return block


_STATUS_LINE = re.compile(rb"HTTP/1\.([01]) ([1-5][0-9]{2})(?: [^\r\0]*)?")
_HEADER_LINE = re.compile(rb"([!#$%&'*+.^_`|~0-9A-Za-z-]+):([^\r\0]*)")


def _head_line(run, reader):
    try:
        line = reader.line(reader.head_left)
    except _TooLong:
        raise run.stop("answer-not-read", rule="head-too-large") from None
    if line is None:
        raise run.stop("answer-not-read", rule="cut-head" if reader.anything else "no-answer")
    reader.head_left -= len(line) + 1
    return line


def _head(run, reader):
    """The version (0 or 1), the status, and the headers of the answer that counts.

    A line that is no header ends the exchange: a reader that skips one can miss a length after it.
    """
    for _ in range(_MOST_INTERIM + 1):
        first = _STATUS_LINE.fullmatch(_head_line(run, reader))
        if not first:
            raise run.stop("answer-not-read", rule="status-line")
        headers, values = {}, None
        while line := _head_line(run, reader):
            if line[0] in b" \t" and values and b"\r" not in line and b"\0" not in line:
                values[-1] += b" " + line.strip(b" \t")         # the old way to go on with a line
                continue
            header = _HEADER_LINE.fullmatch(line)
            if not header:
                raise run.stop("answer-not-read", rule="header-line")
            values = headers.setdefault(header[1].decode("ascii").lower(), [])
            values.append(header[2].strip(b" \t"))
        status = int(first[2])
        if status == 101:
            break
        if status >= 200:
            headers = {name: [v.decode("latin-1") for v in row] for name, row in headers.items()}
            return int(first[1]), status, headers
    raise run.stop("answer-not-read", rule="interim-answer")


def _ask(run, sock, host, target, accept, user_agent):
    """Sends the one request of a hop, with these four headers and no other.

    It does not ask for the connection to be closed: a server that may keep it open has to say where
    the body ends. We close it ourselves.
    """
    run.stage = "request"
    request = "\r\n".join((f"GET {target} HTTP/1.1", f"Host: {host}", f"User-Agent: {user_agent}",
                           f"Accept: {accept}", "Accept-Encoding: identity", "", "")).encode("ascii")
    try:
        sock.settimeout(run.left())
        sock.sendall(request)
    except TimeoutError:
        raise run.late() from None
    except OSError as error:
        if _ours(error):
            raise
        run.left()
        raise run.stop("answer-not-read", rule="no-answer") from None
    return _Reader(run, sock)


def _next(run, asked, hops, headers, max_redirects):
    """The address that a redirect from `asked` leads to, with its parts, if the rules accept it.

    A chain that began over https never leaves it. One that began over http could be altered from
    its first step, so a later step back to http exposes nothing new.
    """
    run.stage, hop = "redirect", hops[-1]
    values = headers.get("location", [])
    if len(values) != 1 or not values[0]:
        raise run.stop("redirect-not-accepted", rule="location-header")
    given = values[0]
    try:
        if not _SCHEME.match(given):
            given = _resolve(asked, given)
        parts = _parts(given, _LONGEST_REDIRECT)
        if len(shown(given)) > _LONGEST:
            raise _Refused("too-long")
    except _Refused as refusal:
        raise run.stop("redirect-not-accepted", rule=refusal.args[0]) from None
    if hops[0]["scheme"] == "https" and parts[0] == "http":
        raise run.stop("redirect-not-accepted", rule="https-to-http")
    hop["location"] = shown(given)
    hop["query_omitted"] |= hop["location"] != given
    if len(hops) > max_redirects:
        raise run.stop("redirect-limit", limit=max_redirects)
    return given, parts


# --- What the headers of an answer say -------------------------------------------------------

_MEDIA_TYPE = re.compile(r"[a-z0-9][a-z0-9_.+-]{0,126}/[a-z0-9][a-z0-9_.+-]{0,126}")
_ETAG = re.compile(r'(?:W/)?"[A-Za-z0-9._~:;,+/=-]{0,200}"')
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_DATE = re.compile(r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), ([0-9]{2}) (" + "|".join(_MONTHS)
                   + r") ([0-9]{4}) ([0-9]{2}):([0-9]{2}):([0-9]{2}) GMT")


def _one(headers, name):
    """The value of a header that came once, or ''."""
    values = headers.get(name, [])
    return values[0] if len(values) == 1 else ""


def _usual(pattern, value):
    """A server's text in its usual form, or None."""
    return value if pattern.fullmatch(value) else None


def _retry_after(headers):
    """The seconds that the server asks the catalog to wait, or None. It can give a date.

    More than nine digits are no usable wait, in whichever form they come.
    """
    value = _one(headers, "retry-after")
    if re.fullmatch("[0-9]{1,9}", value):
        return int(value)
    found = _DATE.fullmatch(value)
    if not found:
        return None
    day, month, year, hour, minute, second = found.groups()
    try:
        then = datetime.datetime(int(year), _MONTHS.index(month) + 1, int(day), int(hour),
                                 int(minute), int(second), tzinfo=datetime.timezone.utc)
    except ValueError:
        return None
    now = datetime.datetime.now(datetime.timezone.utc)
    seconds = max(0, math.ceil((then - now).total_seconds()))
    return seconds if seconds < 10**9 else None


def _tokens(headers, name):
    """The comma-separated words of a header, in small letters, without the word 'identity'."""
    words = [word.strip(" \t").lower() for value in headers.get(name, [])
             for word in value.split(",")]
    return [word for word in words if word not in ("", "identity")]


def _framing(run, version, headers):
    """How the end of the body is known: ('length', n), ('chunks', None), or ('close', None).

    A body that is packed, or whose end is told in two ways or in an unclear one, is not read.
    """
    if _tokens(headers, "content-encoding"):
        raise run.stop("answer-not-read", rule="content-coding")
    codings, lengths = _tokens(headers, "transfer-encoding"), headers.get("content-length")
    if codings:
        if codings != ["chunked"] or version == 0 or lengths:
            raise run.stop("answer-not-read", rule="transfer-coding")
        return "chunks", None
    if lengths is None:
        return "close", None
    stated = {word.strip(" \t") for value in lengths for word in value.split(",")}
    if len(stated) != 1 or not re.fullmatch("[0-9]{1,15}", word := stated.pop()):
        raise run.stop("answer-not-read", rule="length")
    return "length", int(word)


# --- The body --------------------------------------------------------------------------------

_CHUNK_SIZE = re.compile(rb"([0-9A-Fa-f]{1,12})[ \t]*(?:;[^\r\0]*)?")
_NOTHING = re.compile(rb"")


def _body(run, reader, way, stated, most):
    """The body in blocks, and a stop if it is too large or not whole.

    Every error of the network ends in here. So an error in the loop that takes the blocks is one
    of this machine's own, and it is raised.
    """
    count = 0

    def cut(reason):
        return run.stop("body-cut", reason=reason, count=count, stated=stated)

    def up_to(end, reason):
        nonlocal count
        while count < end:
            block = reader.some(end - count)
            if not block:
                raise cut(reason)
            count += len(block)
            yield block

    def chunk_line(form, longest):
        try:
            line = reader.line(longest)
        except _TooLong:
            line = b"?"
        if line is None:
            raise cut("no-last-chunk")
        found = form.fullmatch(line)
        if not found:
            raise run.stop("answer-not-read", rule="chunk")
        return found

    if way == "length":
        if stated > most:
            raise run.stop("too-large", limit=most, stated=stated)
        yield from up_to(stated, "shorter-than-stated")
    elif way == "chunks":
        while size := int(chunk_line(_CHUNK_SIZE, 4096)[1], 16):
            if count + size > most:
                raise run.stop("too-large", limit=most, stated=None)
            yield from up_to(count + size, "no-last-chunk")
            chunk_line(_NOTHING, 2)
    else:
        while block := reader.some(_BLOCK):
            count += len(block)
            if count > most:
                raise run.stop("too-large", limit=most, stated=None)
            yield block
        if not reader.closed_by_tls:            # a cut and an end look the same from here
            raise cut("end-not-shown")


def _save(blocks, out_dir):
    """Writes the body to a new file. Its size, its sum, and its path, read from that file."""
    path = os.path.join(out_dir, "body-" + secrets.token_hex(16))
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    whole = False
    try:
        with os.fdopen(descriptor, "w+b") as file:
            count = 0
            for block in blocks:
                file.write(block)
                count += len(block)
            file.flush()
            size = os.fstat(file.fileno()).st_size
            file.seek(0)
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        if size != count:
            raise OSError(errno.EIO, "the file does not hold what was written to it")
        whole = True
        return size, digest, path
    finally:
        if not whole:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)


# --- The whole -------------------------------------------------------------------------------

def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _walk(run, record, address, accept, user_agent, max_bytes, max_redirects, out_dir):
    """Goes from address to address until one answers without a redirect. Fills in the record."""
    try:
        scheme, host, target = _parts(address)
    except _Refused as refusal:
        raise run.stop("address-not-accepted", rule=refusal.args[0]) from None
    while True:
        address = address.partition("#")[0]
        with _open(run, scheme, host) as sock:
            reader = _ask(run, sock, host, target, accept, user_agent)
            version, status, headers = _head(run, reader)
            hop = {"address": shown(address), "scheme": scheme, "status": status,
                   "location": None, "query_omitted": "?" in address}
            record["hops"].append(hop)
            record["answered"], record["status"] = hop["address"], status
            if status in _REDIRECTS:
                address, (scheme, host, target) = _next(run, address, record["hops"], headers,
                                                        max_redirects)
                record["answered"] = record["status"] = None       # until the next one answers
                continue
            run.stage = "status"
            if status == 429:
                raise run.stop("too-many-requests", retry_after_seconds=_retry_after(headers))
            if status == 503 and (seconds := _retry_after(headers)) is not None:
                raise run.stop("status-not-200", status=status, retry_after_seconds=seconds)
            if status != 200:
                raise run.stop("status-not-200", status=status)
            run.stage = "body"
            kind = _one(headers, "content-type").partition(";")[0].strip(" \t").lower()
            record["media_type"] = _usual(_MEDIA_TYPE, kind)
            record["etag"] = _usual(_ETAG, _one(headers, "etag"))
            record["last_modified"] = _usual(_DATE, _one(headers, "last-modified"))
            blocks = _body(run, reader, *_framing(run, version, headers), max_bytes)
            record["bytes"], record["sha256"], record["body_path"] = _save(blocks, out_dir)
            record["base"] = address
            return


def _fetch(address, *, accept, user_agent, max_bytes, timeout_seconds, max_redirects, out_dir,
           seconds_left=None, blocked_hosts=(), net):
    for name, text in (("accept", accept), ("user_agent", user_agent)):
        if not isinstance(text, str) or not re.fullmatch("[!-~](?:[ -~]{0,998}[!-~])?", text):
            raise ValueError(f"{name} has to be 1 to 1,000 printable ASCII characters, "
                             "with no space at either end")
    if not (max_bytes > 0 and 0 < timeout_seconds < math.inf and max_redirects >= 0
            and (seconds_left is None or seconds_left < math.inf)):
        raise ValueError("a limit is out of range")
    if isinstance(blocked_hosts, str):
        raise ValueError("blocked_hosts has to be a collection of names")
    if not os.path.isdir(out_dir):
        raise NotADirectoryError(errno.ENOTDIR, "out_dir is not a folder")
    asked = shown(address) if isinstance(address, str) else address
    record = {"asked": asked, "query_omitted": asked != address, "started": _now(),
              "finished": None, "hops": [], "answered": None, "status": None, "media_type": None,
              "etag": None, "last_modified": None, "bytes": None, "sha256": None,
              "body_path": None, "base": None, "outcome": None, "stop": None}
    run = _Run(timeout_seconds, seconds_left, blocked_hosts, net)
    try:
        _walk(run, record, address, accept, user_agent, max_bytes, max_redirects, out_dir)
        record["outcome"] = "received"
    except _Stop as stop:
        record["outcome"], record["stop"] = "stopped", stop.args[0]
    record["finished"] = _now()
    return record


def fetch(address, *, accept, user_agent, max_bytes, timeout_seconds, max_redirects, out_dir,
          seconds_left=None, blocked_hosts=()):
    """Asks one address once and gives the record of the exchange.

    `timeout_seconds` is the limit for this document. `seconds_left` is what remains of a longer
    limit that the caller keeps, such as the one for a listing with all its imports. The shorter one
    counts. A stop with 'timed-out' says which it was, and in `seconds` how many this document had.
    With nothing left, nothing is asked.

    `blocked_hosts` holds the names, in small letters, of hosts that have asked for fewer requests.
    None of them is asked, also where a redirect leads to one: the stop is then 'retry-later'.

    `asked` is the address as written, without its query. `hops` has one entry for each address that
    answered, in order, the last one included, without its fragment, since none is ever sent. A
    hop's `location` is the absolute address that a redirect gave, as written, if the redirect is
    accepted. `answered` and `status` belong to the address at the end of this chain. They are null
    if it did not answer, and that address is then the last hop's `location`, or `asked` if there is
    no hop. `media_type`, `etag`, and `last_modified` are those of an answer with the status 200.
    `query_omitted` stands beside `asked` and in each hop, and speaks of the addresses there.
    """
    return _fetch(address, accept=accept, user_agent=user_agent, max_bytes=max_bytes,
                  timeout_seconds=timeout_seconds, max_redirects=max_redirects, out_dir=out_dir,
                  seconds_left=seconds_left, blocked_hosts=blocked_hosts, net=_Net())
