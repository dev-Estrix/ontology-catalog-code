"""Permanent ontology keys and comparison rules for declared identifiers."""

from collections.abc import Iterable
import re
import secrets

BFO = "oc-bf000088"
_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
_SPELLING = re.compile(rf"oc-([{_ALPHABET}]{{6}})[0-9]{{2}}")
_WEB = re.compile(r"https?://([A-Za-z0-9.-]+)([/#][^?#]*(?:#[^?#]*)?)?", re.ASCII | re.I)


def _key(body):
    value = 0
    for digit in body:
        value = (value << 5) + _ALPHABET.index(digit)
    check = 98 - (value * 100) % 97
    return f"oc-{body}{check:02d}"


def valid(key: str) -> bool:
    """Check spelling and check digits only. An assignment requires a record."""
    match = _SPELLING.fullmatch(key) if isinstance(key, str) else None
    if not match or key != _key(match[1]):
        return False
    return key == BFO or re.fullmatch("[0-9a-f]{7}", key[-7:]) is None


def draw(used_keys: Iterable[str], choose=secrets.choice) -> str:
    """Propose a key. Supply all reserved and retired keys as well as active ones."""
    occupied = {BFO}
    for key in used_keys:
        if not valid(key):
            raise ValueError("Invalid key in register")
        occupied.add(key)
    for _ in range(128):
        proposed = _key("".join(choose(_ALPHABET) for _ in range(6)))
        if proposed not in occupied and valid(proposed):
            return proposed
    raise ValueError("Could not allocate a free key")


def normalized(iri: str) -> str:
    """Flag potential conflicts for HTTP(S) IRIs with an ASCII host, no port or query.

    Keep the original IRI in the record. Unsupported forms raise ValueError
    so a curator can review the identity before a key is issued.
    """
    match = _WEB.fullmatch(iri) if isinstance(iri, str) else None
    if not match or iri.count("#") > 1 or any(c.isspace() for c in iri):
        raise ValueError("Cannot compare this ontology IRI")
    return match[1].lower() + (match[2] or "").rstrip("/#")
