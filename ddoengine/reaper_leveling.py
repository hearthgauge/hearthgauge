"""Solo Reaper leveling: skull R1..R10 for the leveling levels 1..36, and the "reach" by level band.

Specification: src#maint-app-reaper-leveling-spec (sections 2 to 10); owner report in French: src#maint-app-reaper-leveling.

WHAT THIS MODULE IS
    The one entry point that says, for a leveling snapshot at level L and a Reaper skull s, what the engine must change: the same skull on
    the monster side (``monsters.monster_at(L, "R<s>")``: damage x ``reaper.dmg_taken(s)``, saves +1.5 s) and on the player side
    (``scenario["skull"] = s``: damage dealt x ``reaper.dmg_dealt(s, "quests")``, self healing x ``reaper.self_heal_combat(s)``, CC duration,
    EHP of K3 at skull s). It touches nothing when s = 0: every non-Reaper result is bit-identical (tools/check_reaper_identity.py).

EVERYTHING HERE IS "NON CALIBRE"
    No claim can fit a Reaper-leveling constant: the three solo claims are in the holdout (validation/leveling-holdout.json, never read
    here), the fourth is a group of three (group stays "non noté"). Fewer than 3 independent units constrain nothing (rule 1.4), so no
    constant below is fitted. Every result carries ``reaper_uncalibrated``, evidence D (worst letter of any input; a criterion never carries a
    better letter than D here) and never a verdict. Group context: refused with ``NonNoteError``.

Evidence letters as in the repository: E exact (wiki cache or XML), M sourced with a modelling step, C observation, D hypothesis (has a
``PARAM_RANGES`` entry).
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

SCHEMA = "reaper-leveling-v1"
SKULLS = tuple(range(1, 11))
REAPER_DIFFICULTIES = tuple(f"R{n}" for n in SKULLS)
CONTEXTS = ("solo", "group")

# --------------------------------------------------------------------------- PARAMS: value, evidence letter, source, range (D)
PARAMS: dict = {
    # character points of the three profiles of the Reaper trees; ``none`` and ``max`` are exact, ``some`` is a reference point
    "rp_none": 0,
    "rp_some": 40,                  # D: 1.6 M RXP, threshold of the Core 6 (40 points spent in a tree); not an observed average
    "rp_max": 146,                  # E: 54 + 51 + 41, the sum of the costs of the three trees in the XML
    # first character level at which a Reaper enhancement can be bought
    "rp_min_level": 4,              # E: Reaper_*.tree.xml Core 1 requires level 4 (RE:192)
    # purchase policy: Grim Barricade up to this many points spent in it (the Core 4 threshold), then the tree of the role, then the rest
    "purchase_grim_first": 20,      # D: court-of-strahd-reaper.md 2.7; variants Grim only / role tree only are in the range
    # monster level of the quest relative to the character level (heroic: a quest up to 4 levels below, epic and legendary up to 6)
    "quest_level_offset": 0,        # D: wiki RD:223 gives the lock, not what players choose
    # hirelings of the solo player
    "hirelings": "none",            # D: players say "NO hireling" and "healbot" without regularity (spec 4.6)
    # damage per hit of an ordinary quest monster, Elite, before mitigation, at ``dmg_quest_level`` (leveling content, not a raid):
    # epic Elite Catacombs ghouls, 800-1000 per hit before mitigation at levels 22-25, midpoint (src#maint-leveling-qol-web:122, C, unverified)
    "dmg_quest_hit": 900.0, "dmg_quest_level": 24,
}
PARAM_LEVELS: dict = {
    "rp_none": "E", "rp_some": "D", "rp_max": "E", "rp_min_level": "E", "purchase_grim_first": "D", "quest_level_offset": "D",
    "hirelings": "D", "dmg_quest_hit": "D", "dmg_quest_level": "D",
}
PARAM_SOURCES: dict = {
    "rp_none": "court-of-strahd-reaper.md 2.4: a new character or a first life has no RXP",
    "rp_some": "no source: 1.6 M RXP = 40 points, the Core 6 threshold (Reaper_*.tree.xml MinSpent 40); a reference point",
    "rp_max": "data/ddobuilder/Output/DataFiles/EnhancementTrees/Reaper_*.tree.xml: Grim Barricade 54 (its first-tier Constitution costs 1 since Builder 2.0.0.88), Dread Adversary 51, Dire Thaumaturge 41",
    "rp_min_level": "Reaper_*.tree.xml Core 1 requirement Level 4; src#wiki-Reaper_enhancements",
    "purchase_grim_first": "src#maint-complements-court-of-strahd-reaper 2.7 (Grim Barricade to the Core 4, 20 points spent)",
    "quest_level_offset": "src#wiki-Reaper_difficulty (the level lock: 4 heroic, 6 epic) bounds it; the choice is the player's",
    "hirelings": "src#wiki-Hireling: permitted in Reaper quests; no regularity in the claims (forum 11880, 15263, 13951)",
    "dmg_quest_hit": "src#maint-app-ancre-degats-monstres: one level-matched point (Catacombs ghouls, C, third-hand); range = R10 quest anecdotes "
                     "scaled to level 24 (low) and the former raid-derived value (high)",
    "dmg_quest_level": "src#maint-leveling-qol-web:122 gives the levels of the PLAYERS who died (22 and 25), not the monster level: 24 is an assumption (D); the curve then follows monsters.PARAMS dmg_exp",
}
#: every D constant has a range (rule 1.3.1); ``rp_some`` and ``purchase_grim_first`` are points, ``quest_level_offset`` levels
PARAM_RANGES: dict = {
    "rp_some": (20, 80), "purchase_grim_first": (0, 40), "quest_level_offset": (-6, 0), "hirelings": ("none", "vendor1"),
    # low: R10 quest hit 2 600 (forum 13951 post 214261; PRR and level NOT given there) read with PRR 150 and level 32 taken from another poster (post 167406, D)
    #      = 6 500 before PRR, / 11.1, scaled to level 24 by (24/32)^2 = 329; a low reading under those two assumptions, not a minimum (no PRR: 132);
    # high: the former raid-derived value at level 24, 36 000 / 11.1 x (24/34)^2 = 1 616 (the only other anchor, a raid mob, C)
    "dmg_quest_hit": (330.0, 1616.0),
    # the two player levels of the same observation (web.md:122); the monster level is not given; the interval of the reach does NOT sweep it
    "dmg_quest_level": (22, 25),
}
#: heroic and epic level locks (E, RD:223); informational, the offset range above is the larger of the two
LEVEL_LOCK = {"heroic": 4, "epic": 6}
LEVEL_HEROIC_MAX = 20             # E: heroic levels 1-20
PROFILES = ("none", "some", "max")
#: reach thresholds are those of leveling_score (3.8); their ranges are leveling_score.PARAM_RANGES["reach_min_s" / "reach_min_k"]
REACH_RULE = ("highest skull s such that S_final >= reach_min_s and K1, K3 scores >= reach_min_k at every evaluated level of the band, "
              "given that the Elite reference of the same anchor passes (else \"not even Elite\"); interval over the range of dmg_quest_hit ONLY: a sensitivity "
              "to that one D constant, not an uncertainty (the reach thresholds, the par curves, dmg_exp, dmg_quest_level and the points profile are not swept)")
#: flags carried by every Reaper-leveling result
FLAGS = ("reaper_uncalibrated", "reapers_unmodelled", "champions_unmodelled", "lost_souls_unmodelled", "hirelings_unmodelled",
         "dungeon_scaling_unknown", "monster_dmg_anchor_quest_D")
#: the XP of the Reaper is the XP of the Elite (RD:248): no multiplier grows with the skull (E)
XP_MULT_ELITE_KEY = "elite"
#: rest shrines of Reaper are single use like Elite (DIF:184); the interval used by ``leveling_early`` for Elite
REST_S_KEY = "elite"


def _version() -> str:
    blob = json.dumps({"p": PARAMS, "r": PARAM_RANGES}, sort_keys=True, default=str)
    return "rl1-" + hashlib.sha256(blob.encode()).hexdigest()[:12]


RL_VERSION = _version()


class NonNoteError(ValueError):
    """Raised for a group context: group Reaper leveling stays "non noté" (no source, no model)."""


# --------------------------------------------------------------------------- skull and context
def is_reaper_difficulty(difficulty) -> bool:
    d = str(difficulty or "").strip().upper()
    return d in REAPER_DIFFICULTIES


def skull_of(difficulty) -> int:
    """1..10 from ``"R3"`` (case-insensitive); ``ValueError`` with a Fix line otherwise."""
    if not is_reaper_difficulty(difficulty):
        raise ValueError(f"not a Reaper difficulty: {difficulty!r}. Fix: use one of {', '.join(REAPER_DIFFICULTIES)}.")
    return int(str(difficulty).strip()[1:])


def check_context(context: str = "solo") -> str:
    """Only ``solo`` is rated. ``group`` raises :class:`NonNoteError` ("non noté")."""
    if context == "solo":
        return context
    if context == "group":
        raise NonNoteError("Reaper leveling in a group is non noté: no source and no model for group leveling (spec section 1, 7.2). "
                           "Fix: use context 'solo' (CLI: --context solo), or keep the group result as 'non noté'.")
    raise ValueError(f"unknown context {context!r}. Fix: use one of {list(CONTEXTS)} (only 'solo' is rated).")


def check_profile(profile) -> str:
    if profile not in PROFILES:
        raise ValueError(f"unknown Reaper points profile {profile!r}. Fix: use one of {list(PROFILES)}.")
    return profile


def profile_points(profile: str, params: dict | None = None) -> int:
    p = {**PARAMS, **(params or {})}
    return int(p[f"rp_{check_profile(profile)}"])


def xp_mult(difficulty: str, xp_table: dict) -> float:
    """XP bonus of a Reaper difficulty: the one of the Elite (E, RD:248); ``xp_table`` is ``leveling_score.XP_MULT``."""
    return float(xp_table[XP_MULT_ELITE_KEY])


def rest_s(rest_table: dict) -> float:
    """Rest interval of Reaper in seconds: the Elite entry of ``leveling_early.REST_S``; single-use shrines have no entry, so ``inf`` (no recurring rest)."""
    return float(rest_table.get(REST_S_KEY, float("inf")))


# --------------------------------------------------------------------------- points budget by character level
_PLACABLE: dict = {}


def reaper_trees(data=None) -> dict:
    """``{name: tree}`` of the three Reaper trees of the enhancement cache."""
    if data is None:
        from . import cache
        data = cache.load()
    return {n: t for n, t in data.trees.items() if t.get("kind") == "reaper"}


def placable(tree: dict, level: int) -> int:
    """Points that can be put in ``tree`` at character ``level``: the cost of every enhancement whose level requirement is reached (E, XML).

    An upper bound: the points-spent prerequisites of the tiers come on top (the purchase simulation respects them)."""
    from . import stats
    items = tree.get("items")
    key = (tree["name"], int(level), id(items))
    if key not in _PLACABLE or _PLACABLE[key][1] is not items:
        total = 0
        for it in tree.get("items") or ():
            if stats.item_min_level(it) > int(level):
                continue
            costs = it.get("costs") or [1]
            ranks = int(it.get("ranks") or 1)
            total += sum(costs[min(i, len(costs) - 1)] for i in range(ranks))
        _PLACABLE[key] = (total, items)  # keeps the items list alive so its id is not reused
    return _PLACABLE[key][0]


def placable_total(level: int, data=None) -> int:
    return sum(placable(t, level) for t in reaper_trees(data).values())


def useful_budget(profile: str, level: int, *, params: dict | None = None, data=None) -> int:
    """Points of the profile that can be used at ``level``: ``min(profile points, placable(level))``; 0 below ``rp_min_level``."""
    p = {**PARAMS, **(params or {})}
    pts = profile_points(profile, p)
    if int(level) < int(p["rp_min_level"]):
        return 0
    return min(pts, placable_total(level, data))


#: trees of the roles: the casters and the healer put their points in Dire Thaumaturge, the others in Dread Adversary [D]
CASTER_ROLES = ("caster", "healer")


def allocate(profile: str, level: int, role: str | None = None, *, params: dict | None = None, data=None) -> dict:
    """``{tree: points}`` for ``scenario["reaper_points"]``.

    Policy (D): Grim Barricade up to ``purchase_grim_first`` points, then the tree of the role (Dread Adversary, Dire Thaumaturge for casters),
    then what is left to Grim, then to the other tree; each tree capped by ``placable(tree, level)``. Empty for ``none``."""
    p = {**PARAMS, **(params or {})}
    budget = useful_budget(profile, level, params=p, data=data)
    if budget <= 0:
        return {}
    trees = reaper_trees(data)
    grim, dread, dire = "Grim Barricade", "Dread Adversary", "Dire Thaumaturge"
    mine = dire if role in CASTER_ROLES else dread
    other = dread if mine == dire else dire
    cap = {n: placable(t, level) for n, t in trees.items()}
    out = {grim: 0, mine: 0, other: 0}
    left = budget
    for name, want in ((grim, int(p["purchase_grim_first"])), (mine, left), (grim, left), (other, left)):
        take = max(0, min(left, want, cap.get(name, 0) - out[name]))
        out[name] += take
        left -= take
    return {k: v for k, v in out.items() if v > 0}


# --------------------------------------------------------------------------- scenario and monster
def effective_offset(level: int, offset: int = 0) -> int:
    """The offset the game allows: a heroic quest (level <= 20) cannot be entered more than 4 levels under the character (E, RD:223); the
    epic and legendary lock is 6. ``offset`` below the lock is raised to it (``tag`` flags it)."""
    off = int(offset)
    if int(level) + off <= LEVEL_HEROIC_MAX:
        off = max(off, -LEVEL_LOCK["heroic"])
    return off


def monster_level(level: int, offset: int = 0) -> int:
    """Quest level of the monster: ``level + effective offset`` clamped to 1..40 (``offset`` in -6..0, D; raised to the level lock, E)."""
    off = int(offset)
    if off > 0 or off < PARAM_RANGES["quest_level_offset"][0]:
        raise ValueError(f"quest_level_offset {off} outside {PARAM_RANGES['quest_level_offset']}. Fix: pass an offset between -6 and 0.")
    return max(1, min(40, int(level) + effective_offset(level, off)))


def _monsters_reaper() -> tuple:
    """``(monsters, reaper)``: the one late import of this module for both (engine loop 118 reads the skull check through it without a new import statement)."""
    from . import monsters, reaper
    return monsters, reaper


def _skull_checked(skull, allow_zero: bool) -> int:
    """``reaper.check_skull`` with the ``Fix:`` line of this module: an integral 0..10 (1..10 unless ``allow_zero``), never a float, bool or string."""
    try:
        return _monsters_reaper()[1].check_skull(skull, allow_zero=allow_zero)
    except ValueError as exc:
        raise ValueError(f"{exc}. Fix: pass a Reaper skull 1..10{', or 0 for no Reaper' if allow_zero else ''}.") from None


def scenario_overrides(level: int, skull: int, profile: str = "none", role: str | None = None, *, offset: int = 0,
                       params: dict | None = None, data=None) -> dict:
    """The keys that ``leveling_criteria.scenario_leveling`` adds to ``P_leveling`` for a skull ``skull`` > 0.

    ``skull`` (both sides read it), ``stances`` {"Reaper"}, ``reaper_points`` (budget useful at ``level`` by tree) with
    ``reaper_points_level`` (the purchase skips the enhancements above the level), ``reaper_caster`` (the role takes MRR, not PRR, on Bulwark / Shroud), ``difficulty`` R<skull> (the target of the damage engine
    is the R-n monster, which is the Elite monster: HP and AC unchanged) and, when ``offset`` != 0, ``monster_level``."""
    s = _skull_checked(skull, False)
    check_profile(profile)
    over = {"skull": s, "stances": {"Reaper"}, "reaper_points": allocate(profile, level, role, params=params, data=data),
            "reaper_points_level": int(level), "difficulty": f"R{s}", "p_hit_mode": "ac",
            "reaper_caster": role in CASTER_ROLES}
    if int(offset) != 0:
        over["monster_level"] = monster_level(level, offset)
    return over


QUEST_ANCHOR_FLAG = "dmg_anchor_quest_D"


def quest_params(hit: float | None = None) -> dict:
    """``monsters.monster_at`` parameters that make the Elite hit of an ordinary quest monster equal ``hit`` at ``dmg_quest_level``.

    The monsters module anchors the hit on an R10 point: Elite hit = ``dmg_anchor`` / ``dmg_taken(dmg_anchor_skull)`` x (L / anchor level)^``dmg_exp``.
    So ``dmg_anchor`` = ``hit`` x ``dmg_taken(10)`` at anchor level ``dmg_quest_level``. ``monsters.PARAMS`` itself is untouched: every
    non-Reaper monster row stays bit-identical (the raid anchor is still the one of Normal / Hard / Elite leveling, owner decision in
    src#maint-app-ancre-degats-monstres)."""
    monsters, reaper = _monsters_reaper()
    h = float(PARAMS["dmg_quest_hit"] if hit is None else hit)
    if not h > 0:
        raise ValueError(f"dmg_hit must be positive: {hit!r}. Fix: pass a hit between {PARAM_RANGES['dmg_quest_hit'][0]:g} and {PARAM_RANGES['dmg_quest_hit'][1]:g}.")
    return {"dmg_anchor": h * reaper.dmg_taken(int(monsters.PARAMS["dmg_anchor_skull"])), "dmg_anchor_level": int(PARAMS["dmg_quest_level"])}


def anchor_hits() -> tuple:
    """The three Elite hits of the reach interval, from the highest damage (lowest reach) to the lowest: ``(range high, default, range low)``."""
    lo, hi = PARAM_RANGES["dmg_quest_hit"]
    return (float(hi), float(PARAMS["dmg_quest_hit"]), float(lo))


def anchor_info() -> dict:
    lo, hi = PARAM_RANGES["dmg_quest_hit"]
    return {"hit": float(PARAMS["dmg_quest_hit"]), "level": int(PARAMS["dmg_quest_level"]), "hit_range": [float(lo), float(hi)], "evidence": "D",
            "basis": "ordinary quest monster, Elite, before mitigation (not a raid)"}


def _quest_row(row: dict, quest: bool, hit: float | None = None) -> dict:
    out = dict(row, evidence=dict(row["evidence"]), flags=list(row["flags"]))
    if quest:
        out["flags"] = sorted(set(out["flags"]) | {QUEST_ANCHOR_FLAG})
        out["source"] = (f"reaper_leveling quest anchor ({QUEST_ANCHOR_FLAG}): Elite hit {float(PARAMS['dmg_quest_hit'] if hit is None else hit):g} at level {PARAMS['dmg_quest_level']} "
                         "(D, from one third-hand point C) x dmg_exp (D); every other field as monsters.monster_at")
    return out


def monster(level: int, skull: int, offset: int = 0, *, dmg_anchor: float | None = None, dmg_hit: float | None = None) -> dict:
    """The R-n monster row of ``level`` (``skull`` 0 = Elite), through ``monsters.monster_at`` with the quest damage anchor.

    ``dmg_hit`` overrides the Elite quest hit at ``dmg_quest_level`` (default ``PARAMS["dmg_quest_hit"]``); ``dmg_anchor`` overrides the former R10 raid anchor
    at level 34 instead (kept for the comparison with the raid number). The row of skull n is the Elite row times ``reaper.dmg_taken(n)``, whatever the anchor
    (wiki, E), so a skull is never easier than the Elite at the same level and anchor."""
    from . import monsters
    lvl = monster_level(level, offset)
    skull = monsters.reaper.check_skull(skull)
    diff = f"R{skull}" if skull else "elite"
    if dmg_anchor is not None:
        return _quest_row(monsters.monster_at(lvl, diff, params={"dmg_anchor": float(dmg_anchor)}), False)
    return _quest_row(monsters.monster_at(lvl, diff, params=quest_params(dmg_hit)), True, dmg_hit)


# --------------------------------------------------------------------------- evaluator
def evaluate_level(build, level: int, *, difficulty: str, role: str | None = None, gear: str = "cannith", life: str = "first", order=None,
                   scenario: dict | None = None, engine: str | None = None, reaper_points: str = "none", quest_level_offset: int = 0,
                   context: str = "solo", dmg_anchor: float | None = None, dmg_hit: float | None = None, snapshot=None, params: dict | None = None):
    """``leveling_criteria.evaluate_level`` at Reaper skull ``difficulty`` (``"R1"``..``"R10"``): same signature plus the Reaper arguments.

    ``scenario`` holds overrides applied on top of the Reaper leveling scenario. The monster is the quest-anchored row of :func:`monster`
    (``dmg_hit`` moves the anchor inside its range). The result carries the flags of :data:`FLAGS`, and every criterion is capped at evidence D."""
    from . import leveling_criteria as lc
    check_context(context)
    s = skull_of(difficulty)
    eng = engine or lc.engine_of_build(build)
    from . import leveling_score as ls
    rl = role or ls.default_role(eng)
    sc = lc.scenario_leveling(level, eng, skull=s, reaper_points=reaper_points, role=rl, quest_level_offset=quest_level_offset, params=params)
    if scenario:
        sc = dict(sc, **scenario)
    m = monster(level, s, quest_level_offset, dmg_anchor=dmg_anchor, dmg_hit=dmg_hit)
    out = lc.evaluate_level(build, level, difficulty=f"R{s}", role=role, gear=gear, life=life, order=order, snapshot=snapshot, scenario=sc,
                            engine=eng, monster=m)
    return tag(out, s, reaper_points, quest_level_offset, level, rl, params=params)


def evaluate_elite(build, level: int, *, role: str | None = None, gear: str = "cannith", life: str = "first", order=None,
                   scenario: dict | None = None, engine: str | None = None, quest_level_offset: int = 0, context: str = "solo",
                   dmg_anchor: float | None = None, dmg_hit: float | None = None, snapshot=None, params: dict | None = None):
    """The Elite reference of the Reaper path: the same character without Reaper (skull 0, no Reaper stance, no points) against the Elite row of
    the SAME quest anchor, so that R1 is the Elite with the damage taken x 1.2 and the player damage x ``dmg_dealt(1)``: R1 is never easier.

    K3 takes its EHP at skull 0 here, like every non-Reaper result since the calage K3 (src#maint-app-calage-k3; it used to need the scenario key
    ``ehp_skull_exact`` because the non-Reaper path read the skull-10 raid EHP). The result is tagged like a Reaper result (flags, evidence D) with skull 0."""
    from . import leveling_criteria as lc
    check_context(context)
    eng = engine or lc.engine_of_build(build)
    from . import leveling_score as ls
    rl = role or ls.default_role(eng)
    sc = dict(lc.scenario_leveling(level, eng), p_hit_mode="ac")
    if int(quest_level_offset) != 0:
        sc["monster_level"] = monster_level(level, quest_level_offset)
    if scenario:
        sc = dict(sc, **scenario)
    m = monster(level, 0, quest_level_offset, dmg_anchor=dmg_anchor, dmg_hit=dmg_hit)
    out = lc.evaluate_level(build, level, difficulty="elite", role=role, gear=gear, life=life, order=order, snapshot=snapshot, scenario=sc,
                            engine=eng, monster=m)
    return tag(out, 0, "none", quest_level_offset, level, rl)


def tag(lc_out, skull: int, profile: str, offset: int, level: int, role: str | None = None, *, params: dict | None = None):
    """Mark a LevelCriteria as a Reaper-leveling result: flags, evidence D, ``extras["reaper_leveling"]``."""
    lc_out.flags = sorted(set(lc_out.flags) | set(FLAGS) | ({"quest_level_offset_raised_to_lock"} if effective_offset(level, offset) != int(offset) else set()))
    for r in lc_out.results.values():
        if r is not None:
            r.evidence = "D"
    lc_out.extras["reaper_leveling"] = {"schema": SCHEMA, "skull": _skull_checked(skull, True), "context": "solo", "points_profile": profile,
                                        "points_budget": useful_budget(profile, level, params=params), "quest_level_offset": int(offset), "hirelings": "none",
                                        "non_calibre": True, "evidence": "D", "version": RL_VERSION}
    return lc_out


def make_evaluator(*, reaper_points: str = "none", quest_level_offset: int = 0, context: str = "solo", dmg_anchor: float | None = None,
                   dmg_hit: float | None = None, params: dict | None = None) -> Callable:
    """Evaluator for ``leveling_score._score_levels(..., evaluator=...)`` with the Reaper arguments (and the PARAMS override) bound."""
    check_context(context)
    check_profile(reaper_points)

    def ev(build, level, **kw):
        return evaluate_level(build, level, reaper_points=reaper_points, quest_level_offset=quest_level_offset, context=context,
                              dmg_anchor=dmg_anchor, dmg_hit=dmg_hit, params=params, **kw)
    return ev


def make_elite_evaluator(*, quest_level_offset: int = 0, context: str = "solo", dmg_anchor: float | None = None, dmg_hit: float | None = None, params: dict | None = None) -> Callable:
    """Evaluator of the Elite reference (:func:`evaluate_elite`); it ignores the ``difficulty`` keyword the score loop passes."""
    check_context(context)

    def ev(build, level, **kw):
        kw.pop("difficulty", None)
        return evaluate_elite(build, level, quest_level_offset=quest_level_offset, context=context, dmg_anchor=dmg_anchor, dmg_hit=dmg_hit, params=params, **kw)
    return ev


# --------------------------------------------------------------------------- reach
#: reach value when the character fails the Elite reference already: no skull can be held, "not even Elite" (R1 is never easier than the Elite)
BELOW_ELITE = -1


def level_reach(passes: Callable[[int], bool], *, elite_passes: Callable[[], bool] | None = None, lo: int = 0) -> int:
    """Highest skull 1..10 for which ``passes(skull)`` holds, by bisection (pass is monotone decreasing in the skull).

    ``elite_passes`` (optional) is the Elite reference (the character without Reaper stance or points): when it fails AND R1 fails too the result is
    :data:`BELOW_ELITE` (-1), so that 0 always means "the Elite holds but R1 does not". R1 can pass where the plain Elite fails only through Reaper
    points (a profile ``some`` or ``max``); then the search goes on. Without ``elite_passes`` the Elite is assumed to hold (the former rule).
    ``lo`` is a skull already known to pass (0 = none). About 4 evaluations.
    The monotony it relies on is tested on real builds (tests/engine/test_reaper_leveling.py)."""
    if elite_passes is not None and lo <= 0 and not elite_passes() and not passes(1):
        return BELOW_ELITE
    lo, hi = max(0, int(lo)), 11              # lo passes (no Reaper, or a known skull), hi fails
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if passes(mid):
            lo = mid
        else:
            hi = mid
    return lo


def level_reach_interval(passes: Callable[[int, Any], bool], elite_passes: Callable[[Any], bool], anchors) -> tuple:
    """``(reach_lo, reach, reach_hi)`` of one level over the anchors ``(high damage, default, low damage)`` (see :func:`anchor_hits`).

    ``passes(skull, anchor)`` and ``elite_passes(anchor)`` are monotone in the anchor (less damage taken never lowers K3, K5 or S; K1 does not read it),
    so each search starts from the reach of the previous anchor and the three values come out ordered. The points profile is NOT a dimension of the
    interval (it stays a separate parameter)."""
    out, floor = [], BELOW_ELITE
    for a in anchors:
        if floor >= 0:
            r = level_reach(lambda sk, a=a: passes(sk, a), lo=floor)
        else:
            r = level_reach(lambda sk, a=a: passes(sk, a), elite_passes=lambda a=a: elite_passes(a))
        floor = max(floor, r)
        out.append(floor)
    return tuple(out)


def reach_label(v: int) -> str:
    """``R3``, ``none (not even R1)`` or ``below Elite (not even Elite)``: English, it reaches the report (schema 1.3)."""
    v = int(v)
    return f"R{v}" if v > 0 else ("none (not even R1)" if v == 0 else "below Elite (not even Elite)")


def reach_interval_label(lo: int, hi: int) -> str:
    """``R2 to R4`` (``R3`` when equal); a bound at 0 reads ``none``, a bound below the Elite ``below Elite``."""
    lo, hi = int(lo), int(hi)
    short = lambda v: f"R{v}" if v > 0 else ("none" if v == 0 else "below Elite")
    if lo == hi:
        return reach_label(lo)
    return f"{short(lo)} to {short(hi)}"


def reach_by_band(levels: dict, bands, *, levels_lo: dict | None = None, levels_hi: dict | None = None) -> dict:
    """``{"lo-hi": {"reach": s, "reach_lo", "reach_hi", "limiting_level": L, "levels": {L: s}}}`` from ``{level: skull reached}``: the weakest evaluated
    level decides, for each end of the interval. ``levels_lo`` / ``levels_hi`` default to ``levels`` (a degenerate interval)."""
    out: dict = {}
    lv_lo = levels if levels_lo is None else levels_lo
    lv_hi = levels if levels_hi is None else levels_hi
    for lo, hi in bands:
        inside = {L: v for L, v in levels.items() if lo <= L <= hi}
        if not inside:
            continue
        lim = min(inside, key=lambda L: (inside[L], L))
        out[f"{lo}-{hi}"] = {"reach": inside[lim], "reach_lo": min(lv_lo[L] for L in inside), "reach_hi": min(lv_hi[L] for L in inside),
                             "limiting_level": lim, "levels": {int(L): int(v) for L, v in sorted(inside.items())},
                             "levels_lo": {int(L): int(lv_lo[L]) for L in sorted(inside)}, "levels_hi": {int(L): int(lv_hi[L]) for L in sorted(inside)}}
    return out


def report_block(skull: int, profile: str, offset: int, levels: dict, bands, evaluated, *, levels_lo: dict | None = None,
                 levels_hi: dict | None = None, params: dict | None = None) -> dict:
    """The ``reaper_leveling`` block of a LevelingReport (``to_dict``): no verdict, no letter above D. ``levels`` is the reach at the default
    anchor, ``levels_lo`` / ``levels_hi`` the reach at the high / low damage end of ``PARAM_RANGES["dmg_quest_hit"]``."""
    lv_lo = levels if levels_lo is None else levels_lo
    lv_hi = levels if levels_hi is None else levels_hi
    blk = {"schema": SCHEMA, "version": RL_VERSION, "context": "solo", "group": "non noté", "skull": _skull_checked(skull, True), "points_profile": profile,
           "points_budget_by_level": {int(L): useful_budget(profile, L, params=params) for L in evaluated}, "quest_level_offset": int(offset),
           "hirelings": "none", "non_calibre": True, "evidence": "D", "verdict": None, "flags": list(FLAGS),
           "reach_rule": REACH_RULE, "dmg_anchor": anchor_info(),
           "reach_by_band": reach_by_band(levels, bands, levels_lo=lv_lo, levels_hi=lv_hi) if levels else {},
           "reach_by_level": {int(L): int(v) for L, v in sorted(levels.items())},
           "reach_lo_by_level": {int(L): int(v) for L, v in sorted(lv_lo.items())},
           "reach_hi_by_level": {int(L): int(v) for L, v in sorted(lv_hi.items())}}
    return blk
