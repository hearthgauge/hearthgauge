"""Read-only reader of the public KB export ``web/kb/**`` (Release 0, lot E). Contract: the read-only MCP profile and ``kb-public.schema.json`` (maintainer documents, not in this tree).

Stdlib only. Reads ``index.json``, ``meta.json`` and ``builds/<id>.json`` from one directory (``--kb-dir`` or ``HEARTHGAUGE_KB_DIR``) and never writes.
It does not use ``ddobh.py`` or ``data/builds``: the read-only server runs in a tree that has neither. A file is re-read when its size or
modification time changes, so a new export is picked up without a restart.

The matching of a pasted build to a row follows ``contracts/match-key.md`` (same two passes; no match when the answer is not unique).
"""
from __future__ import annotations

import json
import os
import re
import threading
import unicodedata
from pathlib import Path

ENV_KB_DIR = "HEARTHGAUGE_KB_DIR"
ID_RE = re.compile(r"^[0-9a-f]{8}$")
MAX_FILE_BYTES = 30 * 1024 * 1024       # the index of 125 rows is about 100 KiB; this only bounds a wrong file
LEVELS = ("E", "S", "A")
CONFIANCE = {"E": "simulated", "S": "simulated_from_sheet", "A": "claimed_by_author"}

_WS = re.compile(r"[\s ]+")
_URL_RE = re.compile(r"^https://[^\s<>\"'\\]{1,300}$")


class KbError(Exception):
    """A KB read failure: ``code`` (snake_case), ``message`` (ends with ``Fix: ...``)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# --------------------------------------------------------------------------------------------------------------------------
# Match key (copy of the maintainers' match_key contract; the vectors in match-key-vectors.json test both)
# --------------------------------------------------------------------------------------------------------------------------

def norm(text) -> str:
    s = unicodedata.normalize("NFKC", "" if text is None else str(text))
    s = s.replace("’", "'").replace("‘", "'")
    return _WS.sub(" ", s.lower()).strip()


def classes_part(classes) -> str:
    totals: dict = {}
    for c in classes or []:
        if not isinstance(c, dict):
            continue
        name = norm(c.get("name"))
        try:
            lv = int(c.get("levels"))
        except (TypeError, ValueError):
            continue
        if name and lv > 0:
            totals[name] = totals.get(name, 0) + lv
    return "+".join(f"{n}:{totals[n]}" for n in sorted(totals))


def match_key(race, classes) -> str:
    return f"{norm(race)}|{classes_part(classes)}"


def match_build(report_build: dict, rows: list):
    """The single row that matches a report's ``build`` (name, race, classes), or ``None``. Attributing an author is a claim: when in doubt, no match."""
    key = match_key(report_build.get("race"), report_build.get("classes"))
    race_n, _, cls_n = key.partition("|")
    name_n = norm(report_build.get("name"))
    if not name_n or not cls_n:
        return None
    exact = [r for r in rows if r.get("match_key") == key and norm(r.get("name")) == name_n]
    if len(exact) == 1:
        return exact[0]
    if exact:
        return None
    relaxed = []
    for r in rows:
        rr, _, rc = (r.get("match_key") or "").partition("|")
        if rc == cls_n and race_n and rr.startswith(race_n + " ") and norm(r.get("name")) == name_n:
            relaxed.append(r)
    return relaxed[0] if len(relaxed) == 1 else None


# --------------------------------------------------------------------------------------------------------------------------
# Reader
# --------------------------------------------------------------------------------------------------------------------------

def default_kb_dir(root: Path) -> Path:
    env = os.environ.get(ENV_KB_DIR, "").strip()
    return Path(env) if env else Path(root) / "web" / "kb"


def _row_ok(r) -> bool:
    """A row is served only with an id, a name, an author, an https source and a known level (the author is mandatory in Release 0)."""
    if not isinstance(r, dict):
        return False
    if not ID_RE.fullmatch(str(r.get("id", ""))):
        return False
    if not str(r.get("name") or "").strip() or not str(r.get("author") or "").strip():
        return False
    if not _URL_RE.fullmatch(str(r.get("source_url") or "")):
        return False
    return r.get("level") in LEVELS and isinstance(r.get("classes"), list)


def _search_row_ok(r: dict, words: list, cls_n: str, race_n: str, category, level, fresh) -> bool:
    """True when the row satisfies every filter of ``KbReader.search`` (normalised class, race and text words)."""
    if level and r.get("level") != level:
        return False
    if fresh and not r.get("fresh"):
        return False
    if cls_n and not any(norm(c.get("name")) == cls_n for c in r["classes"] if isinstance(c, dict)):
        return False
    if race_n:
        rr = norm(r.get("race"))
        if rr != race_n and not rr.startswith(race_n + " "):
            return False
    if category and not any(isinstance(c, dict) and c.get("key") == category for c in (r.get("categories") or [])):
        return False
    if words:
        hay = norm(" ".join(str(r.get(k) or "") for k in ("name", "author", "race", "split")))
        if not all(w in hay for w in words):
            return False
    return True


class KbReader:
    def __init__(self, kb_dir):
        self.dir = Path(kb_dir)
        self._lock = threading.Lock()
        self._cache: dict = {}

    # ------------------------------------------------------------------ files
    def _read(self, path: Path, what: str):
        try:
            st = path.stat()
        except OSError:
            raise KbError("kb_unavailable", f"the knowledge-base export has no {what}. Fix: retry later; the export is being regenerated.") from None
        if st.st_size > MAX_FILE_BYTES:
            raise KbError("kb_unavailable", f"the knowledge-base {what} is too large to read. Fix: retry later.")
        stamp = (st.st_size, st.st_mtime_ns)
        with self._lock:
            hit = self._cache.get(path)
            if hit and hit[0] == stamp:
                return hit[1]
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            raise KbError("kb_unavailable", f"the knowledge-base {what} cannot be read. Fix: retry later.") from None
        with self._lock:
            if len(self._cache) > 64:
                self._cache.clear()
            self._cache[path] = (stamp, data)
        return data

    def meta(self) -> dict:
        data = self._read(self.dir / "meta.json", "meta.json")
        if not isinstance(data, dict) or data.get("kind") != "meta":
            raise KbError("kb_unavailable", "the knowledge-base meta.json is not a meta file. Fix: retry later.")
        return data

    def rows(self) -> list:
        data = self._read(self.dir / "index.json", "index.json")
        if not isinstance(data, dict) or data.get("kind") != "index" or not isinstance(data.get("builds"), list):
            raise KbError("kb_unavailable", "the knowledge-base index.json is not an index file. Fix: retry later.")
        return [r for r in data["builds"] if _row_ok(r)]

    def row(self, kb_id: str):
        if not ID_RE.fullmatch(str(kb_id)):
            return None
        for r in self.rows():
            if r["id"] == kb_id:
                return r
        return None

    def detail(self, kb_id: str):
        """The ``detail`` object of ``builds/<id>.json`` (``None`` when the file is missing or does not describe this id)."""
        if not ID_RE.fullmatch(str(kb_id)):
            return None
        path = self.dir / "builds" / f"{kb_id}.json"
        try:
            data = self._read(path, f"builds/{kb_id}.json")
        except KbError:
            return None
        if not isinstance(data, dict) or data.get("kind") != "build" or (data.get("build") or {}).get("id") != kb_id:
            return None
        detail = data.get("detail")
        return detail if isinstance(detail, dict) else None

    # ------------------------------------------------------------------ search
    def search(self, *, text=None, cls=None, race=None, category=None, level=None, fresh=False, limit=10) -> list:
        """Rows that satisfy every given filter, newest ``last_touched`` first then ``id`` ascending (never a score: no rank exists)."""
        words = [w for w in norm(text).split(" ") if w] if text else []
        cls_n, race_n = norm(cls), norm(race)
        out = [r for r in self.rows() if _search_row_ok(r, words, cls_n, race_n, category, level, fresh)]
        out.sort(key=lambda r: r["id"])
        out.sort(key=lambda r: r.get("last_touched") or "", reverse=True)       # stable: ties keep the id order; null dates last
        return out[:limit] if limit else out

    def match(self, report_build: dict):
        return match_build(report_build, self.rows())
