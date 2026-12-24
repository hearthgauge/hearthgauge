"""KB listing, content hash, mining of the level-36 builds into records, the JSON cache and the per-engine id lists.

Depends on ``core`` only (plus the engine modules ``buildmodel``, ``cache``, ``damage``, ``gear``, ``score``, ``stats``, ``scenario``).
Entry points: :func:`build_catalog`, :func:`kb_ids`, :func:`role_ids`, :func:`engine_of`, :func:`engine_sizes`.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path

from .. import buildmodel, cache, damage, gear, score, stats
from .. import scenario as scenario_mod
from . import own as own_mod
from .core import CATALOG_VERSION, CatalogError, GEN_DIR, MIN_ENGINE_SEEDS, _BUILD_MEMO, _POOLS, _objectives, _sibling


# --------------------------------------------------------------------------- KB listing and cache key
def _kb_files() -> list[Path]:
    return sorted(buildmodel.BUILDS_DIR.glob("*.json"))


_HASH_MEMO: dict = {}


def _kb_signature() -> tuple:
    """Cheap fingerprint of the KB listing (names, sizes, mtimes) used to memoise the content hash in-process."""
    out = []
    for f in _kb_files():
        st = f.stat()
        out.append((f.name, st.st_size, st.st_mtime_ns))
    own = own_mod.own_files()
    if own:                      # the own folder joins the fingerprint only when it holds builds: an empty folder changes nothing
        for f in own + [Path(own_mod.OWN_DIR) / own_mod.MANIFEST]:
            st = f.stat() if f.exists() else None
            out.append(("own:" + f.name, st and st.st_size, st and st.st_mtime_ns))
    return tuple(out)


def _kb_hash() -> str:
    """Content hash of the KB files plus the versions that change a mined structure (spec 7.1)."""
    sig = _kb_signature()
    if _HASH_MEMO.get("sig") == sig:
        return _HASH_MEMO["hash"]
    h = hashlib.sha1()
    for f in _kb_files():
        h.update(f.name.encode())
        h.update(f.read_bytes())
    own = own_mod.own_files()
    if own:                      # same rule: the hash of an empty own folder is the hash of the KB alone
        for f in own:
            h.update(b"own:" + f.name.encode())
            h.update(f.read_bytes())
        man = Path(own_mod.OWN_DIR) / own_mod.MANIFEST
        if man.exists():
            h.update(man.read_bytes())
    legal = _sibling("legal")
    objectives = _sibling("objectives")
    h.update(("legal:" + str(getattr(legal, "RULES_VERSION", "absent"))).encode())
    try:
        ov = objectives.versions_key()
    except Exception:  # noqa: BLE001 - objectives is a sibling that may be absent or unfinished: use the engine version
        ov = "engine:" + score.engine_version()
    h.update(("objectives:" + str(ov)).encode())
    h.update(("catalog:" + CATALOG_VERSION).encode())
    _HASH_MEMO.update({"sig": sig, "hash": h.hexdigest()[:12]})
    return _HASH_MEMO["hash"]


def _id8(ref: str) -> str:
    return Path(str(ref)).stem[:8]


def _seed_id(ref: str) -> str:
    """Id of an explicit seed reference: the 8-character id of a bare KB id, else the full stem of a build file (a file stem is never
    cut, so two files that share their first 8 characters stay two seeds)."""
    return Path(str(ref)).stem[:8] if _is_bare_id(ref) else Path(str(ref)).stem


def _is_bare_id(ref: str) -> bool:
    """True when ``ref`` is a bare KB id (no directory, no suffix) rather than a build file path."""
    p = Path(str(ref))
    return str(ref) == p.name and not p.suffix


# --------------------------------------------------------------------------- mining
_DATA_MEMO: dict = {}


def _memo(name: str, data, fn):
    hit = _DATA_MEMO.get(name)
    if hit is None or hit[0] is not data:
        hit = (data, fn())
        _DATA_MEMO[name] = hit
    return hit[1]


def _tree_index(data) -> dict:
    """``{(tree, internal): item}`` of the cache (identity is (tree, InternalName), never the display name)."""
    return _memo("tindex", data, lambda: {(t["name"], it.get("internal")): it for t in data.trees.values() for it in t["items"]})


def _dup_names(data) -> set:
    """Display names carried by more than one tree element (162 today): effects.py matches requirements by display name."""
    def make():
        c = Counter(it["name"] for t in data.trees.values() for it in t["items"])
        return {n for n, k in c.items() if k > 1}
    return _memo("dups", data, make)


def _entry(e: dict, tindex: dict) -> list:
    """Compact enhancement entry ``[tree, internal, item, selection, ranks, tier, min_spent, ap]``."""
    it = tindex.get((e.get("tree"), e.get("internal"))) or {}
    legal = _sibling("legal")
    ms = legal.legal_index._item_min_spent(it, e.get("selection")) if legal is not None else int(it.get("min_spent") or 0)   # the chosen selection's gate counts
    return [e.get("tree"), e.get("internal"), e.get("item"), e.get("selection"), int(e.get("ranks") or 1),
            int(e.get("tier") or 0), ms, int(e.get("ap") or 0)]


def _gear_of(build, sheet_cov: dict, data) -> dict:
    """Chosen gear set of a KB build as ``{"slots": {slot: {item, augments}}, "filigrees", "artifact_filigrees"}``."""
    index = gear._index_for(data)
    entries = gear.parse(build.gear_text or "")
    names = gear.gear_sets(entries)
    records = [gear._match_entry(e, index, 36) for e in entries]
    chosen = gear.auto_gear_set(records, names)["chosen"] if len(names) > 1 else (names[0] if names else None)
    mine = [r for r in records if r["entry"]["slot_header"] == chosen]
    placed, _ = gear.place_items(mine)
    slots = {}
    for slot, (item, augs) in gear._kit_slot_items(placed).items():
        if item:
            slots[slot] = {"item": item, "augments": list(augs)}
    return {"slots": slots,
            "filigrees": [f["name"] for r in mine for f in r["filigrees"] if f["name"]],
            "artifact_filigrees": [f["name"] for r in mine for f in r["artifact_filigrees"] if f["name"]]}


def _record(path: Path, data, tindex: dict, sc: dict, build=None, own: dict | None = None) -> dict | None:
    """Everything the catalog keeps about one KB build (None when the build is not level 36, or when ``damage.detect_engine`` finds no evidence of an engine).

    ``build`` and ``own`` (the :func:`own.source_info` dict) are given for a build of the player's own folder: the record then carries an ``own`` key."""
    b = build if build is not None else buildmodel.load(str(path))
    if b.level != 36:
        return None
    sheet = stats.compute(b, sc)
    cov = sheet["coverage"]["gear"]
    engine, escores = damage.detect_engine(b, sheet)
    if engine is None:          # round 8: no evidence of an engine (a blank KB build: no tree, feat, gear or name): not mined, it can seed or fill no pool
        return None
    raw = b.raw or {}

    def _int(x):
        try:
            return int(x)
        except (TypeError, ValueError):
            return 0

    gear_doc = _gear_of(b, cov, data)
    order = list(dict.fromkeys(b.classes_by_level))
    rid = own_mod.own_id(path) if own else path.stem[:8]
    rec = {
        "id": rid, "uuid": rid if own else path.stem, "name": b.name, "engine": engine, "engine_scores": escores,
        "contradictions": list(score.engine_contradictions(b, engine) or []),
        "adequate": bool(gear.gear_adequate(cov)),
        "complete": bool((cov.get("lines") or 0) >= score.KB_MIN_LINES and (cov.get("ratio") or 0) >= score.KB_MIN_RATIO),
        "gear_lines": cov.get("lines") or 0, "gear_ratio": round(float(cov.get("ratio") or 0), 3),
        "gear_grade": (cov.get("profile") or {}).get("grade"),
        "race": b.race, "alignment": b.alignment, "split": dict(b.class_levels), "class_order": order,
        "enh": [_entry(e, tindex) for e in b.enhancements],
        "dest": [_entry(e, tindex) for e in b.destinies],
        "feats": [[int(f.get("level") or 0), f.get("name"), f.get("slot")] for f in b.feats],
        "gear": gear_doc, "stances": list(b.stances or []),
        "past_lives": {k: dict(v) for k, v in (b.past_lives or {}).items()},
        "tomes": dict(b.tomes or {}), "point_buy": b.point_buy,
        "views": _int(raw.get("views")), "likes": _int(raw.get("likes")), "author": raw.get("author"),
        "game_update": b.game_update, "date": b.date,
    }
    if own:
        rec["own"] = {k: own.get(k) for k in ("file", "name", "author", "url", "added")}
    return rec


def _own_record(path: Path, data, tindex: dict, sc: dict) -> tuple[dict | None, str | None]:
    """``(record, None)`` for a usable build of the own folder, else ``(None, reason)``; the reason ends with a ``Fix:`` sentence."""
    info = own_mod.source_info(path)
    try:
        b = own_mod.load_own(path, data)
    except Exception as exc:  # noqa: BLE001 - any unreadable file is reported and skipped, never raised
        return None, f"does not parse: {type(exc).__name__}: {exc}. Fix: export the build again, or remove the file from {own_mod.OWN_DIR.name}/."
    if b.level != 36:
        return None, (f"level {b.level}: only level-36 builds seed the generator. Fix: add the build as it stands at level 36 "
                      "(finish the levelling plan in DDO Builder, or set Level in the file).")
    legal = _sibling("legal")
    if legal is not None:
        rep = legal.check(b, data)
        if not rep.get("ok"):
            first = "; ".join(str(e) for e in (rep.get("errors") or [])[:3])
            return None, f"illegal: {first}. Fix: correct the build in DDO Builder (or the file) until the rules check passes."
    rec = _record(path, data, tindex, sc, build=b, own=info)
    if rec is None:
        return None, ("no evidence of an engine (no tree, feat, gear or name points to a damage style). "
                      "Fix: fill the enhancement trees, feats and gear of the build.")
    return rec, None


def _mine(data) -> dict:
    """Mine the whole KB (about 30 s warm): one record per level-36 build plus the engine buckets."""
    sc = scenario_mod.get("P0")
    tindex = _tree_index(data)
    records = []
    for path in _kb_files():
        rec = _record(path, data, tindex, sc)
        if rec:
            records.append(rec)
    own_loaded, own_skipped, seen = [], [], {}
    for path in own_mod.own_files():
        rec, why = _own_record(path, data, tindex, sc)
        if rec is not None and rec["id"] in seen:
            rec, why = None, (f"same content as {seen[rec['id']]} ({rec['id']}). Fix: remove the duplicate file.")
        if rec is None:
            own_skipped.append({"file": path.name, "reason": why})
            continue
        seen[rec["id"]] = path.name
        records.append(rec)
        own_loaded.append({"id": rec["id"], **rec["own"], "engine": rec["engine"]})
    records.sort(key=lambda r: r["id"])
    engines: dict = {}
    for r in records:
        e = engines.setdefault(r["engine"], {"ids": [], "adequate_ids": [], "contradiction_ids": []})
        if r["contradictions"]:
            e["contradiction_ids"].append(r["id"])
            continue
        e["ids"].append(r["id"])
        if r["adequate"]:
            e["adequate_ids"].append(r["id"])
    doc = {"version": CATALOG_VERSION, "records": records, "engines": dict(sorted(engines.items()))}
    if own_loaded or own_skipped:      # absent without own builds: the document of an empty own folder is the one of the KB alone
        doc["own"] = {"loaded": own_loaded, "skipped": own_skipped}
    return doc


_CATALOG: dict = {}


def _catalog_path(h: str) -> Path:
    return GEN_DIR / f"catalog-{h}.json"


def build_catalog(data=None, force: bool = False) -> dict:
    """Mine the 107 KB builds (engine, race, split, trees, feats, destinies, gear) and cache the result as JSON.

    The cache file is ``data/generated/catalog-<hash>.json`` (hash of the KB contents, ``legal.RULES_VERSION`` and
    ``objectives.versions_key()``); the design names ``data/cache/generate/`` but this agent only owns ``data/generated/``.
    """
    if not force and _CATALOG.get("doc") is not None:        # in-process fast path: call build_catalog(force=True) to refresh
        return _CATALOG["doc"]
    h = _kb_hash()
    path = _catalog_path(h)
    doc = None
    if not force and path.exists():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if doc.get("version") != CATALOG_VERSION:
                doc = None
        except (OSError, ValueError):
            doc = None
    if doc is None:
        data = data if data is not None else cache.load()
        doc = _mine(data)
        doc["hash"] = h
        GEN_DIR.mkdir(parents=True, exist_ok=True)
        for old in GEN_DIR.glob("catalog-*.json"):             # stale mined catalogs only (never the summary)
            if re.fullmatch(r"catalog-[0-9a-f]{12}\.json", old.name) and old != path:
                with contextlib.suppress(OSError):
                    old.unlink()
        tmp = path.with_suffix(f".{os.getpid()}.tmp")             # loop 131: one temporary file per process, two processes building at once no longer race on it
        tmp.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(path)
    doc["hash"] = h
    _CATALOG.clear()
    _CATALOG.update({"hash": h, "doc": doc, "by_id": {r["id"]: r for r in doc["records"]}})
    _POOLS.clear()
    _BUILD_MEMO.clear()
    return doc


def _records() -> dict:
    """Records by id8 (builds the catalog on first use)."""
    build_catalog()
    return _CATALOG["by_id"]


def engine_of(build_id: str) -> str:
    """Detected engine of a KB build (id8, full id or path); raises CatalogError for an unknown id.

    The record is ``damage.detect_engine`` run once at mining (P0 sheet of the build as published, the same call as ``leveling_criteria.engine_of_build``);
    the cache file is keyed on the engine files, so it cannot outlive a change of the classifier. A build the classifier leaves undetected has no record."""
    rec = _records().get(_id8(build_id))
    if rec is None:
        raise CatalogError(f"unknown KB build {build_id!r} (only level-36 builds with evidence of an engine are mined: a blank page, where "
                           "damage.detect_engine answers (None, {}), has none). Fix: pass an id from kb_ids().")
    return rec["engine"]


_TANK_SAYS = "says tank"


def _role_member(engine: str | None, rec: dict) -> bool:
    """A KB build whose detection is ambiguous between the tank or healer engine and another family counts as a build of the role engine.

    Round 6 (src#maint-agent-eval section 7 item 1): ``df77d066`` ("Endgame Healer Cleric (Tanky!)", Cleric 17, adequate gear) scores caster 38 /
    healer 36 and was filed under ``caster`` only, so the healer engine had two inadequate-gear KB builds and no seed that survived. The rule is
    :func:`objectives.role_engine_ambiguous` (75 % of the winner's score), the same one the engine lock applies; level D."""
    return (engine in _objectives().ROLE_LOCK_ENGINES and _objectives().role_engine_ambiguous(engine, rec.get("engine_scores")))


def _real_contradictions(engine: str | None, rec: dict) -> list:
    """``rec["contradictions"]`` without the "name says tank" reason when the engine asked for is the healer or tank engine: both engines are
    exempt from the damage axis, which is the harm that reason names (``a8e06c4c`` "FvS 1st life Tank/Healz" is a healer-engine build; round 6)."""
    if engine in _objectives().ROLE_LOCK_ENGINES:
        return [c for c in rec["contradictions"] if _TANK_SAYS not in c]
    return rec["contradictions"]


def kb_ids(engine: str | None = None, *, adequate: bool = False, contradictions: bool = False) -> list[str]:
    """Sorted id8 list of the KB builds of an engine (all engines when None).

    Builds whose engine contradicts their name or class mix (``score.engine_contradictions``) are excluded unless
    ``contradictions=True``; ``adequate=True`` keeps only builds whose gear is adequate (``gear.gear_adequate``).
    """
    out = []
    for rid, r in sorted(_records().items()):
        if engine is not None and r["engine"] != engine:
            continue
        if r["contradictions"] and not contradictions:
            continue
        if adequate and not r["adequate"]:
            continue
        out.append(rid)
    return out


#: What changes when ``data/builds`` (the scraped base) is absent, measured in a copy without it (2026-12-22). Said at every run, never silent.
NO_BASE_NOTICES = (
    "no published KB (data/builds is absent): pools, templates and seeds come from the builds in data/my-builds/ only.",
    "objectives.kb_envelope has no pool: objectives.evaluate flags engine_unsupported, novelty and the KB ratios are empty, and its scalar "
    "values are not comparable with a run that has the base (the order of candidates inside one run still is).",
    "leveling_early.leveling_pool and leveling_ref.pool_ids are empty: leveling indices that compare with the Leveling-tagged KB pool are unavailable; "
    "the first seed of a leveling run falls back to the quality order.",
    "figures of a build you load are unchanged: sheet, rules check, damage, survival, leveling score and gear reference kits do not read the base "
    "(checked on sample builds with and without it).",
)


def base_present() -> bool:
    """True when ``data/builds`` holds at least one KB build."""
    return bool(_kb_files())


def base_notices() -> list[str]:
    """The loud statements of what is degraded without the scraped base (empty when the base is present)."""
    return [] if base_present() else list(NO_BASE_NOTICES)


def no_builds_message() -> str:
    """The error text of a run that has neither the base nor a usable own build; it lists why the own files were skipped."""
    doc = _CATALOG.get("doc") or {}
    skipped = (doc.get("own") or {}).get("skipped") or []
    why = "".join(f"\n  {o['file']}: {o['reason']}" for o in skipped)
    return ("the generator has no build to start from: data/builds is absent and data/my-builds/ holds no usable level-36 build."
            + (f" Skipped:{why}" if why else "")
            + "\nFix: add one or more of your own builds with `python -m ddoengine.catalog --add <file.DDOBuild|build.txt|ddobuildhub.json>` "
              "or `python ddobh.py add <ddobuildhub link>`, then check them with `python -m ddoengine.catalog --own`; "
              "or pass a build file with --seeds.")


def role_ids(engine: str, *, adequate: bool = False) -> list[str]:
    """``kb_ids(engine)`` plus, for the tank and healer engines, the KB builds that belong to the role without winning its detection.

    Round 6 (src#maint-agent-eval section 7 item 1): ``kb_ids`` partitions the KB by detected engine (every build in one engine), which left
    the healer engine two inadequate-gear Sacred Fist builds and no seed that survived. Two kinds of build join the role here: those whose
    detection is ambiguous (:func:`_role_member`, ``df77d066`` caster 38 / healer 36) and those whose only contradiction is "name says tank"
    (:func:`_real_contradictions`, ``a8e06c4c``). Seed selection and the cold start use this list; the partition, the pools and the thin-engine
    tables keep ``kb_ids``. Any other engine: the same as ``kb_ids``."""
    if engine not in _objectives().ROLE_LOCK_ENGINES:
        return kb_ids(engine, adequate=adequate)
    out = []
    for rid, r in sorted(_records().items()):
        if r["engine"] != engine and not _role_member(engine, r):
            continue
        if _real_contradictions(engine, r):
            continue
        if adequate and not r["adequate"]:
            continue
        out.append(rid)
    return out


def engine_sizes() -> dict:
    """Per engine ``{"builds", "adequate", "contradictions", "seeds_possible"}`` (the thin-engine table of the report)."""
    doc = build_catalog()
    out = {}
    for eng, e in doc["engines"].items():
        out[eng] = {"builds": len(e["ids"]), "adequate": len(e["adequate_ids"]),
                    "contradictions": len(e["contradiction_ids"]),
                    "thin": len(e["adequate_ids"]) < MIN_ENGINE_SEEDS}
    return out
