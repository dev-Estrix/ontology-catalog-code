"""Rebuild the public reading from a closed set of facts. No parser or network here."""

from datetime import datetime
import hashlib
import json
import re

from .reading import header_settings, reading, target
from .checks import _iri, validate_documents
from .stops import explain
from .fetch import WORDS

READER_SHA256 = "16a73c074f3df359a7338a84b4e0788785fe06117f931bb9796e9619ea776105"
MAX_RESULT = 16 * 1024 * 1024
READER = {
    "name": "OWL API", "distribution": "ROBOT", "release": "1.9.10",
    "sha256": READER_SHA256, "network": "disabled", "imports": "supplied files only",
    "base": "final response address", "timeout_seconds": 90,
}
HEADER = header_settings("7.6.0")
HEADER_STOPS = {
    "identity-query", "import-query", "xml-entity-limit", "header-time", "header-memory", "web-page", "empty-body", "xml-doctype", "unsupported-syntax", "parse-failed",
    "unnamed-ontology", "missing-header", "multiple-headers", "invalid-version", "remote-context",
    "invalid-import", "invalid-iri",
}
FETCH_STOPS = {
    "host-not-found", "host-not-public", "connect-failed", "tls-failed", "timed-out",
    "redirect-limit", "redirect-not-accepted", "status-not-200", "too-many-requests",
    "too-large", "body-cut", "answer-not-read",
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


def _compare(report, docs):
    """Return a fixed explanation when the structural reader cannot support a full claim."""
    require(set(report) == {"code", "owlapi_version", "documents", "root_alone",
                            "with_imports", "closure_axioms"})
    require(report["owlapi_version"] == "4.5.29")
    require(type(report["root_alone"]) is bool and type(report["with_imports"]) is bool)
    require(count(report["closure_axioms"]) if report["with_imports"] else report["closure_axioms"] is None)
    require(type(report["documents"]) is list and len(report["documents"]) == len(docs))
    reason = report["code"]
    require(reason in {None, "axiom-parse", "axiom-unparsed", "axiom-guessed", "axiom-scope", "axiom-external-xml"})
    for i, (row, original) in enumerate(zip(report["documents"], docs, strict=True)):
        require(set(row) == {"ontology_iri", "version_iri", "imports", "axioms", "unparsed", "guessed",
                             "logical_axioms", "guessed_annotations", "unparsed_examples", "guessed_examples",
                             "file_names", "undeclared_annotations", "undeclared_examples"})
        require(isinstance(row["imports"], list))
        for iri in row["imports"]:
            _iri(iri)
        require(len(row["imports"]) == len(set(row["imports"])))
        for name in ("ontology_iri", "version_iri"):
            if row[name] is not None:
                _iri(row[name])
        for name in ("axioms", "unparsed", "guessed", "logical_axioms", "guessed_annotations", "file_names", "undeclared_annotations"):
            require(row[name] is None or count(row[name]))
        for field in ("unparsed", "guessed", "undeclared_annotations"):
            examples = row[field.removesuffix("_annotations") + "_examples"]
            require(type(examples) is list and len(examples) <= min(row[field] or 0, 20))
            for example in examples:
                require(type(example) is str and 0 < len(example) <= 512 and "file:" not in example.lower())
        require(len({row[f] is None for f in ("unparsed", "guessed", "guessed_annotations")}) == 1)
        require((row["guessed_annotations"] or 0) <= (row["guessed"] or 0))
        if row["axioms"] is None:
            require(reason is not None and row["logical_axioms"] is row["file_names"] is None)
        else:
            require(count(row["logical_axioms"]) and row["logical_axioms"] <= row["axioms"])
            require(count(row["file_names"]))
        if not reason:
            if any(row[k] != original[k] for k in ("ontology_iri", "version_iri", "imports")):
                reason = "reader-disagreement"
            elif row["unparsed"]:
                reason = "axiom-unparsed"
            elif row["guessed_annotations"] or row["undeclared_annotations"]:
                reason = "axiom-guessed"
    require(report["root_alone"] == (report["documents"][0]["axioms"] is not None))
    if report["with_imports"]:
        supplied = {doc["asked"] for doc in docs}
        require(all(target(name) in supplied for row in report["documents"] for name in row["imports"]))
        require(report["code"] in (None, "axiom-unparsed", "axiom-guessed"))
        counts = [row["axioms"] for row in report["documents"]]
        require(counts and all(count(v) for v in counts))
        require(max(counts) <= report["closure_axioms"] <= sum(counts))
        if report["code"] == "axiom-unparsed":
            require(any(r["unparsed"] for r in report["documents"]))
        if report["code"] == "axiom-guessed":
            require(any(r["guessed_annotations"] or r["undeclared_annotations"] for r in report["documents"]))
        require(report["root_alone"] and all(count(r["axioms"]) and count(r["undeclared_annotations"])
                                              for r in report["documents"]))
    else:
        require(report["code"] in ("axiom-scope", "axiom-parse", "axiom-external-xml"))
    if not reason:
        require(report["root_alone"] and report["with_imports"])
        if not any(row["axioms"] for row in report["documents"]):
            reason = "empty-ontology"
    return reason


def successful(value, identity):
    """Both readers read the full scope. Unparsed statements can still limit the result."""
    report = value.get("owl")
    return bool(value["outcome"] in ("complete", "incomplete") and value["ontology_iri"] == identity
                and value["fingerprint"] and report and report["root_alone"] and report["with_imports"]
                and len(report["documents"]) == len(value["documents"])
                and all(r["axioms"] is not None and all(r[k] == d[k] for k in
                        ("ontology_iri", "version_iri", "imports"))
                        for r, d in zip(report["documents"], value["documents"])))


def combine(headers, report):
    """Keep file claims apart from process faults and proposed identity decisions."""
    require(headers["outcome"] in ("header-only", "refused"))
    docs = [d for d in headers["documents"] if d["syntax"]]
    require(docs and headers["documents"][0]["syntax"])
    code = _compare(report, docs)
    result = dict(headers, readers=[HEADER, READER], owl=report, axioms_checked=True,
                  outcome="complete", document_indices=[
                      i for i, doc in enumerate(headers["documents"]) if doc["syntax"]])
    if headers["stop"] or code:
        read_some = any(d["axioms"] for d in report["documents"])
        root = report["documents"][0]
        imported = root["axioms"] is not None and len(docs) > 1 and (
            code in ("axiom-parse", "axiom-external-xml") or
            (code == "axiom-unparsed" and not root["unparsed"]) or
            (code == "axiom-guessed" and not (root["guessed_annotations"] or root["undeclared_annotations"])))
        result.update(outcome="incomplete" if read_some else "refused",
                      stop=headers["stop"] or explain(code, imported=imported))
    return result


def reader_limit(headers, code):
    require(code in ("axiom-time", "axiom-memory"))
    return dict(headers, readers=[HEADER, READER], outcome="refused", stop=explain(code),
                fingerprint=None, previous_stop=headers["stop"])


def fault():
    return reading([], stop=explain("catalog-error"), fault=True)


def _document_stop(last):
    require(type(last.get("stop")) is dict)
    code = last["stop"]["code"]
    if code in FETCH_STOPS:
        require("stage" in last and last["ontology_iri"] is None)
        stages = {
            "host-not-found": ("lookup",), "host-not-public": ("lookup",),
            "connect-failed": ("connect", "request"), "tls-failed": ("tls",),
            "redirect-limit": ("redirect",), "redirect-not-accepted": ("redirect",),
            "status-not-200": ("status",), "too-many-requests": ("status",),
            "too-large": ("body",), "body-cut": ("body",), "answer-not-read": ("request", "body"),
        }
        if "detail" in last:
            require(code in WORDS)
            field, options = WORDS[code]
            detail = last["detail"]
            require(type(detail) is dict and detail.keys() == {field} and detail[field] in options)
        if code in stages:
            require(last["stage"] in stages[code])
        if code == "status-not-200":
            require(last["status"] not in (None, 200, 429))
        if code == "too-many-requests":
            require(last["status"] == 429)
    elif code in HEADER_STOPS:
        require(last["status"] == 200 and last["ontology_iri"] is None and "stage" not in last)
    else:
        raise ValueError("Unsupported document stop")
    detail = last.get("detail")
    if code == "too-many-requests":
        detail = {"retry_after_seconds": last.get("retry_after_seconds")}
    reason = explain(code, imported=last["depth"] > 0, status=last["status"], detail=detail)
    require(reason == last["stop"])
    return reason


def validate(value, address, *, headers_allowed=False):
    """Check every derived field again before a result can enter the data branch."""
    require(isinstance(value, dict))
    docs = value["documents"]
    stamp = utc(value["checked_at"])
    if value["outcome"] == "error":
        result = fault()
    elif "previous_stop" in value:
        require(docs and docs[0]["syntax"] and address)
        headers = reading(docs, stop=value["previous_stop"], reader=HEADER)
        headers["checked_at"] = stamp
        validate(headers, address, headers_allowed=True)
        result = reader_limit(headers, value["stop"]["code"])
    elif not docs:
        code = value["stop"]["code"]
        require(code in ("address-not-accepted", "address-query", "open-limit", "retry-later", "scope-time", "scope-bytes"))
        result = reading([], stop=explain(code), reader=HEADER if value["readers"] else None)
    elif value["outcome"] == "header-only" or ("owl" in value and value["fingerprint"] is not None):
        require(address is not None)
        validate_documents(docs, target(address))
        result = reading(docs, reader=HEADER)
        if "owl" in value:
            result = combine(result, value["owl"])
        else:
            require(headers_allowed)
    else:
        require(address is not None)
        scope = validate_documents(docs, target(address), partial=True)
        reasons = [_document_stop(doc) for doc in docs if not doc["syntax"]]
        if scope == "complete":
            require(reasons)
            reason = reasons[0]
        else:
            code = value["stop"]["code"]
            require(code == "import-limit" if scope == "limit" else
                    code in ("address-not-accepted", "retry-later", "scope-bytes", "scope-time"))
            reason = explain(code, imported=True)
        result = reading(docs, stop=reason, reader=HEADER)
        if "owl" in value:
            result = combine(result, value["owl"])
    require(not docs or docs[-1]["finished"] <= stamp)
    result["checked_at"] = stamp
    require(packed(value) == packed(result))
    return result
