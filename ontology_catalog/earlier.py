"""Match a submission to the November catalog without issuing a key."""

from hashlib import sha256
import json
from pathlib import Path
from typing import NamedTuple

from .keys import normalized, reserved, valid


_REGISTER = "6e777ed99d92c3fcecf5424c29b28af39fa959767001cd82dc9848716a5d0210"


class RegisterFault(RuntimeError):
    """The catalog's own table of November keys is missing or damaged. No submission can cause that."""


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
    """One November entry and what speaks for it: 'both', or only the 'iri', or only the 'address'."""
    key: str
    former_ids: list[str]
    by: str


def match(records: Path, row: dict) -> Match | None:
    """Return the November entry of an unlisted submission whose file was read.

    The listed address is the entered one, or the file's own IRI if the file was read there too.
    An IRI that a file merely declares is never an address of that file. A match by the IRI alone
    or the address alone has to be told to the curator before the decision.
    """
    iri = row["latest"]["ontology_iri"]
    iri = normalized(iri) if iri is not None else None
    read_at = {row["address"], row.get("listed_address") or row["address"]}
    places = {normalized(address.partition("#")[0]) for address in read_at}
    found, against = [], []
    for entry in _load(records):
        recorded = {normalized(a) for a in (entry["submit_first"], entry["submit_second"]) if a}
        declared = normalized(entry["ontology_iri"]) if entry["ontology_iri"] is not None else None
        here = bool(places & recorded)
        if iri is not None and iri == declared:
            by = "both" if here or iri in places else "iri"
            found.append(Match(entry["key"], [entry["former_id"]], by))
        elif here and (iri is None or declared is None):
            # One of the two states no IRI, so there is nothing that could contradict the address.
            found.append(Match(entry["key"], [entry["former_id"]], "address"))
        elif here or iri in recorded:
            against.append(entry["former_id"])
    if against or len(found) > 1:
        raise Conflict(sorted(against + [name for match in found for name in match.former_ids]))
    return found[0] if found else None
