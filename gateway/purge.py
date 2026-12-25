"""Maintenance entry script: daily purge and takedown by id (03-api.md 5.6, SAFE-2 code side).

    python3 -I /srv/hearthgauge/current/gateway/purge.py                      # daily timer: TTL purge of cache, handles, shares, short links, tombstones
    python3 -I .../gateway/purge.py --share ID [--share ID ...]          # takedown: hard-delete these shares at once (404 afterwards)
    python3 -I .../gateway/purge.py --share ID --with-source             # also the source report: its handles and report cache row (and the comparison cache)
    python3 -I .../gateway/purge.py --handle ID                          # takedown by handle id (its share too)
    python3 -I .../gateway/purge.py --link ID [--link ID ...]            # takedown of short links by id (404 afterwards)
    python3 -I .../gateway/purge.py --pause read_only|kill [--share ...] # first set the pause flag (quick removal), then purge; alone: pause only
    python3 -I .../gateway/purge.py --answer ID [--answer ID ...]        # takedown of player answers by id (the row and the answers it replaced are erased)
    python3 -I .../gateway/purge.py --nick NAME                          # takedown of every answer and report of a nickname (exact, any case)

The daily purge also erases the visitor tag of player answers older than 90 days (``answers.db``, ``HEARTHGAUGE_ANSWERS_DB``; skipped when the file does not exist).
Reads ``HEARTHGAUGE_DB``, ``HEARTHGAUGE_RELEASE_DIR`` (the daily purge needs the current release id) and ``HEARTHGAUGE_FLAGS_DIR``. Prints one JSON line with
counts on stdout and never the content of a row. Every takedown or pause also writes ONE audit line on stderr (journald): time, action, a short
SHA-256 prefix of each id, counts. It holds no address, no file name, no build or character name and no free text (nobody types a reason or a
requester here). A share can still sit in the Cloudflare edge cache for up to 300 s after a purge (decision D8); the daily backup copies
are removed by the backup retention (14 days), not here.

Exit codes: 0 done, 1 an id was not found, 2 bad arguments, 73 flag directory not writable, 78 store or release missing.
"""
import hashlib
import json
import os
import re
import sys
import time

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

SHARE_RE = re.compile(r"^[a-z2-7]{12}$")
HANDLE_RE = re.compile(r"^[a-z2-7]{26}$")
LINK_RE = re.compile(r"^[a-z2-7]{10}$")
ANSWER_RE = re.compile(r"^a_[a-z2-7]{20}$")
NICK_RE = re.compile(r"^[A-Za-z0-9 _.\-]{2,24}$")
PAUSE_FLAGS = ("read_only", "kill")
USAGE = ("use --share ID, --handle ID, --link ID, --with-source, --answer ID, --nick NAME, --pause read_only|kill, --db PATH, --answers-db PATH, "
         "or no arguments for the daily purge")


def id_tag(value: str) -> str:
    """A short, non-reversible tag of an id for the audit line (ids are random and carry no personal data; the tag is a habit, not a need)."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def audit(**fields) -> None:
    line = {"ts": int(time.time()), "event": "takedown_audit"}
    line.update(fields)
    sys.stderr.write(json.dumps(line, sort_keys=True, separators=(",", ":")) + "\n")
    sys.stderr.flush()


def takedown_shares(store, share_ids, with_source: bool) -> dict:
    """Remove each share; with ``with_source`` also the source handles, their report cache rows and the comparison cache.
    -> ``{"shares": {id: bool}, "source": {...counts...}}``. The handles are read BEFORE the share is removed (removal unlinks them)."""
    keys, out, unknown = [], {}, []
    for sid in share_ids:
        found = [h["key"] for h in store.handles_of_share(sid)]
        if with_source and not found:
            unknown.append(sid)          # handles live 24 h: an older share cannot be matched to its report cache row
        keys += found
        out[sid] = store.purge_share(sid)
    source = store.purge_source(keys, comparisons=True) if (with_source and share_ids) else None
    if source is not None and unknown:
        source = dict(source, source_unknown=len(unknown))
        sys.stderr.write(f"warning source_unknown for {len(unknown)} share(s): no live handle, so the report cache row could not be found\n"
                         "Fix: the row expires by itself within 7 days; to remove it now, purge by --handle if the handle is known.\n")
    return {"shares": out, "source": source}


def _parse_args(argv: list):
    """``(shares, handles, pause, with_source, db, answers, nicks, answers_db, links)`` of the command line, or the exit code (int) after writing the error to stderr."""
    shares, handles, pause, with_source = [], [], None, False
    answers, nicks, links = [], [], []
    db = os.environ.get("HEARTHGAUGE_DB", "/var/lib/hearthgauge/store.db")
    answers_db = os.environ.get("HEARTHGAUGE_ANSWERS_DB", "/var/lib/hearthgauge/answers.db")
    it = iter(argv)
    for a in it:
        if a == "--with-source":
            with_source = True
        elif a in ("--share", "--handle", "--link", "--db", "--pause", "--answer", "--nick", "--answers-db"):
            try:
                v = next(it)
            except StopIteration:
                sys.stderr.write(f"error {a} needs a value\nFix: pass the value after {a}.\n")
                return 2
            if a == "--share" and SHARE_RE.fullmatch(v):
                shares.append(v)
            elif a == "--handle" and HANDLE_RE.fullmatch(v):
                handles.append(v)
            elif a == "--link" and LINK_RE.fullmatch(v):
                links.append(v)
            elif a == "--answer" and ANSWER_RE.fullmatch(v):
                answers.append(v)
            elif a == "--nick" and NICK_RE.fullmatch(v):
                nicks.append(v)
            elif a == "--db":
                db = v
            elif a == "--answers-db":
                answers_db = v
            elif a == "--pause" and v in PAUSE_FLAGS:
                pause = v
            else:
                sys.stderr.write(f"error the value of {a} is not valid\nFix: a share id has 12 characters, a short link id 10, a handle id 26 (lower case a-z and 2-7), an answer id is a_ and 20 of those; a nickname has 2 to 24 letters, digits, spaces, dots, dashes or underscores; --pause takes read_only or kill.\n")
                return 2
        else:
            sys.stderr.write(f"error unknown argument {a!r}\nFix: {USAGE}.\n")
            return 2
    if with_source and not shares:
        sys.stderr.write("error --with-source needs --share\nFix: add --share ID (a handle takedown already removes its report row).\n")
        return 2
    return shares, handles, pause, with_source, db, answers, nicks, answers_db, links


def _takedown_answers(path: str, ids: list, nicks: list) -> int:
    """Erase player answers by id and by nickname; one JSON line of counts (never a row), one audit line. Exit 0 when each id was found, 1 otherwise, 78 without a file."""
    from gateway.answers import AnswersStore
    if not os.path.exists(path):
        sys.stderr.write("error the answers file does not exist\nFix: check HEARTHGAUGE_ANSWERS_DB (or --answers-db).\n")
        return 78
    store = AnswersStore(path)
    try:
        found = {}
        for i in ids:
            known = store.conn().execute("SELECT 1 FROM answers WHERE id=?", (i,)).fetchone() is not None
            found[i] = store.erase([i]) if known else 0
        by_nick = {n: store.erase_nick(n) for n in nicks}
        store.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        store.close()
    audit(action="takedown_answers", answers=[id_tag(i) for i in ids], nicks=[id_tag(n.lower()) for n in nicks],
          erased=sum(found.values()) + sum(by_nick.values()), not_found=sum(1 for v in found.values() if not v))
    print(json.dumps({"answers": found, "nicks": by_nick}, sort_keys=True))
    return 0 if all(found.values()) else 1


def _takedown(store, shares: list, handles: list, pause, with_source: bool, links: list) -> int:
    """Purge the given shares, handles and short links, audit it, print the JSON result; exit code 0 when everything was found, else 1."""
    res = takedown_shares(store, shares, with_source) if shares else {"shares": {}, "source": None}
    out = {"shares": res["shares"], "handles": {h: store.purge_handle(h) for h in handles}}
    if links:
        out["links"] = {i: store.purge_link(i) for i in links}
    if res["source"] is not None:
        out["source"] = res["source"]
    if pause:
        out["pause"] = pause
    found = [v for kind in ("shares", "handles", "links") for v in out.get(kind, {}).values()]
    audit(action="takedown", shares=[id_tag(s) for s in shares], handles=[id_tag(h) for h in handles], with_source=with_source,
          removed=sum(bool(v) for v in found), not_found=sum(not v for v in found), source=res["source"], **({"links": [id_tag(i) for i in links]} if links else {}))
    print(json.dumps(out, sort_keys=True))
    return 0 if all(found) else 1


def main(argv=None) -> int:
    from gateway.config import ConfigError, load_release
    from gateway.flags import Flags
    from gateway.store import Store

    argv = list(sys.argv[1:] if argv is None else argv)
    parsed = _parse_args(argv)
    if isinstance(parsed, int):
        return parsed
    shares, handles, pause, with_source, db, answers, nicks, answers_db, links = parsed

    if pause:                                     # quick removal first: nothing new is computed or shared while we purge
        try:
            Flags(os.environ.get("HEARTHGAUGE_FLAGS_DIR", "/etc/hearthgauge/flags") or "/etc/hearthgauge/flags").set(pause)
        except OSError as exc:
            sys.stderr.write(f"error the flag directory is not writable ({exc.__class__.__name__})\nFix: run as the ops user and check HEARTHGAUGE_FLAGS_DIR.\n")
            return 73
        audit(action="pause", flag=pause)
        if not (shares or handles or links or answers or nicks):
            print(json.dumps({"pause": pause}, sort_keys=True))
            return 0

    code = 0
    if answers or nicks:
        code = _takedown_answers(answers_db, answers, nicks)
        if not (shares or handles or links):
            return code
    if not os.path.exists(db):
        sys.stderr.write("error the store file does not exist\nFix: check HEARTHGAUGE_DB.\n")
        return 78
    store = Store(db)
    if shares or handles or links:
        return _takedown(store, shares, handles, pause, with_source, links) or code
    try:
        release = load_release(os.environ.get("HEARTHGAUGE_RELEASE_DIR", "/srv/hearthgauge/current"))
    except ConfigError as exc:
        sys.stderr.write(f"error {exc}\n")
        return 78
    out = store.purge(release.release_id)
    if os.path.exists(answers_db):               # a fault here must not undo the shares purge above
        from gateway.answers import AnswersStore
        answers_store = AnswersStore(answers_db)
        try:
            out["answers"] = answers_store.purge()
        except Exception as exc:  # noqa: BLE001 - CLI boundary: report the class, keep the exit code of the shares purge
            sys.stderr.write(f"error the answers purge failed ({exc.__class__.__name__})\nFix: check the disk space and the file HEARTHGAUGE_ANSWERS_DB.\n")
            print(json.dumps(out, sort_keys=True))
            return 1
        finally:
            answers_store.close()
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
