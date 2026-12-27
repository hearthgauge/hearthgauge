"""Constants and parameters of the damage model: MODEL_VERSION, PARAMS (value, evidence level, source), PARAM_RANGES, ATTACK_RATES_XML,
and the accessors all_params / default_params / resolve_params / unsourced. Depends on nothing else in the package.
"""
from __future__ import annotations

import copy
import operator
import re
from pathlib import Path



ROOT = Path(__file__).resolve().parent.parent.parent
#: Aucun DPS absolu n'est fiable tant que 3 a 5 parses post-81.4 par moteur n'ont pas calibre le modele
#: (synthese §5.3) : a lever seulement par une calibration sur parses [D].
ABSOLUTE_RELIABLE = False
RELATIVE_ONLY_NOTICE = ("Relative DPS only, not comparable to a parse: procs, imbues and actives stay at level C/D "
                        "(absolute_reliable=False until a calibration on post-81.4 parses exists, synthese §5.3)")
ATTACK_RATES_XML = ROOT / "data" / "ddobuilder" / "Output" / "DataFiles" / "AttackRates.xml"

TERMS = ("auto", "sneak", "imbue", "procs", "actives", "aoe", "spell")

# --------------------------------------------------------------------------- parametres
#: Version of the model structure (revision 06/11/2026: procs, actives, target count and role arbitration wired in).
#: Part of ``score.engine_version`` through this file's hash, so every cache keyed on it is invalidated by a change.
MODEL_VERSION = "3.5-r7-weapon"

#: Wiki Attack_speed (Ranged weapons): 60 % thrown speed (Whirling Wrists alone) = 40 throws per 30 s; 83 % = share of a thrown-speed bonus that applies.
THROWER_WIKI_SPEED = 0.60
THROWER_WIKI_APM = 80.0
THROWER_ALAC_EFFECT = 0.83

# nom -> (defaut, niveau, note). Chaque contradiction de synthese §2.2 y expose son alternative.
PARAMS: dict[str, tuple] = {
    # --- extras wired from procs.py / actives.py (only when evaluate() receives a build)
    "n_targets": (1, "D", "number of enemies hit: 1 = sustained single target (default); N > 1 prices AoE actives (actives.py), Strikethrough on "
                          "weapon hits and area procs; no parse of the repository is known to be multi-target (src#maint-dps-ground-truth)"),
    "include_procs": (True, "D", "add procs.py (structured dice + described procs) when a build is passed"),
    "procs_displaced_by_actives": (True, "D", "weapon procs roll per auto swing, so the swings that special attacks replace do not roll (same fraction as actives.py auto_time_lost_frac)"),
    "include_actives": (True, "D", "add the actives.py rotation (net of the auto-attack time it displaces) when a build is passed"),
    "caster_actives": (False, "D", "price actives.py rows for caster engines too; off because the spell rotation already fills the cast time"),
    "weapon_mix": (True, "D", "a caster build that also fights with a weapon (damage.hybrid.weapon_engine) may spend the time of its rotation on weapon swings and special attacks; False = spells only"),
    "procs_params": ({}, "D", "overrides of procs.PARAMS (e.g. {'scaling': 'hypothesis'})"),
    "actives_params": ({}, "D", "overrides of data/actives/params.json (e.g. {'anim_s': 0.8})"),
    # --- round 7 (design 2.2 D1-D13): every constant carries its evidence letter and source (rule 1.3)
    "dice_bonus_in_w": (True, "M", "D1: the Builder weapon line prints W[dice+b]+flat (data/gdocs 1D6Uti... L6175-6180; repeater sheet 7.35[1d8+3]+79 = item W 6.1 + 1.25): the dice bonus b "
                                   "sits INSIDE the [W] bracket. Needs a sheet key weapon_main['dice_bonus'] (stats.py S4); absent -> the old formula. One in-game tooltip check pending"),
    "dice_bonus_in_damage_bonus": (True, "M", "D1: stats.py _weapon_block today adds dice.bonus to damage_bonus (flat); the sheet is read as damage_bonus INCLUDING dice_bonus unless "
                                              "weapon['damage_bonus_excludes_dice'] is set, so flat = damage_bonus - dice_bonus (no double count)"),
    "alacrity_floor": (-50.0, "D", "D2: floor of the FINAL alacrity sum in percent (negative alacrity such as Patience -10 is kept; -50 is a guard, not a measured value)"),
    "thrown_alacrity_ceiling": (75.0, "M", "D2 wiki Attack_speed (Ranged weapons anomaly): thrown speed above 75 % is excess (42 throws per 30 s); applied to the raw bonus BEFORE the 0.83 effect"),
    "haste_in_alacrity": (True, "M", "D2 wiki Attack_speed: Haste is +15 % melee and, since Update 49, +15 % ranged attack speed, added per family (sheet haste_pct); never applied to Eldritch Blast or spell alacrity"),
    "swf_alacrity": (False, "D", "S3/D2: Single Weapon Fighting feat alacrity +30 (sheet key alacrity_swf); AttackRates.xml SWF 138 / 140 vs TWF 98 / 100 already differs by 1.40, so applying it may double count; "
                                  "off by default, the swing-count test decides, +21 % is the reported upper bound"),
    "swf_alacrity_pct": (30.0, "M", "Feats.xml: Single Weapon Fighting +30 % alacrity (used only when swf_alacrity is on and the sheet has no alacrity_swf key)"),
    "hit_model": ("auto", "M", "D4 wiki Critical_hit: 'auto' = threat faces auto-hit, other faces beat AC, nat 1 misses, confirm = second roll, used when the target has an 'ac' and the weapon an "
                               "attack_bonus (scenario p_hit_mode 'const' forces the old single multiplier hit_chance / p_confirm); 'const' = old"),
    "attack_bonus_extra": (0.0, "D", "D4/S5: attack bonus the sheet may be missing in the hit rule (sheet 159 vs 230 declared on one Builder sheet, residual 71 = the top of the range, ONE unit so never "
                                     "calibrated, design 1.4); 0 = the sheet value as is. The interval driver 'attack_bonus_residual' sweeps 0 to the range top"),
    "confirm_nat20_auto": (False, "D", "D4: a natural 20 auto-confirms (alternative reading of wiki Critical_hit); False = a natural 1 fails, confirm ceiling 0.95"),
    "ds_model": ("u814_soft_200", "D", "D12: 'u814_soft_200' = min(DS,200)+0.5*max(0,DS-200) (code, U81.4 [OFF]); 'mainhand_cap_100' = DS above 100 % has no effect on the main hand "
                                       "(src#wiki-Doublestrike L16, page last modified 2026-02-14, Update 77; handwraps exempt); both are computed and reported in result['interval']"),
    "ds_offhand_cap": (True, "C", "D12 wiki Doublestrike L10-11: off-hand DS capped at 50 % (65 % Perfect TWF, sheet ds_offhand_cap) and half the main-hand rate; handwraps exempt (no cap, full rate)"),
    "sneak_flank_default": (1.0, "D", "D9: baseline sneak share = sneak_frac x this; sneak_frac_derived = min(1, helpless_frac + stealth_frac + (1 - helpless_frac) x sneak_frac x flank_default)"),
    "sneak_range_m": (15.0, "M", "D9 wiki Sneak_attack: ranged sneak attack only inside 15 m (scenario range_m)"),
    "sneak_immunity_bypass": (False, "D", "D9: True when the build owns an ability that bypasses sneak immunity (wiki Sneak_attack); the effective-fortification >= 100 gate is then skipped"),
    "negative_immunity_bypass": (None, "D", "Undead target (enemy_types 'undead': Negative energy heals it, core.CREATURE_IMMUNITIES): None = inferred from the build in "
                                            "evaluate (Pale Master Unholy Avatar owned with a Pale Shroud, caster engines only: the strip needs a damaging Negative "
                                            "spell or Pale Master SLA; core.unholy_avatar), True / False force it [D, 2026-12-06]"),
    "immunity_bypass": (None, "D", "Element immunity / absorption bypasses (core.PIERCING_FEATS, core.bypass_source): None = inferred in evaluate from the owned "
                                   "Piercing <element> / Epic Piercing <element> feats, for the elements the target is immune to or absorbs; a caster engine "
                                   "takes every owned one (NOT charged, and spells/ reads only the Unholy Avatar bypass so its immune parts still price 0: engine session), a physical engine prices "
                                   "each subset with the click time "
                                   "charged and keeps the best (a click that does not pay is not made); a list of elements or a dict {element: source} "
                                   "forces it, [] none [E text, D duration, 2026-12-06]"),
    "stealth_frac": (0.0, "D", "D9: share of time sneak comes from stealth sources (scenario stealth_frac overrides)"),
    "vuln_cap": (0.20, "M", "D8 wiki Vulnerability: 1 % per stack, 20 stacks, so the bonus never exceeds +20 %"),
    "vuln_stack_s": (3.0, "M", "D8 wiki Vulnerability: a stack lasts 3 s (Little's law: stacks = min(20, 3 x stack-applying hits per second))"),
    "ranged_multi_x": (0.05, "D", "D8: extra-target share of a single-target ranged hit (x in m(n) = 1 + (n-1) x); no measurement file backs the '+2..+6 %' audit remark; range 0 to 0.10"),
    "cleave_share": (0.0, "D", "D8: share of melee hits that cleave to another target (Cleave / Great Cleave feats), added to strikethrough/100 in x"),
    "helpless_p_crit": (0.0, "D", "D8: extra crit probability against a helpless target added to the helpless bonus (no source: 0)"),
    "dr_ref_hit": (600.0, "D", "D5: reference hit used to turn a DR amount into a fraction when the normalised target has no dr_frac"),
    "toggles_auto": (True, "D", "D3: scenario toggles 'auto' evaluates each mutually exclusive offensive stance group once and keeps the best (needs sheet stances_available)"),
    "missing_weapon_types": ({"melee-twf": "Shortsword", "melee-swf": "Longsword", "melee-thf": "Great Sword", "melee-snb": "Longsword", "tank": "Longsword", "handwraps": "Handwraps",
                              "bow": "Longbow", "crossbow": "Heavy Crossbow", "repeater": "Repeating Heavy Crossbow", "thrower": "Throwing Dagger"}, "D",
                             "D6: base weapon type priced by scenario missing_weapon='plain' (lowest min_level real item of the type, own damage bonus removed, then the enhancement of the best plain real "
                             "weapon wearable at the sheet's level, see missing_weapon_plus). 'tank' is an snb style (ENGINES['tank'] style 'snb': sword and shield), so it takes the melee-snb weapon. "
                             "No entry for the caster engines (caster, caster-cold, dc-caster, warlock-eb, ki-caster, healer): their damage is spell damage, _physical (the only reader) never runs for "
                             "them, the implement of a caster kit is leveling_gear.weapon_family's concern"),
    "missing_weapon_free_buffs": (("Returning",), "E", "D6: item buffs that do not count against the 'plain' weapon rule (at most one buff, a WeaponEnchantment): every Throwing Dagger of the cache carries Returning, a buff "
                                                      "with no damage term, so without it the thrower family has no plain weapon (same list as leveling_gear.PLAIN_FREE_BUFFS, cache scan 2026-11-29)"),
    "missing_weapon_plus": (True, "E", "D6: the plain weapon of missing_weapon='plain' carries the enhancement of the best plain REAL weapon of its type wearable at the sheet's level "
                                       "(leveling_gear.WEAPON_PLUS, cache scan: +5 at ML 12, +14 at ML 26, +15 at ML 29) as flat weapon damage (WeaponEnchantment adds N damage per hit, stats.py _weapon_block); "
                                       "False prices a +0 weapon. Without a sheet level (declared stats) the weapon stays +0"),
    "interval_enabled": ("build", "M", "D4/D5/D10/D12: result['interval'] (physical engines) sweeps ds_model, the target fortification range, the SWF alacrity, the ranged rate range and the confirm reading one at a time; "
                                  "'build' = computed when a build is passed (the reporting path), 'always', 'never'"),
    # --- cadence
    "alacrity_passive_cap": (None, "D", "synthese §2.2 #4: the MIT 15 % cap is off by default (alacrity types add up, wiki Attack_speed)"),
    "ranged_alacrity_effect": ({"bow": 1.0, "thrower": 0.83, "repeater": 1.0, "crossbow": 1.0}, "M",
                               "thrower: wiki Attack_speed (section flagged obsolete), 83 % of the displayed effect. bow: 100 %, Update 49 release notes [E text]: a 25 % bonus takes the endgame baseline to the 0.69 s cap; two player "
                               "counts at Base Attack Bonus 25 agree (82 per minute at 15 %, 85 at 20 %, official forum 2023-05-03). The 66 % read until 2026-12-27 is the wiki's figure for the bow animation that Update 49 replaced"),
    "apm_override": (None, "D", "forces the base attacks per minute (tests, measured parse)"),
    "ranged_apm": ({"bow": 69.6, "crossbow": 50.0, "thrower": round(THROWER_WIKI_APM / (1.0 + THROWER_ALAC_EFFECT * THROWER_WIKI_SPEED), 2)}, "D",
                   "bow: BEFORE Update 81.4 at Base Attack Bonus 25, Update 49 release notes [E text]: capped at 'about 87 shots per minute', reached with a 25 % bonus from the endgame baseline, 87 / 1.25 = 69.6; bow_81_4_factor and bow_apm_bab1 then apply; crossbow: jg rangedCalc.ts:195-199 (50); thrower: BASE rate at 0 % speed, derived from the wiki "
                   "data point '60 % thrown speed = 40 throws per 30 s' (80/min) divided by (1 + 0.83 x 0.60), 83 % being the wiki thrown-speed effect (Attack_speed, Ranged weapons); "
                   "the old MIT 90 contradicted the wiki (90 at 0 % speed against 80 at 60 %). synthese §2.2 #6: no XML row. Repeaters: see repeater_apm"),
    "repeater_apm": (30.0, "D", "jg rangedCalc.ts:186,200 (MIT engine, 'in-game measured'): repeating crossbows 30 APM, '3-bolt burst smoothed to per-bolt cadence'; the older MIT "
                                "figure 30 bursts x 3 = 90 is the swept alternative (factor 3 on every repeater build, no measurement in the repository). Other points on file, none a measurement of the post-U81.4 clip: "
                                "a pre-U70 player estimate 'better than one bolt a second' (about 60 per minute per bolt, andyy98.wordpress.com 2010-09-06 bard guide [C]); Update 70 then slowed the rate of fire, the reload and "
                                "the volley timing (ddocompendium.com/w/Update_70 [E text, no figures]); community-author-41 2023: Heavy Repeaters reload at 80 % of Light ones (wiki Attack_speed [E]); Rapid Reload U70 35 % / 40 % (Feats.xml). "
                                "No source fixes the figure, so a repeater's DPS is reported with its 30-90 interval and result['rate_source'] carries rank_point_unsafe=True: a rank must read the interval, never the point (2026-12-06)"),
    "build_vuln": (True, "M", "Round 7 melee: the Vulnerability the BUILD applies to the target (wiki Vulnerability: +1 % per stack, 3 s, up to 20 stacks, E) is linked to the target: stacks = min(20, 3 x stack-applying "
                              "hits per second) (Little's law, vuln_from_hits) added to the scenario's own vuln, capped at vuln_cap. Sources (VULN_SOURCES, descriptions from the Builder trees, E): Divine Crusader Bring Down Wrath "
                              "(one stack per critical hit), Aasimar Fallen form (one per second, stance), Vanguard Disorienting Smash (1d4 per shield bash). False = the scenario's vuln only"),
    "shield_bash_cooldown_s": (1.0, "M", "Round 7 melee SnB: the shield bash has a 1 s cooldown (the Vanguard player's own measurement, forum 16448 post 206074: 'the shield has a 1 second cooldown'); the swings inside the "
                                         "cooldown cannot bash (L = ceil(cd x swings per s) - 1), so the bashes per swing are p / (1 + L p) (bash_rate_per_min; reproduces his table of shield DPS by attempt chance); 0 = no cooldown (the old linear rule)"),
    "dual_shooter_shots": (2.0, "M", "Round 7 ranged: Inquisitive Dual Shooter (src#wiki-Inquisitive: 'any Light or Heavy (non-Repeating) Crossbow splits into two hand crossbows ... each firing a shot every time you "
                                     "attack ... both shots use the stats of your single Crossbow ... since Update 70 you can use 100 % of your Doubleshot'): shots per attack. 2.0 is the wiki structure [M]; "
                                     "whether the second shot costs animation time is not measured, so PARAM_RANGES sweeps 1.8 to 2.0 [D]. Applied only when the sheet key 'dual_shooter' is true "
                                     "(declared case, or a build owning the 'Inquisitive: Dual Shooter' enhancement / stance) on a non-repeating, non-Great crossbow"),
    "thrower_81_4_factor": (1.0, "D", "81.4 release notes (ddo.com/update-notes/ddo-update-81-4-release-notes, read 2026-12-06) [E text]: 'The attack speed bonus from Base Attack Bonus on Thrown Weapons has been raised by 30% at all levels'. "
                                     "The wiki data point (80 per minute at 60 %) is a Whirling Wrists test, Whirling Wrists was reworked by that same update, so it is PRE-81.4. How '+30 % of the BAB bonus' converts into a "
                                     "multiplier on the base rate is not published: 1.0 is the low end of the interval, 1.3 (the full +30 % read as a multiplier) the upper reading [D 2026-12-06]; PARAM_RANGES sweeps both"),
    "bow_81_4_factor": (1.22, "D", "Bow attack rate at Base Attack Bonus 25 after Update 81.4 / before it. 81.4 release notes [E text]: 'The Base Attack Bonus speed scale for Bows has been rebuilt by adding a baseline bonus to "
                                   "speed equal across all levels' (no figure). Size from a bow guide dated 2026-10-06 (player statement, method not given): 'At level 1, bows now attack as fast as they did at level cap previously. "
                                   "At level cap, bows attack about 30% more often'. The first sentence and the official level 1 rate give a bonus of 69.6 - 54.1 = 15.5 shots, x1.22 at the cap, the point; the second gives 1.3, the "
                                   "upper end; 1.0 (no gain) is the lower end. The bonus is the same number of shots at every Base Attack Bonus (core.ranged_base_apm) [D 2026-12-27]"),
    "bow_apm_bab1": (54.1, "E", "Update 49 release notes (ddo.com, 2021): 'Level 1 Ranger with a Longbow using New Animations: Each shot takes about 1.11 seconds'. Before Update 81.4. Between Base Attack Bonus 1 and 25 the rate is "
                                "read on a straight line: the notes say that each point adds speed and give no table [D for the shape]"),
    "ranged_special_doubleshot": ("all", "M", "Do ranged special attacks (Hunt's End, Manyshot, Epic Strikes, Shoot First, Caustic Shot, Elemental Inferno, Death From Above) get Doubleshot? 'all' = every weapon-hit special "
                                              "multiplies by (1 + Doubleshot), 'none' = only the Cleave-type ones do (the default until 2026-12-27). Update 49 release notes [E text]: 'when a player Doublestrikes or Doubleshots the game will instead multiply "
                                              "the base amount of damage dealt', with no exception for special attacks, and Manyshot 'Each of these shots can Doubleshot'. Players: 'Sniper is around 72k per arrow and Slaying is 117k per "
                                              "arrow', 'X3 Doubleshot each screenshot' (forum thread 342, 2023-11-02, two ranged special attacks); Hunt's End is not named in either source, so "
                                              "extras['actives']['doubleshot_interval'] keeps both readings (low = 'none', high = 'all')"),
    "ranged_special_doubleshot_report": (True, "D", "with a build on a ranged engine: also price the 'all' reading of ranged_special_doubleshot and report the delta in extras['actives']['doubleshot_interval'] (one more actives.rotation_for call)"),
    "imbue_choice": ("auto", "D", "Imbue toggles are one exclusive stance group (Elf_ArcaneArcher.tree.xml: Force / Elemental / Terror / Banishing / Paralyzing / Smiting Arrows are all <Group>Imbue</Group> [E]). A build that owns a "
                                 "control imbue (control_imbues) cannot also run a damage imbue. 'auto' = control when the build declares it (stance, name or description names it), else the best damage imbue with a flag; "
                                 "'damage' / 'control' force the reading, 'none' prices no imbue. An imbue stance that is on (build or scenario) prices that imbue alone under 'auto' [2026-12-25]. The other reading is reported in details['imbue_choice'] [D 2026-12-06]"),
    "control_imbues": (("Paralyzing Arrows", "Terror Arrows", "Banishing Arrows"), "E", "Elf_ArcaneArcher.tree.xml / Ranger_ArcaneArcher.tree.xml Stances of Group Imbue whose effect is control, not damage (Paralyzing: 'On Hit: Target is paralyzed'); "
                                                                                    "Smiting Arrows is a damage-vs-alignment imbue and is left out"),
    "thrower_apm_cap": (84.0, "M", "wiki Attack_speed (Ranged weapons anomaly): from 75 % thrown speed the throw animation runs 42 times per 30 s, "
                                   "whatever else is added (60 % gives 40 per 30 s) -> 84 throws/min; with the derived base rate the cap only binds from about 75 % speed "
                                   "(75 % -> 86.6 uncapped); None = no cap"),
    "ranged_apm_by_type": ({"Great Crossbow": 30.0}, "D", "jg rangedCalc.ts:195-199 (MIT engine, 'in-game measured', pre-81.4): great crossbow 30 APM against 50 for the other crossbows; "
                                                           "{} = use ranged_apm by style only"),
    "cycle_bonus": (1.075, "D", "synthese §2.2 #9: +10 % on the 3rd and +20 % on the 4th attack, cycle of 4 -> x1.075 (melee); 1.0 = off"),
    "hit_chance": (1.0, "D", "formules-degats §8.5: to-hit roll / grazing hits unknown; share of full hits"),
    "p_confirm": (1.0, "D", "formules-degats §3.1: critical confirmation not modelled (100 %)"),
    # --- main secondaire
    "offhand_chance": (None, "D", "None = feuille (offhand_chance), else (with a build) the OffHandAttackBonus effects of the build, else 100 % (reference profiles)"),
    "use_build_offhand_chance": (True, "M", "with a build: off-hand strike chance = sum of the OffHandAttackBonus effects (base 20 + TWF/ITWF/GTWF 20 each + enhancements), capped at 100 % "
                                            "(Feats.xml 'Standard off hand attack chance', wiki Two_weapon_fighting: 'no benefit of having more than a 100% off-hand strike chance')"),
    "offhand_ds_mode": ("half", "D", "synthese §2.2 #8: 'half' = f_OH x effective DS; 'cap' = min(f_OH x effective DS, 50 % / 65 %)"),
    "offhand_stat_factor": (0.5, "M", "wiki Two_weapon_fighting: the off hand only adds half of the ability-score bonus"),
    "perfect_twf": (False, "D", "Perfect TWF: off-hand DS at 65 % instead of 50 %"),
    # --- bouclier
    "snb_bash": (True, "D", "SnB : le bash du bouclier est un terme d'auto-attaque (formules-degats §3.4)"),
    "bash_chance": (0.3, "D", "part des attaques qui declenchent un bash (le bouclier fait 15-25 % des degats, observed in play); a sheet key shield_bash_pct (the declared 'Shield Bash 73 %') replaces it"),
    "bash_w": (1.0, "D", "multiplicateur [W] du bash"),
    "bash_doublestrike": (False, "M", "wiki Doublestrike : les boucliers ne doublestrikent pas"),
    # --- sneak, helpless
    "sneak_frac": (0.5, "D", "part du temps ou le sneak est actif (ddoeval : la moitie) ; surcharge par scenario['sneak_frac']"),
    "sneak_fort_rule": ("threshold", "D", "wiki Sneak_attack (immunity paragraph): sneak works normally once effective fortification (fort - bypass) is below 100 and is blocked at 100 or more; "
                                          "'linear' = the old chance 1 - effective fort / 100 (wiki Fortification: chance to negate the sneak extra damage)"),
    "sneak_die": (3.5, "M", "wiki Sneak_attack : d6"),
    "helpless_mode": ("max", "D", "formules-degats §8.3 : 'max' = max(50 %, valeur de la feuille) ; 'add' = 50 % + feuille ; 'sheet' = feuille seule"),
    "helpless_base": (0.5, "M", "wiki Helpless : +50 % de degats de toutes sources"),
    # --- imbue
    "imbue_crits": (False, "D", "synthese §2.2 #7: wiki default (the imbue does not crit); True = MIT. The crit factor excludes the Seeker bonus (a weapon-crit rider)"),
    "imbue_default": ({"n": 1, "s": 6, "b": 0.0, "scaling": "power", "pct": 100.0, "element": None}, "D",
                      "imbue assumed when the sheet has imbue_dice but no imbue is described (1d6 scaled at 100 % of Power)"),
    "use_build_imbues": (True, "M", "with a build: the imbue comes from the imbues the build owns (data/actives/imbues.json, wiki Imbue table: die, element, scaling %); "
                                    "False = the 1d6 at 100 % of Power placeholder (imbue_default) whenever the sheet has imbue dice"),
    "imbue_unowned": ("none", "D", "with a build that owns none of the listed imbues: 'none' = no imbue damage (gear imbues such as the Rune Arm are priced by procs.py as damage procs, "
                                   "not here: no KB build carries an item-sourced 'Imbue Toggle' proc); 'default' = imbue_default. A warning is added when the sheet has imbue_dice and the imbue term is 0"),
    "imbue_sheet_only": ("default", "D", "evaluation WITHOUT a build (score.py, relative(), gold validation) of a sheet with imbue_dice and no described imbue: 'default' = the imbue_default placeholder "
                                         "(numbers pinned by the validation); 'none' = no imbue damage, for a caller that cannot see which imbues the build owns and must not credit dice it may not "
                                         "be able to use (the generator's tier-1 objective; the build-aware tier 2 prices the owned imbue). imbue_unowned only acts when a build is passed [review F4b, 2026-11-06]"),
    "imbue_resist": ("mrr", "D", "imbue mitigation: 'mrr' (elemental) or 'prr'"),
    # --- cible
    "dr_applies_to": (("weapon",), "D", "formules-degats §8.1/§11 #14: only weapon damage suffers DR; add 'sneak', 'imbue', 'procs' to extend"),
    # --- sorts
    "spell_crit_form": ("v2", "E", "synthese §2.2 #1 : 'v2' E=1+c(1+SCD/100) ; 'mit' E=1+c(SCD/100+2) ; 'wiki' E=1+c"),
    "metamagics": (("empower", "maximize", "intensify"), "D", "metamagies actives sur chaque sort de la rotation par defaut"),
    "metamagic_sp": ({"empower": 75.0, "maximize": 100.0, "intensify": 125.0}, "M", "81.4 [OFF]+[XML] ; le MIT a 75/150/75 (obsolete)"),
    "metamagic_cost": ({"empower": 15.0, "maximize": 20.0, "intensify": 15.0}, "E", "Feats.xml / Epic.class.xml (sorts-et-ki §3.1)"),
    "universal_in_elements": (True, "E", "ddobuilder-moteur §5.7 : SP_element contient deja le Spell Power universel"),
    "cast_s": (1.0, "D", "temps de lancer d'un sort (snapshots MIT : 1 s) ; Quicken le divise par 2"),
    "quicken": (False, "D", "Quicken sur chaque sort de la rotation (+10 SP, temps de lancer /2)"),
    "sp_regen_per_s": (0.0, "D", "regeneration de SP en combat"),
    "caster_level_default": (20, "D", "niveau de lanceur suppose si la feuille n'en donne pas (81.4 : degats plafonnes a CL 20-25)"),
    "sp_pool_default": (None, "D", "reserve de SP supposee si la feuille n'en donne pas (None = illimitee)"),
    # --- spells.py (integration 06/11/2026)
    "spells_module": ("auto", "M", "'auto' = price the caster engines with ddoengine/spells.py (per-spell cooldown/SP rotation, 238 spells + SLAs, Eldritch Blast stream) "
                                   "whenever evaluate() receives a build or spells_class_levels; sheet-only calls (score.py, relative(), gold validation) keep the legacy "
                                   "single-filler rotation. True = always, False = never. An explicit rotation ('spells'/'eb') always uses the legacy path."),
    "spells_class_levels": (None, "D", "class levels for a declared-stats sheet without a build (e.g. {'Wizard': 20}); None = engine default (_SPELLS_DECLARED)"),
    "spells_extra_owned": (None, "D", "spell names added for a declared-stats sheet without a build; None = engine default (_SPELLS_DECLARED)"),
    "spells_declared_owned": (None, "D", "feats/enhancements assumed owned by a declared-stats sheet (no build): {'feats': [...], 'enhancements': [...]}; None = engine default "
                                         "(_SPELLS_DECLARED: Master of Trickery for the Arcane Trickster, Epic Pact Dice for the Warlock)"),
    "spells_documented_rotation": (True, "M", "when the build has a ddobuildhub id registered in data/spells/rotations.json (spells.documented_rotation), restrict the spell pool to that "
                                              "documented rotation (player's own list); False = full class pool. An explicit spells_params['rotation'] wins."),
    "spells_params": ({}, "D", "overrides of spells.PARAMS (e.g. {'spell_crit_form': 'a', 'cast_s': 1.5})"),
    "spells_sheet_model": ("auto", "M", "sheet-only calls (no build: score.py, relative(), the generator's tier 1) of a spell-style caster engine (caster, caster-cold, dc-caster, healer): "
                                        "'auto' / True = price the class spell list of the sheet with spells.sheet_rotation (fluid LP over spell power and crit of each spell's ELEMENT, caster level and "
                                        "its Epic / Legendary Knowledge cap, the metamagic feats the sheet owns, the SP pool and regeneration, Quicken); False = the legacy one-Scorching-Ray-per-second "
                                        "filler of the engine's default rotation. Round 4, 2026-11-07"),
    "spells_sheet_ref": ("legacy", "D", "how a synthetic REFERENCE profile is priced under spells_sheet_model: 'legacy' (default: gold validation and every direct evaluate() of a profile keep their numbers) or 'model' "
                                       "(what relative() passes for the engine reference when the build side uses the sheet model): the profile's DEFAULT rotation spell through the same sheet model (declared Spell Power / crit "
                                       "copied to every element, level-36 caster level, P['metamagics'], the profile's SP pool)"),
    # --- Eldritch Blast
    "eb": ({"d8": 16, "pact_d6": 10, "form_pct": 150.0, "apm": 60.0, "pact_element": "Force", "element": "Force"}, "D",
           "formules-degats §6 : Warlock 20/epique 10/legendaire 6 ; Focused 150 % (XML) contre 170 % (wiki) ; cadence non trouvee"),
    # --- ki
    "ki": ({"ki_per_s": 5.0, "combine": "prod", "mp_pct": 150.0, "sp_pct": 25.0}, "C",
           "U82.2 release notes (ddo.com, 2026-12-09): 'Ki spells have been updated again to 150% melee power that is then multiplied by 25% "
           "of spell power' (product read literally; engine loop 56); was 150 % MP + 100 % SP, sum (formules-degats §7); ki production unknown"),
}

_ALT_PARAMS = [  # alternatives explorees par relative() pour l'intervalle de DPS_rel (un parametre a la fois)
    ("imbue_crits", {"imbue_crits": True}),
    ("offhand_ds_mode", {"offhand_ds_mode": "cap"}),
    ("spell_crit_form", {"spell_crit_form": "mit"}),
    ("spell_crit_form", {"spell_crit_form": "wiki"}),
    ("alacrity_passive_cap", {"alacrity_passive_cap": 15.0}),
    ("cycle_bonus", {"cycle_bonus": 1.0}),
    ("helpless_mode", {"helpless_mode": "add"}),
    ("helpless_mode", {"helpless_mode": "sheet"}),
    ("ki", {"ki": {"ki_per_s": 5.0, "combine": "sum", "mp_pct": 150.0, "sp_pct": 25.0}}),
    ("eb", {"eb": {"d8": 16, "pact_d6": 10, "form_pct": 170.0, "apm": 60.0, "pact_element": "Force", "element": "Force"}}),
    ("sneak_fort_rule", {"sneak_fort_rule": "linear"}),
    ("ds_model", {"ds_model": "mainhand_cap_100"}),
    ("sneak_frac", {"sneak_frac": 0.0}),
    ("sneak_frac", {"sneak_frac": 1.0}),
    ("dr_applies_to", {"dr_applies_to": ("weapon", "sneak", "imbue", "procs")}),
]


#: Low / high values for the sensitivity runs of the numeric parameters without an E/M source (one at a time). Every range is a
#: plausible bracket of an unmeasured value, not a confidence interval: nothing here is fitted on data.
PARAM_RANGES: dict[str, tuple] = {
    "sneak_frac": (0.0, 1.0),
    "sneak_fort_rule": ("threshold", "linear"),
    "cycle_bonus": (1.0, 1.075),
    "hit_chance": (0.85, 1.0),
    "p_confirm": (0.8, 1.0),
    "bash_chance": (0.1, 0.6),
    "bash_w": (0.5, 1.0),
    "thrower_81_4_factor": (1.0, 1.3),
    "bow_81_4_factor": (1.0, 1.3),
    "ranged_special_doubleshot": ("none", "all"),
    "imbue_choice": ("damage", "control"),
    "thrower_apm_cap": (80.0, 90.0),
    "repeater_apm": (30.0, 90.0),
    "dual_shooter_shots": (1.8, 2.0),
    "perfect_twf": (False, True),
    "imbue_crits": (False, True),
    "offhand_ds_mode": ("half", "cap"),
    "helpless_mode": ("max", "add"),
    "imbue_unowned": ("none", "default"),
    "alacrity_passive_cap": (15.0, None),
    "dr_applies_to": (("weapon",), ("weapon", "sneak", "imbue", "procs")),
    "n_targets": (1, 3),
    "swf_alacrity": (False, True),
    "ds_model": ("u814_soft_200", "mainhand_cap_100"),
    "confirm_nat20_auto": (False, True),
    "attack_bonus_extra": (0.0, 71.0),
    "ranged_multi_x": (0.0, 0.10),
    "cleave_share": (0.0, 0.5),
    "helpless_p_crit": (0.0, 0.2),
    "dr_ref_hit": (300.0, 1200.0),
    "sneak_flank_default": (0.0, 1.0),
    "stealth_frac": (0.0, 0.5),
    "alacrity_floor": (-50.0, 0.0),
    "sneak_immunity_bypass": (False, True),
}


def all_params() -> dict:
    """Every tunable of the physical model in one table: ``{"module.name": {"default", "level", "note", "module", "range"}}``.

    Merges ``damage.PARAMS``, ``procs.PARAMS`` and ``data/actives/params.json`` (the level comes from the ``[X]`` tag of its source
    text). ``unsourced()`` filters it to the entries whose level is not E or M."""
    out: dict = {}
    for k, (v, lv, note) in PARAMS.items():
        out[f"damage.{k}"] = {"default": copy.deepcopy(v), "level": lv, "note": note, "module": "damage", "range": PARAM_RANGES.get(k)}
    try:
        from .. import procs as procs_mod
        for k, (v, lv, note) in procs_mod.PARAMS.items():
            out[f"procs.{k}"] = {"default": copy.deepcopy(v), "level": lv, "note": note, "module": "procs", "range": None}
    except ImportError:
        pass
    try:
        import json
        raw = json.loads((ROOT / "data" / "actives" / "params.json").read_text(encoding="utf-8"))
        for k, v in (raw.get("values") or {}).items():
            src = str((raw.get("sources") or {}).get(k, ""))
            m = re.search(r"\[([EMCD])\]", src)
            out[f"actives.{k}"] = {"default": v, "level": m.group(1) if m else "D", "note": src, "module": "actives", "range": None}
    except (OSError, ValueError):
        pass
    return out


def unsourced(levels: tuple = ("C", "D")) -> dict:
    """The entries of ``all_params()`` with no E/M source (level D by default; C = calibrated is listed too), for sensitivity runs."""
    return {k: v for k, v in all_params().items() if v["level"] in levels}


_SCALAR_TYPES = frozenset({type(None), bool, int, float, str})


def _plain_copy(x):
    """``copy.deepcopy`` for plain JSON-like values (exact ``dict`` / ``list`` of scalars, nested), without the memo bookkeeping of
    ``deepcopy``; any other type goes through ``copy.deepcopy``. Same result for the parameter values (no shared sub-objects).
    A scalar member is kept without a call (engine loop 43: 1.4 M calls per 1,400 ``relative`` calls, most of them on a scalar)."""
    t = type(x)
    if t in _SCALAR_TYPES:
        return x
    sc = _SCALAR_TYPES
    if t is dict:
        return {k: (v if type(v) in sc else _plain_copy(v)) for k, v in x.items()}
    if t is list:
        return [(v if type(v) in sc else _plain_copy(v)) for v in x]
    return copy.deepcopy(x)


#: ``default_params`` snapshot (engine loop 43): ``[keys, values, template, mutable]`` of ``PARAMS`` as it was when built. It is reused while the keys are the
#: same and every value tuple is the same object (``operator.is_``, so ``1`` / ``1.0`` / ``True`` are told apart); any edit of ``PARAMS`` rebuilds it.
_DEFAULTS_SNAP: list = []


def _defaults_snapshot() -> tuple:
    """``(template, mutable)`` of ``PARAMS``: a dict of every default in ``PARAMS`` order (scalars final, the others placeholders) and the
    ``[(key, default)]`` list of the non-scalar ones, which ``default_params`` copies on every call."""
    values = tuple(PARAMS.values())
    snap = _DEFAULTS_SNAP
    if snap and len(snap[1]) == len(values) and all(map(operator.is_, snap[1], values)) and snap[0] == list(PARAMS):
        return snap[2], snap[3]
    template = {k: v[0] for k, v in PARAMS.items()}
    mutable = [(k, v[0]) for k, v in PARAMS.items() if type(v[0]) not in _SCALAR_TYPES]
    _DEFAULTS_SNAP[:] = [list(PARAMS), values, template, mutable]
    return template, mutable


def default_params() -> dict:
    """Copie des valeurs par defaut de PARAMS (key order of ``PARAMS``)."""
    template, mutable = _defaults_snapshot()
    out = dict(template)
    for k, v in mutable:
        out[k] = _plain_copy(v)
    return out


def resolve_params(rotation: dict | None = None, scenario: dict | None = None, params: dict | None = None) -> dict:
    """Parametres effectifs : defauts, puis scenario['damage_params'], rotation['params'], argument `params`.

    A default that a later layer overrides is not copied (engine loop 43); the key order and the values are those of ``default_params()`` then the layers."""
    over: dict = {}
    for src in ((scenario or {}).get("damage_params"), (rotation or {}).get("params"), params):
        for key, value in (src or {}).items():
            if key not in PARAMS:
                raise ValueError(f"parametre de degats inconnu : {key!r} (voir damage.PARAMS)")
            over[key] = value
    if "n_targets" not in over and scenario:
        # Engine loop 92: the scenario key ``n_targets`` (and the target's own count) is the documented target-count axis, but pricing reads only
        # ``P["n_targets"]``: with no caller value, fold the scenario's count in (a scenario or target without the key leaves the default 1).
        # Engine loop 142: same rule as ``core._target``: the scenario count wins only above 1 (P_leveling's default 1 must not hide a target count).
        n_sc, n_tg = scenario.get("n_targets"), (scenario.get("target") or {}).get("n_targets")
        nt = n_sc if n_sc and n_sc > 1 else (n_tg or n_sc)
        if isinstance(nt, int) and not isinstance(nt, bool) and nt > 1:
            over["n_targets"] = nt
    template, mutable = _defaults_snapshot()
    out = dict(template)
    for k, v in mutable:
        if k not in over:
            out[k] = _plain_copy(v)
    for key, value in over.items():
        out[key] = _plain_copy(value)
    return out
