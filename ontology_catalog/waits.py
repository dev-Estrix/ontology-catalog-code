"""Keep each server's requested pause across independent catalog runs."""

from datetime import datetime, timedelta
from heapq import nlargest
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from .checks import _address
from .evidence import digest, load, packed, require, utc
from .fetch import check_address
from .reading import MAX_WAIT_SECONDS, utc_now

# A plan names every host that waits. This many take less than a quarter of the largest plan.
MOST_WAITS = 50_000
# A stranger's file could take over the job that reads it and make up a pause. So a pause that an unlisted
# submission tells holds back other submissions for an hour at most, and never a listing's daily check.
MAX_SUBMISSION_SECONDS = 60 * 60


def _host(name):
    # Check the name using the transport's rules without making a request.
    require(type(name) is str and len(name) <= 253)
    url = "https://" + name
    require(check_address(url) is None and urlsplit(url).hostname == name)
    return name


def _known(name):
    """Tell whether the transport would ask this host at all. An old pause outlives a change of its rules."""
    try:
        return bool(_host(name))
    except ValueError:
        return False


def way(document):
    """Name the hosts from the address of a document to the last one that was asked or held back."""
    steps = [document["asked"], *(hop["location"] for hop in document["hops"] if hop["location"])]
    return [urlsplit(address).hostname for address in steps]


def _until(row, most=MAX_WAIT_SECONDS):
    require(type(row) is dict and row.keys() == {"host", "finished", "seconds"})
    require(type(row["host"]) is str and type(row["finished"]) is str)
    end = datetime.fromisoformat(utc(row["finished"]))
    delay = row["seconds"]
    require(type(delay) is int and 1 <= delay <= 999999999)
    try:
        return (end + timedelta(seconds=min(delay, most))).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OverflowError:
        raise ValueError("Invalid waiting period") from None


def _folder(path, create=False):
    require(not path.is_symlink())
    if create:
        path.mkdir(exist_ok=True)
    require(not path.exists() or path.is_dir())
    return path


def _records(folder, most):
    """Read one host's pauses. The names of the folder and its files bind what they hold."""
    require(re.fullmatch("[0-9a-f]{64}", folder.name))
    for path in _folder(folder).iterdir():
        row = load(path, 1024)
        until = _until(row, most)
        require(folder.name == digest(row["host"]) and path.name == digest(row) + ".json")
        yield row, until


def _stores(data, submissions):
    """Name the folders of pauses, each with the longest pause that it can tell."""
    runs = _folder(_folder(Path(data)) / "runs")
    stores = [(runs / "waits", MAX_WAIT_SECONDS)]
    if submissions:
        stores.append((runs / "submission-waits", MAX_SUBMISSION_SECONDS))
    return [(_folder(root), most) for root, most in stores]


def end(data, host, moment):
    """Return when the pause ends that held back a submission at one moment. None means that none is on record.

    A later answer starts a pause of its own. It does not move a time that was already told.
    """
    folders = ((root / digest(host), most) for root, most in _stores(data, True))
    rows = (row for folder, most in folders if folder.exists() for row in _records(folder, most))
    return max((until for row, until in rows if row["finished"] <= moment < until), default=None)


def current(data, *, submissions=False):
    """Return each host's latest unexpired deadline, without changing any file.

    Only the plan of a submission also counts the pauses that other submissions told.
    """
    now = utc_now()
    result = {}

    def include(host, until):
        # Drop an ended pause first. Only then hold its host to the present rules.
        if until > result.get(host, now) and _known(host):
            result[host] = until

    runs = _folder(_folder(Path(data)) / "runs")
    # An older installation may still have active waits. Never rewrite them.
    legacy = runs / "wait.json"
    require(not legacy.is_symlink())
    if legacy.exists():
        previous = load(legacy)
        require(type(previous) is dict)
        ceiling = datetime.fromisoformat(now) + timedelta(seconds=MAX_WAIT_SECONDS)
        for host, until in previous.items():
            require(type(until) is str)
            # These old deadlines have no response timestamp. Ignore implausibly
            # distant ones instead of silently renewing a seven-day wait on every run.
            if datetime.fromisoformat(utc(until)) <= ceiling:
                include(host, until)

    for root, most in _stores(data, submissions):
        for folder in root.iterdir() if root.exists() else ():
            for row, until in _records(folder, most):
                include(row["host"], until)
    if len(result) > MOST_WAITS:
        result = dict(nlargest(MOST_WAITS, result.items(), key=lambda wait: (wait[1], wait[0])))
    return result


def _append(data, row, store):
    runs = _folder(_folder(Path(data), True) / "runs", True)
    root = _folder(runs / store, True)
    folder = _folder(root / digest(row["host"]), True)
    path = folder / (digest(row) + ".json")
    # A temporary file outside the scanned tree keeps incomplete records
    # invisible. Link it once, even when two jobs finish the same observation.
    with NamedTemporaryFile(dir=runs) as temp:
        temp.write(packed(row) + b"\n")
        temp.flush()
        os.fsync(temp.fileno())
        try:
            os.link(temp.name, path)
        except FileExistsError:
            require(packed(load(path, 1024)) == packed(row))


def record(data, readings, *, submitted=None):
    """Append the pauses that servers named with HTTP 429 or 503, including those of imports.

    For an unlisted submission, `submitted` is its address in the catalog's own plan. Only the host of
    that address can tell a pause then. Any other host in the reading is the word of a stranger's file.
    """
    store = "waits" if submitted is None else "submission-waits"
    for reading in readings:
        for doc in reading["documents"]:
            seconds = doc.get("retry_after_seconds")
            if doc["status"] not in (429, 503) or seconds is None:
                continue
            require(type(seconds) is int and 0 <= seconds <= 999999999)
            if seconds == 0:
                continue
            _address(doc["answered"], 8000)
            host = _host(urlsplit(doc["answered"]).hostname)
            if submitted is not None and host != urlsplit(submitted).hostname:
                continue
            row = {"host": host, "finished": doc["finished"], "seconds": seconds}
            _until(row)
            _append(data, row, store)
