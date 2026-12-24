#!/usr/bin/env python3
"""Data freshness: the single implementation of the stale-data rule (DATAOPS-3, 08-dataops.md 4.3 and 4.4).

Pure stdlib. The ledger of game updates is `data/game-updates.json` (hand-maintained from the official release
notes; an entry without a verified `notes_url` is not added). `freshness()` is a pure function of the data
version, the ledger and a date; nothing here reads a clock except the CLI default.

    python3 service/freshness.py [--today YYYY-MM-DD]     print the freshness of this checkout as JSON

Rules, evaluated in this order:
  1. latest = the last ledger entry with date <= today; data_update = data_version["game_update"].
  2. behind: latest.number > data_update (tuple of ints) AND today - latest.date >= 7 days. days = today - latest.date.
  3. old: not behind and today - refreshed_on > 30 days. days = today - refreshed_on.
  4. otherwise fresh.
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER_REL = "data/game-updates.json"
VERSION_REL = "data/DATA-VERSION.json"
SCHEMA = 1
BEHIND_AFTER_DAYS = 7      # a game update older than this, not yet in the data, makes the state "behind"
OLD_AFTER_DAYS = 30        # data refreshed more than this many days ago is "old"
NUMBER_RE = re.compile(r"^[0-9]+(\.[0-9]+)*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+\.[A-Za-z]{2,}(/\S*)?$")


class LedgerError(Exception):
    """User-facing failure; the message ends with a 'Fix:' sentence."""


def number_key(number: str) -> tuple:
    """'82.0.1' -> (82, 0, 1). Compared as tuples of ints; trailing zeros are significant only by length
    ('82' < '82.0.1'), which matches how the game names its patches."""
    if not isinstance(number, str) or not NUMBER_RE.match(number):
        raise LedgerError(f"{number!r} is not a dot-separated integer update number. Fix: write it like 82.0.1.")
    return tuple(int(p) for p in number.split("."))


def parse_date(value, what: str = "date") -> datetime.date:
    if not isinstance(value, str) or not DATE_RE.match(value):
        raise LedgerError(f"{what} {value!r} is not an ISO date. Fix: write YYYY-MM-DD.")
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        raise LedgerError(f"{what} {value!r} is not a real date. Fix: write YYYY-MM-DD.") from None


def validate_updates(updates) -> list[dict]:
    """Return the ledger entries when well formed: numbers valid and unique, dates ISO, sorted by date
    (non-decreasing, and the number never goes backwards), notes_url a public https URL. Raise LedgerError otherwise."""
    if not isinstance(updates, list) or not updates:
        raise LedgerError("the ledger has no entries. Fix: add at least one entry with number, date and notes_url.")
    seen, prev_date, prev_key = set(), None, None
    for i, e in enumerate(updates):
        if not isinstance(e, dict):
            raise LedgerError(f"entry {i} is not an object. Fix: use {{\"number\", \"date\", \"notes_url\", \"note\"}}.")
        for k in ("number", "date", "notes_url"):
            if k not in e:
                raise LedgerError(f"entry {i} lacks {k!r}. Fix: add it (nobody invents a notes_url: no verified URL, no entry).")
        key = number_key(e["number"])
        d = parse_date(e["date"], f"entry {i} date")
        if e["number"] in seen:
            raise LedgerError(f"duplicate update number {e['number']!r}. Fix: keep one entry per number.")
        seen.add(e["number"])
        if not isinstance(e["notes_url"], str) or not URL_RE.match(e["notes_url"]):
            raise LedgerError(f"entry {e['number']!r} has no public https notes_url. Fix: use the official release notes URL.")
        if prev_date is not None and (d < prev_date or key < prev_key):
            raise LedgerError(f"entry {e['number']!r} is out of order (sorted by date, numbers increasing). "
                              "Fix: sort the entries by date.")
        prev_date, prev_key = d, key
    return updates


def load_updates(root: Path = ROOT) -> list[dict]:
    p = root / LEDGER_REL
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except OSError:
        raise LedgerError(f"{p} is missing. Fix: restore data/game-updates.json from git.") from None
    except json.JSONDecodeError as e:
        raise LedgerError(f"{p} is not valid JSON ({e}). Fix: repair the file.") from None
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        raise LedgerError(f"{p} has no schema {SCHEMA}. Fix: start the file with {{\"schema\": {SCHEMA}, \"updates\": [...]}}.")
    return validate_updates(raw.get("updates"))


def latest_on_or_before(updates: list[dict], day: datetime.date) -> dict | None:
    """The last entry (by date, then by number) with date <= day; None when the ledger starts later."""
    ok = [e for e in validate_updates(updates) if parse_date(e["date"]) <= day]
    return max(ok, key=lambda e: (e["date"], number_key(e["number"]))) if ok else None


def freshness(data_version: dict, updates: list[dict], today: datetime.date) -> dict:
    """-> {"state": "fresh"|"behind"|"old", "days": int|None, "latest_update": {...}|None,
           "data_update": str, "refreshed_on": str}"""
    latest = latest_on_or_before(updates, today)
    data_update = str(data_version["game_update"])
    refreshed = parse_date(data_version["refreshed_on"], "refreshed_on")
    state, days = "fresh", None
    if latest is not None:
        age = (today - parse_date(latest["date"])).days
        if number_key(latest["number"]) > number_key(data_update) and age >= BEHIND_AFTER_DAYS:
            state, days = "behind", age
    if state == "fresh":
        since = (today - refreshed).days
        if since > OLD_AFTER_DAYS:
            state, days = "old", since
    return {"state": state, "days": days, "latest_update": dict(latest) if latest else None,
            "data_update": data_update, "refreshed_on": data_version["refreshed_on"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--today", help="ISO date to evaluate at (default: today, UTC)")
    ap.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    root = Path(a.root)
    try:
        today = parse_date(a.today) if a.today else datetime.datetime.now(datetime.timezone.utc).date()
        try:
            dv = json.loads((root / VERSION_REL).read_text(encoding="utf-8"))
            dv["game_update"], dv["refreshed_on"]
        except (OSError, ValueError, KeyError):
            raise LedgerError(f"{root / VERSION_REL} is missing or lacks game_update or refreshed_on. "
                              "Fix: python3 tools/update_data.py --refresh-version.") from None
        print(json.dumps(freshness(dv, load_updates(root), today), indent=1))
        return 0
    except LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
