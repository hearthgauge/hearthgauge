"""The proposed set and what is derived from a state: ``GearSet`` (schema), scoring and swap annotation helpers, hysteresis, flags,
``RANKING_REVISION`` / ``RANKING_FILES`` / ``engine_version`` / ``stale_reason``, regression gates. Depends on ``params``, ``context``,
``session`` and ``pools``.
"""
from __future__ import annotations

import copy
import dataclasses
import re

from .params import FLAGS, P, Pick, ROLE_GATES, SLOTS, dc_weight, is_two_handed
from .context import Ctx, IMPLEMENT_PREFIX, _Budget, _is_craft, source_info
from .session import Session
from .pools import Pools, _free_off_hand, _minor_artifacts, _with
from .search import Searcher


# --------------------------------------------------------------------------- output
@dataclasses.dataclass
class GearSet:
    """One proposed set (design 4.4). ``to_dict`` is the JSON schema checked by ``tests/engine/r7_schema.py::GEARSET``."""
    engine: str
    role: str
    band: tuple[int, int]
    items: dict
    sets_active: list
    weapon: dict
    scores: dict
    delta_vs_cannith: float
    delta_vs_curated: float | None
    delta_vs_ref_kit: float | None
    ref_kit_gap: list
    flags: list
    evidence: str = "D"
    kind: str = "leveling"
    filigrees: list = dataclasses.field(default_factory=list)
    artifact_filigrees: list = dataclasses.field(default_factory=list)
    notes: list = dataclasses.field(default_factory=list)
    reference_build: str = ""
    objective_mode: str = "criteria"
    evals: int = 0
    crafting: dict = dataclasses.field(default_factory=dict)
    engine_version: str = ""

    @property
    def level_lo(self) -> int:
        return self.band[0]

    @property
    def level_hi(self) -> int:
        return self.band[1]

    def to_dict(self) -> dict:
        return {"engine": self.engine, "role": self.role, "band": list(self.band), "level_lo": self.level_lo, "level_hi": self.level_hi,
                "kind": self.kind, "items": copy.deepcopy(self.items), "sets_active": copy.deepcopy(self.sets_active),
                "weapon": dict(self.weapon), "filigrees": list(self.filigrees), "artifact_filigrees": list(self.artifact_filigrees),
                "scores": copy.deepcopy(self.scores), "delta_vs_cannith": self.delta_vs_cannith, "delta_vs_curated": self.delta_vs_curated,
                "delta_vs_ref_kit": self.delta_vs_ref_kit, "ref_kit_gap": list(self.ref_kit_gap), "flags": list(self.flags),
                "evidence": self.evidence, "crafting": dict(self.crafting), "notes": list(self.notes),
                "reference_build": self.reference_build, "objective_mode": self.objective_mode, "evals": self.evals,
                "engine_version": self.engine_version}

    def state(self) -> dict:
        """The picks of this set as a search state (synthetic weapons re-created from their label)."""
        slots = {}
        for slot, row in self.items.items():
            m = re.match(r"^Leveling (.+) \+(\d+)$", row["item"])
            mi = re.match(rf"^{re.escape(IMPLEMENT_PREFIX)}(.+) L(\d+)$", row["item"])
            slots[slot] = (Pick(row["item"], (), ("weapon", m.group(1), int(m.group(2)))) if m
                           else Pick(row["item"], (), ("implement", mi.group(1), int(mi.group(2)))) if mi else Pick(row["item"], tuple(row.get("augments") or ())))
        return {"slots": slots, "fil": tuple(self.filigrees), "afil": tuple(self.artifact_filigrees)}

    @classmethod
    def from_dict(cls, d: dict) -> "GearSet":
        return cls(d["engine"], d["role"], tuple(d["band"]), d["items"], d.get("sets_active", []), d.get("weapon", {}), d["scores"],
                   d["delta_vs_cannith"], d.get("delta_vs_curated"), d.get("delta_vs_ref_kit"), d.get("ref_kit_gap", []), d.get("flags", []),
                   d.get("evidence", "D"), d.get("kind", "leveling"), d.get("filigrees", []), d.get("artifact_filigrees", []),
                   d.get("notes", []), d.get("reference_build", ""), d.get("objective_mode", "criteria"), d.get("evals", 0), d.get("crafting", {}),
                   d.get("engine_version", ""))


def _unpriced_sets(D, state: dict, res) -> tuple[bool, bool, list]:
    """(legendary_tier_unpriced, ml35_set_unpriced, details): sets whose reachable tiers have no parsed effect, and ML 35-36 items."""
    leg = ml35 = False
    notes = []
    for sn, n in sorted(res.set_counts.items()):
        sdef = D.sets.get(sn) or {}
        bad = [t["count"] for t in sdef.get("tiers", []) if t["count"] <= n and not t.get("effects")]
        if bad:
            members = [p.item for p in state["slots"].values() if sn in ((D.items.get(p.item) or {}).get("set_bonuses") or ())]
            notes.append(f"set {sn}: tier(s) {bad} have no parsed effect (text-only), unpriced")
            leg = leg or any(m.startswith("Legendary ") for m in members)
            ml35 = ml35 or any(int((D.items.get(m) or {}).get("min_level") or 0) >= 35 for m in members)
    for p in state["slots"].values():
        it = D.items.get(p.item) or {}
        if int(it.get("min_level") or 0) >= 35 and not it.get("set_bonuses"):
            ml35 = True
            notes.append(f"{p.item}: ML {it.get('min_level')} item with no set tier in the data (ml35_set_unpriced)")
    return leg, ml35, notes


def _build_items(s: Session, state: dict, swaps: dict) -> dict:
    D = s.D
    out = {}
    for slot in SLOTS:
        pick = state["slots"].get(slot)
        if pick is None:
            continue
        sw = swaps.get(slot)
        if pick.synth:
            row = {"item": pick.item, "min_level": 0, "source": "synthetic", "packs": [], "binding": "none", "confidence": "D"}
        elif _is_craft(pick.item):
            row = {"item": pick.item, "min_level": s.lo, "source": "craft", "packs": [], "binding": "unknown", "confidence": "M"}
        else:
            info = source_info(pick.item, D)
            row = {"item": pick.item, "min_level": int(D.items[pick.item].get("min_level") or 0), "source": info["source"],
                   "packs": list(info["packs"]), "binding": info["binding"], "confidence": info["confidence"]}
        row.update({"swap_at_ml": sw[0] if sw else None, "augments": list(pick.augs), "filigree": None})
        if sw:
            row["swap_to"] = sw[1]
        out[slot] = row
    return out


def _sets_active(D, res) -> list:
    out = []
    for sn, n in sorted(res.set_counts.items()):
        sdef = D.sets.get(sn) or {}
        out.append({"set": sn, "pieces": int(n), "tiers": [int(t["count"]) for t in sdef.get("tiers", []) if t["count"] <= n]})
    return out


def _levels(s: Session) -> list[int]:
    return sorted({s.lo, s.mid, s.hi})


def _mean(xs) -> float:
    xs = list(xs)
    return sum(xs) / len(xs) if xs else 0.0


def _score_state(s: Session, state: dict) -> dict:
    """lo / mid / hi metrics of a state (free of the budget); raises on ``gear_over_level`` (design 4.1)."""
    s._free = True
    try:
        res = {}
        for lv in _levels(s):
            s.baseline_metrics(lv)
            m = s.measure(state, lv)
            if m.gol:
                raise RuntimeError(f"gear_over_level flag at level {lv} for a band-{s.band} set: pipeline bug (rule W regression guard). "
                                   "Fix: check that every item has min_level <= band lo.")
            res[lv] = m
        return res
    finally:
        s._free = False


def _mean_J(ms: dict) -> float:
    return _mean(m.J for m in ms.values())


def _swap_annotations(s: Session, pools: Pools, state: dict) -> dict:
    """``swap_at_ml``: for each slot the best item with ``min_level`` in ``(lo, hi]`` when it gains >= hysteresis_gain at ``hi``."""
    swaps: dict = {}
    if s.lo == s.hi:
        return swaps
    s.cap = s.budget + int(P("swap_budget"))
    try:
        j_hi = s.measure(state, s.hi).J
        todo = []
        for slot in SLOTS:
            names = pools.swap_candidates(slot)
            if names:
                ranked = sorted(names, key=lambda n: (-pools.proxy(slot, n), n))[:2]
                todo.append((-pools.proxy(slot, ranked[0]), slot, ranked))
        for _p, slot, names in sorted(todo):
            best = None
            twin = swaps.get("Ring2" if slot == "Ring1" else "Ring1") if slot in ("Ring1", "Ring2") else None
            for n in names:
                if twin is not None and twin[1] == n:
                    continue                                   # two identical rings cannot be worn: the other ring already takes it
                for trial in Searcher(s, pools).variants(state, slot, n)[:1]:
                    j = s.measure(trial, s.hi).J
                    if j / j_hi - 1.0 >= P("hysteresis_gain") and (best is None or j > best[0]):
                        best = (j, n)
            if best:
                swaps[slot] = (int(s.D.items[best[1]].get("min_level") or 0), best[1])
    except _Budget:
        pass
    return swaps


def _hysteresis(s: Session, pools: Pools, state: dict, previous: GearSet | None) -> dict:
    """Design 4.3 step 6: a slot keeps the previous band's named item unless the objective gain is >= ``hysteresis_gain``."""
    if previous is None:
        return state
    D = s.D
    prev = previous.state()["slots"]
    rows = []
    for slot, old in prev.items():
        cur = state["slots"].get(slot)
        if old.synth or _is_craft(old.item) or cur is None or cur == old or old.item not in D.items:
            continue
        if old.item not in pools.wearable(slot):
            continue                                              # unusable now (level, requirement, access): must change
        rows.append(slot)
    j = s.J(state)
    losses = []
    def keep(st: dict, slot: str) -> dict | None:
        """``st`` with the previous band's item back in ``slot``; a two-handed Weapon1 frees the off hand, and an off-hand item is not put
        back under a two-hander (review 2026-12-01: a staff came back over the current dagger, a set that cannot be worn)."""
        if slot == "Weapon2" and st["slots"].get("Weapon1") is not None and is_two_handed(s.item_of(st["slots"]["Weapon1"])):
            return None
        if slot in ("Ring1", "Ring2"):                       # never two identical rings: the other ring slot may already hold it
            held = st["slots"].get("Ring2" if slot == "Ring1" else "Ring1")
            if held is not None and held.item == prev[slot].item:
                return None
        return _free_off_hand(D, _with(st, slot, prev[slot]))
    for slot in rows:
        trial = keep(state, slot)
        if trial is not None:
            losses.append((j - s.J(trial), slot))
    for _l, slot in sorted(losses):
        trial = keep(state, slot)
        if trial is None or _minor_artifacts(D, trial) > 1:
            continue
        jt = s.J(trial)
        if jt > 0 and s.J(state) / jt - 1.0 < P("hysteresis_gain"):
            state = trial
    return state


def _race_locked(it: dict | None) -> bool:
    """True when the item definition has a ``Race`` or ``RaceConstruct`` requirement (data ``requirements``)."""
    req = (it or {}).get("requirements") or {}
    qs = list(req.get("all") or []) + [q for g in (req.get("one_of") or []) for q in g]
    return any(q.get("type") in ("Race", "RaceConstruct") for q in qs)


def _flags(s: Session, ctx: Ctx, state: dict, res, ref: dict | None) -> tuple[list, list]:
    flags, notes = [], []
    if any(a <= s.hi and b >= s.lo for a, b in P("thin_ml_windows")):
        flags.append("thin_band")
    if any((not p.synth) and not _is_craft(p.item) and source_info(p.item, s.D)["confidence"] == "D" for p in state["slots"].values()):
        flags.append("availability_D")
    from .. import ki
    pol = ki.gear_set_policy(ctx.engine)               # WP15: rank-only publication of an engine the claims do not validate
    if pol["ki_engine"]:
        flags += list(pol["flags"]) + (["rank_only"] if pol["rank_only"] else [])
    if ref and ref.get("pool") == 1:
        flags.append("single_build_kit")
    if ref and ref.get("hot_spot"):
        flags += ["model_hot_spot"] + ([] if "rank_only" in flags else ["rank_only"])
    if s.mode() == "criteria":
        flags.append("par_gear_mismatch")
    leg, ml35, n2 = _unpriced_sets(s.D, state, res)
    if leg:
        flags.append("legendary_tier_unpriced")
    if ml35:
        flags.append("ml35_set_unpriced")
    notes += n2
    return [f for f in FLAGS if f in flags], notes


#: Explicit revision of the code behind a published set (was: a short hash of the bytes of ``leveling_criteria``, ``leveling_score``,
#: ``leveling_par``, ``sustain``, ``consumables``, ``leveling_plan``, ``leveling_gear`` and this module). The value below IS that hash at the
#: freeze, so every stamp already published stays valid. Bump it by hand when what those modules compute changes on purpose; the pin of
#: ``tools/engine_pin.py`` (RANKING_FILES) fails until you do.
RANKING_REVISION = "2026-12-24.60"
RANKING_FILES = ("leveling_criteria", "leveling_score", "leveling_par", "sustain", "consumables", "leveling_plan", "leveling_gear", "gearsets")


def engine_version() -> str:
    """Identifier of the code that produces a published score: ``damage.MODEL_VERSION``, ``spells.MODEL_VERSION`` and ``RANKING_REVISION``.
    Stored in every published set (``engine_version``); :func:`verify` and :func:`stale_reason` compare it with the running code (CAST-7)."""
    from .. import damage, spells
    return f"{damage.MODEL_VERSION}|{spells.MODEL_VERSION}|{RANKING_REVISION}"


def stale_reason(d: dict) -> str | None:
    """Why a published set (dict) is not from the running code, else None: no ``engine_version``, or a different one."""
    v = d.get("engine_version")
    if not v:
        return "no engine_version (generated before round 9)"
    cur = engine_version()
    return None if v == cur else f"engine_version {v} differs from the running code {cur}"


def _weapon_plus(it: dict | None) -> int:
    """Enhancement bonus of a weapon item (its largest WeaponEnchantment buff)."""
    vals = [float(b.get("value1") or 0) for b in ((it or {}).get("buffs") or ()) if b.get("name") == "WeaponEnchantment"]
    return int(round(max(vals))) if vals else 0


def weapon_scaling(D, lo: int, pick: Pick | None, s: "Session | None" = None) -> tuple[int, int, str | None]:
    """``(plus of the worn Weapon1, plus of the best real plain weapon of its type at lo, type)``: the enhancement a martial leveling set should
    track with the level (M4). A type with no plain item gives an expected value 0 (unknown)."""
    from .. import leveling_gear as lg
    if pick is None:
        return 0, 0, None
    it = s.item_of(pick) if s is not None else (D.items.get(pick.item) if not pick.synth else None)
    wtype = ((it or {}).get("weapon") or {}).get("type")
    if not wtype:
        return 0, 0, None
    return _weapon_plus(it), int(lg.WEAPON_PLUS(lo, D, wtype)), wtype


def _ensure_weapon(ctx: Ctx, state: dict, base: dict) -> dict:
    """A melee, ranged, tank or trapsmith set is never scored without a weapon: an empty Weapon1 takes the baseline's plain one."""
    if ctx.group in ("melee", "ranged", "tank", "trapsmith") and "Weapon1" not in state["slots"] and "Weapon1" in base["slots"]:
        return _with(state, "Weapon1", base["slots"]["Weapon1"])
    return state


def _regressions(ctx: Ctx, ms: dict, base_ms: dict) -> list[str]:
    """What a candidate set loses against the Cannith baseline on the figures its role is judged by (:data:`ROLE_GATES`), as the mean over the levels."""
    out = []
    tol = P("gate_dps_tolerance")
    lv = list(ms)
    for g in ROLE_GATES.get(ctx.role, ()):
        if g == "dps":
            r = _mean(ms[x].dps / max(base_ms[x].dps, 1e-9) for x in lv)
            if r < 1.0 - tol:
                out.append(f"dps x{r:.2f}")
        elif g == "ehp":
            r = _mean(ms[x].ehp / max(base_ms[x].ehp, 1e-9) for x in lv)
            if r < 1.0 - tol:
                out.append(f"ehp x{r:.2f}")
        elif g == "heal" and _mean(base_ms[x].heal for x in lv) > 0:
            r = _mean(ms[x].heal / max(base_ms[x].heal, 1e-9) for x in lv)
            if r < 1.0 - tol:
                out.append(f"heal x{r:.2f}")
        elif g == "dc" and dc_weight(ctx.engine) > 0:
            d = _mean(ms[x].dc - base_ms[x].dc for x in lv)
            if d < -P("gate_dc_tolerance"):
                out.append(f"spell DC {d:+.1f}")
    return out
