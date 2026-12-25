#!/usr/bin/env python3
"""Check one shares-store backup file and print its row counts as one JSON line. Stdlib only, read-only.

    python3 -I infra/backup/verify_backup.py <store-YYYYMMDD.db>

Passes when: the file opens read-only, ``PRAGMA integrity_check`` is ``ok``, the expected tables exist, and the ``cache`` and ``handles``
tables are EMPTY (they hold uploads that were never shared; a backup must never contain them). Exit 0 pass, 1 fail (with a ``Fix:`` line).
"""
import json
import sqlite3
import sys

EXPECTED = ("results", "tombstones", "counters", "cache", "handles")
OPTIONAL = ("links",)                  # counted when there: a backup made before short links has no such table and stays good
MUST_BE_EMPTY = ("cache", "handles")


def verify(path: str) -> dict:
    """Return the row counts; raise ValueError(message, fix) style tuple via ``Problem`` on any failure."""
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise Problem(f"cannot open the backup: {exc}", "check the path and that the file is a SQLite database")
    try:
        try:
            check = con.execute("PRAGMA integrity_check").fetchone()[0]
        except sqlite3.Error as exc:
            raise Problem(f"not a readable database: {exc}", "use another backup file")
        if check != "ok":
            raise Problem("integrity_check did not return ok", "use the previous backup")
        have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = [t for t in EXPECTED if t not in have]
        if missing:
            raise Problem(f"tables missing: {', '.join(missing)}", "this is not a gateway store backup")
        counts = {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in EXPECTED + tuple(t for t in OPTIONAL if t in have)}
        full = [t for t in MUST_BE_EMPTY if counts[t]]
        if full:
            raise Problem(f"table(s) {', '.join(full)} are not empty: the file holds uploads that were never shared",
                          "do not keep or restore this file; delete it and run a new backup with gateway/backup.py")
        return counts
    finally:
        con.close()


class Problem(Exception):
    def __init__(self, message: str, fix: str):
        super().__init__(message)
        self.message, self.fix = message, fix


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        sys.stderr.write("error usage: verify_backup.py <backup file>\nFix: pass exactly one backup file.\n")
        return 2
    try:
        counts = verify(argv[0])
    except Problem as exc:
        sys.stderr.write(f"error {exc.message}\nFix: {exc.fix}\n")
        return 1
    print(json.dumps(counts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
