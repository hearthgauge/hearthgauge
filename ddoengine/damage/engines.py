"""Engine profiles: the ENGINES table (reference sheet and default rotation per engine), sheet_from_benchmark and declared_sheet
(a sheet built from declared stats). Depends on params and core.
"""
from __future__ import annotations

import copy



# --------------------------------------------------------------------------- moteurs
def _profile_sheet(p: dict, engine_style: str, kind: str, element: str | None) -> dict:
    """StatSheet synthetique {values, ...} depuis un profil a la ddoeval (weapon_avg, w, damage_bonus, ...)."""
    v: dict = {"bab": 25, "hp": p.get("hp", 0), "prr": p.get("prr", 0), "mrr": p.get("mrr", 0), "mrr_cap": p.get("mrr_cap", 0),
               "dodge": p.get("dodge", 0), "fortification": p.get("fortification", 0), "fort_bypass": p.get("fort_bypass", 0),
               "alacrity": 0.0, "melee_power": p.get("melee_power", 0.0), "ranged_power": p.get("ranged_power", 0.0),
               "doublestrike": p.get("doublestrike", 0.0), "doubleshot": p.get("doubleshot", 0.0)}
    if kind in ("melee", "ranged"):
        avg = p.get("weapon_avg", 4.5)
        v["weapon_main"] = {"name": f"reference {engine_style}", "group": engine_style, "style": engine_style,
                            "dice_n": 1, "dice_s": int(round(2 * avg - 1)), "w": p.get("w", 5), "damage_bonus": p.get("damage_bonus", 0),
                            "crit_faces": p.get("crit_faces", 2), "crit_mult": p.get("crit_mult", 2),
                            "crit_mult_1920": p.get("crit_mult_1920", p.get("crit_mult", 2) + 1)}
        v["weapon_off"] = None
        v["offhand_chance"] = p.get("offhand", 0) / 100.0
    else:
        el = element or "Force"
        v["spell_power"] = {el: p.get("spell_power", 0.0)}
        v["universal_spell_power"] = 0.0
        v["spell_crit"] = {el: p.get("spell_crit", 0.0)}
        v["spell_crit_damage"] = {el: p.get("spell_crit_damage", 0.0)}
        v["spell_dc"] = {"All": p.get("spell_dc", 0.0)}
        v["caster_level"] = {"ref": 20}
        v["sp"] = 4300  # [D] reserve d'un joueur (thread 1554, formules-degats §5.3)
        if element in ("Fire", "Force") and engine_style == "ki":
            v["spell_power"]["Fire"] = v["spell_power"]["Force"] = p.get("spell_power", 0.0)
            v["spell_crit"]["Fire"] = v["spell_crit"]["Force"] = p.get("spell_crit", 0.0)
            v["spell_crit_damage"]["Fire"] = v["spell_crit_damage"]["Force"] = p.get("spell_crit_damage", 0.0)
            v["melee_power"] = 380.0   # [D] un ki-caster frappe aussi (150 % MP dans le scaling des sorts ki)
    return {"values": v, "breakdowns": {}, "levels": {}, "warnings": [], "coverage": {}, "context": {"synthetic": True}}


# Profils de reference par moteur (ddoeval.ENGINES[...]["ref"], 05/11/2026) : meme valeurs, reecrites ici.
# (kind, style, element, profil). Place meta : (lo, mid, hi) ; mid = ddoeval « factor ».
_E = [
    ("handwraps", "melee", "handwraps", None, (85, 100, 100), "↑↑", "TWF handwraps ~150k declare (Lamannia 10/09/2026, meta-archetypes A1)",
     {"melee_power": 410, "doublestrike": 105, "weapon_avg": 7, "w": 5, "damage_bonus": 120, "crit_faces": 3, "crit_mult": 2,
      "crit_mult_1920": 3, "offhand": 100, "hp": 5121, "prr": 285, "mrr": 142, "mrr_cap": 140, "dodge": 48, "fortification": 348}),
    ("bow", "ranged", "bow", None, (70, 85, 100), "↑↑", "Bow ~125k declare (community-author-29, Lamannia U81.4, 10/09/2026, B1)",
     {"ranged_power": 380, "doubleshot": 100, "weapon_avg": 4.5, "w": 6, "damage_bonus": 120, "crit_faces": 2, "crit_mult": 3,
      "crit_mult_1920": 4, "hp": 4500, "prr": 200, "mrr": 100, "mrr_cap": 100, "dodge": 30, "fortification": 300}),
    ("ki-caster", "caster", "ki", "Force", (45, 70, 95), "↑", "Orchid Blossom ~120k / Ki Bolt 70k+30k declares (Lamannia, A2), effet net incertain",
     {"spell_power": 1150, "spell_crit": 30, "spell_crit_damage": 100, "hp": 4800, "prr": 250, "mrr": 130, "mrr_cap": 130,
      "dodge": 40, "fortification": 300}),
    ("thrower", "ranged", "thrower", None, (45, 65, 85), "↑", "throwers simples en hausse (B5), aucun chiffre post-81.4",
     {"ranged_power": 380, "doubleshot": 100, "weapon_avg": 4, "w": 5, "damage_bonus": 120, "crit_faces": 3, "crit_mult": 2,
      "crit_mult_1920": 3, "hp": 4500, "prr": 220, "mrr": 110, "mrr_cap": 100, "dodge": 30, "fortification": 300}),
    ("melee-twf", "melee", "twf", None, (40, 55, 75), "=", "Dragon Lord TWF « 70k » (video 18/08/2026, pre-81.4) + bonus de Doublestrike 81.4",
     {"melee_power": 380, "doublestrike": 97, "weapon_avg": 4.5, "w": 6, "damage_bonus": 150, "crit_faces": 2, "crit_mult": 3,
      "crit_mult_1920": 4, "offhand": 100, "hp": 5100, "prr": 300, "mrr": 130, "mrr_cap": 0, "dodge": 25, "fortification": 330}),
    ("melee-swf", "melee", "swf", None, (40, 55, 75), "=", "Critzilla SWF (A4), stable ; aucun chiffre post-81.4",
     {"melee_power": 370, "doublestrike": 110, "weapon_avg": 3.5, "w": 6, "damage_bonus": 150, "crit_faces": 6, "crit_mult": 3,
      "crit_mult_1920": 4, "hp": 4800, "prr": 280, "mrr": 130, "mrr_cap": 0, "dodge": 30, "fortification": 320}),
    ("caster-cold", "caster", "spell", "Cold", (40, 55, 75), "↑", "Sorcerer mono-cible ~83k declare apres U82 (5 essais, 13/10/2026, C1)",
     {"spell_power": 1150, "spell_crit": 30, "spell_crit_damage": 100, "hp": 4000, "prr": 100, "mrr": 100, "mrr_cap": 100,
      "dodge": 25, "fortification": 250}),
    ("melee-thf", "melee", "thf", None, (35, 48, 60), "↓", "THF juge en retrait malgre Lock In ; nukers et THF ~60 % du meta en simulation (A5)",
     {"melee_power": 360, "doublestrike": 97, "weapon_avg": 7, "w": 6, "damage_bonus": 200, "crit_faces": 2, "crit_mult": 3,
      "crit_mult_1920": 4, "hp": 5500, "prr": 330, "mrr": 160, "mrr_cap": 0, "dodge": 25, "fortification": 350}),
    ("melee-snb", "melee", "snb", None, (30, 45, 60), "=", "Ravager/Dragon Lord a bouclier : valeurs sures en solo Reaper (H), DPS en retrait",
     {"melee_power": 358, "doublestrike": 97, "weapon_avg": 5.5, "w": 6, "damage_bonus": 150, "crit_faces": 2, "crit_mult": 3,
      "crit_mult_1920": 4, "hp": 4900, "prr": 343, "mrr": 164, "mrr_cap": 0, "dodge": 31, "fortification": 377}),
    ("caster", "caster", "spell", "Fire", (30, 45, 60), "=", "nukers ~55 % du meta melee/distance (Neo 29/09/2026, pre-81.4) ; feu ~ -10 % (C2)",
     {"spell_power": 1100, "spell_crit": 30, "spell_crit_damage": 100, "hp": 4000, "prr": 100, "mrr": 100, "mrr_cap": 100,
      "dodge": 25, "fortification": 250}),
    ("repeater", "ranged", "repeater", None, (30, 45, 60), "↓", "Repeater Artificer en baisse apres 81.4 (B3, community-author-24 : plus competitif en raid)",
     {"ranged_power": 360, "doubleshot": 90, "weapon_avg": 4.5, "w": 5, "damage_bonus": 110, "crit_faces": 2, "crit_mult": 2,
      "crit_mult_1920": 3, "hp": 4500, "prr": 220, "mrr": 110, "mrr_cap": 100, "dodge": 25, "fortification": 300}),
    ("dc-caster", "caster", "spell", "Force", (25, 45, 60), "=", "DC caster (Arcane Trickster) « 100k » avec instakill (video pre-81.4) ; DPS hors instakill bien plus bas",
     {"spell_power": 1200, "spell_crit": 30, "spell_crit_damage": 100, "spell_dc": 142, "hp": 3800, "prr": 80, "mrr": 100,
      "mrr_cap": 100, "dodge": 25, "fortification": 220}),
    ("crossbow", "ranged", "crossbow", None, (20, 35, 50), "↓↓", "Inquisitive : « plus competitif » (community-author-24, U81.4, B4)",
     {"ranged_power": 340, "doubleshot": 90, "weapon_avg": 5, "w": 5, "damage_bonus": 110, "crit_faces": 2, "crit_mult": 2,
      "crit_mult_1920": 3, "hp": 4500, "prr": 220, "mrr": 110, "mrr_cap": 100, "dodge": 25, "fortification": 300}),
    ("warlock-eb", "caster", "eb", "Force", (20, 30, 45), "mixte", "Warlock Eldritch Blast 30-40k declare (community-author-43, 21/07/2026, pre-81.4, « pas meta »)",
     {"spell_power": 1000, "spell_crit": 25, "spell_crit_damage": 100, "hp": 4500, "prr": 150, "mrr": 130, "mrr_cap": 100,
      "dodge": 25, "fortification": 280}),
    ("tank", "melee", "snb", None, (15, 30, 40), "role", "tank : DPS secondaire, menace et survie d'abord (E)",
     {"melee_power": 300, "doublestrike": 70, "weapon_avg": 4.5, "w": 5, "damage_bonus": 120, "crit_faces": 2, "crit_mult": 2,
      "crit_mult_1920": 3, "hp": 8000, "prr": 400, "mrr": 260, "mrr_cap": 0, "dodge": 20, "fortification": 420}),
    ("healer", "caster", "spell", "Force", (5, 15, 25), "role", "healer : DPS non pertinent (F)",
     {"spell_power": 800, "spell_crit": 20, "spell_crit_damage": 100, "hp": 5000, "prr": 200, "mrr": 200, "mrr_cap": 0,
      "dodge": 20, "fortification": 300}),
]

_DEFAULT_ROTATIONS = {
    "caster": {"spells": [{"spell": "scorching_ray", "element": "best"}]},
    "caster-cold": {"spells": [{"spell": "polar_ray", "element": "best"}]},
    "dc-caster": {"spells": [{"spell": "magic_missile", "element": "best"}]},
    "healer": {"spells": [{"spell": "magic_missile", "element": "best"}]},
    "ki-caster": {"ki": ["ki_bolt", "incinerating_wave"]},
    "warlock-eb": {"eb": {}},
}

ENGINES: dict = {}
for _name, _kind, _style, _el, _place, _trend, _why, _prof in _E:
    ENGINES[_name] = {
        "kind": _kind, "style": _style, "element": _el,
        "place": {"lo": _place[0], "mid": _place[1], "hi": _place[2], "trend": _trend, "why": _why,
                  "source": "ddoeval.ENGINES factor + src#maint-meta-archetypes (23/10/2026) ; fourchette lo/hi [D] pour la confiance faible",
                  "date": "2026-11-05", "level": "C"},
        "rotation": copy.deepcopy(_DEFAULT_ROTATIONS.get(_name, {"note": "auto-attaque seule ; actives non modelisees (niveau C)"})),
        "ref_profile": _prof,
        "ref": _profile_sheet(_prof, _style, _kind, _el),
    }
del _name, _kind, _style, _el, _place, _trend, _why, _prof


def sheet_from_benchmark(stats: dict, engine: str) -> dict:
    """StatSheet synthetique : reference du moteur dont les valeurs sont remplacees par `stats` (data/benchmarks.json)."""
    sheet = copy.deepcopy(ENGINES[engine]["ref"])
    v = sheet["values"]
    el = ENGINES[engine]["element"]
    for key, value in (stats or {}).items():
        if key == "spell_power" and el:
            for e in v["spell_power"]:
                v["spell_power"][e] = value
        elif key in ("spell_crit", "spell_crit_damage") and el:
            for e in v[key]:
                v[key][e] = value
        elif key in ("weapon_main", "weapon_off") and isinstance(value, dict) and isinstance(v.get(key), dict) and "dice_n" not in value:
            v[key] = dict(v[key], **value)           # a partial weapon line (the post's 'Damage +167' only) overrides those fields of the reference weapon
        elif key in v or key in ("fort_bypass", "helpless_damage", "sneak_dice", "sneak_damage", "alacrity", "imbue_dice",
                                 "alacrity_by_class", "alacrity_optional", "dual_shooter", "haste_pct", "shield_bash_pct", "shield_bash_hit"):
            v[key] = value
    return sheet


_SPELL_ELEMENTS = ("Acid", "Cold", "Electric", "Fire", "Force", "Light", "Negative", "Poison", "Positive", "Sonic", "Untyped",
                   "Chaos", "Evil", "Good", "Lawful", "Light/Alignment", "Repair", "Rust")


def declared_sheet(stats: dict, engine: str, level: int | None = None, class_levels: dict | None = None) -> dict:
    """Sheet of a DECLARED-stats case (no build) for the spell path: ``sheet_from_benchmark`` plus what spells.py needs.

    Caster engines: the declared Spell Power / crit / crit damage (one tooltip row, e.g. Cold) is copied to every element, because a
    real rotation mixes elements while the tooltip shows one row [D; community-author-8's Electric/Force/Negative rows read 1158/1177/1206 power and 63/56/68 % crit against Cold 1243/63, src#gdoc-1f0i8awR]. ``caster_level`` = class levels + (level - 20) // 2 [D, one data point:
    Wizard 20 at level 36 reads 28 on the sheet, data/spells/groundtruth.json]; ``level`` is stored. Physical engines are unchanged."""
    sheet = sheet_from_benchmark(stats, engine)
    spec = ENGINES[engine]
    if spec["kind"] != "caster":
        return sheet
    v = sheet["values"]
    for key in ("spell_power", "spell_crit", "spell_crit_damage"):
        t = v.get(key)
        if isinstance(t, dict) and t:
            ref = (stats or {}).get(key)
            ref = ref if ref is not None else next(iter(t.values()))
            v[key] = {e: ref for e in _SPELL_ELEMENTS}
    lvl = int(level or 36)
    if class_levels is None:
        class_levels = _SPELLS_DECLARED.get(engine, ({},))[0]
    if class_levels:
        v["caster_level"] = {c: n + max(0, lvl - 20) // 2 for c, n in class_levels.items() if isinstance(n, (int, float))}
    v["level"] = lvl
    # Eldritch Blast declared in the case: dice and shot rate go to spells.py through the sheet keys it reads (guarded with .get on
    # its side, so these keys are inert until spells.py consumes them) [D: declared by the player, not derived from a build]
    st = stats or {}
    dice = st.get("eb_dice_override", st.get("eb_dice"))
    if isinstance(dice, (list, tuple)) and len(dice) == 2:
        dice = {"d8": dice[0], "d6": dice[1]}
    if isinstance(dice, dict) and (dice.get("d8") is not None or dice.get("d6") is not None):
        v["eb_dice_override"] = {"d8": int(dice.get("d8") or 0), "d6": int(dice.get("d6") or 0)}
        for k in ("essence", "imbue"):        # round 7: the declared essence (Utterdark: Evil blast) and imbue dice travel with the dice
            if dice.get(k) is not None:
                v["eb_dice_override"][k] = dice[k]
    for k in ("eb_spiritual_retribution", "spellcast_procs"):       # round 7: the post's own list (imbue dice among the EB inputs; on-spellcast procs of its gear)
        if st.get(k):
            v[k] = st[k]
    shots = st.get("eb_shots_per_s_override", st.get("eb_shots_per_s"))
    if isinstance(shots, (int, float)) and not isinstance(shots, bool) and shots > 0:
        v["eb_shots_per_s_override"] = float(shots)
    return sheet


#: Class levels, extra spells and owned feats/enhancements assumed for a declared-stats sheet (no build) per engine [D]: the minimum
#: that lets spells.py build a rotation. Moon Lance / Zero Degree Comet / Thunder Snow are the Archmage/Primal/Magus epic strikes of
#: the community-author-8 doc (data/spells/groundtruth.json uses the same list). The Arcane Trickster gets Master of Trickery (Magical Ambush at
#: 100 % instead of 50 % of Spell Power; the capstone of the max-DPS ATr docs and of b7f87373) and the Warlock Epic Pact Dice
#: (the declared 36 pact dice of community-author-22 cannot be reached without it).
_SPELLS_DECLARED = {
    "caster-cold": ({"Wizard": 20}, ["Moon Lance", "Zero Degree Comet", "Thunder Snow"], [], []),
    "caster": ({"Arcane Trickster": 20}, ["Arcane Initiate"], [], ["Master of Trickery"]),     # the ATr docs list Arcane Initiate in their rotation
    "dc-caster": ({"Wizard": 20}, [], [], []),
    "warlock-eb": ({"Warlock": 20}, [], ["Epic Pact Dice"], []),
}
