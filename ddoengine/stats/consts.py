"""Constants and tables of the stat sheet: ability / save / skill tables, ``PARAMS`` (round-7 constants with evidence level and source),
``PARAM_RANGES``, effect-type sets and the tome caps. Depends on nothing else in the package."""
from __future__ import annotations

# --------------------------------------------------------------------------- constantes
ABILITIES = (("str", "Strength"), ("dex", "Dexterity"), ("con", "Constitution"),
             ("int", "Intelligence"), ("wis", "Wisdom"), ("cha", "Charisma"))
SHORT = {full: short for short, full in ABILITIES}
FULL = {short: full for short, full in ABILITIES}

#: Plafond de BAB. [E] MAX_BAB du Builder (ddobuilder-moteur §2.2).
MAX_BAB = 25
#: Stances de métamagie qui portent de la puissance de sort (scénario ``metamagics: True``) [D].
METAMAGIC_STANCES = ("Empower Spell", "Maximize Spell", "Intensify Spell")
#: Comportement par défaut des stances de vies passées épiques : "none" (fidélité §7 : stances User inactives
#: par défaut) ou "all" (surcharge ``scenario["epic_past_life_stances"] = "all"``), voir src#maint-notes-stats.
EPIC_STANCES_DEFAULT = "none"
#: Niveau de guilde supposé quand le scénario déclare ``boat`` sans ``guild_level`` : ``None`` = tous les
#: aménagements du bateau de ``GuildBuffs.xml`` (niveau 140 au plus). Niveau D : aucun cas d'or ne donne le niveau.
GUILD_LEVEL_DEFAULT = None
#: Niveau de classe maximal de la progression des rangs de compétence (MaxSkillForLevel, §5.10).
SKILL_LEVEL_CAP = 20


# --------------------------------------------------------------------------- PARAMS (round 7, design 1.3 / 1.4)
#: Every round-7 constant of this module: ``name -> (value, evidence, source)``. Evidence E exact rule or data text, M modelled,
#: C community statement, D hypothesis. Each D constant has a ``PARAM_RANGES`` entry so a sweep can move it; a behaviour change
#: that moves a number by more than 2 % is a named parameter (default on for E / M, off for D). Override per call with
#: ``compute(..., params={...})``.
PARAMS: dict = {
    "swf_alacrity": (False, "D", "AttackRates.xml (BAB 20 / 25 attacks per minute: SWF 138 / 140, TWF 98 / 100): the table cannot say whether "
                                 "its single-weapon rate already includes the +30 % Combat Style alacrity of the SWF feat line; off until the WP3 "
                                 "swing-count test decides, the value stays exported as alacrity_swf (upper bound of the interval)"),
    "dodge_maxdex_cap": (True, "C", "wiki Dodge_bonus (WK-DODGE): dodge is capped by the Max Dex Bonus of the armour / tower shield; before round 7 only "
                                    "builder_fidelity applied it. Read only when builder_fidelity is False (True keeps the Builder reading)"),
    "ac_shield_enchant": (False, "D", "ShieldEnchantment effects (+1..+3 shield enhancement, 2 effects in the XML) added to AC: whether the Builder total "
                                      "counts them is not established (AC residual -20 %, audit-stats-sheet 3)"),
    "dice_bonus_in_damage_bonus": (True, "M", "True keeps the old sheet: weapon damage_bonus includes the +b of [1dN+b]; False exports damage_bonus without it. "
                                              "damage_bonus_flat (without b) and dice_bonus are always exported so a consumer can apply b inside [W]"),
    "haste_pct": ({"melee": 15.0, "ranged": 15.0}, "E", "Haste is +15 % melee speed (wiki Attack_speed) and +15 % ranged speed (Update 49 release notes: 'we reduced the Ranged Attack Speed the Haste spell gave from 22% to 15%'), "
                                                      "an Enhancement bonus (only the highest Enhancement applies); Eldritch Blast gets none"),
    "uncanny_dodge_pct": (25.0, "E", "wiki Dodge_bonus / stance text: Uncanny Dodge activates a temporary +25 % dodge, uncapped"),
    "improved_uncanny_dodge_pct": (50.0, "E", "wiki Dodge_bonus: Improved Uncanny Dodge +50 % temporary dodge"),
    "reaper_min_level": (36, "D", "leveling_snapshot keeps Reaper trees only at level 36; a truncated build (compute(level=L)) drops its Reaper entries below this"),
    "truncate_enhancements": (True, "D", "compute(level=L) on a full build keeps the enhancement entries in their listed order while the heroic AP stay within "
                                         "4 x min(L, 20) (class trees only) and the destiny points within 4 x (L - 20); the purchase order is a proxy (no level field)"),
    "toggle_weights": ({"MeleePower": 1.0, "RangedPower": 1.0, "Weapon_Damage": 2.0, "Weapon_AttackAndDamage": 2.0, "Weapon_Attack": 0.5,
                        "Doublestrike": 2.0, "Doubleshot": 2.0, "WeaponAlacrityClass": 1.0, "Weapon_Alacrity": 1.0, "SneakAttackDice": 4.0,
                        "SpellPower": 0.3, "UniversalSpellPower": 0.5, "ImbueDice": 4.0},
                       "D", "relative worth of one point of each offensive effect, used only to pick one stance among mutually exclusive ones"),
    "toggle_exclude": (("Reaper", "Action Boost", "Blocking", "Combat Expertise", "Defensive Fighting", "Resilience", "Power Attack",
                        "Wellspring of Power"),
                       "D", "stances never switched on by toggles='auto': trade-offs priced elsewhere (Power Attack is modelled by damage.py), timed boosts "
                            "priced by the scenario boosts (Wellspring: 'for 30 seconds') or not offensive"),
    "toggle_exclusive_groups": (("Monk Stance", "Alchemist's Stone", "Vistani Fortune", "Reaction"), "E",
                                "stance group names whose members exclude each other: Stances.xml 'incompatible' lists, the Stone of the Scholar text "
                                "('only one Alchemist's Stone Toggle at a time'), the Vistani Fortune stances being the selections of ONE enhancement, "
                                "and the Alchemist Reactions (one reaction at a time, Stances.xml group 'Reaction')"),
    "toggle_max_burst_s": (30.0, "D", "a stance whose own text says 'for N seconds' with N <= this is a timed boost (Multitude of Missiles 20 s, Whirling "
                                      "Blades 15 s, Wellspring 30 s): priced by the scenario boosts, not left on; Vistani Fortune (60 s) and Might in Order "
                                      "(120 s) stay toggles, as the design lists them"),
    "vampirism_hp_per_hit": ({"Lesser Vampirism": 1.0, "Vampirism": 2.0, "Vampirism 1": 1.5, "Vampirism 2": 3.0, "Vampirism 3": 4.5}, "E",
                             "ItemBuffs.xml display_text: 1 hp per hit, 1d3 (mean 2), 1d2 (1.5), 2d2 (3), 3d2 (4.5); 'Vampirism 2 / 3: internal cooldown of 1 second'"),
    "regeneration_hps": ({"Regeneration": 1.0 / 60.0, "StrengthOfPurpose": 16.0 / 10.0, "Touch of Immortality": 3.0 / 15.0}, "E",
                         "ItemBuffs.xml display_text: 'regenerate 1 hit point a minute'; Strength of Purpose 'regenerate 16 Hit Points ... every 10 seconds'; "
                         "Touch of Immortality 'regenerate 2-4 Hit Points every 15 seconds' (mean 3)"),
    "regeneration_lesser_hps": (1.0 / 60.0, "D", "ItemBuffs.xml Lesser Regeneration: 'slowly heals the wearer', no number in the text"),
    "regeneration_improved_hps": (1.0 / 30.0, "D", "ItemBuffs.xml Improved Regeneration: 'slowly healing', no number in the text"),
    "regeneration_greater_hps": (1.0 / 10.0, "D", "ItemBuffs.xml Greater Regeneration: 'constantly healing', no number in the text"),
    "regeneration_effect_period_s": (60.0, "E", "stance text of Past Life: Primal Sphere: Fast Healing: 'each minute you heal ... 5 HP + 5 HP per 5 character levels'"),
    "sp_regen_base": (0.0, "E", "wiki Spell_Points: regeneration exists only out of combat in a public area (1 SP / 6 s) or from potions: 0 in combat"),
    "assume_skill_ranks": (True, "D", "a build without a skill grid gets maximum ranks in the skills that matter (flag skills_assumed in sheet['values']['assumed'])"),
}
#: Sweep ranges of the D constants (design 1.3.1). Booleans are given as the pair (False, True).
PARAM_RANGES: dict = {
    "swf_alacrity": (False, True), "ac_shield_enchant": (False, True), "reaper_min_level": (20, 36), "dodge_maxdex_cap": (False, True),
    "toggle_weights": ("uniform", "default"),       # structural D: every offensive point worth 1 vs the table above (only ranks exclusive stances)
    "toggle_exclude": ((), "default"),              # structural D: nothing excluded vs the table above
    "toggle_max_burst_s": (15.0, 60.0), "truncate_enhancements": (False, True), "regeneration_lesser_hps": (0.0, 1.0 / 6.0), "regeneration_improved_hps": (0.0, 1.0 / 6.0),
    "regeneration_greater_hps": (0.0, 1.0 / 3.0), "assume_skill_ranks": (False, True),
}
#: Feats whose alacrity is held back unless ``PARAMS["swf_alacrity"]`` is on (Combat Style +10 / +10 / +10 and the +30 specialty).
SWF_ALACRITY_FEATS = frozenset({"Single Weapon Fighting", "Improved Single Weapon Fighting", "Greater Single Weapon Fighting",
                                "Single Weapon Specialty"})
#: Item names that put a weapon in each alacrity bucket (WeaponGroupings.xml group names and the Item values of the alacrity effects).
ALACRITY_GENERIC = {"all": frozenset({"All"}), "melee": frozenset({"Melee"}), "ranged": frozenset({"Ranged", "All Ranged"}),
                    "thrown": frozenset({"Thrown"}), "bow": frozenset({"Bow"}), "crossbow": frozenset({"Crossbow"}),
                    "repeater": frozenset({"RepeatingCrossbow"}), "spell": frozenset({"Spell", "Spells"})}
ALACRITY_BUCKETS = tuple(ALACRITY_GENERIC)
#: Effect types that make a stance "offensive" (audit-dps-weapon fix 3, design S1).
OFFENSIVE_TYPES = frozenset({"MeleePower", "RangedPower", "Weapon_Damage", "Weapon_AttackAndDamage", "Weapon_Attack", "Doublestrike", "Doubleshot",
                             "WeaponAlacrityClass", "Weapon_Alacrity", "SneakAttackDice", "SpellPower", "UniversalSpellPower", "ImbueDice",
                             "WeaponDamageBonusClass", "WeaponAttackBonusClass", "Weapon_DamageCritical", "Weapon_AttackAndDamageCritical"})
HASTE_BUFFS = frozenset({"Haste"})
#: Spells of Spells.xml absent from SelfAndPartyBuffs.xml whose effects are verified as plain buffs (evidence S-0456 / S-0459). Others (Shillelagh:
#: requirements and stacks, Blighted Bite, Evolution...) are not modelled by the caller and keep the unknown-buff warning.
SPELL_BUFF_FALLBACK = frozenset({"Bear's Endurance", "Plant Growth"})

# Skills that take the armor check penalty (frame MC2-LBi392Y f_00280 confirms Balance / Jump / Tumble; the Builder source settles the rest).
# [E] GlobalSupportFunctions.cpp:1151 (ArmorCheckPenalty_Multiplier) + BreakdownItemSkill.cpp:126-150: the penalty (armor side and shield side)
# is applied x1 to Balance, Hide, Jump, Move Silently, Tumble and x2 to Swim.
ACP_MULTIPLIER = {"Balance": 1, "Hide": 1, "Jump": 1, "Move Silently": 1, "Tumble": 1, "Swim": 2}


def _param(name: str, override: dict | None = None):
    """Value of a PARAMS entry, or the per-call override."""
    if override and name in override:
        return override[name]
    return PARAMS[name][0]

#: Plafond des tomes par niveau de personnage [E] (Life.cpp, ddobuilder-moteur §5.1).
TOME_CAPS = ((2, 2), (6, 3), (10, 4), (14, 5), (18, 6), (21, 7))

#: Caractéristique clé de chaque compétence [E] (règles du jeu).
SKILL_ABILITY = {
    "Balance": "Dexterity", "Bluff": "Charisma", "Concentration": "Constitution", "Diplomacy": "Charisma",
    "Disable Device": "Intelligence", "Haggle": "Charisma", "Heal": "Wisdom", "Hide": "Dexterity",
    "Intimidate": "Charisma", "Jump": "Strength", "Listen": "Wisdom", "Move Silently": "Dexterity",
    "Open Lock": "Dexterity", "Perform": "Charisma", "Repair": "Intelligence", "Search": "Intelligence",
    "Spellcraft": "Intelligence", "Spot": "Wisdom", "Swim": "Strength", "Tumble": "Dexterity",
    "Use Magic Device": "Charisma",
}
#: Skills not usable untrained (ddowiki Skills table, "Usable while Untrained? = No") [E]: 0 ranks give a total of 0, not the ability modifier.
TRAINED_ONLY_SKILLS = frozenset({"Perform", "Spellcraft", "Open Lock", "Disable Device", "Use Magic Device"})
#: Compétence qui alimente la puissance de sort de chaque élément [E] (§5.7) ; défaut Spellcraft.
SPELL_POWER_SKILL = {"Positive": "Heal", "Negative": "Heal", "Sonic": "Perform", "Repair": "Repair", "Rust": "Repair"}
#: Classes with several CastingStat entries in the Builder data (the cache keeps the first one only); the SP bonus uses the highest [E] (Class.cpp:249).
SP_CASTING_STATS = {"Favored Soul": ("Charisma", "Wisdom")}
SPELL_ELEMENTS = ("Acid", "Chaos", "Cold", "Electric", "Evil", "Fire", "Force", "Good", "Lawful", "Light",
                  "Light/Alignment", "Negative", "Physical", "Poison", "Positive", "Repair", "Rust", "Sonic", "Untyped")
SPELL_SCHOOLS = ("Abjuration", "Conjuration", "Divination", "Enchantment", "Evocation", "Illusion",
                 "Necromancy", "Transmutation", "Fear", "Rune Arm")
#: Effets qui s'ajoutent au bonus de dégâts / d'attaque d'une arme [E] §5.11 (``*DamageType`` = Weapon Focus / Specialization).
WEAPON_DAMAGE_TYPES = frozenset({"Weapon_Damage", "Weapon_AttackAndDamage", "WeaponDamageBonusClass",
                                 "WeaponDamageBonusDamageType"})
WEAPON_ATTACK_TYPES = frozenset({"Weapon_Attack", "Weapon_AttackAndDamage", "WeaponAttackBonusClass",
                                 "WeaponAttackBonusDamageType"})
SAVES = (("save_fort", "Fortitude", "fort", "Constitution"), ("save_ref", "Reflex", "ref", "Dexterity"),
         ("save_will", "Will", "will", "Wisdom"))
#: Nom du style de combat actif -> libellé (feuille d'arme). Ordre = priorité.
STYLE_STANCES = (("Sword and Board", "Sword and Board"), ("Two Weapon Fighting", "Two Weapon Fighting"),
                 ("Two Handed Fighting", "Two Handed Fighting"), ("Unarmed", "Unarmed"),
                 ("Thrown Weapon", "Thrown Weapon"), ("Ranged Combat", "Ranged Combat"),
                 ("Single Weapon Fighting", "Single Weapon Fighting"))
