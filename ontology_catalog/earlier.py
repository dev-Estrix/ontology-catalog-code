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


def _find(records: Path, ontology_iri: str | None, read_at) -> Match | None:
    """Compare what a file declares, and the addresses at which the catalog read it, with each entry.

    An IRI that a file merely declares is never an address of that file.
    """
    iri = normalized(ontology_iri) if ontology_iri is not None else None
    places = {normalized(address.partition("#")[0]) for address in read_at}
    found, against = [], []
    for row in _load(records):
        recorded = {normalized(a) for a in (row["submit_first"], row["submit_second"]) if a}
        declared = normalized(row["ontology_iri"]) if row["ontology_iri"] is not None else None
        here = bool(places & recorded)
        if iri is not None and iri == declared:
            by = "both" if here or iri in places else "iri"
            found.append(Match(row["key"], [row["former_id"]], by))
        elif here and (iri is None or declared is None):
            # One of the two states no IRI, so there is nothing that could contradict the address.
            found.append(Match(row["key"], [row["former_id"]], "address"))
        elif here or iri in recorded:
            against.append(row["former_id"])
    if against or len(found) > 1:
        raise Conflict(sorted(against + [name for match in found for name in match.former_ids]))
    return found[0] if found else None


def match(records: Path, row: dict) -> Match | None:
    """Return the November entry of an unlisted submission whose file was read.

    The listed address is the entered one, or the file's own IRI if the file was read there too.
    A match by the IRI alone or the address alone has to be told to the curator before the decision.
    """
    addresses = {row["address"], row.get("listed_address") or row["address"]}
    return _find(records, row["latest"]["ontology_iri"], addresses)


def prior(records: Path, ontology_iri: str | None, address: str) -> tuple[str, list[str], bool] | None:
    """The same for one address at which the file was read. The last value tells whether the curator needs a warning."""
    known = _find(records, ontology_iri, (address,))
    return known and (known.key, known.former_ids, known.by != "both")
