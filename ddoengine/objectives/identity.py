"""Identity of a build, of an evaluation and of its memo: ``fingerprint`` (order-independent canonical key), ``versions_key`` (hash of every
input that changes a number: engine files, data files, KB listing, legal rules, this package; sources are read through ``_sources``)
and ``Memo`` (process-local dict plus an optional parent-only sqlite file). Depends on ``base``.
"""
from __future__ import annotations

import functools
import hashlib
import json
import re
import sqlite3
import time
from collections import OrderedDict
from pathlib import Path
from .. import _sources

from . import base as _base
from .base import MEMO_PATH, OBJECTIVES_VERSION, QUESTS_XML, ROOT, _engine_modules, _legal_module


# --------------------------------------------------------------------------- fingerprint and versions
_GEAR_ITEM_RE = re.compile(r"^\{")
# Feat slots content.alter_gift reads (intent_model.ALTER_GIFT_SLOTS, a test pins the equality; no import edge). Only these slots enter the
# fingerprint, as a trailing 1 on the feat tuple, so every other build keeps its fingerprint (loop 100).
_ALTER_SLOTS = ("Alter Dark Gift", "Dark Gift Upgrade")


def canonical_gear_text(text: str | None) -> str:
    """Gear text without blank lines, trailing spaces or augment / filigree order: the part of the fingerprint that is gear.

    Lines of an item block (the indented augment lines under a ``{Item}`` line) are sorted, and so is each run of
    ``<Filigree>`` / ``<ArtifactFiligree>`` lines (filigrees hang on the last item and are unordered). Item order is kept.
    """
    if not text:
        return ""
    out: list[str] = []
    block: list[str] = []
    fils: list[str] = []

    def flush_block():
        out.extend(sorted(block))
        block.clear()

    def flush_fils():
        out.extend(sorted(fils))
        fils.clear()

    for raw in str(text).replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.lstrip().startswith(("<Filigree>", "<ArtifactFiligree>")):
            flush_block()
            fils.append(line.strip())
        elif line[0] in " \t":
            flush_fils() if fils else None
            block.append("    " + line.strip())
        else:
            flush_block()
            flush_fils()
            out.append(line.strip())
    flush_block()
    flush_fils()
    return "\n".join(out)


def _canonical_text_block(text) -> str:
    """Free text (spell list, rotation) without trailing spaces per line nor leading / trailing blank space: what the .build.txt writer keeps."""
    return "\n".join(ln.rstrip() for ln in str(text or "").replace("\r\n", "\n").split("\n")).strip()


def _entry_key(e: dict) -> tuple:
    return (str(e.get("tree") or ""), str(e.get("item") or ""), str(e.get("selection") or ""), int(e.get("ranks") or 0))


def _name_hints(name: str | None) -> tuple:
    """Families whose title hint (damage.NAME_HINTS) matches the build name: the only way the name changes an evaluation."""
    from .. import damage
    if not name:
        return ()
    return tuple(fam for fam, pat in damage.NAME_HINTS if re.search(pat, name, re.I))


def _is_auto_slot(slot) -> bool:
    """True for an automatic-grant feat slot: ``procs._has_feat_or_item`` does not count such a feat as owned."""
    return "auto" in str(slot or "").lower()


def _canonical_payload(build, skeleton: bool) -> dict:
    raw = getattr(build, "raw", None) or {}
    grid = raw.get("skills_grid")
    emb = raw.get("embedded_items")
    tomes = raw.get("skill_tomes")
    payload = {
        "race": build.race, "alignment": build.alignment, "level": build.level,
        "classes_by_level": list(build.classes_by_level or []),
        "class_levels": sorted((build.class_levels or {}).items()),
        "point_buy": build.point_buy,
        "base_stats": sorted((build.base_stats or {}).items()) if build.base_stats is not None else None,
        "level_ups": sorted((int(k), v) for k, v in (build.ability_level_ups or {}).items()),
        "tomes": sorted((build.tomes or {}).items()),
        "past_lives": sorted((cat, sorted((n, int(c)) for n, c in (lives or {}).items()))
                             for cat, lives in (build.past_lives or {}).items()),
        "feats": sorted((int(f.get("level") or 0), str(f.get("name"))) + ((1,) if f.get("slot") in _ALTER_SLOTS or _is_auto_slot(f.get("slot")) else ())
                        for f in (build.feats or [])),
        "enhancements": sorted(_entry_key(e) for e in (build.enhancements or [])),
        "destinies": sorted(_entry_key(e) for e in (build.destinies or [])),
        "reaper": sorted(_entry_key(e) for e in (build.reaper or [])),
        "skills": sorted((k, v) for k, v in grid.items()) if isinstance(grid, dict) else None,
        "title_hints": _name_hints(getattr(build, "name", None)),
        "embedded": hashlib.sha1(json.dumps(emb, sort_keys=True, default=str).encode()).hexdigest()[:12] if emb else None,
    }
    if isinstance(tomes, dict) and tomes:      # loop 93: only when present, so the fingerprint of a build without skill tomes keeps its value
        payload["skill_tomes"] = sorted((str(k), v) for k, v in tomes.items())
    for key in ("spells_text", "rotation_text"):      # loop 138: spellbook.known_spells and build_rotation read them; None when empty keeps the old fingerprint
        body = _canonical_text_block(raw.get(key))
        if body:
            payload[key] = body
    if not skeleton:
        payload["gear"] = canonical_gear_text(build.gear_text)
        payload["gear_set"] = raw.get("gear_set")
    return payload


def fingerprint(build, skeleton: bool = False) -> str:
    """Order-independent sha1 of what changes an evaluation (design D17); ``skeleton=True`` leaves the gear out.

    Excluded: name (except its damage.NAME_HINTS family hints), url, source, date, warnings, raw (except the skills grid,
    skill tomes, embedded items and gear set that stats.py reads), stances (a scenario owns them), slot labels of feats (except the two Alter Dark Gift slots, see ``_ALTER_SLOTS``, and automatic-grant slots, see ``_is_auto_slot``). It does NOT call
    ``legal.canonical_key`` so that a fingerprint never depends on whether legal.py exists (src#maint-notes-objectives).
    """
    return hashlib.sha1(json.dumps(_canonical_payload(build, skeleton), sort_keys=True, default=str).encode()).hexdigest()


def _file_hash(path: Path) -> str:
    try:
        return hashlib.sha1(_sources.source_bytes(path)).hexdigest()[:12]
    except OSError:
        return "missing"


def _data_files() -> list:
    """Data files an evaluation reads that no other version key covers (review F05): the survival benchmarks, the target
    files, the gear aliases, the bonus-type table, the attack-rate table and the viability labels (envelope anchors).
    Paths are read from the owning modules at call time, so a test can point them at private copies."""
    _, _, damage, gear, scenario, score, _, _, survival = _engine_modules()
    files = [Path(survival.BENCH), Path(gear.ALIAS_PATH), Path(damage.ATTACK_RATES_XML), Path(score.LABELS_PATH),
             ROOT / "data" / "cache" / "bonustypes.json", Path(QUESTS_XML),
             ROOT / "data" / "item-sources.json", Path(_sources.module_path("itemsources"))]     # content map of every memoised core (loop 100)
    files += [Path(p) for p in getattr(score, "ENGINE_DATA_FILES", ())]     # local corrections of upstream data (2026-11-20)
    files += sorted(Path(scenario.TARGETS_DIR).glob("*.json"))
    return files


def _digest(paths, with_names: bool = True) -> str:
    """sha1 over the (file name, bytes) of ``paths``; an unreadable file contributes a ``missing`` marker."""
    h = hashlib.sha1()
    for p in paths:
        p = Path(p)
        h.update(p.name.encode() if with_names else b"")
        try:
            h.update(p.read_bytes())
        except OSError:
            h.update(b"missing")
        h.update(b"\0")
    return h.hexdigest()[:12]


@functools.lru_cache(maxsize=1)
def _data_key() -> str:
    """Content hash of :func:`_data_files` (read once per process: a process prices with the data it started with)."""
    return _digest(_data_files())


@functools.lru_cache(maxsize=1)
def _kb_key() -> str:
    """Content hash of the KB listing (every the KB build files (*.json)): the envelope (max, median, p90, pool size, compression
    caps, novelty sets) is built from it and is baked into memoised cores, so adding, removing or editing a KB build must
    change every key that depends on the envelope (review F05)."""
    return _digest(_kb_paths())


@functools.lru_cache(maxsize=1)
def _engine_key() -> str:
    """Hash of everything that changes an engine number and nothing of this module's own code (envelope key)."""
    _, _, damage, gear, _, score, simparse, _, _ = _engine_modules()
    parts = [score.engine_version(), simparse.extras_version(), damage.MODEL_VERSION, _file_hash(gear.KITS_PATH), _data_key()]
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


@functools.lru_cache(maxsize=1)
def _leveling_key() -> str:
    """Round 6 W-F (design 5.2): LEVELING_VERSION, the leveling module sources and the AoE ledger file go into ``versions_key``."""
    here = Path(__file__).resolve().parent.parent       # ddoengine/ (this file is ddoengine/objectives/identity.py)
    names = ("leveling", "leveling_snapshot", "leveling_gear", "leveling_dims", "leveling_early", "leveling_ref", "leveling_score", "scoring",
             "leveling_criteria", "leveling_par")           # inputs of scoring.final_score (loop 93)
    data = here.parent / "data"
    parts = [_file_hash(_sources.module_path(n)) for n in names] + [
        _file_hash(data / "leveling" / f) for f in ("aoe-sources.json", "par-curves.json")] + [
        _file_hash(data / "calibration" / f) for f in ("role-templates.json", "dps-scale.json")]
    try:
        from .. import leveling as _lv, leveling_dims as _ld
        parts += [str(_lv.LEVELING_VERSION), str(_ld.DIMS_VERSION)]
    except Exception:       # noqa: BLE001 - a broken leveling module must not stop the legacy path
        parts.append("leveling-unavailable")
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]


@functools.lru_cache(maxsize=4)
def _versions_key_for(backend: str) -> str:
    """sha1 of every version that changes an evaluation (design D16): engine files and data, procs / actives / spells files,
    damage model, the data files of :func:`_data_files`, the KB listing (it defines the envelope), legal rules (the rule
    version constant AND the source hash of legal.py, which is not in ``score.ENGINE_FILES``) or the stand-in, the reference
    kits and this module (version constant and source hash). Each key is read once per process."""
    legal = _legal_module()
    rules = getattr(legal, "RULES_VERSION", "legal-unversioned") if legal else f"standin-{_base.LEGAL_BACKEND}"
    legal_src = _file_hash(Path(legal.__file__)) if legal is not None and getattr(legal, "__file__", None) else "none"
    parts = [_engine_key(), str(rules), legal_src, _kb_key(), OBJECTIVES_VERSION, _file_hash(Path(__file__)), _leveling_key()]
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def versions_key() -> str:
    """``_versions_key_for`` of the backend in force: the cache is keyed on ``LEGAL_BACKEND``, so a runtime switch (tests, pool workers) changes the key (engine loop 117)."""
    return _versions_key_for(_base.LEGAL_BACKEND)


versions_key.cache_clear = _versions_key_for.cache_clear        # the tests and the data-refresh paths clear it by this name
versions_key.__doc__ = (_versions_key_for.__doc__ or "") + "\n\n" + (versions_key.__doc__ or "")




def _kb_paths() -> list:
    from .. import buildmodel
    return sorted(buildmodel.BUILDS_DIR.glob("*.json"))



# --------------------------------------------------------------------------- Memo
class Memo:
    """Evaluation memo: a dict plus an optional sqlite3 file (WAL; only the parent process writes it).

    ``get(key)`` / ``put(key, res)`` work on JSON-safe dicts; ``hit_rate()`` is hits / lookups since creation;
    ``flush()`` commits pending rows. ``persist=False`` keeps everything in memory (workers, tests).
    """

    def __init__(self, path: str | Path | None = None, persist: bool = True, max_items: int = 50000):
        self.path = Path(path) if path else MEMO_PATH
        self.persist = persist
        self.max_items = max_items
        self._mem: OrderedDict = OrderedDict()
        self._pending: list = []
        self._con: sqlite3.Connection | None = None
        self.hits = 0
        self.misses = 0

    def _db(self):
        if self._con is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._con = sqlite3.connect(str(self.path), timeout=30)
            self._con.execute("PRAGMA journal_mode=WAL")
            self._con.execute("PRAGMA synchronous=NORMAL")
            self._con.execute("CREATE TABLE IF NOT EXISTS evals (key TEXT PRIMARY KEY, json TEXT NOT NULL, ts REAL)")
            self._con.commit()
        return self._con

    def get(self, key: str, _count: bool = True):
        """Stored result for ``key`` (a fresh dict each call) or ``None``; counts one hit or miss unless ``_count`` is False."""
        text = self._mem.get(key)
        if text is not None:
            self._mem.move_to_end(key)
            self.hits += _count
            return _from_stored(json.loads(text))
        if self.persist:
            try:
                row = self._db().execute("SELECT json FROM evals WHERE key=?", (key,)).fetchone()
            except sqlite3.Error:
                row = None
            if row:
                self._remember(key, row[0])
                self.hits += _count
                return _from_stored(json.loads(row[0]))
        self.misses += _count
        return None

    def get_any(self, keys):
        """First stored result among ``keys`` (variants of one logical lookup) or ``None``; counts one hit or one miss in all."""
        for k in keys:
            hit = self.get(k, False)
            if hit is not None:
                self.hits += 1
                return hit
        self.misses += 1
        return None

    def _remember(self, key, text):
        self._mem[key] = text
        self._mem.move_to_end(key)
        while len(self._mem) > self.max_items:
            self._mem.popitem(last=False)

    def put(self, key: str, res: dict) -> None:
        """Store ``res`` (JSON-safe) under ``key``. Results are kept as json text (about 3 KB each instead of about 17 KB as dicts)."""
        text = json.dumps(res, default=_json_default)      # insertion order kept: a memo hit then iterates its dicts like a fresh result (engine loop 46)
        self._remember(key, text)
        if self.persist:
            self._pending.append((key, text, time.time()))
            if len(self._pending) >= 200:
                self.flush()

    def hit_rate(self) -> float:
        """Share of lookups answered from the memo (0.0 before any lookup)."""
        n = self.hits + self.misses
        return self.hits / n if n else 0.0

    def flush(self) -> None:
        """Commit pending rows to sqlite (no-op without persistence)."""
        if not (self.persist and self._pending):
            return
        try:
            con = self._db()
            con.executemany("INSERT OR REPLACE INTO evals (key, json, ts) VALUES (?,?,?)", self._pending)
            con.commit()
        except sqlite3.Error:
            pass
        self._pending.clear()

    def close(self) -> None:
        """Flush and close the sqlite connection."""
        self.flush()
        if self._con is not None:
            self._con.close()
            self._con = None

    def __len__(self) -> int:
        return len(self._mem)


_TUPLE_KEYS = ("vector", "vector_lo", "vector_hi", "vector_full", "vector_full_lo", "vector_full_hi", "skull_triplet")


def _json_default(o):
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    if isinstance(o, float):
        return o
    return str(o)


def _from_stored(res: dict) -> dict:
    """Restore the tuple-valued keys of a JSON-roundtripped result so that fresh and memoised results look alike."""
    for k in _TUPLE_KEYS:
        if isinstance(res.get(k), list):
            res[k] = tuple(res[k])
    v = res.get("verdict")
    if isinstance(v, dict) and isinstance(v.get("skull"), list):
        v["skull"] = tuple(v["skull"])
    g = res.get("gear")
    if isinstance(g, dict) and isinstance(g.get("top_items"), list):
        g["top_items"] = [tuple(x) for x in g["top_items"]]
    f = (res.get("dps") or {}).get("full")
    if isinstance(f, dict) and isinstance(f.get("slots"), list):
        f["slots"] = [tuple(x) for x in f["slots"]]
    return res


_LOCAL_MEMO = Memo(persist=False, max_items=20000)


def _access_key(access) -> str:
    if access is None:
        return "none"
    k = getattr(access, "key", None)
    if callable(k):
        return str(k())
    return hashlib.sha1(json.dumps(access, sort_keys=True, default=str).encode()).hexdigest()[:12]
