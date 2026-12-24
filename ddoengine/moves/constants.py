"""Constants of the move operators and ``MoveError``; every non-exact value carries its evidence tag and date.
Depends on ``buildmodel`` and ``catalog`` only (``ABILITIES``, ``ITEM_ML_CAP``). Nothing here is ever rebound at run time."""
from __future__ import annotations

from .. import buildmodel as bm
from .. import catalog


MOVES_VERSION = "2"


ABILITIES = bm.ABILITIES


FROZEN_FEAT_SLOTS = ("Alter Dark Gift", "Dark Gift Upgrade")   # [D] D14: the dark-gift slot and its upgrade are copied from the seed, 2026-11-06


MAX_FIXPOINT_ROUNDS = 4                                        # [D] design 7.2: at most 4 fixpoint rounds of the repair pipeline, 2026-11-06


OP_PROB_GEOMETRIC = 0.5                                        # [D] design 7.2: 1..3 operators per mutation, geometric p = 0.5, 2026-11-06


MAX_OPS = 3                                                    # [D] design 7.2, 2026-11-06


AP_SHIFT_MAX = 8                                               # [D] design 7.2: ap_shift moves k in 1..8 AP, 2026-11-06


ABLATION_MIN = 0.01                                            # [D] design 7.2 quarantine: novelty must pay at least this much of W, 2026-11-06


IMPROVISED_MAX_SHARE = 0.25                                    # [D] design 7.2 quarantine: share of a population allowed to be improvised, 2026-11-06


WEIGHT_FLOOR = 0.05                                            # [D] design 7.2: adaptive operator probability floor 5%, 2026-11-06


TRANSPLANT_MAX_SHARE = 0.10                                    # [D] design 7.2: transplant at most 10% of draws, 2026-11-06


CLASS_SHIFT_MAX_SHARE = 0.15                                   # [D] design 7.2: class_shift at most 15% of draws, 2026-11-06


FEAT_FILL_MAX_OPTIONS = 60                                     # [D] cap on the feat options scored per empty slot (every legal feat when fewer; 15-40 typical), review F2, 2026-11-06


FEAT_FILL_REPEAT_OPTIONS = 5                                   # [D] further slots of one type re-score only the 5 best earlier options plus the options the earlier slots could not take, 2026-11-06


FEAT_FLOOR_WEIGHT = 0.4                                        # [D] weight of a feat the catalog has no frequency for (uniform part of D21), 2026-11-06


KB_ITEM_FLOOR = 0.3                                            # [D] weight floor of an enhancement item with no KB support, 2026-11-06


CHAIN_MAX = 4                                                  # [D] longest prerequisite chain feat_chain will add, 2026-11-06


GEAR_NEVER_TOLERATED = frozenset({"gear.requirement", "gear.minor_artifact", "gear.arcane_failure", "gear.shield_proficiency"})   # [D] seed gear with these errors is repaired, never tolerated (F1, F2), 2026-11-06


FILL_MAX_OPTIONS = 8                                           # [D] legal purchases scored per step of fill_unspent (best KB weight first), round 3, 2026-11-07


FILL_MAX_STEPS = 60                                            # [D] purchases of one fill_unspent call (heroic AP 104 at most, 1 AP per purchase), round 3, 2026-11-07


CHECK_MEMO_MAX = 1024                                          # [D] reports kept by MoveContext.check (about 1.5 KB report + 15 KB key each, about 17 MB per MoveContext, one per pool worker), engine loop 31, 2026-12-13


RANDOM_CHUNK = 5                                               # [D] random_legal draws between two feasibility checks (10 checks for 50 steps, 0.07 s each), round 3, 2026-11-07


RANDOM_RETRIES = 4                                             # [D] a rejected chunk is redrawn with n, n/2, n/4, n/8 steps, round 3, 2026-11-07


FEAS_ROUNDS = 200                   # [D] round 4: rounds of the feasibility climb of random_legal_ex (an infeasible seed is repaired toward the engine lock and the hard floors once, then sampled from; the two Eldritch Blast warlock engine seeds of the premium pool needed 25 and 150 rounds of 6 tries, 40 s and 126 s on a quiet machine; 120 rounds left the second one 'fragile'), 2026-11-08


CLIMB_EHP_BONUS = 0.02              # [D] round 4: weight of the robust EHP ratio in the key of the feasibility climb (a 0.5 plateau of the verdict floor is crossed by a 0.1 EHP gain), 2026-11-08


CLIMB_EHP_CAP = 3.0                 # [D] round 4: the EHP ratio counts up to this value in the climb key, 2026-11-08


FEAS_TRIES = 6                      # [D] round 4: random moves tried per climb round, the one with the lowest violation is kept, 2026-11-07


FILL_SCORED_STEPS = 6                                          # [D] purchases per resource chosen by new objective evaluations; later ones reuse the measured gains, then the KB weight (bounds a 30-AP fill to about 20 evaluations), round 3, 2026-11-07


SHIFT_PICKS = 12                                               # [D] purchases of one ap_shift / destiny_shift target (the default 3 left half of the points unspent), round 3, 2026-11-07


FIT_GEAR_ROWS = 10                                             # [D] candidate items scored per slot by fit_gear (4 from the KB pool, the rest from the tier pool), round 3, 2026-11-07


FIT_GEAR_KB_ROWS = 4                                           # [D] of which at most this many from the engine / kit / related KB rows, round 3, 2026-11-07


FILL_NEW_TREES = 8                                             # [D] untouched trees whose purchases are scored when no held tree can take the points, round 3, 2026-11-07


FILL_LAMBDA = 3.0                                              # [D] violation weight of the fill score: same as generate.LAMBDA_VIOLATION (design 4.3), 2026-11-07


FEAT_MEMORY_TOP = 5                                            # [D] round 4: while seeds are built, a slot type already scored by an earlier seed re-scores only this many best remembered feats plus the feats never scored, 2026-11-07


VALUE_POOL_MIN = 2.0                                           # [D] round 4: lowest static value prior (Hitpoints 3, PRR / MRR / dodge / melee power 2) a feat needs to join the scored pool by value, 2026-11-07


FEAT_FILL_VALUE_OPTIONS = 8                                    # [D] round 4: feats per empty slot added to the scored pool by their static value prior (hit points, PRR, MRR, dodge, DCs, spell power), 2026-11-07


FEAT_FILL_FINAL_OPTIONS = 12                                   # [D] feats scored per empty slot by the final fill (best KB weight first, blocked chains last), round 3, 2026-11-07


ABILITY_MAX = 18                                               # [E] point-buy cap, legal.POINT_COST table 8..18




DEFAULT_WEIGHTS = {                                            # [D] initial operator weights (design 7.2: D initial values), 2026-11-06
    "feat_swap": 10.0, "feat_fill": 5.0, "feat_chain": 6.0, "feat_reorder": 3.0, "ap_shift": 12.0, "item_swap": 12.0,
    "selection_swap": 6.0, "tree_swap": 5.0, "destiny_swap": 4.0, "destiny_shift": 5.0, "class_shift": 4.0,
    "race_swap": 1.5, "stat_shift": 5.0, "gear_swap": 12.0, "weapon_retarget": 2.0, "augment_swap": 6.0,
    "filigree_swap": 3.0, "transplant": 4.0, "stance_toggle": 0.0,
}


SINGLETON_COMPONENTS = ("race", "alignment", "class_split", "stats", "filigrees", "stances")


CROSSOVER_KINDS = ("x_feats", "x_tree", "x_destiny", "x_gear", "x_split")


class MoveError(Exception):
    """A move was asked for something it cannot do. The message ends with ``Fix: ...``."""


ITEM_ML_CAP = catalog.ITEM_ML_CAP     # [E] level cap 36; the 5 sites that hard-coded it now read the cap of the context (round 7)


# Findings of the round-3 expert review (src#maint-generator-eval "Expert review, round 3"): a Human with Adaptability and Greater
# Adaptability on the same dump ability, Dwarf Weapon Training for pick and hammer on an axe build, ranged-only feats on a melee
# build, weapon-style feats on a caster, quarterstaff elements on a dagger thrower, a Favored Soul feat below its level threshold. The
# operators draw from KB donors and uniform pools, so these come back after every move; ``normalize`` removes them from each
# committed child and from each seed, deterministically, with the reason in the provenance (``repair:normalize``).
DUMP_RANKS = 2                      # [D] the lowest two abilities of the build's stat priority are dump stats for an ability choice, 2026-11-07


_VALUE_TYPES = {                    # [D] static value prior of a feat by the effect types it has, used only to order fillers whose KB weight is the floor, 2026-11-07
    "Hitpoints": 3.0, "HitpointsPercent": 3.0, "SpellDC": 3.0, "UniversalSpellPower": 3.0, "SpellPower": 3.0, "SpellPoints": 3.0,
    "SpellPenetration": 2.5, "PRR": 2.0, "MRR": 2.0, "DodgeBonus": 2.0, "SpellCriticalChance": 2.5, "SpellCriticalDamage": 2.5,
    "MeleePower": 2.0, "RangedPower": 2.0, "Doublestrike": 2.0, "Doubleshot": 2.0, "SaveBonus": 1.0, "SkillBonus": 0.2}


RETIRE_BY_VALUE = True              # [D] a feat that replaces a dead one is chosen by its static value prior before its KB weight (Toughness, DCs, spell power), 2026-11-07


SCHOOLS = ("Abjuration", "Conjuration", "Divination", "Enchantment", "Evocation", "Illusion", "Necromancy", "Transmutation")   # [E] cache spell schools




FOCUS_MIN_SHARE = 0.25              # [D] a second school is kept for its foci when it carries at least this share of the rotation damage, 2026-11-07


FOCUS_FAMILIES = ("Spell Focus", "Greater Spell Focus", "Spell Specialty")      # [E] feats named "<family>: <school>" in the cache


FOCUS_DEAD_SHARE = 0.05             # [D] a Spell Focus / Spell Specialty pick on a school with less than this share of the rotation damage is disclosed as off-rotation, 2026-11-11


_DMG_WORDS = ("Slashing Weapons", "Piercing Weapons", "Bludgeoning Weapons", "Ranged Weapons", "Thrown Weapons")


_DMG_GROUPS = {"Slashing": "Slashing Weapons", "Piercing": "Piercing Weapons", "Bludgeoning": "Bludgeoning Weapons"}   # [E] weapon group to feat family, cache feats


DISABLED = ("stance_toggle",)                       # [D] stances are not genes (D14)
