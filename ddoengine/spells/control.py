"""Declared DC / control axis of a caster (2026-12-08, audit id dc-value-unpriced): what the save-or-die and save-or-disable spells of a build land.

``control_axis(build, sheet, scenario)`` lists every owned spell or SLA whose effect is a saving throw of the target (instakill, hold, daze, stun, dominate,
blind...) with its spell DC, the target's save, the chance the save fails, the effect and the casts per minute, and sums the expected kills and disables per
minute. It is ADDITIVE: it reads the tables and the sheet, never calls ``spell_rotation`` and moves no DPS (rules.json ``exclude_dps`` keeps the death spells out
of the damage rotation on purpose). Depends on params, tables, spellbook, formula, options.

Sources of the list: Spells.xml save types (``spells.json`` ``save.type``: Death, Low HD Death, Stun, Daze, Negate / Negates on a status effect) for the spells the
tables hold, and ``CONTROL_DECLARED`` (D: the spell is an SLA row of ``slas.json`` that Spells.xml does not describe, its save from the tabletop spell) for the rest.
The chance is ``_p_fail`` (the row's own DC against the save bonus of the target, d20 rule E, clamped by ``p_floor`` / ``p_cap``, 5 %..95 % by default); when the scenario
has no level to source a save from, the R10 reference ``mob_save`` (a copy of ``gearopt.base``, DC_SAVE_R10, level C) is used. Every number carries a level (E / M / C / D).
"""
from __future__ import annotations

import re
from .params import _defaults
from .tables import rules, tables
from .spellbook import (_cooldown, _enhancement_names, _sp_cost, cooldown_source, known_spells, known_spells_coverage, owned_spells)
from .formula import _mob_saves, _skull, _sourced_saves, cast_time_s, monsters as _monsters
from .options import _hit_count, sp_cost_reduction, sp_pool

#: Parameters of the axis, all local (PARAMS is left alone so that no spell price moves): value, level, source.
CONTROL_PARAMS = {
    "death_immune_frac": (0.0, "D", "share of targets immune to death effects (undead, constructs, Reaper bosses with a death ward); 0 = every target can die: no source "
                                    "gives the share of the content, set it from the quest list you play (2026-12-08)"),
    "boss_death_immune": (1.0, "M", "1 = a death effect never lands on a boss target (scenario target 'boss'); several independent players state it (forum thread 10532 post 114059, "
                                    "2024-04-03: instant kills work on 'pretty much anything without death ward or orange/red/purple named bosses'; thread 15123 posts 186313 / 186384, "
                                    "2024-10-28: 'your insta/cc doesn't work on bosses', 'useless against bosses and deathblocked mobs'; thread 16001 post 198835, 2024-12-17: 'champions with "
                                    "deathblock, mobs with deathward, and all kinds of bosses' cannot be instakilled; thread 15673 post 201534, 2025-01-01: 'non-death-warded non-boss mob'); "
                                    "no official page states it, so M, not E; set 0 to count kills on a boss (engine loop 16, 2026-12-11)"),
    "pwk_hp_threshold": (1e12, "D", "ASSUMED no cap: Power Word: Kill kills a target with at most this many hit points; 1e12 = no threshold (a finite stand-in: the params are serialised to JSON). No DDO source states a cap, and none states there is none (absence of a figure is level D, not M), so the kill count is an UPPER BOUND, all the more as Spell Resistance is not modelled. No DDO source gives one: Spells.xml 'A single word causes the "
                                            "death of a single enemy with no saving throw allowed', ddocompendium.com/w/Power_Word:_Kill (edited 2026-10-21) 'A single word of power is "
                                            "uttered, instantly killing a target creature', no HP line; players use it on mobs 'stubbornly resisting my other spells' (thread 22521 post "
                                            "308594, 2025-09-04) and list it with the other instakills. The tabletop 100 hp (3.5 SRD) the engine used (level D) is dropped; Spell "
                                            "Resistance (page: 'Yes') is not modelled. Set a number to model a cap (engine loop 16, 2026-12-11; level lowered M -> D by the review, 2026-12-11)"),
    "kill_equivalent": (0.0, "D", "1 = also report kill_equivalent_dps = kills_per_min / 60 x the HP of the trash mob; opt-in, read by no score (2026-12-08)"),
    "p_floor": (0.05, "E", "a natural 1 always fails the save (d20 rule; DDO: the Shadowdancer 'The Darkest Luck' text 'No auto-fail Reflex saving throws on a roll of 1', forum thread 1036 post 9288 quoting ddowiki; "
                          "for a monster's save this is the same rule by symmetry, no page states it separately, 2026-12-11)"),
    "p_cap": (0.95, "E", "a natural 20 always succeeds (d20 rule; DDO monsters: thread 10228 post 108333, 2024-03-26, 'a monster [can] roll a nat 20 on one of them and not die', M, 2026-12-11)"),
    "window_s": (60.0, "D", "casts per minute are read over 60 s, SP regeneration of the window = PARAMS sp_regen_per_s"),
}

#: Spells without a usable save in Spells.xml: name -> save kind, effect, school, area, second save (kills only after both fail), source. [D] the save comes from the
#: tabletop spell the DDO spell is named after (SRD); the effect label from the SLA name. Nothing here prices a damage.
CONTROL_DECLARED = {
    "Hold Person": {"versus": "Will", "effect": "hold", "school": "Enchantment"},
    "Hold Monster": {"versus": "Will", "effect": "hold", "school": "Enchantment"},
    "Mass Hold": {"versus": "Will", "effect": "hold", "school": "Enchantment", "aoe": True},
    "Dominate Person": {"versus": "Will", "effect": "dominate", "school": "Enchantment"},
    "Dominate Animal": {"versus": "Will", "effect": "dominate", "school": "Enchantment"},
    "Otto's Resistible Dance": {"versus": "Will", "effect": "dance", "school": "Enchantment"},
    "Blindness": {"versus": "Fortitude", "effect": "blind", "school": "Necromancy"},
    "Illusory Symbol of Stunning": {"versus": "Fortitude", "effect": "stun", "school": "Illusion", "aoe": True},
    "Weird": {"versus": "Will", "effect": "instakill", "school": "Illusion", "second": "Fortitude", "aoe": True},
    "Wail of the Banshee": {"versus": "Fortitude", "effect": "instakill", "school": "Necromancy", "aoe": True},
    "Circle of Death": {"versus": "Fortitude", "effect": "instakill", "school": "Necromancy", "aoe": True},
    "Implosion": {"versus": "Fortitude", "effect": "instakill", "school": "Evocation"},
    "Power Word: Stun": {"versus": None, "effect": "stun", "school": "Enchantment"},
    "Power Word: Kill": {"versus": None, "effect": "instakill", "school": "Enchantment"},
}
_DECLARED_SRC = "[D] tabletop save of the spell the DDO spell is named after; Spells.xml carries no save for it, 2026-12-08"

#: Save types of Spells.xml that are a status or a death, not a damage reduction (``formula._halves_on_save``): regex on the type -> effect.
_XML_EFFECT = ((r"low hd", "low_hd_death"), (r"death", "instakill"), (r"stun", "stun"), (r"daze", "daze"), (r"blind", "blind"), (r"slow", "slow"), (r"knockdown", "knockdown"))
#: Spells of Spells.xml whose save type is a damage Negate (Niac's, Inflict Wounds, Flaming Sphere...): not control. Control among the plain Negate / Negates saves:
_XML_NEGATE_CONTROL = {"Phantasmal Killer": ("instakill", "Fortitude")}      # Will disbelieves; a failed Will then a failed Fortitude kills (Spells.xml text)
#: Effects counted as a disable in ``disables_per_min`` (a status-only spell; slow / knockdown and every ``rider`` of a damage spell are listed, not counted).
_DISABLES = ("hold", "stun", "daze", "dominate", "dance", "blind")
#: "Low HD Death" (Cloudkill): the description slays only creatures of 3 or fewer Hit Dice (4-6 HD save), so it kills nothing at level 36: effect ``low_hd_death``, listed,
#: never counted as a kill [E] Spells.xml Cloudkill description.
#: Declared spells with an HP threshold and no save (Power Word Kill / Stun): no DC, priced from the target's HP (``_target_hp``): Kill lands when HP <= ``pwk_hp_threshold`` [D: assumed no threshold],
#: Stun always lands, its length by HP tier (<= 150 hp 4-32 s, 151-300 hp 2-16 s, above 8 s; Spells.xml and ddocompendium.com, E).
_THRESHOLD_NOTE = "no DC and no save: priced from the target HP"
_LEVEL_ORDER = "EMCD"


def _worst(*lv: str) -> str:
    """Weakest evidence level of the arguments (E < M < C < D)."""
    return max((x or "D" for x in lv), key=lambda x: _LEVEL_ORDER.index(x) if x in _LEVEL_ORDER else 3)


def _target_hp(scenario: dict | None) -> tuple:
    """(hp or None, source, is_boss) of the scenario's target: the target's own ``hp`` when it has one (a boss), else the modelled ordinary mob of the scenario level and skull
    (``monsters.monster_at``, level D); ``is_boss`` is the target's ``boss`` flag."""
    sc = scenario or {}
    t = sc.get("target") or {}
    if t.get("hp"):
        return float(t["hp"]), "scenario target hp", bool(t.get("boss"))
    if t.get("boss"):                                 # a boss with no hp: its HP is unknown, never the trash mob's
        return None, "boss with no hp in the scenario: unknown", True
    hp, src = _trash_hp(sc)
    return hp, src, False


def _death_immune_type(scenario: dict | None) -> str | None:
    """'undead' or 'construct' when the scenario target's ``enemy_types`` hold one (a death effect only slays living creatures, Spells.xml scope, E), else None."""
    types = ((scenario or {}).get("target") or {}).get("enemy_types") or ()
    types = (types,) if isinstance(types, str) else types
    low = [str(t).lower() for t in types]
    return next((t for t in ("undead", "construct") if t in low), None)


def trash_scenario(scenario: dict | None) -> dict:
    """Copy of ``scenario`` whose target is an ordinary mob (no ``boss`` flag, no ``hp``, no ``cr``): the scenario the control axis needs to count death effects (CLI ``--control --trash``).

    The ``cr`` of a file profile (a training dummy's 1) describes that target, not the ordinary mob, so the mob takes the target ``level`` or the scenario level (engine loop 123)."""
    sc = dict(scenario or {})
    sc["target"] = {k: v for k, v in (sc.get("target") or {}).items() if k not in ("boss", "hp", "cr")}
    return sc


def _trash_hp(scenario: dict | None) -> tuple:
    """(hp, source) of an ordinary mob of the scenario level and skull: ``monsters.monster_at`` (level 36 when the scenario has none), level D."""
    sc = scenario or {}
    tg = sc.get("target") or {}
    lv = int(tg.get("level") or tg.get("cr") or sc.get("level") or 36)      # engine loop 123: the file profiles carry cr, not level
    sk = _monsters.reaper.check_skull(sc.get("skull") or 0)      # an integral 0..10 skull (engine loop 118); monsters' own reaper import: no new import
    row = _monsters.monster_at(lv, f"R{sk}" if sk else (sc.get("difficulty") or "hard"))
    return float(row["hp"]), "monsters.monster_at(level, skull) hp"


def _xml_effect(name: str, e: dict) -> tuple | None:
    """(effect, second save kind or None) of a Spells.xml spell whose save is a status or a death, else None (a damage save, or a Negate on a damage spell)."""
    sv = e.get("save") or {}
    t = str(sv.get("type") or "").lower()
    if name in _XML_NEGATE_CONTROL:
        return _XML_NEGATE_CONTROL[name]
    if "half" in t and not re.search(r"stun|daze|blind|death|slow|knockdown", t):
        return None
    for rx, eff in _XML_EFFECT:
        if re.search(rx, t):
            return eff, None
    return None


def _is_rider(base: str, e: dict, R: dict) -> bool:
    """ONE rule: a spell with damage rows in the rotation tables (``parts`` with a damage, not in rules.json ``exclude_dps``) is a damage spell whose save only negates a
    status (Soundburst stun, Sonic Blast daze, Salt Ray, Incendiary Cloud, Spike Growth, Greater Shout, Sunburst, Cloudkill): a rider, listed and flagged, never counted. Death
    spells (``exclude_dps``) and the declared status spells carry no rotation row, so they count."""
    if base in R["exclude_dps"]["names"]:
        return False
    return any(isinstance(p, dict) and p.get("damage") for p in (e.get("parts") or []))


def _control_candidates(build, class_levels, extra, P: dict) -> dict:
    """{name: (own row, spells.json entry or declared dict, effect, versus, second, source level)} of every owned spell or SLA that is a save-or-die / save-or-disable."""
    spells, slas = tables()
    kn = None
    if build is not None and P.get("known_spells") == "auto":
        kn = known_spells(build)
        if kn:
            got, top = known_spells_coverage(build, class_levels)
            if got and top and len(got & set(range(1, top + 1))) < top - int(P["known_spells_missing_levels"]):
                kn = None
    out: dict = {}
    for name, own in owned_spells(build, class_levels, extra, known=kn).items():
        base = own.get("base") or name
        e = spells.get(base) or {}
        if base in CONTROL_DECLARED and not (e.get("save") or {}).get("versus"):
            d = CONTROL_DECLARED[base]
            out[name] = (own, dict(e, school=e.get("school") or d["school"], **{"_aoe": d.get("aoe", False)}), d["effect"], d["versus"], d.get("second"), "D")
            continue
        x = _xml_effect(base, e) if e else None
        if x:
            out[name] = (own, e, x[0], (e.get("save") or {}).get("versus"), x[1], "E")
    enh = _enhancement_names(build) if build is not None else set()
    for r in slas:                           # SLA rows of spells Spells.xml does not hold (owned_spells skips them)
        n = r["spell"]
        if n in CONTROL_DECLARED and n not in spells and n not in out and (r["enh"] in enh or n in extra):
            d = CONTROL_DECLARED[n]
            own = {"via": "sla", "class": r["class"], "level": 0, "enh": r["enh"], "sp": r["sp"], "max_cl": r["max_cl"], "cooldown": r["cooldown"]}
            out[n] = (own, {"school": d["school"], "_aoe": d.get("aoe", False), "desc": ""}, d["effect"], d["versus"], d.get("second"), "D")
    for n in extra:                          # declared stats without a build: a spell named in ``extra`` that is only declared
        if n in CONTROL_DECLARED and n not in out and n not in spells:
            d = CONTROL_DECLARED[n]
            out[n] = ({"via": "declared", "class": "None", "level": 0}, {"school": d["school"], "_aoe": d.get("aoe", False), "desc": ""}, d["effect"], d["versus"], d.get("second"), "D")
    return out


def _spell_dc(e: dict, own: dict, vals: dict, P: dict) -> tuple:
    """(spell DC, level) of a cast: the sheet's ``spell_dc_total`` of the school, of the row's own casting class (``spell_dc_by_class``, else the primary class), priced at the spell's own level for a class spell (``dc_per_spell_level``, as
    ``formula.target_save_chance``); the top-level DC for an SLA or an epic spell [D]. (0.0, 'D') when the sheet exports no DC."""
    school = e.get("school") or ""
    tot, top = vals.get("spell_dc_total"), float(vals.get("spell_dc_top") or 0.0)
    row = (vals.get("spell_dc_by_class") or {}).get(own.get("class")) if own.get("class") else None      # the casting class of the row, not the primary one (engine loop 128)
    if isinstance(row, dict) and isinstance(row.get("dc"), dict):
        tot, top = row["dc"], float(row.get("top") or 0.0)
    dc = float(tot.get(school) or tot.get("All") or 0.0) if isinstance(tot, dict) else 0.0
    if dc > 0:
        lv = own.get("level") if own.get("via") == "class" else None
        if P["dc_per_spell_level"] and top and lv and int(lv) > 0:
            return dc - top + int(lv) * float(P["dc_per_spell_level"]), "E"
        return dc, "E" if own.get("via") == "class" else "D"
    tab = vals.get("spell_dc")
    if isinstance(tab, dict):
        dc = float(tab.get(school) or tab.get("All") or 0.0)
    return (dc, "D") if dc > 0 else (0.0, "D")


#: R10 reference of the audit, a copy of ``gearopt.base`` DC_SAVE_R10 / DC_SAVE_PER_SKULL (not imported: spells -> gearopt would add import-graph edges; a test pins the equality).
DC_SAVE_R10 = 105.0       # [C] mean save of a level-36 mob at R10: research claim 21 ("120-130 for a reliable R10 instakill, 140+ for no fail"), 2026-12-08 copy
DC_SAVE_PER_SKULL = 1.5   # [C] wiki Reaper_difficulty "+1.5 to saves per skull"


def _mob_save(level: int, skull: float) -> float:
    """Mean save of an ordinary mob of the content, as ``gearopt.base.mob_save``: DC_SAVE_R10 at level 36 R10, -1.5 per skull below, proportional to the level below 36 [C/D]."""
    return (DC_SAVE_R10 - DC_SAVE_PER_SKULL * (10.0 - float(skull))) * min(1.0, max(1, int(level)) / 36.0)


def _target_save(kind: str | None, scenario: dict | None, P: dict) -> tuple:
    """(target save bonus, level, source) of a save kind: the scenario target's sourced saves (plus ``reaper_save_per_skull`` per skull), else the modelled monster of the
    scenario level and skull (``monsters.monster_at``, level D, the skull term inside), else the R10 reference ``gearopt.base.mob_save`` (DC_SAVE_R10, level C)."""
    if not kind:
        return 0.0, "D", "none"
    sv = _sourced_saves(scenario)
    if sv and kind in sv:
        return float(sv[kind]) + float(P["reaper_save_per_skull"]) * _monsters.reaper.check_skull((scenario or {}).get("skull") or 0) + float(P["boss_save_bonus"]), "D", "scenario target saves"
    mob = _mob_saves(scenario)
    if mob and kind in mob:
        return float(mob[kind]), "D", "monsters.monster_at(level, skull)"
    sc = scenario or {}
    return float(_mob_save(int(sc.get("level") or 36), float(_skull(sc)))), "C", "gearopt.base.mob_save (DC_SAVE_R10, research claim 21)"


def _p_fail(dc: float, save: float, p: dict) -> float:
    """Chance the target fails a save: ``clamp((DC - save - 1) / 20, floor, cap)`` (d20 + save >= DC saves; natural 1 fails, natural 20 saves, E)."""
    return max(p["p_floor"][0], min(p["p_cap"][0], (float(dc) - float(save) - 1.0) / 20.0))


def _casts_per_min(name: str, e: dict, own: dict, vals: dict, P: dict, R: dict, window: float) -> dict:
    """Casts per minute of one spell cast alone: the lower of the cooldown limit (``max(cooldown, cast seconds)``) and the SP limit (pool + regeneration over the window)."""
    cast_s = cast_time_s(name, e, own, P, R)[0]
    cd = _cooldown(name, e, own, R, P)
    src = cooldown_source(name, e, own, R, P)
    interval = max(cd, cast_s, 1e-6)
    sp = _sp_cost(name, e, own, R, sp_cost_reduction(vals, P), (), own.get("via") in ("sla", "epic"), False)
    if src is None:                                  # no cooldown row anywhere: casting back to back from the cast time alone would be an invented 60 casts/min
        return {"casts_per_min": None, "cooldown_s": None, "cooldown_source": None, "cast_s": cast_s, "sp_per_cast": sp, "limit": "unknown cooldown", "level": "D"}
    rate = 60.0 / interval
    limit = "cooldown" if cd >= cast_s else "cast time"
    if sp > 0:
        budget = sp_pool(vals, P) + float(P["sp_regen_per_s"]) * window
        rate_sp = 60.0 * budget / (sp * window)
        if rate_sp < rate:
            rate, limit = rate_sp, "sp"
    lv = _worst("E" if src in ("tree", "compendium", "xml") else "D", "M")
    return {"casts_per_min": rate, "cooldown_s": cd, "cooldown_source": src, "cast_s": cast_s, "sp_per_cast": sp, "limit": limit, "level": lv}


def control_axis(build, sheet: dict, scenario: dict | None = None, *, n_targets: int = 1, class_levels: dict | None = None, extra_owned=(), params: dict | None = None,
                 control_params: dict | None = None) -> dict:
    """Save-or-die and save-or-disable spells of a build priced as a control axis; never touches ``spell_rotation`` or any DPS.

    Returns {"control": [{spell, school, dc, target_save, p_fail, p_effect, effect, versus, second_save, rider, casts_per_min, effects_per_min, targets, cooldown_s,
    sp_per_cast, cast_s, limit, p_fail_r10, evidence, levels}], "kills_per_min", "disables_per_min", "time_share" (casts compete for cast time and SP: the totals are scaled
    down when the listed spells together exceed 1), "best_kill", "params", "scenario", "levels"}. ``p_fail`` is the chance one target fails EVERY save of the spell (product for Phantasmal Killer / Weird; ``p_fail_first`` the first save alone; ``p_fail_r10``
    covers both too), ``rider`` marks a damage spell (damage rows in the rotation tables, not in ``exclude_dps``) whose save only negates a status (Soundburst, Sonic Blast, Greater Shout,
    Sunburst, Cloudkill...): listed, not counted. ``counted`` says whether a row enters the totals; a spell with no cooldown row has ``casts_per_min`` None, a Power Word an HP
    threshold and no DC: priced from the target HP (Kill lands at or under ``pwk_hp_threshold``, 1e12 = assumed no threshold (D, upper bound); Stun is listed with its tier, ``p_effect`` None, never counted: no source for
    Spell Resistance or boss stun immunity). A death effect on a ``boss`` target gets ``p_effect`` 0 (``boss_death_immune``, level M: players, no page), so the default P_endgame axis (a boss) reads 0
    kills per minute BY DESIGN: use ``trash_scenario`` for the kills on ordinary mobs. The ``time_share`` only covers the counted rows. ``p_effect`` is that times (1 - ``death_immune_frac``) for a death effect. A build with no such spell gets an empty list and zero totals.
    ``control_params`` overrides ``CONTROL_PARAMS`` (value only), ``params`` the spell PARAMS as in ``spell_rotation``."""
    P = _defaults(params)
    P["mob_saves_from_level"] = 1
    C = {k: list(v) for k, v in CONTROL_PARAMS.items()}
    for k, v in (control_params or {}).items():
        if k not in C:
            raise ValueError(f"unknown control parameter {k!r}.\nFix: use one of {sorted(C)}.")
        C[k][0] = v
    R = rules()
    vals = sheet.get("values", sheet)
    window = float(C["window_s"][0])
    sc = scenario or {}
    rows = []
    for name, (own, e, effect, versus, second, src_lv) in _control_candidates(build, class_levels or getattr(build, "class_levels", None), tuple(extra_owned), P).items():
        base = own.get("base") or name
        dc, dc_lv = _spell_dc(e, own, vals, P)
        save, sv_lv, sv_src = max((_target_save(k, scenario, P) for k in str(versus).split("/")), key=lambda t: t[0]) if versus else _target_save(versus, scenario, P)      # a split kind: the better save
        if versus and dc > 0:
            pf = _p_fail(dc, save, C)                     # the first save honours p_floor / p_cap and the row's own class DC (engine loop 128)
        else:
            pf = None                                     # no DC on the sheet (or no save at all, Power Word): nothing to price
        pf2 = None
        if second and pf is not None:
            s2, _, _ = _target_save(second, scenario, P)
            pf2 = _p_fail(dc, s2, C)
        p_first = pf
        p_land = None if pf is None else pf * (pf2 if pf2 is not None else 1.0)      # p_fail = the chance to fail EVERY save of the spell
        note = ""
        if versus is None:                                # Power Word: an HP threshold, no save and no DC
            p_land, p_first, note = None, None, _THRESHOLD_NOTE
        imm = float(C["death_immune_frac"][0]) if effect == "instakill" else 0.0
        p_eff = None if p_land is None else p_land * (1.0 - imm)
        hp, hp_src, is_boss = _target_hp(scenario)
        immune = None
        if versus is None:                                # Power Word: priced from the target HP, not from a save
            if effect == "instakill":
                if hp is None:
                    p_eff = None
                    note += " (target hp unknown: not counted)"
                else:
                    p_eff = (1.0 if hp <= float(C["pwk_hp_threshold"][0]) else 0.0) * (1.0 - imm)
                    thr = float(C["pwk_hp_threshold"][0])
                    note += f" (target {hp:,.0f} hp, no HP threshold in DDO sources, assumed, level D: upper bound, Spell Resistance not modelled)" if thr >= 1e12 else f" (target {hp:,.0f} hp vs threshold {thr:,.0f}, level {C['pwk_hp_threshold'][1]})"
            else:                                         # Power Word: Stun: no source for Spell Resistance or boss stun immunity, so no p_effect and not counted
                p_eff = None
                tier = "unknown hp" if hp is None else ("4-32 s" if hp <= 150 else "2-16 s" if hp <= 300 else "8 s")
                note += f" (stun length {tier}, no save; SR and boss stun immunity not modelled: not counted)"
        if effect == "instakill" and is_boss and float(C["boss_death_immune"][0]) >= 1.0:
            immune, p_eff = "boss", 0.0                   # a death effect never lands on a boss
        if effect == "low_hd_death":
            p_eff = 0.0                                   # Cloudkill slays 3 HD or fewer: nothing at level 36 [E]
        elif effect == "instakill" and immune is None and _death_immune_type(scenario):
            immune, p_eff = _death_immune_type(scenario), 0.0      # undead and constructs are not living: a death effect never lands (Spells.xml scope)
        rider = _is_rider(base, e, R)
        cp = _casts_per_min(base, e, own, vals, P, R, window)
        tg = float(n_targets) if e.get("_aoe") else _hit_count(e, n_targets, R)      # a declared area spell reaches every target [D]
        r10 = None
        if versus and dc > 0:
            r10 = _p_fail(dc, _mob_save(int(sc.get("level") or 36), 10.0), C)
            if second:
                r10 *= _p_fail(dc, _mob_save(int(sc.get("level") or 36), 10.0), C)      # both saves, the same R10 reference save
        if cp["casts_per_min"] is None and not note:
            note = "no cooldown row for this spell: casts per minute unknown, not counted"
        if rider and not note:
            note = "damage spell whose save only negates a status: listed, not counted"
        if effect == "low_hd_death":
            note = "kills only 3 or fewer Hit Dice (4-6 HD save): no kill at level 36, listed, not counted"
        counted = (not rider and effect != "low_hd_death" and cp["casts_per_min"] is not None and p_eff is not None and (effect == "instakill" or effect in _DISABLES))
        lv = {"dc": dc_lv, "target_save": sv_lv, "p_fail": _worst(dc_lv, sv_lv, "E"), "effect": src_lv, "casts_per_min": cp["level"], "immune_frac": C["death_immune_frac"][1],
              "p_fail_r10": "C"}
        rows.append({"spell": name, "school": e.get("school"), "dc": dc, "target_save": save, "p_fail": p_land, "p_effect": p_eff, "effect": effect, "versus": versus,
                     "second_save": second, "p_fail_first": p_first, "rider": rider or effect == "low_hd_death", "counted": counted, "note": note,
                     "casts_per_min": cp["casts_per_min"], "targets": tg,
                     "effects_per_min": None if p_eff is None or cp["casts_per_min"] is None else cp["casts_per_min"] * p_eff * tg, "cooldown_s": cp["cooldown_s"], "cooldown_source": cp["cooldown_source"],
                     "sp_per_cast": cp["sp_per_cast"], "cast_s": cp["cast_s"], "limit": cp["limit"], "p_fail_r10": r10,
                     "immune": immune, "target_hp": hp if versus is None else None, "target_hp_source": hp_src if versus is None else None,
                     "evidence": f"effect {src_lv}: " + ("Spells.xml save type" if src_lv == "E" else _DECLARED_SRC) + f"; target save {sv_src}", "levels": lv})
    rows.sort(key=lambda r: -(r["effects_per_min"] or 0.0))
    # the listed spells share the caster's time and SP: when their casts together exceed one minute of casting, or the SP of the window, every rate shrinks together [D]
    cnt = [r for r in rows if r["counted"]]            # riders, unknown cooldowns and threshold spells take no share: they are not in the totals
    use_t = sum(r["casts_per_min"] * r["cast_s"] / 60.0 for r in cnt)
    budget = sp_pool(vals, P) + float(P["sp_regen_per_s"]) * window
    use_sp = sum(r["casts_per_min"] * r["sp_per_cast"] for r in cnt) * window / 60.0
    share = 1.0
    if cnt:
        share = min(1.0, 1.0 / use_t if use_t > 0 else 1.0, budget / use_sp if use_sp > 0 and budget > 0 else 1.0)
    kills = share * sum(r["effects_per_min"] for r in cnt if r["effect"] == "instakill")
    dis = share * sum(r["effects_per_min"] for r in cnt if r["effect"] in _DISABLES)
    best = next((r["spell"] for r in cnt if r["effect"] == "instakill" and r["effects_per_min"]), None)
    extra: dict = {}
    if float(C["kill_equivalent"][0]) >= 1.0:         # opt-in, fed to nothing: the kills priced as the HP of one ordinary mob per kill
        thp, tsrc = _trash_hp(scenario)
        extra = {"kill_equivalent_dps": kills / 60.0 * thp, "kill_equivalent": {"trash_hp": thp, "source": tsrc, "level": "D"}}
    return {**extra, "control": rows, "kills_per_min": kills, "disables_per_min": dis, "time_share": share, "best_kill": best,
            "params": {k: {"v": v[0], "level": v[1], "src": v[2]} for k, v in C.items()},
            "scenario": {"level": sc.get("level"), "skull": sc.get("skull"), "n_targets": n_targets},
            "levels": {"kills_per_min": _worst("D", *(r["levels"]["p_fail"] for r in rows)), "disables_per_min": _worst("D", *(r["levels"]["p_fail"] for r in rows)),
                       "time_share": "D"}}
