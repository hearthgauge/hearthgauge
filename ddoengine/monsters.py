"""Parametric monster table by level and difficulty (round 7, WP2; design 2.5 and 5.3.1).

The repository has no monster table. This module is a **power-law model anchored on the few known points** and every number
it returns is an evidence-letter-tagged hypothesis:

* **anchors** (``data/monsters/anchors.json``, verified against the maintainer notes by ``tools/build_monsters.py --check``): L34 boss
  HP 1.4-2.8 M (eight forum observations, [C]); one incoming-damage point, "R10 raid mobs hit for 36k base (9k after 300 PRR)"
  (forum thread 7714 post 188290, [C]); the wiki facts of ``src#wiki-Difficulty`` (CR and DC of Casual enemies scaled down
  two levels [E]; DR effectiveness 0 / 50 / 75 / 100 % [E]) and ``src#wiki-Reaper_difficulty`` (+1.5 to saves per skull [C];
  monster HP and AC unchanged [C, "needs verification"]); ``src#wiki-Fortification`` (most monsters have no fortification [M]).
* **everything else is D**: the exponents, the boss-to-mob HP ratio, the per-level AC, saves and DCs, the pack size, the
  Hard / Elite CR shift. Each D constant has a ``PARAM_RANGES`` entry; ``monster_interval`` sweeps them one at a time and returns the
  ``(lo, mid, hi)`` of every numeric field, so a consumer can report an interval instead of a point. No constant is fitted to a
  claim (rule 1.4): the model is anchored, not calibrated.

API (frozen, design 5.3.1): ``monster_at(level, difficulty="hard") -> dict``, ``difficulty_scale(difficulty) -> dict``,
``MONSTER_VERSION``. Difficulties: ``casual``, ``normal``, ``hard``, ``elite`` and ``R1``..``R10`` (Elite monsters plus the Reaper skull
n: damage taken multiplier of ``reaper.dmg_taken`` and +1.5 saves per skull). Every result carries ``flags``: ``difficulty_scaled_D``
whenever the difficulty changes a number by a D constant (Hard, Elite, R-n; Casual's two-level shift is wiki text, [E] for the
direction and the size of the shift, D for the resulting stat deltas).

CLI: ``python3 -m ddoengine.monsters 20 hard`` prints one row, ``--interval`` adds the (lo, mid, hi) of each field.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path

from . import reaper

ROOT = Path(__file__).resolve().parent.parent
ANCHORS_PATH = ROOT / "data" / "monsters" / "anchors.json"

DIFFICULTIES = ("casual", "normal", "hard", "elite")
REAPER_DIFFICULTIES = tuple(f"R{n}" for n in range(1, 11))
MIN_LEVEL, MAX_LEVEL = 1, 40

# --------------------------------------------------------------------------- PARAMS: value, evidence letter, source
PARAMS = {
    # boss HP at level 34 (median of 8 forum observations 1.4-2.8 M, geometric mean 1.74 M) [C]
    "hp_boss_l34": 1_750_000.0,
    # ratio boss HP / ordinary mob HP at the same level: no source, D
    "boss_to_mob_hp": 25.0,
    # exponent of HP in level: no source, D
    "hp_exp": 4.0,
    # HP added to the power law so a level 1 monster is not a fraction of a hit point: no source, D
    "hp_floor": 8.0,
    # AC per monster level (about 3.1 per level; the synthetic raid-boss contract example is 120 at level 36) [D]
    "ac_per_level": 3.1,
    # attack bonus per challenge rating (audit-ehp 4, "wiki 2.5 x CR"; wiki page not cached here) [C]
    "atk_per_cr": 2.5,
    # incoming damage anchor: 36 000 base per hit for R10 raid mobs at level 34 (forum 7714 post 188290) [C]
    "dmg_anchor": 36_000.0, "dmg_anchor_level": 34, "dmg_anchor_skull": 10,
    # exponent of damage per hit in level (L1 hits for ~3 and L34 for ~3.2k gives 1.98) [D]
    "dmg_exp": 2.0,
    # saves per level for Fortitude / Reflex / Will of an ordinary monster [D]
    "save_fort_per_level": 1.4, "save_ref_per_level": 1.2, "save_will_per_level": 1.1,
    # DC = base + per_level * level for monster abilities, traps, crowd-control saves and taunts [D]
    "dc_base": 10.0, "dc_per_level": 1.4,
    "dc_trap_base": 10.0, "dc_trap_per_level": 1.0,
    "dc_cc_base": 10.0, "dc_cc_per_level": 1.3,
    "dc_taunt_base": 8.0, "dc_taunt_per_level": 1.0,
    # PRR / MRR of an ordinary monster per level: no source says monsters carry any, so 0 [D]
    "mob_prr_per_level": 0.0, "mob_mrr_per_level": 0.0,
    # hits per second of one attacker and number of attackers on the tank [D]
    "aps": 1.0, "attackers": 2,
    # saves bonus per Reaper skull (wiki Reaper_difficulty: tests in a level 2 quest) [C]
    "reaper_saves_per_skull": 1.5,
    # CR shift of each difficulty versus Normal: Casual -2 levels is wiki text [E]; Hard and Elite are "increased" and
    # "significantly increased" with no number, so +1 / +2 by symmetry [D]
    "cr_shift_casual": -2.0, "cr_shift_hard": 1.0, "cr_shift_elite": 2.0,
    # HP and damage change per CR-level of shift [D]
    "hp_per_shift": 0.05, "dmg_per_shift": 0.08,
    # pack size (encounter size is "unmodified" on Casual, "increased" on Hard, "significantly increased" on Elite) [D]
    "n_pack_casual": 5, "n_pack_normal": 5, "n_pack_hard": 6, "n_pack_elite": 7,
}
PARAM_LEVELS = {
    "hp_boss_l34": "C", "boss_to_mob_hp": "D", "hp_exp": "D", "hp_floor": "D", "ac_per_level": "D", "atk_per_cr": "C",
    "dmg_anchor": "C", "dmg_anchor_level": "C", "dmg_anchor_skull": "C", "dmg_exp": "D",
    "save_fort_per_level": "D", "save_ref_per_level": "D", "save_will_per_level": "D",
    "dc_base": "D", "dc_per_level": "D", "dc_trap_base": "D", "dc_trap_per_level": "D", "dc_cc_base": "D",
    "dc_cc_per_level": "D", "dc_taunt_base": "D", "dc_taunt_per_level": "D", "mob_prr_per_level": "D",
    "mob_mrr_per_level": "D", "aps": "D", "attackers": "D", "reaper_saves_per_skull": "C", "cr_shift_casual": "E",
    "cr_shift_hard": "D", "cr_shift_elite": "D", "hp_per_shift": "D", "dmg_per_shift": "D", "n_pack_casual": "D",
    "n_pack_normal": "D", "n_pack_hard": "D", "n_pack_elite": "D",
}
PARAM_SOURCES = {
    "hp_boss_l34": "data/monsters/anchors.json hp_observations (forum 23069, 23591, 30652, 31124; src#maint-dps-ground-truth 2)",
    "boss_to_mob_hp": "none: ordinary-mob HP has no source in the repository (audit-ground-truth gap list)",
    "hp_exp": "none: no per-level HP table in the repository",
    "ac_per_level": "none: no monster AC table; consistent with the synthetic contract example",
    "atk_per_cr": "src#maint-round7-audit-ehp item 4 (wiki 2.5 x CR, page not cached)",
    "dmg_anchor": "forum thread 7714 post 188290 (R10 raid mobs 36k base, 9k after 300 PRR); src#maint-round7-audit-ground-truth",
    "dmg_exp": "none: L1 ~3 and the anchor give 1.98",
    "reaper_saves_per_skull": "src#wiki-Reaper_difficulty 'Monsters are stronger'",
    "cr_shift_casual": "src#wiki-Difficulty Casual: enemies' CRs and DCs are scaled down two levels",
    "cr_shift_hard": "src#wiki-Difficulty Hard: CRs and DCs increased (no number)",
    "cr_shift_elite": "src#wiki-Difficulty Elite: CRs and DCs significantly increased (no number)",
}
PARAM_RANGES = {
    "hp_boss_l34": (1_400_000.0, 2_800_000.0),     # observed minimum and maximum
    "boss_to_mob_hp": (8.0, 60.0),
    "hp_exp": (3.0, 5.0),
    "hp_floor": (4.0, 30.0),
    "ac_per_level": (2.5, 3.8),
    "atk_per_cr": (2.0, 3.0),
    "dmg_exp": (1.5, 2.5),
    "save_fort_per_level": (1.0, 1.8), "save_ref_per_level": (0.9, 1.6), "save_will_per_level": (0.8, 1.5),
    "dc_per_level": (1.0, 1.8),
    "mob_prr_per_level": (0.0, 1.5), "mob_mrr_per_level": (0.0, 1.5),
    "aps": (0.5, 1.5), "attackers": (1, 3),
    "cr_shift_hard": (0.5, 2.0), "cr_shift_elite": (1.0, 3.0),
    "hp_per_shift": (0.0, 0.10), "dmg_per_shift": (0.0, 0.15),
}

#: wiki Difficulty (E): fraction of enemy Damage Reduction that applies per difficulty.
DR_EFFECTIVENESS = {"casual": 0.0, "normal": 0.5, "hard": 0.75, "elite": 1.0}
#: wiki Difficulty (E): enemy misses become Grazing Hits on these unmodified d20 rolls (lowest roll).
GRAZE_MIN_ROLL = {"casual": 19, "normal": 19, "hard": 17, "elite": 15}

_FIELDS_NUM = ("hp", "boss_hp", "ac", "attack_bonus", "dmg_per_hit", "dps_in", "dc", "dc_trap", "dc_cc_save", "dc_taunt",
               "n_pack", "pack_hp", "prr", "mrr")


def _fix(msg: str, fix: str) -> ValueError:
    return ValueError(f"{msg}\nFix: {fix}")


def _anchors() -> dict:
    try:
        return json.loads(ANCHORS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _version() -> str:
    blob = json.dumps({"p": PARAMS, "r": PARAM_RANGES, "a": _anchors()}, sort_keys=True, default=str)
    return "m1-" + hashlib.sha256(blob.encode()).hexdigest()[:12]


#: Changes whenever a PARAMS value, a range or the anchors file changes (cache key for consumers).
MONSTER_VERSION = _version()


def _p(params: dict | None) -> dict:
    return PARAMS if not params else {**PARAMS, **params}


def _split(difficulty) -> tuple[str, int]:
    """("elite", skull) for R1..R10, else (difficulty, 0); raise ValueError with a Fix line on an unknown difficulty."""
    if isinstance(difficulty, str):
        d = difficulty.strip()
        if d.lower() in DIFFICULTIES:
            return d.lower(), 0
        if d.upper() in REAPER_DIFFICULTIES:
            return "elite", int(d[1:])
    raise _fix(f"unknown difficulty {difficulty!r}", f"use one of {', '.join(DIFFICULTIES + REAPER_DIFFICULTIES)}")


def _shift(base: str, p: dict) -> float:
    return {"casual": p["cr_shift_casual"], "normal": 0.0, "hard": p["cr_shift_hard"], "elite": p["cr_shift_elite"]}[base]


def difficulty_scale(difficulty: str, *, params: dict | None = None) -> dict:
    """Level-independent deltas of a difficulty versus Normal.

    ``{"hp": multiplier, "ac": delta, "atk": delta, "dmg": multiplier, "dc": delta}`` plus additive keys: ``cr_shift`` (levels),
    ``n_pack``, ``dr_effect`` (wiki, [E]), ``graze_min_roll`` (wiki, [E]), ``skull`` (R-n), ``saves`` (bonus for R-n [C]),
    ``flags`` (``difficulty_scaled_D`` unless Normal) and ``evidence`` per key. Deltas come from the CR shift: ``ac`` and ``atk`` per
    level of shift are ``ac_per_level`` and ``atk_per_cr``, ``dc`` is ``dc_per_level`` per level; ``hp`` and ``dmg`` are D.
    """
    p = _p(params)
    base, skull = _split(difficulty)
    s = _shift(base, p)
    dmg = 1.0 + p["dmg_per_shift"] * s
    flags = [] if (base == "normal" and not skull) else ["difficulty_scaled_D"]
    ev = {"hp": "D", "ac": "D", "atk": "D", "dmg": "D", "dc": "D", "cr_shift": "E" if base == "casual" else "D",
          "n_pack": "D", "dr_effect": "E", "graze_min_roll": "E", "saves": "C"}
    return {"hp": 1.0 + p["hp_per_shift"] * s, "ac": p["ac_per_level"] * s, "atk": p["atk_per_cr"] * s, "dmg": dmg,
            "dc": p["dc_per_level"] * s, "cr_shift": s, "n_pack": int(p[f"n_pack_{base}"]),
            "dr_effect": DR_EFFECTIVENESS[base], "graze_min_roll": GRAZE_MIN_ROLL[base], "skull": skull,
            "saves": p["reaper_saves_per_skull"] * skull, "base": base, "flags": flags, "evidence": ev}


def _eff_cr(level: int, shift: float) -> float:
    """Level plus the CR shift of the difficulty, kept positive and strictly increasing (below 1 it decays as 1 / (2 - x))."""
    x = level + shift
    return x if x >= 1.0 else 1.0 / (2.0 - x)


def _base_dmg(level: float, p: dict) -> float:
    """Damage per hit of a Normal monster at ``level`` (before the difficulty), anchored on the R10 point at the anchor level."""
    elite = difficulty_scale("elite", params=p)["dmg"]
    taken = reaper.dmg_taken(int(p["dmg_anchor_skull"]))
    base_anchor = p["dmg_anchor"] / taken / elite
    return base_anchor * (level / p["dmg_anchor_level"]) ** p["dmg_exp"]


def monster_at(level: int, difficulty: str = "hard", *, params: dict | None = None) -> dict:
    """One monster row for ``level`` and ``difficulty`` (see the module docstring for the evidence of each field).

    Keys: ``level, difficulty, hp, ac, attack_bonus, dmg_per_hit, dps_in, saves{fort,ref,will}, dc, dc_trap, dc_cc_save, dc_taunt,
    n_pack, pack_hp, prr, mrr, fortification, evidence{field: letter}, source`` (design 5.3.1) plus ``boss_hp`` ([C] anchor),
    ``flags``, ``dr_effect`` and ``skull``. ``params`` overrides PARAMS entries (used by ``monster_interval``).
    """
    if isinstance(level, bool) or not isinstance(level, (int, float)) or int(level) != level or not MIN_LEVEL <= level <= MAX_LEVEL:
        raise _fix(f"level must be an integer in {MIN_LEVEL}..{MAX_LEVEL}: {level!r}", "pass the level of the content")
    level = int(level)
    p = _p(params)
    sc = difficulty_scale(difficulty, params=p)
    skull = sc["skull"]
    boss = p["hp_boss_l34"] * (level / 34.0) ** p["hp_exp"]
    hp = p["hp_floor"] + boss / p["boss_to_mob_hp"] * sc["hp"]
    dmg = _base_dmg(level, p) * sc["dmg"] * (reaper.dmg_taken(skull) if skull else 1.0)
    n_pack = sc["n_pack"]
    attackers = max(1, min(n_pack, int(p["attackers"])))
    s = sc["cr_shift"]
    cr = _eff_cr(level, s)
    saves = {"fort": p["save_fort_per_level"] * level + sc["saves"], "ref": p["save_ref_per_level"] * level + sc["saves"],
             "will": p["save_will_per_level"] * level + sc["saves"]}
    ev = {k: "D" for k in ("hp", "ac", "dmg_per_hit", "dps_in", "saves", "dc", "dc_trap", "dc_cc_save", "dc_taunt", "n_pack",
                           "pack_hp", "prr", "mrr")}
    ev.update({"attack_bonus": "C", "fortification": "M", "boss_hp": "C", "difficulty": "D" if sc["flags"] else "E"})
    row = {
        "level": level, "difficulty": difficulty if isinstance(difficulty, str) else str(difficulty),
        "hp": round(hp, 1), "boss_hp": round(boss, 1),
        "ac": round(p["ac_per_level"] * cr, 2), "attack_bonus": round(p["atk_per_cr"] * cr, 2),
        "dmg_per_hit": round(dmg, 2), "dps_in": round(dmg * p["aps"] * attackers, 2),
        "saves": {k: round(v, 2) for k, v in saves.items()},
        "dc": round(p["dc_base"] + p["dc_per_level"] * cr, 2),
        "dc_trap": round(p["dc_trap_base"] + p["dc_trap_per_level"] * cr, 2),
        "dc_cc_save": round(p["dc_cc_base"] + p["dc_cc_per_level"] * cr, 2),
        "dc_taunt": round(p["dc_taunt_base"] + p["dc_taunt_per_level"] * cr, 2),
        "n_pack": n_pack, "pack_hp": round(hp * n_pack, 1),
        "prr": round(p["mob_prr_per_level"] * level, 2), "mrr": round(p["mob_mrr_per_level"] * level, 2),
        "fortification": 0.0, "dr_effect": sc["dr_effect"], "skull": skull, "flags": list(sc["flags"]),
        "evidence": ev,
        "source": (f"MONSTER_VERSION {MONSTER_VERSION}: power law anchored on L34 boss HP (C) and the R10 36k hit (C); "
                   "all other fields D (data/monsters/anchors.json, PARAM_RANGES)"),
    }
    return row


def monster_interval(level: int, difficulty: str = "hard") -> dict:
    """``{field: (lo, mid, hi)}`` over the one-at-a-time sweep of ``PARAM_RANGES`` (numeric fields and each save).

    The mid value is ``monster_at`` itself; lo and hi are the extremes reached when one D / C parameter moves across its range with
    the others at their defaults. Honest width of the model, not a confidence interval.
    """
    mid = monster_at(level, difficulty)
    rows = [mid]
    for key, (lo, hi) in PARAM_RANGES.items():
        for v in (lo, hi):
            rows.append(monster_at(level, difficulty, params={key: v}))
    out = {}
    for f in _FIELDS_NUM:
        vals = [r[f] for r in rows]
        out[f] = (min(vals), mid[f], max(vals))
    for s in ("fort", "ref", "will"):
        vals = [r["saves"][s] for r in rows]
        out[f"save_{s}"] = (min(vals), mid["saves"][s], max(vals))
    return out


def table(levels=range(MIN_LEVEL, MAX_LEVEL + 1), difficulties=DIFFICULTIES + REAPER_DIFFICULTIES) -> list[dict]:
    """Every (level, difficulty) row; used by ``tools/build_monsters.py`` for the committed snapshot."""
    return [monster_at(lv, d) for lv in levels for d in difficulties]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m ddoengine.monsters", description="Monster row at a level and difficulty.")
    ap.add_argument("level", type=int)
    ap.add_argument("difficulty", nargs="?", default="hard")
    ap.add_argument("--interval", action="store_true", help="add (lo, mid, hi) per field from PARAM_RANGES")
    a = ap.parse_args(argv)
    try:
        out = {"monster": monster_at(a.level, a.difficulty)}
        if a.interval:
            out["interval"] = monster_interval(a.level, a.difficulty)
    except ValueError as exc:
        print(exc)
        return 2
    print(json.dumps(copy.deepcopy(out), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
