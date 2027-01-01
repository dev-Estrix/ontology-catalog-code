"""Match a submission to the November catalog without issuing a key."""

from hashlib import sha256
import json
from pathlib import Path

from .keys import normalized, reserved, valid


_REGISTER = "6e777ed99d92c3fcecf5424c29b28af39fa959767001cd82dc9848716a5d0210"


def _load(records: Path) -> list[dict]:
    path = records / "november-keys.json"
    if path.is_symlink() or not path.is_file():
        raise ValueError("The November key register is missing or inaccessible.")
    data = path.read_bytes()
    if sha256(data).hexdigest() != _REGISTER:
        raise ValueError("The November key register has changed.")
    rows = json.loads(data)
    bodies = reserved()
    if any(not valid(r["key"]) or r["key"][3:9] not in bodies for r in rows):
        raise ValueError("A November key is invalid or its body is no longer reserved.")
    return rows


def prior(records: Path, ontology_iri: str | None, address: str) -> tuple[str, list[str]] | None:
    """Return the November key and former IDs. Conflicting leads need review.

    A declared IRI must match an earlier declaration. When the current file
    declares none, use either recorded address, without inferring an IRI.
    """
    iri = normalized(ontology_iri) if ontology_iri is not None else None
    url = normalized(address)
    matches = []
    for row in _load(records):
        declared = row["ontology_iri"]
        addresses = {normalized(a) for a in (row["submit_first"], row["submit_second"]) if a}
        if iri is not None and declared is not None and iri == normalized(declared):
            matches.append(row)
        elif iri is None and url in addresses:
            matches.append(row)
        elif iri in addresses or url in addresses:
            raise ValueError("The address matches a November entry but its ontology IRI differs or was absent.")
    if len(matches) > 1:
        raise ValueError("More than one November entry matches this submission.")
    if not matches:
        return None
    return matches[0]["key"], [matches[0]["former_id"]]
