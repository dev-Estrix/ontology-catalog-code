"""API v1 projections of public listing records. No file or network access."""

from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

from .pages import NAME, NOTICE


# The input readings have already been checked for public display.
_READINGS = ("listed", "last_successful", "latest", "submitted", "alternate")
_SCOPE = {
    "metadata": "The name and identifiers describe the listed reading.",
    "inspected_at": "Time of the latest attempt, including a check that stopped.",
    "evidence": "The listed reading, last successful reading and latest attempt each carry their own evidence.",
    "counts": "Practice entries appear in the index and are excluded from collection counts.",
}


def _sourced(value, source="header", prop=None):
    if value is None:
        return None
    return {"value": value, "source": source, "property": prop, "alternatives": [], "disagreement": False}


def _name(row):
    name = row["name"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("A listing needs a name")
    header = row["listed"]
    prop = header.get("title_property")
    if prop and header.get("title") == name:
        return _sourced(name, "header", prop)
    if row.get("name_source") in ("dcterms:title", "dc:title", "rdfs:label"):
        return _sourced(name, "header", row["name_source"])
    return _sourced(name, "rule" if row.get("name_source") else "record")


def _imports(reading):
    by_address = {d["asked"].partition("#")[0]: d for d in reading.get("documents") or []}
    entries = []
    for iri in reading.get("imports") or []:
        doc = by_address.get(iri.partition("#")[0])
        item = {"iri": iri, "loaded": None, "status": None, "sha256": None, "received": None}
        if doc:
            item["status"] = doc.get("status")
            item["sha256"] = doc.get("sha256")
            loaded = (reading.get("owl") or {}).get("with_imports")
            if loaded is True and doc.get("sha256") and doc.get("syntax"):
                item["loaded"] = True
            item["received"] = {
                "status": item["status"], "sha256": item["sha256"], "size": doc.get("bytes"),
                "format": doc.get("syntax"), "final_url": doc.get("answered"),
                "fetched_at": doc.get("finished"), "loaded": item["loaded"],
            }
            if doc.get("syntax"):
                item["received"]["declares"] = {
                    "ontology_iri": doc.get("ontology_iri"), "version_iri": doc.get("version_iri"),
                }
        entries.append(item)
    return entries


def _statistics(reading):
    owl = reading.get("owl") or {}
    reports = owl.get("documents") or []
    main = reports[0] if reports else {}
    counts = {name: main[name] for name in ("axioms", "logical_axioms") if main.get(name) is not None}
    closure = owl.get("closure_axioms")
    return {
        "file": counts or None,
        "closure": {"axioms": closure} if closure is not None and owl.get("with_imports") else None,
    }


def _primary(row):
    source = None
    docs = row["listed"].get("documents") or []
    if docs:
        doc = docs[0]
        status = doc.get("status")
        kept = isinstance(status, int) and 200 <= status < 300 and doc.get("sha256")
        source = {
            "size": doc.get("bytes"), "sha256": doc.get("sha256"),
            "format": doc.get("syntax"), "fetched_at": doc.get("started"),
            "git_blob": None, "outcome": "yes" if kept else "no",
        }
    return {
        "role": "primary", "url": row["listed_address"], "paths": [],
        "format": _sourced(row["listed"].get("syntax"), "pipeline"),
        "source": source, "copy": None,
    }


def listing(row):
    """Describe the listed version. A later check alone cannot change the listing."""
    key = row["key"]
    if not isinstance(key, str) or not re.fullmatch(r"oc-[a-z0-9]{8}", key):
        raise ValueError("Invalid listing key")
    if not row.get("listed") or row.get("duplicate_of") is not None:
        raise ValueError("Expected a listing")
    if type(row["practice"]) is not bool or row.get("status", "listed") not in ("listed", "withdrawn"):
        raise ValueError("Invalid listing status")
    listed = row["listed"]
    latest = row.get("latest") or {}
    ontology = _sourced(listed.get("ontology_iri"))
    version = _sourced(listed.get("version_iri"))
    result = {
        "id": key, "key": key, "former_ids": row.get("former_ids", []),
        "name": _name(row), "name_source": row.get("name_source"),
        "ontology_iri": ontology, "version_iri": version, "version": {"iri": version},
        "added": {"date": row["day_added"], "by": None, "source": "act"},
        "listed_at": row.get("listed_at"),
        "status": row.get("status", "listed"), "number": row["number"],
        "withdrawn_reason": row.get("withdrawn_reason"),
        "address": row["address"], "listed_address": row["listed_address"],
        "practice": row["practice"], "notice": NOTICE, "non_endorsement": NOTICE,
        "inspected_at": latest.get("checked_at"), "change": row.get("change"),
        "distributions": [_primary(row)], "imports": _imports(listed),
        "statistics": _statistics(listed), "reading_scope": "listed",
        "not_stated": ["ontology_iri"] if ontology is None and listed.get("syntax") else [],
    }
    if row.get("simulated"):
        result["simulated"] = True
        result["simulation_notice"] = "This invented example uses a simulated axiom report."
    for field in (*_READINGS, "history"):
        if field in row:
            result[field] = row[field]
    return deepcopy(result)


def _summary(item, base):
    encoded = (json.dumps(item, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    key = item["id"]
    absent = {}
    for field in ("ontology_iri", "version_iri"):
        if item[field] is None:
            absent[field] = "not_stated" if item["listed"].get("syntax") else "not_read"
    syntax = item["listed"].get("syntax")
    primary = item["distributions"][0]
    source = primary["source"]
    if source is not None:
        doc = item["listed"]["documents"][0]
        source = dict(source, accept=doc.get("accept"), fetched_at=doc.get("finished"))
    return {
        "id": key, "name": item["name"]["value"],
        "ontology_iri": (item["ontology_iri"] or {}).get("value"),
        "version_iri": (item["version_iri"] or {}).get("value"),
        "absent": absent, "formats": [syntax] if syntax else [],
        "primary_distribution": {"url": primary["url"], "source": source, "copy": None},
        "status": item["status"], "added": item["added"]["date"],
        "withdrawn_reason": item["withdrawn_reason"],
        "inspected_at": item["inspected_at"], "practice": item["practice"],
        "url": f"{base}ontologies/{key}/", "entry_url": f"{base}api/v1/ontologies/{key}.json",
        "entry_size": len(encoded), "entry_sha256": sha256(encoded).hexdigest(),
    }


def index(rows, run, base_url):
    """Summarize the documents in site order. Count only non-practice entries."""
    base = (base_url or "").rstrip("/") + "/"
    parsed = urlsplit(base)
    if (parsed.query or parsed.fragment or parsed.username is not None or
            not (base.startswith("/") and not base.startswith("//") or
                 parsed.scheme in ("http", "https") and parsed.hostname)):
        raise ValueError("Invalid catalog base URL")
    ontologies = [_summary(listing(row), base) for row in rows]
    if len({entry["id"] for entry in ontologies}) != len(ontologies):
        raise ValueError("Duplicate listing key")
    actual = [entry for entry in ontologies if not entry["practice"]]
    statuses = Counter(entry["status"] for entry in actual)
    actual = [entry for entry in actual if entry["status"] == "listed"]
    formats = Counter(fmt for entry in actual for fmt in (entry["formats"] or ["not-stated"]))
    return {
        "schema_version": "1.0",
        "catalog": {"name": NAME, "base_url": base, "api_base": base + "api/v1/"},
        "name": NAME, "notice": NOTICE, "non_endorsement": NOTICE, "count": len(actual),
        "counts": {
            "ontologies": len(actual), "distributions": len(actual),
            "by_listing_status": {"listed": statuses["listed"], "withdrawn": statuses["withdrawn"]},
            "by_serialization": dict(formats),
        },
        "practice_count": sum(entry["practice"] for entry in ontologies),
        "simulated": any(row.get("simulated") for row in rows),
        "run": deepcopy(run), "ontologies": ontologies, "scope": dict(_SCOPE),
    }


def about():
    """Identify omissions explicitly so a client can distinguish gaps from zeroes."""
    return {
        "name": NAME, "notice": NOTICE, "non_endorsement": NOTICE, "principle": "The catalog ties each claim to the files it read.",
        "scope": dict(_SCOPE),
        "limits": [
            "The API provides a subset of the version 1 fields.",
            "When a submission has no listing, key and listed are null. See latest for the result of the check.",
            "Before listing, listed_address is a candidate address. Even a complete check leaves last_successful "
            "null until a curator lists the submission.",
            "If retry_submitted is present, it holds the new reading at the entered address. "
            "The check at the previously chosen ontology IRI stopped. See latest for that stop. "
            "The earlier pair stays in submitted and alternate and cannot authorize listing.",
            "A server pause at the ontology IRI or after a redirect does not count as a failed request. "
            "When present, pending_iri_stop_at dates an earlier failed check at the ontology IRI.",
            "If previous_iri_stop_at is present, it dates the earlier of the two unsuccessful checks at the "
            "ontology IRI that led to a change of candidate address. The later check, recorded in alternate, "
            "changed the candidate address to the entered address. Listing still requires a curator’s decision.",
            "The change field also reads unchanged when the listed reading is the only one. "
            "In that case there is no later reading to compare with it.",
            "When present, first_checked_at gives the time of the first recorded submission check.",
            "In an unlisted submission, recorded_at is the time at which the catalog recorded the latest check. In a "
            "history event, it is the time at which that check was recorded. It can be hours after checked_at. "
            "Older records lack it.",
            "Each full reading records the files it checked in documents. For an import, look there for its own "
            "version_iri and sha256.",
            "If local_names is present on a document, the file has a reference that looks like a path on one computer. "
            "The catalog keeps the counts of its axiom reading and leaves out the examples.",
            "In a history event, imports lists the recorded imports. An empty list means that no import request was "
            "recorded. After a catalog error, requests may have been made without a record.",
            "An event may give imports_as_in in place of imports. It is the ordinal of an earlier event in the same "
            "history, whose imports list applies to this event too. An event with neither field cannot establish "
            "which imports were checked. It is an older event, or its list was too long to keep.",
            "For each import, asked records the address and query_omitted flags a removed query. "
            "A null sha256 means the catalog did not confirm that the whole file arrived. "
            "If header_read is false, the version is unknown. If true, a null version_iri means the reader "
            "recorded no version IRI. It may have skipped a header that declares one.",
            "In history, reason gives the current explanation of the stop code. The records do not store it. "
            "The digest event_sha256 covers all stored fields except itself.",
            "In a reading, stop keeps the explanation recorded at the time of the check. An earlier reading with "
            "code axiom-guessed or axiom-unparsed can also contain a disagreement between the readers. "
            "Use document_indices to match each entry in owl.documents to its file in documents, counting from zero. "
            "If document_indices is absent, the entries follow the file order. For files with an axiom count, "
            "compare the ontology_iri, version_iri and imports that each reader reported for that file. "
            "If the names differ, check other_headers. The readers may have chosen different headers in one file.",
            "A listing gives each of its readings as recorded, also one that no curator has reviewed yet. In history, "
            "reading_sha256 is the SHA-256 of that reading as JSON in UTF-8, with sorted keys, no spaces between "
            "its parts, and letters beyond ASCII written as they are.",
            "Until a submission is listed, its readings leave out titles and the axiom reader’s examples.",
            "The listed reading supplies formats, distributions, imports and available axiom counts as read.",
            "An absent count gives no evidence that the count is zero.",
            "An absent import load result gives no evidence that the import loaded.",
            "The catalog never edits an ontology. It records requests, responses, dates and digests.",
            "Complete means both readers read the full scope without a reported gap.",
            "Incomplete means some axioms were read but a gap remains. Refused means no axioms were read.",
            "As read limits a claim to the stated files, readers and caveats.",
            "A file check cannot establish logical consistency.",
        ],
        "not_yet_provided": {
            "features": ["comparison", "family information", "statistics beyond basic axiom counts",
                         "term search", "classification", "reasoning"],
            "index": [
                "build_id", "build_receipt", "manifest", "receipts", "built_at", "built_from",
                "tool_versions", "data_license", "attribution", "distribution_fetch",
                "term_search", "term_lookup", "term_search_sha256", "term_lookup_sha256", "glossary",
            ],
            "catalog": ["preview", "repository_url", "contact"],
            "counts": ["publishers", "domains", "by_level", "by_kind", "by_domain", "by_family",
                       "by_license", "by_stated_license", "by_check_outcome"],
            "summary": [
                "acronym", "alt_names", "description", "search_text", "domains", "publisher", "publisher_name",
                "license", "license_spdx", "license_source", "licenses", "level", "kind", "family",
                "maintenance_status", "curation", "indicators", "indicator_items", "reasoning_without_caveats",
                "status_editorial", "history_sha256", "primary_distribution.https_twin",
                "primary_distribution.statistics_bytes",
            ],
            "entry": [
                "acronym", "alt_names", "description", "version.info", "version.released", "homepage",
                "repository", "issue_tracker", "level", "kind", "domains", "publisher", "publisher_ror",
                "creators", "contributors", "license", "licenses", "maintenance_status", "family", "generated_by",
                "derived_from", "alignment", "cross_refs", "citation", "status_editorial", "statistics_distribution",
                "checks", "indicators", "namespaces", "label_languages", "alignment_signals", "terms_read",
                "alignment_reason", "extracted_header", "header_error", "import_closure", "imported_by",
                "imported_by_closure", "byte_streams", "receipt", "record_sha256_inspected", "tools",
                "not_read", "withheld", "sources_summary", "curation", "imports.link", "imports.catalog_id",
                "domains_source", "ontology_nodes", "stated_on_unread_nodes", "views", "requested_without_bytes",
                "set_aside", "choices_unmatched", "unsourced", "stale_sources", "out_of_date",
            ],
            "distribution": [
                "profile", "size", "sha256", "fetch", "https_twin", "repository_copy",
                "same_bytes_as_source", "describes_statistics", "statistics_bytes", "url_source",
                "url_seeded", "role_source", "role_seeded",
            ],
        },
    }
