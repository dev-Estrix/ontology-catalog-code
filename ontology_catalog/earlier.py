"""Match a submission to the November catalog without issuing a key."""

from hashlib import sha256
import json
from pathlib import Path
from typing import NamedTuple

from .keys import RegisterFault, normalized, place, reserved, valid


_REGISTER = "6e777ed99d92c3fcecf5424c29b28af39fa959767001cd82dc9848716a5d0210"


def _load(records: Path) -> list[dict]:
    path = records / "november-keys.json"
    if path.is_symlink() or not path.is_file():
        raise RegisterFault("The November key register is missing or inaccessible.")
    data = path.read_bytes()
    if sha256(data).hexdigest() != _REGISTER:
        raise RegisterFault("The November key register has changed.")
    rows = json.loads(data)
    bodies = reserved()
    if any(not valid(r["key"]) or r["key"][3:9] not in bodies for r in rows):
        raise RegisterFault("A November key is invalid or its body is no longer reserved.")
    return rows


class Conflict(ValueError):
    """November entries and a submission that do not agree. Only a curator can settle it."""

    def __init__(self, former_ids):
        super().__init__("A November entry does not agree with this submission.")
        self.former_ids = former_ids


class Match(NamedTuple):
    """One November entry and what speaks for it: 'both', or only the 'iri', or only the 'address'.

    `address` is the recorded address at which the catalog read a file, and `ontology_iri` the IRI on record.
    """
    key: str
    former_ids: list[str]
    by: str
    address: str | None
    ontology_iri: str | None

    def differences(self, row):
        """Say what else differs from the entry, in sentences that quote nothing from the submitted file."""
        facts = []
        if self.by == "address":
            if place(_document(row.get("listed_address") or row["address"])) != place(self.address):
                # The file at the recorded address names an IRI, and somebody else may hold the address of that IRI.
                facts.append(f"The recorded address is {self.address}. The file for listing was read elsewhere, "
                             "at its ontology IRI.")
            if not self.ontology_iri:
                facts.append("November recorded no ontology IRI for it.")
            elif row["latest"].get("other_headers") and not row["latest"].get("ontology_iri"):
                # The file does declare names: it has several headers, and the reader chose none of them.
                facts.append(f"November recorded the ontology IRI {self.ontology_iri}. This file has several "
                             "ontology headers, and the catalog’s reader chose none of them.")
            elif row["latest"].get("syntax"):
                facts.append(f"November recorded the ontology IRI {self.ontology_iri}, and this file declares none.")
            else:
                facts.append(f"November recorded the ontology IRI {self.ontology_iri}. "
                             "The catalog could not read the header of this file.")
        elif self.by == "iri" and row["latest"]["ontology_iri"] != self.ontology_iri:
            facts.append(f"November wrote the ontology IRI as {self.ontology_iri}, "
                         "and this file writes it another way.")
        return facts


def _document(address):
    return address.partition("#")[0]


def match(records: Path, row: dict) -> Match | None:
    """Return the November entry of an unlisted submission whose file arrived.

    The listed address is the entered one, or the file's own IRI if the file was read there too.
    An IRI that a file merely declares is never an address of that file. A match by the IRI alone
    or the address alone has to be told to the curator before the decision.
    """
    iri = row["latest"]["ontology_iri"]
    iri = normalized(iri)
    listed, entered = (place(_document(a)) for a in (row.get("listed_address") or row["address"], row["address"]))
    found, against = [], []
    for entry in _load(records):
        recorded = {place(a): a for a in (entry["submit_first"], entry["submit_second"]) if a}
        declared = normalized(entry["ontology_iri"])
        here = recorded.get(listed) or recorded.get(entered)
        if iri is not None and iri == declared:
            by = "both" if here or iri in (listed, entered) else "iri"
            found.append(Match(entry["key"], [entry["former_id"]], by, here, entry["ontology_iri"]))
        elif here and (iri is None or declared is None):
            # One of the two states no IRI, so there is nothing that could contradict the address.
            found.append(Match(entry["key"], [entry["former_id"]], "address", here, entry["ontology_iri"]))
        elif here or iri in recorded:
            against.append(entry["former_id"])
    if against or len(found) > 1:
        raise Conflict(sorted(against + [name for entry in found for name in entry.former_ids]))
    return found[0] if found else None
