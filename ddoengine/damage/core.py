"""Shared building blocks: small numeric helpers (_f, _clamp, eff_ds), Reaper multipliers, AttackRates.xml cadences (attack_rates, base_apm),
the target model (_target, DR and vulnerability), weapon hits and hit rolls, alacrity, and the sheet-delta helpers.
Depends on params only.
"""
from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ET

from .params import ATTACK_RATES_XML, PARAMS


# --------------------------------------------------------------------------- petits utilitaires
def _f(x, default: float = 0.0) -> float:
    """float tolerant (None, chaine vide -> default)."""
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def eff_ds(raw: float) -> float:
    """Doublestrike / Doubleshot effectif depuis U81.4 [OFF] : min(DS,200) + 0,5 x max(0, DS-200), en %."""
    raw = max(0.0, _f(raw))
    return min(raw, 200.0) + 0.5 * max(0.0, raw - 200.0)


def eff_ds_model(raw: float, model: str = "u814_soft_200", *, handwraps: bool = False) -> float:
    """Effective main-hand Doublestrike / Doubleshot in percent under ``PARAMS['ds_model']`` (design D12).

    ``u814_soft_200``: ``eff_ds`` (code, U81.4 [OFF], level D). ``mainhand_cap_100``: DS above 100 % has no effect on the main hand
    (src#wiki-Doublestrike L16, page last modified 2026-02-14, Update 77, level C); handwraps are exempt from the cap."""
    if model == "mainhand_cap_100" and not handwraps:
        return min(100.0, max(0.0, _f(raw)))
    return eff_ds(raw)


def _vals(sheet: dict) -> dict:
    """Le dict `values` d'une StatSheet (ou la feuille elle-meme si elle est deja plate)."""
    if sheet is None:
        return {}
    return sheet["values"] if isinstance(sheet.get("values"), dict) else sheet


def _by_element(v, element: str | None) -> float:
    """Valeur d'un champ par element (dict) ou scalaire ; cle 'Universal' en repli."""
    if isinstance(v, dict):
        if element is not None and element in v:
            return _f(v[element])
        return _f(v.get("Universal", 0.0)) if element is not None else 0.0
    return _f(v)


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _pct_or_frac(x, limit: float = 1.0) -> float:
    """Fraction : une valeur > limit est lue en pourcent (ex. 25 -> 0,25 pour une DR)."""
    x = _f(x)
    return x / 100.0 if x > limit else x


# --------------------------------------------------------------------------- Reaper
def reaper_mult(s, content: str = "quests") -> float:
    """Multiplicateur de degats infliges au skull s : la table unique de ``ddoengine.reaper`` (1.0 si Reaper eteint, skull borne a 10)."""
    from .. import reaper
    return float(reaper.dmg_dealt(min(10, int(s or 0)), "raids" if content == "raids" else "quests"))


def local_reaper(s: int, content: str = "quests") -> float:
    """Ancien nom de ``reaper_mult`` (la table locale a ete supprimee : une seule source, ``reaper.py``)."""
    return reaper_mult(s, content)


# --------------------------------------------------------------------------- cadences (AttackRates.xml)
_FALLBACK_RATES = {"twoweaponfighting": {20: 98, 25: 100}, "twohandedfighting": {20: 104, 25: 110},
                   "swordandboard": {20: 100, 25: 104}, "singleweaponfighting": {20: 138, 25: 140},
                   "unarmed": {25: 113}}
_RATES_CACHE: dict | None = None
_STYLE_XML = {"twf": "twoweaponfighting", "thf": "twohandedfighting", "snb": "swordandboard",
              "swf": "singleweaponfighting", "handwraps": "unarmed"}


def attack_rates() -> dict:
    """{style normalise -> {BAB -> attaques/minute}} lu dans AttackRates.xml [E] (repli code si le fichier manque)."""
    global _RATES_CACHE
    if _RATES_CACHE is not None:
        return _RATES_CACHE
    rates: dict = {}
    try:
        for rate in ET.parse(ATTACK_RATES_XML).getroot().iter("Rate"):
            name = re.sub(r"\s+", "", rate.findtext("Style") or "").lower()
            apm = (rate.findtext("AttacksPerMinute") or "").split()
            rates[name] = {i: float(x) for i, x in enumerate(apm) if float(x) > 0}
    except (OSError, ET.ParseError, ValueError):
        rates = {}
    _RATES_CACHE = rates or {k: dict(v) for k, v in _FALLBACK_RATES.items()}
    return _RATES_CACHE


def base_apm(style: str, bab: float | None = 25) -> float:
    """APM de base d'un style de melee a un BAB donne (plus haut BAB tabule <= bab, sinon le plus bas) [E]."""
    table = attack_rates().get(_STYLE_XML[style]) or _FALLBACK_RATES[_STYLE_XML[style]]
    bab = 25 if bab is None else bab
    below = [b for b in table if b <= bab]
    return float(table[max(below)] if below else table[min(table)])


def ranged_base_apm(style: str, bab: float | None, P: dict) -> float:
    """Shots per minute of a ranged style before attack speed bonuses. A bow follows the Base Attack Bonus (``bow_apm_bab1`` at 1, ``ranged_apm`` at 25, straight
    line [D]) and gains the same number of shots at every bonus since Update 81.4 (``bow_81_4_factor``, stated at the cap); the other styles have one rate."""
    if style == "repeater":
        return float(P["repeater_apm"])
    top = float(P["ranged_apm"][style])
    if style != "bow":
        return top
    low = min(top, float(P["bow_apm_bab1"]))
    share = _clamp(((25.0 if bab is None else float(bab)) - 1.0) / 24.0, 0.0, 1.0)
    return low + (top - low) * share + (float(P["bow_81_4_factor"]) - 1.0) * top


# --------------------------------------------------------------------------- cible
_DR_ALIAS = {"slashing": "slash", "piercing": "pierce", "bludgeoning": "bludgeon", "adamantine": "adamantine"}


def _norm_bypass(items) -> set:
    """Lower-case damage-reduction bypass names with the Slashing / Piercing / Bludgeoning aliases folded."""
    out = set()
    for x in items or ():
        k = str(x).strip().lower()
        out.add(_DR_ALIAS.get(k, k))
    return out


def _weapon_dr_bypass(vals: dict) -> set:
    """DR bypass names of the weapon ``DRBypass`` list the sheet carries (``weapon_main.dr_bypass``, sheet ``dr_bypass``); empty = unknown."""
    w = vals.get("weapon_main") or {}
    return _norm_bypass(list(w.get("dr_bypass") or w.get("DRBypass") or []) + list(vals.get("dr_bypass") or []))


def vuln_from_hits(hits_per_s: float, P: dict | None = None) -> float:
    """Vulnerability bonus as a fraction from the stack-applying hit rate (design D8, wiki Vulnerability).

    Each stack is 1 % for ``vuln_stack_s`` = 3 s and at most 20 stack exist, so (Little's law) the mean stack count is
    ``min(20, 3 x h)`` and the bonus ``stacks / 100 <= 0.20`` (reached at h >= 6.67 per second) [M]."""
    cap = (P or {}).get("vuln_cap", PARAMS["vuln_cap"][0])
    st = (P or {}).get("vuln_stack_s", PARAMS["vuln_stack_s"][0])
    return min(cap * 100.0, st * max(0.0, _f(hits_per_s))) / 100.0


#: Vulnerability the BUILD applies to its target (round 7). ``trigger``: "crit" = one application per confirmed critical hit, "second" = once per second
#: while attacking, "bash" = per shield bash (``stacks`` per application; ``cooldown_by_rank`` = at most one application per that many seconds). The effect texts are
#: the Builder's own (E): data/ddobuilder/Output/DataFiles/EnhancementTrees/<file>. ``item`` = the enhancement name in a resolved build; ``stance`` = also needed.
#: Legendary Dust / Ash are NOT vulnerability: they lower the target's PRR / MRR (src#wiki-Legendary_Dust, Legendary_Ash.txt).
VULN_SOURCES = (
    {"item": "Divine Crusader: Bring Down Wrath", "trigger": "crit", "stacks": 1.0, "file": "DivineCrusader.tree.xml",
     "text": "Your weapon attacks apply a stack of Vulnerability and Armor Destruction on Critical Hits."},
    {"item": "Aasimar: Fallen Bond", "stance": "Aasimar: Ascendant Bond: Fallen", "trigger": "second", "stacks": 1.0, "file": "Aasimar.tree.xml",
     "text": "your melee weapon attacks add a stack of Vulnerability once per second (Ascendant Bond: Fallen stance)"},
    {"item": "Vanguard: Disorienting Smash", "trigger": "bash", "stacks": 2.5, "cooldown_by_rank": {1: 3.0, 2: 2.0, 3: 1.0}, "file": "Vanguard.tree.xml",
     "text": "When you shield bash, damaged enemies gain 1d4 stacks of Vulnerability. This can occur at most once every [3/2/1] second(s)."},
)


def owned_vuln_sources(build, sc: dict | None = None) -> list:
    """The VULN_SOURCES a build owns (enhancement or destiny item with ranks > 0, resolved; the stance too when the source needs one)."""
    if build is None:
        return []
    items: dict = {}
    for e in list(getattr(build, "enhancements", None) or []) + list(getattr(build, "destinies", None) or []):
        if e.get("item") and not e.get("unresolved") and (e.get("ranks") or 1) > 0:
            items[e["item"]] = max(items.get(e["item"], 0), int(e.get("ranks") or 1))
    stances = set(getattr(build, "stances", None) or []) | set((sc or {}).get("stances") or [])
    out = []
    for src in VULN_SOURCES:
        if src["item"] in items and (not src.get("stance") or src["stance"] in stances):
            out.append(dict(src, ranks=items[src["item"]]))
    return out


def build_vuln_rate(sources: list, r: dict, P: dict) -> tuple:
    """(stack-applying events per second, rows) of the owned vulnerability sources given a first physical pass ``r`` (hits per second, crit rate, bashes)."""
    d = r.get("details") or {}
    hits_s = _f(r.get("hits_per_s"))
    rows, total = [], 0.0
    for src in sources:
        if src["trigger"] == "crit":
            h = hits_s * _f(d.get("crit_p")) * _f(d.get("p_hit"), 0.95) * _f(d.get("p_confirm_eff"), P["p_confirm"]) * src["stacks"]
        elif src["trigger"] == "second":
            h = (1.0 if hits_s > 0 else 0.0) * src["stacks"]
        else:                                                   # bash
            ev_s = _f(d.get("bashes_min")) / 60.0
            cd = (src.get("cooldown_by_rank") or {}).get(min(3, src.get("ranks", 1)))
            if cd:
                ev_s = min(ev_s, 1.0 / cd)
            h = ev_s * src["stacks"]
        rows.append({"source": src["item"], "trigger": src["trigger"], "stacks_per_s": h})
        total += h
    return total, rows


def _target_dr(t: dict, vals: dict, P: dict, A: list) -> tuple:
    """Damage reduction of the target as a fraction, and whether the weapon's DRBypass list bypasses it: ``(dr, dr_bypassed)``."""
    drd = t.get("dr") if isinstance(t.get("dr"), dict) else None
    dr_raw = t.get("dr_frac")
    if dr_raw is None and drd and _f(drd.get("amount")) > 0:
        dr_raw = _f(drd.get("amount")) / max(1.0, P["dr_ref_hit"])
    dr = _clamp(_pct_or_frac(dr_raw), 0.0, 0.95)
    dr_bypassed = False
    if drd and dr > 0:
        hit = _norm_bypass(drd.get("bypass")) & _weapon_dr_bypass(vals)
        if hit:
            dr, dr_bypassed = 0.0, True
            A.append(f"Target DR bypassed by the weapon DRBypass list ({', '.join(sorted(hit))}) [M, wiki Damage_reduction]")
    return dr, dr_bypassed


def _sneak_fraction(sc: dict, t: dict, hf: float, P: dict):
    """Share of the time sneak attack is available: the scenario's value, else derived from helpless + stealth + flank baseline (D9)."""
    sneak_arg = sc.get("sneak_frac")
    if sneak_arg is None:          # engine loop 116: a profile that declares sneak_frac None (P_leveling) still reads the target's own value
        sneak_arg = t.get("sneak_frac")
    if sneak_arg is None:          # derived (D9): helpless + stealth + flank baseline; sneak_frac (0.5) x flank_default reproduces the old constant
        stealth = _f(sc.get("stealth_frac"), P["stealth_frac"])
        sneak_frac = min(1.0, hf + stealth + (1.0 - hf) * P["sneak_frac"] * P["sneak_flank_default"])
    else:
        sneak_frac = sneak_arg
    return sneak_frac


def _target_notes(A: list, hf: float, hb: float, fort: float, reduction: float, bypass: float, eff: float, dr: float, P: dict) -> None:
    """Assumption lines for the helpless, fortification and DR factors of the target."""
    if hf > 0:
        A.append(f"Target helpless {hf:.0%} of the time: bonus {hb:.0%} when helpless (mode '{P['helpless_mode']}', D)")
    if fort > 0:
        sneak_state = 'allowed' if eff < 100 or P['sneak_immunity_bypass'] else 'blocked (effective fortification >= 100)'
        A.append(f"target fortification {fort:.0f} - reduction {reduction:.0f} - bypass {bypass:.0f}: crit chance kept "
                 f"{_clamp(1 - eff / 100, 0, 1):.0%} [M wiki Fortification, target value D]; sneak "
                 f"{sneak_state} [M wiki Sneak_attack] (rule '{P['sneak_fort_rule']}')")
    if dr > 0:
        A.append(f"Target DR {dr:.0%} applied to weapon damage only (parameter dr_applies_to, M/D)")


def rr_factor(rr: float) -> float:
    """Share of damage kept by a resistance rating: 100/(100+RR) from 0 up; below 0 damage grows by |RR| %, factor 1 - RR/100 [E, wiki Physical Resistance Rating]."""
    return 100.0 / (100.0 + rr) if rr >= 0 else 1.0 - rr / 100.0


def _target(scenario: dict, vals: dict, P: dict, A: list) -> dict:
    """Facteurs de cible tires du scenario (DR, PRR/MRR, vulnerabilite, helpless, Reaper, fortification).

    Reads the normalised target of design 5.3.2 (``scenario.normalize_target``): ``dr {amount, kind, bypass}`` with the weapon
    ``DRBypass`` list, ``ac``, ``fortification`` / ``fortification_range`` / ``fort_reduction``, ``vuln`` (capped at +20 %), ``n_targets``;
    the legacy flat keys (``dr_frac``, ...) keep their meaning. New keys of the result only: ``ac``, ``dr_bypassed``, ``fort_eff``,
    ``fort_range``, ``n_targets``."""
    t = (scenario or {}).get("target") or {}
    prr, mrr = _f(t.get("prr")), _f(t.get("mrr"))
    dr, dr_bypassed = _target_dr(t, vals, P, A)
    vuln = _clamp(max(0.0, _pct_or_frac(t.get("vuln", t.get("vulnerability")), 1.0)), 0.0, P["vuln_cap"])
    hf = _clamp(_pct_or_frac(t.get("helpless_frac")), 0.0, 1.0)
    sheet_h = _f(vals.get("helpless_damage")) / 100.0
    base_h = P["helpless_base"]
    hb = {"max": max(base_h, sheet_h), "add": base_h + sheet_h, "sheet": sheet_h}[P["helpless_mode"]] + P["helpless_p_crit"]
    skull = int((scenario or {}).get("skull") or 0)
    content = (scenario or {}).get("content") or "quests"
    fort = max(0.0, _f(t.get("fortification")))
    bypass = max(0.0, _f(vals.get("fort_bypass")))
    reduction = max(0.0, _f(t.get("fort_reduction")))
    eff = fort - reduction - bypass
    sc = scenario or {}
    sneak_frac = _sneak_fraction(sc, t, hf, P)
    n_sc, n_tg = sc.get("n_targets"), t.get("n_targets")
    n_t = max(1, int(n_sc if n_sc and n_sc > 1 else (n_tg or n_sc or 1)))   # engine loop 116: the profile default 1 (P_leveling) must not hide a target-level count
    rng = t.get("fortification_range")
    fort_range = [float(rng[0]), float(rng[1])] if isinstance(rng, (list, tuple)) and len(rng) == 2 else None
    _target_notes(A, hf, hb, fort, reduction, bypass, eff, dr, P)
    p_sneak = _clamp(1.0 - eff / 100.0, 0.0, 1.0) if P["sneak_fort_rule"] == "linear" else (0.0 if eff >= 100.0 else 1.0)
    applied: dict = {}
    imm, res = _target_typed(t, A, P, applied)
    if "sneak" in imm and not P["sneak_immunity_bypass"]:
        p_sneak = 0.0                                  # declared sneak immunity and the fortification gate are one rule: either blocks [E, wiki Sneak_attack]
    p_fort = _clamp(1.0 - eff / 100.0, 0.0, 1.0)
    if "crit" in imm:
        p_fort = 0.0                                   # critical-hit immunity: no crit multiplier, and (see _hit_rule) no on-crit rider [E, wiki Critical_hit immunity]
    if P["sneak_immunity_bypass"]:
        p_sneak = 1.0
    ac = t.get("ac")
    return {"prr": prr, "mrr": mrr, "prr_f": rr_factor(prr), "mrr_f": rr_factor(mrr), "dr": dr,
            "glob": (1.0 + vuln) * (1.0 + hf * hb) * reaper_mult(skull, content),
            "p_fort": p_fort, "immunities": imm, "resistances": res, "crit_immune": "crit" in imm,
            "implied_immunities": implied_immunities(t), "negative_bypass": "negative" in applied, "immunity_bypass": applied,
            "p_sneak": p_sneak, "sneak_frac": _clamp(_f(sneak_frac), 0.0, 1.0),
            "skull": skull, "fight_s": max(1.0, _f((scenario or {}).get("fight_s"), 30.0)), "vuln": vuln,
            "helpless_frac": hf, "helpless_bonus": hb,
            "ac": (float(ac) if ac is not None else None), "dr_bypassed": dr_bypassed, "fort_eff": eff, "fort_range": fort_range,
            "n_targets": n_t, "range_m": sc.get("range_m"), "p_hit_mode": sc.get("p_hit_mode"),
            "boss": bool(t.get("boss")), "enemy_types": list(t.get("enemy_types") or []),   # read by procs.condition_met ("to Bosses", EnemyType)
            "missing_weapon": sc.get("missing_weapon") or "ref"}


#: Damage-type groups a scenario resistance can name: 'physical' covers the three weapon types (wiki Damage_type) [M, 2026-12-06].
_PHYSICAL_TYPES = frozenset({"slashing", "piercing", "bludgeoning", "physical"})


#: Typed immunities a creature type implies. Undead: Negative energy HEALS them (priced as 0 damage, the healing is not subtracted) unless the
#: attacker's Pale Master Unholy Avatar has stripped it [M, DDO forums: data/forum threads 7947 "Unholy Avatar, what makes it work?" 2024-10,
#: 17555 2025-03 ("you need an Unholy Avatar to make undead enemies vulnerable"), 22521 2025-09 ("Unholy Avatar is our ersatz immunity strip")].
CREATURE_IMMUNITIES = {"undead": ("negative",)}
#: Unholy Avatar (Wizard_PaleMaster.tree.xml, PaleUnholyAvatar, Tier 4: "When you strike an Undead with a damage-dealing Negative Energy Spell, it leaves
#: a lingering weakness to Negative Energy that bypasses an Undead's natural resistance to Negative Energy. Only works while in a Shroud form." [E text]).
#: Strip length 20 s (forum build guides 624 / 652, 2024-11) or 30 s (tooltip quoted in thread 7947, 2024-02): an interval [D]. The first damaging
#: hit heals before the strip (thread 7947, 2024-10), except Chill Touch [D]. Triggers: Pale Master SLAs, Negative Energy Burst, Enervation, Shadow
#: dragon breath; NOT alchemist spells, death auras or Gloomspear (thread 7947) [D]. Once stripped, other Negative damage bypasses too (thread 7947,
#: an alchemist's negative potions after a Negative Energy Burst) [D].
UNHOLY_AVATAR = {"internal": "PaleUnholyAvatar", "strip_s": (20.0, 30.0), "first_hit_heals": True, "first_hit_exception": "Chill Touch",
                 "triggers": "a damage-dealing Negative Energy spell of the Wizard (Pale Master SLAs, Negative Energy Burst, Enervation, Shadow dragon breath)",
                 "not_triggers": "alchemist spells, death auras, Gloomspear (Magus of the Eclipse)", "level": "D"}


def unholy_avatar(build) -> dict:
    """State of Pale Master Unholy Avatar for ``build``: ``owned`` (the enhancement), ``shroud_owned`` (a Pale Shroud core: the strip only works in a
    Shroud form, and a Pale Master who bought the strip plays in one: assumption D), ``active`` (both), plus the rule constants of :data:`UNHOLY_AVATAR`."""
    owned = shroud = False
    for e in getattr(build, "enhancements", None) or []:
        if e.get("unresolved"):
            continue
        if e.get("internal") == UNHOLY_AVATAR["internal"] or str(e.get("item") or "").endswith("Unholy Avatar"):
            owned = True
        if e.get("tree") == "Pale Master" and "Shroud" in str(e.get("selection") or "") and "Shroud" in str(e.get("item") or ""):
            shroud = True
    return dict(UNHOLY_AVATAR, owned=owned, shroud_owned=shroud, active=owned and shroud)


#: Spellings of an element a scenario or a feat name can use, mapped to the engine's damage-type key (procs._damage_type and imbues.json say
#: 'electric' and 'negative'; the Piercing feats say Electricity and Negativity) [E vocabulary, 2026-12-06].
ELEMENT_ALIASES = {"electricity": "electric", "lightning": "electric", "negativity": "negative", "negative energy": "negative"}
#: Piercing <element> feats (Feats.xml): "An enchantment that neutralizes immunity or absorption for this damage type on your target for 15 seconds.
#: This does not affect resistance flat reductions. Duration 8 seconds. Cost: 2 Spell points Cooldown: 2 seconds" (requires Magical Training); Epic
#: Piercing <element>: "on your target and enemies near them for 20 seconds" (requires the feat, level 21) [E text]. Key = engine damage type.
PIERCING_FEATS = {"acid": "Acid", "cold": "Cold", "electric": "Electricity", "fire": "Fire", "negative": "Negativity", "poison": "Poison"}
#: The click: 2 SP, 2 s cooldown [E]; it takes one action slot (forum: Unholy Avatar "saves a global cooldown on Piercing Negativity", thread 29588
#: 2026-07-27) [D]. Duration of the single-target feat: the text says both 15 s and "Duration 8 seconds": an interval, point 15 (the sentence of the
#: effect; the epic text agrees with itself at 20) [D]. The epic radius is not documented: every target of an area term is covered [D]. Forum
#: (data/forum threads 22521, 29588, 31893, 2026) confirms spells land on immune targets; one ki-bolt report did not (thread 30212, 2026-08, called a
#: bug by the developers) [M]. It neutralizes percentage absorption (the scenario's resistances) but not flat resistance nor Deathward's 50 % [M].
PIERCING = {"sp_cost": 2.0, "cooldown_s": 2.0, "duration_s": 15.0, "duration_range_s": (8.0, 15.0), "epic_duration_s": 20.0, "level": "D"}


def norm_type(x) -> str:
    """Engine damage-type key of a type / immunity name (lower case, :data:`ELEMENT_ALIASES` applied)."""
    k = str(x or "").strip().lower()
    return ELEMENT_ALIASES.get(k, k)


def implied_immunities(t: dict) -> dict:
    """``{immunity: creature type}`` the target's ``enemy_types`` imply (:data:`CREATURE_IMMUNITIES`)."""
    out = {}
    for ty in t.get("enemy_types") or ():
        for imm in CREATURE_IMMUNITIES.get(str(ty).strip().lower(), ()):
            out.setdefault(imm, str(ty).strip().lower())
    return out


def piercing_owned(build) -> dict:
    """``{element: 'epic' | 'base'}`` of the Piercing <element> feats ``build`` owns (unresolved feats ignored; the epic one wins)."""
    names = {str(f.get("name") or "") for f in (getattr(build, "feats", None) or []) if not f.get("unresolved")}
    out = {}
    for el, word in PIERCING_FEATS.items():
        if f"Epic Piercing {word}" in names:
            out[el] = "epic"
        elif f"Piercing {word}" in names:
            out[el] = "base"
    return out


def bypass_source(el: str, kind: str) -> dict:
    """Description of one immunity bypass: ``source`` ('unholy_avatar', 'piercing', 'piercing_epic' or 'forced'), ``aoe`` (every target of an area
    term is covered), ``click`` (None, or the Piercing click charged to the rotation: SP, cooldown, duration point and range, level)."""
    if kind == "unholy_avatar":
        return {"element": el, "source": kind, "aoe": True, "click": None, "level": UNHOLY_AVATAR["level"]}
    if kind in ("epic", "base"):
        epic = kind == "epic"
        dur = PIERCING["epic_duration_s"] if epic else PIERCING["duration_s"]
        rng = (dur, dur) if epic else tuple(PIERCING["duration_range_s"])
        name = ("Epic " if epic else "") + f"Piercing {PIERCING_FEATS[el]}"
        return {"element": el, "source": "piercing_epic" if epic else "piercing", "feat": name, "aoe": epic,
                "click": {"sp_cost": PIERCING["sp_cost"], "cooldown_s": PIERCING["cooldown_s"], "duration_s": dur, "duration_range_s": list(rng),
                          "action_slot": True, "level": "E" if epic else "D"}, "level": "M"}
    return {"element": el, "source": "forced", "aoe": True, "click": None, "level": "D"}


def target_typed_raw(t: dict) -> tuple:
    """``(immunities set, implied {immunity: creature type}, stated set, resistances {type: fraction})`` before any bypass, types normalised."""
    stated = {norm_type(i) for i in (t.get("immunities") or [])}
    implied = implied_immunities(t)
    res = {norm_type(k): _clamp(_f(v), -100.0, 100.0) / 100.0 for k, v in (t.get("resistances") or {}).items()}
    return stated | set(implied), implied, stated, res


def bypass_relevant(t: dict, el: str, kind: str) -> bool:
    """True when a bypass of ``el`` of that kind would change the target: Piercing strips a stated or implied immunity and a positive absorption;
    Unholy Avatar only the undead's implied Negative immunity."""
    imm, implied, stated, res = target_typed_raw(t)
    if kind == "unholy_avatar":
        return el == "negative" and "negative" in implied and "negative" not in stated
    return el in imm or res.get(el, 0.0) > 0.0


def _bypass_map(P: dict | None) -> dict:
    """``{element: source dict}`` of the bypasses in force: ``P['immunity_bypass']`` (dict, as resolved by evaluate, or a list of elements) plus
    Unholy Avatar's Negative strip when ``P['negative_immunity_bypass']``."""
    P = P or {}
    raw = P.get("immunity_bypass")
    out = {}
    if isinstance(raw, dict):
        out = {norm_type(k): (v if isinstance(v, dict) else bypass_source(norm_type(k), "forced")) for k, v in raw.items()}
    elif isinstance(raw, (list, tuple, set)):
        out = {norm_type(k): bypass_source(norm_type(k), "forced") for k in raw}
    if P.get("negative_immunity_bypass") and "negative" not in out:
        out["negative"] = bypass_source("negative", "unholy_avatar")
    return out


def _target_typed(t: dict, A: list, P: dict | None = None, applied: dict | None = None) -> tuple:
    """``(immunities, resistances)`` of the target: sorted lower-case tuple / ``{type: fraction}``; both empty (and no note) when the scenario states none.
    The immunities a creature type implies are added (undead: negative). A bypass in force (:func:`_bypass_map`) removes its element: Unholy Avatar
    only the undead's implied Negative immunity, a Piercing feat any immunity of its element and a positive absorption (resistance) of it. ``applied``
    (optional dict) receives ``{element: source}`` of the bypasses that changed something."""
    imm_set, implied, stated, res = target_typed_raw(t)
    for el, src in _bypass_map(P).items():
        if src["source"] == "unholy_avatar":
            if el in implied and el not in stated:
                imm_set.discard(el)
                if applied is not None:
                    applied[el] = src
                A.append("Undead target: Negative energy would heal it, but the build's Pale Master Unholy Avatar strips that (owned with a Pale Shroud; "
                         "strip 20 to 30 s, the first damaging hit heals) [E text, D strip length, DDO forums 2024-2025]")
            continue
        hit = el in imm_set or res.get(el, 0.0) > 0.0
        if not hit:
            continue
        imm_set.discard(el)
        if res.get(el, 0.0) > 0.0:
            res[el] = 0.0                              # absorption neutralised; a negative value (vulnerability) is kept
        if applied is not None:
            applied[el] = src
        if src["source"] == "forced":
            A.append(f"Target {el} immunity / absorption bypassed (parameter immunity_bypass) [D]")
        else:
            c = src["click"]
            A.append(f"Target {el} immunity / absorption neutralised by {src['feat']} ({'target and nearby enemies' if src['aoe'] else 'the clicked target only'}; "
                     f"one click of {c['sp_cost']:g} SP every {c['duration_s']:g} s, range {c['duration_range_s'][0]:g}-{c['duration_range_s'][1]:g} s) "
                     "[E text, M scope: forum 2026 confirms spells, one ki-bolt report did not]")
    if implied.get("negative") and "negative" in imm_set:
        A.append("Undead target: Negative energy heals it, priced as 0 damage (no Unholy Avatar strip, no Piercing Negativity) [M, DDO forums 2024-2025]")
    imm = tuple(sorted(imm_set))
    if imm or res:
        A.append(f"Target typed defences (scenario): immune to {sorted(imm) or 'nothing'}, resistances {({k: f'{v:.0%}' for k, v in sorted(res.items())}) or 'none'}; "
                 "'sneak' blocks sneak, 'crit' removes crit multiplier and on-crit riders, an element zeroes that element's imbue / proc damage [M, scenario target keys]")
    return imm, res


def type_factor(tgt: dict, damage_type) -> float:
    """Multiplier of one typed rider / proc / imbue against the target: 0 when immune, ``1 - resistance`` otherwise (1.0 when the target states nothing
    or the type is unknown). A resistance on 'physical' covers slashing, piercing and bludgeoning."""
    imm, res = tgt.get("immunities") or (), tgt.get("resistances") or {}
    if not (imm or res) or not damage_type:
        return 1.0
    ty = norm_type(damage_type)
    keys = {ty} | ({"physical"} if ty in _PHYSICAL_TYPES else set())
    if keys & set(imm):
        return 0.0
    r = [res[k] for k in keys if k in res]
    return max(0.0, 1.0 - max(r)) if r else 1.0


def _dr_factor(tgt: dict, P: dict, term: str) -> float:
    """1 - DR si le terme est soumis a la DR (parametre dr_applies_to), sinon 1."""
    return 1.0 - tgt["dr"] if term in P["dr_applies_to"] else 1.0


# --------------------------------------------------------------------------- arme et coup
def _weapon(w: dict | None, fallback: dict | None, *, P: dict | None = None) -> dict:
    """Arme normalisee {n, s, w, bonus, F, mult, m1920, group, style, name} (defauts critique 19-20 x2 / x3).

    Round 7 (D1): ``bd`` = the dice bonus (sheet ``weapon['dice_bonus']``, the +3 of ``[1d8+3]``) when ``PARAMS['dice_bonus_in_w']`` is on and the key
    exists, else 0; ``bonus`` is then the FLAT part (``damage_bonus - bd`` because stats.py puts the dice bonus into damage_bonus today). With ``bd`` = 0
    the dict is the old one. ``ab`` = the weapon attack bonus (None when absent) and ``dr_bypass`` the DRBypass names."""
    w = w or fallback or {}
    mult = _f(w.get("crit_mult"), 2.0)
    flat = _f(w.get("damage_bonus"))
    bd = 0.0
    PP = P or {}
    if w.get("dice_bonus") is not None and PP.get("dice_bonus_in_w", PARAMS["dice_bonus_in_w"][0]):
        bd = _f(w.get("dice_bonus"))
        if PP.get("dice_bonus_in_damage_bonus", PARAMS["dice_bonus_in_damage_bonus"][0]) and not w.get("damage_bonus_excludes_dice"):
            flat -= bd
    return {"n": _f(w.get("dice_n"), 1.0), "s": _f(w.get("dice_s"), 6.0), "w": _f(w.get("w"), 1.0),
            "bonus": flat, "bd": bd, "F": _f(w.get("crit_faces"), 2.0), "mult": mult,
            "cb": (_f(w.get("crit_damage_bonus")) if w.get("crit_damage_bonus") is not None else None),
            "m1920": _f(w.get("crit_mult_1920"), mult + 1.0), "group": w.get("group") or "", "style": w.get("style") or "",
            "name": w.get("name") or "", "ab": (_f(w.get("attack_bonus")) if w.get("attack_bonus") is not None else None)}


def weapon_hit(w: dict, power: float, pct_phys: float = 0.0, seeker: float = 0.0, p_crit_active: float = 1.0, *,
               n_nt_hit: float | None = None) -> tuple:
    """Degat moyen d'un coup qui touche (formules-degats §3.1/§10) : renvoie (hit_moyen, degat_normal_scale).

    scaled = ((n(s+1)/2 + bd) W + bonus)(1+P/100)(1+pct_phys/100) ; F faces critiques dont 2 (19-20) avec m1920 ;
    le Seeker s'ajoute aux seuls critiques, hors Power ; p_crit_active x confirmation module la part critique.
    ``bd`` (dice bonus inside [W], design D1) is 0 unless ``_weapon`` set it, which reproduces the old formula.
    ``n_nt_hit`` (design D4, keyword-only): number of non-threat faces (of the 19 - F that can hit) that beat the target AC; None = all of them
    (the old rule: every face but the natural 1 hits). The result is then the mean damage per ATTACK ROLL (misses count 0) instead of per hit
    roll of an unarmoured target.
    """
    scaled = ((w["n"] * (w["s"] + 1) / 2 + w.get("bd", 0.0)) * w["w"] + w["bonus"]) * (1 + power / 100) * (1 + pct_phys / 100)
    faces = _clamp(w["F"], 0.0, 19.0)
    f1920, fother, noncrit = min(2.0, faces), max(0.0, faces - 2.0), 19.0 - faces
    if n_nt_hit is not None:
        noncrit = _clamp(n_nt_hit, 0.0, noncrit)
    pc = _clamp(p_crit_active, 0.0, 1.0)
    crit_base = scaled + seeker
    if w.get("cb") is not None:                    # Round 7: the sheet prints a crit flat bonus apart from the on-hit one (+102 against +80), a weapon-line fact [E]
        crit_base = ((w["n"] * (w["s"] + 1) / 2 + w.get("bd", 0.0)) * w["w"] + w["cb"]) * (1 + power / 100) * (1 + pct_phys / 100) + seeker
    hit = (noncrit / 20) * scaled \
        + (fother / 20) * (pc * crit_base * w["mult"] + (1 - pc) * scaled) \
        + (f1920 / 20) * (pc * crit_base * w["m1920"] + (1 - pc) * scaled)
    return hit, scaled


def hit_rolls(w: dict, ac: float | None, P: dict, *, confirm_bonus: float = 0.0, mode: str | None = None) -> dict:
    """Threat-face hit rule and confirmation roll (design D4, wiki Critical_hit) for one weapon.

    A threat face is an automatic hit; the other faces 2 .. 20 - n_thr beat the AC when ``face + attack_bonus >= AC`` and a natural 1 always misses.
    With ``d = AC - attack_bonus``: ``n_nt_hit = clamp(20 - n_thr - max(2, d) + 1, 0, 19 - n_thr)`` and ``P_hit = (n_thr + n_nt_hit) / 20``
    (in [n_thr/20, 0.95]). Confirmation is a second attack roll, ``p_confirm = clamp((21 - (d - confirm_bonus)) / 20, 0, 0.95)`` (a natural 1
    fails; ``confirm_nat20_auto`` lets a natural 20 succeed: ceiling 1.0 for that face). Returns ``{"mode", "n_thr", "n_nt_hit", "p_hit",
    "p_confirm"}``; ``mode`` is ``"const"`` (old single multiplier) when the target has no ``ac``, the weapon no attack bonus or ``mode`` / ``hit_model`` is ``"const"``."""
    n_thr = int(round(_clamp(w["F"], 0.0, 19.0)))
    if ac is None or w.get("ab") is None or (mode or P["hit_model"]) == "const":
        return {"mode": "const", "n_thr": n_thr, "n_nt_hit": None, "p_hit": 19.0 / 20.0, "p_confirm": None}
    d = float(ac) - float(w["ab"]) - _f(P.get("attack_bonus_extra"))
    n_nt = _clamp(20 - n_thr - max(2.0, d) + 1, 0.0, 19.0 - n_thr)
    p_hit = (n_thr + n_nt) / 20.0
    pc = _clamp((21.0 - (d - confirm_bonus)) / 20.0, 0.0, 0.95)
    if P["confirm_nat20_auto"]:
        pc = _clamp(pc + 0.05, 0.0, 1.0)
    return {"mode": "ac", "n_thr": n_thr, "n_nt_hit": n_nt, "p_hit": p_hit, "p_confirm": pc}


_ALAC_KIND = {"bow": "bow", "crossbow": "crossbow", "repeater": "repeater", "thrower": "thrown"}


def _alacrity(vals: dict, P: dict, engine: str, A: list) -> float:
    """Alacrite effective en % : types additionnes (wiki) ; plafond passif facultatif ; effet reduit a distance.

    Round 7 (design D2, S3): with the sheet key ``alacrity_by_class`` (signed, unclamped) the family value is
    ``all + (melee | ranged + weapon class)`` plus ``haste_pct`` of the family (excluded from spells and Eldritch Blast, which never call
    this function) plus the SWF feat alacrity when ``swf_alacrity`` is on; the thrown bonus is cut at ``thrown_alacrity_ceiling`` (75 %) BEFORE the
    0.83 effect; the FINAL sum is floored at ``alacrity_floor`` (Patience -10 is kept) and ``ranged_alacrity_effect`` then applies. Without the
    dict the legacy scalar rule is unchanged (negative values clamp to 0)."""
    abc = vals.get("alacrity_by_class")
    ranged = engine in ("bow", "repeater", "crossbow", "thrower")
    if isinstance(abc, dict):
        fam = "ranged" if ranged else "melee"
        a = _f(abc.get("all")) + _f(abc.get(fam))
        if ranged:
            kind = _ALAC_KIND.get(engine)
            a += _f(abc.get(kind)) if kind else 0.0
            if engine == "thrower" and P["thrown_alacrity_ceiling"] is not None and a > P["thrown_alacrity_ceiling"]:
                A.append(f"Thrown speed {a:.0f} % cut at {P['thrown_alacrity_ceiling']:g} % (wiki Attack_speed: 42 throws per 30 s from 75 %) [M]")
                a = float(P["thrown_alacrity_ceiling"])
        if P["haste_in_alacrity"]:
            a += _f((vals.get("haste_pct") or {}).get(fam)) if isinstance(vals.get("haste_pct"), dict) else 0.0
        if engine == "swf" and P["swf_alacrity"] and vals.get("alacrity_swf_applied"):
            A.append("SWF feat alacrity already in the sheet's melee bucket (alacrity_swf_applied): not added again")    # engine loop 125
        elif engine == "swf" and P["swf_alacrity"]:
            swf = vals.get("alacrity_swf", abc.get("swf"))     # engine loop 116: stats exports the sheet key alacrity_swf, not a class bucket
            a += _f(swf) if swf is not None else P["swf_alacrity_pct"]
            A.append("SWF feat alacrity applied (swf_alacrity on, level D: may double count the AttackRates.xml SWF rate)")
        a = max(_f(P["alacrity_floor"], -50.0), a)
    else:
        a = vals.get("alacrity", 0.0)
        if isinstance(a, dict):
            kind = "ranged" if ranged else "melee"
            a = a[kind] if kind in a else sum(_f(x) for x in a.values())
        a = max(0.0, _f(a))
    if P["alacrity_passive_cap"] is not None and a > P["alacrity_passive_cap"]:
        a = P["alacrity_passive_cap"]
        A.append(f"Alacrity capped at {a:.0f} % (alacrity_passive_cap)")
    return a * P["ranged_alacrity_effect"].get(engine, 1.0)


def _numeric_delta(a, b):
    """``a - b`` for numbers and (recursively) dicts of numbers; None where the two are not comparable (strings, lists, booleans)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        d = a - b
        return d if abs(d) > 1e-12 else None
    if isinstance(a, dict) and isinstance(b, dict):
        out = {}
        for k in a:
            if k in b:
                d = _numeric_delta(a[k], b[k])
                if d is not None:
                    out[k] = d
        k = "crit_mult_no_weapon"                  # exported only when not zero: absent means 0, so a stance that brings it is not lost
        if (k in a) != (k in b):
            out[k] = _f(a.get(k)) - _f(b.get(k))
        return out or None
    return None


def _apply_delta(vals: dict, delta: dict) -> dict:
    """Copy of ``vals`` with a numeric delta added (nested dicts add key by key, dotted keys such as ``'alacrity_by_class.melee'`` address a nested number).

    Copy on write: only the dicts on the path of a written key are copied (``copy.copy``, same type and key order); every other
    value is shared with ``vals``, which is never modified (it used to be a deep copy of the whole sheet values per stance candidate)."""
    out = copy.copy(vals)
    owned = {id(out)}                     # dicts already private to ``out``

    def child(dst, key):
        sub = dst.get(key)
        if not isinstance(sub, dict):
            sub = dst[key] = {}
            owned.add(id(sub))
        elif id(sub) not in owned:
            sub = dst[key] = copy.copy(sub)
            owned.add(id(sub))
        return sub

    def add(dst, key, d):
        if isinstance(d, dict):
            sub = child(dst, key)
            for k2, d2 in d.items():
                add(sub, k2, d2)
        else:
            dst[key] = _f(dst.get(key)) + d
    for k, d in (delta or {}).items():
        parts = k.split(".")
        dst = out
        for part in parts[:-1]:
            dst = child(dst, part)
        add(dst, parts[-1], d)
    return out


def _g(obj, name: str, default=None):
    """Lecture tolerante dict/objet (Build est un dataclass, mais un dict marche aussi)."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)
