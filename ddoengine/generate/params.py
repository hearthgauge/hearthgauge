"""Constants, defaults and error types of the generator: every number of GENERATOR-DESIGN.md sections 9 and 10 lives here, plus the
paths (``CACHE_DIR``, ``STATE_DIR``, ``OUT_DIR``). Depends on ``objectives`` only (for ``DEFAULT_OPTIONS``); every other submodule reads it."""
from __future__ import annotations

import os
from pathlib import Path

from .. import objectives


ROOT = Path(__file__).resolve().parent.parent.parent


OUT_DIR = ROOT / "data" / "generated"


CACHE_DIR = ROOT / "data" / "cache" / "generate"


GENERATE_VERSION = "9"        # 9: owner decision 2026-12-23, the leveling side of the final score and the leveling-v2 sidecar are read at Reaper 1 (leveling_score.LEVELING_DIFFICULTY), no longer hard: old checkpoints and stored runs are not resumed; 8: engine loop 143, feat_dependents indexes one_of prerequisites and repair_feats._with_feats keeps the caller's protected set (generator draws change; old checkpoints are not resumed); 7: engine loop 126, select_proposals skips an accepted pick an earlier pick dominates on vector_full_lo and on the role metric (old checkpoints are not resumed); 6: engine loop 121, class_shift refuses archetype / base pairs legal.check rejects and crossover x_feats keeps the prerequisites of kept feats (generator draws change; old checkpoints are not resumed); 5: engine loop 112, the epsilon-duplicate range is measured over feasible survivors, finalists skip an objective that is None for every entry, move provenance is per caller (old checkpoints are not resumed); 4: engine loop 96, stat_shift records the whole parent / child ability delta and ablation restores it, buildopt keeps the parent abilities without --stats (old checkpoints are not resumed); 3: engine loop 91, crowding skips a constant objective, a kick is the only job of its chain, a local round is exactly LOCAL_BATCH (old checkpoints are not resumed); 2: run id keyed on the options, per-process checkpoint files, throttled checkpoints (review fixes F03/F04/F17)


def _default_state_dir() -> Path:
    """Where checkpoints live: outside a cloud-synced repository tree when the OS offers a local folder (a sync client that holds
    ``state.pkl`` open made ``os.replace`` fail, finding F04/F17). ``DDOENGINE_STATE_DIR`` overrides; the fallback is ``CACHE_DIR``."""
    env = os.environ.get("DDOENGINE_STATE_DIR")
    if env:
        return Path(env)
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / "ddoengine" / "generate" if local else CACHE_DIR


STATE_DIR = _default_state_dir()


BUDGET_PROFILES = {"fast": 1200, "standard": 4000, "deep": 12000}   # [D] design 9.2, tier-1 memo-miss units, 2026-11-06


SPLIT_SEED, SPLIT_LOCAL, SPLIT_NSGA, SPLIT_POLISH = 0.10, 0.40, 0.40, 0.10   # [D] design 9.2, 2026-11-06


LAMBDA_VIOLATION = 3.0           # [D] design 4.3: local search maximises W_mid - 3 x violation, 2026-11-06


LAHC_HISTORY = 20                # [D] design 9.2 B, 2026-11-06


STALL_STEPS = 40                 # [D] design 9.2 B: plateau rescue after 40 steps without improvement, 2026-11-06


MAX_FAILED_KICKS = 3             # [D] design 9.2 B: a restart ends after 3 failed kicks, 2026-11-06


NSGA_POP = 48                    # [D] design 9.2 C, 2026-11-06


P_CROSS = 0.4                    # [D] design 9.2 C, 2026-11-06


RESCORE_EVERY = 5                # [D] design 9.2 C / D5: survivors judged on vector_lo every K = 5 generations, 2026-11-06


NICHE_MAX = 6                    # [D] design 9.2 C: at most 6 survivors per niche, 2026-11-06


EPS_DEDUP = 0.005                # [D] design 9.2 C: objective epsilon of 0.5% of the range, 2026-11-06


HV_PATIENCE, HV_MIN_GAIN = 6, 0.005   # [D] design 9.2 C: stop when the hypervolume improves < 0.5% for 6 generations, 2026-11-06


TIER2_MAX = 24                   # [D] design 6.2: finalists evaluated at tier 2, 2026-11-06


MIN_PICK_DISTANCE = 0.25         # [D] design 9.3: structural distance between picks, 2026-11-06


#: Round 4 (generator-eval section 6 item 11): the finalists must offer at least ``CHARACTERS_PER_PICK x n_proposals`` characters (builds at
#: least ``MIN_PICK_DISTANCE`` apart structurally) to the selection, so that the picks the gates refuse can be replaced by the next
#: non-variant. [C] measured on the round-3 final runs of 2026-11-07 (a local diagnostic run of the generator): thrower premium offered 1
#: character from its Pareto front and lost 5 of 6 candidates tried to the audit gate; melee-snb vip tried 5 and lost 3. About half of the
#: candidates the selection hands to the gates are refused, so 2 characters per pick.
CHARACTERS_PER_PICK = 2


#: Round 4: a gate refusal says something about the character, not about one build of it. After this many refusals of builds within
#: ``MIN_PICK_DISTANCE`` of each other, the selection moves on to the next non-variant instead of handing the gates every further variant
#: (melee-swf f2p: the sturdy role sent 14 variants of the same two characters to the audit, 17 audits for one delivered pick). The gates
#: themselves are unchanged. [D] 2 tries per character leaves room for a borderline variant (RWP 0.797 against 0.8), 2026-11-08
REFUSALS_PER_CHARACTER = 2


STURDY_FLOOR, LOWGEAR_FLOOR = 0.85, 0.80   # [D] design 9.3: DPS floors of the sturdy and low-gear picks, 2026-11-06


CREDIT_EVERY = 50                # [D] design 7.2: operator weights refreshed every 50 children, 2026-11-06


ROLES = ("peak", "sturdy", "lowgear", "balanced", "wildcard")   # design 9.3, in this order


SEED_TIER2_TOL = 0.02            # [D] a proposal whose tier-2 ratio is more than 2% below its seed's gets the flag below_seed_at_tier2, 2026-11-06


LOCAL_BATCH = 12                 # [D] children per local-search round, split over the live chains; a CONSTANT so that results never depend on --workers (D24, finding F02); 12 = the old 2 x 6 of the default pool, so default runs keep their results, 2026-11-06


CHECKPOINT_SECONDS = 20.0        # [D] minimum seconds between two state.pkl writes (phase ends and halts always write); the file grows with the run (finding F17), 2026-11-06


CHECKPOINT_RETRIES = 12          # [D] attempts of os.replace when another process or a sync client holds the file (finding F04), 2026-11-06


TIME_LIMIT_FAST_S = 300.0        # [D] design M4-12: the fast profile (1200 evaluations) finishes within 5 minutes; scaled with the budget, 2026-11-06


DOMINANCE_TOL = 1e-9             # [D] numerical slack of the dominated-by-a-published-build test, 2026-11-06


ANCHOR_MIN_SHARE = 0.5           # [D] the audit gate also asks the pick to outrank at least this share of the engine's anchors robustly, 2026-11-06


SEED_TIER1_TOL = 1e-9            # [D] a proposal whose tier-1 W is lower than its seed's by more than this gets below_seed_at_tier1, 2026-11-06


#: Smallest tier-2 gain over the seed that the D-share flag (design 4.5, M4-6) is allowed to judge, in KB-median build-aware DPS_eff
#: units (the unit of ``objectives.decompose``). [D] 2026-11-07. Below it the share of a gain is a ratio of two numbers that the model
#: cannot tell from zero, so it is reported as n/a instead of 1.00 (finding B4: caster 01-peak, total gain +0.004, share 1.00, flagged).
#: Why 0.02: (a) it is 2% of the engine's KB median DPS, the same resolution as ``SEED_TIER2_TOL`` and the 2% band the pipeline already
#: treats as "no change" at tier 2; (b) it is far below the model's calibrated resolution (family leave-one-out residual of the
#: DPS calibration: median |ln error| 0.14 for the best bucket (9 cases), claim-to-claim noise up to 0.52 ln, maintainer calibration note, sections 3-4),
#: so nothing larger than this is hidden; (c) on the 26 proposals of the 2026-11-07 acceptance run it touches exactly one
#: (the seed copy at +0.004): every other positive gain is >= 0.059 (maintainer generator evaluation, section 2.2).
D_SHARE_MIN_GAIN = 0.02


#: Absolute tier-2 loss against the seed (KB-median units) from which a proposal counts as priced below its own seed (B11). [D] 2026-11-07,
#: same 2% resolution as D_SHARE_MIN_GAIN; combined with the relative ``SEED_TIER2_TOL`` as ``min(rel x seed ratio, abs)`` so that the
#: test is never looser than before for a seed under 1.0 and tighter for a seed over 1.0 (on a seed at 1.5 the old 2% was 0.03).
SEED_TIER2_ABS = 0.02


#: ``seed_gate``: what happens to a pick that the tier-2 model prices at or below its own seed on EVERY objective (Pareto-dominated by
#: the seed@run it came from, each objective compared at the 2% resolution). "enforce" withholds it (the seed itself is a legal, accessible
#: build that is at least as good, so the pick has no reason to exist); "flag" delivers it with ``dominated_by_seed_at_tier2`` + review.
#: A pick that is below its seed on DPS but buys EHP or gear independence is a trade (roles sturdy and lowgear are trades by design):
#: it is always delivered, with ``below_seed_at_tier2`` and ``review``. [D] 2026-11-07, design 9.3 and the anti-Goodhart rule that a
#: gate may drop a pick only for a reason that does not depend on a level-D term of the model.
SEED_GATE_DEFAULT = "enforce"


#: Pairs of picks closer than this (``moves.structural_distance``) share their character so closely that the report says so. [D] 2026-11-07
#: (the enforced minimum between two picks stays ``MIN_PICK_DISTANCE``; this is only a wording threshold for the diversity block).
NEAR_IDENTICAL_DISTANCE = 0.5


HINT_WORDS = {"ki-caster": "ki-caster", "tank": "tank", "healer": "healer", "repeater": "repeater", "crossbow": "crossbow",
              "thrower": "thrower", "bow": "bow", "caster-cold": "cold", "melee": "melee"}      # a word that makes damage.NAME_HINTS fire for each family (round 8: 'melee' family added to NAME_HINTS)


#: Damage terms a component kind can move. [D] coarse map for the per-component evidence level of design section 8 ("worst level of the
#: terms this component touches"), 2026-11-06: sheet components feed the weapon, sneak, imbue and spell terms; feats, enhancements and
#: destinies can also open procs, active abilities and area damage; gear feeds weapon damage, imbues and procs; filigrees weapon damage and procs.
SHEET_TERMS = ("auto", "sneak", "imbue", "spell")


ALL_TERMS = ("auto", "sneak", "imbue", "spell", "procs", "actives", "aoe")


COMPONENT_TERMS = {"feat": ALL_TERMS, "tree": ALL_TERMS, "destiny": ALL_TERMS, "gear": ("auto", "imbue", "procs"),
                   "filigrees": ("auto", "procs"), "race": SHEET_TERMS, "alignment": SHEET_TERMS, "class_split": SHEET_TERMS,
                   "stats": SHEET_TERMS, "stances": SHEET_TERMS}


LEVEL_ORDER = {"E": 0, "M": 1, "C": 2, "D": 3}


DIAG_MOVE_KINDS = ("try", "commit", "noop", "rejected", "ok", "dup_name", "frozen", "intent", "empty_grew", "refilled", "normalized",
                   "repair_calls", "illegal_after_repair")    # outcome kinds of moves.ctx.stats that the diagnostics sum per phase


CHILD_RETRIES = 3                # [D] attempts to get a new, unevaluated child per slot, 2026-11-06


LIMITATIONS = ("reaper_not_generated", "leveling_order_not_generated", "alter_dark_gift_frozen",
               "duplicate_name_elements_frozen", "absolute_dps_not_validated", "stances_are_scenario_inputs",
               "item_access_not_modelled")


class GenerateError(Exception):
    """A run cannot proceed. The message ends with ``Fix: ...``."""


class _Halt(Exception):
    """Internal: stop after N checkpoints (resume tests)."""


# --------------------------------------------------------------------------- small helpers
def _fix(msg: str, fix: str) -> GenerateError:
    return GenerateError(f"{msg} Fix: {fix}")


DEFAULT_OPTIONS = {
    "leveling_v2": False,                  # round 7: per-proposal leveling v2 report (leveling_score, per-level scores, G, weak bands) in a sidecar
    "audit_worlds": objectives.N_WORLDS,   # 0 skips the audit
    "audit_gate": "enforce",               # "enforce": RWP < 0.8 withholds the pick (design 9.3); "flag": delivered with flag below_audit_gate + review
    "sweeps": True,                        # tier-2 world and fortification sweeps
    "simulate": True,                      # simparse report per proposal
    "quarantine": True,                    # ablation of improvised components of the picks
    "reference_rank": True,                # D20 table in the report (slow the first time)
    "published_seeds": True,               # seed@published beside seed@run
    "ddodata": True,                       # run the legacy checker on each exported file
    "final_ablation": True,                # leave-one-slot-out on the picks
    "anchor_gate": "flag",                 # "flag": a pick that robustly outranks fewer than half of the anchors gets below_anchor_median + review; "enforce": withheld; "off"
    "dominated_gate": "flag",              # "flag": a proposal dominated (vector_lo) by a viable published build gets dominated_by_published + review; "enforce": withheld
    "seed_gate": SEED_GATE_DEFAULT,        # "enforce": a pick the tier-2 model prices at or below its own seed on every objective is withheld (B11); "flag": delivered with dominated_by_seed_at_tier2 + review
}
