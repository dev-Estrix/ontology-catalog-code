"""API v1 projections of public listing records. No file or network access."""

from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

from .evidence import headers_disagree
from .groups import host
from .pages import CC0_NAME, CC0_URL, NAME, NOTICE, header_identifiers_read


# The input readings have already been checked for public display.
_READINGS = ("listed", "last_successful", "latest", "submitted", "alternate")
_SCOPE = {
    "metadata": "The name and identifiers describe the listed reading. The identifiers come from the header reader.",
    "inspected_at": "Time of the latest attempt, including a check that stopped.",
    "compared_at": "Time of the check behind change. It can differ from the time of the latest attempt.",
    "status": "Listing status records the curator’s decision. A curator can list a file in any format "
              "once the catalog receives it, whatever the check found. A web page, an empty response or "
              "an interrupted transfer does not count as a received file.",
    "identity_notice": "When present, explains why the latest ontology IRI cannot replace the listed identifier.",
    "evidence": "The index gives listed_outcome and latest_outcome with their stop codes. "
                "See the entry for each reading and the explanation of each stop.",
    "history_imports": "In newer events, each import also gives the ontology_iri that its file stated, the HTTP status, "
                       "and the code of its stop, if any. Older events lack these fields.",
    "places": "In versions[].places, how tells where the catalog found this file. "
              "For a submission check, submission means the main file and submitted-import means an imported file. "
              "The submissions array holds the submission numbers as integers. "
              "For a listing check, listing means the main file and import means an imported file. "
              "The listings array holds the listing keys as strings. The other array is empty. "
              "An import can be direct or indirect. The numbers or keys identify the submission or listing the catalog checked.",
    "counts": "Practice entries appear in the index and are excluded from collection counts.",
}


def _sourced(value, source="header", prop=None):
    if value is None:
        return None
    return {"value": value, "source": source, "property": prop, "alternatives": [], "disagreement": False}


def _identifiers(reading):
    fields = ("ontology_iri", "version_iri")
    values = {field: _sourced(reading.get(field)) for field in fields}
    others = reading.get("other_headers") or []
    missing = [field for field in fields if values[field] is None]
    read = header_identifiers_read(reading)
    values["not_stated"] = missing if read else []
    values["not_read"] = [] if read else missing
    reports = (reading.get("owl") or {}).get("documents") or []
    if not reports or not headers_disagree(reports[0], reading):
        return values
    report = reports[0]
    # When the readers chose different headers, only their imports were compared.
    if reading.get("ontology_iri") and report.get("ontology_iri") in others:
        return values
    for field in fields:
        if values[field] and field in report:
            values[field]["disagreement"] = report[field] != reading[field]
    return values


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


def _imports(reading, import_keys=None):
    from .groups import load_result
    from .keys import normalized

    by_address = {d["asked"].partition("#")[0]: d for d in reading.get("documents") or []}
    entries = []
    for iri in reading.get("imports") or []:
        doc = by_address.get(iri.partition("#")[0])
        item = {"iri": iri, "loaded": load_result(reading, doc), "status": None, "sha256": None, "received": None}
        if doc:
            item["status"] = doc.get("status")
            item["sha256"] = doc.get("sha256")
            item["received"] = {
                "status": item["status"], "sha256": item["sha256"], "size": doc.get("bytes"),
                "format": doc.get("syntax"), "final_url": doc.get("answered"),
                "fetched_at": doc.get("finished"), "loaded": item["loaded"],
            }
            if doc.get("syntax"):
                item["received"]["declares"] = {
                    "ontology_iri": doc.get("ontology_iri"), "version_iri": doc.get("version_iri"),
                }
                if import_keys and doc is not reading["documents"][0] and doc.get("ontology_iri"):
                    if key := import_keys.get(normalized(doc["ontology_iri"])):
                        item["catalog_id"] = key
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


def public_readings(row):
    """Clarify old locations on a copy. Keep the data behind history digests unchanged."""
    from .evidence import public_reading
    from .pages import _set_stop, limitations

    result = dict(row)
    for field in (*_READINGS, "retry_submitted"):
        if reading := row.get(field):
            # With no request recorded, use the address chosen for that check.
            checked = row.get("address")
            if field == "alternate":
                checked = (row.get("submitted") or {}).get("ontology_iri")
            elif field in ("listed", "last_successful") or (
                    field == "latest" and (row.get("key") or row.get("retry_submitted"))):
                checked = row.get("listed_address")
            group = _set_stop(reading, (reading.get("stop") or {}).get("code"))
            public = public_reading(reading, row.get("address"), checked,
                                    group_where=group[1]["where"] if group else None)
            public["limitations"] = limitations(reading, row)
            result[field] = public
    return result


def listing(row):
    """Describe the listed version. A later check alone cannot change the listing."""
    key = row["key"]
    if not isinstance(key, str) or not re.fullmatch(r"oc-[a-z0-9]{8}", key):
        raise ValueError("Invalid listing key")
    if not row.get("listed") or row.get("duplicate_of") is not None:
        raise ValueError("Expected a listing")
    if not row.get("change") or not row.get("compared_at"):
        raise ValueError("A listing needs a comparison result and the time of its check")
    if type(row["practice"]) is not bool or row.get("status", "listed") not in ("listed", "withdrawn"):
        raise ValueError("Invalid listing status")
    listed = row["listed"]
    latest = row.get("latest") or {}
    identifiers = _identifiers(listed)
    result = {
        "id": key, "key": key, "former_ids": row.get("former_ids", []),
        "name": _name(row), "name_source": row.get("name_source"),
        **identifiers, "version": {"iri": identifiers["version_iri"]},
        "added": {"date": row["day_added"], "by": None, "source": "act"},
        "listed_at": row.get("listed_at"),
        "status": row.get("status", "listed"), "number": row["number"],
        "withdrawn_reason": row.get("withdrawn_reason"),
        "address": row["address"], "listed_address": row["listed_address"],
        "practice": row["practice"], "notice": NOTICE, "non_endorsement": NOTICE,
        "inspected_at": latest.get("checked_at"), "change": row["change"], "compared_at": row["compared_at"],
        "distributions": [_primary(row)], "imports": _imports(listed, row.get("import_keys")),
        "statistics": _statistics(listed), "reading_scope": "listed",
    }
    if hostname := host(listed.get("ontology_iri")):
        result["ontology_iri_host"] = hostname
    if graph := row.get("connections"):
        for field in ("import_closure", "imported_by", "imported_by_closure"):
            result[field] = graph[field]
    if row.get("simulated"):
        result["simulated"] = True
        result["simulation_notice"] = "This invented example uses a simulated axiom report."
    for field in (*_READINGS, "history", "identity_notice", "moves", "versions", "ontology_iri_check",
                  "unreviewed_submissions"):
        if field in row:
            result[field] = row[field]
    # Only the API splits the references. The book and the page still use the original places.
    result = deepcopy(result)
    for version in result.get("versions") or ():
        for place in version["places"]:
            sources = place.pop("by")
            submitted = place["how"] in ("submission", "submitted-import")
            place["submissions"] = sources if submitted else []
            place["listings"] = [] if submitted else sources
    return public_readings(result)


def _summary(item, base):
    encoded = (json.dumps(item, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    key = item["id"]
    absent = {field: reason for reason in ("not_stated", "not_read") for field in item[reason]}
    listed, latest = item["listed"], item.get("latest") or {}
    syntax = listed.get("syntax")
    primary = item["distributions"][0]
    source = primary["source"]
    if source is not None:
        doc = item["listed"]["documents"][0]
        source = dict(source, accept=doc.get("accept"), fetched_at=doc.get("finished"))
    return {
        "id": key, "name": item["name"]["value"],
        **({"ontology_iri_host": item["ontology_iri_host"]} if "ontology_iri_host" in item else {}),
        **({"import_closure_count": len(item["import_closure"]),
            "imported_by_count": len(item["imported_by"]),
            "imported_by_closure_count": len(item["imported_by_closure"])}
           if "import_closure" in item else {}),
        "ontology_iri": (item["ontology_iri"] or {}).get("value"),
        "version_iri": (item["version_iri"] or {}).get("value"),
        "absent": absent, "formats": [syntax] if syntax else [],
        "primary_distribution": {"url": primary["url"], "source": source, "copy": None},
        "status": item["status"], "added": item["added"]["date"],
        "change": item["change"], "compared_at": item["compared_at"],
        "listed_outcome": listed["outcome"], "listed_stop_code": (listed.get("stop") or {}).get("code"),
        "latest_outcome": latest.get("outcome"), "latest_stop_code": (latest.get("stop") or {}).get("code"),
        **({"identity_notice": item["identity_notice"]} if item.get("identity_notice") else {}),
        "withdrawn_reason": item["withdrawn_reason"],
        "inspected_at": item["inspected_at"], "practice": item["practice"],
        "url": f"{base}ontologies/{key}/", "entry_url": f"{base}api/v1/ontologies/{key}.json",
        "entry_size": len(encoded), "entry_sha256": sha256(encoded).hexdigest(),
    }


def index(rows, run, base_url, *, daily_check=None):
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
    formats = Counter(fmt for entry in actual for fmt in (entry["formats"] or ["not-read"]))
    return {
        "schema_version": "1.0",
        "catalog": {"name": NAME, "base_url": base, "api_base": base + "api/v1/"},
        "data_license": f"{CC0_NAME} (CC0-1.0) {CC0_URL}",
        "name": NAME, "notice": NOTICE, "non_endorsement": NOTICE, "count": len(actual),
        "counts": {
            "ontologies": len(actual), "distributions": len(actual),
            "by_listing_status": {"listed": statuses["listed"], "withdrawn": statuses["withdrawn"]},
            "by_serialization": dict(formats),
            "by_ontology_iri_host": dict(Counter(
                entry["ontology_iri_host"] for entry in actual if "ontology_iri_host" in entry
            )),
        },
        "practice_count": sum(entry["practice"] for entry in ontologies),
        "simulated": any(row.get("simulated") for row in rows),
        "run": deepcopy(run), "daily_check": deepcopy(daily_check),
        "ontologies": ontologies, "scope": dict(_SCOPE),
    }


def about():
    """Identify omissions explicitly so a client can distinguish gaps from zeroes."""
    return {
        "name": NAME, "notice": NOTICE, "non_endorsement": NOTICE, "principle": "The catalog ties each claim to the files it read.",
        "scope": dict(_SCOPE),
        "limits": [
            "The API provides a subset of the version 1 fields.",
            "When a submission has no listing, key and listed are null. See latest for the result of the check.",
            "In a submission, duplicate_of names the submission number of an existing listing. It does not "
            "by itself mean the listing moved. When the curator used this submission to move that listing, "
            "move.key identifies the listing and the other fields of move repeat the matching entry in its "
            "moves history. After withdrawal, duplicate_of is null and move is absent. The withdrawn listing "
            "keeps its moves.",
            "Before listing, listed_address is a candidate address for the label ‘listed’. "
            "Even a complete check leaves last_successful "
            "null until a curator lists the submission.",
            "If retry_submitted is present, it holds the new reading at the entered address. "
            "The check at the previously chosen ontology IRI stopped. See latest for that stop. "
            "The earlier pair stays in submitted and alternate and cannot authorize listing.",
            "With the label ‘listed as entered’, the curator can select the file received at the submitted "
            "address, including a file in retry_submitted, even if the ontology IRI returned no file.",
            "A server pause at the ontology IRI or after a redirect does not count as a failed request. "
            "When present, pending_iri_stop_at dates an earlier failed check at the ontology IRI.",
            "If previous_iri_stop_at is present, it dates the earlier of the two unsuccessful checks at the "
            "ontology IRI that led to a change of candidate address. The later check, recorded in alternate, "
            "changed the candidate address to the entered address. Listing still requires a curator’s decision.",
            "A curator can list a file in any format once it arrives, even when the check stops. "
            "When the outcome is refused, each file’s axiom count is zero or missing. "
            "The listing still shows the evidence.",
            "In history, received is true when the catalog recorded a digest of the main response body, "
            "even for a web page or an empty response. It is false without a digest and null on a catalog error. "
            "When imported is false, the codes web-page and empty-body mean no main file arrived. "
            "When imported is true, the code concerns an import. The read field tells whether the check "
            "can support a comparison of all the files. A false value can accompany a partial reading. "
            "The run totals include practice entries. In run.read, a reading can support comparison "
            "even when its outcome is incomplete. When a newer check is already on record, a scheduled "
            "attempt can be in run.other with the reason same-or-newer-check in run.skipped. "
            "If every result was superseded, the newer run stays in the index. A superseded attempt "
            "counts towards daily coverage only if the newer check also qualifies as an attempt and "
            "took place on the UTC date when the catalog recorded the scheduled run. "
            "In run.skipped, already-checked-today means "
            "another scheduled run had already covered that listing for the day.",
            "In the index, run describes the latest run. daily_check is null until the first scheduled "
            "check is recorded or if neither daily record can be used. Its date is the day in UTC. "
            "Its run_count gives the number of scheduled "
            "runs recorded for that day. At the last such recording, total counts all listings due that day "
            "and covered counts those with a valid attempt. Both include practice entries, which count "
            "excludes. A listing added after completion is outside that total. A server pause that prevented "
            "a request or a catalog fault leaves the listing due. The complete flag means that the scheduled "
            "checks covered every listing due that day. It says nothing about their outcomes. Manual checks "
            "leave these figures unchanged.",
            "After listing, last_successful stays null until a check supports comparison of all the files "
            "for this identity. It can be older than the listed reading. "
            "The code axiom-guessed means the axiom reader inferred an annotation property type "
            "(guessed_annotations) or found no declaration for an annotation property in the file or "
            "its imports (undeclared_annotations). The latter can occur when guessed is zero.",
            "Only an unlisted submission has a null change. For each listing, compared_at dates the check "
            "behind change. Use this time even when last_successful is older or null.",
            "The value root means the catalog received different main file bytes or read a different version "
            "IRI from the same bytes. The catalog can detect different bytes even "
            "when the reading stops. The value main-unchanged means the main file matched the listed bytes. "
            "Neither value tells whether the imports changed.",
            "The value read-since-listing means the main file matched the listed bytes. The listed check "
            "could not establish a reading of all the files for this identity. A later check did. "
            "A curator can review that reading.",
            "The value imports reports a change to imported files. The value address reports a change in a "
            "final response address. The value unchanged reports that the files matched the listed reading.",
            "The change field also reads unchanged when the listed reading is the only one and supports comparison. "
            "In that case there is no later reading to compare with it.",
            "The value identity flags a newly declared or different ontology IRI. "
            "The value identity-missing flags a previously recorded IRI that was absent at a later check. "
            "The comparison uses the listed header or, if that header could not be read, the header from "
            "last_successful. Without a header there is no identifier to compare.",
            "If identity_notice is present, the latest ontology IRI conflicts with another listing or an "
            "earlier catalog entry. The listed reading and its identifiers still stand.",
            "In a document, accept is the Accept header of the request that the catalog made, or had prepared, for "
            "this file. A server that holds a file in several forms can choose by it. So a client that sends the same "
            "header can receive the same bytes. A check of a listing sends the header of the listed reading again for "
            "each of its files. One header is sent no more, ‘application/rdf+xml, text/turtle, application/owl+xml, "
            "application/xml;q=0.8, */*;q=0.1’. For a file that was asked for with it, a check asks first for the "
            "form in which the file came, if that is known.",
            "When present, first_checked_at gives the time of the first recorded submission check.",
            "In an unlisted submission, recorded_at is the time at which the catalog recorded the latest check. In a "
            "history event, it is the time at which that check was recorded. It can be hours after checked_at. "
            "Older records lack it.",
            "Each full reading records the files it checked in documents. For an import, look there for its own "
            "version_iri and sha256.",
            "If axiom_stop is present in a reading, the reading holds no report of the axiom step, and axiom_stop says "
            "why. It has the fields of stop. The stop of the reading is then what the header reader met, such as an "
            "import that did not arrive, or else the same as axiom_stop. Older readings can have previous_stop without "
            "axiom_stop. Their stop is that of the axiom step.",
            "If axiom_fault is present beside axiom_stop, the failure was the catalog’s own: not-isolated, "
            "not-started, copy-lost, input-refused, report-refused, report-too-large, or record-too-large. Without it, "
            "the cause of an axiom-reader-stop is not established.",
            "If an attempt with the code axiom-reader-stop did not replace an earlier reading that has its report, "
            "submitted and alternate keep that earlier check, and latest holds the attempt. If the step failed at the "
            "ontology IRI alone, retry_submitted gives the new reading at the submitted address.",
            "In a history event, axiom_code is the code of axiom_stop, if that check had one. The code of the event "
            "can then be that of an import. axiom_reason gives the current explanation, and axiom_fault stands as in "
            "the reading. Older events lack them.",
            "If examples_left_out is true in owl, the report was too large for the record. The catalog kept its counts "
            "and left out its examples.",
            "If local_names is present on a document, the file has a reference that looks like a path on one computer. "
            "The catalog keeps the counts of its axiom reading and leaves out the examples.",
            "If encoding is present on a document, the file is in that encoding and not in UTF-8. Beside the stop "
            "encoding-conflict or encoding-not-read it is the encoding that the file states.",
            "Beside the stop xml-declaration, xml_declaration tells why the line that looks like an XML declaration is "
            "none: not-first, no-version, or other-form.",
            "If html_tags is present beside a stop, the first tag in the text is one of HTML. The address may return a "
            "web page. The catalog says web-page only where that is certain.",
            "For a file in OWL/XML, unparsed in owl.documents counts the statements that were left unread. It is null "
            "if the reader stopped at the file and had left none unread, and in readings by earlier versions of the "
            "reader. Beside a number, unparsed_covers_file is true if the check of the statements reached the end of "
            "the file. If it is false, the check stopped before, and the count holds nothing of what follows that "
            "place. unparsed_includes_opening_tag is true if the opening tag of the file is one of those counted, "
            "since an attribute of it is not as OWL/XML has it. A reading that lacks these two did not record them.",
            "If name_uses_resolved_otherwise is present on a file in OWL/XML in owl.documents, it counts how often, in "
            "what was read, OWL API by itself would have taken a name for another one. The catalog completes "
            "a relative name by XML Base and RFC 3986. OWL API puts it behind its base as text, and where it meets the "
            "same letters again, it takes the same name. It takes the ontology IRI and the version IRI as they are "
            "written.",
            "In a history event, imports lists the recorded imports. An empty list means that no import request was "
            "recorded. After a catalog error, requests may have been made without a record.",
            "An event may give imports_as_in in place of imports. It is the ordinal of an earlier event in the same "
            "history, whose imports list applies to this event too. An event with neither field cannot establish "
            "which imports were checked. It is an older event, or its list was too long to keep. "
            + _SCOPE["history_imports"],
            "For each import, asked records the address and query_omitted flags a removed query. "
            "A null sha256 means the catalog did not confirm that the whole file arrived. "
            "If header_read is false, the version is unknown. If true, a null version_iri means the reader "
            "recorded no version IRI. It may have skipped a header that declares one.",
            "In history, reason gives the current explanation of the stop code. The records do not store it. "
            "The digest event_sha256 covers all stored fields except itself.",
            "A listing that changed address has moves. Each first_check is the first history ordinal at the new "
            "address (to). Earlier checks belong to the previous address (from), back to the preceding move.",
            "In imports, catalog_id points to an active listing for comparison. The catalog compares normalized "
            "ontology IRIs there and can use a later successful reading. A similar spelling alone cannot confirm "
            "that the imported file belongs to that listing.",
            "ontology_iri_host is the lower-case host of the ontology IRI in the listed reading. "
            "The field is absent without a host. counts.by_ontology_iri_host counts active listings with a host "
            "and excludes practice entries.",
            "In active listings, import_closure gives the direct and indirect imports of the listed reading. "
            "The main file is listed.documents[0]. import_closure_count counts distinct import targets other "
            "than the main file, even where a request failed or the check stopped before it. A zero count cannot "
            "rule out imports in an unread header.",
            "Each target keeps its first recorded iri, including any fragment. A query can be withheld as in "
            "listed.documents. depth counts import steps. imported_by is null for direct imports and otherwise "
            "gives the first parent address. In both imports and import_closure, including received, "
            "loaded is true for a confirmed load, false for a missing or unread "
            "file and null when loading together is unconfirmed.",
            "In import_closure, received is null only when listed.documents has no record for the target, "
            "as when the check reached its depth or file limit. A refused or postponed request has a record "
            "and a received object even when the catalog sent no request. "
            "link.entry can name a candidate. Only a file comparison sets catalog_id. "
            "catalog_name is present only when catalog_id is set. "
            "link.entry_name is present only when link.entry is set. "
            "For a file comparison both files must state exactly the same ontology IRI. Check link.level. "
            "same-bytes means the file digests agree. same-declared-version compares the version IRIs. "
            "same-ontology-other-version means those IRIs differ. Their spelling alone cannot establish "
            "different releases or put releases in order.",
            "named-not-retrieved means the requested IRI matches a listed ontology or version IRI but the "
            "catalog has no complete ontology file for the request. ambiguous means several listings match. "
            "A null level gives no stronger evidence than "
            "the ontology IRI, if a match exists.",
            "At the top of an entry, imported_by lists confirmed direct importers. imported_by_closure lists "
            "confirmed indirect importers without a confirmed direct link. Each count gives the length of the "
            "list with the same name. A name alone does not count. iri is the import IRI in the importing reading. "
            "If several files qualify in one list, the catalog prefers matching bytes, then matching "
            "version IRIs, then different version IRIs.",
            "A reported load stands even when the readers disagree on an identifier. A reverse link requires "
            "at least one path without a disputed header and an undisputed header in the linked listing.",
            "The versions array groups observed files by ontology_iri and version_iri, with sha256 to "
            "distinguish different files under one pair of names. A null version_iri means "
            "the reader recorded none. The dates are check times. Only listed marks the curator’s choice. "
            "Each place gives first_seen and last_seen across all the sources it names. These dates require "
            "a record identifying this file. A matching fingerprint can show the same bytes in an earlier "
            "check that kept no separate record of the import. "
            "An empty array means there are no files to group for this listing. When versions is null, the "
            "catalog could not compare the records and withholds ontology_iri_check too.",
            _SCOPE["places"],
            "The catalog excludes files seen only in undecided submissions away from the "
            "ontology IRI. A file’s declaration of the ontology IRI does not establish who made the file. "
            "The count unreviewed_submissions gives the number of submissions with files excluded this way. "
            "The field unreviewed_submissions is absent when versions is null or the catalog cannot group "
            "files under a name for this listing.",
            "The ontology_iri_check field describes the last check at the ontology IRI in the catalog’s records. "
            "The field is null if no result is recorded there. The time can come from a check of another "
            "listing that used this address for an import. A brief import history alone may not identify the "
            "response. A response need not contain an ontology or name this one. The field "
            "ontology_iri_check.received is true when the catalog recorded a digest of the response body, "
            "even for a web page or an empty response. It is false without a digest. The field "
            "ontology_iri_check.status gives the HTTP status number or null if unavailable. "
            "The field ontology_iri_check.code gives the stop code recorded for the check that requested this "
            "address, or null if none was recorded. The stop can be in an imported file. "
            "When the reading is available, see stop.where for the location.",
            "In a reading, stop keeps the recorded explanation except for a location that names the wrong file. "
            "In that case where gives the corrected location and where_as_recorded keeps the saved sentence. "
            "The build derives limitations from that reading, including any stops. Each item gives the code, "
            "where, cause, remedy and actor. document_index is the position in documents, zero for the main file. "
            "Imported file N is documents[N]. asked gives the requested address without its query. "
            "Both document_index and asked are null when no single file accounts for the limitation, "
            "including a limit of the whole check or a problem with several files. An earlier reading with "
            "code axiom-guessed or axiom-unparsed can also contain a disagreement between the readers. "
            "Use document_indices to match each entry in owl.documents to its file in documents, counting from zero. "
            "If document_indices is absent, the entries follow the file order. For files with an axiom count, "
            "compare the ontology_iri, version_iri and imports that each reader reported for that file. "
            "If the header reader chose an ontology_iri and the axiom reader’s ontology_iri is in that file’s "
            "other_headers, the catalog compares only the imports. The chosen identifier and version then rest "
            "on the header reader alone. An earlier check recorded as reader-disagreement keeps that result.",
            "A listing includes readings a curator has yet to review. To recover a saved reading, remove limitations. "
            "Wherever a stop has where_as_recorded, move its text back to where and remove where_as_recorded. "
            "This also applies to documents[].stop. In history, reading_sha256 is the SHA-256 of that saved reading "
            "as JSON in UTF-8, with sorted keys, no spaces between its parts, and letters beyond ASCII written as they are. "
            "The data branch keeps the three listing positions at readings/<key>/<position>.json. Positions are "
            "listed, latest and last-successful. The last is absent until a check supports comparison.",
            "Until a submission is listed, its readings leave out titles and the axiom reader’s examples.",
            "The listed reading supplies formats, distributions, imports and available axiom counts as read.",
            "For identifiers, not_read means the header reader could not read or choose a header. "
            "In that case an empty imports list cannot show that the file declares no imports. "
            "The not_stated list names identifiers the header reader did not find in its reading. "
            "The index gives these reasons in absent and counts files of unknown format under not-read.",
            "For a recorded identifier, disagreement is true when the axiom reader reports a different value "
            "in a comparison of that identifier. False alone does not establish that both readers read the identifier.",
            "An absent count gives no evidence that the count is zero.",
            "An absent import load result gives no evidence that the import loaded.",
            "The catalog never edits an ontology. It records requests, responses, dates and digests.",
            "Complete means both readers read the full scope without a reported gap.",
            "Incomplete means some axioms were read but a gap remains.",
            "As read limits a claim to the stated files, readers and caveats.",
            "A file check cannot establish logical consistency.",
        ],
        "not_yet_provided": {
            "features": ["comparison between listings", "statistics beyond basic axiom counts",
                         "term search", "classification", "reasoning"],
            "index": [
                "build_id", "build_receipt", "manifest", "receipts", "built_at", "built_from",
                "tool_versions", "attribution", "distribution_fetch",
                "term_search", "term_lookup", "term_search_sha256", "term_lookup_sha256", "glossary",
            ],
            "catalog": ["preview", "repository_url", "contact"],
            "counts": ["publishers", "domains", "by_level", "by_kind", "by_domain",
                       "by_license", "by_stated_license", "by_check_outcome"],
            "summary": [
                "acronym", "alt_names", "description", "search_text", "domains", "publisher", "publisher_name",
                "license", "license_spdx", "license_source", "licenses", "level", "kind",
                "maintenance_status", "curation", "indicators", "indicator_items", "reasoning_without_caveats",
                "status_editorial", "history_sha256", "primary_distribution.https_twin",
                "primary_distribution.statistics_bytes",
            ],
            "entry": [
                "acronym", "alt_names", "description", "version.info", "version.released", "homepage",
                "repository", "issue_tracker", "level", "kind", "domains", "publisher", "publisher_ror",
                "creators", "contributors", "license", "licenses", "maintenance_status", "generated_by",
                "derived_from", "alignment", "cross_refs", "citation", "status_editorial", "statistics_distribution",
                "checks", "indicators", "namespaces", "label_languages", "alignment_signals", "terms_read",
                "alignment_reason", "extracted_header", "header_error", "byte_streams", "receipt", "record_sha256_inspected", "tools",
                "withheld", "sources_summary", "curation", "imports.link",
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
