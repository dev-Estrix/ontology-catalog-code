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


def prior(records: Path, ontology_iri: str | None, address: str) -> tuple[str, list[str], bool] | None:
    """Return the November key and former IDs, and whether only an address matched. Conflicting leads need review.

    Where November recorded an IRI, a file that declares one has to declare the same.
    Otherwise a recorded address decides, whether it was entered now or the file now
    declares it as its IRI. November made no statement that this could contradict.
    """
    iri = normalized(ontology_iri) if ontology_iri is not None else None
    leads = {normalized(address), iri}
    matches = []
    for row in _load(records):
        declared = row["ontology_iri"]
        recorded = {normalized(a) for a in (row["submit_first"], row["submit_second"]) if a}
        if iri is not None and declared is not None:
            if iri == normalized(declared):
                matches.append(row)
            elif leads & recorded:
                raise ValueError("The address matches a November entry, but its ontology IRI differs.")
        elif leads & recorded:
            matches.append(row)
    if len(matches) > 1:
        raise ValueError("More than one November entry matches this submission.")
    if not matches:
        return None
    row = matches[0]
    return row["key"], [row["former_id"]], iri is None or row["ontology_iri"] is None
