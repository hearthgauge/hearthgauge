"""Constants and the hand-coded rule table of the legality checker: caps, level grids, content tiers (F2P / VIP lists),
the ``RULES`` code -> text/level/source table and ``RULES_VERSION``. Pure data, depends on nothing in the package."""
from __future__ import annotations

from pathlib import Path

from .. import buildmodel as bm


ROOT = Path(__file__).resolve().parents[2]
RULES_VERSION = "2026-11-06"

# --------------------------------------------------------------------------- constants

ABILITIES = bm.ABILITIES
POINT_COST = bm.POINT_COST                        # [E] AbilitySpend table 8..18
STD_FEAT_LEVELS = (1, 3, 6, 9, 12, 15, 18)        # [M] ddowiki Feats / Advancing a level; KB 100/107 exact, 2026-11-06
ABILITY_RAISE_LEVELS = tuple(range(4, 37, 4))     # [M] ddowiki Legendary levels (9 raises, 4..36), validite.md B3, 2026-10-23
HEROIC_LEVELS = 20
MAX_CLASSES = 3                                   # [M] ddowiki Multiclassing, validite.md A3, KB 107/107
HEROIC_AP = bm.HEROIC_AP                          # [M] 4 AP per heroic level, ddowiki Enhancements
MAX_RACIAL_TOME_AP = bm.MAX_RACIAL_TOME_AP        # [M] Tome of Enhancement (Racial) +3 max, ddowiki
MAX_UNIVERSAL_AP = bm.MAX_UNIVERSAL_AP            # [M] 4 Tomes of Universal Enhancement, ddowiki
DESTINY_DP_BASE = bm.DESTINY_DP_BASE              # [M] 76 DP at level 36 (12 + 4 x 16), ddowiki Epic Destinies
DESTINY_DP_BONUS_MAX = bm.DESTINY_DP_MAX - bm.DESTINY_DP_BASE   # [M] KB maximum total 91 (open question Q2)
MAX_CLASS_UNIVERSAL_TREES = 6                     # [M] ddowiki Enhancements: 6 class/universal trees + 1 racial
MAX_RACIAL_TREES = 1
MAX_DESTINY_TREES = 3                             # [M] ddowiki Epic Destinies
MAX_REAPER_TREES = 3                              # [D] three Reaper trees exist in the cache
ALTER_DARK_GIFT = "Alter Dark Gift"               # [M] optional dark-gift swap slot, KB 65/107 builds use it, 2026-11-06
ALTER_DARK_GIFT_LEVEL = 4                         # [M] level of the slot in 64 of 65 uses (one author wrote 9), 2026-11-06
# AP costs that Update 81.4 (2026-10-07) lowered, as (tree, InternalName): cost before. [M] ddocompendium Update 81.4 ("Light of Hope and
# Light of Glory: AP cost reduced to 1", "Sacred Strike V ... 1", "Violence Begets Violence ... 1") and the Sacred Fist tree page of the
# same site, still showing 2 AP for these four elements, 2026-11-07. Used only for the min_spent count of a build edited before the update.
UPDATE_814_DATE = "2026-10-07"
LEGACY_ELEMENT_COST = {("Sacred Fist", "SFLightOfHope"): 2, ("Sacred Fist", "SFLightOfGlory"): 2,
                       ("Sacred Fist", "SFSacredStrikeV"): 2, ("Sacred Fist", "SFViolenceBegetsViolence"): 2}
PLAYABLE_ALIGNMENTS = ("Lawful Good", "Neutral Good", "Chaotic Good", "Lawful Neutral", "True Neutral",
                       "Chaotic Neutral")         # [M] ddowiki Alignment: no Evil alignments, validite.md 0.1
MODES = ("strict", "lenient", "audit")
CONTENTS = ("f2p", "vip", "premium")
# Feats whose "slot" label in a Build is an acquisition kind, not a feat slot (granted, not trained at a level).
GRANTED_LABELS = frozenset({"EpicDestinyTree", "UniversalTree", "Special", "Favor", "Automatic", "HeroicPastLife",
                            "RacialPastLife", "IconicPastLife", "EpicPastLife"})
TREE_KINDS = ("class", "racial", "universal", "destiny")

# Content access tables [D] src#maint-complements-acces-vip-f2p sections 2-3, 2026-10-23 (prices and VIP status may change).
F2P_CLASSES = frozenset({"Barbarian", "Bard", "Cleric", "Fighter", "Paladin", "Ranger", "Rogue", "Sorcerer", "Wizard",
                         "Druid", "Monk", "Warlock", "Sacred Fist", "Dark Apostate", "Stormsinger", "Blight Caster",
                         "Dark Hunter", "Acolyte of the Skin"})
VIP_CLASSES = F2P_CLASSES | {"Alchemist", "Dragon Lord", "Dragon Disciple", "Arcane Trickster", "Wild Mage"}
F2P_RACES = frozenset({"Human", "Elf", "Dwarf", "Halfling", "Dragonborn", "Drow", "Gnome", "Half-Elf", "Half-Orc",
                       "Tiefling", "Wood Elf"})
VIP_RACES = F2P_RACES | {"Warforged", "Aasimar", "Shifter", "Tabaxi", "Eladrin", "Dhampir", "Duergar", "Deep Gnome"}

_RULE_ROWS = [
    # code, text, level, source
    ("class.unknown", "class name not found in the cache", "E", "cache.classes"),
    ("class.levels_total", "class levels must total min(level, 20) heroic levels", "M", "ddowiki Advancing a level"),
    ("class.loader_repair", "the loader repaired a header / level-order disagreement (consecutive blocks): warning only", "E",
     "build coherence; 2026-12-16"),
    ("class.header_mismatch", "the class totals of the header (class_levels) differ from the class order (classes_by_level)", "E", "build coherence"),
    ("class.max3", "at most 3 classes (an archetype counts as a class)", "M", "ddowiki Multiclassing; validite.md A3"),
    ("class.archetype_with_base", "an archetype and its base class cannot both be taken", "M", "ddowiki Archetype; validite.md A2"),
    ("class.two_variants_same_base", "two archetypes of the same base class cannot both be taken", "M", "ddowiki Archetype"),
    ("class.not_accessible", "class not accessible with the chosen content access", "D", "acces-vip-f2p.md"),
    ("race.unknown", "race name not found in the cache", "E", "cache.races"),
    ("race.access", "race not accessible with the chosen content access", "D", "acces-vip-f2p.md"),
    ("race.iconic_class", "iconic race whose first class is not its iconic class (warning only)", "D", "ddowiki Iconic Heroes; KB many builds"),
    ("alignment.none", "the classes of the split share no playable alignment", "E", "class alignments, ddowiki Alignment"),
    ("alignment.invalid", "alignment not allowed by every class of the split", "E", "class alignments, ddowiki Alignment"),
    ("alignment.undeclared", "alignment not declared (first legal alignment assumed; an error in strict mode)", "D", "legal.py, review F10"),
    ("stats.range", "creation ability scores must be 8..18", "E", "AbilitySpend table"),
    ("stats.point_buy", "point-buy cost exceeds the point-buy pool", "E", "AbilitySpend table"),
    ("stats.pool", "point-buy pool not offered to this race", "E", "race.build_points"),
    ("stats.levelups", "ability raises: at most 9, at levels 4, 8, ..., 36", "M", "ddowiki Legendary levels; validite.md B3"),
    ("stats.tome", "inherent ability tome must be 0..8", "E", "stats.TOME_CAPS"),
    ("stats.missing", "creation ability scores unknown", "D", "legal.py"),
    ("feat.unknown", "feat name not found in the cache", "E", "cache.feats"),
    ("feat.acquire", "feat cannot be trained (automatic, favor, past life or unlock feat)", "E", "feat.acquire"),
    ("feat.slot_missing", "no feat slot of a compatible type at that level", "E", "class/race/Epic feat_slots"),
    ("feat.group", "feat does not belong to the group of the slot it was declared in", "E", "feat.groups, slot choices"),
    ("feat.prereq", "feat prerequisite not met at the level it is taken", "E", "feat.requirements"),
    ("feat.none_of", "feat excluded by a feat or condition the build has", "E", "feat.requirements none_of"),
    ("feat.dupes", "feat taken more often than max_times", "E", "feat.max_times"),
    ("feat.level_unknown", "feat level not declared: placed against the whole slot supply", "D", "legal.py"),
    ("feat.slot_unlabelled", "feat slot label absent", "D", "legal.py, decision D23"),
    ("feat.slot_empty", "feat slot left empty (a slot that no legal feat of the build can fill is not reported)", "M", "slot supply; B5 2026-11-07"),
    ("feat.style_mismatch", "fighting-style feats of a chain the build's weapons never put in the matching stance", "E",
     "feat effects require the style stance; Stances.xml auto_reqs; ddowiki Two weapon fighting"),
    ("skill.points", "skill ranks required by prerequisites exceed the skill points available", "M", "cache scan: 8 Skill requirements"),
    ("skill.grid", "skill points spent at a heroic level exceed the points that level gives (class + Intelligence modifier + race)", "M",
     "ddowiki Skills; DDO Builder grids: 0 of 6 saved grids overspend a level"),
    ("tree.unknown", "tree not found in the cache", "E", "cache.trees"),
    ("tree.legacy", "legacy tree (replaced by a current version)", "E", "cache.trees legacy"),
    ("tree.access", "tree requirement not met (class, race, unlock)", "E", "tree.requirements"),
    ("tree.count_class_universal", "at most 6 class and universal trees with AP", "M", "ddowiki Enhancements; validite.md 0.1"),
    ("tree.count_racial", "at most 1 racial tree", "M", "ddowiki Enhancements"),
    ("tree.count_destiny", "at most 3 epic destiny trees", "M", "ddowiki Epic Destinies"),
    ("tree.tier5", "Tier 5 enhancements in at most one tree (one heroic, one destiny)", "M", "ddowiki Enhancements; Epic Destinies"),
    ("item.unknown", "tree element not found in the cache", "E", "cache.trees"),
    ("item.rank", "ranks above the current maximum", "E", "item.ranks"),
    ("item.rank_legacy", "ranks above the current maximum (pre U81.4 build, judged on the declared ranks)", "E", "item.ranks"),
    ("item.selection", "selection not offered by the element", "E", "item.selections"),
    ("item.req", "element requirement not met (class level, character level, prerequisite element, feat)", "E", "item.requirements"),
    ("item.min_spent", "AP spent before this element are below its min_spent (a tree listing that holds only core abilities is "
     "incomplete: warning outside strict)", "E", "item.min_spent"),
    ("item.cost_legacy", "AP cost of an element changed in Update 81.4: a build last edited before 2026-10-07 is judged on the old cost "
     "for the min_spent count (warning)", "M", "ddocompendium Update 81.4 (2026-10-07); Sacred Fist tree page before 81.4"),
    ("item.exclusive", "two elements of the same exclusive group (capstone, unique choice)", "E", "Exclusive requirement"),
    ("ap.budget", "action points spent exceed the budget (80 + racial + universal)", "M", "ddowiki Enhancements; validite.md B1"),
    ("dp.budget", "destiny points spent exceed 76 + bonus", "M", "ddowiki Epic Destinies; validite.md B5"),
    ("reaper.budget", "reaper points spent exceed the declared Reaper budget", "D", "Access.reaper_points"),
    ("reaper.trees", "at most 3 Reaper trees", "D", "cache.trees kind reaper"),
    ("meta.undeclared", "input not declared by the build", "D", "decision D7"),
    ("meta.access", "declared input above what the access allows", "D", "decision D10"),
    ("meta.level", "build level is not 36: budgets evaluated as at level 36", "D", "decision D11"),
    ("gear.unresolved", "gear line did not resolve to a known item", "E", "gear.resolve"),
    ("gear.slot", "item cannot be worn in the slot it was placed in / no free slot", "E", "item.slots"),
    ("gear.level", "item minimum level above the build level", "E", "item.min_level"),
    ("gear.augment_level", "augment minimum level above the build level (warning)", "E", "augment.min_level; 2026-12-16"),
    ("gear.twohander", "two-handed weapon together with an off-hand item", "M", "ddowiki Weapon"),
    ("gear.restricted_slot", "an item sits in a slot that another worn item blocks (RestrictedSlots)", "E",
     "DDO Builder V2 27b87a15 Build.cpp SetGear (setting an item clears its RestrictedSlots) and EquippedGear.cpp IsSlotRestricted (the slot is shown as cannot-equip)"),
    ("gear.augment", "augment does not fit any slot of the item", "E", "item.augment_slots"),
    ("gear.proficiency", "weapon or armor proficiency feat missing", "D", "legal.py"),
    ("gear.requirement", "item requirement not met (race, construct, feat granted by any source)", "E", "item.requirements"),
    ("gear.minor_artifact", "at most one Minor Artifact can be equipped", "M", "ddowiki Minor Artifact; src#maint-equipement"),
    ("gear.filigree_artifact", "<ArtifactFiligree> lines with no worn Minor Artifact to carry them (opt-in: check_gear(filigrees=True))", "M",
     "src#maint-mecaniques 564; 2026-12-07"),
    ("gear.filigree_sentient", "<Filigree> lines with no sentient-capable Weapon1 or below level 20 (opt-in)", "M",
     "src#maint-mecaniques 558-564, src#maint-equipement line 71; 2026-12-07"),
    ("gear.filigree_sentient_count", "more than 10 sentient filigrees (warning, opt-in)", "M", "src#maint-mecaniques 558; 2026-12-07"),
    ("gear.filigree_artifact_count", "more artifact filigrees than the Minor Artifact holds: 3 (ML29), 4 (ML30-32), 5 (ML33+) (warning, opt-in)",
     "M", "src#maint-mecaniques 564; 2026-12-07"),
    ("gear.filigree_duplicate", "the same filigree listed twice on one carrier (sentient weapon or artifact; opt-in)", "M",
     "src#maint-mecaniques 558; 2026-12-16"),
    ("gear.filigree_total", "more worn filigrees than the level allows: 11 (20-28), 13 (29), 14 (30-32), 15 (33+) (warning, opt-in)", "M",
     "mecaniques.md 560; 2026-12-07"),
    ("gear.arcane_failure", "an arcane caster (10+ arcane levels) wears armour or a shield with arcane spell failure that nothing in the build "
     "removes (error in strict, warning otherwise)", "M", "ddowiki Arcane spell failure; item armor.arcane_spell_failure; tree effects ArcaneSpellFailure(Shields); round 3 2026-11-07"),
    ("gear.shield_proficiency", "shield worn without Shield Proficiency (General) or Tower Shield Proficiency (error in strict, warning otherwise)",
     "E", "feats Shield Proficiency (General), Tower Shield Proficiency; round 3 2026-11-07"),
    ("item.choice_link", "an enhancement selection tied to another element's selection (Greater Adaptability differs from Adaptability, Weapon "
     "Training II-IV equals the previous tier, Undead Augmentation / Nature's Defense differ)", "E", "cache tree descriptions; round 3 2026-11-07"),
    ("feat.class_threshold", "feat whose benefit needs a class level share (Knowledge of Battle: Favored Soul levels >= half of the heroic levels) "
     "that the class split does not reach (warning)", "E", "cache feat descriptions; round 3 2026-11-07"),
    ("feat.alignment_half", "feat with an effect gated by an alignment stance the build's alignment does not give (warning)", "E",
     "cache feat effects, Stances.xml; round 3 2026-11-07"),
]
RULES: dict[str, dict] = {c: {"text": t, "level": lv, "source": s, "date": RULES_VERSION} for c, t, lv, s in _RULE_ROWS}

# Codes whose severity depends on the mode: unknown names are errors only in strict. skill.grid: 6 of the 83 ddobuildhub grids of the KB
# overspend a level (planner data, not game-verified), so they are warnings outside strict (DDO Builder saves: 0 of 6 overspend), 2026-11-06.
_SOFT_IN_LOOSE = {"class.unknown", "race.unknown", "feat.unknown", "tree.unknown", "item.unknown", "tree.legacy",
                  "meta.undeclared", "stats.missing", "gear.unresolved", "skill.grid", "item.choice_link"}
