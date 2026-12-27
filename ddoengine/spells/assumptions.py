"""The list of assumptions (text, evidence level, source) attached to a spell_rotation result. Pure reporting: reads the rotation context
(the ``C`` dict built by ``rotation.spell_rotation``) and never changes it. Depends on tables and formula.
"""
from __future__ import annotations

from .spellbook import build_rotation, canonical_spell, cooldown_source
from .tables import dice_conflicts, dot_stacks, rules, tables
from .formula import _cap_bonus, _mech_rows, spell_mults, target_immunities, zones_on


#: A spell with no cooldown source is flagged when the plan spends at least this share of the window casting it (and casts it twice or more) [D guard threshold, 2026-12-07]
UNSOURCED_MIN_SHARE = 0.2


def unsourced_cooldown_spells(C: dict) -> list:
    """Damage options of the solved plan whose cooldown is 0 with no source (``spellbook.cooldown_source`` is None) and that the plan casts back to back
    (>= 2 casts, >= UNSOURCED_MIN_SHARE of the window in cast time). Returns [(pool key, casts, share of the window)], largest share first. Reads ``C``, never changes it."""
    opts, sol, T, own, P = C.get("opts") or [], C.get("sol") or {}, C["T"], C.get("own") or {}, C["P"]
    spells, R, out = tables()[0], rules(), []
    for i, n in (sol.get("casts") or {}).items():
        o = opts[i]
        if o["via"] in ("eb", "cantrip") or o.get("cooldown") or o.get("group") == "epic_strike" or n < 2 or o["damage"] <= 0 or o["spell"] not in own:
            continue
        ow = own[o["spell"]]
        name = ow.get("base", o["spell"])
        e = ow.get("entry") or spells.get("Magic Missile" if name == "Arcane Initiate" else name)
        if e and cooldown_source(name, e, ow, R, P) is None:
            share = n * o["cast_s"] / T if T else 0.0
            if share >= UNSOURCED_MIN_SHARE:
                out.append((o["spell"], n, share))
    return sorted(out, key=lambda x: -x[2])


def build_assumptions(C: dict) -> list:
    """Assumptions of one rotation, in report order. ``C`` is the context dict of ``spell_rotation`` (keys read below)."""
    A: list = []

    def add(text, level, src=""):
        A.append({"text": text, "level": level, "source": src})
    _assume_core(add, C)
    _assume_economy(add, C)
    _assume_tables(add, C)
    _assume_rotation(add, C)
    _assume_eb(add, C)
    _assume_procs(add, C)
    return A


def _assume_core(add, C: dict) -> None:
    """Damage formula, metamagic, caster level cap, cast time and the window / SP pool line."""
    P, vals, T, pool = C["P"], C["vals"], C["T"], C["pool"]
    stated_regen, passive_regen, sp_regen, scenario, econ = C["stated_regen"], C["passive_regen"], C["sp_regen"], C["scenario"], C["econ"]
    add("damage = base(CL) x (1 + (SP_element + SP_metamagics)/100) x E_crit x MRR_f x Reaper x (1+vuln); order from wiki Spell_power (powers add, then multiply) and formules-degats 5.1", "M", "src#wiki-Spell_power")
    add(f"spell crit form '{P['spell_crit_form']}' (v2: a crit is 2 + SCD/100 times a normal hit); not measured in game", "D", "src#maint-notes-spells section 3")
    add("metamagic Spell Power Empower 75 / Maximize 100 / Intensify 125 (U81.4) at +15/+20/+15 SP, Quicken +10 SP and half the cast time; SLAs get metamagics free", "E/M", "rules.json metamagic")
    add(f"caster level cap = spell max CL + Knowledge bonus ({_cap_bonus(vals, P)})", "M", "sorts-et-ki.md 2.2; Deathdefy post 328722")
    tb = tables()[0]
    u814 = sorted({r["spell"]: (tb.get(r["spell"]) or {}).get("max_cl_ev") for r in C["per"] if (tb.get(r["spell"]) or {}).get("max_cl_ev")}.items())
    if u814:
        m_ = [n for n, ev in u814 if ev == "M"]
        add(f"max CL of the damage spells priced here per the U81.4 notes (20, 25 single target): {len(u814) - len(m_)} at level E" + (f", {len(m_)} at level M ({', '.join(m_)}: page text or field disagrees with the rule, or the rule was read second-hand)" if m_ else "")
            , "E/M" if m_ else "E", "ddo.com U81.4 release notes; data/spells/rules.json max_cl_u814")
        add("bonuses to max CL (Knowledge feats, trees, items) are ADDED to the U81.4 cap: no source says the notes' 20 / 25 is a hard ceiling, none says bonuses add (reading A applied, reading B hard ceiling not applied)",
            "M", "data/spells/rules.json max_cl_u814; indirect evidence only")
    add(f"cast time {P['cast_s']} s per cast, cooldowns start at cast start, no animation cancel, no travel time", "D", "timing.ts")
    add(f"window {T:g} s (never rescaled from another window); SP pool {pool:.0f} (sp_max / sp), stated regeneration {stated_regen:g} SP/s "
        f"({'argument / scenario / PARAMS' if (sp_regen is not None or (scenario or {}).get('sp_regen') or P['sp_regen_per_s']) else 'D default: 0 below the sustained window, ' + format(P['sp_regen_sustained_per_s'], 'g') + '/s from it'}), "
        f"sheet passive regeneration {passive_regen:g} SP/s [E], SP cost reduction {econ['sp_cost_reduction']:.1%} (sheet sp_cost_pct + sp_cost_reduction + declared)",
        "E/D", "sheet sp_max / sp_cost_pct / sp_cost_reduction / sp_regen; design 2.4 Q1")


def _assume_economy(add, C: dict) -> None:
    """Cantrip filler and Wellspring of Power lines."""
    P, econ, use_cantrips = C["P"], C["econ"], C["use_cantrips"]
    if P.get("_cl_elem"):
        add("caster level by element from the trees (" + ", ".join(f"{k} +{v:g}" for k, v in sorted(P["_cl_elem"].items())) + "): Season's Herald season bonuses, "
            "Winter when the build declares no season stance", "E/D", "Druid_SeasonsHerald.tree.xml CasterLevel effects")
    if zones_on(P, C.get("scenario")):
        add(f"zone and ground-effect spells priced ({'PARAMS include_zones' if P.get('include_zones') is not None else 'scenario static_target: the target stays in them'}), "
            f"x{P['zone_uptime']:g} uptime", "D", "scenario static_target")
    imm = target_immunities(C.get("scenario"))
    t_ = (C.get("scenario") or {}).get("target") or {}
    if imm:
        add("target immune to " + ", ".join(sorted(imm)) + ": those spell parts price 0 by their DAMAGE type (names normalised: Negativity / negative energy, Electricity; an undead is healed by Negative energy, the healing is not subtracted); "
            "riders, tree procs, item procs, Eldritch Blast blast / pact dice and Magical Ambush dice of an immune element price 0 too",
            "E/D", "ddowiki Undead_type U82.1")
    elif "undead" in {str(x).strip().lower() for x in (t_.get("enemy_types") or ())}:
        add("undead target: the build's Pale Master Unholy Avatar (with a Pale Shroud) strips its Negative immunity; the first damaging hit that heals "
            "before the 20-30 s strip is not priced", "E/D", "Wizard_PaleMaster.tree.xml PaleUnholyAvatar; DDO forums 2024-2025")
    mm = (econ or {}).get("metamagic_cost") if isinstance(econ, dict) else None
    if mm:
        add("metamagic extra SP from the sheet (feat cost + Efficient / Master of Magic reductions): " + ", ".join(f"{k} {v:g}" for k, v in sorted(mm.items())),
            "E", "Feats.xml and tree MetamagicCost<X> effects")
    if P.get("_harmonic"):
        add(f"Harmonic Resonance: target takes +{10 * P['_harmonic']:g} % Sonic damage ({P['_harmonic']:g} stacks held, 20 % per offensive cast, 20 s each) on every Sonic part",
            "E/D", "Fatesinger.tree.xml:429-445")
    if P.get("_cdr"):
        add(f"spell cooldowns x{1 - P['_cdr']:.2f}: " + ", ".join(f"{n} -{x:.0%}" for n, x in P.get("_cdr_parts", [])) + " (summed: the stacking rule is not stated; Epic Strikes and tree procs untouched)",
            "E/D", "DraconicIncarnation.tree.xml:1412; Shadowdancer.tree.xml:868")
    if use_cantrips:
        add(f"cantrip filler at 0 SP (damage = {P['cantrip_frac_of_missile']:g} x one Magic Missile missile, placeholder: Spells.xml has no cantrip rows); Sparks of Magic returns "
            f"{econ['sparks_sp']:g} SP per cantrip hit" + ("; its metamagics are free (owner in-game check, 2026-12-07), Quicken never applies" if P.get("cantrip_free_metamagics") else ""),
            "D", "rules.json cantrip")
    if econ["wellspring"]["on"]:
        why = ("PARAMS wellspring" if P["wellspring"] is not None else "the build owns the feat" if P.get("_ws_owned") and P.get("wellspring_from_feat") else "scenario boosts")
        add(f"Wellspring of Power on ({why}); Pull from the Wellspring doubles its duration" if P.get("_ws_pull") else f"Wellspring of Power on ({why})", "E", "build feat list; DraconicIncarnation.tree.xml:1354")
        add(f"Wellspring of Power: +{P['wellspring_usp']:g} Universal Spell Power and +{P['wellspring_scd']:g} % Spell Critical Damage for {P['wellspring_duration_s'] * (P['wellspring_pull_mult'] if P.get('_ws_pull') else 1):g} s every "
            f"{P['wellspring_cooldown_s']:g} s, uptime {econ['wellspring']['uptime']:.0%} of this window; the +110 Maximum SP passive is already in sp_max / sp", "E/D", "Epic.class.xml ~3495")
        if P.get("_ws_pull"):
            add(f"Pull from the Wellspring also grants +{P['wellspring_temp_sp_per_level'] * P['_char_level']:g} temporary SP per activation (10 per character level), added to the window's SP pool "
                f"once per {P['wellspring_cooldown_s']:g} s", "E/D", "DraconicIncarnation.tree.xml:1354-1370")


def _assume_tables(add, C: dict) -> None:
    """Cast time per class, spell slots, dice cross-check, per-spell multipliers, saves and cooldown caveats."""
    P, opts, kn, per, names = C["P"], C["opts"], C["kn"], C["per"], C["names"]
    cts = sorted({(o.get("cast_class", "?"), round(o["cast_s"], 3)) for o in opts})
    add("cast time per class " + ", ".join(f"{c} {t:g} s" for c, t in cts[:6]) + "; Quicken x0.5 [C]; every class value is a hypothesis, sensitivity 0.75 / 1.0 / 1.5 / 2.0 s", "D", "rules.json cast_time")
    add("spell slots are not limited: every spell the class level unlocks counts as memorised" + ("" if kn is None else " (a spells-known list is applied)"), "D")
    dc_all = {r["spell"]: r for r in dice_conflicts()}
    used = [r["spell"] for r in per if r["spell"] in dc_all]
    add(f"dice cross-check Spells.xml vs description: {len(dc_all)} spells conflict (data/spells/dice_conflicts.json); "
        + (("in this rotation: " + "; ".join(f"{n} XML {dc_all[n]['xml']} vs text {dc_all[n]['text']}" for n in used) + " (XML kept)") if used else "none of them in this rotation"),
        "E/D", "spells.dice_conflicts")
    for name_ in dict.fromkeys(r["spell"] for r in per):      # first-appearance order: a set made the note order depend on PYTHONHASHSEED (engine loop 88)
        for nm_, x_, ev_ in spell_mults(names, name_, P):
            add(f"{name_}: multiplier x{x_:g} ({nm_}) from rules.json spell_overrides", ev_, "src#maint-hit-evidence he-deathdefy-spell-base")
    add(f"saves: save chance {P['save_chance']}; debuff multiplier {P['debuff_mult']}; fortification {'applied' if P['crit_applies_to_fort'] else 'NOT applied'} to spell crits "
        "(selected on the scored claims, in-sample, while weapon crits keep the scenario's fortification: asymmetric)", "C" if not P["crit_applies_to_fort"] else "D", "src#maint-notes-spells section 3")
    add(f"spell DC: {'priced at the spell level (10 + level + stat + bonuses; SLAs, epic and feat spells keep the top-level DC)' if P['dc_per_spell_level'] else 'top-level DC for every spell'}; "
        f"target saves + {P['reaper_save_per_skull']} per Reaper skull and {P['boss_save_bonus']} boss bonus when sourced; "
        f"{'unsourced saves from monsters.monster_at' if P['mob_saves_from_level'] else 'unsourced saves fall back to save_chance_default'}", "E/C/D", "spells.target_save_chance; monsters.reaper_saves_per_skull")
    add("cooldowns: tree SpellInfo for SLAs, else the ddocompendium.com page of the spell for the casting class (after U81.4), else Spells.xml descriptions; "
        "Ruin (30 s), Greater Ruin (60 s) and Arcane Initiate (6 s) cooldowns are unsourced guesses", "E/D", "data/spells/compendium.json; rules.json cooldown_s")
    _assume_fidelity(add, C)
    _assume_cast_and_cooldown_guards(add, C)


def _assume_cast_and_cooldown_guards(add, C: dict) -> None:
    """Measured cast-time overrides in use, and damage spells cast every cast time with no cooldown source (missing data would be a free action)."""
    P = C["P"]
    ov = sorted({(o["spell"], round(o["cast_s"], 3)) for o in C.get("opts") or [] if o.get("cast_class") == "override"})
    if ov:
        add("cast time overridden per spell (rules.json cast_time.overrides / PARAMS cast_s_overrides): " + ", ".join(f"{n} {t:g} s" for n, t in ov), "D", "rules.json cast_time.overrides")
    ns = unsourced_cooldown_spells(C) if P.get("fidelity_axes") else []      # PARAMS fidelity_axes (on by default since 2026-12-07.2)
    if ns:
        add("cooldown unsourced, cast at cast time: " + ", ".join(f"{n} (x{c:g}, {sh:.0%} of the window)" for n, c, sh in ns)
            + f"; no tree, compendium, rules.json or Spells.xml cooldown, so the plan repeats it back to back (PARAMS unsourced_cooldown_s {P.get('unsourced_cooldown_s', 0):g} s; "
            "the interval's unsourced_cooldown_hi axis prices a 3 s one)", "D", "spellbook.cooldown_source")


def _assume_fidelity(add, C: dict) -> None:
    """Wave engine-dps-fidelity (2026-12-06): DoT stacking, a rotation declared in the build file, tree actives, tree procs and per-cast riders."""
    per, T, rot_report = C["per"], C["T"], C["rot_report"]
    stk = sorted({r["spell"] for r in per if (tables()[0].get(r["spell"]) or {}).get("dot") and dot_stacks(r["spell"], tables()[0][r["spell"]]) > 1})
    if stk:
        add("DoT stacking: " + ", ".join(f"{n} x{dot_stacks(n, tables()[0][n])}" for n in stk) + " (recast every duration / stacks)", "E", "data/spells/compendium.json; tree texts")
    if any(str(r["spell"]).startswith("Enervation") for r in per):
        add("Enervation DoT: 1d6 + 2 per caster level, max CL 25 and 5 stacks are the U81.4 notes and the spell page; the page states no tick interval or duration, so 2 s / "
            f"{C['P'].get('enervation_dot_s', 16):g} s (PARAMS enervation_dot_s) are taken from Niac's Biting Cold and Eladar's Electric Surge (the same note sentence); the class spell and its SLA share the 5 stacks", "M", "data/spells/rules.json extra_spells")
    if rot_report.get("key") == "build-file":
        add(f"rotation declared in the build file ({rot_report.get('policy')}): {rot_report.get('source')}", "M", "build '## Rotation'")
    for ar in C.get("act_rows") or []:
        add(f"tree active {ar['name']}: {ar['effects']} at {ar['uptime']:.0%} uptime of the {T:g} s window" + (f" ({', '.join(ar['elements'])})" if ar.get("elements") else ""),
            ar.get("ev") or "E", ar.get("src") or "")
    for pr in C.get("tprocs") or []:
        if pr.get("hits", 1) > 1:
            add(f"Inevitable DoT on {pr['name']}: {pr['hits']:g} applications per proc, inevitable_dot='{C['P'].get('inevitable_dot', 'stack')}' (no source says whether a reapplication stacks or refreshes; "
                f"tick {C['P'].get('inevitable_tick_s', 2.0):g} s); the interval's low edge is 'refresh'", "D", "DraconicIncarnation.tree.xml:1181")
        add(f"tree proc {pr['name']}: {pr['procs']:.1f} procs in {T:g} s (chance {pr['chance']:g}, internal cooldown {pr['cooldown_s']:g} s), {pr['damage']:,.0f} per proc",
            pr.get("ev") or "E", pr.get("src") or "")
    riders = {rr["name"] for rr in _mech_rows("riders")}
    if any(str(x_.get("name", "")).startswith("Master of") for r_ in per for x_ in r_.get("extra") or []):
        add("Master of X riders (Fire and Light, Force, Decay, the Storm, Alignment): 1d6+4 per Epic or Legendary level, once per cast, direct damage only "
            "(DoTs, zones and auras with dot_interval_s are skipped); U81.4 notes, the XML text still says 1d6+3. Decay covers Negative, Poison and Sonic (U81.4 notes; "
            "the Builder lists Acid). Antireq with Magical Ambush is not modelled", "E", "U81.4 release notes")
        if C.get("n_targets", 1) > 1:
            add(f"Master of X on area casts: master_x_per_target={bool(C['P'].get('master_x_per_target', False))} (False = one target per cast, the literal 'once per cast'; "
                "no source says whether every target gets it); the interval's high edge is every target", "D", "U81.4 release notes")
    for r_ in per:
        for x_ in r_.get("extra") or []:
            if str(x_.get("name", "")).startswith("Coated") or x_.get("name") in riders:
                add(f"rider {x_['name']} on {r_['spell']}: +{x_['damage']:,.0f} per cast", "E", "data/spells/tree_mechanics.json riders")


def _rotation_text_ignored(build) -> bool:
    """True when the build file has a non-comment ``## Rotation`` text that ``build_rotation`` could not read."""
    raw = getattr(build, "raw", None)
    txt = raw.get("rotation_text") if isinstance(raw, dict) else None
    if not txt or not any(ln.strip() and not ln.lstrip().startswith("#") for ln in txt.splitlines()):
        return False
    return build_rotation(build) is None


def _assume_rotation(add, C: dict) -> None:
    """Documented / default rotation pool, Magical Ambush and Ruin Intensified."""
    R, rot_report, amb, ruin_i, P, opts = C["R"], C["rot_report"], C["amb"], C["ruin_i"], C["P"], C["opts"]
    if rot_report["mode"] == "documented":
        add(f"documented rotation '{rot_report.get('key') or 'caller'}': pool = {', '.join(rot_report['kept']) or 'nothing'}; removed {len(rot_report['removed'])} other spells"
            + (f"; not owned: {', '.join(rot_report['not_owned'])}" if rot_report["not_owned"] else "")
            + (f"; burst-only (excluded): {', '.join(rot_report['burst_excluded'])}" if rot_report["burst_excluded"] else "")
            + (f"; unknown spell names ignored: {', '.join(rot_report['unmatched'])}. Fix: spell the names as in the spell tables" if rot_report.get("unmatched") else ""),
            rot_report["level"], rot_report["source"] or "")
    elif _rotation_text_ignored(C.get("build")):
        add("the build file's ## Rotation section was not understood and is ignored: no {Spell} name and no comma list of spells. Fix: write the rotation as "
            "{Spell A}, {Spell B}", "D")
    elif rot_report["removed"]:
        add(f"no documented rotation: {', '.join(rot_report['removed'])} removed from the default filler pool", "D", R["not_in_default_rotation"]["src"])
    else:
        add("no documented rotation: unrestricted greedy pool (everything the class levels unlock)" if C["kn"] is None else
            "no documented rotation: greedy choice among the build's own spell list, its tree SLAs and its Epic Strikes", "D")
    if amb:
        add(f"Magical Ambush: {amb['dice']:.0f} sneak dice x 1d6 per projectile, scaling {amb['scale']:.0%} of Force SP (+ metamagic SP); the rule is sourced (E) "
            "but was added, with Master of Trickery, AFTER the Arcane Trickster ratio was seen: not independent evidence, never calibration", "E", "ArcaneTrickster.class.xml")
    if amb and P.get("mage_hand", True):
        add("Arcane Trickster Mage Hand: Eye Poke / Slap (when owned): 1d6 + 1d6 per sneak die Force + Magical Ambush every 10 s as an extra action (no solver time, 2 SP ignored); "
            "the stun / blind and Meddle with Reality are not priced", "E", "trees.json ATEyePoke / ATMageHandSlap")
    if any(o["spell"] == "Arcane Initiate" for o in opts):
        add(f"Arcane Initiate is capped at {P['arcane_initiate_uses']} casts per window (one rest); its SP cost and per-missile dice stay unverified", "E/D", "feats.json Past Life: Arcane Initiate")
    if ruin_i:
        add("Ruin Intensified owned: Ruin / Greater Ruin damage x 2 (secondary burst assumed equal to the base)", "D", "rules.json ruin")


def _assume_eb(add, C: dict) -> None:
    """Eldritch Blast: dice, essence, Soul Eater maintenance, mantles and imbue riders (nothing when the build has no EB shot)."""
    R, P, vals = C["R"], C["P"], C["vals"]
    eb, dice, ess_info, se_spec, mantles = C["eb"], C["dice"], C["ess_info"], C["se_spec"], C["mantles"]
    if eb:
        add(f"Eldritch Blast {dice['d8']}d8 + {dice['d6']}d6 {eb['pact_name']} pact ({eb['pact_element']}), blast {eb['blast_element']}, Focused {eb['form_pct']}% Spell Power, "
            f"{eb['shots_per_s']} shots/s ({eb['shots_src']}) as the filler option of the same greedy rotation (shape {eb['shape']})", "M/D", "wiki Eldritch_Blast; thread 24816")
        if dice.get("override"):
            add("dice are the player's declared values (override), not derived from the build", "E", "caller / ground truth")
        add(f"essence: {ess_info['essence']} (candidates, damage per shot: " + ", ".join(f"{k} {v:,.0f}" for k, v in ess_info["candidates"].items()) + "); essences are mutually exclusive",
            "M/D", R["eb_essences"]["src"])
        if se_spec:
            add(f"Soul Eater maintenance: Consume {'on' if se_spec['consume'] else 'off'}, Stricken {'on' if se_spec['stricken'] else 'off'} cast whenever ready (cooldown 10 s), "
                f"{se_spec['steps']} dice step(s); Strickened Form vulnerability +{eb['strickened_vuln']:.1%} (stacks {'declared' if P['strickened_stacks'] is not None else 'shared timer: 20 once a stack lands every 3 s'})",
                "E/D", R["soul_eater"]["consume"]["src"] + " | " + R["soul_eater"]["strickened_form"]["src"])
        else:
            add("Consume / Stricken not owned or not declared: off", "M", "Soul Eater tree")
        if mantles:
            add("mantle procs on EB: " + ", ".join(f"{m['name']} ({m['element']}) {m['dps']:,.0f} DPS" for m in mantles), "E/M/D", R["eb_mantles"]["_doc"])
        else:
            add("no destiny mantle proc modelled for this pact / build (the wiki lists mantles only for Fiend, Carceri Storm, Abyss and Great Old One pacts)", "M", "wiki Eldritch_Blast")
        if any(r["name"].startswith("Spiritual") for r in eb["riders"]):
            add("imbue dice count only through Spiritual Retribution (1d6 Light per imbue die); Runearm and weapon imbues do not boost EB", "M", "wiki Eldritch_Blast")
        elif vals.get("imbue_dice"):
            add(f"imbue dice ({vals.get('imbue_dice')}) have no effect on EB without Spiritual Retribution (wiki Eldritch_Blast): not modelled", "M", "wiki Eldritch_Blast")


def _assume_procs(add, C: dict) -> None:
    """On-spellcast procs and the spells-known line."""
    procs, kn = C["procs"], C["kn"]
    weapon = [r for r in C["per"] if r["via"] == "weapon"]
    if C["P"].get("weapon_options"):
        time_s = sum(r["casts"] * r["cast_s"] for r in weapon)
        add(f"hybrid build: weapon swings and special attacks compete with the spells for the same time ({time_s / C['T']:.0%} of the window on the weapon); a cast stops the "
            "swings while it lasts, weapon buffs with a click of their own are not counted", "D", "damage.hybrid; no capture of swings during a cast")
    if procs:
        add("on-spellcast procs priced: " + ", ".join(f"{pr['buff']} ({pr['item'] or 'listed'}) {pr['rate_per_s']:.2f}/s x {pr['damage']:,.0f}" for pr in procs)
            + "; one proc per harmful cast, Eldritch Blast shots included", "E/D", "ItemBuffs.xml display text; wiki Eldritch_Blast 'On-Spellcast Procs'")
    kn_partial = C.get("kn_partial")
    if kn_partial:
        add(f"the build's spell list fills spell levels {kn_partial[0]} and this level unlocks 1-{kn_partial[1]}: "
            + ("an unfinished export" if max(kn_partial[0]) <= kn_partial[1] else "the list is the final build's, not this level's") + ", the full class pool is used", "D", "known_spells_coverage")
    if kn is not None:
        add(f"spells-known list of the build applied: {len(kn)} names (class spells outside it dropped; SLAs and Epic Strikes still come from its trees)", "E", "build.raw spells_text / '## Spells'")
        miss = [k for k in kn if canonical_spell(k) is None]
        if miss:                                                                        # missing-data guard: never silently dropped
            add(f"listed spells absent from the spell tables, not priced (missing data, not a build choice): {', '.join(miss)}", "D", "data/cache Spells.xml + compendium")
