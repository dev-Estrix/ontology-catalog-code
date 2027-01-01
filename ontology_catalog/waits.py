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

# One reading can name a hundred hosts. Keep the waits of the first few, so that no submission fills the later plans.
MOST_HOSTS = 4
# A plan names every host that waits. This many take less than a quarter of the largest plan.
MOST_WAITS = 50_000


def _host(name):
    # Check the name using the transport's rules without making a request.
    require(type(name) is str and len(name) <= 253)
    url = "https://" + name
    require(check_address(url) is None and urlsplit(url).hostname == name)
    return name


def _until(row):
    require(type(row) is dict and row.keys() == {"host", "finished", "seconds"})
    _host(row["host"])
    require(type(row["finished"]) is str)
    end = datetime.fromisoformat(utc(row["finished"]))
    delay = row["seconds"]
    require(type(delay) is int and 1 <= delay <= 999999999)
    try:
        return (end + timedelta(seconds=min(delay, MAX_WAIT_SECONDS))).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OverflowError:
        raise ValueError("Invalid waiting period") from None


def _folder(path, create=False):
    require(not path.is_symlink())
    if create:
        path.mkdir(exist_ok=True)
    require(not path.exists() or path.is_dir())
    return path


def current(data):
    """Return each host's latest unexpired deadline, without changing any file."""
    now = utc_now()
    result = {}

    def include(host, until):
        if until > now:
            result[host] = max(result.get(host, ""), until)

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
            _host(host)
            # These old deadlines have no response timestamp. Ignore implausibly
            # distant ones instead of silently renewing a seven-day wait on every run.
            if datetime.fromisoformat(utc(until)) <= ceiling:
                include(host, until)

    root = _folder(runs / "waits")
    if root.exists():
        for folder in root.iterdir():
            require(re.fullmatch("[0-9a-f]{64}", folder.name))
            for path in _folder(folder).iterdir():
                row = load(path, 1024)
                until = _until(row)
                require(folder.name == digest(row["host"]) and path.name == digest(row) + ".json")
                include(row["host"], until)
    if len(result) > MOST_WAITS:
        result = dict(nlargest(MOST_WAITS, result.items(), key=lambda wait: (wait[1], wait[0])))
    return result


def _append(data, row):
    runs = _folder(_folder(Path(data), True) / "runs", True)
    root = _folder(runs / "waits", True)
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


def record(data, readings):
    """Append explicit HTTP 429 waits from the checked readings, including imports."""
    for reading in readings:
        docs, hosts = reading["documents"], set()
        # Every later check asks the submission's own host first. Always keep its wait, and never count it.
        own = {urlsplit(docs[0].get(field) or "").hostname for field in ("asked", "answered")} if docs else set()
        for doc in docs:
            seconds = doc.get("retry_after_seconds")
            if doc["status"] != 429 or seconds is None:
                continue
            require(type(seconds) is int and 0 <= seconds <= 999999999)
            if seconds == 0:
                continue
            _address(doc["answered"], 8000)
            host = urlsplit(doc["answered"]).hostname
            if host not in (own | hosts) and len(hosts) == MOST_HOSTS:
                continue
            hosts |= {host} - own
            row = {"host": host,
                   "finished": doc["finished"], "seconds": seconds}
            _until(row)
            _append(data, row)
