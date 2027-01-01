"""Permanent ontology keys and comparison rules for declared identifiers."""

from collections.abc import Iterable
import re
import secrets
from pathlib import Path

BFO = "oc-bf000088"
_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
_SPELLING = re.compile(rf"oc-([{_ALPHABET}]{{6}})[0-9]{{2}}")
# The scheme, the host and the port if the name has a host, and the rest. A name with a query, a second '#', or a
# space does not fit, nor does a host in brackets, with a percent sign, with a user's name, or beyond ASCII.
_IRI = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*):(?://([A-Za-z0-9._~!$&'()*+,;=-]*)(:[0-9]+)?(?=[/#]|$)|(?!//))"
                  r"([^?#\s]*(?:#[^?#\s]*)?)")
_DEFAULT_PORT = {"http": ":80", "https": ":443"}


class RegisterFault(RuntimeError):
    """One of the catalog's own tables of keys is missing or damaged. No submission can cause that."""


class Incomparable(ValueError):
    """A name of a form that the catalog cannot compare with others yet, such as one with a query."""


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
    """Return the form in which two IRIs are equal if they count as the same.

    The scheme is dropped if it is http or https. The host is put in lowercase. Any '/' or '#' at the end is dropped.
    Any other scheme stays, since it is a part of the name, but its case says nothing. A port stays too, unless it is
    the one that the scheme means anyway. A full stop after the host says nothing. Keep the original IRI in the record.
    The forms that no rule covers raise an error, so that nobody takes two names for one or one for two.
    """
    match = _IRI.fullmatch(iri) if isinstance(iri, str) else None
    if not match:
        raise Incomparable("Cannot compare this ontology IRI")
    scheme, host, port, rest = match[1].lower(), match[2], match[3] or "", match[4].rstrip("/#")
    web = scheme in _DEFAULT_PORT
    if not host and (web or not rest):
        raise Incomparable("Cannot compare this ontology IRI")
    if host is not None:
        port = "" if port == _DEFAULT_PORT.get(scheme) else port
        # No scheme begins with a slash. So 'http://urn:81/a' without its scheme is never taken for 'urn:81/a'.
        rest = "//" + host.lower().removesuffix(".") + port + rest
    return rest if web else f"{scheme}:{rest}"
