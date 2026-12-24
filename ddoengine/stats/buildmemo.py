"""The gear-independent start of a sheet, computed once per build (engine loop 53).

``SheetValuesMixin.run`` adds to the pool, in this order: the ability components, the feats counted from race / classes / past lives / choices, then the
enhancement, destiny and Reaper tree entries; only afterwards the gear. None of those stages reads the gear (nor the weapon / slot context set from it), so
for one build, one scenario and one data object they give the same pool and the same context fields every time. A gear optimiser or a generator asks for
hundreds of sheets of one build that differ by the gear only: :func:`start` runs the stages once, keeps a private copy of what they leave behind, and starts
every later sheet from a copy of it. The sheet is identical (same pool entries in the same order, same warnings and flags, in the same order).

A second part, :func:`late`, does the same for the sources added after the gear (scenario buffs, guild buffs, the effects of the counted feats): they read
no gear either (but for a Docent armor, which makes them skip the memo), only their place in the pool is after the gear. What is kept is the series of
``Pool.add`` calls they made, compiled (``effects.compile_add``: the fusion keys already built), and replayed on the real pool, so a twin fusing with a
gear entry, or the order of the entries, is exactly what the calls would have done.

Module state lives here: ``_MEMO`` (bounded, least recently used out first) and the counters of ``stats()``. Depends on nothing else in the package.
"""
from __future__ import annotations

import os
import threading
from collections import Counter

#: Builds kept. [D] one entry is about 200 pool entries and the compiled adds of its late part (about 0.5 MB); a gear search uses one build, a gear fit one at a time, 2026-12-08
MEMO_CAP = 12
#: Scenario keys the stages read (``reaper_entries``, ``timed_clicks_off_sheet``). Any other key leaves the start unchanged, except ``skull``, which
#: ``_key`` adds as the derived Reaper leveling profile flag.
SCENARIO_KEYS = ("reaper_points", "reaper_points_level", "reaper_caster", "timed_click_unapplied", "name")
#: Build fields the stages read (``ability_components``, ``collect_feats``, ``add_tree_entries``, ``reaper_entries``, ``setup_levels``).
BUILD_FIELDS = ("race", "level", "classes_by_level", "class_levels", "base_stats", "ability_level_ups", "tomes", "feats", "enhancements",
                "destinies", "reaper", "past_lives")

#: Sight counts of the keys not kept yet. A start is kept at the ``KEEP_AT_SIGHT``-th sight of its key: a generator computes most builds once or twice (the sheet
#: of a candidate and of its kit), and keeping those costs a copy of the pool each for nothing; a gear search or a gear fit repeats one build tens of times.
#: [D] measured on budget-5 generator runs (caster: 986 of 1210 sheets are the first or second sight of a build), 2026-12-08
KEEP_AT_SIGHT = 3
SEEN_CAP = 4096      # [D] hashes, 2026-12-08

#: Guards every change of ``_MEMO`` / ``_SEEN`` and of a kept start's ``late`` dict: the agent's HTTP server and the ranking tool run sheets in threads. Held only for
#: a dict operation, never while a stage runs.
_LOCK = threading.Lock()
_MEMO: dict = {}
_SEEN: dict = {}
_COUNT = {"hit": 0, "miss": 0, "skip": 0}

#: Compiled blocks (engine loop 80): the ``Pool.add`` calls of one feat (``add_feat_effects``) or of one tree entry (``add_tree_entries``) are kept as
#: ``compile_add`` ops and replayed with ``Pool.add_compiled``. A block is a pure function of its key (feat name, count, prefix, Docent value; tree, item,
#: selection, first rank, ranks, label, timed-click flag) and of the data object, which the value holds so its ``id`` cannot be reused. ``DDO_BLOCKS=0`` switches
#: them off; ``DDO_BLOCK_CHECK=1`` builds every block's pool both ways and asserts equality. Read once at import.
USE_BLOCKS = os.environ.get("DDO_BLOCKS") != "0"
CHECK = os.environ.get("DDO_BLOCK_CHECK") == "1"
#: Blocks kept (cleared when full). [D] one block is a few dozen op tuples that share the data's effect dicts (about 5 KB); 8192 is about 40 MB at worst, 2026-12-16
BLOCK_CAP = 8192
_BLOCKS: dict = {}
_BCOUNT = {"hit": 0, "miss": 0, "check": 0}


class _Recorder:
    """Stands for a ``Pool`` while a block runs its original ``add`` calls: keeps them as compiled ops."""

    def __init__(self, compile_add) -> None:
        self.ops: list = []
        self._compile = compile_add

    def add(self, effect, origin, source, slot=None) -> None:
        self.ops.extend(self._compile(effect, origin, source, slot))


def _pool_state(pool) -> tuple:
    return ([(e.type, e.origin, e.source, tuple(e.sources), e.stacks, e.list_name, e.slot, id(e.effect)) for e in pool.entries], list(pool._fused),
            {t: [i for i, _x in v] for t, v in pool._by_type.items()})


def block(engine, key: tuple, direct, compile_add):
    """``(data, ops, flags)`` of the block ``key``, built by running ``direct(pool, flag)`` (the original ``add`` / ``flag`` calls) on a recorder, or ``None`` when
    blocks are off. The caller replays ``ops`` with ``Pool.add_compiled`` and calls ``engine.flag`` on each of ``flags``."""
    if not USE_BLOCKS:
        return None
    full = (id(engine.data),) + key
    blk = _BLOCKS.get(full)
    if blk is None or blk[0] is not engine.data:
        rec, flags = _Recorder(compile_add), []
        direct(rec, flags.append)
        blk = (engine.data, rec.ops, tuple(flags))
        with _LOCK:
            if len(_BLOCKS) >= BLOCK_CAP:
                _BLOCKS.clear()
            _BLOCKS[full] = blk
        _BCOUNT["miss"] += 1
    else:
        _BCOUNT["hit"] += 1
    if CHECK:
        _BCOUNT["check"] += 1
        a, b, flags = type(engine.pool)(), type(engine.pool)(), []
        direct(a, flags.append)
        b.add_compiled(blk[1])
        if _pool_state(a) != _pool_state(b) or tuple(flags) != blk[2] or [(e.stacks, e.sources) for e in a.entries] != [(e.stacks, e.sources) for e in b.entries]:
            raise AssertionError(f"[stats] compiled block differs from its calls: {key!r}. Fix: run with DDO_BLOCKS=0 and report the key.")
    return blk


def block_stats() -> dict:
    """``{"hit", "miss", "check", "kept"}`` of the compiled blocks."""
    return dict(_BCOUNT, kept=len(_BLOCKS))


def reset() -> None:
    """Forget every kept start (tests that patch the data or the scenarios)."""
    with _LOCK:
        _MEMO.clear()
        _SEEN.clear()
        for k in _COUNT:
            _COUNT[k] = 0
        _BLOCKS.clear()
        for k in _BCOUNT:
            _BCOUNT[k] = 0


def stats() -> dict:
    """``{"hit", "miss", "skip", "kept"}``: calls served from a kept start, computed (first sight: nothing kept; later: kept), computed and not kept
    (unkeyable input), builds kept."""
    return dict(_COUNT, kept=len(_MEMO))


def _key(engine):
    """Hashable key of every input of the stages, or ``None`` when one cannot be keyed (the stages then run as before). Built from ``repr`` of plain
    data (dicts, lists, strings, numbers): the same content gives the same text, a different one a different text."""
    build, sc = engine.build, engine.sc
    try:
        fields = tuple(getattr(build, f, None) for f in BUILD_FIELDS)
        # reaper_entries also reads skull, but only through this boolean (Reaper leveling profile), so it keys the start instead of the raw skull
        scen = tuple(sc.get(k) for k in SCENARIO_KEYS) + (sc.get("reaper_points_level") is not None and int(sc.get("skull") or 0) > 0,)
        params = tuple(sorted(engine.params.items())) if engine.params else ()
        key = (id(engine.data), engine.level, repr(fields), repr(scen), repr(params), bool(engine.ctx.builder_fidelity))
        hash(key)
    except Exception:           # noqa: BLE001 - an input that cannot be keyed (exotic scenario value) just skips the memo
        return None
    return key


def _stages(engine) -> None:
    """The stages themselves, in the order ``run`` always had."""
    engine.add_ability_sources()
    engine.collect_feats()
    engine.add_tree_entries(engine.build.enhancements, "Enh")
    engine.add_tree_entries(engine.build.destinies, "Destiny")
    engine.add_tree_entries(engine.reaper_entries(), "Reaper")


def _capture(engine, warns: list, flags: list) -> dict:
    """What the stages left on the engine, as private copies."""
    ctx = engine.ctx
    return {"data": engine.data, "pool": engine.pool.clone(), "reaper_assumed": engine.reaper_assumed, "feat_count": dict(engine.feat_count),
            "ab_parts": {k: dict(v) for k, v in engine.ab_parts.items()}, "abilities_base": dict(ctx.abilities_base), "feats": dict(ctx.feats),
            "feats_trained": ctx.feats_trained, "feats_pre_grant": dict(ctx.feats_pre_grant) if ctx.feats_pre_grant is not None else None,
            "enhancements": dict(ctx.enhancements), "ap_by_tree": dict(ctx.ap_by_tree), "warns": tuple(warns), "flags": tuple(flags), "late": {}}


def _restore(engine, kept: dict) -> None:
    """Puts a copy of a kept start on a fresh engine and replays its warnings and flags through ``warn`` / ``flag`` (same order, same de-duplication)."""
    ctx = engine.ctx
    engine.pool = kept["pool"].clone()
    engine.reaper_assumed = kept["reaper_assumed"]
    engine.feat_count = Counter(kept["feat_count"])
    engine.ab_parts = {k: dict(v) for k, v in kept["ab_parts"].items()}
    ctx.abilities_base = dict(kept["abilities_base"])
    ctx.feats = dict(kept["feats"])
    ctx.feats_trained = kept["feats_trained"]
    pre = kept["feats_pre_grant"]
    ctx.feats_pre_grant = dict(pre) if pre is not None else None
    ctx.enhancements = dict(kept["enhancements"])
    ctx.ap_by_tree = dict(kept["ap_by_tree"])
    for text in kept["warns"]:
        engine.warn(text)
    for name in kept["flags"]:
        engine.flag(name)


def start(engine) -> None:
    """Runs (or restores) the gear-independent stages on ``engine``: the pool gets the ability, feat and tree sources, the context its feats,
    enhancements and ability bases. Must be called after ``setup_levels`` and before any gear effect is added."""
    key = _key(engine)
    engine._memo_key = key
    if key is None:
        _COUNT["skip"] += 1
        _stages(engine)
        return
    with _LOCK:
        kept = _MEMO.pop(key, None)
        if kept is not None and kept["data"] is engine.data:
            _MEMO[key] = kept                   # most recently used last
    if kept is not None and kept["data"] is engine.data:
        _COUNT["hit"] += 1
        _restore(engine, kept)
        return
    seen = hash(key)                              # the hash stands for the key: a collision only keeps a start one sight early
    with _LOCK:
        n = _SEEN.get(seen, 0) + 1
        if n < KEEP_AT_SIGHT:
            if n == 1 and len(_SEEN) >= SEEN_CAP:
                _SEEN.pop(next(iter(_SEEN)), None)
            _SEEN[seen] = n
        else:
            _SEEN.pop(seen, None)
    if n < KEEP_AT_SIGHT:
        _COUNT["miss"] += 1
        _stages(engine)
        return
    # Record the calls of ``warn`` / ``flag`` (a text that is already on the engine from the gear stages is not added twice, so the engine's own
    # lists cannot tell what the stages said). The instance attributes are removed again before anything else runs.
    warns: list = []
    flags: list = []
    real_warn, real_flag = engine.warn, engine.flag

    def warn(text):
        warns.append(text)
        real_warn(text)

    def flag(name):
        flags.append(name)
        real_flag(name)

    pool0 = engine.pool
    engine.warn, engine.flag = warn, flag
    try:
        _stages(engine)
    finally:
        del engine.warn, engine.flag
    _COUNT["miss"] += 1
    if engine.pool is not pool0 or engine.levels or engine.breakdowns or engine.values or engine.pooled_feats or engine.granted_done_n:
        return                                   # a stage left more than the known state: keep nothing
    entry = _capture(engine, warns, flags)
    with _LOCK:
        while len(_MEMO) >= MEMO_CAP:
            _MEMO.pop(next(iter(_MEMO)), None)
        _MEMO[key] = entry


def _late_key(engine):
    """Key part of the after-gear sources (the feats counted are part of the build key): the scenario buffs and the guild level; ``None`` when a
    Docent armor makes a Body feat read the gear (``docent_body_value``)."""
    for name in engine.feat_count:
        if name in engine.DOCENT_FEAT_KEY and engine.docent_body_value(name) is not None:
            return None
    try:
        key = (tuple(engine.sc.get("buffs") or ()), engine.guild_level())
        hash(key)
    except Exception:           # noqa: BLE001 - an input that cannot be keyed just skips the memo
        return None
    return key


def _late_stages(engine) -> None:
    engine.add_scenario_buffs()
    engine.add_guild_buffs()
    engine.add_feats_to_pool()


def late(engine, compile_add) -> None:
    """Runs (or replays) ``add_scenario_buffs``, ``add_guild_buffs`` and ``add_feats_to_pool`` on ``engine``, after its gear effects were added.
    ``compile_add`` is ``effects.compile_add`` (passed in so this module imports nothing)."""
    key, lkey = getattr(engine, "_memo_key", None), None
    kept = _MEMO.get(key) if key is not None else None
    if kept is not None and kept["data"] is engine.data:
        lkey = _late_key(engine)
    if lkey is None:
        _late_stages(engine)
        return
    prog = kept["late"].get(lkey)       # one dict read; a start evicted meanwhile stays valid in this call
    if prog is not None:
        engine.pool.add_compiled(prog["ops"])
        engine.pooled_feats = dict(prog["pooled_feats"])
        for text in prog["warns"]:
            engine.warn(text)
        for name in prog["flags"]:
            engine.flag(name)
        return
    warns: list = []
    flags: list = []
    adds: list = []             # ``Pool.add`` argument tuples and, for a block, its compiled ops (a list), in call order
    pool = engine.pool
    real_warn, real_flag, real_add, real_addc = engine.warn, engine.flag, pool.add, pool.add_compiled

    def warn(text):
        warns.append(text)
        real_warn(text)

    def flag(name):
        flags.append(name)
        real_flag(name)

    def add(effect, origin, source, slot=None):
        adds.append((effect, origin, source, slot))
        real_add(effect, origin, source, slot)

    def add_compiled(ops):
        adds.append(ops)
        real_addc(ops)

    feats0, count0 = dict(engine.pooled_feats), dict(engine.feat_count)
    engine.warn, engine.flag, pool.add, pool.add_compiled = warn, flag, add, add_compiled
    try:
        _late_stages(engine)
    finally:
        del engine.warn, engine.flag, pool.add, pool.add_compiled
    if feats0 or engine.feat_count != count0 or engine.levels or engine.breakdowns or engine.values:
        return                                   # a stage left more than the known state: keep nothing
    ops: list = []
    for rec in adds:
        ops.extend(rec if isinstance(rec, list) else compile_add(*rec))
    prog = {"ops": ops, "pooled_feats": dict(engine.pooled_feats), "warns": tuple(warns), "flags": tuple(flags)}
    with _LOCK:
        if len(kept["late"]) >= 4:
            kept["late"].clear()
        kept["late"][lkey] = prog
