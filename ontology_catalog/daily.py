"""Progress of scheduled checks only, committed with the results on the data branch."""

from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import stat

from .keys import valid


def today():
    return datetime.now(timezone.utc).date().isoformat()


def _unique(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("Duplicate field in daily check progress")
    return row


def start(day):
    return {"day": day, "complete": False, "checked": {}, "runs": 0}


# This file can save work. A problem with it must never prevent a check.
_LIMIT = 4 * 1024 * 1024


def _json(path):
    if path.parent.is_symlink() or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError
    with path.open("rb") as stream:
        raw = stream.read(_LIMIT + 1)
    if len(raw) > _LIMIT:
        raise ValueError
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)


def _date(day):
    return isinstance(day, str) and len(day) == 10 and date.fromisoformat(day).isoformat() == day


def _approvals(checked):
    return isinstance(checked, dict) and all(
        valid(key) and isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)
        for key, value in checked.items())


def _read(path):
    # The marker and the daily record describe the same work. Validate both
    # against the same rules, including the batch count and the closed roster.
    saved = _json(path)
    if not isinstance(saved, dict):
        raise ValueError
    if path.name == "scheduled.json":
        if saved.keys() != {"day", "runs", "complete", "total", "covered", "checked", "placed", "skipped"}:
            raise ValueError
        saved["daily_check"] = dict(date=saved.pop("day"), run_count=saved.pop("runs"),
                                    covered=saved.pop("covered"), total=saved.pop("total"),
                                    complete=saved.pop("complete"))
    if saved.keys() != {"daily_check", "checked", "placed", "skipped"}:
        raise ValueError
    totals, placed = saved["daily_check"], saved["placed"]
    checked, skipped = saved["checked"], saved["skipped"]
    if not (isinstance(totals, dict) and totals.keys() == {"date", "covered", "total", "run_count", "complete"}
            and _date(totals["date"]) and isinstance(placed, dict)
            and all(type(totals[k]) is int and totals[k] >= 0 for k in ("covered", "total", "run_count"))
            and _approvals(checked) and totals["covered"] <= min(len(checked), totals["total"])
            and totals["complete"] is (totals["covered"] == totals["total"])
            and all(re.fullmatch("[0-9a-f]{64}", k) and _date(v) and v <= totals["date"]
                    for k, v in placed.items())
            and totals["run_count"] == sum(v == totals["date"] for v in placed.values()) > 0
            and isinstance(skipped, dict)
            and all(placed.get(batch) == totals["date"] and isinstance(reasons, dict)
                    and all(k in checked and v == "same-or-newer-check" for k, v in reasons.items())
                    for batch, reasons in skipped.items())):
        raise ValueError
    return saved


def _recorded(data, name, day):
    try:
        saved = _read(data / "runs" / name)
        if saved["daily_check"]["date"] <= day:
            return saved
    except (OSError, ValueError, RecursionError, OverflowError):
        pass
    return {}


def _records(data, day):
    for name in ("daily.json", "scheduled.json"):
        saved = _recorded(data, name, day)
        if saved:
            yield saved


def summary(data):
    # Only the five totals go in the API. One file suffices for display.
    return max((s["daily_check"] for s in _records(data, today())), key=lambda t: t["date"], default=None)


def already_placed(data, batch):
    return any(batch in s["placed"] for s in _records(data, today()))


def progress(data, only="", *, log=None):
    # A manual or single-listing check neither counts for the day nor waits for it.
    if os.getenv("GITHUB_EVENT_NAME") != "schedule" or only:
        return None
    day = today()
    if os.getenv("DAILY_GATE", "success") != "success":
        return start(day)
    try:
        row = _read(Path(data) / "runs" / "scheduled.json")
    except FileNotFoundError:
        reason = "No scheduled progress file."
    except OSError:
        reason = "Cannot read the scheduled progress file."
    except (ValueError, RecursionError, OverflowError):
        reason = "Invalid scheduled progress file."
    else:
        totals = row["daily_check"]
        if totals["date"] < day:
            return start(day)
        if totals["date"] > day:
            reason = "The scheduled progress file is dated in the future."
        else:
            # Skipping a request needs both records, even though the writer
            # can recover credit from either after a full check.
            if row == _recorded(data, "daily.json", day):
                return dict(day=day, runs=totals["run_count"], complete=totals["complete"], checked=row["checked"])
            reason = "Scheduled progress and the recorded daily totals disagree."
    if log:
        log(reason + " Checking all listings.")
    return start(day)


def remaining(items, state):
    if state is None:
        return items
    if state["complete"]:
        return []
    return [i for i in items if state["checked"].get(i["ref"]) != i["listed"]]


def record(data, state, items, checked, batch, overtaken=()):
    from .files import save

    # Keep yesterday's batch identities for replays across midnight. Count a
    # batch just once, even when both records survived.
    day = date.fromisoformat(state["day"])
    saved = list(_records(data, state["day"]))
    placed = {key: when for row in saved for key, when in row["placed"].items()
              if 0 <= (day - date.fromisoformat(when)).days <= 1}
    placed[batch] = state["day"]
    state["runs"] = sum(v == state["day"] for v in placed.values())
    current = [s for s in saved if s["daily_check"]["date"] == state["day"]]
    skipped = {key: reasons for s in current for key, reasons in s["skipped"].items()}
    if overtaken:
        skipped[batch] = dict.fromkeys(overtaken, "same-or-newer-check")

    # Retain withdrawn approvals for same-day restoration. For an active
    # listing only credit for its current approval counts.
    approvals = {i["ref"]: i["listed"] for i in items}
    earned = {}
    for row in current:
        for key, approval in row["checked"].items():
            if key not in earned or approvals.get(key) == approval:
                earned[key] = approval
    earned.update({key: approvals[key] for key in checked})
    state["checked"] = earned
    closed = next((s["daily_check"] for s in current if s["daily_check"]["complete"]), None)
    if closed:
        covered = total = closed["total"]
    else:
        total = len(approvals)
        covered = sum(earned.get(key) == value for key, value in approvals.items())
    state["complete"] = covered == total
    totals = dict(date=state["day"], covered=covered, total=total,
                  run_count=state["runs"], complete=state["complete"])
    daily = dict(daily_check=totals, placed=placed, checked=earned, skipped=skipped)
    marker = dict(state, covered=covered, total=total, placed=placed, skipped=skipped)
    # The writer commits the tree as a unit. A bad path must not prevent
    # saving the other file or placing any result.
    ok = True
    for name, value in (("daily.json", daily), ("scheduled.json", marker)):
        path = data / "runs" / name
        try:
            if path.is_symlink() or path.exists() and not path.is_file():
                ok = False
                continue
            save(path, value)
        except (OSError, ValueError):
            ok = False
    return ok


def gate(data):
    # Standard library and keys.py only. A completed day needs no tool installation.
    state = progress(data, os.getenv("ONLY", ""), log=print)
    if state and state["complete"]:
        print("The scheduled check for " + state["day"] + " UTC is already recorded. Nothing to check.")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print("done=true", file=output)


if __name__ == "__main__":
    gate(Path("data"))
