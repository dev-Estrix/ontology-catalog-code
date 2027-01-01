"""Rebuild the public reading from a closed set of facts. No parser or network here."""

from datetime import datetime
import hashlib
import json
import re

from .reading import header_settings, reading
from .stops import explain

READER_SHA256 = "16a73c074f3df359a7338a84b4e0788785fe06117f931bb9796e9619ea776105"
MAX_RESULT = 16 * 1024 * 1024
READER = {
    "name": "OWL API", "distribution": "ROBOT", "release": "1.9.10",
    "sha256": READER_SHA256, "network": "disabled", "imports": "supplied files only",
    "base": "final response address", "timeout_seconds": 90,
}
HEADER = header_settings("7.6.0")
HEADER_STOPS = {
    "web-page", "empty-body", "xml-doctype", "unsupported-syntax", "parse-failed",
    "unnamed-ontology", "missing-header", "multiple-headers", "invalid-version", "remote-context",
    "invalid-import", "invalid-iri",
}
FETCH_STOPS = {
    "host-not-found", "host-not-public", "connect-failed", "tls-failed", "timed-out",
    "redirect-limit", "redirect-not-accepted", "status-not-200", "too-many-requests",
    "too-large", "body-cut",
}


def require(ok):
    if not ok:
        raise ValueError("Inconsistent evidence")


def strict_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def reject_number(_):
    raise ValueError("Only integers are supported")


def decode(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=strict_object,
                      parse_constant=reject_number, parse_float=reject_number)


def load(path, maximum=MAX_RESULT):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= maximum)
    return decode(path.read_bytes())


def packed(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode()


def digest(value):
    return hashlib.sha256(packed(value)).hexdigest()


def utc(value):
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    require(parsed.strftime("%Y-%m-%dT%H:%M:%SZ") == value)
    return value


def count(value):
    return type(value) is int and 0 <= value <= 2**31 - 1


def _iri(value):
    require(isinstance(value, str) and 1 <= len(value) <= 8192)
    require(re.fullmatch(r'[A-Za-z][A-Za-z0-9+.-]*:[^\s<>"{}|^\x60\\\x00-\x1f\x7f-\x9f]*', value))
    require(not value.lower().startswith("file:"))


def _compare(report, docs):
    """Return a fixed explanation when the structural reader cannot support a full claim."""
    require(set(report) == {"code", "owlapi_version", "documents", "root_alone",
                            "with_imports", "closure_axioms"})
    require(report["owlapi_version"] == "4.5.29")
    require(type(report["root_alone"]) is bool and type(report["with_imports"]) is bool)
    require(count(report["closure_axioms"]) if report["with_imports"] else report["closure_axioms"] is None)
    require(type(report["documents"]) is list and len(report["documents"]) == len(docs))
    reason = report["code"]
    require(reason in {None, "axiom-parse", "axiom-unparsed", "axiom-scope"})
    for i, (row, original) in enumerate(zip(report["documents"], docs, strict=True)):
        require(set(row) == {"ontology_iri", "version_iri", "imports", "axioms", "unparsed", "guessed"})
        require(isinstance(row["imports"], list))
        for iri in row["imports"]:
            _iri(iri)
        for name in ("ontology_iri", "version_iri"):
            if row[name] is not None:
                _iri(row[name])
        for name in ("axioms", "unparsed", "guessed"):
            require(row[name] is None or count(row[name]))
        if row["axioms"] is None:
            require(reason is not None)
        if not reason:
            if any(row[k] != original[k] for k in ("ontology_iri", "version_iri", "imports")):
                reason = "reader-disagreement"
            elif row["unparsed"]:
                reason = "axiom-unparsed"
            elif row["guessed"]:
                reason = "axiom-guessed"
    if not reason:
        require(report["root_alone"] and report["with_imports"])
        if not report["documents"][0]["axioms"]:
            reason = "empty-ontology"
    return reason


def combine(headers, report):
    """Keep file claims apart from process faults and proposed identity decisions."""
    require(headers["outcome"] == "header-only")
    code = _compare(report, headers["documents"])
    result = dict(headers, readers=[HEADER, READER], owl=report, axioms_checked=True,
                  outcome="complete")
    if code:
        read_some = any(d["axioms"] for d in report["documents"])
        result.update(outcome="incomplete" if read_some else "refused", stop=explain(code))
    return result


def fault():
    return reading([], stop=explain("catalog-error"), fault=True)


def validate(value, address, *, headers_allowed=False):
    """Check every derived field again before a result can enter the data branch."""
    from .checks import validate_documents
    require(isinstance(value, dict))
    docs = value["documents"]
    stamp = utc(value["checked_at"])
    if value["outcome"] == "error":
        result = fault()
    elif not docs:
        require(address is None)
        result = reading([], stop=explain("address-not-accepted"))
    elif "owl" in value or value["outcome"] == "header-only":
        require(address is not None)
        validate_documents(docs, address)
        result = reading(docs, reader=HEADER)
        if "owl" in value:
            result = combine(result, value["owl"])
        else:
            require(headers_allowed)
    else:
        require(address is not None)
        validate_documents(docs, address, partial=True)
        last = docs[-1]
        code = value["stop"]["code"]
        imported = len(docs) > 1
        if code in FETCH_STOPS:
            require("stage" in last and last["ontology_iri"] is None)
            if code == "status-not-200":
                require(last["status"] not in (None, 200, 429))
            if code == "too-many-requests":
                require(last["status"] == 429)
        elif code in HEADER_STOPS:
            require(last["status"] == 200 and last["ontology_iri"] is None and "stage" not in last)
        elif code == "import-identity":
            require(imported and last["ontology_iri"] and
                    last["asked"] not in (last["ontology_iri"], last["version_iri"]))
        else:
            require(code in ("import-limit", "address-not-accepted"))
            require(any(d["imports"] for d in docs))
            imported = True
        reason = explain(code, imported=imported, status=last["status"])
        result = reading(docs, stop=reason, reader=HEADER)
    result["checked_at"] = stamp
    require(packed(value) == packed(result))
    return result
