"""Permanent ontology keys and comparison rules for declared identifiers."""

from collections.abc import Iterable
import re
import secrets
from pathlib import Path

BFO = "oc-bf000088"
_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
_SPELLING = re.compile(rf"oc-([{_ALPHABET}]{{6}})[0-9]{{2}}")
# What stands before the host of a name, the host, and the rest. A colon in brackets is a part of the host.
_HOST = re.compile(r"((?:[A-Za-z][A-Za-z0-9+.-]*:)?//(?:[^/?#]*@)?)(\[[^]/?#]*\]|[^:/?#]*)(.*)", re.S)
_DEFAULT_PORT = re.compile(r"(?<=\Ahttp:)(//[^:/?#]*):80(?=[/?#]|\Z)|(?<=\Ahttps:)(//[^:/?#]*):443(?=[/?#]|\Z)", re.I)


class RegisterFault(RuntimeError):
    """One of the catalog's own tables of keys is missing or damaged. No submission can cause that."""


class Incomparable(ValueError):
    """No name is refused for its form any more. Nothing raises this."""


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


def normalized(iri: str | None) -> str | None:
    """Return the form in which two ontology IRIs are equal if they count as the same.

    The rule makes three changes and no other. The scheme is dropped if it is http or https, which means here that
    both are written as http. The host is put in lowercase. Any '/' or '#' at the end is dropped. Each change is made
    where the name has the part. The rest is compared character for character, a port and the case of any other scheme
    included. No form is refused, and a file without a name has none to compare. Keep the original IRI in the record.
    """
    if iri is None:
        return None
    # Only a name of these two schemes begins with 'http:' then. So no other name can have the same form.
    iri = re.sub(r"(?i)\Ahttps?:", "http:", iri)
    if match := _HOST.fullmatch(iri):
        iri = match[1] + match[2].lower() + match[3]
    return iri.rstrip("/#")


def place(address: str) -> str:
    """Return the form in which two addresses are equal if the catalog takes them for one place.

    That is the form for names, but without a written default port. The port is a part of a name and leads nowhere else.
    """
    return normalized(_DEFAULT_PORT.sub(lambda match: match[1] or match[2], address))
