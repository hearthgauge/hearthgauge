"""Normalised evaluation conditions: scenarios P0, P_reaper, P_boss (src#maint-synthese 5.1) and, new, P_dummy, P_burst,
P_sustained, which mirror how parses are posted (src#maint-dps-ground-truth).

A scenario is a dict; ``get(name, **overrides)`` returns a deep copy with the overrides applied. Contract 6 keys:
{"name", "stances", "buffs", "skull", "content", "target", "fight_s", "builder_fidelity", "notes"}. Keys added (the
contract allows it): ``level``, ``boat``, ``rotation``, ``target_levels``, and the parse-conditions keys of this file:

* ``target`` also carries ``enemy_types`` (list of lower-case types, read by procs.condition_met: "undead", "giant"...) and
  ``boss`` (bool, makes "vs Bosses" procs fire) and, when sourced, ``fortification_range`` [low, high].
* ``boosts``: dict of booleans for the short-lived boosts a parse usually contains (see ``BOOSTS``). damage/ ignores
  them; actives.py reads them (since wave 5) together with ``actives_policy`` and ``window_s``: a flag set to False removes the
  matching owned actives (Action Boost, Vistani Haste Boost, Epic Moment) from the rotation, a flag set to True keeps them priced
  from the build's own game text, and a timed buff only counts for the part of its length inside the window. A scenario with no
  ``boosts`` key (P0, P_reaper, P_boss) keeps every owned active, as before. ``wellspring`` (casters) is priced from the Epic.class.xml text by ``spells/`` (``PARAMS wellspring_*``) and, on the legacy caster paths, by ``damage._apply_wellspring``.
* ``actives_policy``: "sustained_single_target" or "burst" (the policies of actives.rotation_for); ``window_s``: seconds counted.
* ``party`` / ``debuffs``: the optional flags that were switched on (default off), already expanded into ``buffs`` and the
  target; kept for reporting.

Target profiles live in data/targets/*.json (one file per target, every value with a source and an evidence level).
Backward compatibility: ``PROFILES`` still holds exactly P0, P_reaper and P_boss (tests assert it); the new scenarios are in
``EXTRA_PROFILES``; ``get`` and ``names`` know both.

Round 7 (WP2, design 2.1 S1 / S9, 2.5 and 5.2 / 5.3):

* typed scenario keys (``KEY_TYPES``): ``validate`` checks the type and range of every documented key and rejects a key that is a
  near-miss of a documented one (``n_target``, ``fortification_rng``) with a ``Fix:`` line; ``validate(sc, strict=True)`` rejects every
  unknown key (the default stays lenient because ``data/validation`` conditions carry private keys such as ``parser``);
* profiles ``P_parse`` (posted-parse conditions: Reaper trees by role, per-stance epic past-life list, offensive toggles,
  ``builder_fidelity`` False), ``P_endgame`` (P_parse on the Legendary raid boss), ``P_parity`` (the Builder quirks, ``builder_fidelity``
  True) and the extended ``P_leveling`` (no Reaper-era state, ``builder_fidelity`` False, monster of the call level);
* ``normalize_target`` (the one target form, 5.3.2) and ``ref_hit``; ``load_target`` adds the normalised form under ``"v2"``;
* ``ddoengine.monsters`` supplies the monster of a level and difficulty (``get(name, monster_level=L, difficulty=d)``).

As-played round (2026-12-06, owner decisions Q2-Q6):

* ``P_played``: the HEADLINE comparison column. P_dummy's target and window plus what the build owns and a player switches on: offensive
  toggles ``auto`` (exclusivity groups of stances.json, the ``P_parse`` logic), the Martial Sphere Doublestrike stance, owned Action Boost /
  Vistani Haste Boost, the tank's own Defensive Combat Stance (``defensive_stance``), Archer's Focus at its owned stack cap
  (``archers_focus_stacks``) and a static target. ``P_dummy`` stays the clean-room SECONDARY column and its output is unchanged.
* new scenario keys (all defaulted so an existing scenario keeps its output): ``static_target`` (bool: zones and ground effects tick their
  full duration on a target that does not move; consumed by ``spells/``), ``defensive_stance`` (False | True | "auto"), ``archers_focus_stacks``
  (None | "auto" | 0..25), ``battle_guard_stacks`` (None | 0..5), ``helpless_whatif`` (None | fraction: a what-if column, never a default).
  The target-count axis is the existing ``n_targets`` (scenario) / ``--targets`` (simparse); no second name was added.
* new target keys (``TARGET_V2_KEYS``): ``immunities`` (list of lower-case damage types / effects the target is immune to) and
  ``resistances`` ({damage type: percent, negative = vulnerable}); both default empty and change nothing until a consumer reads them.
"""
from __future__ import annotations

import copy
import difflib
import json
import math
import warnings
from pathlib import Path

CONTENTS = ("quests", "raids")
ACTIVES_POLICIES = ("sustained_single_target", "burst")
TARGETS_DIR = Path(__file__).resolve().parent.parent / "data" / "targets"

# Neutral fictitious target (P0, P_reaper): no DR, no PRR/MRR, no Fortification (synthese 5.1).
_NEUTRAL_TARGET = {"dr_frac": 0.0, "prr": 0.0, "mrr": 0.0, "fortification": 0.0, "ac": None, "hp": None,
                   "cr": None, "vuln": 0.0, "helpless_frac": 0.0, "enemy_types": [], "boss": False}

# "Legendary Elite" target of P_boss, kept as it was (same numbers) so P_boss stays comparable. Its fortification 175 is
# level D with a FLAGGED AMBIGUITY: it is the number one player needed on a recent boss (forum thread 31059, 10/2026), but in that
# thread (post 126) the author writes "armor piercing", "AP" and "Grazing Hits" (the to-hit side) and only a later reply (post 452480)
# says "Fort Bypass"; the two terms are used interchangeably, so 175 may not be a fortification value. The sourced RANGE is 100-185,
# see data/targets/legendary_raid_boss.json. It is the largest single swing of the model (about x1.76 on a melee build): validate.fort_sweep
# prints the bronze scoreboard at fortification 0, 100 and 175 (and both sneak rules) side by side; no value is preferred. `boss` is new: it lets "vs Bosses" procs fire (asked by procs.py).
_BOSS_TARGET = {"dr_frac": 0.0, "prr": 0.0, "mrr": 0.0, "fortification": 175.0, "ac": None, "hp": None,
                "cr": 36, "vuln": 0.0, "helpless_frac": 0.0, "enemy_types": [], "boss": True,
                "fortification_range": [100.0, 185.0]}
_BOSS_TARGET_LEVELS = {"dr_frac": "D", "prr": "D", "mrr": "D", "fortification": "D", "ac": "D", "hp": "D",
                       "cr": "D", "vuln": "D", "helpless_frac": "D", "enemy_types": "D", "boss": "M"}

# --------------------------------------------------------------------------- boosts, party buffs, target debuffs
#: Short-lived boosts a posted parse typically contains. Read by actives.rotation_for (``actives.boost_flag`` maps an owned active to its
#: flag); the effect of a boost is the build's own active text (E), never a number stored here. ``priced`` False = left OFF on purpose.
#: Sources: src#maint-notes-actives (cooldowns), src#maint-dps-ground-truth 2 (paired deltas: Dreadnought Epic Moment +44 %, Wellspring +21 %).
BOOSTS = {
    "action_boost": {"cooldown_s": 30.0, "level": "E", "source": "actives.py params (Kensei/Vanguard texts): Action Boosts share a 30 s cooldown",
                     "doc": "an Action Boost (Haste, Rage...) kept up on its cooldown"},
    "vistani_haste_boost": {"cooldown_s": 30.0, "duration_s": 20.0, "level": "E",
                            "source": "data/actives/parsed_actives.json (Vistani: Haste Boost +30 % alacrity 20 s); src#maint-notes-actives",
                            "doc": "Vistani Haste Boost"},
    "epic_moment": {"cooldown_s": 300.0, "level": "E", "source": "actives.py params (Fury of the Wild text: 300 s); paired parse +44 %, thread 23069 (gt-community-author-35-barb-em), level B",
                    "doc": "one Epic Moment used in the window; most posted 13-30 s kills contain one"},
    "wellspring": {"level": "E", "source": "Epic.class.xml (Wellspring of Power): +150 Universal Spell Power, +20 % Spell Critical Damage, 30 s / 180 s; paired parse +21 % "
                                           "(src#maint-dps-ground-truth 2, entry 22) is the cross-check, not the source",
                   "priced": True,
                   "doc": "caster burst boost (Wellspring of Power), priced by spells.py (spells.PARAMS wellspring_*) and damage._apply_wellspring (legacy paths)"},
}

#: Optional party buffs: flag -> names in SelfAndPartyBuffs.xml (data/ddobuilder/Output/DataFiles). Effects are the XML's own
#: [E]. Which of them are present in a given posted parse is NOT known (no author lists the party): default off, level D.
PARTY_BUFFS = {
    "heroism": ["Greater Heroism"],            # +4 morale to attack (saves, skills)
    "good_hope": ["Good Hope"],                # +2 morale to attack and weapon damage
    "haste_spell": ["Haste"],                  # +15 % alacrity, +1 attack
    "bard_courage": ["Bard: Inspire Courage"],  # +1 hit/damage, +3 universal spell power
    "bard_chant_power": ["Bard: Chant of Power"],  # +2/4/6 % music melee/ranged damage and spell crit
    "bard_reckless_chant": ["Bard: Reckless Chant"],  # +6 doublestrike/doubleshot, +9 USP
    "bard_excellence": ["Bard: Inspire Excellence"],  # +2 all ability scores
}

#: Optional target debuffs: flag -> effect on the target. Fortification reduction is applied by ``get`` (never below 0).
#: Levels: wiki Vulnerability is E; the fortification numbers are player statements (C), not game data.
DEBUFFS = {
    "vulnerability": {"vuln": 0.20, "level": "M", "source": "src#wiki-Vulnerability: +1 % per stack, 3 s, up to 20 stacks (assumes full stacks)"},
    "improved_sunder": {"fort": 75.0, "level": "C", "source": "forum thread 11880 post 134988 and thread 28849 post 409285 ('-75% fortification', 'Fort-75 Sunder')"},
    "mark_of_the_hunted": {"fort": 25.0, "level": "C", "source": "forum thread 31059 post 452480 (community-author-14: both Marks debuff 25 %)"},
    "mark_target": {"fort": 25.0, "level": "C", "source": "forum thread 31059 post 452480 (Mark Target, '4th core HW')"},
}

PROFILES = {
    # P0: used to compare with declared stats; Reaper off, nothing active.
    "P0": {"name": "P0", "stances": set(), "buffs": [], "skull": 0, "content": "quests",
           "target": dict(_NEUTRAL_TARGET), "fight_s": 30, "builder_fidelity": True,
           "level": 36, "boat": True, "rotation": None,
           "notes": "Level 36, permanent and airship buffs, no active ability or drink, Action Boost off, build's default "
                    "stance, standing, Reaper off. Airship buffs are not in SelfAndPartyBuffs.xml: the boat flag tells stats.py."},
    # P_reaper: P0 + Reaper stance, fixed skull (survival).
    "P_reaper": {"name": "P_reaper", "stances": {"Reaper"}, "buffs": [], "skull": 6, "content": "quests",
                 "target": dict(_NEUTRAL_TARGET), "fight_s": 30, "builder_fidelity": True,
                 "level": 36, "boat": True, "rotation": None,
                 "notes": "P0 + Reaper stance; skull 6 by default (override: get('P_reaper', skull=8))."},
    # P_boss: P0 + parametrised Legendary Elite target + the engine's active-ability rotation (DPS index).
    "P_boss": {"name": "P_boss", "stances": set(), "buffs": [], "skull": 0, "content": "quests",
               "target": dict(_BOSS_TARGET), "fight_s": 30, "builder_fidelity": True,
               "level": 36, "boat": True, "rotation": "engine-default", "target_levels": dict(_BOSS_TARGET_LEVELS),
               "notes": "P0 + Legendary Elite boss (level D constants; fortification 175 is the central value of a sourced 100-185 "
                        "range (level D, ambiguous source: armor piercing vs fort bypass, see the comment above _BOSS_TARGET), data/targets/legendary_raid_boss.json) + the engine's default active-ability rotation. 30 s window."},
}

# Parse-conditions scenarios. `target` is filled from data/targets/<target_profile>.json by ``get``.
EXTRA_PROFILES = {
    "P_dummy": {"name": "P_dummy", "stances": set(), "buffs": [], "skull": 0, "content": "quests",
                "target": {}, "target_profile": "training_dummy", "fight_s": 60, "window_s": 60,
                "builder_fidelity": True, "level": 36, "boat": True, "rotation": "engine-default",
                "actives_policy": "sustained_single_target",
                "boosts": {"action_boost": False, "vistani_haste_boost": False, "epic_moment": False, "wellspring": False},
                "party": [], "debuffs": [],
                "notes": "60 s on one idealised training-dummy-like target (construct, natural fortification 100 %), no boosts, no "
                         "party buffs, no debuffs, Reaper off. The real dummy has 5000 HP and dies in under a second, so no posted "
                         "parse uses it for sustained DPS; this is the 'clean room' reading of a sheet."},
    "P_burst": {"name": "P_burst", "stances": set(), "buffs": [], "skull": 0, "content": "quests",
                "target": {}, "target_profile": "experiment_y", "fight_s": 25, "window_s": 25,
                "builder_fidelity": True, "level": 36, "boat": True, "rotation": "engine-default",
                "actives_policy": "burst",
                "boosts": {"action_boost": True, "vistani_haste_boost": True, "epic_moment": True, "wellspring": False},
                "party": [], "debuffs": [],
                "notes": "How most posted kills are taken: a purple-named boss (Experiment Y), 13-30 s (src#maint-dps-ground-truth: "
                         "17-23 s kills), every cooldown ready, one Epic Moment, an Action Boost and Vistani Haste Boost, no Reaper. "
                         "Party buffs and debuffs are optional flags (default off): get('P_burst', party=['bard_courage'], "
                         "debuffs=['vulnerability'])."},
    "P_sustained": {"name": "P_sustained", "stances": set(), "buffs": [], "skull": 0, "content": "quests",
                    "target": {}, "target_profile": "legendary_raid_boss", "fight_s": 180, "window_s": 180,
                    "builder_fidelity": True, "level": 36, "boat": True, "rotation": "engine-default",
                    "actives_policy": "sustained_single_target",
                    "boosts": {"action_boost": True, "vistani_haste_boost": True, "epic_moment": False, "wellspring": False},
                    "party": [], "debuffs": [],
                    "notes": "180 s on a generic Legendary Elite boss: cooldowns cycle (Action Boost 30 s, Vistani Haste Boost 30 s), no Epic "
                             "Moment (300 s cooldown), SP-limited casters drop to their regeneration duty. The comparison point for 55-60 s "
                             "attempts (31k for a Dragon Lord-like build in thread 23069) and long raid fights."},
}

# --------------------------------------------------------------------------- round 7 profiles (design 2.1 S1 / S9 and 5.2)
#: Role-dependent hypotheses of a posted parse (design S1; the same table was ``stats.GOLD_WHATIF``): Reaper trees bought with the
#: points a parse author most likely spent [D] and, for casters, the metamagic stances. ``stats.GOLD_WHATIF`` is an alias of this table.
PARSE_WHATIF = {
    "melee": {"reaper_points": {"Grim Barricade": 45, "Dread Adversary": 35}},
    "caster": {"reaper_points": {"Dire Thaumaturge": 80}, "metamagics": True},
    "none": {},
}
#: Epic past-life stances switched on by ``P_parse``: Martial Sphere Doublestrike only (audit-stats-sheet 4: "all" over-corrects
#: Fortification 366 -> 396 against 377 declared and MRR; Doublestrike 87 -> 96 against 97 declared) [M]. Stance name as in Stances of Feats.xml.
PARSE_EPIC_STANCES = ["Doublestrike"]
#: Offensive stances that ``toggles: "auto"`` may switch on (design S1) [D].
AUTO_TOGGLE_STANCES = ("Might in Order", "Rage", "Wind Stance", "Trick Shot", "Vistani Fortune")
#: Profiles whose explicit ``level`` override also selects the monster of that level (design 5.2 ``P_leveling`` target).
_LEVEL_LINKED = ("P_leveling",)

# P_leveling (round 7, normative definition of design 5.2): the snapshot of a leveling build, with none of the Reaper-era or parse
# state. reaper_points {}, epic stances none, rare off, Reaper skull 0 by default (the Reaper is open at heroic levels: wiki RD:51; the solo Reaper
# leveling is ``leveling_criteria.scenario_leveling(level, engine, skull=s, reaper_points=...)``, spec src#maint-app-reaper-leveling-spec),
# builder_fidelity False, toggles auto (the engine resolves them against the stances the build owns at the level), weapon
# left empty by the plain rule. The target stays neutral until the call names a level: ``get("P_leveling", level=L)`` links the monster
# of ``monsters.monster_at(L, "hard")`` (difficulty hard is the leveling default, design 3.2) and switches ``p_hit_mode`` to "ac".
EXTRA_PROFILES["P_leveling"] = {
    "name": "P_leveling", "stances": set(), "buffs": [], "skull": 0, "content": "quests",
    "target": dict(_NEUTRAL_TARGET), "fight_s": 30, "builder_fidelity": False,
    "level": 36, "boat": False, "rotation": None,      # [D] design 3.2: no boat buffs while leveling, 2026-11-07
    "reaper_points": {}, "rare": False, "gear_set": None, "epic_past_life_stances": "none", "toggles": "auto",
    "n_targets": 1, "helpless_frac": 0.0, "vuln": 0.0, "sneak_frac": None, "range_m": None,
    "monster_level": None, "difficulty": "hard", "ac_mob_attack": None, "temp_dodge_uptime": 0.0, "ally_heal_hps": 0.0,
    "missing_weapon": "plain", "window_s": None, "sp_regen": 0.0, "cantrips": False, "burst": False,
    "fortification_range": None, "p_hit_mode": "const", "ac_mob_model": "d20",
    "notes": "Leveling snapshot (round 7, design 5.2): no Reaper trees, no epic past-life stances, no rare filigree, builder_fidelity False, "
             "no boat. get('P_leveling', level=L) also selects monsters.monster_at(L, 'hard') as target (level D)."}

# P_played (as-played round, owner Q4): the headline comparison column. Same target, window and Reaper-off state as P_dummy, plus what the
# build owns and a player switches on. P_dummy remains the clean-room secondary column.
EXTRA_PROFILES["P_played"] = {
    **copy.deepcopy(EXTRA_PROFILES["P_dummy"]), "name": "P_played",
    "toggles": "auto",                                  # [M] stances are toggles with no or a 120 s cooldown (Feats.xml / Stances); exclusivity groups of stances.json
    "epic_past_life_stances": list(PARSE_EPIC_STANCES),  # [M] only the build's OWN Martial Sphere Doublestrike (stats ignores a stance the build does not own)
    "boosts": {"action_boost": True, "vistani_haste_boost": True, "epic_moment": False, "wellspring": False},   # [E] owned boosts on their 30 s cooldown; Epic Moment (300 s) left to P_burst
    "defensive_stance": "auto",                         # [E] stance numbers (Paladin_SacredDefender.tree.xml), [D] role: simparse turns it on for the tank engine
    "battle_guard_stacks": 3,                           # [D] 2026-12-06: Shield Attack every 6 s gives 1-2 stacks that last 12 s (UnyieldingSentinel / Vanguard XML); range 0..5
    "archers_focus_stacks": "auto",                     # [E] +5 Ranged Power per stack, cap 15 or 25 (Feats.xml Precise Shot); [D] stacking time
    "static_target": True,                              # [E] the dummy does not move: zones and ground effects tick their full duration
    "notes": "AS PLAYED (headline column, owner Q4 2026-12): P_dummy's 60 s idealised dummy plus the offensive toggles the build owns (exclusivity "
             "groups respected), owned Action Boost / Vistani Haste Boost, Martial Sphere Doublestrike, the tank's own Defensive Combat Stance, "
             "Archer's Focus at the owned stack cap (0 stacks is the low end of the reported interval) and a static target. Reaper off, "
             "no party buffs. P_dummy is the clean-room secondary column."}

# P_parse: the conditions of a posted parse (design S1), for endgame and parity use only. Target: Experiment Y, the boss of most posted kills.
EXTRA_PROFILES["P_parse"] = {
    "name": "P_parse", "stances": {"Reaper"}, "buffs": [], "skull": 6, "content": "quests",
    "target": {}, "target_profile": "experiment_y", "fight_s": 30, "builder_fidelity": False,
    "level": 36, "boat": True, "rotation": "engine-default",
    "reaper_points": copy.deepcopy(PARSE_WHATIF["melee"]["reaper_points"]), "role": "melee",
    "epic_past_life_stances": list(PARSE_EPIC_STANCES), "toggles": "auto", "rare": False, "gear_set": None,
    "notes": "Posted-parse conditions (design S1): Reaper stance with the role's Reaper trees (role= 'melee' by default, 'caster' or "
             "'none'; PARSE_WHATIF), Martial Sphere Doublestrike stance, offensive toggles auto, builder_fidelity False, level 36, ship buffs. "
             "Skull 6 is the P_reaper default (level D, the survival model gives the interval). rare is False: no source says which filigrees."}

# P_endgame: P_parse on the generic Legendary raid boss, with the sourced fortification range (design 5.2).
EXTRA_PROFILES["P_endgame"] = {
    **copy.deepcopy(EXTRA_PROFILES["P_parse"]), "name": "P_endgame", "target_profile": "legendary_raid_boss",
    "fortification_range": [100.0, 185.0],
    "notes": "P_parse on data/targets/legendary_raid_boss.json (fortification 175 central, sourced range 100-185, level D); skull 6 "
             "is the nominal value, survival.evaluate reports the held-skull interval (design 2.6)."}

# P_parity: the Builder's own quirks (design S9): P0 with builder_fidelity True, the only profile parity.py should use.
EXTRA_PROFILES["P_parity"] = {
    **copy.deepcopy(PROFILES["P0"]), "name": "P_parity",
    "notes": "P0 with the DDO Builder quirks (builder_fidelity True): the scenario parity.py compares against ddo-builds."}

#: Scenario keys that make a run "as played"; ``simparse`` strips them to price the clean-room P_dummy column from the same overrides.
AS_PLAYED_KEYS = ("toggles", "boosts", "epic_past_life_stances", "defensive_stance", "battle_guard_stacks", "archers_focus_stacks", "static_target",
                  "helpless_whatif")

_ALL = {**PROFILES, **EXTRA_PROFILES}


def names() -> list[str]:
    """Names of the available scenarios (the three historical ones first)."""
    return list(_ALL)


def boost_names() -> list[str]:
    """Names of the boost flags a scenario's ``boosts`` dict may set (``BOOSTS``)."""
    return list(BOOSTS)


def party_names() -> list[str]:
    """Names of the optional party-buff flags (``party=[...]`` of ``get``)."""
    return list(PARTY_BUFFS)


def debuff_names() -> list[str]:
    """Names of the optional target-debuff flags (``debuffs=[...]`` of ``get``)."""
    return list(DEBUFFS)


def target_names() -> list[str]:
    """Names of the target profiles in data/targets/."""
    return sorted(p.stem for p in TARGETS_DIR.glob("*.json"))


def load_target(name: str) -> dict:
    """Load data/targets/<name>.json and return {"id","name","description","target","levels","ranges","sources"}.

    ``target`` is the flat dict that damage.py and procs.py read; ``levels`` maps each field to its evidence level, ``ranges`` to
    its sourced [low, high] (None when none); ``v2`` is the normalised target of design 5.3.2 (``normalize_target``), built from the
    flat fields and the top-level v2 keys of the file (``TARGET_V2_KEYS``), which win when both exist.
    """
    path = TARGETS_DIR / f"{name}.json"
    if not path.is_file():
        raise KeyError(f"unknown target profile: {name!r} (available: {', '.join(target_names())})")
    raw = json.loads(path.read_text(encoding="utf-8"))
    flat: dict = {"enemy_types": list(raw.get("enemy_types") or []), "boss": bool(raw.get("boss"))}
    levels = {"enemy_types": "D", "boss": "D"}
    for k in ("immunities", "resistances"):          # as-played keys: copied to the flat target only when the file states them
        if raw.get(k):
            flat[k] = copy.deepcopy(raw[k])
    ranges: dict = {}
    for key, f in raw["fields"].items():
        flat[key] = f["value"]
        levels[key] = f["level"]
        ranges[key] = f.get("range")
    if ranges.get("fortification"):
        flat["fortification_range"] = list(ranges["fortification"])
    v2_in = {**flat, **{k: raw[k] for k in TARGET_V2_KEYS if k in raw}}
    return {"id": raw["id"], "name": raw["name"], "description": raw.get("description", ""), "target": flat,
            "levels": levels, "ranges": ranges, "sources": raw.get("sources", []),
            "v2": normalize_target({**v2_in, "id": raw["id"], "name": raw["name"]}, levels=levels)}


def _resolve_fort(prof: dict, fort) -> float:
    """"low" / "mid" / "high" (sourced range ends, central value) or a number."""
    if isinstance(fort, str):
        rng = prof["target"].get("fortification_range")
        if fort == "mid":
            return float(prof["target"]["fortification"])
        if fort in ("low", "high"):
            if not rng:
                raise ValueError(f"target {prof['id']!r} has no sourced fortification range")
            return float(rng[0] if fort == "low" else rng[1])
        raise ValueError(f"fort must be 'low', 'mid', 'high' or a number: {fort!r}")
    return float(fort)


def _apply_party(sc: dict, party) -> None:
    """Append the buffs of the ``party`` flags to the scenario (in place)."""
    if party:
        sc["buffs"] = list(sc.get("buffs") or [])     # the buffs override may be a tuple
        unknown = [p for p in party if p not in PARTY_BUFFS]
        if unknown:
            raise ValueError(f"unknown party flag(s) {unknown} (available: {', '.join(PARTY_BUFFS)})")
        sc["party"] = list(dict.fromkeys(list(sc.get("party") or []) + list(party)))
        for flag in party:
            for buff in PARTY_BUFFS[flag]:
                if buff not in sc["buffs"]:
                    sc["buffs"].append(buff)


def _apply_debuffs(sc: dict, debuffs) -> None:
    """Apply the ``debuffs`` flags: vulnerability added, fortification reduced (floor 0), in place."""
    if debuffs:
        unknown = [d for d in debuffs if d not in DEBUFFS]
        if unknown:
            raise ValueError(f"unknown debuff flag(s) {unknown} (available: {', '.join(DEBUFFS)})")
        sc["debuffs"] = list(dict.fromkeys(list(sc.get("debuffs") or []) + list(debuffs)))
        t = sc["target"]
        for flag in debuffs:
            eff = DEBUFFS[flag]
            if "vuln" in eff:
                t["vuln"] = max(float(t.get("vuln") or 0.0), eff["vuln"])
            if "fort" in eff:
                t["fortification"] = max(0.0, float(t.get("fortification") or 0.0) - eff["fort"])
                rng = t.get("fortification_range")        # the sourced interval moves with the central value (floor 0)
                if isinstance(rng, (list, tuple)) and len(rng) == 2:
                    t["fortification_range"] = [max(0.0, float(x) - eff["fort"]) for x in rng]


def _apply_role(sc: dict, name: str, ov: dict) -> None:
    """Pop the ``role`` override: P_parse / P_endgame get the role's what-if values (``ov``) and the role (``sc``)."""
    role = ov.pop("role", None)
    if role is not None:
        if role not in PARSE_WHATIF:
            raise ValueError(f"unknown role {role!r} (available: {', '.join(PARSE_WHATIF)})\nFix: pass role='melee', 'caster' or 'none'")
        if name == "P_parse" or name == "P_endgame":
            for k, v in {"reaper_points": {}, **PARSE_WHATIF[role]}.items():
                ov.setdefault(k, copy.deepcopy(v))
            sc["role"] = role


def _apply_target_profile(sc: dict, name: str, ov: dict, prof_name, fort) -> None:
    """Resolve the target profile (override, string ``target``, or the scenario's own) and the ``fort`` override into ``sc`` (``ov`` loses a string ``target``)."""
    if isinstance(ov.get("target"), str):             # a target profile name
        tname = ov.pop("target")
        if tname not in target_names():
            raise ValueError(f"unknown target profile {tname!r} (available: {', '.join(target_names())})\n"
                             "Fix: pass a data/targets name or a target dict")
        prof_name = tname
    if prof_name is None:
        prof_name = sc.get("target_profile")
        fill_from_profile = not sc.get("target")
    else:
        fill_from_profile = True
        sc["target"] = {}
    prof = load_target(prof_name) if prof_name and fill_from_profile else None
    if prof is not None:
        sc["target"] = copy.deepcopy(prof["target"])
        sc["target_levels"] = dict(prof["levels"])
        sc["target_profile"] = prof_name
    if fort is not None:
        if prof is None:
            rng = sc["target"].get("fortification_range")
            prof = {"id": name, "target": {"fortification": sc["target"].get("fortification", 0.0), "fortification_range": rng}}
        sc["target"]["fortification"] = _resolve_fort(prof, fort)


def get(name: str = "P0", **overrides) -> dict:
    """Copy of scenario `name` with overrides.

    Special overrides (applied in this order): ``target_profile`` (name in data/targets, replaces the target), ``fort`` ("low",
    "mid", "high" or a number: fortification of the target), ``target`` (dict merged key by key), ``boosts`` (dict merged),
    ``party`` (list of PARTY_BUFFS flags, appended to ``buffs``), ``debuffs`` (list of DEBUFFS flags: vuln added, fortification
    reduced, floor 0). Any other key replaces the scenario's. ``stances`` becomes a set (a bare string is rejected). A ``fight_s``
    override also sets ``window_s`` on a profile that declares one; a ``skull`` override without ``stances`` drops the Reaper stance
    at skull 0 and adds it above (``P_parse`` and ``P_endgame`` excepted).

    Informational keys (engine loop 142): ``burst`` (P_leveling), the string ``rotation`` "engine-default" (only a dict rotation is read) and
    ``target_levels`` are read by no pricing code; burst behaviour comes from ``actives_policy`` and ``boosts``. Passing ``burst`` warns.
    """
    if name not in _ALL:
        raise KeyError(f"unknown scenario: {name!r} (available: {', '.join(_ALL)})")
    sc = copy.deepcopy(_ALL[name])
    ov = dict(overrides)
    if "burst" in ov:
        warnings.warn("scenario key 'burst' has no effect (informational)\nFix: use actives_policy='burst' or boosts", UserWarning, stacklevel=2)
    prof_name = ov.pop("target_profile", None)
    fort = ov.pop("fort", None)
    party = ov.pop("party", None)
    debuffs = ov.pop("debuffs", None)
    if "vulnerability" in ov:                       # accepted input alias of ``vuln`` (design 5.3.2)
        ov.setdefault("vuln", ov.pop("vulnerability"))
    _apply_role(sc, name, ov)
    explicit_target = prof_name is not None or "target" in ov
    _apply_target_profile(sc, name, ov, prof_name, fort)
    for key, value in ov.items():
        if key == "target" and isinstance(value, dict):
            tv = copy.deepcopy(value)
            if "vulnerability" in tv:                # engine loop 116: input alias of ``vuln`` inside the target dict too
                tv.setdefault("vuln", tv.pop("vulnerability"))
            if tv.get("dr") and "dr_frac" not in tv:  # engine loop 116: a structured dr must not be blocked by the neutral dr_frac 0.0
                sc["target"].pop("dr_frac", None)
            sc["target"].update(tv)
        elif key == "boosts" and isinstance(value, dict):
            sc["boosts"] = {**(sc.get("boosts") or {}), **value}
        else:
            sc[key] = copy.deepcopy(value)
    if isinstance(sc.get("stances"), (str, bytes)):
        raise ValueError(f"scenario key 'stances' must be a list or set of stance names, not a string: {sc['stances']!r}\n"
                         f"Fix: pass stances={{{sc['stances']!r}}}")
    sc["stances"] = set(sc.get("stances") or ())
    if "fight_s" in ov and "window_s" not in ov and sc.get("window_s") is not None:
        sc["window_s"] = ov["fight_s"]              # engine loop 111: a profile that prices its rotation over window_s follows a fight_s / window override
    sk = ov.get("skull")
    if _is_int(sk) and "stances" not in ov and name not in ("P_parse", "P_endgame"):      # P_parse / P_endgame price skull 0 with the Reaper trees on, on purpose (validate.parse_model)
        (sc["stances"].discard if sk == 0 else sc["stances"].add)("Reaper")   # engine loop 111: skull and the Reaper stance move together
    ml = ov.get("monster_level")
    fort_value = sc["target"].get("fortification") if fort is not None and isinstance(sc.get("target"), dict) else None
    if not explicit_target and ov.get("monster_level", 0) is not None:
        if ml is None and name in _LEVEL_LINKED and "level" in ov and ov["level"] is not None:
            ml = int(ov["level"])
            sc["monster_level"] = ml
            sc["p_hit_mode"] = ov.get("p_hit_mode", "ac")
        if _is_int(ml) and 1 <= ml <= 40 and _difficulty_ok(sc.get("difficulty") or "hard"):   # else validate() names the bad key
            sc["target"] = _monster_target(int(ml), sc.get("difficulty") or "hard")[0]
            if fort_value is not None:              # engine loop 92: the monster is built first, then the fortification override goes on top of it
                sc["target"]["fortification"] = fort_value
    for key in ("vuln", "helpless_frac", "fortification_range"):           # read by the damage model on the target only: route the top-level override there
        if key in ov and isinstance(sc.get("target"), dict):
            sc["target"][key] = copy.deepcopy(ov[key])
    _apply_party(sc, party)
    _apply_debuffs(sc, debuffs)
    validate(sc)
    return sc


# --------------------------------------------------------------------------- typed keys (round 7, design 5.2)
def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _num_in(lo, hi):
    return lambda x: _is_num(x) and lo <= x <= hi


def _opt(f):
    return lambda x: x is None or f(x)


def _enum(*vals):
    return lambda x: x in vals


def _str_or_list(*words):
    return lambda x: (isinstance(x, str) and x in words) or (isinstance(x, (list, tuple, set, frozenset)) and all(isinstance(i, str) for i in x))


def _range_pair(x) -> bool:
    return (isinstance(x, (list, tuple)) and len(x) == 2 and all(_is_num(v) for v in x) and 0 <= x[0] <= x[1])


def _difficulty_ok(x) -> bool:
    return isinstance(x, str) and (x.lower() in ("casual", "normal", "hard", "elite") or x.upper() in [f"R{n}" for n in range(1, 11)])


#: Documented scenario keys: name -> (check, expectation shown in the error). Keys of round 7 (design 5.2) and the older documented ones.
#: ``validate`` applies the check to every key present; ``None`` is allowed only where the expectation says so.
KEY_TYPES = {
    "stances": (_opt(lambda x: isinstance(x, (list, tuple, set, frozenset)) and all(isinstance(i, str) for i in x)), "a list or set of stance names"),
    "epic_past_life_stances": (_str_or_list("none", "all"), '"none", "all" or a list of stance names'),
    "toggles": (_str_or_list("none", "auto"), '"none", "auto" or a list of stance names'),
    "n_targets": (lambda x: _is_int(x) and x >= 1, "an integer >= 1"),
    "helpless_frac": (_num_in(0.0, 1.0), "a fraction 0..1"),
    "vuln": (_num_in(0.0, 0.20), "a fraction 0..0.20 (not percent)"),
    "sneak_frac": (_opt(_num_in(0.0, 1.0)), "None or a fraction 0..1"),
    "range_m": (_opt(lambda x: _is_num(x) and x >= 0), "None or a distance in metres >= 0"),
    "monster_level": (_opt(lambda x: _is_int(x) and 1 <= x <= 40), "None or an integer level 1..40"),
    "difficulty": (_opt(_difficulty_ok), "None, casual / normal / hard / elite or R1..R10"),
    "ac_mob_attack": (_opt(lambda x: _is_num(x) and x >= 0), "None or an attack bonus >= 0"),
    "temp_dodge_uptime": (_num_in(0.0, 1.0), "a fraction 0..1"),
    "ally_heal_hps": (lambda x: _is_num(x) and x >= 0, "a number >= 0"),
    "missing_weapon": (_enum("ref", "plain"), '"ref" or "plain"'),
    "sp_regen": (lambda x: _is_num(x) and x >= 0, "a number >= 0"),
    "cantrips": (lambda x: isinstance(x, bool), "a bool"),
    "burst": (lambda x: isinstance(x, bool), "a bool"),
    "fortification_range": (_opt(_range_pair), "None or [low, high] with 0 <= low <= high"),
    "p_hit_mode": (_enum("const", "ac"), '"const" or "ac"'),
    "ac_mob_model": (_enum("d20", "wiki_ratio"), '"d20" or "wiki_ratio"'),
    "reaper_points": (lambda x: isinstance(x, dict) and all(isinstance(k, str) and _is_num(v) and v >= 0 for k, v in x.items()),
                      "a dict {tree name: points >= 0}"),
    "reaper_points_level": (_opt(lambda x: _is_int(x) and 1 <= x <= 40),
                            "None or a character level 1..40: the simulated Reaper purchase skips enhancements above it"),
    "rare": (lambda x: isinstance(x, (bool, list, tuple, set, frozenset, dict)), "a bool or a collection of filigree names"),
    "builder_fidelity": (lambda x: isinstance(x, bool), "a bool"),
    "boat": (lambda x: isinstance(x, bool), "a bool"),
    "level": (_opt(lambda x: _is_int(x) and 1 <= x <= 40), "None or an integer level 1..40"),
    "guild_level": (_opt(lambda x: _is_num(x) and x >= 0), "None or a guild level >= 0"),
    "buffs": (lambda x: isinstance(x, (list, tuple)), "a list of buff names"),
    "role": (_enum("melee", "caster", "none"), '"melee", "caster" or "none"'),
    # --- as-played keys (2026-12-06): defaults change nothing
    "static_target": (lambda x: isinstance(x, bool), "a bool (True: zones and ground effects tick their full duration on a target that does not move)"),
    "defensive_stance": (lambda x: isinstance(x, bool) or x == "auto", 'a bool or "auto" (simparse resolves "auto" to True for a tank engine)'),
    "archers_focus_stacks": (lambda x: x is None or x == "auto" or (_is_int(x) and 0 <= x <= 25),
                             'None (stance off, 0 stacks), "auto" (owned cap: 15, 25 with Improved Archer\'s Focus) or an integer 0..25'),
    "battle_guard_stacks": (_opt(lambda x: _is_int(x) and 0 <= x <= 5), "None or an integer 0..5 (steady-state Battle Guard stacks of a tank)"),
    "helpless_whatif": (_opt(_num_in(0.0, 1.0)), "None or a fraction 0..1 (what-if share of the fight a target is helpless; never a default)"),
    "timed_click_unapplied": (_opt(lambda x: isinstance(x, bool)),
                              "None (default: on except the Builder-parity profiles) or a bool (True: a timed click such as Quick Strike is left off "
                              "the sheet and priced by actives at its uptime)"),
}
#: Keys read by modules of this repository that are not typed above (older waves, private to a consumer). A key neither here nor in
#: ``KEY_TYPES`` is accepted by the lenient ``validate`` unless it is a near-miss spelling of a documented one.
LEGACY_KEYS = frozenset({
    "name", "stances", "skull", "content", "target", "fight_s", "notes", "rotation", "target_levels", "target_profile", "boosts",
    "party", "debuffs", "actives_policy", "window_s", "gear_set", "gear_guess", "reference_kit", "reference_kit_engine",
    "reduce_size", "metamagics", "sliders", "variant", "sustain_ledger", "engine", "standing_idle", "action_boosts", "int_potions",
    "reaper_rings", "prowess_swap", "madstone_titans_strength", "state", "duration_s", "parser", "target_kind", "target_mode",
    "target_mode_reason", "damage_total", "era_ratio"})
KNOWN_KEYS = frozenset(KEY_TYPES) | LEGACY_KEYS


#: Target keys read as a fraction 0..1, or as a percent 0..100 when above 1 (damage._pct_or_frac), so 100 is the ceiling; vuln is then capped at 0.20.
_TARGET_FRAC_KEYS = ("helpless_frac", "dr_frac", "vuln", "vulnerability")


def _validate_target(sc: dict) -> None:
    """Target of a scenario: a dict, fortification >= 0, ``enemy_types`` a list of strings, ``prr`` / ``mrr`` numbers, fraction keys 0..100."""
    if not isinstance(sc.get("target"), dict):
        raise ValueError("target must be a dict")
    t = sc["target"]
    if float(t.get("fortification") or 0.0) < 0:
        raise ValueError("target fortification must be >= 0")
    if not isinstance(t.get("enemy_types", []), (list, tuple, set)) or not all(isinstance(x, str) for x in t.get("enemy_types", [])):
        raise ValueError("target enemy_types must be a list of strings")
    for key in _TARGET_FRAC_KEYS + ("dr",):
        v = t.get(key)
        if v is None or (key == "dr" and isinstance(v, dict)):
            continue
        # engine loop 123: the readers re-read a value above 1 as a percent, so 1.5 priced as 1.5 %; a string, a bool, a negative or a value above 100 is refused here
        if not _is_num(v) or not math.isfinite(v) or not 0 <= v <= 100:
            raise ValueError(f"target {key} must be a fraction 0..1 or a percent up to 100, got {v!r}\nFix: pass {key}=0.5 (or 50 for a percent)")
    for key in ("prr", "mrr"):
        v = t.get(key)
        if v is not None and (not _is_num(v) or not math.isfinite(v)):
            raise ValueError(f"target {key} must be a number (a negative value raises the damage), got {v!r}\nFix: pass {key}=30")
    imm, res = t.get("immunities", []), t.get("resistances", {})
    if not isinstance(imm, (list, tuple, set, frozenset)) or not all(isinstance(x, str) for x in imm):
        raise ValueError("target immunities must be a list of strings (damage types / effects, e.g. 'sneak', 'fire')\nFix: pass immunities=['sneak', ...]")
    if not isinstance(res, dict) or not all(isinstance(k, str) and _is_num(v) and -100.0 <= v <= 100.0 for k, v in res.items()):
        raise ValueError("target resistances must be a dict {damage type: percent -100..100}\nFix: pass resistances={'fire': 50.0}")


def _validate_keys(sc: dict, strict: bool) -> None:
    """Typed keys, and the typo guard on undocumented keys (every undocumented key when ``strict``)."""
    for key, value in sc.items():
        spec = KEY_TYPES.get(key)
        if spec is not None:
            if not spec[0](value):
                raise ValueError(f"scenario key {key!r} must be {spec[1]}: {value!r}\nFix: pass a valid value for {key!r}")
        elif key not in LEGACY_KEYS and isinstance(key, str) and not key.startswith("_"):
            near = difflib.get_close_matches(key, sorted(KNOWN_KEYS), n=1, cutoff=0.8)
            if near or strict:
                hint = f" (did you mean {near[0]!r}?)" if near else ""
                raise ValueError(f"unknown scenario key {key!r}{hint}\nFix: use a documented key (scenario.KNOWN_KEYS) or remove {key!r}")


def _check_seconds(key: str, v) -> None:
    """``fight_s`` / ``window_s``: a finite number > 0 (engine loop 123: a string or None raised a raw TypeError, a bool or inf passed)."""
    if not _is_num(v) or not math.isfinite(v) or not v > 0:
        raise ValueError(f"{key} must be a finite number > 0, got {v!r}\nFix: pass {key}=30 (seconds)")


def validate(sc: dict, *, strict: bool = False) -> dict:
    """Check skull (integer 0..10), content, fight length, target, boosts, policy and every typed key; return the scenario or raise.

    Errors are ``ValueError`` and the typed-key ones end with a ``Fix:`` line naming the key. A key that is not documented
    (``KNOWN_KEYS``) is rejected when it is a near-miss spelling of a documented key (typo guard); with ``strict=True`` every
    undocumented key is rejected.
    """
    skull = sc.get("skull", 0)
    if not isinstance(skull, int) or isinstance(skull, bool) or not 0 <= skull <= 10:
        raise ValueError(f"skull outside 0..10: {skull!r}")
    if sc.get("content") not in CONTENTS:
        raise ValueError(f"content must be one of {CONTENTS}: {sc.get('content')!r}")
    _check_seconds("fight_s", sc.get("fight_s", 30))
    _validate_target(sc)
    if sc.get("window_s") is not None and "window_s" in sc:
        _check_seconds("window_s", sc["window_s"])
    if sc.get("actives_policy") is not None and sc["actives_policy"] not in ACTIVES_POLICIES:
        raise ValueError(f"actives_policy must be one of {ACTIVES_POLICIES}: {sc['actives_policy']!r}")
    bad = [k for k in (sc.get("boosts") or {}) if k not in BOOSTS]
    if bad:
        raise ValueError(f"unknown boost(s) {bad} (available: {', '.join(BOOSTS)})")
    notbool = [k for k, x in (sc.get("boosts") or {}).items() if not isinstance(x, bool)]
    if notbool:
        raise ValueError(f"boost flag(s) {notbool} must be True or False")
    _validate_keys(sc, strict)
    return sc


# --------------------------------------------------------------------------- normalised target (design 5.3.2)
#: Reference player hit used to turn a flat Damage Reduction amount into the legacy fraction ``dr_frac`` (design 5.3.2):
#: ``ref_hit(level) = REF_HIT_36 * (level / 36) ** REF_HIT_EXP`` [D, no source; the synthetic contract example implies 120 at level 36].
REF_HIT_36 = 120.0
REF_HIT_EXP = 2.0
REF_HIT_RANGES = {"REF_HIT_36": (60.0, 400.0), "REF_HIT_EXP": (1.0, 3.0)}
#: Evidence letters.
EVIDENCE_LETTERS = ("E", "M", "C", "D")
#: Top-level keys of a v2 target file (design 2.5); ``vulnerability`` is the input alias of ``vuln``.
TARGET_V2_KEYS = ("level", "hp", "ac", "attack_bonus", "saves", "prr", "mrr", "dr", "fortification", "fortification_range", "concealment",
                  "n_targets", "helpless_frac", "vulnerability", "vuln", "immunities", "resistances", "evidence", "debuffs")
_LEGACY_LEVEL_KEYS = {"dr_frac": "dr", "cr": "level", "vuln": "vuln"}


def ref_hit(level) -> float:
    """Reference damage of one player weapon hit at monster ``level`` (None -> 36) used by ``dr_frac`` [D]."""
    lv = 36.0 if level is None else float(level)
    return REF_HIT_36 * (max(lv, 1.0) / 36.0) ** REF_HIT_EXP


def _tfix(key, msg):
    return ValueError(f"target key {key!r}: {msg}\nFix: correct {key!r} (design 5.3.2 normalised target)")


def _opt_int(t, key, lo=0):
    v = t.get(key)
    if v is None:
        return None
    if not _is_num(v) or v < lo:
        raise _tfix(key, f"must be None or a number >= {lo}, got {v!r}")
    return int(round(v))


def _norm_dr(t: dict, lv):
    """Canonical ``dr`` dict and ``dr_frac`` of a target (legacy ``dr_frac`` is read as a fraction of the reference hit)."""
    dr = t.get("dr")
    if dr is not None and not isinstance(dr, dict):
        raise _tfix("dr", "must be a dict {amount, kind, bypass}")
    dr = dict(dr or {})
    amount = dr.get("amount") or 0
    if not _is_num(amount) or amount < 0:
        raise _tfix("dr", f"amount must be a number >= 0, got {amount!r}")
    legacy = t.get("dr_frac")
    if legacy is not None and (not _is_num(legacy) or not 0 <= legacy <= 1):
        raise _tfix("dr_frac", f"must be a fraction 0..1, got {legacy!r}")
    if amount <= 0 and legacy:
        amount = float(legacy) * ref_hit(lv)
    amount = int(round(amount))
    bypass = dr.get("bypass") or []
    if not isinstance(bypass, (list, tuple)) or not all(isinstance(b, str) for b in bypass):
        raise _tfix("dr", "bypass must be a list of strings")
    dr_out = {"amount": amount, "kind": str(dr.get("kind") or "physical"), "bypass": list(bypass)}
    return dr_out, (round(min(0.9, amount / ref_hit(lv)), 6) if amount else 0.0)


def _norm_vuln(t: dict) -> float:
    """Vulnerability fraction 0..0.20 (a value above 1 is read as percent)."""
    vuln = t.get("vuln", t.get("vulnerability"))
    vuln = 0.0 if vuln is None else vuln
    if not _is_num(vuln) or vuln < 0:
        raise _tfix("vuln", f"must be a fraction 0..0.20, got {vuln!r}")
    vuln = vuln / 100.0 if vuln > 1 else float(vuln)
    if vuln > 0.20 + 1e-9:
        raise _tfix("vuln", f"must be a fraction 0..0.20 (wiki: 20 stacks of 1 %), got {vuln!r}")
    return vuln


def _norm_evidence(t: dict, levels) -> dict:
    """Evidence letter per target field (legacy level names, explicit ``evidence``, D defaults); a bad letter raises."""
    ev = {}
    for k, letter in (levels or {}).items():
        ev[_LEGACY_LEVEL_KEYS.get(k, k)] = letter
    ev.update(t.get("evidence") or {})
    for k in ("ac", "hp", "prr", "mrr", "dr", "fortification"):
        ev.setdefault(k, t.get("fort_evidence", "D") if k == "fortification" else "D")
    bad = {k: v for k, v in ev.items() if v not in EVIDENCE_LETTERS}
    if bad:
        raise _tfix("evidence", f"letters must be E, M, C or D: {bad}")
    return ev


def _norm_fortification(t: dict):
    """``(fortification percent, fortification_range or None)`` of a target."""
    fort = t.get("fortification") or 0.0
    if not _is_num(fort) or fort < 0:
        raise _tfix("fortification", f"must be a percent >= 0, got {fort!r}")
    rng = t.get("fortification_range")
    if rng is not None and not _range_pair(rng):
        raise _tfix("fortification_range", f"must be None or [low, high], got {rng!r}")
    return float(fort), ([float(rng[0]), float(rng[1])] if rng else None)


def _norm_tail(t: dict, out: dict) -> None:
    """Concealment, ``n_targets``, immunities and debuffs of a target, into ``out``."""
    conc = t.get("concealment") or 0.0
    if not _is_num(conc) or not 0 <= conc <= 100:
        raise _tfix("concealment", f"must be a percent 0..100, got {conc!r}")
    out["concealment"] = float(conc)
    nt = t.get("n_targets", 1)
    if not _is_int(nt) or nt < 1:
        raise _tfix("n_targets", f"must be an integer >= 1, got {nt!r}")
    out["n_targets"] = nt
    for k in ("immunities", "debuffs"):
        v = t.get(k) or []
        if not isinstance(v, (list, tuple, set, frozenset)) or not all(isinstance(i, str) for i in v):
            raise _tfix(k, "must be a list of strings")
        out[k] = sorted({str(i).strip().lower() for i in v}) if k == "immunities" else list(v)
    res = t.get("resistances") or {}
    if not isinstance(res, dict) or not all(isinstance(k, str) and _is_num(v) and -100.0 <= v <= 100.0 for k, v in res.items()):
        raise _tfix("resistances", "must be a dict {damage type: percent -100..100} (negative = vulnerable)")
    out["resistances"] = {str(k).strip().lower(): float(v) for k, v in res.items()}


def normalize_target(t: dict, *, levels: dict | None = None) -> dict:
    """The one target form of design 5.3.2, idempotent; legacy keys read by ``damage._target`` and ``DEBUFFS`` are derived.

    Canonical: ``ac, hp, attack_bonus, level`` (int or None), ``saves {fort, ref, will}``, ``prr, mrr`` (int), ``dr {amount, kind, bypass}``,
    ``vuln`` (fraction 0..0.20; ``vulnerability`` is accepted as input alias, a value above 1 is read as percent), ``helpless_frac``,
    ``fortification`` (percent), ``fortification_range`` (None or [lo, hi]), ``fort_evidence`` and ``evidence`` (letter per field),
    ``concealment``, ``n_targets``, ``immunities`` (sorted lower-case list of damage types / effects: "sneak", "crit", "fire", "negative", "poison",
    "stun"...; default empty), ``resistances`` ({lower-case damage type: percent -100..100}, default empty), ``debuffs``. Derived: ``dr_frac = min(0.9, amount / ref_hit(level))`` (assumes the
    weapon does not bypass; WP3 reads ``dr``). Keys this function does not know (``enemy_types``, ``boss``, ``cr``, ``id``, ``name``...)
    are kept. ``levels`` maps legacy field names to evidence letters (``load_target`` passes its own). A bad value raises ``ValueError``
    with a ``Fix:`` line naming the key.
    """
    if not isinstance(t, dict):
        raise ValueError(f"target must be a dict, got {type(t).__name__}\nFix: pass a target dict or a data/targets name")
    out = {k: copy.deepcopy(v) for k, v in t.items() if k != "vulnerability"}
    lv = _opt_int(t, "level", 1)
    if lv is None and _is_num(t.get("cr")):
        lv = int(t["cr"])
    out["level"] = lv
    out["ac"] = _opt_int(t, "ac")
    out["hp"] = _opt_int(t, "hp")
    out["attack_bonus"] = _opt_int(t, "attack_bonus")
    sv = t.get("saves") or {}
    if not isinstance(sv, dict):
        raise _tfix("saves", "must be a dict {fort, ref, will}")
    out["saves"] = {k: int(round(float(sv.get(k) or 0))) for k in ("fort", "ref", "will")}
    for k in ("prr", "mrr"):
        v = t.get(k) or 0
        if not _is_num(v):
            raise _tfix(k, f"must be a number, got {v!r}")
        out[k] = int(round(v))
    out["dr"], out["dr_frac"] = _norm_dr(t, lv)
    out["vuln"] = _norm_vuln(t)
    hf = t.get("helpless_frac") or 0.0
    if not _is_num(hf) or not 0 <= hf <= 1:
        raise _tfix("helpless_frac", f"must be a fraction 0..1, got {hf!r}")
    out["helpless_frac"] = float(hf)
    out["fortification"], out["fortification_range"] = _norm_fortification(t)
    ev = _norm_evidence(t, levels)
    out["evidence"] = ev
    out["fort_evidence"] = ev["fortification"]
    _norm_tail(t, out)
    return out


def _monster_target(level: int, difficulty: str) -> tuple[dict, dict]:
    """(normalised target, evidence levels) of ``monsters.monster_at(level, difficulty)``; legacy keys are filled for old consumers."""
    from . import monsters
    row = monsters.monster_at(level, difficulty)
    flat = {"name": f"monster_at({level}, {difficulty})", "level": level, "hp": row["hp"], "ac": row["ac"],
            "attack_bonus": row["attack_bonus"], "saves": dict(row["saves"]), "prr": row["prr"], "mrr": row["mrr"],
            "fortification": 0.0, "dr_frac": 0.0, "vuln": 0.0, "helpless_frac": 0.0, "enemy_types": [], "boss": False,
            "cr": level, "n_targets": 1, "evidence": {k: row["evidence"].get(k, "D") for k in ("ac", "hp", "prr", "mrr")}}
    flat["evidence"]["fortification"] = row["evidence"]["fortification"]
    return normalize_target(flat), {k: row["evidence"].get(k, "D") for k in ("ac", "hp", "prr", "mrr", "fortification")}
