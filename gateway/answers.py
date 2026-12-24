"""Player answers (docs/api.md "Player answers"): the question book, the strict validation of a submission and ``answers.db``.

* :class:`QuestionBook` reads ``web/config/questions.json`` of the release tree (public: id, version, type, range, options, context).
  A missing or unreadable file means the route is closed, never broken.
* :func:`validate` turns a request body into a row: allow-listed fields, exact types, finite numbers in range, plain text only.
  Nothing here echoes the input; every refusal is a catalogue error with a fixed message.
* :class:`AnswersStore` is a separate SQLite file (WAL, row cap, size cap). It is append only: a replaced answer is marked ``replaced`` (note and nickname dropped, erased after 14 days),
  a deleted one is erased (the older ones it replaced become anonymous). The visitor tag is a keyed hash with a key of its own and is erased after 90 days.

Stdlib only, no engine import, nothing logs an address or an answer.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.parse
from typing import Optional

from . import validation as val
from .limits import mask_ip
from .store import day_of, new_delete_token

SCHEMA_VERSION = 1
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "answers_schema.sql")
QUESTIONS_REL = os.path.join("web", "config", "questions.json")
TAG_TTL_S = 90 * 86400
REPLACED_TTL_S = 14 * 86400          # a replaced answer is kept this long for the review tool, then erased
BOOK_RECHECK_S = 2.0
FAULT_PAUSE_S = 30.0

ID_RE = re.compile(r"^a_[a-z2-7]{20}$")
QUESTION_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
NICK_RE = re.compile(r"[A-Za-z0-9 _.\-]{2,24}")
BUILD_WORD_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
ENGINE_VERSION_RE = re.compile(r"^[0-9a-f]{16}$")
HOW = ("timed", "log", "tooltip", "sheet", "memory")
FIGURES = ("damage", "rules", "leveling", "reaper", "sheet")
ANSWER_KEYS = ("kind", "question", "version", "value", "how", "context", "note", "nick")
REPORT_KEYS = ("kind", "figure", "stat", "expected", "how", "build", "note", "nick")
BUILD_KEYS = ("engine", "role", "level", "engine_version")
NOTE_MAX, STAT_MAX, EXPECTED_MAX = 280, 40, 60
BAD_TEXT_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})     # control, format (bidi, zero width), surrogate, private, unassigned, separators
RELOAD_FIX = "Reload the page and answer again."


def _bad(message: str, fix: str = "Check the answer and send it again.") -> val.ApiError:
    return val.ApiError("bad_request", message, fix)


# ------------------------------------------------------------------------------------------------ the question book
def _finite(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _parse_question(q) -> Optional[dict]:
    """One entry of the public file reduced to what validation needs, or ``None`` when it is malformed (the entry is dropped)."""
    if not isinstance(q, dict):
        return None
    qid, version, ans = q.get("id"), q.get("version"), q.get("answer")
    if not (isinstance(qid, str) and QUESTION_ID_RE.fullmatch(qid)) or not isinstance(version, int) or isinstance(version, bool) or version < 1:
        return None
    if not isinstance(ans, dict):
        return None
    out: dict = {"id": qid, "version": version, "type": ans.get("type"), "context": {}}
    if out["type"] == "number":
        lo, hi = ans.get("min"), ans.get("max")
        if not (_finite(lo) and _finite(hi)) or lo > hi:
            return None
        out["min"], out["max"] = lo, hi
        step = ans.get("step")
        if step is not None:
            if not _finite(step) or step <= 0:
                return None
            out["step"] = step
    elif out["type"] == "choice":
        opts = ans.get("options")
        if not isinstance(opts, list) or not opts:
            return None
        ids = [o.get("id") if isinstance(o, dict) else None for o in opts]
        if not all(isinstance(i, str) and 0 < len(i) <= 64 for i in ids) or len(set(ids)) != len(ids):
            return None
        out["options"] = frozenset(ids)
    else:
        return None
    ctx = q.get("context") or []
    if not isinstance(ctx, list) or len(ctx) > 2:
        return None
    for c in ctx:
        if not isinstance(c, dict) or not isinstance(c.get("id"), str) or not QUESTION_ID_RE.fullmatch(c["id"]):
            return None
        lo, hi = c.get("min"), c.get("max")
        if not (_finite(lo) and _finite(hi)) or lo > hi or c["id"] in out["context"]:
            return None
        out["context"][c["id"]] = (lo, hi)
    return out


def parse_book(text: str) -> Optional[dict]:
    """``{question id: parsed question}`` of a questions file, or ``None`` when the file is not a usable v1 file. A malformed entry is dropped."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("schema") != 1 or not isinstance(data.get("questions"), list):
        return None
    book = {}
    for q in data["questions"]:
        parsed = _parse_question(q)
        if parsed is not None and parsed["id"] not in book:
            book[parsed["id"]] = parsed
    return book


class QuestionBook:
    """The public question file of the release tree, re-checked (``stat``) at most every two seconds. ``get()`` is ``None`` when it is unusable."""

    def __init__(self, release_dir: str, clock=time.monotonic):
        self.path = os.path.join(release_dir, QUESTIONS_REL)
        self.clock = clock
        self._lock = threading.Lock()
        self._at = float("-inf")
        self._sig = None
        self._book: Optional[dict] = None

    def get(self) -> Optional[dict]:
        with self._lock:
            now = self.clock()
            if now - self._at >= BOOK_RECHECK_S:
                self._load()
                self._at = now
            return self._book

    def refresh(self) -> Optional[dict]:
        with self._lock:
            self._load(force=True)
            self._at = self.clock()
            return self._book

    def _load(self, force: bool = False) -> None:
        try:
            st = os.stat(self.path)
        except OSError:
            self._sig, self._book = None, None
            return
        sig = (st.st_mtime_ns, st.st_size, st.st_ino)
        if sig == self._sig and not force:
            return
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                text = fh.read(2_000_000)
        except (OSError, UnicodeDecodeError):
            self._sig, self._book = None, None
            return
        self._sig, self._book = sig, parse_book(text)


# ------------------------------------------------------------------------------------------------ validation
def _no_constant(name):
    raise ValueError("non-finite number")


def _float(text):
    x = float(text)
    if not math.isfinite(x):
        raise ValueError("non-finite number")
    return x


def _pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate key")
        out[k] = v
    return out


def parse_body(raw: bytes) -> dict:
    """Strict JSON: UTF-8, one object, no duplicate key, no NaN or Infinity, no number that overflows."""
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_no_constant, parse_float=_float)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise _bad("The request body is not valid JSON.", "Send a UTF-8 JSON object.") from None
    if not isinstance(data, dict):
        raise _bad("The request body must be a JSON object.", "Send a UTF-8 JSON object.")
    return data


def _keys(data: dict, allowed: tuple) -> None:
    if any(k not in allowed for k in data):
        raise _bad("The request body has an unknown field.", "Remove fields that the API reference does not list.")


def _text(value, what: str, maxlen: int, *, minlen: int = 0) -> str:
    """Plain one-line text: a string of ``minlen``..``maxlen`` characters with no control, format (bidi, zero width), surrogate or private character."""
    if not isinstance(value, str):
        raise _bad(f"The {what} must be text.")
    if not (minlen <= len(value) <= maxlen):
        raise _bad(f"The {what} must have {minlen} to {maxlen} characters." if minlen else f"The {what} is longer than {maxlen} characters.")
    for ch in unicodedata.normalize("NFC", value):                  # accented letters compose into one character; what stays a combining mark (variation selectors, stacked marks) hides text
        if unicodedata.category(ch) in BAD_TEXT_CATEGORIES or unicodedata.category(ch) in ("Mn", "Me"):
            raise _bad(f"The {what} has a character that is not allowed.", "Use plain letters, digits and punctuation.")
    return value


def _number(value, lo, hi, what: str, step=None):
    """A finite JSON number (never a boolean or a string) within ``lo``..``hi``; ``-0`` and ``42.0`` are stored as ``0`` and ``42``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _bad(f"The {what} must be a number.")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise _bad(f"The {what} must be a number.")
        if value == 0:
            value = 0
        elif value.is_integer() and abs(value) < 1e15:
            value = int(value)
    if not (lo <= value <= hi):
        raise _bad(f"The {what} is outside the allowed range.", "Check the unit and the range of the question.")
    if step is not None:                                  # a multiple of the step counted from the minimum (1e-9 slack for 0.5-style steps)
        n = (value - lo) / step
        if abs(n - round(n)) > 1e-9:
            raise _bad(f"The {what} does not fit the step of this question.", "Check the unit and the step of the question.")
        value = round(lo + round(n) * step, 9)
        value = int(value) if float(value).is_integer() else value
    return value


def _common(data: dict) -> tuple:
    how = data.get("how")
    if how not in HOW or not isinstance(how, str):
        raise _bad("The field 'how' is missing or not one of the listed values.", "Use one of the values the API reference lists.")
    note = nick = None
    if "note" in data:
        note = _text(data["note"], "note", NOTE_MAX).strip() or None
    if "nick" in data:
        nick = _text(data["nick"], "nickname", 24, minlen=2)
        if not NICK_RE.fullmatch(nick) or not any(c.isalnum() for c in nick):
            raise _bad("The nickname has a character that is not allowed.", "Use 2 to 24 letters, digits, spaces, dots, dashes or underscores.")
    return how, note, nick


def validate(data: dict, book: dict) -> dict:
    """The body of a submission -> the fields of the row (``kind``, ``how``, ``note``, ``nick`` and the kind's own); ``ApiError`` 400 otherwise."""
    kind = data.get("kind")
    if kind == "answer":
        return _validate_answer(data, book)
    if kind == "report":
        return _validate_report(data)
    raise _bad("The field 'kind' must be answer or report.", "Use the kind the API reference lists.")


def _validate_answer(data: dict, book: dict) -> dict:
    _keys(data, ANSWER_KEYS)
    for k in ("question", "version", "value", "how"):
        if k not in data:
            raise _bad(f"The field {k!r} is required.", "Add the missing field.")
    qid, version = data["question"], data["version"]
    if not isinstance(qid, str) or qid not in book:
        raise _bad("This question does not exist.", RELOAD_FIX)
    q = book[qid]
    if isinstance(version, bool) or not isinstance(version, int) or version != q["version"]:
        raise _bad("This question has changed since the page was loaded.", RELOAD_FIX)
    how, note, nick = _common(data)
    value = data["value"]
    if q["type"] == "number":
        value = _number(value, q["min"], q["max"], "value", q.get("step"))
    elif not isinstance(value, str) or value not in q["options"]:
        raise _bad("The value is not one of the options of this question.", RELOAD_FIX)
    context = None
    if "context" in data:
        ctx = data["context"]
        if not isinstance(ctx, dict) or any(k not in q["context"] for k in ctx):
            raise _bad("The context has a field that this question does not ask for.", RELOAD_FIX)
        context = {k: _number(v, *q["context"][k], f"context value {k}") for k, v in sorted(ctx.items())} or None
    return {"kind": "answer", "question": qid, "version": version, "value": value, "how": how, "context": context, "note": note, "nick": nick}


def _validate_report(data: dict) -> dict:
    _keys(data, REPORT_KEYS)
    for k in ("figure", "expected", "how"):
        if k not in data:
            raise _bad(f"The field {k!r} is required.", "Add the missing field.")
    figure = data["figure"]
    if not isinstance(figure, str) or figure not in FIGURES:
        raise _bad("The figure is not one of the listed values.", "Use one of the figures the API reference lists.")
    stat = None
    if "stat" in data:
        if figure != "sheet":
            raise _bad("The field 'stat' is only for the figure 'sheet'.", "Remove the field.")
        stat = _text(data["stat"], "stat", STAT_MAX).strip() or None
    expected = _text(data["expected"], "expected value", EXPECTED_MAX, minlen=1)
    if not expected.strip():
        raise _bad("The expected value is empty.", "Write the value you expected.")
    how, note, nick = _common(data)
    build = None
    if "build" in data:
        b = data["build"]
        if not isinstance(b, dict):
            raise _bad("The build must be an object.")
        _keys(b, BUILD_KEYS)
        build = {}
        for k in ("engine", "role"):
            if k in b:
                if not isinstance(b[k], str) or not BUILD_WORD_RE.fullmatch(b[k]):
                    raise _bad(f"The build {k} is not valid.")
                build[k] = b[k]
        if "level" in b:
            lv = _number(b["level"], 1, 40, "build level")
            if not isinstance(lv, int):
                raise _bad("The build level must be a whole number.")
            build["level"] = lv
        if "engine_version" in b:
            if not isinstance(b["engine_version"], str) or not ENGINE_VERSION_RE.fullmatch(b["engine_version"]):
                raise _bad("The build engine version is not valid.")
            build["engine_version"] = b["engine_version"]
        build = build or None
    return {"kind": "report", "figure": figure, "stat": stat, "expected": expected, "how": how, "build": build, "note": note, "nick": nick}


# ------------------------------------------------------------------------------------------------ visitor tag, ids, codes
def visitor_tag(key: str, ip: Optional[str]) -> str:
    """Keyed hash of the network prefix with the key of answers; the address itself is never stored. Erased from the row after 90 days."""
    return hmac.new(key.encode("utf-8"), b"answers-tag\0" + mask_ip(ip).encode(), hashlib.sha256).hexdigest()[:32]


def new_answer_id() -> str:
    return "a_" + base64.b32encode(os.urandom(13)).decode("ascii").rstrip("=").lower()[:20]


def code_hash(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8", "replace")).hexdigest()


def _dump(obj) -> Optional[str]:
    return None if obj is None else json.dumps(obj, separators=(",", ":"), sort_keys=True, ensure_ascii=True)


# ------------------------------------------------------------------------------------------------ answers.db
class AnswersStore:
    """``answers.db``. Opened lazily (a missing directory or a full disk never stops the gateway): every call may raise ``sqlite3.Error``."""

    def __init__(self, path: str, *, max_bytes: int = 268435456, max_rows: int = 100000, daily_cap: int = 5000,
                 report_cap: Optional[int] = None, network_cap: int = 200):
        self.path, self.max_bytes, self.max_rows, self.daily_cap = path, max_bytes, max_rows, daily_cap
        self._report_cap = report_cap               # reports have a smaller share of the day, so a flood of reports cannot close the answers
        self.network_cap = network_cap              # submissions of one visitor tag a day (answers, reports, replacements; a deletion does not give room back)
        self._local = threading.local()
        self._init_lock = threading.RLock()
        self.fault_at: Optional[float] = None       # monotonic time of the last fault of the file: the route stays closed for FAULT_PAUSE_S after it

    # ---- connections
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is not None:
            return c
        self._ensure_dir()
        c = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        try:
            with self._init_lock:           # one thread at a time: on a new file SQLite refuses a second switch to WAL at once, whatever the busy timeout
                c.execute("PRAGMA busy_timeout=5000")
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA synchronous=NORMAL")
                c.execute("PRAGMA secure_delete=ON")             # an erased answer is overwritten in the file
                page = c.execute("PRAGMA page_size").fetchone()[0]
                c.execute(f"PRAGMA max_page_count={max(16, self.max_bytes // page)}")      # the file cannot grow past the size cap
                self._migrate(c)
                c.execute("CREATE TABLE IF NOT EXISTS net_day (day TEXT NOT NULL, tag TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(day, tag)) WITHOUT ROWID")
        except BaseException:
            c.close()
            raise
        self._local.c = c
        return c

    @property
    def report_cap(self) -> int:
        if self._report_cap is not None:
            return self._report_cap
        return max(1, self.daily_cap // 5) if self.daily_cap > 0 else 0

    def day_full(self, now: Optional[float] = None) -> bool:
        """True when today's total is used up: the page is told the route is closed (``/v1/meta``). Never raises; a missing or unreadable file is not full."""
        if not self.exists():
            return False
        try:
            day = day_of(time.time() if now is None else now)
            row = self.conn().execute("SELECT n FROM counters WHERE day=? AND key='stored'", (day,)).fetchone()
        except (sqlite3.Error, OSError):
            return False
        return self.daily_cap <= 0 or bool(row and row[0] >= self.daily_cap)

    def _ensure_dir(self) -> None:
        d = os.path.dirname(os.path.abspath(self.path))
        if not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)

    def _migrate(self, c: sqlite3.Connection) -> None:
        with self._init_lock:
            if c.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
                with open(SCHEMA_PATH, "r", encoding="utf-8") as fh:
                    c.executescript(fh.read())
                c.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def close(self) -> None:
        c = getattr(self._local, "c", None)
        if c is not None:
            c.close()
            self._local.c = None

    def exists(self) -> bool:
        return os.path.exists(self.path)

    def drop_connection(self) -> None:
        """After an error: the next call opens a fresh connection (a broken one must not be reused)."""
        self.close()

    # ---- writes
    def _size(self) -> int:
        total = 0
        for suffix in ("", "-wal"):
            try:
                total += os.path.getsize(self.path + suffix)
            except OSError:
                pass
        return total

    def add(self, row: dict, *, tag: Optional[str], data_version: str, delete_hash: str, now: Optional[float] = None) -> tuple:
        """Append one submission. -> ``("ok", id, replaced)`` | ``("daily",)`` | ``("reports",)`` | ``("network",)`` | ``("rows",)`` | ``("size",)``.

        One transaction: caps first, then the previous live answer of the same question and tag (answers only) is marked ``replaced`` (its note and nickname
        are dropped), then the insert. Only live rows count against the row cap; replaced rows are erased by ``purge`` after 14 days.
        """
        now = time.time() if now is None else now
        day = day_of(now)
        aid = new_answer_id()
        c = self.conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            counts = dict(c.execute("SELECT key,n FROM counters WHERE day=? AND key IN ('stored','report_stored')", (day,)))
            if self.daily_cap <= 0 or counts.get("stored", 0) >= self.daily_cap:
                c.execute("ROLLBACK")
                return ("daily",)
            if row["kind"] == "report" and counts.get("report_stored", 0) >= self.report_cap:
                c.execute("ROLLBACK")
                return ("reports",)
            if tag is not None:
                mine = c.execute("SELECT n FROM net_day WHERE day=? AND tag=?", (day, tag)).fetchone()
                if self.network_cap <= 0 or (mine and mine[0] >= self.network_cap):
                    c.execute("ROLLBACK")
                    return ("network",)
            again = bool(row["kind"] == "answer" and tag is not None and c.execute(
                "SELECT 1 FROM answers WHERE kind='answer' AND question=? AND tag=? AND state='live'", (row["question"], tag)).fetchone())
            if not again and c.execute("SELECT COUNT(*) FROM answers WHERE state='live'").fetchone()[0] >= self.max_rows:
                c.execute("ROLLBACK")
                return ("rows",)
            if self._size() >= self.max_bytes:
                c.execute("ROLLBACK")
                return ("size",)
            replaced = 0
            if again:
                replaced = c.execute("UPDATE answers SET state='replaced', replaced_by=?, note=NULL, nick=NULL "
                                     "WHERE kind='answer' AND question=? AND tag=? AND state='live'", (aid, row["question"], tag)).rowcount
            c.execute("INSERT INTO answers(id,kind,day,question,version,value_json,how,context_json,figure,stat,expected,build_json,note,nick,tag,"
                      "data_version,state,delete_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'live',?)",
                      (aid, row["kind"], day, row.get("question"), row.get("version"), _dump(row.get("value")) if row["kind"] == "answer" else None,
                       row["how"], _dump(row.get("context")), row.get("figure"), row.get("stat"), row.get("expected"), _dump(row.get("build")),
                       row.get("note"), row.get("nick"), tag, data_version, delete_hash))
            if tag is not None:
                c.execute("INSERT INTO net_day(day,tag,n) VALUES(?,?,1) ON CONFLICT(day,tag) DO UPDATE SET n=n+1", (day, tag))
            for key in ("stored", row["kind"] + "_stored") + (("replaced",) if replaced else ()):
                c.execute("INSERT INTO counters(day,key,n) VALUES(?,?,1) ON CONFLICT(day,key) DO UPDATE SET n=n+1", (day, key))
            c.execute("COMMIT")
        except BaseException:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        return ("ok", aid, bool(replaced))

    def delete(self, answer_id: str, code: str, now: Optional[float] = None) -> str:
        """-> ``deleted`` | ``forbidden`` | ``missing``. The code is compared in constant time (SHA-256 of both sides); the row is erased.

        The older answers it replaced stay as anonymous replaced rows (no tag, note, nickname or code): a visitor behind the same address could have replaced
        someone else's answer, and their deletion must not erase it. ``purge`` erases replaced rows after 14 days.
        """
        c = self.conn()
        row = c.execute("SELECT delete_hash FROM answers WHERE id=?", (answer_id,)).fetchone()
        if row is None:
            return "missing"
        if not hmac.compare_digest(code_hash(code), row[0]):
            return "forbidden"
        self.erase([answer_id], now=now, chain=False)
        return "deleted"

    def erase(self, ids: list, now: Optional[float] = None, chain: bool = True) -> int:
        """Hard-delete these answers and, with ``chain``, the chain of older answers they replaced (without it those are made anonymous). -> number of rows erased."""
        c = self.conn()
        day = day_of(time.time() if now is None else now)
        c.execute("BEGIN IMMEDIATE")
        try:
            todo, gone = list(ids), 0
            while todo:
                one = todo.pop()
                older = [r[0] for r in c.execute("SELECT id FROM answers WHERE replaced_by=?", (one,))]
                if chain:
                    todo += older
                else:                                           # the whole older chain stays, anonymous and with no working code
                    seen, stack = set(), list(older)
                    while stack:
                        o = stack.pop()
                        if o in seen:
                            continue
                        seen.add(o)
                        stack += [r[0] for r in c.execute("SELECT id FROM answers WHERE replaced_by=?", (o,))]
                        c.execute("UPDATE answers SET tag=NULL, note=NULL, nick=NULL, delete_hash='' WHERE id=?", (o,))
                gone += c.execute("DELETE FROM answers WHERE id=?", (one,)).rowcount
            if gone:
                c.execute("INSERT INTO counters(day,key,n) VALUES(?,?,?) ON CONFLICT(day,key) DO UPDATE SET n=n+excluded.n", (day, "erased", gone))
            c.execute("COMMIT")
        except BaseException:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        if gone:                                    # secure_delete wipes the page, but the erased text stays in the WAL file until it is checkpointed and truncated
            try:
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
        return gone

    def erase_nick(self, nick: str) -> int:
        """Takedown by nickname (exact, ignoring case): every answer and report with it, replaced ones included."""
        ids = [r[0] for r in self.conn().execute("SELECT id FROM answers WHERE nick=? COLLATE NOCASE", (nick,))]
        return self.erase(ids) if ids else 0

    def incr(self, key: str, n: int = 1, now: Optional[float] = None) -> None:
        day = day_of(time.time() if now is None else now)
        self.conn().execute("INSERT INTO counters(day,key,n) VALUES(?,?,?) ON CONFLICT(day,key) DO UPDATE SET n=n+excluded.n", (day, key, int(n)))

    # ---- reads and maintenance
    def ping(self) -> bool:
        try:
            return self.conn().execute("SELECT 1").fetchone()[0] == 1
        except (sqlite3.Error, OSError):
            return False

    def count(self) -> int:
        return self.conn().execute("SELECT COUNT(*) FROM answers").fetchone()[0]

    def counters(self, days: int = 7, now: Optional[float] = None) -> dict:
        now = time.time() if now is None else now
        first = day_of(now - (days - 1) * 86400)
        out: dict = {}
        for day, key, n in self.conn().execute("SELECT day,key,n FROM counters WHERE day>=? ORDER BY day,key", (first,)):
            out.setdefault(day, {})[key] = n
        return out

    def stats(self, days: int = 7, now: Optional[float] = None) -> dict:
        """Row count and daily counters through a short read-only connection of their own (for the admin metrics: no thread-local connection is left behind)."""
        now = time.time() if now is None else now
        first = day_of(now - (days - 1) * 86400)
        c = sqlite3.connect("file:" + urllib.parse.quote(os.path.abspath(self.path)) + "?mode=ro", uri=True, timeout=2.0)
        try:
            rows = c.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
            counters: dict = {}
            for day, key, n in c.execute("SELECT day,key,n FROM counters WHERE day>=? ORDER BY day,key", (first,)):
                counters.setdefault(day, {})[key] = n
            return {"rows": rows, "counters": counters}
        finally:
            c.close()

    def purge(self, now: Optional[float] = None) -> dict:
        """Daily: erase the visitor tag of every row older than 90 days (the row itself stays), erase replaced rows older than 14 days, then checkpoint the WAL."""
        now = time.time() if now is None else now
        c = self.conn()
        out = {"tags_erased": c.execute("UPDATE answers SET tag=NULL WHERE tag IS NOT NULL AND day<=?", (day_of(now - TAG_TTL_S),)).rowcount}
        out["replaced_erased"] = c.execute("DELETE FROM answers WHERE state='replaced' AND day<=?", (day_of(now - REPLACED_TTL_S),)).rowcount
        c.execute("DELETE FROM net_day WHERE day<?", (day_of(now - 86400),))           # the per-visitor day counters live two days
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.execute("PRAGMA optimize")
        return out
