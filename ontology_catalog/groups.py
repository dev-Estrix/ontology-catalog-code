"""Host groups and import links for one edition, derived only from its listed readings."""

from collections import defaultdict, deque

from . import keys
from .evidence import XML_STOPS, affected, has_file, headers_disagree, parse_failures
from .reading import target


def host(iri):
    """Use the host in the declared name. Never substitute a download address."""
    match = keys._HOST.fullmatch(iri) if iri else None
    return match[2].lower() if match and match[2] else None


def _conflicts(reading):
    docs = reading.get("documents") or []
    reports = (reading.get("owl") or {}).get("documents") or []
    indices = reading.get("document_indices", range(len(reports)))
    return {i for i, report in zip(indices, reports)
            if i < len(docs) and headers_disagree(report, docs[i])}


# A name alone identifies a candidate. Only the three file comparisons can count.
_FILE_LEVELS = ("same-bytes", "same-declared-version", "same-ontology-other-version")


def _agreed_paths(documents, conflicts):
    """Find all files reachable without crossing a disputed header, even by a later path."""
    agreed = {doc["asked"]: doc for i, doc in enumerate(documents) if i not in conflicts}
    queue = deque([documents[0]["asked"]])
    reached = set()
    while queue:
        address = queue.popleft()
        if address in reached or address not in agreed:
            continue
        reached.add(address)
        queue.extend(target(iri) for iri in agreed[address].get("imports") or ())
    return reached


def load_result(reading, doc):
    """Use the same evidence for a direct import and for a target in the full import graph."""
    if not doc or not doc.get("syntax"):
        return False
    report = reading.get("owl") or {}
    if report.get("with_imports") is True and doc.get("sha256"):
        return True
    # The report skips files whose headers could not be read. Its positions can differ from the file numbers.
    indices = reading.get("document_indices", range(len(report.get("documents", []))))
    failed = parse_failures(report)
    code = report.get("code")
    if code in XML_STOPS or code == "axiom-depth":
        # A stop identifies a failed load only when it points to one file.
        # Other files without counts may never have been tried.
        positions = affected(code, report, [reading["documents"][i] for i in indices])
        if len(positions) == 1:
            failed.extend(positions)
    if any(reading["documents"][indices[i]] == doc for i in failed):
        return False
    return None


def _members(reading):
    """Keep the first recorded spelling and parent. A shared target counts once.

    The axiom reader reports whether it loaded the whole set. A disputed
    declaration can limit identification without undoing that recorded load.
    """
    documents = reading.get("documents") or []
    if not documents:
        return
    received = {doc["asked"]: (i, doc) for i, doc in enumerate(documents)}
    seen = {documents[0]["asked"]}
    conflicts = _conflicts(reading)
    agreed = _agreed_paths(documents, conflicts)
    for parent in documents:
        for iri in parent.get("imports") or ():
            address = target(iri)
            if address in seen:
                continue
            seen.add(address)
            i, doc = received.get(address, (None, {}))
            depth = parent["depth"] + 1
            # Collection refuses two different requests with the same displayed address.
            # A withheld query limits a name-only comparison, not a recorded file load.
            masked = doc.get("query_omitted", bool(parent.get("imports_query_omitted")))
            loaded = load_result(reading, doc)
            yield (iri, doc, depth, parent["asked"] if depth > 1 else None, loaded,
                   i in conflicts, masked, address in agreed)


def _match(names, candidates, iri, doc, conflict, masked):
    """Compare declarations exactly. A name alone cannot establish a load."""
    delivered = has_file({"documents": [doc]})
    name = doc.get("ontology_iri")
    found = names.get(name, ()) if delivered else ()
    if not delivered and not masked:
        found = candidates.get(iri, ())
    if not found:
        return {"level": None, "entry": None}, None
    matches = []
    for row, disputed in found:
        reading = row["listed"]
        root = (reading.get("documents") or [{}])[0]
        version = doc.get("version_iri")
        declared = reading.get("version_iri")
        if not delivered:
            level = "named-not-retrieved"
        elif doc.get("sha256") == root.get("sha256"):
            level = "same-bytes"
        elif not conflict and not disputed and version and declared:
            level = "same-declared-version" if version == declared else "same-ontology-other-version"
        else:
            level = None
        matches.append((row, level, disputed))
    if len(matches) > 1:
        for stronger in ("same-bytes", "same-declared-version"):
            best = [match for match in matches if match[1] == stronger]
            if best:
                matches = best
                break
        if len(matches) != 1:
            return {"level": "ambiguous", "entry": None}, None
    row, level, disputed = matches[0]
    return {"level": level, "entry": row["key"], "entry_name": row["name"]}, (row, disputed)


def _member(iri, doc, depth, parent, loaded, link):
    received = None
    if doc:
        received = {
            "status": doc.get("status"), "sha256": doc.get("sha256"), "size": doc.get("bytes"),
            "format": doc.get("syntax"), "final_url": doc.get("answered"),
            "fetched_at": doc.get("finished"), "loaded": loaded,
        }
        if doc.get("syntax"):
            received["declares"] = {k: doc.get(k) for k in ("ontology_iri", "version_iri")}
    member = {
        "iri": iri, "depth": depth, "imported_by": parent, "loaded": loaded,
        "status": doc.get("status"), "sha256": doc.get("sha256"), "received": received,
        "catalog_id": link["entry"] if link["level"] in _FILE_LEVELS else None, "link": link,
    }
    if member["catalog_id"]:
        member["catalog_name"] = link["entry_name"]
    return member


def attach(rows):
    """Attach navigation to display rows. Never add it to a reading or submission."""
    for practice in (False, True):
        active = [row for row in rows if row.get("practice") is practice
                  and row.get("status", "listed") == "listed"]
        _connect(active)


def _connect(rows):
    names, candidates = defaultdict(list), defaultdict(list)
    for row in rows:
        row["connections"] = {"import_closure": [], "imported_by": [], "imported_by_closure": [],
                              "details": [], "sources": {}, "uncounted": []}
        reading = row["listed"]
        if name := reading.get("ontology_iri"):
            item = row, 0 in _conflicts(reading)
            names[name].append(item)
            for identifier in {name, reading.get("version_iri")} - {None}:
                candidates[identifier].append(item)

    for row in rows:
        graph = row["connections"]
        # One reverse link per importer. A direct file comparison takes precedence.
        # Within each list use the strongest comparison, regardless of address order.
        best = {}
        for iri, doc, depth, parent, loaded, conflict, masked, agreed in _members(row["listed"]):
            link, found = _match(names, candidates, iri, doc, conflict, masked)
            graph["import_closure"].append(_member(iri, doc, depth, parent, loaded, link))
            graph["details"].append((doc, found[0]["listed"] if found else None, conflict,
                                     bool(found and found[1]), masked))
            if not (loaded and found and agreed) or found[1] or link["entry"] == row["key"]:
                continue
            level = link["level"]
            rank = (level is None, depth > 1, _FILE_LEVELS.index(level) if level else 0)
            key = link["entry"]
            if key not in best or rank < best[key][0]:
                best[key] = rank, found[0], iri, doc, depth, level

        for _, peer, iri, doc, depth, level in best.values():
            reverse = peer["connections"]
            item = {"id": row["key"], "name": row["name"], "iri": iri, "level": level}
            if level is None:
                # The catalog can show the shared ontology IRI without counting a match.
                reverse["uncounted"].append((item, depth))
            else:
                field = "imported_by" if depth == 1 else "imported_by_closure"
                reverse[field].append(item)
            reverse["sources"][row["key"]] = row["listed"], doc
