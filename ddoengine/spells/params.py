"""Model version, the tunable parameters (PARAMS: default, evidence level, source) and their sensitivity ranges (PARAM_RANGES).
Depends on nothing else in the package.
"""
from __future__ import annotations



MODEL_VERSION = "1.56-spells-items"    # 1.56: engine-loop-151: a cast triggers the item effects of itemdamage (2026-12-27); 1.55: the rotation is chosen with the procs its casts trigger (2026-12-25); 1.54: the rotation search starts from several plans, so that more spell points no longer lower most results (2026-12-25); 1.53: engine-loop-148: an Eldritch Blast caster whose aura and best other shape are compared prices its burst / 60 s / sustained windows (KeyError before: Warlocks with several targets fell back to a single filler) (2026-12-24); 1.52: engine-loop-139: aoe_hits_regex matches the word AoE (Arcane Tempest, Curative Admixture Inflict Serious and Critical Wounds hit n_targets) (2026-12-18); 1.51: engine-loop-136: Shadowcaster cooldown by exact key (not Shadowstriker), Gaping Maw and Energy Burst breath per caster level, Nightmare Lance, Fey Lights and Galvanic Blast epic strikes in the rotation (2026-12-18); 1.50: engine-loop-134: Inflict Moderate Damage, Heartstopper Poison and Gold Breath dice per caster level, Prismatic Strike and Elemental Prod two of three elements, Bombardier primer caster level, Celestial Spirit aura period, Eldritch Burst SLA row, Acolyte of the Skin Eldritch Blast dice (2026-12-18); 1.49: engine-loop-133: the duration windows (dps_by_duration, burst, sustained) carry the tree, spellcast and Mage Hand proc dps; per_spell rows carry the solver cast time and the tree-proc triggers (2026-12-18); 1.48: engine-loop-129: the damage-path save DC reads the casting class of the row (spell_dc_by_class), not the primary class (2026-12-17); 1.47: engine-loop-127: control axis per-class DC, Cloudkill no effect, first-save floor / cap, undead and construct death immunity; Fate Points SP bonus (2026-12-17); 1.46: engine-loop-123: spell saves and trash HP read the target CR when the profile has no target level (P_dummy, P_played at cr 1; level overrides), one vulnerability percent threshold of 1 (2026-12-17); 1.45: engine-loop-119: Magical Ambush Force dice bypass the target MRR, the Death Aura target cap reads the effective caster level (max CL + bonus), a malformed scenario skull is refused (2026-12-17); 1.44: engine-loop-113: the greedy cast loop waits for SP regeneration instead of ending the window, and the Ki cap keeps the Ki of a fractional cast it forbids for the next Ki spell (2026-12-17); 1.43: engine-loop-111: the casts of Ki-priced spells (Ki Bolt, Incinerating Wave) are capped by the Ki budget pool + rate x window (2026-12-17); 1.42: engine-loop-104: the fluid LP credits persistent auras (Death Aura, Lesser Death Aura) by rate x min(duration, T), and an auto Eldritch Blast shape is chosen on the solved rotation, not on the standalone shape dps (2026-12-17); 1.41: engine-loop-96: SLA rows with the Builder max caster level -1 are uncapped (Arcanotechnician Lightning Bolt read cl 7), a declared Efficient Metamagic applies on top of the sheet metamagic cost (2026-12-17); 1.40: engine-loop-95: Pierce / Bludgeon / Slash spell parts read the Physical spell power and crit tables (they read 0), negative MRR / PRR raise damage linearly (2026-12-17); 1.39: engine-loop-94 Eldritch Blast fixes: Penetrating Blast is an essence candidate priced as Pierce (Physical power and crit), the SLA extra dice take debuff_mult, the Eldritch Aura period reads Shape Vestments (4 s) and Aura of Menace (3 s) (2026-12-17); 1.38: engine-loop-90 bug fixes: the burst, 60 s and sustained windows are priced with their own uptimes (Wellspring, actives), the Eldritch Blast SLA cast time honours cast_class_s, mantle procs below chance 1 follow renewal_proc_count, and the sheet sp.budget is the one the solver used (2026-12-17); 1.37: engine-loop-85 bug fixes: a split save kind (Thunder Snow, Fortitude/Reflex) is priced on the target's better save instead of no save, and the Mass Inflict and Inflict ... Damage rows are no longer touch attacks (2026-12-16); 1.36: engine-loop-82 bug fix: _reprice prices the Eldritch Blast SLA options (Eldritch Wave, Eldritch Ball, Spirit Blast, Glare of the Pit) again under each interval variant instead of dropping them, so the interval axes of a Warlock casting one are no longer low (2026-12-16); 1.35: engine-loop-71 Moon's Shadow (Magus of the Eclipse SLA) costs 40 SP per the compendium and the Builder description, not the 20 of the XML SpellInfo row (rules.json sla_overrides sp, C) (2026-12-15); 1.34: engine-loop-56 Fire, Air and Water Apotheosis lose the alt-element -3 caster level (U81.4 note, E), ki scaling 150 % melee power times 25 % spell power per U82.2 (C) (2026-12-15); 1.33: engine-loop-52 Earth Apotheosis loses the -3 caster level on the other elements per the U81.4 notes and its page (C); ki maximum caster level bonus behind KI_MAX_CL_BONUS_APPLIES, off (D) (2026-12-15); 1.32: engine-loop-50 one ki model (ki.term and damage._ki_term read one table, Ki Bolt cap 25 on both), Ki Bolt dice 1d6 fire + 1d6 force per U82.2 and Spells.xml (C) (2026-12-15); 1.31: engine-loop-49 elemental Savant cores 3 and 4 lose the bundled maximum caster level (compendium, C), Ki Bolt max caster level 25 per U82.2 (C) (2026-12-15); 1.30: engine-loop-42 zone hits in pack calls: Call Lightning Storm one monster per 3 s strike (C), Storm of Vengeance lightning one monster per 4 s, Lightning Motes one hit per monster renewed after its 16 s duration (rules.json zone.hits) (2026-12-15); 1.29: engine-loop-41 sourced zone durations (rules.json zone.timing), Cloudkill Fortitude half and Wall of Fire first-tick half in pack calls, zone_only_sp stamp removed (2026-12-15); 1.28: engine-loop-39 ground zones priced in leveling pack calls (PARAMS zone_pack, zone_tick_s, zone_duration_s; one copy per pack, trash-life cap; single target and static-target scenarios unchanged) (2026-12-15); 1.27: engine-loop-35 leveling DoT against trash: a per-target damage over time ticks only while its monster lives (PARAMS dot_life_s, second pricing, M; boss rotations unchanged) (2026-12-14); 1.26: engine-loop-34 U81.4 follow-ups: Enervation stacking DoT (duration PARAMS enervation_dot_s, M), Greater Creeping Cold two stacks, Flame Strike Fire/Light split, Mixed Magics caster level (2026-12-14); 1.25: engine-loop-33 Update 81.x audit: DoT dice, Burning Blood and Reverberate stacks, Reverberate SLA max CL and cooldown, Nimbus, Celestial Bombardment cooldown, Epic Pact Dice (2026-12-14); 1.24: engine-loop-31 max caster level of 84 damage spells per the U81.4 notes (rules.json max_cl_u814), 2026-12-13; 1.23: engine-loop-25 free damage metamagics on the cantrip filler (cantrips=True only), 2026-12-12; 1.22: engine-loop-22 Greater Death Aura credited by window time (2026-12-12); 1.21: engine-loop-20 aura casts credited min(duration, T - t), Wellspring-mixed rate (2026-12-12); 1.20: engine-loop-19 persistent Death Aura and Lesser Death Aura over the rotation window (2026-12-12); 1.19: engine-loop-18 Death Aura 2d4 + 1 per 2 CL (D) and one target per CL (2026-12-12); 1.18: engine-loop-17 sourced dice overrides for 14 spells (2026-12-12); 1.17: engine-loop-16 sources sweep: Cindersmoke area not zone, Spike Growth and Grasping Thorns zones (2026-12-11); 1.16: engine-loop-9 batch: sourced named areas (Tsunami, Heartstopper Poison, Death Aura, Lesser Death Aura), Lightning Bolt fork x1.5 (2026-12-08); 1.15: engine-loop-7 batch: zone regex backspace fixed (Evard's Black Tentacles a zone), instant blasts no longer zones, named zone lists, line spells hit up to 3 targets, Thunder Snow area key, faster solver scan (bit-identical) (2026-12-08); 1.14: engine-loop-6 batch: area regexes really match "area" and "cone" (JSON backspace fixed), rotation solver group-set polish, second LP seed and canonical tie rank (2026-12-08); 1.13: engine-loop-5 batch: Sacred Fist ki spells (Ki Bolt, Incinerating Wave) cost 0 SP, the area cost rule reads "multiple targets" (2026-12-08); 1.12: engine-loop-4 batch: Greater Death Aura priced as a 2 s aura, 30 s / 100 SP, 3d4 + 1 per 2 CL (max CL 20), area, level C (2026-12-08); 1.11: engine-loop-2 batch: compendium cooldowns of 21 spells, cantrip metamagic rule, fidelity axes on by default, sheet_rotation honours a rotation (2026-12-07); 1.10: Master of Decay elements per the U81.4 notes, Master of X once per cast on area spells (master_x_per_target), Inevitable tick 2 s (2026-12-07); 1.9: engine step 4 merged with the as-played standard (integration 2026-12-06); 1.8: Master of X +4, DC per spell level, Pull temp SP, Inevitable interval, caster findings, greedy guard, immunity names (step 4); 1.7: sheet metamagic costs, target immunities (step 3); 1.6: as-played caster findings (step 2); 1.3: alignment-conditional smites need a typed target, sheet_rotation / solve_fluid (tier 1), target_save_chance; 1.2: save_chance halves only 'Half ...' saves

# --------------------------------------------------------------------------- parameters
PARAMS = {
    # name: (default, level, source)
    "spell_crit_form": ("v2", "D", "v2: E = 1 + c(1 + SCD/100) (a crit hit is 2 + SCD/100 times a normal hit); 'a': E = 1 + c(SCD/100); 'wiki': 1 + c. "
                                   "crit study 2026-11-06 (python -m ddoengine.spells --crit-study): v2 has the lowest RMS and is picked in every leave-one-claim-out fold (src#maint-notes-spells, wave spells-warlock-rotation section 3)."),
    "crit_applies_to_fort": (False, "C", "if True the target's fortification (scenario) removes spell crits like weapon crits. Level C, NOT a sourced default: False was SELECTED on the scored claims "
                                          "(the crit study rejects True on every claim: model 2.6-3.8x low on the Wizard at fort 175), so it is in-sample, and the leave-one-claim-out check cannot protect against it "
                                          "(every fold picks the same variant). The wiki Critical_hit page states fortification negates crit damage without a spell exception, and weapon crits keep the scenario's "
                                          "fortification, so the spell/physical split of the scoreboard is asymmetric by this choice (src#maint-notes-spells section 3)"),
    "metamagics": (("Empower", "Maximize", "Intensify", "Quicken"), "D", "metamagic feats used; with a build, its feats restrict them"),
    "cast_s": (1.0, "D", "base cast time; Quicken halves it"),
    "cast_uptime": (1.0, "D", "round 8 (audit F6): share of the time the caster is actually casting; every cast time (and the Eldritch Blast period) is divided by it, cooldowns keep running in real time. "
                              "1.0 = never moves, retargets or refreshes a buff (the old model, kept as the headline because the model is still 3-4x BELOW the posted parses, so a flat cut would worsen the absolute "
                              "calibration); physical engines already pay displaced swings and sneak uptime, so the interval carries the low end (PARAM_RANGES 0.6..1.0, axis 'cast_uptime_lo') and the "
                              "result reports it next to the sustained figure. No measurement exists"),
    "sp_regen_per_s": (0.0, "D", "in-combat SP regeneration (Sparks of Magic, Spell Thief, potions are not modelled)"),
    "sp_pool": (None, "E", "sheet['sp'] when present"),
    "sp_cost_reduction": (0.0, "D", "fraction (0.35 = -35 %); Epic Power -1 %/epic level and gear are not read from the sheet"),
    "ruin_cooldown_s": (30.0, "D", "Ruin cooldown, no source"),
    "greater_ruin_cooldown_s": (60.0, "D", "Greater Ruin cooldown, no source"),
    "ruin_intensified": (None, "D", "None = auto (needs the Draconic enhancement 'Ruin Intensified'); True/False forces"),
    "epic_strike_metamagics": (False, "D", "Spells.xml lists no metamagic for Epic Strikes; True lets Empower/Maximize/Intensify/Quicken apply"),
    "save_chance": (0.0, "D", "probability that the target saves for half; 0 = every save fails. 0 also means: derive it from the sheet's spell DC when the scenario target carries "
                              "`saves` (target_save_chance); no target of the repository does, so by default nothing is derived"),
    "save_chance_default": (0.25, "D", "round 8 (audit F9): chance that the target makes the save of a 'Half Damage' / 'Reduced Damage' spell when save_chance is 0 AND the scenario target carries no `saves` to derive it from (none does): "
                                       "the damage of such a spell is multiplied by 1 - 0.5 x this. No boss save is sourced in the repository, so the value is a hypothesis (the middle of PARAM_RANGES 0..0.5, i.e. a "
                                       "boss that makes a quarter of the saves against the caster's DC); 0 restores the old 'every save fails'. Does not touch Eldritch Blast (no save, wiki) nor spells whose save does not halve"),
    "dc_per_spell_level": (1, "E", "1 = the DC of a class spell is 10 + ITS level + stat + bonuses (spell_dc_total holds the top slot level; spell_dc_top is subtracted, the spell's level added); 0 = top-level DC for every spell. "
                                   "SLAs, epic and feat spells have no level in Spells.xml and keep the top-level DC [D]"),
    "reaper_save_per_skull": (1.5, "C", "saves the target gains per Reaper skull when its saves are sourced (monsters.PARAMS reaper_saves_per_skull, wiki Reaper_difficulty 'Monsters are stronger'); x scenario['skull']"),
    "boss_save_bonus": (0.0, "D", "extra save of a boss on top of the target's saves (+6/+4/+2 by HP, unverified: off by default)"),
    "mob_saves_from_level": (0, "D", "1 = a target without sourced saves takes monsters.monster_at(level, difficulty)['saves'] (itself D, skull term included) instead of save_chance_default; needs a target or scenario level"),
    "debuff_mult": (1.0, "D", "damage multiplier of target debuffs (Vulnerability, Ash, Shattermantle...) not in the scenario"),
    "cap_bonus": (None, "M", "extra max caster level from Epic/Legendary Knowledge; None = from character level"),
    "eb_form_pct": (None, "M", "Eldritch Blast shape scaling (170 wiki, 150 XML); None = rules.json"),
    "eb_shots_per_s": (None, "D", "Eldritch Blast shots per second; None = rules.json (1.5)"),
    "magical_ambush": (None, "E", "None = auto from class (Arcane Trickster); True/False forces"),
    "arcane_initiate_uses": (10, "E", "Arcane Initiate: 10 casts per rest (Past Life feat text, feats.json); the cap is per window, a fight is one rest"),
    "arcane_initiate_cooldown_s": (6.0, "D", "Arcane Initiate (Magic Missile SLA, 10 missiles) cooldown; no source (src#maint-notes-damage: cooldown unknown)"),
    "ambush_crit": (True, "D", "Magical Ambush dice crit with the spell"),
    "rotation": (None, "M", "documented rotation: a key of data/spells/rotations.json, a list of spell names (order = tiers only if 'rotation_policy' is 'priority') "
                            "or a dict {set, tiers, burst}. None = unrestricted greedy pool minus rules.json not_in_default_rotation"),
    "sheet_rotation_spells": (None, "E", "spells that restrict the sheet-only model (sheet_rotation) to the owned class spells they name; same grammar as 'rotation'. A key of its own "
                                         "so the leveling plan's 'rotation' in a scenario never restricts the sheet model (gearopt dps_model 'sheet-rotation' passes it)"),
    "rotation_policy": ("set", "D", "'set': the solver picks the best option among the listed spells; 'priority': listed order (a list inside the list = one tier) is cast first-ready-first"),
    "rotation_include_burst": (False, "D", "True also casts the rotation's 'burst' spells (Arcane Initiate in Time Stop) in the sustained rotation"),
    "eb_dice_override": (None, "E", "declared Eldritch Blast dice {'d8': n, 'd6': n[, 'essence': 'Utterdark'|'Vampiric'|None, 'imbue': n]} or (d8, d6); skips eb_dice(). Also read from sheet['eb_dice_override']"),
    "eb_shots_per_s_override": (None, "E", "declared Eldritch Blast shots per second; wins over eb_shots_per_s and rules.json. Also read from sheet['eb_shots_per_s_override']"),
    "weapon_options": ((), "D", "weapon swings and special attacks of a hybrid build as rotation options (``damage.hybrid.weapon_side``); a cast takes the time of the swings it replaces"),
    "eb_essence": ("auto", "D", "'auto' = best owned essence per shot (essences are mutually exclusive, wiki Eldritch_Blast); or 'Utterdark' / 'Vampiric' / None"),
    "eb_soul_eater": (None, "M", "None = Consume / Stricken / Strickened Form when the build owns them (or sheet['eb_soul_eater_steps'] is set); False forces off"),
    "strickened_stacks": (None, "D", "Strickened Form vulnerability stacks held in steady state; None = 20 (shared timer: each stack refreshes the pile) when a stack lands at least once per 3 s, else shots/s x 3 s (D)"),
    "eb_mantles": (True, "M", "destiny mantle procs that EB triggers for the matching pact (rules.json eb_mantles); only when the build owns the mantle"),
    "eb_mantle_chance": (None, "D", "proc chance of mantle procs; None = rules.json eb_mantles.proc_chance (1.0 = every 5 s per element)"),
    # ---- round 7 (WP5, design 2.4 Q1-Q9). Evidence letters: E exact rule, M measured, C community, D hypothesis (range in PARAM_RANGES)
    "burst_window_s": (30.0, "M", "burst window (design 2.4 Q1): the 30 s of the posted parses and of the Wellspring of Power duration; pool only, regeneration 0"),
    "sustained_window_s": (180.0, "M", "sustained window (design 2.4 Q1): 180 s = one Wellspring cooldown; regeneration is the stated sp_regen_sustained_per_s"),
    "sp_regen_sustained_per_s": (15.0, "D", "SP/s regenerated in the sustained window (potions, clickies, Echoes of Power); audit-dps-spell G1: Sorc 73218b0d 180 s 11.3k -> 17.1k at 15/s. "
                                           "No game measurement; the range is the interval the sustained DPS is reported over"),
    "window_s": (None, "M", "window of the call (None = the `duration` argument, or the scenario's window_s). The DPS of a window is solved for that window and never rescaled from another one"),
    "cantrips": (False, "D", "fill the time the SP budget leaves free with a cantrip option at 0 SP (rules.json cantrip); off by default"),
    "cantrip_free_metamagics": (True, "D", "metamagic on a cantrip costs 0 SP [E: owner in-game check, 2026-12-07; the damage-metamagic selection is D], so the cantrip filler takes every damage metamagic the build owns and Magic Missile lists (owner in-game check, 2026-12-07; which metamagics a real cantrip accepts is D); False = the bare filler of loops 2-24"),
    "cantrip_frac_of_missile": (1.0, "D", "damage of one cantrip cast as a multiple of ONE Magic Missile missile at the caster's CL: Spells.xml has no cantrip rows and no wiki number is cached, so this is a placeholder with a range"),
    "sparks_sp_per_cantrip": (None, "E", "Sparks of Magic (Feats.xml, Magical Training): a cantrip that hits restores 1 SP, +1 per Mental Toughness feat; None = 1 + Mental Toughness feats counted in the sheet feat list (D for the count)"),
    "sp_cost_cap": (0.75, "D", "ceiling of the summed SP cost reductions (sp_cost_pct + sp_cost_reduction): the game cap is not documented in the repository"),
    "metamagic_cost_from_sheet": (True, "E", "price each metamagic at the sheet's metamagic_cost (the feat's own MetamagicCost<X> plus the Efficient X / Master of Magic / past-life reductions, summed like the Builder) instead of the rules.json cost; False = rules.json cost (the pre-step-3 engine)"),
    "efficient_metamagic": (None, "E", "Efficient Metamagic (wiki): the extra SP cost of a metamagic falls by 1 per magnitude, 2 for Maximize; dict {metamagic: magnitude} or an int applied to all, None = sheet['efficient_metamagic'] or 0"),
    "ki_pool": (100.0, "D", "Ki held at the start of a window by a Sacred Fist ki spell caster (Ki Bolt, Incinerating Wave: Ki cost, no SP); same value as the ki module and the actives pool (D, no source), 2026-12-16"),
    "ki_per_s": (5.0, "D", "Ki per second refilling that pool; same value as the ki module (D, headline flat production, no source). The casts of the Ki-priced options are capped by pool + rate x window, allocated by damage per Ki as the ki module does, 2026-12-16"),
    "burst_sp": (0.0, "D", "one-off SP drunk or clicked inside the window (SP potion, Apple Cider): added to the budget"),
    "sp_drain_per_s": (0.0, "D", "SP per second spent OUTSIDE the damage rotation (self-buffs kept up, self-heal auras, panic heals) by a leveling caster plan "
                                 "(ddoengine/leveling_plan.py): subtracted from the regeneration of every window, the budget never below 0. 0 = off (default, every result unchanged)"),
    "wellspring": (None, "E", "Wellspring of Power active (Epic.class.xml): +150 Universal Spell Power and +20 % Spell Critical Damage for 30 s, 180 s cooldown. None = on when scenario['boosts'] has 'wellspring'; "
                              "the +110 Maximum SP passive is NOT added here: it is already inside sheet['sp_max'] / ['sp']"),
    "wellspring_from_feat": (True, "E", "Wellspring of Power is on when the build owns the feat (feat list, 'Wellspring of Power', Epic.class.xml:3493) and PARAMS wellspring is not "
                                       "False, whatever the scenario boosts say (as played: an owner uses it, a non-owner cannot). False = the old rule (scenario boosts only)"),
    "wellspring_pull_mult": (2.0, "E", "Pull from the Wellspring (DraconicIncarnation.tree.xml:1354-1370): Wellspring of Power's duration is doubled. Its +10 temporary SP per "
                                       "character level is priced by wellspring_temp_sp_per_level"),
    "wellspring_temp_sp_per_level": (10.0, "E", "Pull from the Wellspring (DraconicIncarnation.tree.xml:1354-1370): +10 Temporary Spell Points per Character Level on activation, lasting the doubled "
                                                "duration; added to the window's SP pool once per cooldown (late grants prorated by the part of the duration that fits). Needs _ws_pull"),
    "spell_cooldown_reduction": (None, "E/D", "fraction off every spell and SLA cooldown (not Epic Strikes, not tree procs). None = from owned enhancements: Dragonspeed 10 % "
                                              "(DraconicIncarnation.tree.xml:1412-1431, only with the Draconic Destiny Mantle on, assumed on when the build owns it and tree "
                                              "procs are on), Shadowcaster 10 % (Shadowdancer.tree.xml:868-889, passive); summed (stacking rule not stated, D), capped at 0.5"),
    "attune_chance": (None, "E/D", "Attune the Arcane chance per matching cast: None = the row's 1.0 ('deal an additional', enhancement text and compendium 2024 / 2026); 0.25 = the XML stance text"),
    "mrr_axis": (60.0, "D", "MRR of the interval axis target_mrr_hi (Utterdark Eldritch Blast builds only): boss MRR is not stated in the sources, range 0-100"),
    "mk_horizon_s": (0.0, "D", "Master of Knowledge: fight length over which the Mental Honing stacks are averaged (climb from 0 at 0.2 stack/s, cap 15 at 75 s; 300 s gives 13.1 stacks). "
                               "0 = the solver window (60 s, 6 stacks); the value only raises the window (H = max(window, this)); the SP and cast budget stay priced over the window"),
    "wellspring_usp": (150.0, "E", "Epic.class.xml ~3495: +150 Universal Spell Power"),
    "wellspring_scd": (20.0, "E", "Epic.class.xml ~3495: +20 % Spell Critical Damage"),
    "wellspring_duration_s": (30.0, "E", "Epic.class.xml ~3495: 30 seconds"),
    "wellspring_cooldown_s": (180.0, "E", "Epic.class.xml ~3495: 3 minute cooldown"),
    "cast_class_s": (None, "D", "override of the per-class cast times of rules.json cast_time.classes: dict {class: seconds}"),
    "accelerate_factor": (1.0, "D", "multiplier of the cast / travel time when Accelerate Spell is used (1.0 = not used); Accelerate costs +5 SP (rules.json cast_time.accelerate_sp)"),
    "travel_s": (0.0, "D", "projectile travel time added to the cast of projectile spells (Spells.xml has no travel data); sensitivity only"),
    "known_spells": ("auto", "E", "list of spell names the build knows or memorises; 'auto' (default since 2026-12-06) = the `{Name}` list of build.raw['spells_text'] (Builder export, or the "
                                  "'## Spells' section of a build file) when the build has one, else every unlocked spell; None = every unlocked spell (the old default). A prepared caster "
                                  "(Wizard, Druid, Cleric) only casts what it memorised, so the author's list is the rotation pool; 'best_legal' = one rule for every "
                                  "build (rankings across builds): the whole class pool cut to the class's spell slots, the build's own list and rotation ignored (rotation._best_legal_rule)"),
    "build_rotation": (True, "D", "read the build file's '## Rotation' section when no rotation is given; False under known_spells='best_legal'"),
    "harmonic_resonance_stacks": (None, "D", "Harmonic Resonance (Fatesinger) stacks on the target when the build owns it: +10 % Sonic damage taken per stack, 3 stacks max, 20 s each, 20 % chance per "
                                             "offensive cast (Fatesinger.tree.xml 429, E text); None = 3 (held at 1-2 casts/s, D); applies to every Sonic part of every spell"),
    "include_zones": (None, "D", "price zone / ground-effect spells: None = when the scenario says static_target (as-played scenarios), True / False forces"),
    "zone_uptime": (1.0, "D", "fraction of time targets stand in a zone spell (Cloudkill, Ice Storm ...) when include_zones is on; a boss that is kited gives less"),
    "zone_pack": (False, "M", "engine loop 39, 2026-12-14: price the zone spells (Acid Fog, Cloudkill, Incendiary Cloud, Wall of Fire, Ice Storm, Evard's Black Tentacles ...) in a call of two or more targets "
                              "as an area damage-over-time that hits the whole pack, one copy at a time (the duration of the zone is its renewal floor), for min(duration, dot_life_s); a one-target call is "
                              "unchanged (zones stay off unless include_zones / static_target). False = the zones stay out of the pool as before. Set by the leveling criteria (leveling_par zones_in_packs)"),
    "zone_tick_s": (2.0, "D", "seconds between two ticks of a zone priced by zone_pack when no source states one (Wall of Fire; Lightning Motes is one hit per monster and Call Lightning Storm 3 s (C) since engine loop 42; Cloudkill and Acid Fog are sourced at 2 s, rules.json zone.timing, engine loop 41): the interval of every zone whose page states one (Acid Fog, Ice Storm, Incendiary Cloud, Spike Growth, Evard's Black Tentacles)"),
    "zone_duration_s": (30.0, "D", "seconds a zone priced by zone_pack lasts when neither the compendium row nor rules.json zone.timing gives one (no zone of the pool since engine loop 41: Acid Fog and Cloudkill 40 s + 2 s per CL, Wall of Fire 30 s, Lightning Motes 16 s, Call Lightning Storm 3 s per CL): the duration of Ice Storm, Wall of Fire, Incendiary Cloud, Earthquake and Storm of Vengeance (ddocompendium.com pages)"),
    "zone_pass_through": (("Blade Barrier", "Lightning Motes"), "M", "zones priced by zone_pack as one hit on every monster of the pack instead of ticks: a wall that damages 'all those that pass through it' (ddocompendium.com/w/Blade_Barrier, no tick, no duration); engine loop 42: Lightning Motes, a cloud that 'damages enemies that enter it' (ddocompendium.com/w/Lightning_Motes, no interval stated), one hit per monster"),
    "touch_ac_frac": (0.6, "D", "touch AC as a fraction of the target AC (armour, shield and natural armour do not count): no table in the repository"),
    "eb_shape": ("auto", "M", "Eldritch Blast shape: 'auto' = the best owned shape for n_targets; or Focused / Cone / Chain / Beam / Enervating Shadow / Aura (rules.json eb_shapes)"),
    "eb_imbue_light": (False, "D", "count the player's declared imbue dice as 1d6 Light riders on every EB shot (the wiki says only Spiritual Retribution does): reported in the interval, off by default"),
    "ambush_master_assumed": (None, "D", "sheet-only model: assume Master of Trickery (Magical Ambush at 100 % Force Spell Power) at Arcane Trickster level 20; None = auto, False = 50 % scale"),
    "sheet_enh_dice": (None, "M", "sheet-only model: extra EB pact d6 from enhancements; None = rules.json eb.sheet_model_enh_dice (median of 7 KB Warlock-20 builds, range 0..6); 0 = none"),
    "ambush_in_sheet_model": (True, "E", "the sheet-only model prices Magical Ambush for Arcane Trickster class levels with sneak dice (signature option)"),
    # ---- round 7, spell family (declared EB inputs, claim-stated debuffs, window, on-spellcast procs). Evidence letters as above
    "eb_declared_riders": (True, "D", "a declared sheet that lists imbue dice among its Eldritch Blast inputs (sheet['eb_spiritual_retribution']) prices them as Spiritual Retribution riders "
                                      "(1d6 Light per imbue die, wiki Eldritch_Blast); False removes them. The author's own list of 'blast / pact / imbue / mantle' focused on light is the only source of "
                                      "the ownership, so it is reported as an interval axis"),
    "debuff_mult_range": (None, "D", "(lo, hi) of the debuff multiplier a claim states ('self debuffs and consumes'): the interval axis reads it instead of PARAM_RANGES['debuff_mult']"),
    "window_stated": (False, "M", "True when the claim states its own window (conditions.duration_s): the window axes of the interval are then not reported, the window is not a hypothesis"),
    "spellcast_procs": (True, "E", "price the 'On Harmful Spellcast' item procs the sheet lists (sheet['spellcast_procs']: Burning Glory, Radiant Glory, Sounding; ItemBuffs.xml): one proc per cast, "
                                   "Eldritch Blast shots included (wiki Eldritch_Blast, On-Spellcast Procs)"),
    # ---- wave engine-dps-fidelity (2026-12-06): every class spell has a cooldown, DoTs stack, the build declares its spells and rotation
    "known_spells_missing_levels": (1, "D", "a build's spell list ('auto') is the pool only when it fills every spell level the class levels unlock but this many; "
                                            "an export with more empty levels is unfinished and the full class pool is used (2026-12-06)"),
    "mantle_proc_chance": (1.0, "D", "chance that a destiny mantle / spellcast proc fires on a matching cast when the tree text says only 'a chance' (Primal Avatar, Magus of the "
                                     "Eclipse mantles); 1.0 is the upper bound already used for the Eldritch Blast mantles (rules.json eb_mantles.proc_chance); the internal cooldown "
                                     "(5 s per element) caps it, so at one matching cast per second any chance above about 0.3 gives nearly the same rate"),
    "mage_hand": (True, "E", "price the Arcane Trickster Mage Hand: Eye Poke / Slap (1d6 + 1d6 per sneak die Force + Magical Ambush, 10 s cooldown, extra action; trees.json); False = not priced"),
    "tree_procs": (True, "E", "price the rate-limited tree procs of data/spells/tree_mechanics.json (mantles, Attune the Arcane); False = the pre-2026-12 model"),
    "tree_actives": (True, "M", "price the tree clickies of data/spells/tree_mechanics.json (Arcane Supremacy, Turn the Tide ...) at their uptime over the window; False = off"),
    "inevitable_dot": ("stack", "D", "Inevitable (Draconic Incarnation) re-applies the mantle damage as a 4-tick DoT: no source says whether a new proc stacks with the running DoT or refreshes it. "
                                     "'stack' (headline) = every proc pays its full ticks; 'refresh' = a new proc restarts the DoT, so ticks per proc = 1 + floor(spacing / tick) with spacing = "
                                     "max(cooldown, window / procs); 'none' = the first application only. The interval's low edge is 'refresh'"),
    "inevitable_tick_s": (2.0, "D", "seconds between the DoT ticks of Inevitable: the text gives a tick count, no interval (DraconicIncarnation.tree.xml:1181, ddocompendium 2024-03-01); "
                                    "2 s by analogy with the Spells.xml DoTs (26 of 27 tick every 2 s, Caustic Solvent 3 s; none at 6 s). Only the 'refresh' reading uses it"),
    "master_x_per_target": (False, "D", "Master of X riders on an area spell: False = one target per cast ('This can only occur once per cast', U81.4 notes, ddo.com 2026-10-06); "
                                        "True = every target hit (the pre-2026-12-07 engine; the interval's high edge). No source says which target count the text means"),
    "ignore_compendium_cooldowns": (False, "E", "True restores the old behaviour: class spells without a cooldown in Spells.xml / rules.json are castable back to back (the pre-2026-12 model); "
                                                "default False reads data/spells/compendium.json (ddocompendium.com pages after U81.4, per-class values)"),
    "cast_s_overrides": ({}, "D", "measured cast seconds per spell or SLA key {name: seconds} (a combat-log value replaces the class constant of rules.json cast_time for that spell: "
                                  "no scaling by cast_s, no class override; the casting uptime still divides it). Merged over rules.json cast_time.overrides; default {} = the class constants"),
    "unsourced_cooldown_s": (0.0, "D", "cooldown applied to a damage spell that has no cooldown source (spellbook.cooldown_source is None) and would be cast every cast time; "
                                       "0 = no change (headline), the interval's high-cost edge uses PARAM_RANGES (3 s). The guard only flags it in the assumptions"),
    "enervation_dot_s": (16.0, "M", "duration of one Enervation DoT stack in seconds (2 s tick): the page ddocompendium.com/w/Enervation and the U81.4 notes give none, 16 s is taken from the sibling DoTs "
                                    "(Niac's Biting Cold page: '16 seconds', 'every 2 seconds'), 2026-12-08. A shorter value (down to 2 s = one tick) bounds the gain of the U81.4 stacking; read only where the dot row is Enervation's"),
    "dot_life_s": (0.0, "M", "seconds a monster lives after a damage-over-time spell lands on it: the ticks of a cast are min(duration, dot_life_s) / interval (a persistent aura is not capped). 0 = no cap, the "
                             "full duration (the boss rotation, headline). The leveling criteria set it for trash from the monster HP over the build's own DPS (leveling_criteria._dps), 2026-12-14; "
                             "each cast is credited as landing on a fresh target (a re-application on a target that is already dying is not told apart)"),
    "fidelity_axes": (True, "D", "caster outputs of 2026-12-07 (on by default since the engine-loop-2 batch, ENGINE_REVISION 2026-12-07.2): the 'cooldown unsourced' assumptions line and the "
                                 "interval axes attune_chance_lo and unsourced_cooldown_hi (lo / hi can move; the headline never does). False restores the pre-batch interval"),
}

#: Ranges of the D parameters swept by ``sensitivity`` and by the interval of every result (design 1.3.1). (low, high)
PARAM_RANGES = {
    "sp_regen_sustained_per_s": (5.0, 25.0),
    "cast_s": (0.75, 2.0),
    "cast_uptime": (0.6, 1.0),
    "eb_shots_per_s": (1.5, 3.1),
    "cantrip_frac_of_missile": (0.25, 2.0),
    "sp_cost_cap": (0.5, 0.9),
    "burst_sp": (0.0, 500.0),
    "sp_drain_per_s": (0.0, 10.0),
    "accelerate_factor": (0.6, 1.0),
    "travel_s": (0.0, 0.5),
    "zone_uptime": (0.3, 1.0),
    "zone_tick_s": (1.0, 6.0),
    "zone_duration_s": (10.0, 30.0),
    "harmonic_resonance_stacks": (0.0, 3.0),
    "touch_ac_frac": (0.4, 0.8),
    "save_chance": (0.0, 0.5),
    "save_chance_default": (0.0, 0.5),
    "reaper_save_per_skull": (0.0, 3.0),
    "boss_save_bonus": (0.0, 10.0),
    "debuff_mult": (1.0, 1.3),
    "ruin_cooldown_s": (20.0, 60.0),
    "greater_ruin_cooldown_s": (40.0, 120.0),
    "arcane_initiate_cooldown_s": (3.0, 12.0),
    "strickened_stacks": (4.5, 20.0),
    "eb_mantle_chance": (0.25, 1.0),
    "attune_chance": (0.25, 1.0),      # [D] enhancement text 'deal an additional' (1.0) vs the XML stance text (0.25), 2026-12-07
    "unsourced_cooldown_s": (0.0, 3.0),   # [D] 3 s = the low end of arcane_initiate_cooldown_s, the shortest sourced spell cooldown: a guess for spells no source gives a cooldown, none measured, 2026-12-07
}


def _defaults(params: dict | None) -> dict:
    P = {k: v[0] for k, v in PARAMS.items()}
    P.update(params or {})
    return P
