"""Read-only export of player answers for the review tool (an owner command run over SSH; there is no HTTP route for it).

    python3 -I /srv/hearthgauge/current/gateway/answers_export.py --since 2026-12-01 [--db /var/lib/hearthgauge/answers.db]

Prints one JSON object per line, oldest first, for the live and the replaced answers and reports received on or after the day of ``--since`` (an ISO date or
date-time, UTC). Each line holds only: ``id``, ``day`` (the day received), ``kind``, ``question``, ``version``, ``value``, ``how``, ``context``, ``figure``,
``stat``, ``expected``, ``build``, ``note``, ``nick``, ``tag`` (the keyed hash, ``null`` after 90 days), ``data_version`` (the game data version) and ``state``.
Text is written with ASCII escapes, so a note can never put a raw control or direction character on a terminal. The file is opened read only (``mode=ro``,
``query_only``): the command changes nothing. Reads ``HEARTHGAUGE_ANSWERS_DB`` when ``--db`` is not given.

Exit codes: 0 done, 2 bad arguments, 78 the file is missing or is not an answers file, 1 a read fault.
"""
import datetime
import json
import os
import sqlite3
import sys
import urllib.parse

sys.dont_write_bytecode = True

COLUMNS = ("id", "day", "kind", "question", "version", "value_json", "how", "context_json", "figure", "stat", "expected", "build_json", "note", "nick", "tag",
           "data_version", "state")
USAGE = "usage: answers_export.py --since <ISO date or date-time> [--db PATH]"


def fail(code: int, message: str, fix: str) -> int:
    sys.stderr.write(f"error {message}\nFix: {fix}\n")
    return code


def parse_since(text: str) -> str:
    """The UTC day (``YYYY-MM-DD``) of an ISO date or date-time."""
    value = text.strip()
    if value.endswith(("Z", "z")):
        value = value[:-1] + "+00:00"
    parsed = datetime.datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(datetime.timezone.utc)
    return parsed.date().isoformat()


def open_read_only(path: str) -> sqlite3.Connection:
    """A connection that cannot write: ``mode=ro`` and ``query_only``."""
    conn = sqlite3.connect("file:" + urllib.parse.quote(os.path.abspath(path)) + "?mode=ro", uri=True, timeout=10.0)
    conn.execute("PRAGMA query_only=ON")
    return conn


def _loads(text):
    return None if text is None else json.loads(text)


def rows(conn: sqlite3.Connection, since_day: str):
    """Yield one dict per live or replaced row of ``since_day`` or later, oldest first."""
    cur = conn.execute("SELECT " + ",".join(COLUMNS) + " FROM answers WHERE day>=? AND state IN ('live','replaced') ORDER BY seq", (since_day,))
    for r in cur:
        d = dict(zip(COLUMNS, r))
        d["value"] = _loads(d.pop("value_json"))
        d["context"] = _loads(d.pop("context_json"))
        d["build"] = _loads(d.pop("build_json"))
        yield d


def main(argv=None, env=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    env = os.environ if env is None else env
    since, db = None, env.get("HEARTHGAUGE_ANSWERS_DB", "/var/lib/hearthgauge/answers.db")
    it = iter(argv)
    for a in it:
        if a in ("--since", "--db"):
            try:
                v = next(it)
            except StopIteration:
                return fail(2, f"{a} needs a value", USAGE)
            if a == "--since":
                since = v
            else:
                db = v
        else:
            return fail(2, f"unknown argument {a!r}", USAGE)
    if since is None:
        return fail(2, "--since is required", USAGE)
    try:
        day = parse_since(since)
    except ValueError:
        return fail(2, "--since is not an ISO date or date-time", "use for example 2026-12-01 or 2026-12-01T00:00:00Z")
    if not os.path.exists(db):
        return fail(78, "the answers file does not exist", "check HEARTHGAUGE_ANSWERS_DB or pass --db; no answer has been stored yet if the file was never created")
    try:
        conn = open_read_only(db)
    except sqlite3.Error:
        return fail(78, "the answers file cannot be opened read only", "run as the ddoapi user (sudo -u ddoapi) and check the path")
    try:
        out = sys.stdout
        for d in rows(conn, day):
            out.write(json.dumps(d, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n")
        out.flush()
    except sqlite3.Error as exc:
        return fail(1, f"the answers file could not be read ({exc.__class__.__name__})", "check that the file is an answers.db of this release")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
