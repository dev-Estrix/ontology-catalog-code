"""Permanent ontology keys and comparison rules for declared identifiers."""

from collections.abc import Iterable
import re
import secrets
from pathlib import Path

BFO = "oc-bf000088"
_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
_SPELLING = re.compile(rf"oc-([{_ALPHABET}]{{6}})[0-9]{{2}}")
_WEB = re.compile(r"https?://([A-Za-z0-9.-]+)([/#][^?#]*(?:#[^?#]*)?)?", re.ASCII | re.I)
_DEFAULT_PORT = re.compile(r"(?i)(http(?=://[^/#:]*:80(?:[/#]|$))|https(?=://[^/#:]*:443(?:[/#]|$)))"
                           r"(://[^/#:]*):[0-9]+")


class RegisterFault(RuntimeError):
    """One of the catalog's own tables of keys is missing or damaged. No submission can cause that."""


class Incomparable(ValueError):
    """A name of a form that the catalog cannot compare with others yet, such as 'urn:' or one with a query."""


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
    # BFO keeps its reserved key even though its final seven characters are hexadecimal.
    return key == BFO or re.fullmatch("[0-9a-f]{7}", key[-7:]) is None


def reserved():
    """The November edition issued or set aside these bodies. Never draw one again."""
    try:
        rows = Path(__file__).with_name("reserved.txt").read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeError):
        raise RegisterFault("The key reservations are missing or unreadable") from None
    if (len(set(rows)) != 193 or "bf0000" not in rows or
            any(len(row) != 6 or not set(row) <= set(_ALPHABET) for row in rows)):
        raise RegisterFault("Invalid key reservations")
    return frozenset(rows)


def draw(used_keys: Iterable[str], choose=secrets.choice) -> str:
    """Propose a key. Supply all reserved and retired keys as well as active ones."""
    occupied = set(reserved())
    for key in used_keys:
        if not valid(key):
            raise RegisterFault("Invalid key in register")
        occupied.add(key[3:9])
    for _ in range(128):
        proposed = _key("".join(choose(_ALPHABET) for _ in range(6)))
        if proposed[3:9] not in occupied and valid(proposed):
            return proposed
    raise RegisterFault("Could not allocate a free key")


def normalized(iri: str) -> str:
    """Flag potential conflicts for HTTP(S) IRIs with an ASCII host and no query.

    Keep the original IRI in the record. A written default port says nothing new. Unsupported
    forms raise an error so a curator can review the identity before a key is issued.
    """
    match = _WEB.fullmatch(_DEFAULT_PORT.sub(r"\1\2", iri, count=1)) if isinstance(iri, str) else None
    if not match or iri.count("#") > 1 or any(c.isspace() for c in iri):
        raise Incomparable("Cannot compare this ontology IRI")
    return match[1].lower().removesuffix(".") + (match[2] or "").rstrip("/#")
