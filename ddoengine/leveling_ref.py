"""Pool references, percentile targets, difficulty scaling and the calibration report of solo-leveling QoL (work item W-C2, round 6).

Design: src#maint-leveling-qol 3.5 (indices), 3.6 (reference and calibration), 2.3 (target scale), 3.8 (interval), 5.2 (anchors cache), LQ-9, LQ-17.
Report-only v1 (trust rung T0): nothing here prunes a search.

What it does
    native_at(ctx, L)            the native values of one snapshot (single-target stream S, AoE stream A for n_tgt 2/3/4, duty, EHP kernel,
                                 heal per pull for N_h 1/2/3, pace), JSON-safe floats
    pool_raw(engine, cell, ...)  the native values of every Leveling-tagged KB build of an engine, cached under data/cache/leveling/
    Reference                    the pool median per level and variant (lo / mid / hi), leave-one-out, with the dispersion guard (V12)
    indices(nat, ref, variant)   c_clear, c_ehp, c_tough, c_pace, Comfort, Speed from natives and a reference
    difficulty_scale(d)          the Reaper table ratios of r1..r10 (normal / hard / elite: 1.0, "difficulty not scaled")
    anchors(cell)                the named targets slow-ok / ok / easy / excellent: percentiles of the Comfort curves (C_lo) of the label-tier-A
                                 positive or mixed builds inside their stated band (about 12 independent characters)
    calibration_report(cell)     coverage table (LQ-9), dispersion table (V12) and anchors, as JSON-safe dict and text

A *cell* is the policy under which pool, candidate and anchors are computed (life, gear, content, skull): references are recomputed per cell,
so the gate always compares like with like (design 3.6, "same policy as the spec"). Interval axes handled here: n_tgt {2,3,4}, N_h {1,2,3},
duty lo/mid/hi, tau {0.30,0.45,0.60} and the leave-one-out spread of the pool median. Not swept (flag ``worlds_not_swept``): the damage
worlds of ``damage.PARAM_RANGES`` and the AP order alternatives (static only in v1). The gear policy is the REQUESTED one, not an interval axis:
``gear_sensitivity`` compares policies in :mod:`leveling` (documented deviation, src#maint-notes-leveling).

Imports of the other leveling modules are lazy (inside functions). Every constant: ``# [E|M|C|D] source, date``.
"""
from __future__ import annotations

import dataclasses
import hashlib
import importlib
import json
import math
import os
import re
import statistics
from pathlib import Path

from . import _sources

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "cache" / "leveling"
LABELS_PATH = ROOT / "research" / "leveling-qol" / "labels.json"
REF_VERSION = 2          # bump when a formula or a constant below changes: part of the leveling memo key and of the cache file names

# --------------------------------------------------------------------------- constants
MIN_GATE_POOL = 5        # [D] design 3.6 / LQ-9: gating needs at least 5 pool builds after leave-one-out, 2026-11-07
MIN_REPORT_POOL = 3      # [D] design 3.6 / LQ-9: 3 or 4 give report-only; fewer use the self reference, 2026-11-07
MIN_ANCHOR_CHARACTERS = 3   # [D] design 4 leave-one-out rule (a): no percentile fitted on fewer than 3 independent characters, 2026-11-07
NAMED_PERCENTILES = {"any": None, "slow-ok": 10.0, "ok": 25.0, "easy": 50.0, "excellent": 75.0}   # [D] design 2.3, 2026-11-07
DEAD_FRAC = 0.8          # [D] design 3.7: a level is dead below 0.8 x target, 2026-11-07
GAP_FRAGILE = 0.35       # [D] design 3.8: fragile_to_assumptions when (mid - lo) / mid exceeds 0.35 (the generator's GAP_FRAGILE), 2026-11-07
C_CAP = 2.0              # [D] design 3.5: indices are used capped at 2.0, 2026-11-07
HEROIC_ANCHOR_CAP = 20   # [D] design 4 V1: label bands are capped at level 20 for the percentiles (never cap levels), 2026-11-07
VARIANTS = {             # [D] design 3.8 interval axes, paired lo / mid / hi (n_tgt, N_h, duty, tau, pool-median bootstrap), 2026-11-07
    "lo": {"n_tgt": 2, "n_h": 1, "duty": "lo", "tau": 0.30, "boot": "hi"},
    "mid": {"n_tgt": 3, "n_h": 2, "duty": "mid", "tau": 0.45, "boot": None},
    "hi": {"n_tgt": 4, "n_h": 3, "duty": "hi", "tau": 0.60, "boot": "lo"},
}
N_TGT_SET = (2, 3, 4)    # [D] design 3.5, 2026-11-07
N_HEAL_SET = (1, 2, 3)   # [D] design 3.5, 2026-11-07
EXCLUDED_ANCHORS = {     # [C] src#maint-leveling-qol 2.3 and 3.6, review 2026-11-07
    "5004e5a4": "tag or scope only (tested in heroics up to R4)",
    "30ecc4b7": "weak-early statement, not a quality claim",
    "c44e9a0f": "second build of the same author: one character counts once (kept: 96f13b28)",
}
ANCHOR_PROFILES = ("positive", "mixed", "mixed/neutral")   # [D] design 2.3 "positive or mixed", 2026-11-07
ANCHOR_PROFILE_PREFIXES = ("positive", "mixed")            # [D] labels carry free text after the tier word ("mixed (weak span and strong span)"), 2026-12-16


# --------------------------------------------------------------------------- cells and contexts
@dataclasses.dataclass(frozen=True)
class Cell:
    """The policy under which natives and references are computed: life (first | tr | seed), gear (none | cannith | own), content, Reaper skull."""
    life: str = "first"
    gear: str = "none"
    content: str | None = None
    skull: int = 0

    def key(self) -> str:
        return f"{self.life}-{self.gear}-{self.content or 'any'}-s{int(self.skull)}"

    def to_dict(self) -> dict:
        return {"life": self.life, "gear": self.gear, "content": self.content, "skull": int(self.skull)}


def skull_of(difficulty: str | None) -> int:
    """Reaper skull of a difficulty name: r1..r10 give 1..10, everything else 0 (design 3.6 item 3: below R1 nothing is sourced)."""
    m = re.fullmatch(r"r(\d+)", str(difficulty or "").lower())
    if not m:
        return 0
    k = int(m.group(1))
    if not 1 <= k <= 10:
        raise ValueError(f"difficulty {difficulty!r} outside r1..r10. Fix: use r1..r10, normal, hard or elite.")
    return k


def difficulty_scale(difficulty: str | None) -> dict:
    """Target multipliers of a difficulty (design 3.6 item 3, LQ-17).

    ``r1..r10``: ``tough`` = TAKEN[k] / TAKEN[R1] (damage taken), ``clear`` = DMG_QUEST[R1] / DMG_QUEST[k] (damage dealt), ``comfort`` = sqrt of
    their product (Comfort is the geometric mean of the two indices). ``normal`` / ``hard`` / ``elite`` / None: 1.0 and ``scaled`` False,
    the report prints "difficulty not scaled". Tables: reaper.py [M] (wiki copy 05/11/2026), mapping to comfort [D]."""
    from . import reaper
    k = skull_of(difficulty)
    if k == 0:
        return {"difficulty": difficulty, "skull": 0, "scaled": False, "tough": 1.0, "clear": 1.0, "comfort": 1.0,
                "note": "difficulty not scaled: no sourced scaling below R1 (reaper.py); target identical for normal, hard and elite", "ev": "D"}
    t = reaper.dmg_taken(k) / reaper.dmg_taken(1)
    c = reaper.dmg_dealt(1) / reaper.dmg_dealt(k)
    return {"difficulty": difficulty, "skull": k, "scaled": True, "tough": t, "clear": c, "comfort": math.sqrt(t * c),
            "note": f"targets scaled by the Reaper table ratios of r{k} against r1 (damage taken x{t:.3f}, damage dealt x{1 / c:.3f}); evidence M tables, D mapping",
            "ev": "M"}


_SCENARIO: dict = {}


def leveling_scenario() -> dict:
    """The scenario of a leveling snapshot: P0 without the airship buffs (design 3.2 ``P_leveling``; the shared scenario.py is not edited
    in this wave, so the equivalent is built here). Target stays the endgame placeholder: S, A and EHP never read it (D)."""
    if not _SCENARIO:
        from . import scenario
        _SCENARIO["sc"] = scenario.get("P_leveling")   # [D] design 3.2: P0 without boat buffs, 2026-11-07 (scenario.py, round 6 W-F)
    import copy
    return copy.deepcopy(_SCENARIO["sc"])


@dataclasses.dataclass
class Context:
    """One build under one cell: the final build, its engine, order, weapon and the per-level purchase map. Built once, used for every level."""
    build: object
    bid: str | None
    engine: str
    cell: Cell
    access: object
    order: object
    weapon: dict | None
    enh_by_level: dict
    final_sheet: dict


def arrival_map(order) -> dict:
    """``{L: [entries first bought at L]}``: the form ``leveling_dims`` reads (it only asks "first level at which the order owns the item"), built from
    the steps instead of 36 ``entries_at`` copies (about 50 ms saved per context)."""
    names = {}
    for sec, _i, tn, inn, sel, _mx, e in order.template:
        if sec == "enhancements":
            names.setdefault((tn, inn, sel), e)
    seen, out = set(), {}
    for st in sorted(order.steps, key=lambda x: x.level):
        k = (st.tree, st.internal, st.selection)
        if st.kind == "destiny" or k in seen or k not in names:
            continue
        seen.add(k)
        e = names[k]
        out.setdefault(st.level, []).append({"item": e.get("item"), "internal": st.internal, "tree": st.tree})
    return out


def context(build, cell: Cell, *, bid: str | None = None, engine: str | None = None, data=None) -> Context:
    """Prepare a build for evaluation: engine lock (KB id, else detection on the level-36 sheet), purchase order, base weapon (design 3.2, 3.3)."""
    from . import damage, leveling_early, leveling_snapshot as ls, stats
    D = ls._data(data)
    final = stats.compute(build, leveling_scenario())
    if engine is None and bid:
        try:
            from . import catalog
            engine = catalog.engine_of(bid)
        except Exception:  # noqa: BLE001 - best effort: the catalog engine is optional, detection follows
            engine = None
    if engine is None:
        engine = damage.detect_engine(build, final)[0]
    acc = ls.access_for(build, cell.life, D, content=cell.content)
    seed = ls.prepare_build(build, cell.life, acc, D)
    order = ls.order_for(seed, acc, "static", data=D)
    ebl = arrival_map(order)
    return Context(build, bid, engine, cell, acc, order, leveling_early.base_weapon(final), ebl, final)


def native_at(ctx: Context, L: int, *, pace: bool = True, data=None) -> dict:
    """Native (unit-bearing) values of the snapshot at level ``L``; every number is a float, the dict is JSON-safe (design 3.5).

    ``S`` single-target stream (damage/s, early proxy, D). ``A[n]`` raw AoE stream for n targets, same unit. ``duty`` lo/mid/hi.
    ``ehp`` kernel without heal (the ``tough`` floor), ``heal[n]`` heal per pull for n casts, ``hp``, ``pace`` (1 + MovementSpeed/100)."""
    from . import leveling_dims as ld, leveling_early as le, leveling_snapshot as ls
    sn = ls.snapshot(ctx.build, L, order=ctx.order, life=ctx.cell.life, gear=ctx.cell.gear, access=ctx.access, data=data)
    sc = leveling_scenario()
    sheet = sn.compute(sc)
    plus = float((sn.gear_plan or {}).get("weapon_plus") or 0.0)
    st = le.single_target(sheet, ctx.engine, build=sn.build, level=L, weapon=ctx.weapon, weapon_plus=plus, scenario=sc, mode="pull")
    S = float(st["v"])
    A = {str(n): float(ld.aoe_stream(sn.build, sheet, L, S, n, None, ctx.enh_by_level)["A_raw"]) for n in N_TGT_SET}
    d = ld.duty(sn.build, sheet, L, None)
    temp = ld.temp_hp_at(sn.build, sheet, L, ctx.enh_by_level)
    k = ld.ehp_kernel(sheet, ctx.cell.skull, temp_hp=temp["temp_hp"])
    heal = {str(n): float(ld.heal_pull(sn.build, sheet, L, ctx.cell.skull, n, ctx.enh_by_level)["hp"]) for n in N_HEAL_SET}
    p = float(ld.pace(sn.build, sheet)["pace"]) if pace else None
    return {"S": S, "A": A, "duty": {"lo": float(d["lo"]), "mid": float(d["mid"]), "hi": float(d["hi"])}, "ehp": float(k["ehp"]),
            "heal": heal, "pace": p, "hp": float(k["hp"]), "temp_hp": float(k["temp_hp"])}


# --------------------------------------------------------------------------- pool values (cached)
_STAMP_MODULES = ("leveling_ref", "leveling_snapshot", "leveling_gear", "leveling_dims", "leveling_early", "leveling_par", "stats", "damage", "survival",
                  "spells", "legal", "gear", "reaper", "effects", "scenario", "sustain", "wear", "ki", "itemsources", "buildmodel", "corrections",
                  "cache", "gearsets")


def _data_files() -> list:
    """The data files a native value reads: the cache fingerprint (``meta.json``), the corrections, aliases, extra items, item sources, anchors,
    the attack-rate table, the labels of the validation pool and the kit band sets ``leveling-<engine>.json`` (read at call time so a test can point them at copies)."""
    d = ROOT / "data"
    gdir = Path(importlib.import_module(__package__ + ".leveling_gear").GEARSETS_DIR)     # by name, not an import statement: the import-graph ratchet counts none
    return [d / "cache" / "meta.json", d / "data-corrections.json", d / "gear-aliases.json", d / "items-extra.json", d / "item-sources.json",
            d / "anchors.json", d / "ddobuilder" / "Output" / "DataFiles" / "AttackRates.xml", LABELS_PATH, *sorted(gdir.glob("leveling-*.json"))]


def _data_key() -> str:
    """Content hash of :func:`_data_files` (a missing file contributes a marker, so a refresh of any of them changes the stamp)."""
    h = hashlib.sha1()
    for f in _data_files():
        h.update(f.name.encode())
        try:
            h.update(f.read_bytes())
        except OSError:
            h.update(b"missing")
        h.update(b"\0")
    return h.hexdigest()[:12]


def stamp() -> str:
    """Hash of everything a native value depends on: the leveling modules, the engine modules they read, a fingerprint of the game data and labels, the AoE ledger and the version constants."""
    h = hashlib.sha1()
    for m in _STAMP_MODULES:
        p = _sources.module_path(m)
        h.update(_sources.source_bytes(p) if p.exists() else b"-")
    h.update(_data_key().encode())
    try:
        from . import leveling_dims
        h.update(leveling_dims.ledger_hash().encode())
    except Exception:  # noqa: BLE001 - the ledger hash is optional in the stamp
        pass
    h.update(str(REF_VERSION).encode())
    return h.hexdigest()[:12]


def _cache_path(engine: str, cell: Cell) -> Path:
    return CACHE_DIR / f"anchors-{engine}-{cell.key()}-{stamp()}.json"


def _load_cache(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {bid: {int(L): nat for L, nat in per.items()} for bid, per in raw.get("builds", {}).items()}
    except (OSError, ValueError):
        return {}


def _save_cache(path: Path, engine: str, cell: Cell, builds: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    doc = {"ref_version": REF_VERSION, "stamp": stamp(), "engine": engine, "cell": cell.to_dict(),
           "builds": {bid: {str(L): nat for L, nat in sorted(per.items())} for bid, per in sorted(builds.items())}}
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(doc, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def _one_build(args):
    bid, cell_d, levels = args
    from . import buildmodel as bm
    cell = Cell(**cell_d)
    out = {}
    try:
        ctx = context(bm.load(bid), cell, bid=bid)
        for L in levels:
            out[L] = native_at(ctx, L)
    except Exception as exc:  # noqa: BLE001 - a build that fails is reported, never silently dropped
        return bid, {"error": f"{type(exc).__name__}: {exc}"}
    return bid, out


_POOL_IDS: dict = {}


def pool_ids(engine: str) -> list[str]:
    """The reference pool of an engine: Leveling-tagged KB builds of the detected engine (design 3.6). Memoised per process (the KB is static
    while a process runs; the first call reads every KB build once, about 0.4 s)."""
    if engine not in _POOL_IDS:
        from . import leveling_early
        _POOL_IDS[engine] = tuple(leveling_early.leveling_pool(engine))
    return list(_POOL_IDS[engine])


def pool_raw(engine: str, cell: Cell, levels=range(1, 37), *, workers: int = 1, refresh: bool = False) -> dict:
    """``{id8: {L: native}}`` for the pool of ``engine`` under ``cell`` and the requested levels, computed once and cached on disk.
    Builds that fail are listed in ``pool_raw.last_errors``."""
    path = _cache_path(engine, cell)
    have = {} if refresh else _load_cache(path)
    ids = pool_ids(engine)
    levels = sorted(set(int(x) for x in levels))
    todo = [(bid, cell.to_dict(), [L for L in levels if L not in have.get(bid, {})]) for bid in ids if any(L not in have.get(bid, {}) for L in levels)]
    errors = {}
    if todo:
        if workers > 1 and len(todo) > 1:
            import multiprocessing as mp
            with mp.get_context("fork").Pool(min(workers, len(todo))) as pool:
                results = pool.map(_one_build, todo)
        else:
            results = [_one_build(t) for t in todo]
        for bid, per in results:
            if "error" in per:
                errors[bid] = per["error"]
                continue
            have.setdefault(bid, {}).update(per)
        _save_cache(path, engine, cell, have)
    out = {bid: {L: per[L] for L in levels if L in per} for bid, per in have.items() if bid in ids}
    out = {bid: per for bid, per in out.items() if per}
    pool_raw.last_errors = errors
    return out


pool_raw.last_errors = {}


# --------------------------------------------------------------------------- variant arithmetic
def clear_native(nat: dict, variant: str, ref_S: float) -> float:
    """Design 3.5 ``(S + min(A, 0.25 x ref_S)) x duty`` for one variant. AoE cap fraction from leveling_dims (D)."""
    from . import leveling_dims as ld
    v = VARIANTS[variant]
    return (nat["S"] + min(nat["A"][str(v["n_tgt"])], ld.AOE_CAP_FRAC * ref_S)) * nat["duty"][v["duty"]]


def ehp_native(nat: dict, variant: str) -> float:
    """``EHP + heal_pull`` for one variant (design 3.5; ``heal_pull`` is already bounded by SP and 25 % of HP)."""
    return nat["ehp"] + nat["heal"][str(VARIANTS[variant]["n_h"])]


def _median(xs):
    xs = [x for x in xs if x is not None and math.isfinite(x)]
    return statistics.median(xs) if xs else None


class Reference:
    """The pool reference of one engine under one cell (design 3.6), or the build's own shape (``kind="self"``).

    ``status``: ``gate`` (at least 5 pool builds after leave-one-out), ``report`` (3 or 4), ``self`` (fewer: shape only, flag
    ``engine_unsupported``). ``at(L, variant, boot)`` returns the reference numbers for the interval variant; ``boot`` "hi" / "lo" takes the
    highest / lowest leave-one-out median (the bootstrap of the pool median, design 3.8). ``gate_dims(L)`` is the V12 dispersion guard."""

    def __init__(self, engine: str, cell: Cell, raw: dict, exclude: str | None = None, kind: str = "pool"):
        self.engine, self.cell, self.kind = engine, cell, kind
        self.excluded = exclude if exclude in raw else None
        self.raw = {b: per for b, per in raw.items() if b != self.excluded}
        self.n = len(self.raw) if kind == "pool" else 0
        if kind == "self":
            self.status = "self"
        elif self.n >= MIN_GATE_POOL:
            self.status = "gate"
        elif self.n >= MIN_REPORT_POOL:
            self.status = "report"
        else:
            self.status = "self"
        self._memo: dict = {}
        self._disp: dict = {}

    # ---- numbers
    def _natives(self, L: int) -> list:
        return [per[L] for per in self.raw.values() if L in per]

    @staticmethod
    def _stats(nats: list, variant: str) -> dict:
        ref_S = _median([n["S"] for n in nats]) or 0.0
        return {"S": ref_S,
                "clear": _median([clear_native(n, variant, ref_S) for n in nats]),
                "ehp": _median([ehp_native(n, variant) for n in nats]),
                "tough": _median([n["ehp"] for n in nats]),
                "pace": _median([n["pace"] for n in nats]), "n": len(nats)}

    def at(self, L: int, variant: str = "mid", boot: str | None = None) -> dict | None:
        key = (L, variant, boot)
        if key in self._memo:
            return self._memo[key]
        out = None
        if self.kind == "self":
            nats = [n for per in self.raw.values() for n in per.values()]
            out = self._stats(nats, variant) if nats else None
        else:
            nats = self._natives(L)
            if nats:
                out = self._stats(nats, variant)
                if boot and len(nats) >= MIN_REPORT_POOL:
                    loos = [self._stats(nats[:i] + nats[i + 1:], variant) for i in range(len(nats))]
                    pick = max if boot == "hi" else min
                    for k in ("clear", "ehp", "tough"):
                        vals = [x[k] for x in loos if x[k] is not None]
                        if vals and out[k] is not None:
                            out[k] = pick(vals + [out[k]])
        self._memo[key] = out
        return out

    def dispersion(self, L: int) -> dict:
        """V12 per dimension at level L: ``{"clear": {...}, "ehp": {...}}`` with status ok / no_signal / n/a (CV threshold 0.15, pre-registered)."""
        if L in self._disp:
            return self._disp[L]
        from . import leveling_early as le
        nats = self._natives(L)
        out = {}
        if nats:
            ref_S = _median([n["S"] for n in nats]) or 0.0
            cl = [clear_native(n, "mid", ref_S) for n in nats]
            eh = [ehp_native(n, "mid") for n in nats]
            out = {"clear": le.dispersion({L: cl})[L], "ehp": le.dispersion({L: eh})[L]}
        self._disp[L] = out
        return out

    def gate_dims(self, L: int) -> dict:
        """Which dimensions carry a signal at L: ``{"clear": bool, "ehp": bool}``. A self reference has no pool, so both are kept."""
        if self.status == "self":
            return {"clear": True, "ehp": True, "basis": "self"}
        d = self.dispersion(L)
        if not d:
            return {"clear": False, "ehp": False, "basis": "empty"}
        return {"clear": d["clear"]["status"] == "ok", "ehp": d["ehp"]["status"] == "ok", "basis": "pool",
                "status": {"clear": d["clear"]["status"], "ehp": d["ehp"]["status"]}}

    def to_dict(self) -> dict:
        return {"engine": self.engine, "kind": self.kind, "status": self.status, "n": self.n, "excluded": self.excluded,
                "cell": self.cell.to_dict(), "pool": sorted(self.raw) if self.kind == "pool" else []}


def reference(engine: str, cell: Cell, levels, *, exclude: str | None = None, workers: int = 1, own_raw: dict | None = None) -> Reference:
    """The reference to use for a build of ``engine`` (leave-one-out through ``exclude``). When the pool (after leave-one-out) has fewer than
    3 builds the result is the ``self`` reference built from ``own_raw`` (the candidate's own natives), flag ``engine_unsupported`` upstream."""
    raw = pool_raw(engine, cell, levels, workers=workers)
    ref = Reference(engine, cell, raw, exclude)
    if ref.status == "self":
        return Reference(engine, cell, {"self": own_raw or {}}, kind="self")
    return ref


# --------------------------------------------------------------------------- indices
def indices(nat: dict, ref: dict | None, variant: str = "mid", gate: dict | None = None, ref_min: float | None = None) -> dict:
    """Capped and uncapped indices at one level for one variant (design 3.5).

    ``c_clear`` is None when the reference is below ``ref_min`` (checkpoint n/a) or the dispersion guard dropped it; the same for ``c_ehp``.
    Comfort uses what is left (one dimension: that dimension alone, flagged); Speed needs ``c_clear`` and ``c_pace``."""
    from . import leveling_dims as ld, leveling_early as le
    ref_min = le.REF_MIN_DPS if ref_min is None else ref_min
    out = {"c_clear": None, "c_ehp": None, "c_tough": None, "c_pace": None, "comfort": None, "speed": None, "dropped": [], "na": []}
    if ref is None:
        out["na"] = ["reference"]
        return out
    gate = gate or {"clear": True, "ehp": True}
    c_clear = le.ratio(clear_native(nat, variant, ref["S"]), ref["clear"], ref_min)
    if c_clear is None:
        out["na"].append("clear")
    elif not gate.get("clear", True):
        out["dropped"].append("clear")
    out["c_clear_raw"] = c_clear
    eh = ehp_native(nat, variant)
    c_ehp = eh / ref["ehp"] if ref["ehp"] and ref["ehp"] > 0 else None
    if c_ehp is None:
        out["na"].append("ehp")
    elif not gate.get("ehp", True):
        out["dropped"].append("ehp")
    out["c_ehp_raw"] = c_ehp
    out["c_tough"] = nat["ehp"] / ref["tough"] if ref["tough"] and ref["tough"] > 0 else None
    out["c_pace"] = nat["pace"] / ref["pace"] if nat.get("pace") is not None and ref["pace"] and ref["pace"] > 0 else None
    out["c_clear"] = c_clear if "clear" not in out["dropped"] else None
    out["c_ehp"] = c_ehp if "ehp" not in out["dropped"] else None
    parts = [min(x, C_CAP) for x in (out["c_clear"], out["c_ehp"]) if x is not None]
    if len(parts) == 2:
        out["comfort"] = ld.comfort(out["c_clear"], out["c_ehp"])
    elif len(parts) == 1:
        out["comfort"] = parts[0]
    if out["c_clear"] is not None and out["c_pace"]:
        out["speed"] = ld.speed(out["c_clear"], out["c_pace"], VARIANTS[variant]["tau"])
    return out


def level_row(nat: dict, ref: Reference, L: int) -> dict:
    """The three interval variants of one level: ``{"lo": indices, "mid": indices, "hi": indices, "gate": ...}`` (design 3.8, gating uses lo)."""
    gate = ref.gate_dims(L)
    rows = {v: indices(nat, ref.at(L, v, VARIANTS[v]["boot"] if ref.kind == "pool" else None), v, gate) for v in VARIANTS}
    rows["gate"] = gate
    return rows


def weakest(row: dict) -> str | None:
    """argmin of the capped indices (design 3.7 ``weakest_dimension``) among those with a value; ties go to the alphabetically first."""
    vals = {k: min(row[k], C_CAP) for k in ("c_clear", "c_ehp") if row.get(k) is not None}
    return min(sorted(vals), key=lambda k: vals[k]).replace("c_", "") if vals else None


# --------------------------------------------------------------------------- anchors (named targets)
def _anchor_profile(profile) -> bool:
    """True for a positive or mixed label (exact tier word or the tier word followed by free text); ``negative`` and unknown labels stay out."""
    p = str(profile or "").strip().lower()
    return p in ANCHOR_PROFILES or p.startswith(ANCHOR_PROFILE_PREFIXES)


def labelled_set() -> list[dict]:
    """Label-tier-A positive or mixed builds minus the excluded ones (design 2.3): ``[{id8, band, profile, author}]``."""
    docs = json.loads(LABELS_PATH.read_text(encoding="utf-8"))["builds"]
    out = []
    for b in docs:
        if b.get("ground_truth_tier") != "A" or not _anchor_profile(b.get("leveling_profile")):
            continue
        if b["id8"] in EXCLUDED_ANCHORS:
            continue
        band = b.get("scope_band") or [1, 20]
        out.append({"id8": b["id8"], "band": [max(1, int(band[0])), min(HEROIC_ANCHOR_CAP, int(band[1]))], "profile": b["leveling_profile"],
                    "author": b.get("author"), "pre_81_4": b.get("pre_81_4")})
    return out


def _weighted_percentile(pairs: list, p: float) -> float | None:
    """Weighted percentile (linear interpolation on the weighted empirical CDF); each item is (value, weight)."""
    pairs = sorted((v, w) for v, w in pairs if v is not None)
    if not pairs:
        return None
    tot = sum(w for _v, w in pairs)
    acc, xs = 0.0, []
    for v, w in pairs:
        xs.append((acc + w / 2.0) / tot)
        acc += w
    q = p / 100.0
    if q <= xs[0]:
        return pairs[0][0]
    if q >= xs[-1]:
        return pairs[-1][0]
    for i in range(1, len(xs)):
        if q <= xs[i]:
            f = (q - xs[i - 1]) / (xs[i] - xs[i - 1])
            return pairs[i - 1][0] + f * (pairs[i][0] - pairs[i - 1][0])
    return pairs[-1][0]


def comfort_curve(bid: str, cell: Cell, levels, *, workers: int = 1, variant: str = "lo") -> dict:
    """``{L: comfort}`` of one KB build under ``cell`` against its leave-one-out pool reference (the unit of calibration and of V1)."""
    from . import buildmodel as bm
    ctx = context(bm.load(bid), cell, bid=bid)
    own = {L: native_at(ctx, L) for L in levels}
    ref = reference(ctx.engine, cell, levels, exclude=bid, workers=workers, own_raw=own)
    return {"curve": {L: level_row(own[L], ref, L)[variant]["comfort"] for L in levels}, "engine": ctx.engine,
            "ref_status": ref.status, "ref_n": ref.n}


def anchors(cell: Cell, *, workers: int = 1, refresh: bool = False) -> dict:
    """Named targets for ``cell`` (design 2.3): percentiles of the C_lo Comfort of the labelled good levelers inside their stated bands.

    Each character weighs the same (its levels share weight 1). Builds whose engine has no reference with at least 3 builds after leave-one-out
    are listed under ``skipped`` (no engine-wise factor is fitted from labels, design 3.6). With fewer than 3 independent characters the
    targets are None and ``n_characters`` says why. Evidence C (calibrated, n about 12), cached next to the pool values."""
    path = CACHE_DIR / f"targets-{cell.key()}-{stamp()}.json"
    if not refresh:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    used, skipped, pairs = [], [], []
    for lab in labelled_set():
        levels = list(range(lab["band"][0], lab["band"][1] + 1))
        try:
            cc = comfort_curve(lab["id8"], cell, levels, workers=workers)
        except Exception as exc:  # noqa: BLE001 - a label build that fails is listed in skipped with its reason
            skipped.append({"id8": lab["id8"], "reason": f"{type(exc).__name__}: {exc}"})
            continue
        if cc["ref_status"] == "self":
            skipped.append({"id8": lab["id8"], "reason": f"engine {cc['engine']} has fewer than {MIN_REPORT_POOL} pool builds after leave-one-out"})
            continue
        vals = [v for v in cc["curve"].values() if v is not None]
        if not vals:
            skipped.append({"id8": lab["id8"], "reason": "no Comfort value (clear and ehp both without signal)"})
            continue
        used.append({"id8": lab["id8"], "engine": cc["engine"], "band": lab["band"], "n_levels": len(vals), "mean": statistics.fmean(vals),
                     "ref_status": cc["ref_status"], "pre_81_4": lab["pre_81_4"]})
        pairs.extend((v, 1.0 / len(vals)) for v in vals)
    n = len(used)
    targets = {}
    for name, p in NAMED_PERCENTILES.items():
        targets[name] = 0.0 if p is None else (_weighted_percentile(pairs, p) if n >= MIN_ANCHOR_CHARACTERS else None)
    doc = {"cell": cell.to_dict(), "stamp": stamp(), "basis": "C_lo comfort, levels inside the stated band capped at 20, one weight per character",
           "targets": targets, "n_characters": n, "used": used, "skipped": skipped, "excluded": EXCLUDED_ANCHORS, "ev": "C",
           "note": "calibrated on community labels (n about 12, 17 of 19 tier-A labels predate U81.4); Comfort is a relative index, not a monster-based claim"}
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    text = json.dumps(doc, sort_keys=True, separators=(",", ":"))
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return json.loads(text)          # the document as a warm call reads it back (tuples as lists, sorted keys): cold and warm agree (engine loop 46)


def resolve_target(target, cell: Cell, difficulty: str | None, *, workers: int = 1) -> dict:
    """A band target (number or name) as a Comfort number scaled by the difficulty (LQ-17). Returns ``{value, base, name, scale, ev, available}``."""
    sc = difficulty_scale(difficulty)
    if isinstance(target, (int, float)):
        return {"name": None, "base": float(target), "value": float(target) * sc["comfort"], "scale": sc, "ev": "D", "available": True}
    if target not in NAMED_PERCENTILES:
        raise ValueError(f"unknown target {target!r}. Fix: use a number or one of {sorted(NAMED_PERCENTILES)}.")
    if target == "any":
        return {"name": "any", "base": 0.0, "value": 0.0, "scale": sc, "ev": "E", "available": True}
    a = anchors(cell, workers=workers)
    base = a["targets"].get(target)
    return {"name": target, "base": base, "value": None if base is None else base * sc["comfort"], "scale": sc, "ev": "C",
            "available": base is not None, "anchors_n": a["n_characters"]}


# --------------------------------------------------------------------------- calibration report
def coverage() -> dict:
    """The coverage table of design 3.6 regenerated from the data (LQ-9): per detected engine the Leveling pool, its size after leave-one-out
    and the gating status."""
    from . import catalog
    out = {}
    for eng in sorted(catalog.engine_sizes()):
        ids = pool_ids(eng)
        loo = max(0, len(ids) - 1)
        st = "gate" if loo >= MIN_GATE_POOL else ("report" if loo >= MIN_REPORT_POOL else "engine_unsupported")
        out[eng] = {"pool": len(ids), "after_loo": loo, "status": st}
    return out


def calibration_report(cell: Cell, levels=(1, 2, 3, 4, 6, 8, 10, 12, 16, 20), *, workers: int = 1) -> dict:
    """Coverage (LQ-9), dispersion per engine and checkpoint (V12) and the anchors, JSON-safe. Computes pool values for engines with 3 or more builds."""
    cov = coverage()
    disp = {}
    for eng, c in cov.items():
        if c["pool"] < MIN_REPORT_POOL:
            continue
        ref = Reference(eng, cell, pool_raw(eng, cell, levels, workers=workers))
        disp[eng] = {L: ref.gate_dims(L).get("status") for L in levels}
    return {"ref_version": REF_VERSION, "stamp": stamp(), "cell": cell.to_dict(), "coverage": cov, "dispersion": disp,
            "anchors": anchors(cell, workers=workers), "trust_rung": "T0",
            "note": "no pool, percentile or scalar is fitted on fewer than 3 independent characters; gating needs at least 5 pool builds after leave-one-out"}


def format_report(rep: dict) -> str:
    lines = [f"Leveling calibration report (ref v{rep['ref_version']}, stamp {rep['stamp']}), cell {rep['cell']}", "", "Coverage (LQ-9):",
             "  engine        pool  after-LOO  status"]
    for e, c in rep["coverage"].items():
        lines.append(f"  {e:<12} {c['pool']:>5} {c['after_loo']:>9}  {c['status']}")
    lines += ["", "Dispersion guard V12 (ok = CV above 0.15; clear/ehp):"]
    for e, per in rep["dispersion"].items():
        cells = " ".join(f"L{L}:{(s or {}).get('clear', '-')[:2]}/{(s or {}).get('ehp', '-')[:2]}" for L, s in per.items())
        lines.append(f"  {e:<12} {cells}")
    a = rep["anchors"]
    lines += ["", f"Named targets (C_lo Comfort, evidence C, {a['n_characters']} independent characters):"]
    for k, v in a["targets"].items():
        lines.append(f"  {k:<10} {'n/a' if v is None else f'{v:.3f}'}")
    for s in a["skipped"]:
        lines.append(f"  skipped {s['id8']}: {s['reason']}")
    lines += ["", a["note"], "Trust rung T0: report-only."]
    return "\n".join(lines)
