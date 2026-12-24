"""Leveling criteria v2: nine absolute criteria plus two role criteria, from the real engine on a level snapshot (round 7, WP9).

Design: ``src#maint-round7-design`` 3.2 (criteria K1-K9, KT, KH), 3.5 (endgame) and 3.8 (legality). Notes, measurements and the requests
for integration: ``src#maint-notes-leveling-v2``. Par values and the score map live in :mod:`leveling_par`.

Public API (design 5.3.1)
    CRITERIA                                   ("K1", ..., "K9", "KT", "KH")
    CriterionResult, LevelCriteria             dataclasses (``to_dict`` gives the WP0 fixture shape)
    evaluate_level(build, level, *, difficulty, role, gear, life, order, snapshot, scenario, engine) -> LevelCriteria
    evaluate_endgame(build, *, sheet, scenario, difficulty="R6", role, engine) -> LevelCriteria
    criteria_from_sheet(sheet, level, *, engine, difficulty, role, scenario) -> LevelCriteria   # pure and snapshot-free

``criteria_from_sheet`` takes optional keyword-only inputs (``monster``, ``dps``, ``dps_aoe``, ``ehp``, ``sustain_prof``, ``cc_sources``,
``taunt_sources``, ``owned_names``, ``build``) so that a caller (tests, gear sets, WP12) can inject the engine results it already has; any
input left out is computed from the live modules (``monsters``, ``sustain``, ``survival.ehp_report``); the only stand-in left is
``leveling_par.fallback_monster`` for a level or difficulty ``monsters.monster_at`` rejects (flag ``monster_fallback_D``).

CLI   python3 -m ddoengine.leveling_criteria <build_ref> [--levels 1,10,20,36] [--difficulty hard] [--role R] [--gear cannith] [--json]

Constants are in ``leveling_par.PARAMS`` (evidence letter, source, range). No criterion is fitted to a claim.

Round 8 (WP D-leveling, audit S1 to S7, LV-02 to LV-08; ``src#maint-notes-leveling-v2-score`` "Round 8 leveling kit"): ``evaluate_level`` plays EVERY build with the
same kit (``consumables.kit``: potions, wands, scrolls, clickies, SP restoratives, power potions, the build's own heals) and its derived plan
(``leveling_plan.derive``); K5 is a per-pull share of max HP and K3 takes the heals as a lump of effective HP; K6 is the pulls the pool pays for from the SP
one pack costs, against the one SP regeneration K1 / K2 are solved with; K8 / K9 / K7 that do not apply leave the weights (``leveling_score`` ``drop_na``);
K9 reads enhancement CC sources (``data/leveling/cc-sources-extra.json``); the monster is the quest-anchored row for every difficulty.
"""
from __future__ import annotations

import dataclasses
import json
import math
import re
from pathlib import Path
from typing import Any

from . import leveling_par as lp

ROOT = Path(__file__).resolve().parent.parent
CC_PATH = ROOT / "data" / "leveling" / "cc-sources.json"
TAUNT_PATH = ROOT / "data" / "leveling" / "taunt-sources.json"

CRITERIA = ("K1", "K2", "K3", "K4", "K5", "K6", "K7", "K8", "K9", "KT", "KH")
P = lp.PARAMS

from . import sustain as _sustain
from . import leveling_snapshot as _lsnap

_ABILITY_KEY = {"strength": "str", "dexterity": "dex", "constitution": "con", "intelligence": "int", "wisdom": "wis", "charisma": "cha",
                "str": "str", "dex": "dex", "con": "con", "int": "int", "wis": "wis", "cha": "cha"}
_SAVE_KEY = {"Fort": "fort", "Ref": "ref", "Will": "will"}
_EVASION_FEATS = ("Evasion", "Improved Evasion")
_NO_NAT1_FEATS = ("Improved Evasion",)
# Pace sources of K7 by KIND: one point of pace per kind owned, never two for the same kind (engine loop 28, 2026-12-08).
# [D] kinds and weights are modelled; the group facts are [E]: the DDO Builder text of Mist Walker says "This feat shares a cooldown with Abundant Step", the wiki lists
# Abundant Step, Leap of Faith and Angelic Charge as sharing one cooldown (https://www.ddowiki.com/page/Abundant_Step: "10 Ki ... 3 seconds"; Leap of Faith
# https://www.ddowiki.com/page/Leap_of_Faith: "launches the character forward much like Abundant Step"), and the Angelic Charge item text reads "If you already have
# the Leap of Faith feat, it now recharges ..." (the same leap). So the leaps below are ONE kind: a second leap is not a second source.
# "Angelic Charge" (Exalted Angel core, Level 26 and 10 AP in the tree) is the epic leap of the owner's casters [E] owner in-game check, 2026-12-07 / 2026-12-05; the
# level gate comes from the item's own requirements (``legal.purchasable``). "Heavenly Leap" only improves it and is not a source, 2026-12-08.
# Passive run speed (Fast Movement, Blinding Speed, Dragonspeed, Shadowform, Haste, Expeditious Retreat, Sprint Boost) is NOT a source: ``movement_speed_pct`` already
# carries it, a second credit would count it twice. "Skill Focus: Jump" (a +3 skill) and "Transmutation I: Jump" (Wizard enhancement, the +Jump buff spell) matched the old "Jump" substring and are no leap: removed.
# "Enhanced Mist Walker" only upgrades the save / incorporeality buff of Mist Walker (which it requires): not a source, like Heavenly Leap.
# Spell-like mobility enhancements not credited, 2026-12-08: Horizon Walker: Misty Step, Illusion V: Shadow Walk, Thief-Acrobat: Vault, Warlock: Misty escape (short hop or
# a long-cooldown spell-like ability, no verified source that it is a pace tool in leveling).
_MOBILITY_KINDS = (   # [D] (kind, regex on an owned feat / enhancement name), case-insensitive
    ("leap", r"angelic charge|leap of faith|abundant step|flight of kings|memory of flight|wind dance|(?<!enhanced )mist walker"),
    ("blink", r"dimension door|\bteleport|\bblink\b"),
    ("fly", r"\bfly\b|\bflying\b"),
)
_MOBILITY_RES = tuple((k, re.compile(rx, re.I)) for k, rx in _MOBILITY_KINDS)
# Spells the build can cast (engine loop 29, 2026-12-13): a caster who lists Dimension Door gets the same blink credit as the Horizon Walker enhancement; the kind is the
# same, so the two never add. [D] one kind; [E] Dimension Door is the only spell kept: it is the blink of the enhancement list (Horizon Walker / Shadowdancer SLAs, same
# spell in data/spells/slas.json). Teleport, Greater Teleport and Shadow Walk are NOT sources: their cache effects are empty and no in-game text or wiki page was verified
# (ddowiki answers 403 here; the game-state sheet only says Teleport is a 2.5 s interruptible induction), so they stay out until a source exists. Expeditious Retreat is a
# MovementSpeed effect (already in ``movement_speed_pct``, counting it would count it twice) and Jump a SkillBonus (+Jump skill, no leap): neither is a source. No Fly spell
# exists in the cache class lists, so there is no fly spell kind.
_MOBILITY_SPELL_KINDS = (   # [D] (kind, regex on a spell name), case-insensitive
    ("blink", r"^dimension door$"),
)
_MOBILITY_SPELL_RES = tuple((k, re.compile(rx, re.I)) for k, rx in _MOBILITY_SPELL_KINDS)


def mobility_spell_kinds(spell_names) -> list:
    """Kinds of K7 pace source (``_MOBILITY_SPELL_KINDS``) among the spell names; one entry per kind, sorted."""
    return sorted(k for k, rx in _MOBILITY_SPELL_RES if any(rx.search(n) for n in spell_names))


def _knock_total(build, vals: dict, plan, dims, spl) -> float | None:
    """Open Lock total Knock gives: best caster level + casting modifier over the classes that own and list Knock (ddowiki.com Knock page: the caster counts as a Rogue
    with that Open Lock, [C] 2026-12-15), None without the spell. Same listing rule as :func:`_mobility_spells` (a spells-known class must list it)."""
    known = spl.known_spells(build)
    ks = {spl.canonical_spell(k) or k for k in known} if known else None
    row = plan.owned_view(build).get("Knock")
    if not row or row.get("via") != "class":
        return None
    if ks is not None and "Knock" not in ks:
        return None
    cls_levels = getattr(build, "class_levels", {}) or {}
    unlock = spl.rules()["unlock_spell_level"]
    best = None
    for cls, lv in ((plan._all_spells().get("Knock") or {}).get("level_by_class") or {}).items():
        lv, u = abs(int(lv)), unlock.get(cls)
        if not u or not 1 <= lv <= len(u) or cls_levels.get(cls, 0) < u[lv - 1]:
            continue
        st = (dims._data().classes.get(cls) or {}).get("casting_stat")
        score = vals.get(_ABILITY_KEY.get(str(st).lower()))
        if not isinstance(score, (int, float)) or score < dims.SPELL_STAT_BASE + 2:
            continue
        tot = float(cls_levels.get(cls, 0)) + math.floor((score - 10) / 2)
        best = tot if best is None else max(best, tot)
    return best


def _mobility_spells(build, vals: dict, plan, dims, spl) -> set:
    """Mobility spells ``build`` (the snapshot at the level) can cast now, from the modules ``plan`` (leveling_plan), ``dims`` (leveling_dims) and ``spl`` (spells), which
    ``_owned`` imports in its one late-import statement (the import-graph ratchet counts statements).

    Owned = ``plan.owned`` (class spells by the unlock table of the class levels at that level, plus spell-like abilities). A class spell counts only when the build
    file declares its own spell list (``spells.known_spells``, ``## Spells``) and the spell is on it: the plan owns every unlocked class spell [D], which is no evidence
    that the build memorises Dimension Door (a build without a list gets no class-spell credit; spell-like abilities of races and enhancements count). A class spell also
    needs the casting ability ``10 + spell level`` ([E] ``dims.SPELL_STAT_BASE``) on the sheet, a missing score skips that check. Engine loop 29, 2026-12-13."""
    known = spl.known_spells(build)
    ks = {spl.canonical_spell(k) or k for k in known} if known else None
    out = set()
    for name, row in plan.owned_view(build).items():
        base = row.get("base") or name
        if not any(rx.search(base) for _, rx in _MOBILITY_SPELL_RES):
            continue
        if row.get("via") == "class":
            if ks is None or base not in ks:
                continue
            st = (dims._data().classes.get(row.get("class")) or {}).get("casting_stat")
            score = vals.get(_ABILITY_KEY.get(str(st).lower()))
            if isinstance(score, (int, float)) and score < dims.SPELL_STAT_BASE + abs(int(row.get("level") or 0)):
                continue
        out.add(base)
    return out


def mobility_kinds(names) -> list:
    """Kinds of K7 pace source (``_MOBILITY_KINDS``) the owned ``names`` contain, sorted; one entry per kind."""
    return sorted(k for k, rx in _MOBILITY_RES if any(rx.search(n) for n in names))


# ----------------------------------------------------------------------------------------------------------- dataclasses
@dataclasses.dataclass
class CriterionResult:
    """One criterion at one level. ``raw`` / ``lo`` / ``hi`` are in ``unit`` (``lo <= raw <= hi`` numerically, whatever the polarity),
    ``ratio`` is the design ratio r, ``score`` is ``score_map(r)``. ``evidence`` is the worst evidence letter that contributed."""
    key: str
    name: str
    raw: float
    unit: str
    par: float
    ratio: float
    score: float
    lo: float
    hi: float
    evidence: str = "D"
    flags: list = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict:
        d = dataclasses.asdict(self)
        for k in ("raw", "par", "ratio", "score", "lo", "hi"):
            d[k] = _r(d[k])
        return d


@dataclasses.dataclass
class LevelCriteria:
    level: int
    difficulty: str
    role: str
    results: dict
    flags: list = dataclasses.field(default_factory=list)
    extras: dict = dataclasses.field(default_factory=dict)

    def scores(self) -> dict:
        return {k: (r.score if r is not None else None) for k, r in self.results.items()}

    def to_dict(self) -> dict:
        return {"level": self.level, "difficulty": self.difficulty, "role": self.role,
                "results": {k: (r.to_dict() if r is not None else None) for k, r in self.results.items()},
                "flags": list(self.flags), "extras": self.extras}


def _r(x: float, nd: int = 4) -> float:
    if x is None or isinstance(x, bool):
        return x
    if math.isinf(x) or math.isnan(x):
        return 1e9 if x > 0 else 0.0
    return round(float(x), nd)


def _worst(*letters: str) -> str:
    order = "EMCD"
    return max((x for x in letters if x in order), key=order.index, default="D")


def _clamp(x: float, lo: float, hi: float) -> float:
    return min(hi, max(lo, x))


def _vals(sheet: dict) -> dict:
    v = sheet.get("values") if isinstance(sheet, dict) else None
    return v if isinstance(v, dict) else (sheet or {})


def _num(x, default: float = 0.0) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else default


def role_of_engine(engine: str | None) -> str:
    """Default role from the engine (design 3.3): ``tank`` and ``healer`` engines keep their name, otherwise the damage family."""
    if engine in ("tank", "healer"):
        return engine
    try:
        from . import damage
        kind = damage.ENGINES[engine]["kind"]
    except Exception:  # noqa: BLE001 - an unknown or unreadable engine entry falls back to the documented default
        kind = "melee"
    return {"melee": "melee", "ranged": "ranged", "caster": "caster"}.get(kind, "melee")


def _engine_kind(engine: str | None) -> str:
    try:
        from . import damage
        return damage.ENGINES[engine]["kind"]
    except Exception:  # noqa: BLE001 - an unknown or unreadable engine entry falls back to the documented default
        return "melee"


def _mk(k: str, raw: float, par_value: float, *, lo: float | None = None, hi: float | None = None, evidence: str = "D",
        flags: list | None = None, ratio_cap: float | None = None, floor: float | None = None) -> CriterionResult:
    """Build a result: ratio per polarity (``lp.ratio``), optional cap on the ratio (K2 "2x par"), score via ``lp.score_map``."""
    r = lp.ratio(k, raw, par_value, floor=floor)
    if ratio_cap is not None:
        r = min(r, ratio_cap)
    lo = raw if lo is None else lo
    hi = raw if hi is None else hi
    if lo > hi:
        lo, hi = hi, lo
    return CriterionResult(k, lp.NAMES[k], float(raw), lp.UNITS[k], float(par_value), float(r), lp.score_map(r), float(lo), float(hi),
                           evidence, list(flags or []))


def score_raw(k: str, raw: float, level: int, difficulty: str = "hard", role: str | None = None, *, curves: dict | None = None) -> float:
    """Score of a raw value of criterion ``k`` (used by ``leveling_score`` for ``S_lo`` / ``S_hi`` from ``lo`` / ``hi``)."""
    pv = 1.0 if k in lp.UNIT_PAR else lp.par(k, level, difficulty, role, curves=curves)
    cap = P["aoe_ratio_cap"] if k == "K2" else None
    r = lp.ratio(k, raw, pv, floor=P["risk_floor"] if k == "K4" else None)
    return lp.score_map(min(r, cap) if cap else r)


# ----------------------------------------------------------------------------------------------------------- data files
_CC: dict | None = None
_TAUNT: dict | None = None


CC_EXTRA_PATH = ROOT / "data" / "leveling" / "cc-sources-extra.json"


def cc_sources() -> list:
    """The crowd-control sources: ``cc-sources.json`` (spells, two feats, one item; built by ``tools/build_cc_sources.py``) plus the enhancement sources of
    ``cc-sources-extra.json`` (audit LV-07: Paralyzing Arrows, Terrorize, Cower Before Me...)."""
    global _CC
    if _CC is None:
        with open(CC_PATH, encoding="utf-8") as f:
            _CC = json.load(f)
        if CC_EXTRA_PATH.exists():
            with open(CC_EXTRA_PATH, encoding="utf-8") as f:
                extra = json.load(f)
            _CC = dict(_CC, sources=list(_CC["sources"]) + [r for r in extra["sources"] if r["name"] not in {x["name"] for x in _CC["sources"]}])
    return _CC["sources"]


def taunt_table() -> dict:
    global _TAUNT
    if _TAUNT is None:
        with open(TAUNT_PATH, encoding="utf-8") as f:
            _TAUNT = json.load(f)
    return _TAUNT


# ----------------------------------------------------------------------------------------------------------- engine inputs
def _ctx(sheet: dict) -> dict:
    c = sheet.get("context") if isinstance(sheet, dict) else None
    return c if isinstance(c, dict) else {}


def _owned(sheet: dict, owned_names, build, spell_out: set | None = None, knock_out: list | None = None) -> set:
    """Owned feat, stance and enhancement names; the mobility spells the build can cast now are ADDED to ``spell_out`` when given (kept apart from the names: a spell
    name must not reach the other criteria that match names)."""
    names = set(_ctx(sheet).get("feat_names") or [])
    for s in _vals(sheet).get("stances_available") or []:
        if isinstance(s, dict) and s.get("name"):
            names.add(s["name"])
    if owned_names:
        names |= set(owned_names)
    if build is not None:
        from . import leveling_dims, leveling_plan, spells
        try:
            names |= leveling_dims._enh_names(build)
        except Exception:  # noqa: BLE001 - best effort: without the ledger names only the sheet's own names count
            pass
        if spell_out is not None:      # outside the blanket except: a broken spell credit must fail loudly, not silently drop K7 credit
            spell_out |= _mobility_spells(build, _vals(sheet), leveling_plan, leveling_dims, spells)
        if knock_out is not None and P["k8_knock"]:
            kt = _knock_total(build, _vals(sheet), leveling_plan, leveling_dims, spells)
            if kt is not None:
                knock_out.append(kt)
    return names


def _p_hit_player(sheet: dict, vals: dict, m: dict, sc: dict) -> tuple[float | None, str]:
    """Chance that the player's attack hits the monster AC (design 3.2 K1 ``p_hit(attack, AC_m)``). d20 rule by default, the wiki ratio
    when ``ac_mob_model == "wiki_ratio"``. None when the sheet carries no attack bonus (then the engine's own hit model applies)."""
    wm = vals.get("weapon_main") if isinstance(vals.get("weapon_main"), dict) else {}
    atk = wm.get("attack_bonus")
    if atk is None:
        atk = vals.get("attack_bonus")
    if not isinstance(atk, (int, float)):
        return None, "attack_absent"
    ac = float(m["ac"])
    if (sc or {}).get("ac_mob_model") == "wiki_ratio":
        return _clamp((atk + 10.5) / (2.0 * max(ac, 1.0)), 0.05, 0.95), "wiki_ratio"
    return _clamp((21.0 + atk - ac) / 20.0, 0.05, 0.95), "d20"


def _target_for(sc: dict, m: dict) -> dict:
    t = dict((sc or {}).get("target") or {})
    t.update({"ac": m["ac"], "hp": m["hp"], "attack_bonus": m["attack_bonus"], "level": m["level"], "saves": dict(m["saves"]),
              "prr": m["prr"], "mrr": m["mrr"], "fortification": m.get("fortification", 0.0)})
    return t


def _dps(sheet: dict, engine: str, sc: dict, m: dict, n_targets: int, build, window: float | None = None, interval: bool = True) -> dict:
    """``damage.evaluate`` against the monster. Returns ``{"dps", "lo", "hi", "flags", "sp_rate", "res"}``.

    A caster rotation prices its damage-over-time spells only for the seconds the monsters of the call live (engine loop 35, ``P["dot_trash_cap"]``): the call hands
    ``damage.spell_models`` the HP to kill (one monster, or ``pack_hp`` for a pack), and a rotation that casts a DoT is priced again with the life that HP over its own DPS
    gives (``spell_models.DOT_TRASH_HP_KEY``); flag ``dot_life_capped``. A build that casts no DoT, or a resource-free engine, is priced once, as before.

    The ground zones of a caster (engine loop 39, ``P["zones_in_packs"]``): a pack call (two or more monsters) prices them as an area damage-over-time through ``spells_params["zone_pack"]``
    (``spells.options.zone_pack_on``): every monster of the pack takes the ticks, for the life the cap above gives, one copy of a zone at a time. A one-monster call keeps them out of
    the pool, as before.

    A melee or ranged build prices its weapon-proc and active damage-over-time the same way (engine loop 36, the same ``P["dot_trash_cap"]`` switch): when the first
    pricing carries a DoT proc row (``procs.proc_dps``) or a DoT die in its actives rotation (``extras.actives.dot_priced``), the call is priced again with
    ``procs_params`` and ``actives_params`` ``dot_life_s`` = the HP it kills over the DPS of the first pricing (a lower bound of the life, as for the spells); flag
    ``dot_life_capped``. A build with no such DoT is priced once, bit for bit as before.

    ``interval=False`` (engine loop 28): the caller reads only ``dps`` and ``sp_rate`` (the sustained windows of K1 and K6), so a build rotation skips its sensitivity
    interval (``lo`` / ``hi`` are then the DPS twice, ``res["interval"]`` is None). Only a spell rotation reads the request; the DPS is the same either way."""
    from . import damage
    s = dict(sc or {})
    cap = bool(P["dot_trash_cap"]) and _is_resource_bound(engine)
    zones = bool(P["zones_in_packs"]) and _is_resource_bound(engine)
    if not interval or cap or zones:
        dp = dict(s.get("damage_params") or {})
        sp = dict(dp.get("spells_params") or {})
        if not interval:
            sp[damage.spell_models.NO_INTERVAL_KEY] = True
        if cap:
            sp[damage.spell_models.DOT_TRASH_HP_KEY] = float(m.get("pack_hp") or m["hp"] * m.get("n_pack", 1)) if n_targets > 1 else float(m["hp"])
        if zones:
            sp["zone_pack"] = True                    # engine loop 39: read only by a call of two or more targets (spells.options.zone_pack_on); set on every call so that the pricing key is shared
        dp["spells_params"] = sp
        s["damage_params"] = dp
    s["target"] = _target_for(s, m)
    s["n_targets"] = int(n_targets)
    s["p_hit_mode"] = "ac"
    params = {"n_targets": int(n_targets)}        # the pricing reads P["n_targets"]; ``damage.resolve_params`` folds the scenario key in only when the caller gives none, so it is passed explicitly here
    ph, _ = _p_hit_player(sheet, _vals(sheet), m, s)
    if ph is not None:
        s["hit_chance"] = ph
    if window is not None:
        s["fight_s"] = float(window)
        s["window_s"] = float(window)
    if P["dot_trash_cap"]:
        dp = dict(s.get("damage_params") or {})        # first pass asks procs and actives to report a priced DoT (a probe: no number moves, a boss call never sets it)
        for key in ("procs_params", "actives_params"):
            dp[key] = dict(dp.get(key) or {}, dot_probe=True)
        s["damage_params"] = dp
    res = damage.evaluate(sheet, engine, s, params=params, build=build)
    dot_life = 0.0
    if P["dot_trash_cap"] and _has_weapon_dot(res):
        hp = float(m.get("pack_hp") or m["hp"] * m.get("n_pack", 1)) if n_targets > 1 else float(m["hp"])
        dot_life = _weapon_dot_life_s(res, hp, n_targets)
        dp = dict(s.get("damage_params") or {})
        for key in ("procs_params", "actives_params"):
            dp[key] = dict(dp.get(key) or {}, dot_life_s=dot_life, dot_probe=False)
        s["damage_params"] = dp
        first_dps = float(res.get("dps_total", 0.0))
        res = damage.evaluate(sheet, engine, s, params=params, build=build)
        if float(res.get("dps_total", 0.0)) == first_dps:
            dot_life = 0.0                              # the cap moved nothing (no flag churn)
    dps = float(res.get("dps_total", 0.0))
    iv = res.get("interval")
    if isinstance(iv, dict) and all(isinstance(iv.get(k), (int, float)) for k in ("lo", "hi")):     # damage.evaluate: {default, lo, hi, ...}
        lo, hi = float(iv["lo"]), float(iv["hi"])
    elif isinstance(iv, (list, tuple)) and len(iv) == 2:
        lo, hi = float(iv[0]), float(iv[1])
    else:
        lo, hi = dps, dps
    flags = list(res.get("flags") or [])
    if dot_life or (((res.get("details") or {}).get("spell_model")) or {}).get("dot_life_s"):
        flags.append("dot_life_capped")
    return {"dps": dps, "lo": lo, "hi": hi, "flags": flags, "sp_rate": _sp_rate(res), "res": res}


def _weapon_dot_life_s(res: dict, hp: float, n_targets: int) -> float:
    """Seconds a monster lives after a weapon-proc or active damage over time lands on it, from the first pricing ``res`` of a call that kills ``hp`` (``n_targets`` monsters).
    One monster: ``hp`` over the DPS (engine loop 36). A pack (engine loop 38, [M] source: the loop 37 rule of ``damage.spell_models._dot_life_s``, 2026-12-14): the mean monster HP
    over what ONE monster takes, ``min(hp / dps, (hp / n) / v)``. ``v`` is the DPS minus the extra-target rows the melee model adds (``extras.aoe``: the weapon hits that cleave or
    strike through onto ``m(n) - 1`` more monsters, ``physical.multi_target_factor``, and the area procs on the other ``n - 1``): a swing, a proc or an active lands whole on the
    monster fought. Never longer than the loop 36 life, never shorter than a ``n``-th of it (``v`` is at least ``dps / n``)."""
    dps = max(float(res.get("dps_total", 0.0)), 1e-9)
    if n_targets <= 1:
        return hp / dps
    extra = sum(float(x.get("dps") or 0.0) for x in ((res.get("extras") or {}).get("aoe") or ()))
    v = max(dps - extra, dps / n_targets)
    return min(hp / dps, (hp / n_targets) / v)


def _has_weapon_dot(res: dict) -> bool:
    """Whether a ``damage.evaluate`` result prices a damage-over-time of a weapon proc (a ``by_proc`` row marked ``dot``) or of an active (``extras.actives.dot_priced``)."""
    ex = res.get("extras") or {}
    if any(r.get("dot") for r in ((ex.get("procs") or {}).get("by_proc") or ())):
        return True
    return bool((ex.get("actives") or {}).get("dot_priced"))


def _sp_rate(res: dict) -> float | None:
    """Spell points spent per second by the rotation of a caster result (``details.spell_model.per_spell``), None when unknown."""
    d = res.get("details") or {}
    sm = d.get("spell_model") if isinstance(d, dict) else None
    if isinstance(sm, dict) and sm.get("per_spell"):
        dur = float(sm.get("duration") or d.get("cycle_s") or 30.0)
        return sum(float(p.get("casts", 0)) * float(p.get("sp_per_cast", 0)) for p in sm["per_spell"]) / max(dur, 1e-9)
    rows = d.get("spells") if isinstance(d, dict) else None
    if rows:
        dur = float(d.get("cycle_s") or 30.0)
        return sum(float(r.get("count", 0)) * float(r.get("sp", 0)) for r in rows) / max(dur, 1e-9)
    return None


def _as_dps(x) -> dict | None:
    """Accept an injected DPS as a number or as a dict with ``dps`` (and optional ``lo``, ``hi``, ``sp_rate``, ``flags``)."""
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return {"dps": float(x), "lo": float(x), "hi": float(x), "flags": [], "sp_rate": None, "res": {}}
    d = dict(x)
    d.setdefault("lo", d["dps"])
    d.setdefault("hi", d["dps"])
    d.setdefault("flags", [])
    d.setdefault("sp_rate", None)
    d.setdefault("res", {})
    return d


def consumables_apply(sheet: dict, kt: dict) -> dict:
    from . import consumables
    return consumables.apply(sheet, kt)


def leveling_plan_patch(sheet: dict, prep: dict, plan: dict) -> dict:
    from . import leveling_plan
    return leveling_plan.patch_sheet(sheet, prep, plan)


def consumables_strip(sheet: dict) -> dict:
    from . import consumables
    return consumables.strip_heals(sheet)


def _ehp(sheet: dict, vals: dict, m: dict, sc: dict, injected) -> dict:
    if injected is not None:
        return injected
    from . import survival
    s = dict(sc or {})
    s["ac_mob_attack"] = float(m["attack_bonus"])
    sk = _sustain.reaper.check_skull((sc or {}).get("skull") or 0)      # same checked skull as every reader of criteria_from_sheet (engine loop 118); sustain's reaper import: no new import
    # One basis for every path (calage K3, src#maint-app-calage-k3): the EHP is taken AT the skull of the scenario, 0 outside the Reaper path.
    # Before, a non-Reaper call passed ``skull=None`` and ``survival.ehp_report`` fell back to PARAMS["raid_skull"] (10): the EHP and the
    # self-heal profile of K3 were those of an R10 raid while K5 and the monster row were those of the played difficulty. The measured effect on
    # K3 is small (EHP is in damage taken at the skull, so it is nearly skull-independent) but the two criteria now read the same skull.
    s["skull"] = sk
    return survival.ehp_report(sheet, s, skull=sk, monster=m)


def heal_context(build, vals: dict) -> dict:
    """The heal spells a build OWNS and the class that casts them best, whatever its damage engine (audit S3 / S7: ``sustain.heal_output`` used to know only the
    ``healer`` engine). Returns ``{"heal_spells": [...], "heal_class": str, "heal_class_level": int}`` or ``{}`` when the build owns no cure spell.
    The class is the one of the build's classes whose cure line gives the largest output at its own level and the sheet's spell power and SP pool."""
    if build is None:
        return {}
    cls_levels = dict(getattr(build, "class_levels", {}) or {})
    try:
        src = _sustain.sources()["spells"]
    except Exception:  # noqa: BLE001 - unreadable heal sources mean no owned cure spell
        return {}
    best = None
    for c, n in cls_levels.items():
        if not n or not any(c in row["by_class"] for row in src.values()):
            continue
        names = [k for k, row in src.items() if c in row["by_class"]]
        out = _sustain.heal_output({"values": vals}, {"level": cls_levels.get(c)}, heal_spells=names, heal_class=c, class_level=float(n))
        if out["hps"] > 0 and (best is None or out["hps"] > best[0]):
            best = (out["hps"], c, int(n), [x for x in names if any(m_["name"] == x for m_ in _sustain._available_spells(names, c, float(n)))])
    if best is None:
        return {}
    return {"heal_spells": best[3], "heal_class": best[1], "heal_class_level": best[2]}


def _sustain_profile(sheet: dict, vals: dict, sc: dict, m: dict, dps_st: float, injected, build=None) -> dict:
    if injected is not None:
        return injected
    # the build's own heal spells, kit or not (engine loop 127: the endgame sheet carries no consumables kit, so the old kit-only rule gave every healer KH 0.0);
    # a build that owns no cure spell keeps the empty context, hence the no-heal profile
    ctx = {} if (sc or {}).get("heal_spells") else heal_context(build, vals)
    # lifesteal is a share of the DPS this call scores K1 with (the monster row), not of a second free-standing P0 damage.evaluate
    # the owned cures feed heal_output (KH) only: without a kit the legacy ``self_heal = heal_output x self_share`` would price a quarter of a full-SP cure burst
    # (238 HP/s at df77d066 L12) as the build's own sustain, 30x the kit's explicit own heals, so K5 would FALL when the kit is added (engine loop 127)
    return _sustain.profile(sheet, dict(sc or {}, **ctx), incoming_dps=float(m["dps_in"]), dps_out=float(dps_st), params={"self_share": 0.0} if ctx else None)


# ----------------------------------------------------------------------------------------------------------- the criteria
def _k1(dps: dict, m: dict, level: int, diff: str, dps_sus: dict | None, flags: list) -> CriterionResult:
    hp = float(m["hp"])
    d = max(dps["dps"], 1e-9)
    t = hp / d
    f = list(dps["flags"])
    if dps_sus is not None and t > 30.0:         # casters: the first 30 s are a burst, the rest is the SP-limited sustained rate
        left = max(0.0, hp - d * 30.0)
        t = 30.0 + left / max(dps_sus["dps"], 1e-9)
        f.append("sustained_tail")
    lo = hp * P["mono_lo"] / max(dps["hi"], 1e-9)
    hi = hp * P["mono_hi"] / max(dps["lo"], 1e-9)
    if dps["dps"] <= 0:
        f.append("no_damage")
    return _mk("K1", t, lp.par("K1", level, diff), lo=min(lo, t), hi=max(hi, t), evidence=_worst("D", *(m.get("evidence") or {}).values()),
               flags=f)


def _k2(dps_aoe: dict, dps_st: dict, m: dict, level: int, diff: str) -> CriterionResult:
    pack = float(m.get("pack_hp") or m["hp"] * m.get("n_pack", 1))
    d_aoe = max(dps_aoe["dps"], dps_st["dps"], 1e-9)           # an AoE source never makes the serial clear slower
    t = pack / d_aoe
    lo = pack * P["mono_lo"] / max(dps_aoe["hi"], dps_st["hi"], 1e-9)
    hi = pack * P["mono_hi"] / max(dps_aoe["lo"], dps_st["lo"], 1e-9)
    return _mk("K2", t, lp.par("K2", level, diff), lo=min(lo, t), hi=max(hi, t), ratio_cap=P["aoe_ratio_cap"], flags=list(dps_aoe["flags"]))


def melee_exposure(engine: str | None, edge: bool = False) -> float:
    """Share of the monster intake a build of this engine takes (engine loop 48): a caster or ranged-weapon engine keeps its distance from the melee monsters, so only
    ``k3_ranged_share`` of the intake (ranged and area attacks) plus ``(1 - share)`` times the engine's exposure reaches it. 1.0 for every other engine and with the
    ``k3_exposure_*`` params at 1.0 (the default): K3 is then unchanged. ``edge`` reads the same value at the low end of the param's sweep range (the widest
    uncertainty, used for the K3 interval)."""
    kind = _engine_kind(engine)
    key = "k3_exposure_caster" if kind == "caster" and engine not in KI_ENGINES else "k3_exposure_ranged" if kind == "ranged" else None
    if key is None:
        return 1.0
    e = P[key]
    if e >= 1.0:
        return 1.0
    if edge:
        e = min(e, lp.PARAM_RANGES[key][0])
    sh = P["k3_ranged_share"]
    return sh + (1.0 - sh) * max(0.0, e)


def _k3(ehp: dict, m: dict, level: int, diff: str, heal_lump: float = 0.0, pool: float = 0.0, exposure: float = 1.0, exposure_edge: float | None = None) -> tuple[CriterionResult, dict]:
    """Hits survived. ``heal_lump`` (HP the build's own heals, potions and clickies give back within one pull, after amplification and the Reaper factor)
    over ``pool`` (HP + temporary HP) widens the effective pool: ``ehp_time x (1 + heal_lump / pool)`` (S4: a heal is a lump of HP in the pull, not a rate
    subtracted from a 3000 HP/s intake; ``survival`` is then called with the self-heal stripped so it is not counted twice)."""
    d_m = max(float(m["dmg_per_hit"]), 1e-9)
    ev = _num(ehp.get("ehp_time"), _num(ehp.get("ehp_phys")))
    boost = 1.0 + P["k3_heal_lump"] * (heal_lump / pool if pool > 0 and heal_lump > 0 else 0.0)
    n = ev * boost / d_m
    n_melee = n
    if exposure < 1.0:                      # engine loop 48: the hits of the monsters a kiting build keeps away are not taken
        n /= max(exposure, 1e-3)
    ivs = [v for pair in (ehp.get("interval") or {}).values() for v in pair if isinstance(v, (int, float))]
    ref = _num(ehp.get("ehp_phys")) or (sum(ivs) / len(ivs) if ivs else 0.0)
    if ivs and ref > 0:         # the report's interval brackets its EHP metric: carry the relative spread over to the time-based value
        lo, hi = n * min(ivs) / ref, n * max(ivs) / ref
    else:
        lo, hi = n * P["mono_lo"], n * P["mono_hi"]
    if exposure < 1.0:          # the exposure is a D guess: the interval runs from "no avoidance" (the melee value) to the low end of its sweep range
        edge = exposure if exposure_edge is None else min(exposure, exposure_edge)
        lo = min(lo, n_melee * (lo / n if n > 0 else 1.0))
        hi = max(hi, hi * (exposure / max(edge, 1e-3)))
    flags = []
    if ehp.get("reaper_points_assumed"):
        flags.append("reaper_points_assumed")
    if boost > 1.0:
        flags.append("heal_lump")
    if exposure < 1.0:
        flags.append("kite_exposure")
    return _mk("K3", n, lp.par("K3", level, diff), lo=min(lo, n), hi=max(hi, n), flags=flags), {"p_hit_m": _num(ehp.get("p_hit_m"), 0.95)}


def _save_flags(vals: dict, ctx_names: set) -> tuple[bool, dict]:
    """(evasion, {fort, ref, will: no natural-1 failure}). The per-save dict of the sheet wins; the scalar ``no_nat1_fail`` is the Reflex value
    (Improved Evasion); without any sheet value the feat names decide, for Reflex only."""
    ev = vals.get("evasion")
    if not isinstance(ev, bool):
        ev = any(n in ctx_names for n in _EVASION_FEATS)
    by = vals.get("no_nat1_fail_by_save")
    if isinstance(by, dict):
        nn = {"fort": bool(by.get("Fortitude")), "ref": bool(by.get("Reflex")), "will": bool(by.get("Will"))}
    else:
        r = vals.get("no_nat1_fail")
        if not isinstance(r, bool):
            r = any(n in ctx_names for n in _NO_NAT1_FEATS)
        nn = {"fort": False, "ref": bool(r), "will": False}
    return bool(ev), nn


def p_pass(save: float, dc: float, *, no_nat1: bool = False) -> float:
    """Design K4: ``clamp((21 + save - DC) / 20, 0.05, ceil)``, ``ceil = 0.95`` (natural 1 fails) or 1.0 with ``no_nat1_fail``."""
    return _clamp((21.0 + save - dc) / 20.0, P["save_floor"], 1.0 if no_nat1 else P["save_ceil"])


def save_risk(vals: dict, dc: float, *, evasion: bool, no_nat1) -> float:
    """K4 risk ``0.3 r_fort + 0.3 r_ref + 0.4 r_will``; ``r_ref = p_fail + p_pass g`` with ``g = 0.5`` (0 with Evasion)."""
    nn = no_nat1 if isinstance(no_nat1, dict) else {"ref": bool(no_nat1)}      # a bare bool is the Reflex value (Improved Evasion)
    pf = p_pass(_num(vals.get("save_fort")), dc, no_nat1=bool(nn.get("fort")))
    pr = p_pass(_num(vals.get("save_ref")), dc, no_nat1=bool(nn.get("ref")))
    pw = p_pass(_num(vals.get("save_will")), dc, no_nat1=bool(nn.get("will")))
    g = 0.0 if evasion else P["reflex_pass_factor"]
    return P["risk_w_fort"] * (1 - pf) + P["risk_w_ref"] * ((1 - pr) + pr * g) + P["risk_w_will"] * (1 - pw)


def _k4(vals: dict, m: dict, names: set, level: int, diff: str) -> CriterionResult:
    ev, nn = _save_flags(vals, names)
    dc = float(m["dc"])
    risk = save_risk(vals, dc, evasion=ev, no_nat1=nn)
    lo = save_risk(vals, dc - P["dc_pm"], evasion=ev, no_nat1=nn)
    hi = save_risk(vals, dc + P["dc_pm"], evasion=ev, no_nat1=nn)
    f = [k for k in ("save_fort", "save_ref", "save_will") if k not in vals]
    return _mk("K4", risk, lp.par("K4", level, diff), lo=lo, hi=hi, floor=P["risk_floor"],
               flags=[f"key_absent:{k}" for k in f] + (["evasion"] if ev else []) + (["no_nat1_fail"] if any(nn.values()) else []))


def heal_in_pull(sus: dict, skull) -> float:
    """HP the build gives itself in one pull (HP/s of the sustain profile times ``k5_pull_s``): own heals, potions, wands and clickies after the healing
    amplification, regeneration and lifesteal, all times the Reaper in-combat factor. ``sustain.profile`` already holds the sum (``heal_in_self_dps``)
    at the skull of the scenario; a profile from an older caller falls back to the parts."""
    from . import reaper
    s = reaper.check_skull(skull or 0)
    if "heal_in_self_dps" in sus and int(sus.get("skull") or 0) == s:
        hps = _num(sus.get("heal_in_self_dps"))
    else:
        amp = 1.0 + _num(sus.get("amp_self_pct")) / 100.0
        hps = ((_num(sus.get("self_heal_hps")) + _num(sus.get("potion_floor_hps"))) * amp + _num(sus.get("lifesteal_hps"))) * reaper.self_heal_combat(s) \
            + _num(sus.get("regen_hps")) * reaper.self_heal_combat(s)
    return hps * P["k5_pull_s"]


def ooc_heal_in_gap(sus: dict, vals: dict, skull) -> float:
    """HP an out-of-combat heal source gives back in the downtime between two pulls (engine loop 26): the sheet's ``ooc_heal_hps`` (the Death Aura of a
    Pale Master in a Pale Shroud, written by ``leveling_plan.patch_sheet``; absent for every other build) times ``k5_gap_s``, times the healing
    amplification of the sustain profile, times the Reaper OUT-of-combat factor (``sus['reaper_other']`` = ``reaper.heal_other(skull)`` = (26 - skull) / 25, wiki: out-of-combat self healing,
    not the in-combat ``self_heal_combat`` the pull's heal uses)."""
    hps = _num(vals.get("ooc_heal_hps"))
    if hps <= 0 or P["k5_gap_s"] <= 0:
        return 0.0
    amp = 1.0 + _num(sus.get("amp_self_pct")) / 100.0
    s = _sustain.reaper.check_skull(skull or 0)
    f_out = _num(sus.get("reaper_other"), 1.0) if int(sus.get("skull") or 0) == s else _sustain.reaper.heal_other(s)      # the profile holds heal_other(skull) at its own skull; else the table (sustain's reaper import: no new import)
    return hps * amp * f_out * P["k5_gap_s"]


def _k5(sus: dict, vals: dict, skull, level: int, diff: str) -> CriterionResult:
    """Self sustain per pull (S4): ``(HP given back in one pull + temporary HP re-applied each pull + the out-of-combat heal of the downtime after it) / max HP``. A per-pull share of the health pool, not an
    HP/s over a monster intake that no heal reaches: a build with no heal source gets the consumables baseline only (potions, clickies), the par is fitted on
    builds that carry that baseline."""
    hp = _num(vals.get("hp"))
    temp = _num(vals.get("temp_hp_static")) * P["k5_temp_share"]
    heal = heal_in_pull(sus, skull)
    gap = ooc_heal_in_gap(sus, vals, skull)
    x = (heal + temp + gap) / max(hp, 1.0)
    return _mk("K5", x, lp.par("K5", level, diff), lo=x / P["mono_hi"], hi=x / P["mono_lo"],
               flags=list(sus.get("flags") or []) + (["ooc_heal"] if gap > 0 else []))


def pulls_needed(difficulty: str) -> float:
    key = {"casual": "pulls_needed_casual", "normal": "pulls_needed_normal", "hard": "pulls_needed_hard", "elite": "pulls_needed_elite"}
    d = str(difficulty).lower()
    return P[key.get(d, "pulls_needed_elite")]


#: ki engines of damage.ENGINES: unvalidated until WP15 supplies a scoreable claim (design 1.2 I)
from .ki import KI_ENGINES


def _is_resource_bound(engine: str | None) -> bool:
    return _engine_kind(engine) == "caster" and engine not in KI_ENGINES


def sp_regen_rates(vals: dict, scenario: dict | None, window_s: float | None = None) -> tuple:
    """(stated, passive) SP per second over the K6 window: the SAME resolution the damage solver uses (``spells.resolve_regen``): the scenario's stated
    regeneration (the consumables baseline sets it, ``consumables.scenario_patch``), else the D default of ``spells.PARAMS``, plus the sheet's items regen.
    One number for K1, K2 and K6 (audit S1)."""
    from . import spells
    Pn = {k: spells.PARAMS[k][0] for k in ("sp_regen_per_s", "sp_regen_sustained_per_s", "sustained_window_s")}
    return spells.resolve_regen(vals, Pn, scenario, float(window_s if window_s is not None else P["k6_rate_window_s"]))


def _k6(vals: dict, engine: str, dps_st: dict, m: dict, t_pack: float, diff: str, level: int, dps_sus: dict | None = None,
        scenario: dict | None = None, aoe_sus: dict | None = None, drain: float = 0.0) -> CriterionResult:
    """Pulls sustainable from the SP pool of a caster (design 3.2 K6); resource-free builds get exactly par.

    SP spent to clear one pack = the pack's HP over the damage the sustained rotation deals per SP (``dps / sp_rate`` of the 180 s solve, AoE when the pack
    has several monsters), plus the SP the own heals and plan buffs drain during the pull. It is judged against the regeneration that funded that same
    rotation (:func:`sp_regen_rates`: the consumables baseline, one number for K1, K2 and K6, audit S1). The previous form (sustained spend RATE x pull
    length) was a tautology: the solver spends its whole budget over the window, so the rate was pool / window + regeneration and K6 read window / pull
    length whatever the build. Without a damage-per-SP figure (an injected DPS) the rate form is kept (flag ``k6_rate_form``)."""
    flags: list = []
    if engine in KI_ENGINES:
        return _mk("K6", 1.0, 1.0, flags=["ki_unvalidated", "ki_pool_unmodelled"])
    pool = _num(vals.get("sp_max"), _num(vals.get("sp")))
    if not _is_resource_bound(engine) or pool <= 0:
        return _mk("K6", 1.0, 1.0, flags=["resource_free"])
    rate = dps_st.get("sp_rate")
    if dps_sus is not None and dps_sus.get("sp_rate") is not None:
        rate = dps_sus["sp_rate"]
    if rate is None:
        return _mk("K6", 1.0, 1.0, flags=["sp_rate_unknown"])
    stated, passive = sp_regen_rates(vals, scenario)
    regen = stated + passive
    pull_s = _clamp(t_pack, P["pull_s_min"], P["pull_s_max"])
    # Engine loop 40: the pack is priced from the pack window rotation (AoE solve) whatever it spends, zero SP included: SP per pack = time to clear the pack
    # (pack HP over the pack DPS) x the SP rate of that same rotation, so the cost goes to 0 continuously as the rate does. Only an unknown rate (None: an
    # injected DPS, no spell rows) falls back to the single-target sustained rotation. Before, a rotation spending exactly 0 SP read the single-target rotation
    # (a far higher SP per pack) while one spending 0.01 SP/s read its own near-zero cost: a jump to the cap.
    src = aoe_sus if (aoe_sus is not None and aoe_sus.get("sp_rate") is not None) else dps_sus
    if src is not None and src.get("sp_rate") is not None and src.get("dps", 0) > 0 and m.get("pack_hp"):
        sp_pack = float(m["pack_hp"]) / (float(src["dps"]) / float(src["sp_rate"])) if src["sp_rate"] else 0.0     # SP of the sustained rotation over the time it needs to clear the pack
        cost = sp_pack + max(0.0, drain) * pull_s
        flags.append("k6_per_pack")
    else:
        cost = (rate + max(0.0, drain)) * pull_s
        flags.append("k6_rate_form")
    net = max(cost - regen * pull_s, P["k6_net_floor"] * cost, 1e-9)
    pulls = pool / net
    need = pulls_needed(diff)
    x = min(P["k6_cap"], pulls / need)
    lo = min(P["k6_cap"], pulls / need / P["mono_hi"])
    hi = min(P["k6_cap"], pulls / need / P["mono_lo"])
    if regen <= 0:
        flags.append("no_sp_regen")
    return _mk("K6", x, 1.0, lo=min(lo, x), hi=max(hi, x), flags=flags)


def _k7(vals: dict, names: set, level: int, diff: str, spell_names=()) -> CriterionResult:
    sp = vals.get("movement_speed_pct")
    flags = [] if isinstance(sp, (int, float)) else ["key_absent:movement_speed_pct"]
    sources = sorted(set(mobility_kinds(names)) | set(mobility_spell_kinds(spell_names)))     # one source per kind: a spell and an enhancement of one kind do not add
    ms = vals.get("mobility_sources")
    n_src = len(ms) if isinstance(ms, (list, tuple)) else len(sources)
    pace = 1.0 + min(P["pace_cap"], P["pace_per_source"] * n_src)
    x = (1.0 + _num(sp) / 100.0) * pace
    par_v = lp.par("K7", level, diff)
    if n_src == 0 and par_v > 0 and abs(x / par_v - 1.0) <= P["k7_na_tol"]:
        # LV-05: the pace every build of the kit has (Haste clickie, the same movement speed): constant over the KB, it carries no information, so it leaves the weights
        flags = flags + ["no_source", "pace_at_kit_par"]
    return _mk("K7", x, par_v, flags=flags + (["mobility_sources:%d" % n_src] if n_src else []))


def skill_total(vals: dict, skill: str) -> float | None:
    """Skill total from ``skill_totals`` (S13) or, before WP1 is merged, the legacy ``skills`` map; None = untrained / absent."""
    st = vals.get("skill_totals")
    if isinstance(st, dict) and skill in st:
        v = st[skill]
    else:
        sk = vals.get("skills")
        v = sk.get(skill) if isinstance(sk, dict) else None
    if not isinstance(v, (int, float)) or v < 0:
        return None
    return float(v)


def p_skill(total: float | None, dc: float) -> float:
    """Design K8: ``clamp((21 + total - DC) / 20, 0, 1)``; untrained = 0 (no automatic success on a natural 20 for skills, D)."""
    if total is None:
        return 0.0
    return _clamp((21.0 + total - dc) / 20.0, 0.0, 1.0)


def _k8(vals: dict, m: dict, level: int, diff: str, dc_shift: float = 0.0, knock: float | None = None) -> CriterionResult:
    """Traps and locks (design K8). Engine loop 45: the applicability gate reads Disable Device and Open Lock (Search only finds a trap, ``k8_gate_search``); ``knock``
    (Open Lock total of the Knock spell) raises the Open Lock chance of a build that passes the gate, it never opens the gate by itself."""
    dc = float(m["dc_trap"]) + dc_shift
    w = (P["k8_w_disable"], P["k8_w_openlock"], P["k8_w_search"], P["k8_w_umd"])
    sk = ("Disable Device", "Open Lock", "Search", "Use Magic Device")
    tot = [skill_total(vals, s) for s in sk]
    pr = [p_skill(t, dc) for t in tot]
    gate = pr[:3] if P["k8_gate_search"] else pr[:2]
    if knock is not None and not (max(gate) < P["k8_min_p"] and "skill_totals" in vals):
        tot[1] = max(tot[1] if tot[1] is not None else knock, knock)
        pr[1] = p_skill(tot[1], dc)
    if max(gate) < P["k8_min_p"] and "skill_totals" in vals:
        # LV-08: no trap skill that can plausibly open a lock or disarm a trap at this DC: the build skips them (a hireling, a party mate), K8 does not apply
        # and leaves the role weights (leveling_score ``drop_na``); a trapsmith keeps it
        return _mk("K8", P["par_p"], P["par_p"], flags=["no_source", "no_trap_skills"])
    x = sum(a * b for a, b in zip(w, pr))
    lo = sum(a * p_skill(t, dc + P["dc_pm"]) for a, t in zip(w, tot))
    hi = sum(a * p_skill(t, dc - P["dc_pm"]) for a, t in zip(w, tot))
    flags = [] if ("skill_totals" in vals or "skills" in vals) else ["key_absent:skill_totals"]
    flags += [f"untrained:{s}" for s, t in zip(sk, tot) if t is None]
    if knock is not None:
        flags.append("knock_open_lock")
    return _mk("K8", x, P["par_p"], lo=lo, hi=hi, flags=flags)


def _ability_mod(vals: dict, ab) -> float:
    names = ab if isinstance(ab, (list, tuple)) else [ab]
    best = None
    for n in names:
        key = _ABILITY_KEY.get(str(n).lower())
        v = vals.get(key) if key else None
        if isinstance(v, (int, float)):
            mod = math.floor((v - 10) / 2)
            best = mod if best is None else max(best, mod)
    return float(best or 0)


def _source_dc(src: dict, vals: dict, ctx: dict | None = None) -> float | None:
    """DC of a CC source: the stored one (+ ability modifier for a feat), else the sheet's ``spell_dc_total`` for the school
    (fallback ``10 + spell level + casting-stat modifier`` when the key is absent)."""
    if src.get("kind") == "spell":
        row = (vals.get("spell_dc_by_class") or {}).get(src.get("class")) if src.get("class") else None      # the casting class of the source, not the primary one (as spells.control, engine loop 146)
        if isinstance(row, dict) and isinstance(row.get("dc"), dict) and src.get("school") in row["dc"]:
            dc_c, top_c = float(row["dc"][src["school"]]), float(row.get("top") or 0.0)
            return dc_c - top_c + float(src.get("spell_level", 1)) if top_c else dc_c   # [E] 10 + spell level + mods of the casting class, 2026-12-16
        tot = vals.get("spell_dc_total")
        if isinstance(tot, dict) and src.get("school") in tot:
            top = vals.get("spell_dc_top")
            dc = float(tot[src["school"]])
            # the sheet total is priced at the TOP slot level: take the gap to the spell's own level off (dc_per_spell_level 1, as spells.control)
            return dc - float(top) + float(src.get("spell_level", 1)) if isinstance(top, (int, float)) else dc   # [E] 10 + spell level + mods, 2026-12-16
        return 10.0 + float(src.get("spell_level", 1)) + _ability_mod(vals, src.get("dc_ability")) + _num((vals.get("spell_dc") or {}).get(src.get("school"))
                                                                                                          if isinstance(vals.get("spell_dc"), dict) else 0.0)
    if src.get("dc") is None:
        return None
    dc = float(src["dc"]) + (_ability_mod(vals, src.get("dc_ability")) if src.get("kind") in ("feat", "enhancement") else 0.0)
    if src.get("dc_skill"):                                  # a printed "DC = skill + d20": the skill total (the d20 is in ``dc`` as its mean)
        dc += skill_total(vals, src["dc_skill"]) or 0.0
    if src.get("dc_class"):                                  # a printed "+ class level"
        dc += float(((ctx or {}).get("class_levels") or {}).get(src["dc_class"], 0))
    return dc


def _cl_of(vals: dict, ctx: dict, src: dict) -> float:
    cl = vals.get("spell_cl")
    if isinstance(cl, dict):
        # the sheet's '*' is the primary caster's level: a source of a lower secondary class reads that class's own level, as the heals do (engine loop 136)
        cl = _sustain._heal_cl_table({"spell_cl": cl, "caster_level": vals.get("caster_level")}, src.get("class"))
        for key in (src["name"], src.get("school"), "*"):
            if key in cl:
                return float(cl[key])
    return float((ctx.get("class_levels") or {}).get(src.get("class"), ctx.get("level", 1)))


def cc_available(src: dict, vals: dict, ctx: dict, owned: set) -> bool:
    """Is a CC source usable by this sheet: class level reached and casting stat sufficient (spells), the feat / enhancement / item owned."""
    if src["kind"] == "spell":
        cls = (ctx.get("class_levels") or {}).get(src["class"], 0)
        if cls < src["castable_level"]:
            return False
        need = 10 + int(src.get("spell_level", 1))
        key = _ABILITY_KEY.get(str(src.get("dc_ability") or "").lower())
        score = vals.get(key) if key else None
        return not isinstance(score, (int, float)) or score >= need
    return src["name"] in owned


def _p_land(dc: float, save_m: float, none_save: bool = False) -> float:
    """Chance that the monster FAILS its save: ``(DC - save - 1) / 20`` clamped (design K9 prints the pass side, see NOTES)."""
    if none_save:
        return P["cc_p_ceil"]
    return _clamp((dc - save_m - 1.0) / 20.0, P["cc_p_floor"], P["cc_p_ceil"])


def _k9(vals: dict, ctx: dict, owned: set, m: dict, skull, level: int, diff: str, sources: list | None) -> CriterionResult:
    from . import reaper
    skull = reaper.check_skull(skull or 0)
    par_v = lp.par("K9", level, diff)
    best, best_src, lo_b, hi_b = 0.0, None, 0.0, 0.0
    for src in (sources if sources is not None else cc_sources()):
        if not cc_available(src, vals, ctx, owned):
            continue
        dc = _source_dc(src, vals, ctx)
        if dc is None and src["save"] != "none":
            continue
        sv = m["saves"].get(_SAVE_KEY.get(src["save"], ""), m.get("dc_cc_save", 0.0))
        dur = float(src.get("duration_s") or 0.0) + float(src.get("duration_per_cl_s") or 0.0) * _cl_of(vals, ctx, src)
        dur = reaper.cc_duration(dur, skull) if dur > 0 else 0.0
        if dur <= 0:
            continue
        cd = float(src.get("cooldown_s") or 0.0)
        up = min(1.0, dur / max(cd, dur))
        pc = float(src.get("proc_chance", 1.0))
        none_save = src["save"] == "none"
        x = _p_land(dc or 0.0, sv, none_save) * up * pc
        if x > best:
            best, best_src = x, src["name"]
            lo_b = _p_land((dc or 0.0) - P["dc_pm"], sv, none_save) * up * pc
            hi_b = _p_land((dc or 0.0) + P["dc_pm"], sv, none_save) * up * pc
    if best_src is None:
        return _mk("K9", par_v, par_v, flags=["no_cc_source"])        # no CC source scores exactly par, never 0 (design 3.2)
    flags = [f"best:{best_src}"]
    if best < par_v:        # a weak source never scores below having none (design 3.2: CC adds up to 100, its absence is par): floor at par
        flags.append("cc_below_par_floored")
        best, lo_b, hi_b = par_v, min(lo_b, par_v), par_v
    return _mk("K9", best, par_v, lo=min(lo_b, best), hi=max(hi_b, best), flags=flags)


def threat_style(engine: str | None) -> str:
    return {"melee": "melee", "ranged": "ranged", "caster": "spell"}[_engine_kind(engine)]


def taunt_term(vals: dict, owned: set, m: dict, extra_sources: list | None = None) -> tuple[float, list]:
    """``sum over taunt sources of p_success * hate / cooldown`` (design 3.2 KT). Sources: the sheet's ``taunt_sources`` (S13) and the
    owned names found in ``taunt-sources.json``; hate and cooldown fall back to the PARAMS defaults (D)."""
    tab = taunt_table()
    rows = {r["name"]: r for r in tab["sources"]}
    wanted: dict = {}
    for s in vals.get("taunt_sources") or []:
        if isinstance(s, dict) and s.get("name"):
            wanted[s["name"]] = s
    for n in owned:
        if n in rows and rows[n]["kind"] != "skill":
            wanted.setdefault(n, {"name": n})
    for s in extra_sources or []:
        wanted[s["name"]] = s
    total, used = 0.0, []
    for name, s in wanted.items():
        row = rows.get(name) or tab["default"]
        hate = s.get("hate", row.get("hate"))
        cd = s.get("cooldown_s", row.get("cooldown_s"))
        hate = P["taunt_default_hate"] if hate is None else float(hate)
        cd = P["taunt_default_cd_s"] if cd is None else float(cd)
        skill = s.get("skill", row.get("skill"))
        p = 1.0 if not skill else p_skill(skill_total(vals, skill), float(m["dc_taunt"]))
        total += p * hate / max(cd, 1e-9)
        used.append(name)
    return total, used


def _kt(vals: dict, owned: set, engine: str, dps_st: dict, m: dict, level: int, diff: str) -> CriterionResult:
    style = threat_style(engine)
    thr = vals.get("threat") if isinstance(vals.get("threat"), dict) else {}
    flags = [] if "threat" in vals else ["key_absent:threat"]
    t_dps = dps_st["dps"] * (1.0 + _num(thr.get(style)) / 100.0)
    tt, used = taunt_term(vals, owned, m)
    par_dps = float(m["hp"]) / max(lp.par("K1", level, diff), 1e-9)
    x = (t_dps + tt) / max(P["tank_threat_margin"] * par_dps, 1e-9)
    return _mk("KT", x, 1.0, lo=x / P["mono_hi"], hi=x / P["mono_lo"], flags=flags + [f"taunt:{n}" for n in used])


def _kh(sus: dict, m: dict, skull, level: int, diff: str) -> CriterionResult:
    from . import reaper
    out = _num(sus.get("heal_output"))
    x = out * reaper.heal_other(reaper.check_skull(skull or 0)) / max(float(m["dps_in"]) * P["party_spread"], 1e-9)
    return _mk("KH", x, lp.par("KH", level, diff), lo=x / P["mono_hi"], hi=x / P["mono_lo"], flags=list(sus.get("flags") or []))


# ----------------------------------------------------------------------------------------------------------- orchestration
def _skull_scaled_monster(m: dict, skull, ehp, flags: list) -> dict:
    """The monster row, scaled by the damage-taken multiplier of the scenario skull when the row is not the R-n row (flag appended)."""
    from . import reaper
    skull = reaper.check_skull(skull or 0)
    if skull and m.get("skull") != skull and ehp is None:
        # a Reaper scenario over a monster row that is not the R-n row: apply the damage-taken multiplier once, so K3 / K5 read the same skull
        # as the player side (never reached at skull 0, so no non-Reaper result moves)
        # a row that already carries another skull has that skull's multiplier inside: scale by the ratio, not by the full multiplier
        f = reaper.dmg_taken(skull) / max(reaper.dmg_taken(int(m.get("skull") or 0)), 1e-9)
        m = dict(m, dmg_per_hit=float(m["dmg_per_hit"]) * f, dps_in=float(m["dps_in"]) * f, skull=skull)
        flags.append("monster_scaled_to_scenario_skull")
    return m


def _caster_sustained(sheet: dict, engine: str, sc: dict, m: dict, build, st: dict, n_pack: int, dps) -> tuple:
    """``(sus_dps, sp_sus, ag_sus)``: the sustained single-target result for K1, and the SP-rate and pack results for K6 (all None unless a caster)."""
    sus_dps = None
    caster = _is_resource_bound(engine) and dps is None
    if caster and float(m["hp"]) / max(st["dps"], 1e-9) > 30.0:
        sus_dps = _dps(sheet, engine, sc, m, 1, build, window=180.0, interval=False)
    sp_sus = None
    if caster:
        # K6 reads the SP spend rate over the sustained window, not over the 30 s burst window (calage K3): the burst window lets the rotation solver
        # empty the whole pool, and it flips from a cheap filler to a metamagic spender at a pool threshold, so that K6 FELL when the pool GREW
        # (caster eda3d5ce, level 5, Reaper points none -> some: rate 2.0 -> 16.7 SP/s, K6 100 -> 17.9). The result already computed for K1 is reused.
        # Limit (measured, calage-k3.md section 6): the sustained rate still depends on the pool when the pool binds, so K6 is not monotone in the pool in general.
        w = float(P["k6_rate_window_s"])
        sp_sus = sus_dps if (sus_dps is not None and w == 180.0) else _dps(sheet, engine, sc, m, 1, build, window=w, interval=False)

    ag_sus = None
    if caster:
        # K6 reads the damage per SP of the sustained rotation on the whole pack (AoE solve, same 180 s window as the single-target one)
        ag_sus = _dps(sheet, engine, sc, m, n_pack, build, window=float(P["k6_rate_window_s"]), interval=False) if n_pack > 1 else sp_sus
    return sus_dps, sp_sus, ag_sus


def _survival_ehp(sheet: dict, vals: dict, sus: dict, m: dict, sc: dict, ehp, skull) -> tuple:
    """``(lump, eh)``: the per-pull lump of self-heal HP and the effective-HP result K3 reads (the sheet without the consumable heals when a kit applied)."""
    kit_on = "potion_heal_hps" in vals                     # the consumables baseline was applied to this sheet (consumables.apply)
    lump = 0.0
    if kit_on and ehp is None:
        # S4: the self-heals and the consumable heals are a per-pull lump of HP (K3) and a per-pull share (K5): survival sees the sheet without them
        from . import reaper
        amp = 1.0 + _num(sus.get("amp_self_pct")) / 100.0
        lump = (_num(sus.get("self_heal_hps")) + _num(sus.get("potion_floor_hps"))) * amp * reaper.self_heal_combat(reaper.check_skull(skull or 0)) * P["k5_pull_s"]
        eh = _ehp(consumables_strip(sheet), vals, m, sc, ehp)
    else:
        eh = _ehp(sheet, vals, m, sc, ehp)
    return lump, eh


def _tag_criteria_flags(res: dict, flags: list, st: dict, engine: str, m: dict) -> None:
    """Add the ki-unvalidated and monster-fallback flags to the level flags and to the criteria they concern."""
    if "ki_unvalidated" in st["flags"] or engine in KI_ENGINES:
        flags.append("ki_unvalidated")
        for k in ("K1", "K2", "K6"):
            if "ki_unvalidated" not in res[k].flags:
                res[k].flags.append("ki_unvalidated")
    if lp.monster_is_fallback(m):
        for k in ("K1", "K2", "K3", "K4", "K8", "K9"):
            if res[k] is not None and lp.MONSTER_FALLBACK_FLAG not in res[k].flags:
                res[k].flags.append(lp.MONSTER_FALLBACK_FLAG)


def criteria_from_sheet(sheet: dict, level: int, *, engine: str, difficulty: str = "hard", role: str | None = None,
                        scenario: dict | None = None, monster: dict | None = None, dps: Any = None, dps_aoe: Any = None,
                        ehp: dict | None = None, sustain_prof: dict | None = None, cc_sources: list | None = None,
                        owned_names=None, build=None, sp_drain: float = 0.0, self_heal_amp: bool = False) -> LevelCriteria:
    """The criteria of one level from a sheet (pure, snapshot-free, used by ``evaluate_level``, ``evaluate_endgame`` and gear sets).

    ``engine`` fixes the damage engine; ``role`` defaults to the engine's role. Injected results (``dps``, ``dps_aoe``, ``ehp``,
    ``sustain_prof``) replace the live calls. KT is computed only for ``role == "tank"`` and KH only for ``"healer"`` (None otherwise).
    ``sp_drain`` (SP/s the leveling plan and the own heals spend outside the damage rotation) is added to the spend rate K6 judges. ``self_heal_amp`` is
    kept for callers and ignored: K5 reads the amplified ``heal_in_self_dps`` of the sustain profile.
    A ki engine carries ``ki_unvalidated`` on every damage criterion (design 1.2 I)."""
    level = int(level)
    role = role or role_of_engine(engine)
    sc = dict(scenario or {})
    skull = _sustain.reaper.check_skull(sc.get("skull") or 0)      # one checked skull for every reader below, K3's EHP included (engine loop 118); no new import
    if sc.get("skull"):
        sc["skull"] = skull                                         # an integral float (6.0) reaches _ehp as the same int the other readers use
    m = monster if monster is not None else lp.monster(level, difficulty)
    vals = _vals(sheet)
    ctx = _ctx(sheet)
    ctx = dict(ctx, level=ctx.get("level", level))
    spell_names: set = set()
    knock_tot: list = []
    names = _owned(sheet, owned_names, build, spell_names, knock_tot)
    flags: list = []
    m = _skull_scaled_monster(m, skull, ehp, flags)
    if lp.monster_is_fallback(m):
        flags.append(lp.MONSTER_FALLBACK_FLAG)

    st = _as_dps(dps) or _dps(sheet, engine, sc, m, 1, build)
    n_pack = int(m.get("n_pack") or 1)
    ag = _as_dps(dps_aoe) or (_dps(sheet, engine, sc, m, n_pack, build) if n_pack > 1 else st)
    sus_dps, sp_sus, ag_sus = _caster_sustained(sheet, engine, sc, m, build, st, n_pack, dps)
    res: dict = {}
    res["K1"] = _k1(st, m, level, difficulty, sus_dps, flags)
    res["K2"] = _k2(ag, st, m, level, difficulty)
    sus = _sustain_profile(sheet, vals, sc, m, st["dps"], sustain_prof, build)
    lump, eh = _survival_ehp(sheet, vals, sus, m, sc, ehp, skull)
    res["K3"], aux = _k3(eh, m, level, difficulty, lump, _num(vals.get("hp")) + _num(vals.get("temp_hp_static")), melee_exposure(engine), melee_exposure(engine, edge=True))
    res["K4"] = _k4(vals, m, names, level, difficulty)
    res["K5"] = _k5(sus, vals, skull, level, difficulty)
    res["K6"] = _k6(vals, engine, st, m, res["K2"].raw, difficulty, level, sp_sus, sc, ag_sus, sp_drain)
    res["K7"] = _k7(vals, names, level, difficulty, spell_names)
    res["K8"] = _k8(vals, m, level, difficulty, knock=knock_tot[0] if knock_tot else None)
    res["K9"] = _k9(vals, ctx, names, m, skull, level, difficulty, cc_sources)
    res["KT"] = _kt(vals, names, engine, st, m, level, difficulty) if role == "tank" else None
    res["KH"] = _kh(sus, m, skull, level, difficulty) if role == "healer" else None
    _tag_criteria_flags(res, flags, st, engine, m)
    ex = {"monster_source": m.get("source"), "dps_st": _r(st["dps"]), "dps_aoe": _r(ag["dps"]), "engine": engine,
          "p_hit_m": _r(aux["p_hit_m"]), "monster": {k: m[k] for k in ("level", "hp", "ac", "dmg_per_hit", "dc", "n_pack")}}
    return LevelCriteria(level, str(difficulty), role, res, sorted(set(flags)), ex)


# ----------------------------------------------------------------------------------------------------------- level and endgame
def scenario_leveling(level: int, engine: str | None = None, *, toggles=None, skull: int = 0, reaper_points: str = "none", role: str | None = None,
                      quest_level_offset: int = 0, params: dict | None = None) -> dict:
    """The explicit ``P_leveling`` of design 5.2 for a snapshot at ``level``: no Reaper points, no epic past-life stances, no rare
    filigrees, skull 0 (Reaper off), ``builder_fidelity`` False, ``missing_weapon`` plain, engine pinned. WP2 extends the profile itself;
    these overrides are idempotent with it.

    ``skull`` (default 0 = today's scenario, bit for bit) and ``reaper_points`` (``none`` / ``some`` / ``max``, default ``none``) make it the
    solo Reaper leveling scenario of ``reaper_leveling.scenario_overrides``: Reaper stance, the same skull on the player and the monster side,
    the points the profile can place at ``level`` (``role`` picks the second tree), non calibre (src#maint-app-reaper-leveling-spec 8)."""
    from . import scenario
    over = {"level": int(level), "reaper_points": {}, "epic_past_life_stances": "none", "rare": False, "skull": 0,
            "builder_fidelity": False, "missing_weapon": "plain", "boat": False}
    if engine:
        over["engine"] = engine
    if toggles is not None:
        over["toggles"] = toggles
    if skull:
        from . import reaper_leveling as rl
        over.update(rl.scenario_overrides(level, skull, reaper_points, role, offset=quest_level_offset, params=params))
    elif reaper_points != "none":
        raise ValueError("reaper_points needs a skull: pass skull 1..10 with the profile, or reaper_points='none'.\nFix: skull=<1..10>")
    return scenario.get("P_leveling", **over)


_ENGINE_MEMO: dict = {}


def engine_of_build(build, sheet36: dict | None = None) -> str | None:
    """Engine of the FINAL build (pinned for every level, design 3.2): ``damage.detect_engine`` on the build as given, at P0.

    Round 8 (audit EG-6, handoff of engine package E): there is ONE classifier. The KB annotation of ``catalog.engine_of`` is the same call made once
    at mining time, but it goes stale and it answered an engine for a blank page; the leveling score and the DPS score must carry the same label
    (a ki caster is ``ki-caster`` in both), so this reads the classifier itself, like ``leveling_snapshot.engine_of``. ``None`` when no tree, weapon,
    feat or name evidence names an engine (``damage.undetected_message``): the callers refuse or keep their unpinned behaviour, they never guess.
    Memoised per build object (the build is held, so a recycled ``id`` cannot return another build's engine)."""
    key = id(build)
    hit = _ENGINE_MEMO.get(key)
    if hit is not None and hit[0] is build:
        return hit[1]
    from . import damage, scenario, stats
    sh = sheet36 or stats.compute(build, scenario.get("P0"))
    eng = damage.detect_engine(build, sh)[0]
    if len(_ENGINE_MEMO) > 512:
        _ENGINE_MEMO.clear()
    _ENGINE_MEMO[key] = (build, eng)
    return eng


#: legality codes that say "a prerequisite is unmet at level L" (design 3.8: feat / enhancement / spell prerequisite, class order). Level D choice.
LEGAL_HARD_CODES = ("feat.prereq", "feat.level", "item.req", "spell.", "class.order", "class.level")
#: codes that describe the history of the page or the purchase-order heuristic, not a capability the character lacks (measured on the KB:
#: skill.grid 419, item.min_spent 135, item.rank 113 over 95 builds x 4 levels): reported in ``noise``, never fail a level
LEGAL_NOISE_CODES = ("skill.grid", "item.min_spent", "item.rank", "item.selection", "class.not_accessible", "race.access", "ap.budget", "dp.budget")


_ABILITY_PREREQ = re.compile(r"Ability [A-Z][a-z]+ \d+")


def _is_hard(v: dict, life: str | None = None) -> bool:
    if v.get("severity") != "error" or v["code"] in LEGAL_NOISE_CODES:
        return False
    msg = str(v.get("message", ""))
    if v["code"] == "feat.prereq" and "Past Life" in msg:
        return False                       # past-life feats are an access matter (first life drops them), not a level prerequisite
    if v["code"] == "feat.prereq" and life == "first" and (_ABILITY_PREREQ.search(msg) or msg.rstrip().endswith(":")):
        return False                       # [D] first-life stat re-spend (28-point buy) artifact of leveling_snapshot.prepare_build, see NOTES
    return any(v["code"].startswith(c) for c in LEGAL_HARD_CODES)


def legal_at_level(snap) -> dict:
    """``{ok, errors, noise}`` of the snapshot judged at its level (``legal.check`` through ``leveling_snapshot.check_snapshot``, which uses
    the level-L budgets). Only prerequisite errors (``LEGAL_HARD_CODES``) fail a level: the soft handling of retrained feats of design 3.8
    keeps a build from failing its own history (``skill.grid`` and the purchase-order codes are counted in ``noise``)."""
    ls = _lsnap
    rep = ls.check_snapshot(snap)
    life = getattr(snap, "life", None)
    hard = [v for v in rep["violations"] if _is_hard(v, life)]
    noise: dict = {}
    for v in rep["violations"]:
        if v.get("severity") == "error" and not _is_hard(v, life):
            noise[v["code"]] = noise.get(v["code"], 0) + 1
    return {"ok": not hard, "errors": [f"[{v['code']}] {v['message']}" for v in hard][:5], "noise": noise}


def _scenario_with_plan(sc: dict, prep: dict) -> dict:
    """A copy of the scenario with the plan's owned buffs, stances and spell parameters (the SP drain adds to the own heals' drain)."""
    sc = dict(sc, buffs=list(sc.get("buffs") or []) + [b for b in prep["buffs"] if b not in (sc.get("buffs") or [])])
    if prep["stances"]:
        tg = sc.get("toggles")
        base = ["auto"] if tg == "auto" else (list(tg) if isinstance(tg, (list, tuple, set)) else [])
        sc["toggles"] = base + [x for x in prep["stances"] if x not in base]
    dp = dict(sc.get("damage_params") or {})
    sp = dict(dp.get("spells_params") or {})
    for key, val in prep["spells_params"].items():
        sp[key] = (float(sp.get(key) or 0.0) + float(val)) if key == "sp_drain_per_s" else val      # the drain adds to the own heals' drain
    dp["spells_params"] = sp
    sc["damage_params"] = dp
    return sc


def _legal_or_crash(snap) -> dict:
    try:
        return legal_at_level(snap)
    except Exception as e:  # noqa: BLE001 - a checker crash must not hide the criteria: it is reported in extras["legal"]["crash"]
        return {"ok": True, "errors": [], "crash": f"{type(e).__name__}: {e}"}


def _shared_snapshot(damage, ls, build, level: int, order, gear, life):
    """``ls.snapshot(build, level, order=order, gear=gear, life=life)``, shared across the difficulties of one score call (engine loop 65): inside a ``damage.stance_memo()`` scope
    (builds are read only there) the snapshot of equal inputs (build, level, order, gear, life) is built once and every caller gets the same object, so the readers of the leveling score
    (``consumables.kit``, ``leveling_plan.derive`` / ``prepare`` / ``owned_view``, ``criteria_from_sheet``, ``legal_at_level``) must only READ it, as they do; the owned table and the other
    build-keyed stance memos then also hit across the four difficulties of a reach score. Outside a scope it is a plain snapshot."""
    memo = damage._stance_memo
    if memo is None:
        return ls.snapshot(build, level, order=order, gear=gear, life=life)
    plain = isinstance(order, (str, type(None)))
    key = ("leveling_criteria.snapshot", id(build), level, gear, life, order if plain else id(order))
    try:
        hit = memo.get(key)
    except TypeError:                                           # unhashable gear or life: no sharing, a plain snapshot
        return ls.snapshot(build, level, order=order, gear=gear, life=life)
    if hit is None or hit[0] is not build or (not plain and hit[1] is not order):
        hit = (build, order, ls.snapshot(build, level, order=order, gear=gear, life=life))
        if len(memo) >= damage._STANCE_MEMO_MAX:
            memo.clear()
        memo[key] = hit
    return hit[2]


def _canon(x, depth: int = 0):
    """Exact, hashable form of a scenario for the shared-sheet key: dict keys keep their type (``1`` and ``"1"`` differ), tuples and lists
    differ, floats by ``repr`` (``-0.0`` and ``0.0`` differ). ``None`` when a key cannot be sorted or the nesting is too deep (engine loop 73)."""
    try:
        if depth > 32:
            return None
        if isinstance(x, dict):
            items = []
            for k, v in x.items():
                c = _canon(v, depth + 1)
                if c is None and v is not None:
                    return None
                items.append(((type(k).__name__, repr(k)), c))
            return ("d", tuple(sorted(items)))
        if isinstance(x, (list, tuple)):
            out = []
            for v in x:
                c = _canon(v, depth + 1)
                if c is None and v is not None:
                    return None
                out.append(c)
            return (type(x).__name__, tuple(out))
        return (type(x).__name__, repr(x))
    except (TypeError, ValueError, RecursionError):
        return None


def _shared_sheet(damage, snap, sc: dict, skey) -> dict:
    """``snap.compute(sc)``, shared across the difficulties of one score call (engine loop 61): inside a ``damage.stance_memo()`` scope the sheet of equal inputs
    (build, level, gear, life, order, canonical scenario) is computed once and every caller gets the same object, so it is READ-ONLY: ``evaluate_level`` copies the two dicts the kit and the plan write into (``_writable``) before applying them.
    Outside a scope, or with a caller-supplied snapshot, it is a plain compute. ``damage`` is the module that owns the scope."""
    memo = damage._stance_memo
    if memo is None or skey is None:
        return snap.compute(sc)
    order = skey[4]
    key = ("leveling_criteria.sheet", id(skey[0]), skey[1], skey[2], skey[3], order if isinstance(order, (str, type(None))) else id(order),
           _canon(sc))
    if key[-1] is None:                 # a scenario the canonical form cannot read: compute it unshared, as outside a scope
        return snap.compute(sc)
    hit = memo.get(key)
    if hit is None or hit[0] is not skey[0] or hit[1] is not order and not isinstance(order, (str, type(None))):
        hit = (skey[0], order, snap.compute(sc))
        if len(memo) >= damage._STANCE_MEMO_MAX:
            memo.clear()
        memo[key] = hit
    return hit[2]


def _writable(sheet: dict) -> dict:
    """A sheet whose top level and ``values`` can be written without touching the original (``consumables.apply`` and ``leveling_plan.patch_sheet`` only assign scalars
    into ``values``); every deeper table stays shared."""
    return dict(sheet, values=dict(sheet.get("values") or {}))


def evaluate_level(build, level: int, *, difficulty: str = "hard", role: str | None = None, gear: str = "cannith", life: str = "first",
                   order=None, snapshot=None, scenario: dict | None = None, engine: str | None = None, monster: dict | None = None,
                   plan: dict | None = None, kit: str | None = "cheap", auto_plan: bool = True) -> LevelCriteria:
    """Criteria of ``build`` at ``level``: snapshot (``leveling_snapshot.snapshot``), ``P_leveling`` sheet, then ``criteria_from_sheet``.

    Every build is played with the same kit (round 8, audit S1 S3 S5 S6):

    * ``kit`` (``"cheap"`` default, ``"rich"``, or None / False for none): the consumables baseline of ``consumables.kit`` (potions, wands, scrolls, clickies, SP
      restoratives, power potions, the build's OWN heals); its report is ``extras["kit"]``;
    * the plan: a hand-written ``plan`` (``leveling_plan.load`` dict, opt-in, flagged ``plan_supplied``, not rankable) replaces the plan DERIVED for the build
      (``leveling_plan.derive``: the self-buffs, temporary HP, Stoneskin, songs and auras it owns, from ``data/leveling/spell-roles.json``); ``auto_plan=False``
      switches the derived plan off. ``extras["plan"]`` reports it, ``extras["plan"]["derived"]`` says which.

    ``legal_at_level`` (design 3.8) is evaluated and stored in ``extras["legal"]``; an error adds flag ``illegal_at_level``. Capping the level
    score at 40 is the aggregator's job (WP10 reads the flag)."""
    ls = _lsnap
    from . import damage
    from . import leveling_plan
    snap = snapshot if snapshot is not None else _shared_snapshot(damage, ls, build, level, order, gear, life)
    skey = (build, level, gear, life, order) if snapshot is None else None     # sheet memo identity (None: caller's own snapshot, never shared)
    eng = engine or engine_of_build(build)
    sc = scenario_leveling(level, eng)
    if scenario is not None:
        sc = dict(sc, **scenario)                    # the argument holds overrides ON TOP of P_leveling (as in reaper_leveling), not a replacement
    base_sc = sc
    sheet = _shared_sheet(damage, snap, sc, skey)
    kt = None
    if kit:
        from . import consumables
        kt = consumables.kit(sheet, build, snap.build, level, eng, policy=kit, pulls_per_rest=pulls_needed(difficulty),
                             worn_slots=set(getattr(snap.gear, "slots", None) if isinstance(getattr(snap.gear, "slots", None), dict) else ()), skull=int(sc.get("skull") or 0))
        sc = consumables.scenario_patch(sc, kt)
    pl, derived, prep = plan, False, None
    if pl is None and auto_plan:
        pl, derived = leveling_plan.derive(snap.build, level), True
    if pl is not None:
        # the plan: owned self-buffs as scenario buffs, the band's rotation and the SP drain
        prep = leveling_plan.prepare(pl, snap.build, level)
        sc = _scenario_with_plan(sc, prep)
    if sc is not base_sc:
        sheet = _shared_sheet(damage, snap, sc, skey)          # second pass: the kit's and the plan's buffs, stances and stated regeneration are in the scenario now
    if kt is not None or prep is not None:
        sheet = _writable(sheet)
    kit_added = consumables_apply(sheet, kt) if kt is not None else None
    added = leveling_plan_patch(sheet, prep, pl) if prep is not None else None
    drain = (prep["drain"] if prep is not None else 0.0) + (kt["sp_drain"] if kt is not None else 0.0)
    lc = criteria_from_sheet(sheet, level, engine=eng, difficulty=difficulty, role=role, scenario=sc, build=snap.build, monster=monster, sp_drain=drain)
    if kt is not None:
        lc.extras["kit"] = dict(kt["report"], added=kit_added)
    if prep is not None:
        lc.extras["plan"] = dict(prep["report"], added=added, costs=prep["costs"], derived=derived)
        if not derived:
            lc.flags = sorted(set(lc.flags) | {"plan_supplied"})
    lc.extras["gear"] = snap.gear_policy
    lc.extras["life"] = snap.life
    lc.extras["par_version"] = lp.PAR_VERSION
    if lp.par_gear_mismatch(snap.gear_policy):
        lc.flags = sorted(set(lc.flags) | {"par_gear_mismatch"})      # design 3.6: scored against curves fitted under another gear policy
    lg = _legal_or_crash(snap)
    lc.extras["legal"] = lg
    if not lg["ok"]:
        lc.flags = sorted(set(lc.flags) | {"illegal_at_level"})
    return lc


def evaluate_endgame(build, *, sheet: dict | None = None, scenario: dict | None = None, difficulty: str = "R6", role: str | None = None,
                     engine: str | None = None, with_k10: bool = False) -> LevelCriteria:
    """Criteria at the endgame profile: level 36, the legendary raid-boss target, skull from ``difficulty`` ``R<n>`` (design 3.5).

    ``sheet`` defaults to ``stats.compute(build, P_endgame)``. K10, kit independence, is read from ``objectives`` only with ``with_k10``
    (one objectives screen evaluation, about 1 s; nothing consumes it yet) and stored in ``extras["K10"]`` on the 0..100 scale (it is not one
    of the eleven criteria); without it ``extras["K10"]`` is None."""
    from . import scenario as scenmod, stats
    eng = engine or engine_of_build(build)
    skull = int(str(difficulty)[1:]) if str(difficulty).upper().startswith("R") and str(difficulty)[1:].isdigit() else 0
    if scenario is None:
        scenario = scenmod.get("P_endgame", skull=skull)
    scenario = dict(scenario, skull=skull)
    sh = sheet if sheet is not None else stats.compute(build, scenario)
    lc = criteria_from_sheet(sh, lp.LEVEL_CAP, engine=eng, difficulty=difficulty, role=role, scenario=scenario, build=build)
    lc.extras["K10"] = kit_independence(build, eng) if with_k10 else None   # loop 137: opt-in, K10 has no consumer and costs ~1 s per call
    return lc


def kit_independence(build, engine: str | None = None) -> float | None:
    """K10, the ``objectives`` kit-independence signal (``gear.independence``, 0..1 there) on the 0..100 scale that ``leveling_score.level_score`` and
    ``final_score`` expect for ``k10_score``; None when it cannot be read (no engine detected, or objectives refuses the build).

    The intent is built for ``engine`` (default: the detected engine of the build) with the objectives role of that engine and the default weights, so
    the kit objective is priced; the legality gate is off (K10 measures the kit, not the legality)."""
    try:
        from . import objectives
        eng = engine or engine_of_build(build)
        if not eng:
            return None
        role = "tank" if eng == "tank" else "healer" if eng == "healer" else "dps"
        res = objectives.evaluate(build, objectives.Intent(engine=eng, role=role), "screen", legal_gate=False)
        g = res.get("gear") if isinstance(res, dict) else getattr(res, "gear", None)
        v = (g or {}).get("independence")
        return 100.0 * min(1.0, max(0.0, float(v))) if v is not None else None
    except Exception:  # noqa: BLE001 - K10 is optional and feeds every endgame score: an objectives failure must give None, never abort the score (the real-build test guards the happy path)
        return None


# ----------------------------------------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    import argparse
    import sys
    ap = argparse.ArgumentParser(prog="python3 -m ddoengine.leveling_criteria", description="Leveling criteria v2 (K1-K9, KT, KH) at chosen levels.")
    ap.add_argument("build_ref", help="KB build id (8 hex), path or .DDOBuild file")
    ap.add_argument("--levels", default="1,10,20,36")
    ap.add_argument("--difficulty", default="hard")
    ap.add_argument("--role", default=None)
    ap.add_argument("--gear", default="cannith", choices=("none", "cannith", "own"))
    ap.add_argument("--life", default="first")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    from . import buildmodel as bm
    try:
        build = bm.load(a.build_ref)
    except Exception as e:  # noqa: BLE001 - CLI boundary: the load failure is printed and exits 2
        print(f"cannot load {a.build_ref!r}: {e}. Fix: pass a KB id from catalog.kb_ids() or a .DDOBuild path.", file=sys.stderr)
        return 2
    out = []
    for L in [int(x) for x in a.levels.split(",") if x.strip()]:
        out.append(evaluate_level(build, L, difficulty=a.difficulty, role=a.role, gear=a.gear, life=a.life))
    if a.json:
        print(json.dumps([lc.to_dict() for lc in out], indent=1))
        return 0
    print(f"{a.build_ref}  difficulty={a.difficulty}  par={lp.PAR_VERSION}")
    for lc in out:
        row = " ".join(f"{k}={r.score:5.1f}" for k, r in lc.results.items() if r is not None)
        print(f"L{lc.level:>2} [{lc.role}] {row}   {','.join(lc.flags)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


#: respec layouts of ``leveling_score`` (``layout="respec"``), reached through this module so the score keeps its single evaluator dependency
respec_priorities = _lsnap.respec_priorities
defer_priority = _lsnap.defer_priority
order_of = _lsnap.order_of
DEFER = _lsnap.DEFER
