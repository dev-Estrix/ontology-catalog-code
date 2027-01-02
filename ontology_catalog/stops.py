"""Public explanations. Keep untrusted error messages out of the output."""

from pathlib import Path
import re
from traceback import walk_tb

from .fetch import CODES, WORDS, shown

# Each entry contains the observed cause, the next action and the responsible role.
_PUBLISHER = "The publisher can make this change."
_SUBMITTER = "The submitter can send a new form with the correct address."
_MAINTAINER = "The catalog maintainers can investigate."
_RETRY_CONNECTION = "Try again later. If the problem continues, check the connection at both ends."
_STOPS = {
    "address-not-accepted": (
        "The address does not meet the catalog’s address rules.",
        "Use a public HTTP or HTTPS address without credentials or a query and use the default port.",
        _SUBMITTER),
    "address-query": (
        "The submitted address contains a query.",
        "Use a stable document address without the question mark and query.", _SUBMITTER),
    "retry-later": (
        "The server of this address, or of one it leads to, asked the catalog to wait.",
        "Check again when the pause is over.",
        "This pause says nothing about the file or its address."),
    "run-limit": (
        "The daily check reached its time limit before it asked for this file.",
        "The listing remains on the schedule for daily checks.",
        "This says nothing about the file or its address."),
    "xml-entity-limit": (
        "The XML uses an unsupported entity or exceeds the expansion limit.",
        "Reduce the number and nesting of internal entities.", _PUBLISHER),
    "axiom-external-xml": (
        "The axiom reader stopped at an external XML declaration.",
        "Supply a document that needs no external entities.", _PUBLISHER),
    "header-limit": (
        "The header reader cannot record a name, title or list within its text limits.",
        "Check for very long names, invalid Unicode characters or an unusually large header.", _MAINTAINER),
    "header-depth": (
        "The header reader reached its nesting limit.",
        "Review the depth of nested expressions and the reader’s limit.", _MAINTAINER),
    "axiom-xml-limit": (
        "The header reader read the file, but an XML safeguard stopped the axiom reader.",
        "Check the XML expansion and nesting limits before asking for a file change.", _MAINTAINER),
    "axiom-depth": (
        "The axiom reader reached its nesting limit.",
        "Review the depth of nested expressions and the reader’s limit.", _MAINTAINER),
    "header-time": (
        "The header reader reached its time limit.",
        "Review the reading time and the size of the file.", _MAINTAINER),
    "header-memory": (
        "The header reader reached its memory limit.",
        "Review the reader’s memory limit.", _MAINTAINER),
    "axiom-time": (
        "The axiom reader reached its time limit.",
        "Review the reading time and the number of imports.", _MAINTAINER),
    "axiom-memory": (
        "The axiom reader reached its memory limit.",
        "Review the reader’s memory limit.", _MAINTAINER),
    "axiom-reader-stop": (
        "The header reader read the main file. The axiom step gave no result that the catalog could use, so nothing is "
        "said here of the file’s statements. The cause is not established.",
        "No change to the file is asked for.", _MAINTAINER),
    "host-not-found": (
        "The catalog could not obtain a network address for this host name.", "Check the host name and try again later.", _MAINTAINER),
    "host-not-public": (
        "The host did not resolve exclusively to public addresses.",
        "Give the address of a publicly accessible copy.", _SUBMITTER),
    "connect-failed": (
        "The catalog could not connect to the server.",
        _RETRY_CONNECTION, _MAINTAINER),
    "tls-failed": (
        "The secure connection could not be established.",
        _RETRY_CONNECTION, _MAINTAINER),
    "timed-out": (
        "The catalog ran out of time before it received the file.", "Repeat the check later or review the time limit.", _MAINTAINER),
    "redirect-limit": (
        "The server sent more redirects than the catalog allows.",
        "Shorten the redirect chain or correct a redirect loop.", _PUBLISHER),
    "redirect-not-accepted": (
        "A redirect led to an address that this service cannot use.",
        "Check the destination and keep secure requests on HTTPS.", _PUBLISHER),
    "status-not-200": (
        "The server did not return HTTP 200.",
        "Check that the requested document is available at this address.", _PUBLISHER),
    "too-many-requests": (
        "The server asked for fewer requests (HTTP 429).",
        "Wait for the server’s retry interval before requesting the file again.", _MAINTAINER),
    "too-large": (
        "The document exceeded the size limit.", "Review the file size and the catalog limit.", _MAINTAINER),
    "answer-not-read": (
        "The catalog could not read a complete response.",
        _RETRY_CONNECTION, _MAINTAINER),
    "body-cut": (
        "The catalog could not confirm that the entire file arrived.",
        _RETRY_CONNECTION, _MAINTAINER),
    "empty-body": (
        "The server sent an empty document.", "Serve an ontology file at this address.", _PUBLISHER),
    "web-page": (
        "The server returned a web page.", "Submit the direct address of the ontology file.", _SUBMITTER),
    "identity-query": (
        "Resolving an identifier would put a URL query in the public record.",
        "Use a stable ontology identifier without a query.", _PUBLISHER),
    "import-query": (
        "The catalog cannot distinguish these imports without exposing their URL queries.",
        "Provide distinct import addresses that do not need a query.", _PUBLISHER),
    "unsupported-syntax": (
        "The catalog could not identify a supported format.",
        "The catalog can check Turtle, RDF/XML and OWL/XML. Review support for this format.", _MAINTAINER),
    "remote-context": (
        "The JSON-LD file refers to a context outside the file. The reader did not request it.",
        "Provide a Turtle, RDF/XML or OWL/XML edition.", _PUBLISHER),
    "open-limit": (
        "This account opened more than 25 issues in the last 24 hours.",
        "Wait until no more than 25 issues fall within the last 24 hours.",
        "The submitter can then close and reopen the issue."),
    "scope-time": (
        "The time allowed for all the files in this check ran out.",
        "Review the response times and schedule another check.", _MAINTAINER),
    "scope-bytes": (
        "The files reached the total transfer limit for one check.",
        "Review the scope and the catalog’s transfer limit.", _MAINTAINER),
    "xml-doctype": (
        "This reader cannot safely process the XML declarations in the file.",
        "Supply an edition without a document type or custom entity declarations.", _PUBLISHER),
    "header-reader-stop": (
        "The header reader stopped unexpectedly. The cause is unknown and could lie in the file or the reader.",
        "Check that the file is complete and its syntax is valid.",
        "The publisher can check the file and the catalog maintainers can check the reader."),
    "parse-failed": (
        "The reader could not parse the document.",
        "Check the file’s syntax and encoding in the stated format.", _PUBLISHER),
    "encoding-conflict": (
        "The file is not in the encoding that it states, or in UTF-8 where it states none.",
        "Save the file in UTF-8. If it has an XML declaration, let the declaration name UTF-8.", _PUBLISHER),
    "xml-declaration": (
        "A line of the file looks like an XML declaration and is none by the rules of XML.",
        "Make the declaration the very first thing in the file, in the form <?xml version=\"1.0\" encoding=\"NAME\"?>, "
        "where NAME is the name of the file’s encoding. It begins with a letter and holds only letters, digits, and "
        "the signs . _ - . Or remove the declaration if the file is in UTF-8.", _PUBLISHER),
    "encoding-not-read": (
        "The catalog’s readers do not read the encoding that this file states.",
        "Review support for this encoding. The publisher can also save the file in UTF-8 and let its XML declaration "
        "name UTF-8.", _MAINTAINER),
    "missing-header": (
        "The reader found no ontology declaration.", "Check that the file declares the ontology.", _PUBLISHER),
    "multiple-headers": (
        "The reader found more than one ontology declaration.",
        "Provide a file that identifies a single ontology.", _PUBLISHER),
    "unnamed-ontology": (
        "At least one ontology header has no IRI. This catalog cannot yet read that kind of header.",
        "Review support for anonymous ontology headers.", _MAINTAINER),
    "invalid-version": (
        "The reader could not establish one version identifier.",
        "Use at most one version IRI in the header.", _PUBLISHER),
    "invalid-import": (
        "The reader could not assign an import to the ontology.",
        "Use an IRI for each import and declare it on the ontology.", _PUBLISHER),
    "local-reference": (
        "This reference looks like a path on one computer.",
        "If it is meant as a web address, write the full address.", _PUBLISHER),
    "invalid-iri": (
        "The reader could not use an identifier in the header.",
        "Check its spelling and base address. The catalog excludes local file and email addresses.", _PUBLISHER),
    "import-identity": (
        "The imported file declares a different identity.",
        "Check the import against the file’s ontology and version IRIs.", _PUBLISHER),
    "import-limit": (
        "The import chain exceeds five levels or 100 documents including the main file.",
        "Review the import scope and the service limits.", _MAINTAINER),
    "catalog-error": (
        "A catalog check could not finish.",
        "Check the service and repeat this inspection before drawing a conclusion about the file.", _MAINTAINER),
    "axiom-parse": (
        "The header reader read the file, but the axiom reader could not load it.",
        "Check the reader’s format support and XML limits before asking for a change to the file.", _MAINTAINER),
    "axiom-cycle": (
        "The imports form a cycle. The catalog read the files separately but cannot check their declarations together.",
        "Review support for cyclic imports before drawing a conclusion about this set of files.", _MAINTAINER),
    "axiom-scope": (
        "The axiom reader could not load the expected set of imports.",
        "Compare the import declarations with the identities of the files received.", _MAINTAINER),
    "axiom-unparsed": (
        "The axiom reader left some statements unread.",
        "Review the unread statements and check the declarations they depend on.", _PUBLISHER),
    "axiom-guessed": (
        "The reader could not confirm a declaration for an annotation property.",
        "Check the reader’s interpretation. If it is correct, declare the property "
        "or import a file that declares it.",
        "The publisher of each affected file can check this."),
    "reader-disagreement": (
        "The two readers disagree on an ontology name, a version or an import.",
        "Compare both headers and the bases used to resolve relative names.", _MAINTAINER),
    "changed-identity": (
        "The current document names a different ontology.",
        "Check whether this address still belongs to the listed ontology.", "A curator can review the identity."),
    "empty-ontology": (
        "The reader found no axioms in the files it read.",
        "Check whether the document was intended to contain only a header.", "A curator can review the file."),
}


# The same rules apply to submitted addresses and redirect destinations, except
# that redirects may include a query. Only the fixed words select public text.
_ADDRESS = {
    "too-long": ("is longer than 2,000 characters.", "Give a shorter address."),
    "host-not-ascii": (
        "uses characters outside ASCII in the host name or address prefix.",
        "Write the host name in its ASCII form and use HTTP or HTTPS."),
    "character": (
        "contains a character in the wrong place or an invalid escape.",
        "Use a host name without brackets. Encode special characters, such as %20 for a space."),
    "not-absolute": ("is incomplete.", "Give the full address, starting with https:// or http://."),
    "scheme": ("uses a protocol the catalog cannot request.", "Use HTTPS or HTTP."),
    "user-name": ("includes a field for user credentials.", "Use an address without a user name or password."),
    "host-name": (
        "has a host the catalog cannot use.",
        "Give a full public host name, such as www.example.org, with no dot at the end."),
    "port": ("specifies an unsupported port.", "Use the standard port for HTTP or HTTPS."),
    "query": ("includes a query.", "Give the direct address of the file without a query."),
}

_NETWORK = {
    "unspecified": "an address in a range for unspecified hosts",
    "loopback": "a loopback address that points back to the requesting computer",
    "private": "a private network address",
    "shared": "an address reserved for shared network use",
    "link-local": "an address usable only on the local network link",
    "multicast": "a multicast address that can identify a group of hosts",
    "platform": "an address reserved for the hosting platform",
    "reserved": "an address outside the ranges the catalog treats as public",
}

# How the axiom step can fail through the catalog's own doing, where the program knows it: where it stopped, and why.
STEP_FAULTS = {
    "not-isolated": (
        "The check stopped before the axiom reader started.",
        "The catalog could not confirm that the reader was isolated."),
    "not-started": (
        "The check stopped before the axiom reader started.",
        "The catalog could not start the reader."),
    "copy-lost": (
        "The check stopped before the axiom reader started.",
        "The catalog lost access to its own copy of a file."),
    "input-refused": (
        "The check stopped before the axiom reader read a file.",
        "The reader could not use the catalog’s own list of the files."),
    "report-refused": (
        "The check stopped at the axiom reader’s report.",
        "The report did not pass the catalog’s own test."),
    "report-too-large": (
        "The check stopped at the axiom reader’s report.",
        "The report exceeded the catalog’s size limit for one report."),
    "record-too-large": (
        "The check stopped at the record of its result.",
        "The axiom reader gave its report. With it, the record of this check would have exceeded the catalog’s size "
        "limit."),
}
_DETAILS = {
    ("host-not-found", "no-address"): (
        "The host name lookup returned no network address.",
        "Check the spelling of the host name.", _SUBMITTER),
    ("host-not-found", "lookup-failed"): (
        "The host name lookup failed. The problem could be on either side.",
        "Repeat the check later.", _MAINTAINER),
    ("connect-failed", "refused"): (
        "The catalog received a refusal when it tried to connect. The problem could be on either side.",
        _RETRY_CONNECTION, _MAINTAINER),
    ("connect-failed", "reset"): (
        "The connection broke while the catalog was trying to connect. The problem could be on either side.",
        _RETRY_CONNECTION, _MAINTAINER),
    ("connect-failed", "no-answer"): (
        "The catalog received no answer to its connection attempt in time.",
        "Repeat the check later and check whether the host is reachable.", _MAINTAINER),
    ("connect-failed", "only-ipv6"): (
        "This host has only IPv6 addresses. The catalog can reach only IPv4 addresses.",
        "Review IPv6 support or use a copy available over IPv4.", _MAINTAINER),
    ("connect-failed", "unreachable"): (
        "The catalog found no route to the server. The problem could be on either side.",
        "Repeat the check later.", _MAINTAINER),
    ("connect-failed", "other"): (
        "A network error prevented the connection. The catalog could not identify the cause.",
        "Repeat the check and investigate the connection if it happens again.", _MAINTAINER),
    ("tls-failed", "expired"): (
        "A certificate for the server or an issuer has expired.",
        "Renew the expired certificate or send current issuer certificates.", _PUBLISHER),
    ("tls-failed", "not-yet-valid"): (
        "A certificate for the server or an issuer is not yet valid.",
        "Check the dates on every certificate the server sends.", _PUBLISHER),
    ("tls-failed", "other-name"): (
        "The server’s certificate does not cover this host name.",
        "Install a certificate that names this host.", _PUBLISHER),
    ("tls-failed", "unknown-issuer"): (
        "The catalog could not trace the server’s certificate to a trusted authority.",
        "Check that the server sends the full certificate chain.", _PUBLISHER),
    ("tls-failed", "certificate"): (
        "The catalog could not verify the server’s certificate.",
        "Check the certificate and the chain of authorities that issued it.", _PUBLISHER),
    ("tls-failed", "no-agreement"): (
        "The server and the catalog could not agree on a secure connection.",
        "Check that the server supports TLS 1.2 or later for this host on port 443.", _PUBLISHER),
    ("tls-failed", "connection-lost"): (
        "The connection ended while the catalog was securing it. The problem could be on either side.",
        _RETRY_CONNECTION, _MAINTAINER),
    ("timed-out", "one-document"): (
        "This file did not arrive within the catalog’s time limit for one file.",
        "Repeat the check later or review the time limit for a file.", _MAINTAINER),
    ("timed-out", "whole-listing"): (
        "The time for the whole listing ran out before the catalog had this file.",
        "Repeat the check or review the number of imports and the time limit.", _MAINTAINER),
    ("answer-not-read", "no-answer"): (
        "The connection ended before the catalog received an HTTP response. The problem could be on either side.",
        _RETRY_CONNECTION, _MAINTAINER),
    ("answer-not-read", "cut-head"): (
        "The response ended before the catalog received all the HTTP headers. The problem could be on either side.",
        _RETRY_CONNECTION, _MAINTAINER),
    ("answer-not-read", "head-too-large"): (
        "The HTTP status and header lines exceeded the catalog’s size limit.",
        "Reduce the size of the response headers.", _PUBLISHER),
    ("answer-not-read", "status-line"): (
        "The catalog could not read the HTTP status line.",
        "Check that the server returns a valid HTTP/1.1 status line.", _PUBLISHER),
    ("answer-not-read", "header-line"): (
        "The catalog could not read an HTTP header line.",
        "Check the names and formatting of the response headers.", _PUBLISHER),
    ("answer-not-read", "interim-answer"): (
        "The server requested a protocol change or sent too many preliminary responses.",
        "Send a final HTTP response without switching protocols.", _PUBLISHER),
    ("answer-not-read", "content-coding"): (
        "The server sent a Content-Encoding header even though the catalog asked for no encoding.",
        "Serve the file uncompressed without a Content-Encoding header.", _PUBLISHER),
    ("answer-not-read", "transfer-coding"): (
        "The server specified an unsupported or ambiguous way to transfer the file.",
        "Check Transfer-Encoding and avoid sending it together with Content-Length.", _PUBLISHER),
    ("answer-not-read", "length"): (
        "The catalog could not read a single file size from the Content-Length headers.",
        "Send one Content-Length header with the number of bytes.", _PUBLISHER),
    ("answer-not-read", "chunk"): (
        "The catalog could not read the boundaries between blocks of the HTTP response.",
        "Check the sizes and separators in the chunked transfer.", _PUBLISHER),
    ("redirect-not-accepted", "location-header"): (
        "The server announced a redirect without giving exactly one destination.",
        "Send one Location header with the destination address.", _PUBLISHER),
    ("redirect-not-accepted", "https-to-http"): (
        "The server redirected a secure request to an address without encryption.",
        "Redirect to an HTTPS address.", _PUBLISHER),
    ("body-cut", "shorter-than-stated"): (
        "The catalog received fewer bytes than the server’s Content-Length stated. The problem could be on either side.",
        _RETRY_CONNECTION, _MAINTAINER),
    ("body-cut", "no-last-chunk"): (
        "The transfer ended before the catalog received the final block marker. The problem could be on either side.",
        _RETRY_CONNECTION, _MAINTAINER),
    ("body-cut", "end-not-shown"): (
        "The server gave no length. The catalog could not tell whether the file arrived in full.",
        "Send the file with a Content-Length header.", _PUBLISHER),
}


def place(error):
    """Report only the exception class and locations in this package.

    Do not read source lines or format the exception, its arguments or its cause.
    """
    own = Path(__file__).parent
    lines = []
    for frame, number in walk_tb(error.__traceback__):
        path = Path(frame.f_code.co_filename)
        if path.parent == own and re.fullmatch(r"[a-z_]+\.py", path.name):
            lines.append(f"{path.name}:{number}")
    kind = type(error).__name__
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,63}", kind):
        kind = "Exception"
    return " ".join([kind, *lines[-8:]])


_HTTP_MEANINGS = {
    204: "no content",
    400: "bad request",
    401: "authentication required",
    403: "access denied",
    404: "not found",
    405: "request method not allowed",
    406: "no acceptable format available",
    408: "request timed out",
    410: "gone",
    451: "unavailable for legal reasons",
    500: "internal server error",
    502: "invalid response from another server",
    503: "service unavailable",
    504: "no timely response from another server",
}


def http_cause(status):
    meaning = _HTTP_MEANINGS.get(status)
    if meaning:
        return f"The server answered HTTP {status}, which means “{meaning}”."
    return f"The server answered HTTP {status} for this address."


# For 'axiom-parse' if only the files together stopped the axiom reader. The record shows what it read in each.
ONLY_TOGETHER = "The axiom reader read each file by itself, but it could not load them together."
TOGETHER_REMEDY = ("Compare how the files use the same names and how the reader loads their imports together "
                   "before asking for a change to any file.")


def explain(code, *, imported=False, status=None, detail=None, redirected=False, total_limit=None):
    """Explain a known stop without copying server text or private diagnostics."""
    cause, remedy, actor = _STOPS[code]
    what = "an imported file" if imported else "the main file"
    if type(detail) is dict and code in WORDS:
        field, allowed = WORDS[code]
        word = detail.get(field)
        if type(word) is str and word in allowed:
            if code in ("address-not-accepted", "redirect-not-accepted") and word in _ADDRESS:
                prefix = "The redirect destination" if code == "redirect-not-accepted" else "The address"
                problem, remedy = _ADDRESS[word]
                if word == "too-long" and code == "redirect-not-accepted":
                    problem = "exceeds the catalog’s length limit for a redirect."
                cause = f"{prefix} {problem}"
            elif code == "host-not-public":
                cause = f"The host name lookup returned {_NETWORK[word]}."
            else:
                cause, remedy, actor = _DETAILS[code, word]
    if code == "encoding-not-read" and type(detail) is dict and detail.get("encoding"):
        cause = f"The file states the encoding “{detail['encoding']}”. The catalog’s readers do not read it."
    if redirected:
        what = "the redirect destination for " + what
        if code == "host-not-public":
            cause = "The redirect led to a host that did not resolve exclusively to public addresses."
            remedy, actor = "Redirect to a public copy of the file.", _PUBLISHER
        elif code == "host-not-found" and actor == _SUBMITTER:
            cause = "The redirect led to a host name for which no network address is known."
            remedy, actor = "Correct the destination of the redirect.", _PUBLISHER
        elif code == "connect-failed" and type(detail) is dict and detail.get("reason") == "only-ipv6":
            cause = "The redirect led to an IPv6-only host. The catalog can reach only IPv4 addresses."
            remedy = "Review IPv6 support or redirect to a host that also offers IPv4."
    if code == "too-large" and total_limit is None:
        # A compact history event does not say which limit was reached.
        cause = "The check reached a size limit."
    elif code == "too-large" and total_limit:
        cause = "This file would take the listing over the size limit for all its files together."
        remedy = "Review the number and size of the imported files and the total limit."
    if code == "status-not-200" and type(status) is int and 200 < status <= 599 and status != 429:
        cause = http_cause(status)
        remedy = "Check the address and the server’s response before trying again."
        actor = ("The publisher can check the import declaration." if imported
                 else "The submitter and publisher can check the address together.")
        if status == 404:
            remedy = ("The catalog cannot tell why the server had no file at this address. "
                      "If the file moved or was removed, its publisher can restore it.")
            actor = ("If the import address is wrong, the publisher can correct the import declaration."
                     if imported else "If the address was entered wrongly, the submitter can send a new form with the right one.")
        elif status >= 500:
            remedy = "Try again later. The server reported a problem."
            actor = "If it continues, the publisher can check the server."
    if code == "too-many-requests" and type(detail) is dict and "retry_after_seconds" in detail:
        seconds = detail["retry_after_seconds"]
        if seconds is None:
            cause = "The server asked for fewer requests (HTTP 429) and gave no waiting time the catalog could read."
            remedy = "Wait before checking this host again."
        elif type(seconds) is int and 0 <= seconds <= 253402300799:
            # How long the catalog itself waits depends on the page, which knows whether the ontology is listed.
            unit = "second" if seconds == 1 else "seconds"
            remedy = f"Allow at least {seconds} {unit} from the response before checking this host again."
    if imported and actor == _SUBMITTER:
        actor = _PUBLISHER
        if code in ("address-not-accepted", "host-not-found", "host-not-public"):
            remedy = "Check the import declaration. " + remedy
        else:
            remedy = "Check the import address in the file that declares it."
    if code in CODES or code in ("address-query", "open-limit", "run-limit"):
        if code in ("body-cut", "too-large", "answer-not-read"):
            where = ("The check stopped while requesting an imported file." if imported
                     else "The check stopped while requesting the main file.")
        else:
            where = ("The catalog did not receive an imported file." if imported
                     else "The catalog received no ontology file.")
    elif code == "catalog-error":
        where = "The catalog could not record a reliable reading."
    elif code == "axiom-reader-stop":
        where = "The check stopped in the axiom step."
        if type(detail) is dict and detail.get("fault") in STEP_FAULTS:
            where, cause = STEP_FAULTS[detail["fault"]]
            cause = "The header reader read the main file. " + cause
            remedy = "This step calls for no change to the file."
    else:
        where = f"The check stopped while examining {what}."
    return dict(code=code, where=where, cause=cause, remedy=remedy, actor=actor)


def file_role(i, doc=None):
    """Only the recorded request can identify a file. Never copy a query or a redirect destination."""
    role = f"imported file {i}" if i else "the main file"
    if doc and doc.get("asked"):
        address = shown(doc["asked"])
        caution = ", query omitted" if doc.get("query_omitted") or address != doc["asked"] else ""
        role += f" ({address}{caution})"
    return role


def collection_stop(stop, docs, *, addresses=True):
    """The limit interrupted collection, before any request for the next import."""
    if stop["code"] == "import-limit" and docs:
        role = file_role(len(docs) - 1, docs[-1] if addresses else None)
        return dict(stop, where=f"The check reached the limit while listing the imports of {role}.")
    if stop["code"] in ("scope-time", "scope-bytes"):
        step = "the next import" if docs else "the main file"
        return dict(stop, where=f"The check stopped before requesting {step}.")
    return stop


IMPORT_WEB = "The publisher can check the import declaration and correct the address if it is wrong."
IMPORT_SERVICE = "If the address is right, the server operator can provide a readable ontology file there."


def at_document(stop, doc, i, *, addresses=True):
    """Locate a stop during retrieval or header reading. The rest of the check can continue."""
    role = file_role(i, doc if addresses else None)
    if stop["code"] in CODES:
        if stop["code"] in ("body-cut", "too-large", "answer-not-read"):
            where = f"The check stopped while requesting {role}."
        else:
            where = f"The catalog did not receive {role}."
    else:
        where = f"The check stopped while examining {role}."
    if i and stop["code"] == "web-page":
        return dict(stop, where=where, remedy=IMPORT_WEB, actor=IMPORT_SERVICE)
    return dict(stop, where=where)
