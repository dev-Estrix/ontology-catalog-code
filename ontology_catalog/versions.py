"""Which files the catalog has seen under the name of a listed ontology. The records hold all of it. Nothing is asked here.

The ontology IRI and the version IRI together identify one version of an ontology (OWL 2, section 3.1). So that pair, as the
file states it, is the key of a file here. Its SHA-256 stands beside it, since one pair can stand for two files.
"""

from .history import finals
from .keys import normalized
from .reading import target
from .register import address_at, known_iri

# After these stops no server was asked for the file, so they say nothing of what an address returns.
_NOT_ASKED = {"retry-later", "run-limit", "catalog-error", "address-not-accepted", "address-query", "open-limit"}
# The catalog takes a file only with HTTP 200. Some lines of a history say that one arrived and do not repeat its status.
_ARRIVED = {"status": 200, "stop": None}


def _imports(events):
    """Give each line of a history with the imports that it lists or names."""
    for event in events:
        same = event.get("imports_as_in")
        yield event, events[same - 1]["imports"] if same else event.get("imports") or []


class Book:
    """All sightings of all named files, collected once from the listings of `active` and the rows of `submissions`.

    A sighting says at which address a file was found, when, and by whom: 'listing' for a check of a listing, 'import'
    for an import of one, 'submission' and 'submitted-import' for the two readings of a submission. A file counts under
    a name only if its own header states that name.
    """

    def __init__(self, listings, submissions):
        self._files, self._answers, self._names = {}, {}, {}
        for row in listings.values():
            for event in row["history"]:
                # A line keeps the code of an import's stop as well. That says nothing of the main file.
                self._add(row["practice"], "listing", row["key"], True, event, {
                    "asked": target(address_at(row, event["ordinal"])), "sha256": event["root_sha256"],
                    "ontology_iri": event["ontology_iri"], "version_iri": event["version_iri"],
                    **(_ARRIVED if event["imported"] else {"status": event["status"], "stop": {"code": event["code"]}})})
            for reading in (row["listed"], row["last_successful"], row["latest"]):
                self._learn(reading)
                for doc in reading["documents"][1:] if reading else ():
                    self._add(row["practice"], "import", row["key"], True, reading, doc)
        for row in submissions.values():
            decided = bool(row["key"] or row.get("duplicate_of"))
            # What else a listed submission holds are copies of the curator's choice, and its history tells of those.
            for field in ("submitted", "alternate") + (() if row["key"] else ("retry_submitted", "latest")):
                reading = row.get(field)
                self._learn(reading)
                for i, doc in enumerate(reading["documents"] if reading else ()):
                    self._add(row["practice"], "submitted-import" if i else "submission", row["number"], decided, reading, doc)
        for row in listings.values():
            for event, imports in _imports(row["history"]):
                for doc in imports:
                    if doc := self._told(event, doc):
                        self._add(row["practice"], "import", row["key"], True, event, doc)

    def _learn(self, reading):
        """Note which name each import of a full reading stated, and where all the addresses led then."""
        docs = reading["documents"] if reading else ()
        led = finals(docs)
        for doc in docs[1:]:
            if doc["ontology_iri"] and not doc["query_omitted"]:
                where = led, doc["asked"], doc["sha256"], doc["version_iri"]
                self._names.setdefault(where, set()).add(doc["ontology_iri"])

    def _told(self, event, doc):
        """Give an import of a history line with the name that it stated and its stop, or None if nothing tells them.

        The first lines, of 1 January 2027, keep neither. A relative name is another one at another final address. So only a
        full reading can name their imports, and only if every address led to the same place then.
        """
        if "code" in doc:
            return dict(doc, stop={"code": doc["code"]})
        names = self._names.get((event["answered_sha256"], doc["asked"], doc["sha256"], doc["version_iri"]), ())
        certain = doc["header_read"] and not doc["query_omitted"] and len(names) == 1
        return dict(doc, ontology_iri=min(names), **_ARRIVED) if certain else None

    def _add(self, practice, how, by, decided, check, doc):
        code, when = (doc.get("stop") or {}).get("code"), check["checked_at"]
        if doc["sha256"] and doc["ontology_iri"]:
            self._see(practice, how, by, decided, when, doc)
        if code not in _NOT_ASKED and not doc.get("query_omitted"):
            answer = {"address": doc["asked"], "checked_at": when, "received": bool(doc["sha256"]), "code": code,
                      **{field: doc[field] for field in ("status", "ontology_iri", "version_iri", "sha256")}}
            known = self._answers.setdefault((practice, doc["asked"]), answer)
            if (when, answer["received"]) > (known["checked_at"], known["received"]):
                self._answers[practice, doc["asked"]] = answer

    def _see(self, practice, how, by, decided, when, doc):
        pair = doc["ontology_iri"], doc["version_iri"]
        places = self._files.setdefault((practice, normalized(pair[0])), {}).setdefault((*pair, doc["sha256"]), {})
        spot = places.setdefault((doc["asked"], how, bool(doc.get("query_omitted"))), {
            "by": set(), "first_seen": when, "last_seen": when, "decided": False})
        spot["by"].add(by)
        spot.update(first_seen=min(spot["first_seen"], when), last_seen=max(spot["last_seen"], when),
                    decided=spot["decided"] or decided)

    def seen(self, row):
        """Give every file that stated the name of a listing, in any spelling that counts as the same, the last seen first.

        The dates are those of the first and the last sighting that the records tell in full. There can have been others.

        A version IRI is a name and carries no order, so nothing here says which version is newer. 'unreviewed' marks a
        file that only submissions brought which no curator has decided on, and that did not come from the ontology IRI
        itself. Anybody can write any name and any version into such a file.
        """
        name, listed, shown = known_iri(row), row["listed"], []
        # A listed check that could not read the header knows the file by its bytes alone.
        pairs = (listed["ontology_iri"], listed["version_iri"]) if listed.get("syntax") else None
        for (ontology, version, checksum), found in self._files.get((row["practice"], normalized(name)), {}).items():
            places = [{"address": address, "how": how, "query_omitted": cut, "by": sorted(spot["by"]),
                       "first_seen": spot["first_seen"], "last_seen": spot["last_seen"]}
                      for (address, how, cut), spot in found.items()]
            places.sort(key=lambda spot: (spot["address"], spot["how"], spot["query_omitted"]))
            places.sort(key=lambda spot: spot["last_seen"], reverse=True)
            known = any(spot["decided"] or not cut and address == target(name) for (address, _, cut), spot in found.items())
            shown.append({"ontology_iri": ontology, "version_iri": version, "sha256": checksum,
                          "last_seen": places[0]["last_seen"], "unreviewed": not known, "places": places,
                          "listed": checksum == listed["documents"][0]["sha256"] and pairs in (None, (ontology, version))})
        shown.sort(key=lambda file: (file["ontology_iri"], file["version_iri"] or "", file["sha256"]))
        shown.sort(key=lambda file: file["last_seen"], reverse=True)
        return shown

    def returned(self, row):
        """Say what the ontology IRI of a listing returned at the last check whose answer the records hold, or None.

        A check can have asked it for an import. The first lines of a history do not hold every answer to that in full.
        """
        name = known_iri(row)
        return self._answers.get((row["practice"], target(name))) if name else None
