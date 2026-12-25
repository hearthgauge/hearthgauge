"""SQLite store of the gateway (03-api.md 5.6, 5.7): cache, handles, shares (results), short links, tombstones, daily counters, purge.

WAL, one connection per thread, migrations by ``PRAGMA user_version``. Time is always passed in (``now``) so tests need no sleeping.
Stdlib only, no engine import. Nothing here logs; counters hold no IP and no build hash.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sqlite3
import threading
import time
from typing import Optional

from .spool import new_handle_id
import contextlib

SCHEMA_VERSION = 2       # 2: the table of short links. A release that knows only 1 opens the file as it is and never touches that table (rollback).
CACHE_TTL_S = 7 * 86400
COMPARE_TTL_S = 7 * 86400
OLD_RELEASE_TTL_S = 86400
HANDLE_TTL_S = 86400
SHARE_TTL_S = 90 * 86400
TOMBSTONE_TTL_S = 30 * 86400
LAST_VIEW_THROTTLE_S = 86400
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")


def day_of(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now))


def version_text(value) -> str:
    """A version that may be a dict (``data_version``) as a stable string for keys and rows."""
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def report_key(build: bytes, canonical_options: str, engine_version, data_version, schema_version, release_id: str) -> str:
    """5.7: sha256 over the bytes, the canonical options and the four versions. Internal only: no endpoint accepts or returns it."""
    h = hashlib.sha256()
    for part in (b"report", build, canonical_options.encode(), version_text(engine_version).encode(), version_text(data_version).encode(),
                 version_text(schema_version).encode(), release_id.encode()):
        h.update(part)
        h.update(b"\0")
    return h.hexdigest()


def compare_key(key_a: str, key_b: str, release_id: str) -> str:
    return hashlib.sha256(b"compare\0" + key_a.encode() + b"\0" + key_b.encode() + b"\0" + release_id.encode()).hexdigest()


def share_cache_key(share_id: str, release_id: str) -> str:
    """Key of the cache row a share gets on demand so it can be compared (kind ``report``, same release)."""
    return hashlib.sha256(b"share\0" + share_id.encode() + b"\0" + release_id.encode()).hexdigest()


def new_share_id() -> str:
    return base64.b32encode(os.urandom(8)).decode("ascii").rstrip("=").lower()[:12]


def new_link_id() -> str:
    return base64.b32encode(os.urandom(7)).decode("ascii")[:10].lower()


def new_delete_token() -> str:
    return base64.b32encode(os.urandom(16)).decode("ascii").rstrip("=").lower()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


class Store:
    def __init__(self, path: str):
        self.path = path
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        self._local = threading.local()
        self._init_lock = threading.Lock()
        self.migrate()

    # ------------------------------------------------------------------ connections
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA busy_timeout=5000")
            c.execute("PRAGMA foreign_keys=ON")
            self._local.c = c
        return c

    def close(self) -> None:
        c = getattr(self._local, "c", None)
        if c is not None:
            c.close()
            self._local.c = None

    def migrate(self) -> None:
        with self._init_lock:
            c = self.conn()
            version = c.execute("PRAGMA user_version").fetchone()[0]
            if version < SCHEMA_VERSION:
                with open(SCHEMA_PATH, "r", encoding="utf-8") as fh:
                    c.executescript(fh.read())
                c.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def ping(self) -> bool:
        try:
            return self.conn().execute("SELECT 1").fetchone()[0] == 1
        except sqlite3.Error:
            return False

    # ------------------------------------------------------------------ counters
    def incr(self, key: str, n: int = 1, now: Optional[float] = None) -> None:
        day = day_of(time.time() if now is None else now)
        self.conn().execute("INSERT INTO counters(day,key,n) VALUES(?,?,?) ON CONFLICT(day,key) DO UPDATE SET n=n+excluded.n", (day, key, int(n)))

    def counter(self, key: str, day: Optional[str] = None, now: Optional[float] = None) -> int:
        day = day or day_of(time.time() if now is None else now)
        row = self.conn().execute("SELECT n FROM counters WHERE day=? AND key=?", (day, key)).fetchone()
        return row[0] if row else 0

    def counters(self, days: int = 7, now: Optional[float] = None) -> dict:
        now = time.time() if now is None else now
        first = day_of(now - (days - 1) * 86400)
        out: dict = {}
        for day, key, n in self.conn().execute("SELECT day,key,n FROM counters WHERE day>=? ORDER BY day,key", (first,)):
            out.setdefault(day, {})[key] = n
        return out

    # ------------------------------------------------------------------ cache
    def cache_get(self, key: str, release_id: Optional[str] = None, now: Optional[float] = None, ttl: int = CACHE_TTL_S) -> Optional[dict]:
        now = time.time() if now is None else now
        row = self.conn().execute("SELECT kind,release_id,payload,created FROM cache WHERE key=?", (key,)).fetchone()
        if row is None or now - row[3] > ttl or (release_id is not None and row[1] != release_id):
            return None
        return {"kind": row[0], "release_id": row[1], "payload": json.loads(row[2]), "created": row[3]}

    def cache_put(self, key: str, kind: str, release_id: str, payload: dict, now: Optional[float] = None) -> None:
        now = int(time.time() if now is None else now)
        text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        self.conn().execute("INSERT INTO cache(key,kind,release_id,payload,created) VALUES(?,?,?,?,?) "
                            "ON CONFLICT(key) DO UPDATE SET kind=excluded.kind, release_id=excluded.release_id, payload=excluded.payload, created=excluded.created",
                            (key, kind, release_id, text, now))

    # ------------------------------------------------------------------ handles
    def handle_mint(self, key: str, now: Optional[float] = None) -> str:
        hid = new_handle_id()
        self.conn().execute("INSERT INTO handles(id,key,created) VALUES(?,?,?)", (hid, key, int(time.time() if now is None else now)))
        return hid

    def handle_get(self, handle_id: str) -> Optional[dict]:
        row = self.conn().execute("SELECT id,key,created,share_id FROM handles WHERE id=?", (handle_id,)).fetchone()
        return None if row is None else {"id": row[0], "key": row[1], "created": row[2], "share_id": row[3]}

    # ------------------------------------------------------------------ shares
    def result_count(self) -> int:
        return self.conn().execute("SELECT COUNT(*) FROM results").fetchone()[0]

    def share_create(self, handle_id: str, report_copy: dict, release_id: str, versions: dict, now: Optional[float] = None) -> Optional[tuple]:
        """-> ``(share_id, delete_token)`` for a new share, or ``None`` when the handle already has one (caller reads ``handle_get``)."""
        now = int(time.time() if now is None else now)
        share_id, token = new_share_id(), new_delete_token()
        c = self.conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            cur = c.execute("UPDATE handles SET share_id=? WHERE id=? AND share_id IS NULL", (share_id, handle_id))
            if cur.rowcount != 1:
                c.execute("ROLLBACK")
                return None
            c.execute("INSERT INTO results(share_id,release_id,report_json,engine_version,data_version,schema_version,created,last_view,delete_token_hash) "
                      "VALUES(?,?,?,?,?,?,?,?,?)",
                      (share_id, release_id, json.dumps(report_copy, separators=(",", ":"), ensure_ascii=False),
                       version_text(versions.get("engine_version")), version_text(versions.get("data_version")),
                       version_text(versions.get("schema_version")), now, now, token_hash(token)))
            c.execute("COMMIT")
        except BaseException:
            with contextlib.suppress(sqlite3.Error):
                c.execute("ROLLBACK")
            raise
        return share_id, token

    def share_get(self, share_id: str, now: Optional[float] = None, touch: bool = True) -> Optional[dict]:
        now = int(time.time() if now is None else now)
        c = self.conn()
        row = c.execute("SELECT share_id,release_id,report_json,engine_version,data_version,schema_version,created,last_view FROM results WHERE share_id=?",
                        (share_id,)).fetchone()
        if row is None:
            return None
        if touch and now - row[7] > LAST_VIEW_THROTTLE_S:      # at most one write a day per share
            c.execute("UPDATE results SET last_view=? WHERE share_id=?", (now, share_id))
        return {"share_id": row[0], "release_id": row[1], "report": json.loads(row[2]), "engine_version": row[3], "data_version": row[4],
                "schema_version": row[5], "created": row[6], "last_view": row[7]}

    def tombstone(self, share_id: str) -> Optional[dict]:
        row = self.conn().execute("SELECT removed,reason FROM tombstones WHERE share_id=?", (share_id,)).fetchone()
        return None if row is None else {"removed": row[0], "reason": row[1]}

    def share_delete(self, share_id: str, token: str) -> str:
        """-> ``deleted`` | ``forbidden`` | ``missing``. Constant-time compare of the SHA-256 of the token; a hard delete."""
        row = self.conn().execute("SELECT delete_token_hash,release_id FROM results WHERE share_id=?", (share_id,)).fetchone()
        if row is None:
            return "missing"
        if not hmac.compare_digest(token_hash(token), row[0]):
            return "forbidden"
        self._remove_share(share_id, row[1])
        return "deleted"

    def purge_share(self, share_id: str) -> bool:
        """Takedown by id (SAFE-2): hard-delete the share, the cache row made for compare, and the link from its handles. No tombstone (404)."""
        row = self.conn().execute("SELECT release_id FROM results WHERE share_id=?", (share_id,)).fetchone()
        if row is None:
            self.conn().execute("DELETE FROM tombstones WHERE share_id=?", (share_id,))
            return False
        self._remove_share(share_id, row[0])
        self.conn().execute("DELETE FROM tombstones WHERE share_id=?", (share_id,))
        return True

    def purge_handle(self, handle_id: str) -> bool:
        """Takedown by handle id: the handle, its share (if any) and the cache row when no other handle uses it."""
        h = self.handle_get(handle_id)
        if h is None:
            return False
        if h["share_id"]:
            self.purge_share(h["share_id"])
        c = self.conn()
        c.execute("DELETE FROM handles WHERE id=?", (handle_id,))
        if c.execute("SELECT 1 FROM handles WHERE key=?", (h["key"],)).fetchone() is None:
            c.execute("DELETE FROM cache WHERE key=? AND kind='report'", (h["key"],))
        return True

    def handles_of_share(self, share_id: str) -> list:
        """The handles that point at this share (their cache keys lead to the source report row). Empty once the 24 h handle TTL has passed."""
        return [{"id": r[0], "key": r[1]} for r in self.conn().execute("SELECT id,key FROM handles WHERE share_id=?", (share_id,))]

    def purge_source(self, keys: list, comparisons: bool = False) -> dict:
        """Takedown of the SOURCE of a share: the report cache rows of ``keys`` and every handle on them (any visitor who uploaded the same
        build gets ``gone`` and uploads again). ``comparisons`` also empties the comparison cache (recomputed on demand, holds derived content)."""
        c = self.conn()
        out = {"handles": 0, "cache_rows": 0, "comparison_rows": 0}
        for key in sorted(set(keys)):
            out["handles"] += c.execute("DELETE FROM handles WHERE key=?", (key,)).rowcount
            out["cache_rows"] += c.execute("DELETE FROM cache WHERE key=? AND kind='report'", (key,)).rowcount
        if comparisons:
            out["comparison_rows"] = c.execute("DELETE FROM cache WHERE kind='comparison'").rowcount
        return out

    def _remove_share(self, share_id: str, release_id: str) -> None:
        c = self.conn()
        c.execute("DELETE FROM results WHERE share_id=?", (share_id,))
        c.execute("UPDATE handles SET share_id=NULL WHERE share_id=?", (share_id,))
        c.execute("DELETE FROM cache WHERE key=?", (share_cache_key(share_id, release_id),))

    # ------------------------------------------------------------------ short links (lifetime, deletion and tombstones as for shares)
    def link_count(self) -> int:
        return self.conn().execute("SELECT COUNT(*) FROM links").fetchone()[0]

    def link_create(self, packed: str, now: Optional[float] = None) -> tuple:
        """Store the packed build of a long link -> ``(link_id, delete_token)``; only the hash of the token is kept."""
        now = int(time.time() if now is None else now)
        link_id, token = new_link_id(), new_delete_token()
        self.conn().execute("INSERT INTO links(link_id,w,created,last_view,delete_token_hash) VALUES(?,?,?,?,?)",
                            (link_id, packed, now, now, token_hash(token)))
        return link_id, token

    def link_get(self, link_id: str, now: Optional[float] = None) -> Optional[str]:
        """The packed build of a link (opening it renews its lifetime), or ``None``."""
        now = int(time.time() if now is None else now)
        c = self.conn()
        row = c.execute("SELECT w,last_view FROM links WHERE link_id=?", (link_id,)).fetchone()
        if row is None:
            return None
        if now - row[1] > LAST_VIEW_THROTTLE_S:
            c.execute("UPDATE links SET last_view=? WHERE link_id=?", (now, link_id))
        return row[0]

    def link_delete(self, link_id: str, token: str) -> str:
        """-> ``deleted`` | ``forbidden`` | ``missing``; a hard delete, as for a share."""
        row = self.conn().execute("SELECT delete_token_hash FROM links WHERE link_id=?", (link_id,)).fetchone()
        if row is None:
            return "missing"
        if not hmac.compare_digest(token_hash(token), row[0]):
            return "forbidden"
        self.conn().execute("DELETE FROM links WHERE link_id=?", (link_id,))
        return "deleted"

    def purge_link(self, link_id: str) -> bool:
        """Takedown of a short link by id: hard delete, no tombstone (404)."""
        c = self.conn()
        found = c.execute("DELETE FROM links WHERE link_id=?", (link_id,)).rowcount == 1
        c.execute("DELETE FROM tombstones WHERE share_id=?", (link_id,))
        return found

    # ------------------------------------------------------------------ purge (5.6)
    def purge(self, current_release: str, now: Optional[float] = None, share_ttl_s: int = SHARE_TTL_S) -> dict:
        now = int(time.time() if now is None else now)
        c = self.conn()
        out = {}
        out["cache"] = c.execute("DELETE FROM cache WHERE created<? OR (release_id<>? AND created<?)",
                                 (now - CACHE_TTL_S, current_release, now - OLD_RELEASE_TTL_S)).rowcount
        out["handles"] = c.execute("DELETE FROM handles WHERE created<?", (now - HANDLE_TTL_S,)).rowcount
        old = c.execute("SELECT share_id,release_id FROM results WHERE last_view<?", (now - share_ttl_s,)).fetchall()
        for share_id, release_id in old:
            c.execute("DELETE FROM results WHERE share_id=?", (share_id,))
            c.execute("UPDATE handles SET share_id=NULL WHERE share_id=?", (share_id,))
            c.execute("DELETE FROM cache WHERE key=?", (share_cache_key(share_id, release_id),))
            c.execute("INSERT OR REPLACE INTO tombstones(share_id,removed,reason) VALUES(?,?,?)", (share_id, now, "ttl"))
        out["shares"] = len(old)
        idle = c.execute("SELECT link_id FROM links WHERE last_view<?", (now - share_ttl_s,)).fetchall()
        for (link_id,) in idle:
            c.execute("DELETE FROM links WHERE link_id=?", (link_id,))
            c.execute("INSERT OR REPLACE INTO tombstones(share_id,removed,reason) VALUES(?,?,?)", (link_id, now, "ttl"))
        out["links"] = len(idle)
        out["tombstones"] = c.execute("DELETE FROM tombstones WHERE removed<?", (now - TOMBSTONE_TTL_S,)).rowcount
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.execute("PRAGMA optimize")
        return out
