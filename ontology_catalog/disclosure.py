"""Keep displayed excerpts separate from the identifiers used for a check."""

import os
from pathlib import Path
import re
from urllib.parse import unquote

WITHHELD = "[Value withheld for privacy]"
_TEXT = ("title", "etag", "last_modified")
_SAMPLES = ("guessed_examples", "unparsed_examples", "undeclared_examples")
# The folders in which a computer keeps the files of its people and programs.
_ROOTS = r"(?:home|root|tmp|var|private|__w|github/workspace|users|opt|etc|mnt|volumes)"
# Schemes of a file, a mailbox or an account. A scheme of one letter is a drive.
_PRIVATE = re.compile(r"(?i)(?:file|mailto|acct|xmpp|sips?|im|[a-z]):")
# A file or a drive behind another scheme, as in 'jar:file:/', 'git+file:/' or 'urn:c:/'.
# A name that only has the word 'file' in it, such as 'urn:example:file:formats', is neither.
_NESTED = re.compile(r"(?i)[:+]file:/|[:/][a-z]:/")
_FOLDER = re.compile(rf"(?i)/{_ROOTS}/")
# A web address, at the start or inside another name. Without a host that has a dot, what follows can be a path.
_WEB = re.compile(r"(?i)(?:^|(?<=[:+]))(?:https?|ftps?)://(?=[^/?#:]+\.[^/?#:])")
_LOCAL = re.compile(
    # Behind a letter, a digit or a slash, the same words belong to a web address or to ordinary text.
    rf"(?i)(?<![^\W_])(?<!/)/?(?:~[\\/]|[a-z]:(?:{_ROOTS})?[\\/]|\\\\|[\\/](?:[a-z]/)?{_ROOTS}(?:[\\/]|$))"
    r"|(?:file:/|mailto:)"
    # A mail address in any script, but no '@' inside the path of a web address.
    r"|(?<![/#\w.%+-])[\w.%+-]{1,64}@(?:[\w-]{1,63}\.){1,8}(?:xn--[a-z0-9-]{1,59}|[^\W\d_]{2,24})(?![^\W_])"
)


def plain(text):
    """Undo percent signs, also repeated ones, and write both kinds of slash alike."""
    for _ in range(3):
        text = unquote(text)
    return text.replace("\\", "/")


def private_iri(value):
    """Tell whether an identifier names a place on one computer, or a person's mailbox or account.

    An HTTP or FTP address shows only what its publisher put there, also inside another identifier,
    as in 'url:http://'. Elsewhere a folder counts behind ':/', where a location begins, so that
    a name such as 'doi:10.1000/etc/x' stays a name.
    """
    text = _WEB.split(plain(value), 1)[0]
    return bool(_PRIVATE.match(text) or _NESTED.search(text) or ":/" in text and _FOLDER.search(text))


def check_runner(value):
    """Reject actual working paths even in fields that the page never prints."""
    roots = {os.getenv(k, "").rstrip("/") for k in ("HOME", "TMPDIR", "RUNNER_TEMP", "GITHUB_WORKSPACE")}
    roots.add(str(Path.cwd()).rstrip("/"))
    alternatives = "|".join(re.escape(p) for p in roots if p)
    path = re.compile(r"(?<![\w.])(?:" + alternatives + r")(?=$|[/\s),;:>\"'\x60])") if alternatives else None
    stack = [value]
    while stack:
        v = stack.pop()
        if type(v) is dict:
            stack.extend(v.keys())
            stack.extend(v.values())
        elif type(v) is list:
            stack.extend(v)
        elif type(v) is str and ("\x00" in v or (path and path.search(v))):
            raise ValueError("Local execution details cannot enter the catalog")


def _fields(reading):
    for doc in reading["documents"]:
        for key in _TEXT:
            if doc.get(key) is not None:
                yield doc, key
    for doc in reading.get("owl", {}).get("documents", []):
        for field in _SAMPLES:
            examples = doc[field]
            for i in range(len(examples)):
                yield examples, i


def counted(reading):
    # The top-level title repeats the root's title. Count it only once.
    count = sum(row[key] == WITHHELD for row, key in _fields(reading))
    if count:
        reading["withheld_values"] = count
    return reading


def protect(reading):
    """Mask individual excerpts. Never replace an IRI or change a comparison."""
    check_runner(reading)
    for row, key in _fields(reading):
        if _LOCAL.search(row[key]):
            row[key] = WITHHELD
    if reading.get("title") and _LOCAL.search(reading["title"]):
        reading["title"] = WITHHELD
    if "withheld_values" not in reading:
        counted(reading)
    return reading
