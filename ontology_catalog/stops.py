"""Public explanations. Keep untrusted error messages out of the output."""

# Each entry contains the observed cause, the next action and the responsible role.
_PUBLISHER = "The publisher can make this change."
_SUBMITTER = "The submitter can correct the address."
_MAINTAINER = "The catalog maintainers can investigate."
_STOPS = {
    "address-not-accepted": (
        "The address does not meet the catalog’s address rules.",
        "Use a public HTTP or HTTPS address without credentials or a query and use the default port.",
        _SUBMITTER),
    "address-query": (
        "The submitted address contains a query.",
        "Use a stable document address without the question mark and query.", _SUBMITTER),
    "retry-later": (
        "The catalog paused requests to this host after HTTP 429.",
        "Retry after the server’s waiting period.", _MAINTAINER),
    "xml-entity-limit": (
        "The XML uses an unsupported entity or exceeds the expansion limit.",
        "Reduce the number and nesting of internal entities.", _PUBLISHER),
    "axiom-external-xml": (
        "The axiom reader stopped at an external XML declaration.",
        "Supply a document that needs no external entities.", _PUBLISHER),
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
    "host-not-found": (
        "The host name did not resolve.", "Check the spelling or try again later.", _SUBMITTER),
    "host-not-public": (
        "The host did not resolve exclusively to public addresses.",
        "Give the address of a publicly accessible copy.", _SUBMITTER),
    "connect-failed": (
        "The catalog could not connect to the server.",
        "Check that the server accepts connections and try again.", _PUBLISHER),
    "tls-failed": (
        "The secure connection could not be established.",
        "Check the server certificate and secure connection settings.", _PUBLISHER),
    "timed-out": (
        "The request exceeded the time limit.", "Try the check again when the server responds.", _MAINTAINER),
    "redirect-limit": (
        "The server redirected the request more than five times.",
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
        "The server’s answer was missing, malformed or compressed.",
        "Return a complete HTTP response with an uncompressed document.", _PUBLISHER),
    "body-cut": (
        "The transfer ended before the full file arrived.",
        "Check that the server sends the entire file and retry.", _PUBLISHER),
    "empty-body": (
        "The server sent an empty document.", "Serve an ontology file at this address.", _PUBLISHER),
    "web-page": (
        "The server returned a web page.", "Submit the direct address of the ontology file.", _SUBMITTER),
    "unsupported-syntax": (
        "The catalog could not identify a supported format.",
        "Check whether a Turtle, RDF/XML or OWL/XML edition is available.", _SUBMITTER),
    "remote-context": (
        "The JSON-LD file refers to a context outside the file. The reader did not request it.",
        "Provide a Turtle, RDF/XML or OWL/XML edition.", _PUBLISHER),
    "open-limit": (
        "This account has more than 25 open submissions.",
        "Wait until fewer submissions are open and submit again.", _SUBMITTER),
    "scope-time": (
        "The main file and imports exceeded the time budget.",
        "Review the response times and schedule another check.", _MAINTAINER),
    "scope-bytes": (
        "The files reached the total transfer limit for one check.",
        "Review the scope and the catalog’s transfer limit.", _MAINTAINER),
    "xml-doctype": (
        "This reader cannot safely process the XML declarations in the file.",
        "Supply an edition without a document type or custom entity declarations.", _PUBLISHER),
    "parse-failed": (
        "The reader could not parse the document.",
        "Check the file’s syntax and encoding in the stated format.", _PUBLISHER),
    "missing-header": (
        "The reader found no ontology declaration.", "Check that the file declares the ontology.", _PUBLISHER),
    "multiple-headers": (
        "The reader found more than one ontology declaration.",
        "Provide a file that identifies a single ontology.", _PUBLISHER),
    "unnamed-ontology": (
        "The ontology has no identifying IRI.", "Supply an ontology IRI in the header.", _PUBLISHER),
    "invalid-version": (
        "The reader could not establish one version identifier.",
        "Use at most one version IRI in the header.", _PUBLISHER),
    "invalid-import": (
        "The reader could not assign an import to the ontology.",
        "Use an IRI for each import and declare it on the ontology.", _PUBLISHER),
    "invalid-iri": (
        "The reader could not interpret an identifier.",
        "Check the spelling and base address of the identifiers in the header.", _PUBLISHER),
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
        "The axiom reader could not load the document.",
        "Check the file format and its declarations against the version the catalog read.", _PUBLISHER),
    "axiom-scope": (
        "The axiom reader could not load the expected set of imports.",
        "Compare the import declarations with the identities of the files received.", _MAINTAINER),
    "axiom-unparsed": (
        "The axiom reader left some statements unread.",
        "Review the unread statements and check the declarations they depend on.", _PUBLISHER),
    "axiom-guessed": (
        "The axiom reader inferred some entity types.",
        "Check whether the file or its imports explicitly declare those types.", _PUBLISHER),
    "reader-disagreement": (
        "The two readers disagree on an ontology name, a version or an import.",
        "Compare both headers and the bases used to resolve relative names.", _MAINTAINER),
    "changed-identity": (
        "The current document names a different ontology.",
        "Check whether this address still belongs to the listed ontology.", "A curator can review the identity."),
    "empty-ontology": (
        "The reader found no axioms in the main document.",
        "Check whether the document was intended to contain only a header.", "A curator can review the file."),
}


def explain(code, *, imported=False, status=None):
    cause, remedy, actor = _STOPS[code]
    what = "an imported file" if imported else "the submitted file"
    if code == "status-not-200" and type(status) is int and 100 <= status <= 599:
        cause = f"The server returned HTTP {status} for this file."
    if imported and actor == _SUBMITTER:
        actor = _PUBLISHER
        remedy = "Check the import address in the file that declares it."
    return dict(code=code, where=f"The check stopped while examining {what}.",
                cause=cause, remedy=remedy, actor=actor)
