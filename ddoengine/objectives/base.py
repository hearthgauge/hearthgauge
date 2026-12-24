"""Foundation of the package: paths, version stamps, thresholds and enumerations ([C]/[D] tagged and dated), lazy access to the sibling
engine modules, the ``LEGAL_BACKEND`` switch and small rank/percentile helpers. Depends on nothing else in the package.
``LEGAL_BACKEND`` is rebound by tests and pool workers: read it as ``base.LEGAL_BACKEND``, never through a ``from`` copy.
"""
from __future__ import annotations

import math
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent.parent       # repository root (this file is ddoengine/objectives/base.py)
PKG = Path(__file__).resolve().parent.parent                # ddoengine/
CACHE_DIR = ROOT / "data" / "cache" / "generate"
ENVELOPE_PATH = CACHE_DIR / "kb_envelope.json"
MEMO_PATH = CACHE_DIR / "objectives" / "evals.sqlite3"

OBJECTIVES_VERSION = "1"
ENVELOPE_VERSION = "4"            # bump when the envelope content or its computation changes (3: skull-0 EHP row, engine loop 102; 4: tank rows priced with the role stance, engine loop 117)
ENVELOPE_RHO = 1.25               # [D] trust-region factor over the engine KB maximum, 2026-11-06
ENVELOPE_COMPRESS = 0.25          # [D] log-compression above the envelope, 2026-11-06
KAPPA_D = 0.77                    # [C] p90 of D/core over 29 adequate physical KB builds, 2026-11-06 (design D2)
# KAPPA_D was fitted on PHYSICAL builds only (melee / ranged: D = procs + actives, core = auto + sneak + imbue). For a caster the spell term is level D, so
# ``core`` holds (almost) nothing and D / core is undefined: there is no caster sample to fit a caster cap on, so a caster's capped D credit uses the
# physical number as an unfitted default [D]. ``KAPPA_D_FITTED_ON`` is what a report must print beside a capped caster figure (finding
# kit-vs-own-gear-and-dps-rel-scale, 2026-12-06). The build-aware path (tier 2, ``Intent.d_policy`` "cap" | "zero" | "full", ``dps.full``) is where the
# actives, procs and owned imbues enter objectives; O1 stays sheet-only on the envelope scale on purpose (the reference has no build).
KAPPA_D_FITTED_ON = "physical builds only (melee and ranged); caster: not fitted, physical value used as a default [D]"
W_D = 0.5                         # [D] credit of the capped D part, 2026-11-06
GAP_FRAGILE = 0.35                # [D] (mid - lo) / mid above which the DPS is called fragile to assumptions, 2026-11-06
RWP_MIN = 0.8                     # [D] robust win probability gate of the audit, 2026-11-06
EHP_PHI = (0.5, 0.6, 0.8)         # [C] survival.PARAM_RANGES["phi"] and its default, 2026-11-05
EHP_BYPASS = (100.0, 210.0, 250.0)  # [D] survival.PARAM_RANGES["bypass_mob"] low / default / high, 2026-11-05
ENGINE_DISPERSION = 2.5           # [D] adequate KB max / median above which an engine is flagged, 2026-11-06
STAT_OUTSIDE = 1.15               # [D] sheet stat above this multiple of the engine KB maximum is flagged, 2026-11-06
D_SHARE_FLAG = 0.5               # [D] share of a gain that comes from level-D terms at or above which the gain is flagged (design 4.5), 2026-11-06
D_MASK_EPS = 1e-9                 # [D] gains below this (in KB-median units) are noise when testing whether D masks a core loss, 2026-11-06
MIN_MEANINGFUL_GAIN = 0.02        # [D] smallest total DPS gain (KB-median build-aware DPS_eff units, or a fraction of the baseline's DPS_eff when the
                                  # engine has no KB reference) for which a D share of the gain says anything; below it the share is n/a and
                                  # d_share_gt_50 does not fire (B4, generator-eval 2026-11-07: caster 01-peak had +0.004 and a share of 1.00), 2026-11-07
NOVEL_FRACTION = 0.5              # [D] share of components absent from the adequate KB builds above which a build is novel
GLASS_DPS_PCT, GLASS_DEF_PCT = 90, 10   # [D] DPS above p90 with hp / prr / mrr_eff under p10 of the engine KB = glass cannon
GLASS_UNSUPPORTED_DPS = 1.0       # [D] engines without a KB pool (n < KB_MIN_POOL): DPS_rel above the engine reference (= a median-defined build) with
                                  # hp / prr / mrr_eff under the p10 of the all-engines KB pool = glass cannon (review F5), 2026-11-06
CONTENT_STEP = 0.1                # [D] violation per item / tree / gift the Intent's content does not cover, capped at 1.0 (review F7), 2026-11-06
EHP_FLOOR_FRAC = 0.8              # [D] role dps: robust EHP below this fraction of the p10 of the KB pool (engine pool, or the all-engines pool for an
                                  # unsupported engine) is infeasible: a verdict floor of skull mid 2 alone let glass cannons through (review F5), 2026-11-06
BOSS_FORTS = (100.0, 175.0, 185.0)      # [D] sourced range of target fortification (scenario.py _BOSS_TARGET), 2026-11-06
N_WORLDS = 64                     # [D] Latin-hypercube worlds of the audit, 2026-11-06
KB_MIN_POOL = 3                   # engines with fewer adequate KB builds are "unsupported" (design 4.6)
TIERS = ("screen", "full")
VERDICT_RANK = {"viable": 0, "fragile": 1, "not viable": 2}
ROLES = ("dps", "tank", "healer")
CONTENTS = ("f2p", "vip", "premium")
PAST_LIVES = ("keep-seed", "none", "max", "custom")   # "custom": ``Intent.past_lives_spec`` holds the lives the player really has (app M4 lot B)
PAST_LIFE_KINDS = ("class", "race", "epic", "iconic")
TOMES = ("endgame", "none", "seed")
D_POLICIES = ("cap", "zero", "full")
BUDGET_PROFILES = ("fast", "standard", "deep")
#: Build-aware parameters applied to every tier-2 call: generated builds and KB builds must be priced alike, so the
#: documented spell rotations that exist for KB ids only are switched off [M] design 4.2 step 9.
TIER2_PARAMS = {"spells_documented_rotation": False}


def tier2_params(damage, engine: str, sc, extra: dict | None = None) -> dict:
    """``TIER2_PARAMS`` (plus ``extra``) for a build-aware ``damage.evaluate`` whose caller reads ``dps_total``, ``terms``, ``levels`` and ``assumptions`` only.

    A caster engine also asks the build spell rotation for no sensitivity interval (``damage.spell_models.NO_INTERVAL_KEY``, engine loop 35):
    the result is a variant run (``interval=False, _fast=True``) with the same ``dps_total``, terms, levels, assumptions and spell rows, and
    the interval re-solves are most of the build rotation time of a caster. The stamp goes in a COPY of the scenario's own ``spells_params``
    (``resolve_params`` replaces them as a whole), the scenario is never edited, and an ``extra`` that already carries ``spells_params`` is left as
    given (that call keeps its interval). ``damage`` is the module, passed by the caller so that no late import is added."""
    params = dict(TIER2_PARAMS, **(extra or {}))
    if (damage.ENGINES.get(engine) or {}).get("kind") != "caster" or "spells_params" in params:
        return params
    sp = dict((((sc or {}).get("damage_params")) or {}).get("spells_params") or {})
    sp[damage.spell_models.NO_INTERVAL_KEY] = True      # [D] engine loop 35, 2026-12-14, same stamp as buildopt.Scorer._damage_params
    params["spells_params"] = sp
    return params
#: Sheet stats compared with the engine KB maximum (AG11) and with its percentiles (glass cannon).
STAT_KEYS = ("hp", "prr", "mrr_eff", "dodge_eff", "fortification", "melee_power", "ranged_power", "doublestrike",
             "spell_power", "fort_bypass")


FLAGS_REVIEW_EXCLUDED = ("kit_unavailable", "interval_degenerate", "final_uncalibrated")   # informational: do not queue a proposal for review by themselves



QUESTS_XML = ROOT / "data" / "ddobuilder" / "Output" / "DataFiles" / "Quests.xml"


#: Legal backend: "auto" (legal.py when it imports, else the stand-in), "legal", "fallback" (stand-in only), "off".
LEGAL_BACKEND = "auto"


# --------------------------------------------------------------------------- lazy sibling modules
def _engine_modules():
    """The engine modules used everywhere (imported lazily so that ``import ddoengine.objectives`` stays cheap)."""
    from .. import buildmodel, cache, damage, gear, scenario, score, simparse, stats, survival  # noqa: F401
    return buildmodel, cache, damage, gear, scenario, score, simparse, stats, survival


def _legal_module():
    """``ddoengine.legal`` when it can be imported and the backend allows it, else ``None`` (never raises)."""
    if LEGAL_BACKEND in ("fallback", "off"):
        return None
    try:
        from .. import legal
        return legal
    except Exception:           # noqa: BLE001 - a half-written sibling must not break evaluation (stand-in is used and reported)
        return None




# --------------------------------------------------------------------------- small numeric helpers
def _compress(v: float, cap: float | None) -> tuple[float, bool]:
    """Credit of ``v`` above ``cap``: ``cap * (1 + ENVELOPE_COMPRESS * ln(v / cap))`` (continuous at ``cap``); (value, compressed)."""
    if cap is None or cap <= 0 or v <= cap:
        return v, False
    return cap * (1.0 + ENVELOPE_COMPRESS * math.log(v / cap)), True


def _pct(values, p: float) -> float:
    """Percentile ``p`` (0..100) with linear interpolation; 0.0 for no values."""
    xs = sorted(values)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * p / 100.0
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def _ranks(xs) -> list:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    out = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2.0 + 1.0
        i = j + 1
    return out


def spearman(xs, ys) -> float | None:
    """Spearman rank correlation (average ranks for ties); ``None`` below 3 points or with a constant series."""
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    rx, ry = _ranks(list(xs)), _ranks(list(ys))
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    sx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    sy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if sx == 0 or sy == 0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / (sx * sy)


def kendall_tau(xs, ys) -> float | None:
    """Kendall tau-b of two equal-length series; ``None`` below 2 points or with a constant series."""
    n = len(xs)
    if n != len(ys) or n < 2:
        return None
    conc = disc = tx = ty = 0
    for i in range(n):
        for j in range(i + 1, n):
            dx, dy = xs[i] - xs[j], ys[i] - ys[j]
            if dx == 0 and dy == 0:
                continue
            if dx == 0:
                tx += 1
            elif dy == 0:
                ty += 1
            elif (dx > 0) == (dy > 0):
                conc += 1
            else:
                disc += 1
    denom = math.sqrt((conc + disc + tx) * (conc + disc + ty))
    return (conc - disc) / denom if denom else None
