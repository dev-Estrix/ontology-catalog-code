"""Rebuild the public reading from a closed set of facts. No parser or network here."""

from datetime import datetime
import hashlib
import json
import re

from . import keys
from .reading import MAX_TOTAL, MAX_BYTES, header_settings, reading, target
from .checks import _name, validate_documents
from .disclosure import counted
from .stops import ONLY_TOGETHER, STEP_FAULTS, TOGETHER_REMEDY, explain
from .fetch import WORDS, RULES

READER_SHA256 = "16a73c074f3df359a7338a84b4e0788785fe06117f931bb9796e9619ea776105"
# Stored readings are loaded under this limit too. It may rise and never fall.
MAX_RESULT = 1024 * 1024
# The catalog writes the plan itself. It names every host that still waits and can outgrow one result.
MAX_PLAN = 64 * MAX_RESULT
# 'reader_version' counts what ReadAxioms.java says of a file, as reading.HEADER_READER does for the header reader.
READER = {
    "name": "OWL API", "reader_version": 2, "distribution": "ROBOT", "release": "1.9.10",
    "sha256": READER_SHA256, "network": "disabled", "imports": "supplied files only",
    "base": "final response address", "timeout_seconds": 90,
}
HEADER = header_settings("7.6.0")
XML_STOPS = {"axiom-external-xml", "axiom-xml-limit"}
HEADER_STOPS = {
    "header-limit", "header-depth", "header-reader-stop", "scope-time",
    "identity-query", "import-query", "xml-entity-limit", "header-time", "header-memory", "web-page", "empty-body", "xml-doctype", "unsupported-syntax", "parse-failed",
    "encoding-conflict", "encoding-not-read", "xml-declaration",
    "unnamed-ontology", "missing-header", "multiple-headers", "invalid-version", "remote-context",
    "invalid-import", "invalid-iri", "local-reference",
}
FETCH_STOPS = {
    "retry-later", "address-not-accepted",
    "host-not-found", "host-not-public", "connect-failed", "tls-failed", "timed-out",
    "redirect-limit", "redirect-not-accepted", "status-not-200", "too-many-requests",
    "too-large", "body-cut", "answer-not-read",
}
# What arrived at these stops is no ontology file in any syntax.
NO_FILE = {"web-page", "empty-body"}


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


def _missing_annotation_type(row, doc):
    # OWL/XML states the property type explicitly, even without a Declaration.
    return doc["syntax"] != "OWL/XML" and (row["guessed_annotations"] or row["undeclared_annotations"])


def headers_disagree(row, doc):
    """A file can declare several ontologies. OWL API takes the first of them that no other one names.

    The header reader has another rule for its choice. Both read the same statements, so another choice is no disagreement.
    The axiom reader reports the imports of every header, and the catalog asks only for those of the chosen one.
    """
    another = doc.get("ontology_iri") and row.get("ontology_iri") in (doc.get("other_headers") or ())
    fields = ("imports",) if another else ("ontology_iri", "version_iri", "imports")
    return row.get("axioms") is not None and any(row.get(k) != doc.get(k) for k in fields)


def _compare(report, docs):
    """Return a fixed explanation when the structural reader cannot support a full claim."""
    fields = {"code", "owlapi_version", "documents", "root_alone", "with_imports", "closure_axioms"}
    xml_stop = report.get("xml_stop_index")
    if report.get("code") in XML_STOPS:
        fields.add("xml_stop_index")
        require(count(xml_stop) and xml_stop < len(docs) and docs[xml_stop]["syntax"] in ("RDF/XML", "OWL/XML"))
    if "examples_left_out" in report:
        fields.add("examples_left_out")
        require(report["examples_left_out"] is True and without_examples(report) == report)
    require(set(report) == fields)
    require(report["owlapi_version"] == "4.5.29")
    require(type(report["root_alone"]) is bool and type(report["with_imports"]) is bool)
    require(count(report["closure_axioms"]) if report["with_imports"] else report["closure_axioms"] is None)
    require(type(report["documents"]) is list and len(report["documents"]) == len(docs))
    reason = report["code"]
    require(reason in {None, "axiom-parse", "axiom-unparsed", "axiom-guessed", "axiom-scope", "axiom-cycle", "axiom-depth", *XML_STOPS})
    for i, (row, original) in enumerate(zip(report["documents"], docs, strict=True)):
        require(set(row) == {"ontology_iri", "version_iri", "imports", "axioms", "unparsed", "guessed",
                             "logical_axioms", "guessed_annotations", "unparsed_examples", "guessed_examples",
                             "file_names", "undeclared_annotations", "undeclared_examples"})
        require(isinstance(row["imports"], list))
        for iri in row["imports"]:
            _name(iri)
        require(len(row["imports"]) == len(set(row["imports"])))
        for name in ("ontology_iri", "version_iri"):
            if row[name] is not None:
                _name(row[name])
        for name in ("axioms", "unparsed", "guessed", "logical_axioms", "guessed_annotations", "file_names", "undeclared_annotations"):
            require(row[name] is None or count(row[name]))
        for field in ("unparsed", "guessed", "undeclared_annotations"):
            examples = row[field.removesuffix("_annotations") + "_examples"]
            require(type(examples) is list and len(examples) <= min(row[field] or 0, 20))
            for example in examples:
                require(type(example) is str and 0 < len(example) <= 512 and "file:" not in example.lower())
        require(len({row[f] is None for f in ("unparsed", "guessed", "guessed_annotations")}) == 1)
        require((row["guessed_annotations"] or 0) <= (row["guessed"] or 0))
        if xml_stop is not None and i >= xml_stop:
            require(row["axioms"] is None)
        if row["axioms"] is None:
            require(reason is not None and row["logical_axioms"] is row["file_names"] is None)
        else:
            require(count(row["logical_axioms"]) and row["logical_axioms"] <= row["axioms"])
            require(count(row["file_names"]))
            if original["syntax"] != "OWL/XML":
                require(count(row["unparsed"]) and count(row["guessed"]) and count(row["guessed_annotations"]))
        # A limitation in one file must not hide a disagreement in another.
        # Keep the axiom reader's own code in the report.
        if reason in (None, "axiom-scope", "axiom-guessed", "axiom-unparsed") and headers_disagree(row, original):
            reason = "reader-disagreement"
        elif not reason:
            if row["unparsed"]:
                reason = "axiom-unparsed"
            elif _missing_annotation_type(row, original):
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
            require(any(_missing_annotation_type(row, doc) for row, doc in zip(report["documents"], docs)))
        require(report["root_alone"] and all(count(r["axioms"]) and count(r["undeclared_annotations"])
                                              for r in report["documents"]))
    else:
        require(report["code"] in ("axiom-scope", "axiom-parse", "axiom-cycle", "axiom-depth", *XML_STOPS))
    if not reason:
        require(report["root_alone"] and report["with_imports"])
        if not any(row["axioms"] for row in report["documents"]):
            reason = "empty-ontology"
    return reason


def same_ontology(one, other):
    """Whether two files name one ontology. A publisher who moves from http to https still names the same one."""
    return keys.normalized(one) == keys.normalized(other)


def has_file(value):
    """The main file arrived whole. Nothing that a check finds in it decides whether it can be listed."""
    main = (value["documents"] or [{}])[0]
    return bool(main.get("sha256")) and (main.get("stop") or {}).get("code") not in NO_FILE


def successful(value, identity):
    """Both readers read the full scope, so the reading can be compared. Unparsed statements can still limit the result.

    A reading that was recorded as a disagreement stays one, even if the present rule would see none in it.
    """
    report = value.get("owl")
    return bool(value["outcome"] in ("complete", "incomplete") and same_ontology(value["ontology_iri"], identity)
                and (value.get("stop") or {}).get("code") != "reader-disagreement"
                and value["fingerprint"] and report and report["root_alone"] and report["with_imports"]
                and len(report["documents"]) == len(value["documents"])
                and all(r["axioms"] is not None and not headers_disagree(r, d)
                        for r, d in zip(report["documents"], value["documents"])))


_EXAMPLES = ("guessed_examples", "unparsed_examples", "undeclared_examples")


def has_examples(report):
    return any(row[key] for row in report["documents"] for key in _EXAMPLES)


def without_examples(report):
    """The report where it is too large for a record. Its counts say what was found, and its examples only show it."""
    return dict(report, examples_left_out=True,
                documents=[row | {key: [] for key in _EXAMPLES} for row in report["documents"]])


def combine(headers, report):
    """Keep file claims apart from process faults and proposed identity decisions."""
    require(headers["outcome"] in ("header-only", "refused"))
    docs = [d for d in headers["documents"] if d["syntax"]]
    require(docs and headers["documents"][0]["syntax"])
    code = _compare(report, docs)
    # A path resolved against the web address can look like any other name.
    # Keep the counts. Copy each affected row so validation can detect restored examples.
    report = dict(report, documents=[
        dict(row, guessed_examples=[], unparsed_examples=[], undeclared_examples=[])
        if doc.get("local_names") else row
        for doc, row in zip(docs, report["documents"], strict=True)
    ])
    result = dict(headers, readers=[HEADER, READER], owl=report, axioms_checked=True,
                  outcome="complete", document_indices=[
                      i for i, doc in enumerate(headers["documents"]) if doc["syntax"]])
    if headers["stop"] or code:
        read_some = any(d["axioms"] for d in report["documents"])
        result.update(outcome="incomplete" if read_some else "refused",
                      stop=headers["stop"] or _reader_stop(code, report, docs))
    return result


def disagreement_where(indices, *, all_read):
    """Locate a disagreement, including when explaining a reading saved under an earlier stop code."""
    imports = sum(i != 0 for i in indices)
    files = ["the submitted file"] if 0 in indices else []
    if imports:
        files.append("an imported file" if imports == 1 else f"{imports} imported files")
    subject = " and ".join(files)
    if all_read:
        return f"The check read every file and found this in {subject}."
    return f"The check stopped while examining {subject}."


def _reader_stop(code, report, docs):
    if code in XML_STOPS:
        return explain(code, imported=bool(report["xml_stop_index"]))
    where = []
    for i, (row, doc) in enumerate(zip(report["documents"], docs)):
        if ((code == "axiom-unparsed" and row["unparsed"])
                or (code == "axiom-guessed" and _missing_annotation_type(row, doc))
                or (code == "reader-disagreement" and headers_disagree(row, doc))
                or (code in ("axiom-parse", "axiom-depth") and row["axioms"] is None)):
            where.append(i)
            if code == "axiom-depth":
                break
    stop = explain(code, imported=bool(where and where[0]))
    combined = len(docs) > 1 and (not where or (0 in where and len(where) > 1))
    all_read = len(report["documents"]) == len(docs) and all(r["axioms"] is not None for r in report["documents"])
    if code == "reader-disagreement":
        stop["where"] = disagreement_where(where, all_read=all_read)
    elif code in ("axiom-unparsed", "axiom-guessed", "empty-ontology") and all_read:
        subject = "an imported file" if where and where[0] else "the submitted file"
        if combined:
            subject = "the submitted file and its imports"
        stop["where"] = f"The check read every file and found this in {subject}."
    elif combined:
        stop["where"] = "The check stopped while examining the submitted file and its imports."
        if code == "axiom-parse" and all_read:
            stop["cause"] = ONLY_TOGETHER
            stop["remedy"] = TOGETHER_REMEDY
    return stop


def reader_limit(headers, code):
    """How earlier readings recorded a limit of the axiom reader. It covered a stop that the header reader had found."""
    require(code in ("axiom-time", "axiom-memory"))
    reason = explain(code)
    if len(headers["documents"]) > 1:
        reason["where"] = "The axiom reader stopped while checking the submitted file and its imports."
    return dict(headers, readers=[HEADER, READER], outcome="refused", stop=reason,
                fingerprint=None, previous_stop=headers["stop"])


def step_lost(reading):
    """The axiom step failed by the catalog's own fault, or for a cause that nobody has established."""
    return reading.get("axiom_stop", {}).get("code") == "axiom-reader-stop"


def step_failed(headers, code, fault=None):
    """The reading holds no report of the axiom step. What the header reader found does not depend on it, and its own
    stop stays."""
    require(code in ("axiom-time", "axiom-memory", "axiom-reader-stop"))
    require(fault is None or code == "axiom-reader-stop" and fault in STEP_FAULTS)
    reason = explain(code, detail={"fault": fault})
    if code != "axiom-reader-stop":
        # Only the files with a header that could be read were given to it.
        imported = sum(bool(doc["syntax"]) for doc in headers["documents"][1:])
        files = f" and {imported} imported file{'s' if imported > 1 else ''}" if imported else ""
        reason["where"] = f"The axiom reader stopped while checking the main file{files}."
    # A reader that never started has read nothing, under none of its settings.
    readers = [HEADER] if fault in ("not-isolated", "not-started", "copy-lost") else [HEADER, READER]
    return dict(headers, readers=readers, outcome="refused", stop=headers["stop"] or reason, fingerprint=None,
                previous_stop=headers["stop"], axiom_stop=reason, **({"axiom_fault": fault} if fault else {}))


def fault():
    return reading([], stop=explain("catalog-error"), fault=True)


def _document_stop(last, total_limit=False):
    require(type(last.get("stop")) is dict)
    code = last["stop"]["code"]
    if code in FETCH_STOPS:
        require("stage" in last and last["ontology_iri"] is None)
        stages = {
            "retry-later": ("lookup",), "address-not-accepted": ("address",),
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
    elif code in HEADER_STOPS:
        detail = {key: last[key] for key in ("encoding", "xml_declaration", "html_tags") if key in last}
    reason = explain(code, imported=last["depth"] > 0, status=last["status"], detail=detail,
                     redirected=bool(last["hops"] and not last["answered"]), total_limit=total_limit)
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
        headers = counted(reading(docs, stop=value["previous_stop"], reader=HEADER))
        headers["checked_at"] = stamp
        validate(headers, address, headers_allowed=True)
        if "axiom_stop" in value:
            result = step_failed(headers, value["axiom_stop"]["code"], value.get("axiom_fault"))
        else:
            result = reader_limit(headers, value["stop"]["code"])
    elif not docs:
        code = value["stop"]["code"]
        require(code in ("address-not-accepted", "address-query", "open-limit", "retry-later", "run-limit",
                         "scope-time", "scope-bytes"))
        rule = value.get("address_rule")
        result = reading([], stop=explain(code, detail={"rule": rule}), reader=HEADER if value["readers"] else None)
        if rule:
            require(code == "address-not-accepted" and rule in RULES)
            result["address_rule"] = rule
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
        reasons, remaining = [], MAX_TOTAL
        for doc in docs:
            if not doc["syntax"]:
                reasons.append(_document_stop(doc, remaining < MAX_BYTES))
            remaining -= doc["bytes"] or 0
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
    require(packed(value) == packed(counted(result)))
    return result
