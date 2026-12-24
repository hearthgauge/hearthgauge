"""Solo-leveling quality of life: spec, per-level evaluation, aggregation and detections (work item W-D, round 6).

Design: src#maint-leveling-qol 2 (spec, presets, targets), 3.1 (checkpoints), 3.7 (aggregation), 3.8 (intervals), 5.1-5.2 (use, memo), 6.2 (LQ).
Binding decisions of the maintainer (2026-11-07, section 7): v1 is REPORT-ONLY (trust rung T0); ``past_lives="none"`` means a first life to the cap;
nested AP order, no respec; no monster or timing reference (every output carries ``no_monster_reference``); gear ``none`` and ``cannith`` only.

Public API
    Band(lo, hi, target)                       a level range and a target (a number or a name: any, slow-ok, ok, easy, excellent)
    LevelingSpec(...)                          frozen, JSON-safe; ``LevelingSpec.make(profile, **fields)`` expands a preset (2.2)
    PRESETS                                    the six presets of 2.2
    evaluate_levels(build, spec, ...) -> dict  the leveling block: rows per level, band results, detections, milestones, flags
    checkpoints(...)                           the screen / full tier level sets (3.1)
    plan_rows(build, spec)                     the per-level plan (class, feats, ability raise, AP bought, gear) for the export (LQ-14 groundwork)
    render_text(result) -> str                 the text table printed by the CLI
    LEVELING_VERSION, memo_stats(), clear_memo()

CLI   python -m ddoengine.leveling <build_ref> [--spec comfortable-from-1] [--band 1-8:ok --band 9-20:easy] [--tier screen|full] [--json]
      python -m ddoengine.leveling --calibrate [--gear none|cannith] [--life first|tr|seed]

``violation`` (design 5.1) is computed and returned, never used: with trust rung T0 a spec asking for ``constraint`` or ``objective`` is downgraded
and the result says "trust rung T0: constraint not enforced". The generator integration (``Intent.leveling``, objectives, export) is work item W-F.
Every constant carries ``# [E|M|C|D] source, date``; imports of sibling leveling modules are lazy.
"""
from __future__ import annotations

import collections
import dataclasses
import hashlib
import json
import re
import statistics
import sys

LEVELING_VERSION = 1      # bump when a formula or a constant below changes: part of the memo key (design 5.2, LQ-8)
TRUST_RUNG = "T0"         # [D] design 4 trust ladder: V1 is underpowered with the current labels, so no rung above T0 can be unlocked, 2026-11-07
RUNG_ALLOWS = {"T0": ("report",)}   # [D] design 4 trust ladder, 2026-11-07

ENUM_LIFE = ("first", "tr", "seed", "iconic")
ENUM_CONTENT = ("f2p", "vip", "premium")
ENUM_DIFFICULTY = ("normal", "hard", "elite") + tuple(f"r{k}" for k in range(1, 11))
ENUM_PRIORITY = ("balanced", "comfort", "speed")
ENUM_HIRELINGS = ("allowed", "none")
ENUM_GEAR = ("cannith", "none", "kit", "own")
ENUM_ORDER = ("static", "ablation", "greedy")
ENUM_REFERENCE = ("pool", "self")
ENUM_USE = ("report", "constraint", "objective")
DIMS = ("tough", "clear", "ehp", "pace")          # floors may name these indices
DEFAULT_FLOORS = (("tough", 0.5),)                # [D] design 2.1 `floors`, 2026-11-07
DEFAULT_TOLERATE_EPIC = (20, 22)                  # [D] design 2.1 `tolerate`: added when a band crosses 20 and difficulty is hard or above, 2026-11-07
SCREEN_MAX_POINTS = 8                             # [D] design 3.1 screen tier: at most 8 checkpoints, 2026-11-07
SPEED_WARN = 0.6                                  # [D] design 2.1 `priority`: Speed below 0.6 x its reference is printed as a warning, 2026-11-07
HEAL_MILESTONES = ("first_self_heal",)            # [D] milestones that end a dead zone in the report, 2026-11-12


# --------------------------------------------------------------------------- spec
def _fix(msg: str, fix: str):
    raise ValueError(f"{msg}. Fix: {fix}")


@dataclasses.dataclass(frozen=True)
class Band:
    """Levels ``lo``..``hi`` (inclusive) and the quality wanted there: a number on the Comfort scale or a name (design 2.3)."""
    lo: int
    hi: int
    target: object = "ok"

    def __post_init__(self):
        if not isinstance(self.lo, int) or not isinstance(self.hi, int):
            _fix(f"band levels must be integers, got {self.lo!r}-{self.hi!r}", "pass int levels between 1 and 36")
        if self.lo < 1 or self.hi > 36 or self.lo > self.hi:
            _fix(f"band {self.lo}-{self.hi} is outside 1..36 or reversed", "use 1 <= lo <= hi <= 36")
        t = self.target
        if isinstance(t, bool) or not (isinstance(t, (int, float)) or t in ("any", "slow-ok", "ok", "easy", "excellent")):
            _fix(f"unknown band target {t!r}", "use a number or one of any, slow-ok, ok, easy, excellent")
        if isinstance(t, (int, float)) and t < 0:
            _fix(f"negative band target {t!r}", "use a target of 0 or more")

    def to_dict(self) -> dict:
        return {"lo": self.lo, "hi": self.hi, "target": self.target}

    def levels(self) -> range:
        return range(self.lo, self.hi + 1)


def _bands(bands) -> tuple:
    return tuple(b if isinstance(b, Band) else Band(**b) if isinstance(b, dict) else Band(*b) for b in bands)


@dataclasses.dataclass(frozen=True)
class LevelingSpec:
    """The request (design 2.1). ``None`` in ``life``, ``difficulty``, ``gear``, ``content``, ``tolerate`` means "derive": use :meth:`resolved`.

    Extra field not in the design: ``tough_goal`` (the `hardcore` preset asks a 1.25 target on `tough` only, 2.2). ``floors`` is a dict
    dimension -> minimum index at every checkpoint."""
    profile: str = "custom"
    life: str | None = None
    content: str | None = None
    difficulty: str | None = None
    bands: tuple = (Band(1, 20, "ok"),)
    max_dead_levels: int = 0
    tolerate: tuple | None = None
    floors: dict = dataclasses.field(default_factory=lambda: dict(DEFAULT_FLOORS))
    priority: str = "balanced"
    hirelings: str = "allowed"
    gear: str | None = None
    order: str = "static"
    respec_at: int | None = None
    reference: str = "pool"
    use: str = "report"
    weight: float = 0.0
    checkpoints: tuple | None = None
    tough_goal: float | None = None

    def __post_init__(self):
        object.__setattr__(self, "bands", _bands(self.bands))
        if self.tolerate is not None:
            object.__setattr__(self, "tolerate", tuple((int(a), int(b)) for a, b in self.tolerate))
        object.__setattr__(self, "floors", {str(k): float(v) for k, v in dict(self.floors).items()})
        if self.checkpoints is not None:
            object.__setattr__(self, "checkpoints", tuple(sorted(set(int(x) for x in self.checkpoints))))
        for field, enum in (("life", ENUM_LIFE), ("content", ENUM_CONTENT), ("difficulty", ENUM_DIFFICULTY), ("priority", ENUM_PRIORITY),
                            ("hirelings", ENUM_HIRELINGS), ("gear", ENUM_GEAR), ("order", ENUM_ORDER), ("reference", ENUM_REFERENCE), ("use", ENUM_USE)):
            v = getattr(self, field)
            if v is not None and v not in enum:
                _fix(f"unknown {field} {v!r}", f"use one of {enum}")
        if self.gear == "kit":
            _fix("gear policy 'kit' is not implemented in leveling v1 (decision 2026-11-07, W-B3 skipped)", "use 'none', 'cannith' or 'own'")
        if self.life == "iconic":
            _fix("life 'iconic' is not supported in leveling v1 (legal.py cannot express an iconic first class)", "use 'first', 'tr' or 'seed'")
        if self.order != "static":
            _fix(f"order {self.order!r} is not implemented in leveling v1 (only the static order)", "use order='static'")
        if self.respec_at is not None:
            _fix("respec_at is not supported in leveling v1 (nested order, no respec; decision 2026-11-07)", "leave respec_at as None")
        if not self.bands:
            _fix("a spec needs at least one band", "pass bands=(Band(1, 20, 'ok'),)")
        bs = sorted(self.bands, key=lambda b: b.lo)
        for a, b in zip(bs, bs[1:]):
            if b.lo <= a.hi:
                _fix(f"bands {a.lo}-{a.hi} and {b.lo}-{b.hi} overlap", "give disjoint bands")
        if self.max_dead_levels < 0:
            _fix("max_dead_levels is negative", "use 0 or more")
        for k in self.floors:
            if k not in DIMS:
                _fix(f"floor on unknown dimension {k!r}", f"use one of {DIMS}")
        if self.use == "objective" and not self.weight:
            _fix("use='objective' with weight 0", "give weight > 0 or use 'report'")
        for a, b in (self.tolerate or ()):
            if not 1 <= a <= b <= 36:
                _fix(f"tolerate window {a}-{b} is outside 1..36", "use 1 <= lo <= hi <= 36")

    # ---- construction
    @classmethod
    def make(cls, profile: str = "custom", **over) -> "LevelingSpec":
        """Expand a preset (2.2) into explicit fields, then apply ``over`` (a field given explicitly beats the preset)."""
        if profile != "custom" and profile not in PRESETS:
            _fix(f"unknown profile {profile!r}", f"use one of {sorted(PRESETS)} or 'custom'")
        fields = dict(PRESETS.get(profile, {}))
        fields.update(over)
        return cls(profile=profile, **fields)

    def resolved(self, *, past_lives: str | None = None, content: str | None = None) -> "LevelingSpec":
        """Fill the derived defaults (design 2.1): life ``first`` when ``past_lives == "none"`` else ``tr``; content from the intent (default
        ``vip``); difficulty ``leveling_score.LEVELING_DIFFICULTY`` (``r1``; ``normal`` only for f2p when the bands stay within 1-20); gear ``none`` for a first life or f2p, else
        ``cannith``; ``tolerate`` (20-22) when a band crosses 20 at hard or above."""
        life = self.life or ("first" if past_lives == "none" else "tr")
        cont = self.content or content or "vip"
        top = max(b.hi for b in self.bands)
        from . import leveling_score, leveling_snapshot as ls
        diff = self.difficulty or ("normal" if cont == "f2p" and top <= 20 else leveling_score.LEVELING_DIFFICULTY.lower())     # owner, 2026-12-23: Reaper 1, not elite
        gear = self.gear or ls.default_gear_policy(life, cont)
        tol = self.tolerate
        if tol is None:
            crosses = any(b.lo <= 20 < b.hi for b in self.bands)
            tol = (DEFAULT_TOLERATE_EPIC,) if crosses and diff != "normal" else ()
        return dataclasses.replace(self, life=life, content=cont, difficulty=diff, gear=gear, tolerate=tuple(tol))

    # ---- serialisation
    def to_dict(self) -> dict:
        return {"profile": self.profile, "life": self.life, "content": self.content, "difficulty": self.difficulty,
                "bands": [b.to_dict() for b in self.bands], "max_dead_levels": self.max_dead_levels,
                "tolerate": None if self.tolerate is None else [list(t) for t in self.tolerate], "floors": dict(sorted(self.floors.items())),
                "priority": self.priority, "hirelings": self.hirelings, "gear": self.gear, "order": self.order, "respec_at": self.respec_at,
                "reference": self.reference, "use": self.use, "weight": self.weight,
                "checkpoints": None if self.checkpoints is None else list(self.checkpoints), "tough_goal": self.tough_goal}

    @classmethod
    def from_dict(cls, d: dict) -> "LevelingSpec":
        d = dict(d)
        prof = d.pop("profile", "custom")
        d["bands"] = tuple(Band(**b) for b in d.get("bands", ()))
        if d.get("tolerate") is not None:
            d["tolerate"] = tuple(tuple(t) for t in d["tolerate"])
        return cls(profile=prof, **d)

    def key(self) -> str:
        """Stable hash of the explicit fields (design 5.2 spec hash)."""
        return hashlib.sha1(json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]

    def __hash__(self):
        return hash(self.key())


# [D] design 2.2 presets (plain words to fields), 2026-11-07
PRESETS = {
    "comfortable-from-1": {"life": "first", "content": "f2p", "difficulty": "normal", "bands": (Band(1, 20, "ok"),), "max_dead_levels": 0, "gear": "none"},
    "late-bloomer": {"bands": (Band(1, 11, "slow-ok"), Band(12, 20, "easy")), "max_dead_levels": 0, "floors": {"tough": 0.5}},
    "tr-train": {"life": "tr", "difficulty": "r1", "priority": "speed", "bands": (Band(1, 20, "ok"),)},
    "hardcore": {"life": "first", "priority": "comfort", "floors": {"tough": 1.0}, "tough_goal": 1.25, "bands": (Band(1, 20, "ok"),)},
    "epic-bridge": {"bands": (Band(1, 20, "ok"), Band(21, 30, "ok")), "tolerate": ((20, 22),)},
    "report": {"use": "report", "bands": (Band(1, 36, "any"),)},
}


# --------------------------------------------------------------------------- checkpoints (3.1)
def _band_levels(spec: LevelingSpec) -> list:
    return sorted({L for b in spec.bands for L in b.levels()})


def checkpoints(spec: LevelingSpec, tier: str, milestone_levels=()) -> list:
    """Levels to evaluate. ``full``: every integer level inside the bands. ``screen``: band edges plus, from the candidate's own milestone ledger,
    the level before and the level of each arrival, at most 8 points (edges first, then arrivals by lateness-neutral order). An explicit
    ``spec.checkpoints`` wins in both tiers."""
    if tier not in ("screen", "full"):
        _fix(f"unknown tier {tier!r}", "use 'screen' or 'full'")
    inside = set(_band_levels(spec))
    if spec.checkpoints is not None:
        return [L for L in spec.checkpoints if L in inside]
    if tier == "full":
        return sorted(inside)
    pts = []
    for b in spec.bands:
        for L in (b.lo, b.hi):
            if L not in pts:
                pts.append(L)
    extra = []
    for a in sorted(set(int(x) for x in milestone_levels)):
        for L in (a - 1, a):
            if L in inside and L not in pts and L not in extra:
                extra.append(L)
    room = max(0, SCREEN_MAX_POINTS - len(pts))
    if len(extra) > room:   # keep the arrival levels first, drop the "level before" companions when space is short
        arrivals = [L for L in extra if (L + 1) not in extra or L in set(int(x) for x in milestone_levels)]
        extra = (arrivals + [L for L in extra if L not in arrivals])[:room]
    return sorted(set(pts) | set(extra))


# --------------------------------------------------------------------------- measurement
def _r(x, n: int = 4):
    return None if x is None else round(float(x), n)


def _measure(build, cell, levels, *, bid, engine, workers, ctx=None, ref_levels=None, pace=True):
    """Natives, reference and per-level rows of one build under one cell. Returns ``(ctx, ref, natives, rows)``."""
    from . import leveling_ref as lr
    ctx = ctx or lr.context(build, cell, bid=bid, engine=engine)
    nat = {L: lr.native_at(ctx, L, pace=pace) for L in levels}
    ref = lr.reference(ctx.engine, cell, ref_levels or levels, exclude=bid, workers=workers, own_raw=nat)
    rows = {L: lr.level_row(nat[L], ref, L) for L in levels}
    return ctx, ref, nat, rows


def _fill(levels_eval, rows, wanted, arrival_levels):
    """Linear interpolation of Comfort / Speed between evaluated checkpoints, only inside a stretch that contains no milestone arrival and
    where both ends are positive (design 3.7). Returns ``{L: {"comfort": {...}, "speed": {...}}}`` for the filled levels."""
    out = {}
    ev = sorted(levels_eval)
    arrivals = set(int(a) for a in arrival_levels)
    for a, b in zip(ev, ev[1:]):
        gap = [L for L in range(a + 1, b) if L in wanted]
        if not gap or any(a < x <= b for x in arrivals):
            continue
        ok = True
        for key in ("comfort", "speed"):
            for var in ("lo", "mid", "hi"):
                va, vb = rows[a][var][key], rows[b][var][key]
                if va is None or vb is None or va <= 0 or vb <= 0:
                    ok = False
                    break
            if not ok:
                break
        if not ok:
            continue
        for L in gap:
            t = (L - a) / (b - a)
            out[L] = {key: {var: rows[a][var][key] + t * (rows[b][var][key] - rows[a][var][key]) for var in ("lo", "mid", "hi")}
                      for key in ("comfort", "speed")}
    return out


def _runs(levels: list) -> list:
    """Maximal runs of consecutive integers: ``[(lo, hi), ...]``."""
    out = []
    for L in sorted(levels):
        if out and out[-1][1] == L - 1:
            out[-1][1] = L
        else:
            out.append([L, L])
    return [tuple(x) for x in out]


def _dead_frac() -> float:
    from . import leveling_ref
    return leveling_ref.DEAD_FRAC


def _tolerated(L: int, windows) -> bool:
    return any(a <= L <= b for a, b in (windows or ()))


def _dead_zones(known: dict, tv: float, spec: LevelingSpec, rows_by_level: dict, arrivals: dict) -> tuple:
    """``(zones, dead_level_count)``: the runs of known levels below ``_dead_frac() * tv`` that are not tolerated, with their weakest dimension."""
    dead = [L for L in known if known[L] < _dead_frac() * tv and not _tolerated(L, spec.tolerate)]
    zones = []
    for a, b in _runs(dead):
        wk = collections.Counter(rows_by_level[L].get("weakest") for L in range(a, b + 1) if rows_by_level.get(L, {}).get("weakest"))
        ends = [name for name, lvl in sorted(arrivals.items()) if lvl == b + 1]
        zones.append({"lo": a, "hi": b, "length": b - a + 1, "weakest_dimension": (wk.most_common(1)[0][0] if wk else None),
                      "ends_with": ends, "hireling_coverable": spec.hirelings == "allowed"})
    return zones, len(dead)


def _online_level(known: dict, tv: float, spec: LevelingSpec):
    """First level from which every non-tolerated known level reaches the target (None when there is none)."""
    for L in sorted(known):
        tail = [x for x in sorted(known) if x >= L and not _tolerated(x, spec.tolerate)]
        if tail and all(known[x] >= tv for x in tail):
            return L
    return None


def _floor_breaches(lv: list, spec: LevelingSpec, rows_by_level: dict) -> list:
    breaches = []
    for dim, fl in sorted(spec.floors.items()):
        key = {"tough": "c_tough", "clear": "c_clear", "ehp": "c_ehp", "pace": "c_pace"}[dim]
        for L in lv:
            v = rows_by_level.get(L, {}).get("idx", {}).get("lo", {}).get(key)
            if v is not None and v < fl:
                breaches.append({"level": L, "dimension": dim, "value": _r(v), "floor": fl})
    return breaches


def _tough_goal(res: dict, lv: list, spec: LevelingSpec, rows_by_level: dict) -> bool:
    """Fills ``res["tough_goal"]`` when the spec has a goal; returns whether the goal is met (True without a goal)."""
    if spec.tough_goal is None:
        return True
    tg = [rows_by_level[L]["idx"]["lo"]["c_tough"] for L in lv if rows_by_level.get(L, {}).get("idx", {}).get("lo", {}).get("c_tough") is not None]
    res["tough_goal"] = {"goal": spec.tough_goal, "mean_c_tough_lo": _r(statistics.fmean(tg)) if tg else None}
    return bool(tg) and statistics.fmean(tg) >= spec.tough_goal


def _fail_reasons(longest: int, res: dict, tv: float, breaches: list, goal_ok: bool, spec: LevelingSpec) -> list:
    fails = []
    if longest > spec.max_dead_levels:
        fails.append(f"dead run of {longest} levels (max {spec.max_dead_levels})")
    if res["mean_lo"] < tv:
        fails.append(f"mean C_lo {res['mean_lo']} below target {_r(tv)}")
    if breaches:
        fails.append(f"{len(breaches)} floor breaches")
    if not goal_ok:
        fails.append("tough goal not met")
    return fails


def _band_result(band, target: dict, rows_by_level: dict, spec: LevelingSpec, arrivals: dict, flags: set) -> dict:
    """Aggregation of one band (design 3.7). The gated curve is Comfort ``lo`` (design 3.8: gating always uses C_lo)."""
    lv = list(band.levels())
    res = {"lo": band.lo, "hi": band.hi, "target": target_to_dict(target), "levels": len(lv)}
    vals = {L: rows_by_level.get(L, {}).get("comfort", {}).get("lo") for L in lv}
    known = {L: v for L, v in vals.items() if v is not None}
    res["levels_with_value"] = len(known)
    res["unevaluated"] = [L for L in lv if L not in known]
    if not known:
        res.update({"mean_lo": None, "mean_mid": None, "min_lo": None, "first_ok_level": None, "online_level": None, "dead_zones": [], "dead_levels": 0,
                    "floor_breaches": [], "pass": None, "reason": "no Comfort value in the band (no signal or no reference)"})
        return res
    mids = [rows_by_level[L]["comfort"]["mid"] for L in known]
    res["mean_lo"], res["mean_mid"] = _r(statistics.fmean(known.values())), _r(statistics.fmean(mids))
    res["min_lo"] = _r(min(known.values()))
    res["mean_hi"] = _r(statistics.fmean(rows_by_level[L]["comfort"]["hi"] for L in known))
    sp = [rows_by_level[L]["speed"]["mid"] for L in known if rows_by_level[L].get("speed", {}).get("mid") is not None]
    res["speed_mean_mid"] = _r(statistics.fmean(sp)) if sp else None
    if sp and statistics.fmean(sp) < SPEED_WARN:
        flags.add("speed_below_0_6")
    tv = target["value"]
    res["pass"], res["reason"] = None, None
    if tv is None:
        flags.add("target_unavailable")
        res.update({"first_ok_level": None, "online_level": None, "dead_zones": [], "dead_levels": 0, "floor_breaches": [], "pass": None,
                    "reason": f"target {band.target!r} unavailable: fewer than 3 independent characters calibrate it"})
        return res
    zones, n_dead = _dead_zones(known, tv, spec, rows_by_level, arrivals)
    res["dead_zones"], res["dead_levels"] = zones, n_dead
    ok_levels = [L for L in sorted(known) if known[L] >= tv]
    res["first_ok_level"] = ok_levels[0] if ok_levels else None
    res["online_level"] = _online_level(known, tv, spec)
    breaches = _floor_breaches(lv, spec, rows_by_level)
    res["floor_breaches"] = breaches
    goal_ok = _tough_goal(res, lv, spec, rows_by_level)
    longest = max((z["length"] for z in zones), default=0)
    res["longest_dead_run"] = longest
    res["pass"] = bool(longest <= spec.max_dead_levels and res["mean_lo"] >= tv and not breaches and goal_ok)
    res["reason"] = "; ".join(_fail_reasons(longest, res, tv, breaches, goal_ok, spec)) or None
    return res


def target_to_dict(t: dict) -> dict:
    return {"name": t["name"], "base": _r(t["base"]), "value": _r(t["value"]), "ev": t["ev"], "available": t["available"],
            "difficulty_scale": _r(t["scale"]["comfort"])}


def violation(bands: list, spec: LevelingSpec) -> float:
    """Design 5.1: ``sum over bands of length_share x [max(0, (T - mean_lo)/T) + dead_levels/band_len + floor_breach share]``.
    COMPUTED AND REPORTED ONLY in v1 (trust rung T0); a band without a target value or a value contributes 0."""
    total = sum(b["levels"] for b in bands) or 1
    v = 0.0
    for b in bands:
        T = b["target"]["value"]
        if T is None or b.get("mean_lo") is None:
            continue
        share = b["levels"] / total
        short = max(0.0, (T - b["mean_lo"]) / T) if T > 0 else 0.0
        v += share * (short + b["dead_levels"] / b["levels"] + len({x["level"] for x in b["floor_breaches"]}) / b["levels"])
    return round(v, 6)


# --------------------------------------------------------------------------- memo (LQ-8)
_MEMO: "collections.OrderedDict" = collections.OrderedDict()
_MEMO_STATS = {"hits": 0, "misses": 0}
MEMO_MAX = 256    # [D] bounded in-process memo of leveling blocks, 2026-11-12


def memo_stats() -> dict:
    n = _MEMO_STATS["hits"] + _MEMO_STATS["misses"]
    return dict(_MEMO_STATS, rate=(_MEMO_STATS["hits"] / n if n else None), size=len(_MEMO))


def clear_memo() -> None:
    _MEMO.clear()
    _MEMO_STATS.update(hits=0, misses=0)


def memo_key(build, spec: LevelingSpec, tier: str, bid, engine) -> str:
    """``(canonical_key(final build), spec hash, tier, versions)`` of design 5.2: the leveling version, the reference/dims versions, the ledger
    hash and the source stamp of every module a native value depends on."""
    from . import leveling_dims, leveling_ref, legal
    parts = [legal.canonical_key(build), spec.key(), tier, str(bid), str(engine), str(LEVELING_VERSION), str(leveling_ref.REF_VERSION),
             str(leveling_dims.DIMS_VERSION), leveling_dims.ledger_hash(), leveling_ref.stamp()]
    return hashlib.sha1("|".join(parts).encode()).hexdigest()


# --------------------------------------------------------------------------- evaluation
EVIDENCE = {   # [D] design 3.9: evidence letters printed in every output
    "classes_feats_abilities_gates": "E", "sheet_stats": "E", "ap_order": "D (derived by rule, not searched)", "single_target_proxy": "D",
    "aoe_stream": "D", "ehp_kernel": "D (sheet inputs E, weights D)", "heal": "D", "duty": "D", "pace": "D", "targets": "C (calibrated on community labels)",
    "difficulty_scale": "M tables, D mapping", "monster_side": "absent",
}


_ARRIVAL_MILESTONES = ("first_aoe_any", "first_aoe_core", "first_aoe_core_spammable", "first_self_heal", "first_cc", "first_evasion",
                       "first_uncanny_dodge", "first_death_ward")
_REPORTED_MILESTONES = ("first_aoe_any", "first_aoe_core", "first_aoe_core_spammable", "first_self_heal", "first_cc", "first_evasion",
                        "first_uncanny_dodge", "first_death_ward", "destiny_access", "core2")


def _arrivals_of(ms: dict) -> dict:
    """Level of each arrival milestone plus each key feature: ``{name: level}``."""
    arrivals = {k: ms[k]["level"] for k in _ARRIVAL_MILESTONES if ms.get(k)}
    for name, m in sorted((ms.get("key_features") or {}).items()):
        arrivals[name] = m["level"]
    return arrivals


def _memo_lookup(key: str):
    """The memoised block (a fresh copy) or None; counts the hit or the miss."""
    if key in _MEMO:
        _MEMO_STATS["hits"] += 1
        _MEMO.move_to_end(key)
        return json.loads(_MEMO[key])
    _MEMO_STATS["misses"] += 1
    return None


def _memo_store(key: str, out: dict) -> None:
    _MEMO[key] = json.dumps(out, sort_keys=True)
    while len(_MEMO) > MEMO_MAX:
        _MEMO.popitem(last=False)


def _level_rows(lr, spec: LevelingSpec, inside: set, rows: dict, filled: dict, nat: dict) -> tuple:
    """``(row_out, by_level)``: the printed row of each level of the bands, and the compact per-level view the band aggregation reads.
    ``lr`` is the ``leveling_ref`` module (handed in by ``evaluate_levels``, which imports it late)."""
    row_out, by_level = [], {}
    for L in sorted(inside):
        if L in rows:
            rw = rows[L]
            weak = lr.weakest({"c_clear": rw["lo"]["c_clear"], "c_ehp": rw["lo"]["c_ehp"]})
            ent = {"level": L, "evaluated": True, "interpolated": False,
                   "comfort": {v: _r(rw[v]["comfort"]) for v in lr.VARIANTS}, "speed": {v: _r(rw[v]["speed"]) for v in lr.VARIANTS},
                   "idx": {v: {k: _r(rw[v][k]) for k in ("c_clear", "c_ehp", "c_tough", "c_pace")} for v in lr.VARIANTS}, "weakest": weak,
                   "dropped": rw["lo"]["dropped"], "na": rw["lo"]["na"], "gate": {k: rw["gate"].get(k) for k in ("clear", "ehp", "basis")},
                   "native": {"S": _r(nat[L]["S"], 3), "hp": _r(nat[L]["hp"], 1), "ehp": _r(nat[L]["ehp"], 1), "duty_mid": _r(nat[L]["duty"]["mid"])}}
            if spec.gear == "cannith":
                ent["cannith_crafting_level"] = 10 * L     # [M] design 3.4: crafting level needed = 10 x ML (wiki copy 2026-03-06)
            by_level[L] = {"comfort": ent["comfort"], "speed": ent["speed"], "idx": ent["idx"], "weakest": weak}
        elif L in filled:
            f = filled[L]
            ent = {"level": L, "evaluated": False, "interpolated": True, "comfort": {v: _r(f["comfort"][v]) for v in f["comfort"]},
                   "speed": {v: _r(f["speed"][v]) for v in f["speed"]}, "weakest": None}
            by_level[L] = {"comfort": ent["comfort"], "speed": ent["speed"], "idx": {}, "weakest": None}
        else:
            ent = {"level": L, "evaluated": False, "interpolated": False, "comfort": None, "speed": None, "weakest": None}
        row_out.append(ent)
    return row_out, by_level


def _result_flags(lr, spec: LevelingSpec, ctx, ref, row_out: list) -> set:
    """The honesty flags known before the band aggregation (which may add more). ``lr`` is the ``leveling_ref`` module."""
    flags = {"no_monster_reference", "ap_order_derived", "worlds_not_swept", "trust_rung_" + TRUST_RUNG}
    if spec.gear != "own":
        flags.add("leveling_gear_D")
    if ctx.engine in ("caster", "dc-caster", "healer", "warlock-eb", "ki-caster", "caster-cold"):
        flags.add("caster_clear_D")
    if ref.status == "self":
        flags.add("engine_unsupported")
    elif ref.status == "report":
        flags.add("pool_report_only")
    sc = lr.difficulty_scale(spec.difficulty)
    if not sc["scaled"]:
        flags.add("difficulty_not_scaled")
    if spec.content == "f2p" and spec.difficulty in ("hard", "elite") or (spec.content == "f2p" and lr.skull_of(spec.difficulty)):
        flags.add("difficulty_above_access")
    if any(r.get("dropped") for r in row_out if r.get("evaluated")):
        flags.add("dimension_dropped_no_signal")
    if any(r.get("na") for r in row_out if r.get("evaluated")):
        flags.add("checkpoint_na")
    if ref.excluded:
        flags.add("leave_one_out")
    return flags


def _band_results(lr, spec: LevelingSpec, cell, by_level: dict, arrivals: dict, flags: set, workers: int) -> list:
    """The aggregated result of every band of the spec; adds the ``fragile_to_assumptions`` flag when the Comfort interval is wide.
    ``lr`` is the ``leveling_ref`` module."""
    band_res = []
    for b in spec.bands:
        t = lr.resolve_target(b.target, cell, spec.difficulty, workers=workers)
        band_res.append(_band_result(b, t, by_level, spec, arrivals, flags))
    if any(b.get("pass") is not None and (b["mean_mid"] is not None) for b in band_res):
        for b in band_res:
            if b.get("mean_mid") and b.get("mean_lo") is not None and b["mean_mid"] > 0 and (b["mean_mid"] - b["mean_lo"]) / b["mean_mid"] > lr.GAP_FRAGILE:
                flags.add("fragile_to_assumptions")
    return band_res


def _annotations(ld, ls, ctx, spec: LevelingSpec, inside: set, levels: list) -> tuple:
    """``(annotations dict, gear meta)``: systemic window and notes, content gaps, and the gear metadata of the last checkpoint snapshot.
    ``ld`` and ``ls`` are the ``leveling_dims`` and ``leveling_snapshot`` modules."""
    lo_all, hi_all = min(b.lo for b in spec.bands), max(b.hi for b in spec.bands)
    cl = ld.cliff(spec.difficulty, lo_all, hi_all)
    gaps = [L for L in sorted(inside) if ld.supply(L, spec.content or "vip")["gap"]]
    top = max(levels) if levels else hi_all
    sn_meta = ls.snapshot(ctx.build, min(top, 36), order=ctx.order, life=spec.life, gear=spec.gear, access=ctx.access, resolve_gear=False).meta()
    ann = {"systemic_window": cl["window"], "systemic_notes": cl["notes"], "content_gaps": gaps,
           "gear_valleys": "not computed in v1 (web.md 4.3 lists them by hand)"}
    return ann, sn_meta["gear"]


def evaluate_levels(build, spec: LevelingSpec, *, bid: str | None = None, tier: str = "full", engine: str | None = None, past_lives: str | None = None,
                    content: str | None = None, workers: int = 1, sensitivity: bool = False, memo: bool = True) -> dict:
    """The leveling block of a build (design 3). Pure function of ``(canonical build, versions, spec, tier, id)`` apart from the on-disk pool cache.

    ``bid`` is the KB id8 when the build is in the knowledge base (its own pool member is left out of its reference and its engine comes from the
    catalog). ``past_lives`` / ``content`` are the intent values used to resolve spec defaults (``past_lives="none"`` gives life ``first``).
    ``sensitivity`` adds ``gear_sensitivity`` and ``pl_sensitivity`` (two more passes). JSON-safe; deterministic (no timing, no RNG)."""
    from . import leveling_dims as ld, leveling_ref as lr, leveling_snapshot as ls
    spec = spec.resolved(past_lives=past_lives, content=content)
    if bid is not None:
        bid = str(bid)[:8]
    key = None
    if memo:
        eng_key = engine
        key = memo_key(build, spec, tier, bid, eng_key) + ("s" if sensitivity else "")
        cached = _memo_lookup(key)
        if cached is not None:
            return cached
    cell = lr.Cell(spec.life, spec.gear, spec.content, lr.skull_of(spec.difficulty))
    ctx = lr.context(build, cell, bid=bid, engine=engine)
    ms = ld.milestones(ctx.build, ctx.enh_by_level)
    arrivals = _arrivals_of(ms)
    levels = checkpoints(spec, tier, arrivals.values())
    inside = set(_band_levels(spec))
    ref_levels = sorted(set(levels))
    ctx, ref, nat, rows = _measure(build, cell, levels, bid=bid, engine=engine, workers=workers, ctx=ctx, ref_levels=ref_levels, pace=(tier == "full"))
    filled = _fill(levels, rows, inside, arrivals.values()) if tier == "screen" and spec.checkpoints is None else {}

    row_out, by_level = _level_rows(lr, spec, inside, rows, filled, nat)
    flags = _result_flags(lr, spec, ctx, ref, row_out)
    sc = lr.difficulty_scale(spec.difficulty)
    band_res = _band_results(lr, spec, cell, by_level, arrivals, flags, workers)
    wk = collections.Counter(r["weakest"] for r in row_out if r.get("weakest"))
    weakest_dim = wk.most_common(1)[0][0] if wk else None

    # annotations (design 3.7)
    annotations, gear_meta = _annotations(ld, ls, ctx, spec, inside, levels)
    online = [b["online_level"] for b in band_res if b.get("online_level") is not None]

    viol = violation(band_res, spec)
    used = spec.use
    note = None
    if spec.use not in RUNG_ALLOWS[TRUST_RUNG]:
        note = f"trust rung {TRUST_RUNG}: {spec.use} not enforced (report-only; V1 is underpowered with the current labels)"
        used = "report"
    out = {
        "leveling_version": LEVELING_VERSION, "tier": tier, "engine": ctx.engine, "build_id": bid, "spec": spec.to_dict(), "spec_key": spec.key(),
        "cell": cell.to_dict(), "trust_rung": TRUST_RUNG, "use_requested": spec.use, "use_effective": used, "use_note": note,
        "honesty": {"no_monster_reference": "Comfort is a relative index against Leveling-tagged KB builds of the same engine and against community "
                                            "percentiles. It says nothing about any game difficulty in absolute terms (no monster curve exists).",
                    "flags": sorted(flags), "evidence": EVIDENCE},
        "access_leveling": {"life": spec.life, "content": spec.content, "difficulty": spec.difficulty, "difficulty_scale": sc},
        "gear": gear_meta, "gear_policy": spec.gear,
        "reference": ref.to_dict(), "checkpoints": levels, "levels": row_out, "bands": band_res,
        "online_level": (min(online) if online else None), "weakest_dimension": weakest_dim,
        "milestones": {k: (None if ms.get(k) is None else {kk: ms[k][kk] for kk in ("level", "source", "ev", "basis")}) for k in _REPORTED_MILESTONES},
        "key_features": {k: v["level"] for k, v in sorted((ms.get("key_features") or {}).items())},
        "annotations": annotations,
        "violation": viol, "violation_use": "reported only (trust rung T0)",
        "flags": sorted(flags),
    }
    if sensitivity:
        out["sensitivity"] = _sensitivity(build, spec, cell, levels, bid, engine, workers, band_res)
    if memo:
        _memo_store(key, out)
    return json.loads(json.dumps(out)) if memo else out


def _mean_lo(rows: dict, levels) -> float | None:
    v = [rows[L]["lo"]["comfort"] for L in levels if L in rows and rows[L]["lo"]["comfort"] is not None]
    return statistics.fmean(v) if v else None


def _sensitivity(build, spec, cell, levels, bid, engine, workers, band_res) -> dict:
    """``gear_sensitivity`` (other gear policy) and ``pl_sensitivity`` (other life): change of the mean C_lo per band, each pass with its own
    references (like with like). The requested policy stays the gated one (documented deviation from the Cartesian interval of design 3.8)."""
    alt_gear = "cannith" if spec.gear == "none" else "none"
    alt_life = "tr" if spec.life == "first" else "first"
    out = {}
    for name, c2 in (("gear_sensitivity", dataclasses.replace(cell, gear=alt_gear)), ("pl_sensitivity", dataclasses.replace(cell, life=alt_life))):
        try:
            _c, _ref, _n, rows = _measure(build, c2, levels, bid=bid, engine=engine, workers=workers)
        except Exception as exc:  # noqa: BLE001 - a failed alternative pass is reported in the block, never aborts the main result
            out[name] = {"error": f"{type(exc).__name__}: {exc}"}
            continue
        per = []
        for b, br in zip(spec.bands, band_res):
            m2 = _mean_lo(rows, [L for L in b.levels() if L in rows])
            per.append({"lo": b.lo, "hi": b.hi, "mean_lo_requested": br.get("mean_lo"), "mean_lo_alt": _r(m2),
                        "delta": None if m2 is None or br.get("mean_lo") is None else _r(m2 - br["mean_lo"])})
        out[name] = {"alt": c2.to_dict(), "bands": per}
    return out


# --------------------------------------------------------------------------- plan rows (LQ-14 groundwork)
def _is_past_life_feat(name) -> bool:
    n = str(name or "")
    return n.startswith(("Past Life:", "Racial Past Life", "Epic Past Life", "Iconic Past Life", "Heroic Past Life"))


def plan_rows(build, spec: LevelingSpec, *, levels=None, past_lives: str | None = None, content: str | None = None, order=None) -> list:
    """One row per level of the derived plan (design 5.4 sidecar; the file writer is W-F): class taken, feats gained with their slot, ability
    raise, AP bought (tree, element, rank, cost, pool) with the running AP spent per pool, destiny points, and the gear policy with the
    Cannith crafting level. The order is the derived nested one (evidence D). Invariants tested: the AP lines of levels 1..L sum to
    ``order.spent_at(L)``; every feat with ``level <= L`` appears exactly once."""
    from . import leveling_snapshot as ls
    spec = spec.resolved(past_lives=past_lives, content=content)
    D = ls._data()
    acc = ls.access_for(build, spec.life, D, content=spec.content)
    seed = ls.prepare_build(build, spec.life, acc, D)
    order = order or ls.order_for(seed, acc, "static", data=D)
    top = max(b.hi for b in spec.bands)
    cbl = list(build.classes_by_level or [])
    out = []
    first = spec.life == "first"
    for L in (levels or range(1, top + 1)):
        steps = [s for s in order.steps if s.level == L]
        at_L = [f for f in build.feats if int(f.get("level") or 0) == L]
        # A "Past Life: X" feat is granted by a completed life: it cannot be bought in a first life (review finding R6-1, 2026-11-13, [E] ddodata feat prereqs)
        gone = [f for f in at_L if first and _is_past_life_feat(f.get("name"))]
        out.append({
            "level": L, "class": (cbl[L - 1] if L <= len(cbl) else "epic"),
            "feats": [{"name": f.get("name"), "slot": f.get("slot")} for f in at_L if f not in gone],
            **({"feats_not_available_in_first_life": [{"name": f.get("name"), "slot": f.get("slot"), "why": "past life feat: needs a completed life, the slot is free for another feat"} for f in gone]} if gone else {}),
            "ability_raise": (build.ability_level_ups or {}).get(L),
            "ap": [{"tree": s.tree, "element": s.internal, "selection": s.selection, "rank": s.rank, "cost": s.cost, "pool": s.kind} for s in steps],
            "spent": order.spent_at(L),
            "gear": {"policy": spec.gear, "cannith_crafting_level": (10 * L if spec.gear == "cannith" else None)},
            "order_evidence": "D (derived by rule, not searched)"})
    return out


# --------------------------------------------------------------------------- text
def render_text(res: dict) -> str:
    """The text report (design 5.4 ``report.txt`` shape). States the flags and the gear policy; never claims absolute comfort."""
    sp = res["spec"]
    L = [f"Leveling report (v{res['leveling_version']}, tier {res['tier']}, engine {res['engine']}, trust rung {res['trust_rung']})",
         f"spec {sp['profile']} [{res['spec_key']}]: life {sp['life']}, content {sp['content']}, difficulty {sp['difficulty']}, gear {res['gear_policy']}",
         "flags: " + ", ".join(res["flags"]),
         "NOTE no_monster_reference: " + res["honesty"]["no_monster_reference"]]
    if res["use_note"]:
        L.append("NOTE " + res["use_note"])
    sc = res["access_leveling"]["difficulty_scale"]
    L.append("difficulty: " + sc["note"])
    g = res["gear"]
    L.append(f"gear: {g['policy']} (evidence {g['evidence']})" + (f", ceiling, crafting level {g.get('crafting_level_required')} at the last checkpoint"
                                                               if g.get("ceiling") else ""))
    r = res["reference"]
    L.append(f"reference: {r['kind']} status {r['status']}, pool {r['n']}" + (f", {r['excluded']} left out" if r["excluded"] else ""))
    L.append("")
    L.append("level  comfort lo  mid   hi   | clear  ehp  tough | speed(mid) | weakest")
    for e in res["levels"]:
        if e["comfort"] is None:
            L.append(f"{e['level']:>5}  (not evaluated)")
            continue
        c = e["comfort"]
        ix = e.get("idx", {}).get("lo", {})
        f = lambda x: "  n/a" if x is None else f"{x:5.2f}"      # noqa: E731
        mark = "~" if e.get("interpolated") else " "
        L.append(f"{e['level']:>5}{mark} {f(c['lo'])} {f(c['mid'])} {f(c['hi'])}  | {f(ix.get('c_clear'))} {f(ix.get('c_ehp'))} {f(ix.get('c_tough'))} | "
                 f"{f((e['speed'] or {}).get('mid'))}      | {e.get('weakest') or '-'}")
    L.append("")
    for b in res["bands"]:
        t = b["target"]
        head = f"band {b['lo']}-{b['hi']} target {t['name'] or t['value']} = {t['value']}"
        if b.get("mean_lo") is None:
            L.append(f"{head}: no value ({b.get('reason')})")
            continue
        L.append(f"{head}: mean C_lo {b['mean_lo']}, min {b['min_lo']}, first_ok_level {b['first_ok_level']}, online_level {b['online_level']}, "
                 f"pass {b['pass']}" + (f" ({b['reason']})" if b.get("reason") else ""))
        for z in b["dead_zones"]:
            L.append(f"  dead zone {z['lo']}-{z['hi']} (weakest {z['weakest_dimension']}, ends with {', '.join(z['ends_with']) or 'no listed milestone'})")
    m = res["milestones"]
    L.append("")
    L.append("milestones: " + ", ".join(f"{k} {v['level']}" for k, v in m.items() if v))
    if res["key_features"]:
        L.append("key features: " + ", ".join(f"{k} {v}" for k, v in res["key_features"].items()))
    L.append(f"weakest dimension overall: {res['weakest_dimension']}; violation {res['violation']} ({res['violation_use']})")
    return "\n".join(L)


# --------------------------------------------------------------------------- CLI
def _parse_band(s: str) -> Band:
    m = re.fullmatch(r"(\d+)-(\d+)(?::(.+))?", s)
    if not m:
        _fix(f"bad band {s!r}", "write LO-HI:TARGET, for example 1-8:ok or 9-20:easy")
    t = m.group(3) or "ok"
    try:
        t = float(t)
    except ValueError:
        pass
    return Band(int(m.group(1)), int(m.group(2)), t)


def _load_build(ref: str):
    from . import buildmodel as bm, catalog
    bid = None
    stem = re.sub(r"\.json$", "", str(ref).split("/")[-1])
    try:
        if re.fullmatch(r"[0-9a-f]{8}", stem[:8]) and stem[:8] in catalog.kb_ids(contradictions=True):
            bid = stem[:8]
    except Exception:  # noqa: BLE001 - the KB id lookup is best effort: any failure means "not a KB build"
        bid = None
    return bm.load(ref), bid


def main(argv=None) -> int:
    import argparse
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--v2" in argv:
        # Round 7 (design 3.6): ``--v2`` forwards the remaining arguments to ``leveling_score.main`` (the nine-criteria absolute report: per-level
        # scores, G, weak bands).  The v1 pool-median report below is unchanged when the flag is absent.
        from . import leveling_score
        return leveling_score.main([x for x in argv if x != "--v2"])
    ap = argparse.ArgumentParser(prog="python -m ddoengine.leveling", description="Solo-leveling QoL report (report-only, trust rung T0). "
                                 "Add --v2 (first) to run the round 7 absolute report instead: see python -m ddoengine.leveling_score --help.")
    ap.add_argument("--v2", action="store_true", help="forward to ddoengine.leveling_score (leveling criteria v2: per-level scores, G, weak bands)")
    ap.add_argument("build_ref", nargs="?", help="KB id8, path of a data/builds json or a build.txt")
    ap.add_argument("--spec", default="custom", help="preset: " + ", ".join(sorted(PRESETS)) + " or custom")
    ap.add_argument("--band", action="append", default=[], help="LO-HI:TARGET (repeatable)")
    ap.add_argument("--tolerate", action="append", default=[], help="LO-HI window where a dip is accepted")
    ap.add_argument("--life"), ap.add_argument("--difficulty"), ap.add_argument("--gear"), ap.add_argument("--content")
    ap.add_argument("--past-lives", dest="past_lives", help="intent past_lives; 'none' means a first life")
    ap.add_argument("--max-dead", type=int, dest="max_dead")
    ap.add_argument("--floor", action="append", default=[], help="DIM:VALUE, for example tough:0.5")
    ap.add_argument("--use", choices=ENUM_USE)
    ap.add_argument("--tier", choices=("screen", "full"), default="full")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--sensitivity", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--calibrate", action="store_true", help="print the calibration report for the cell instead of a build report")
    a = ap.parse_args(argv)
    try:
        over = {}
        if a.band:
            over["bands"] = tuple(_parse_band(s) for s in a.band)
        if a.tolerate:
            over["tolerate"] = tuple(tuple(int(x) for x in t.split("-")) for t in a.tolerate)
        for f in ("life", "difficulty", "gear", "content", "use"):
            if getattr(a, f):
                over[f] = getattr(a, f)
        if a.max_dead is not None:
            over["max_dead_levels"] = a.max_dead
        if a.floor:
            over["floors"] = {k: float(v) for k, v in (x.split(":") for x in a.floor)}
        spec = LevelingSpec.make(a.spec, **over)
        if a.calibrate:
            from . import leveling_ref as lr
            r = spec.resolved(past_lives=a.past_lives, content=a.content)
            rep = lr.calibration_report(lr.Cell(r.life, r.gear, r.content, lr.skull_of(r.difficulty)), levels=tuple(range(1, 37)), workers=a.workers)
            print(json.dumps(rep, indent=1, sort_keys=True) if a.json else lr.format_report(rep))
            return 0
        if not a.build_ref:
            ap.error("build_ref is required (or use --calibrate)")
        build, bid = _load_build(a.build_ref)
        res = evaluate_levels(build, spec, bid=bid, tier=a.tier, past_lives=a.past_lives, content=a.content, workers=a.workers, sensitivity=a.sensitivity)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(res, indent=1, sort_keys=True) if a.json else render_text(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
