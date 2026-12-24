"""Objective evaluation of a build for the generator (M4): Intent, evaluate, objective vector, anti-Goodhart guards.

What this module does (frozen design: ddoengine/GENERATOR-DESIGN.md, section 4)
------------------------------------------------------------------------------
``evaluate(build, intent, tier)`` turns a Build into a JSON-safe EvalResult:

* a legality gate first (``legal.check`` when ``ddoengine/legal/`` exists, a small stand-in otherwise): an illegal
  build is never scored and no engine function is called for it;
* **O1** (DPS): sheet-only ``damage.relative`` DPS_rel (mid, lo, hi) against the engine reference, with a log
  compression above ``ENVELOPE_RHO`` x the engine KB maximum;
* **O2** (robust EHP): the minimum of ``survival.ehp_tables`` over a (phi, bypass) grid at the intent skull, divided by
  the KB median of the engine;
* **O3** (gear-robust DPS): DPS_rel of the same skeleton evaluated with the engine's reference gear kit;
* a verdict (``score.verdict``, with DPS clipped at the envelope so that a DPS exploit cannot buy its own survival);
* flags (``above_kb_envelope``, ``fragile_to_assumptions``, ``glass_cannon``, ``stat_outside_kb``, ``novel``, ...);
* tier ``"full"`` only: the build-aware model (procs, actives, owned imbues, spell rotation), the capped level-D credit
  ``DPS_eff = core + W_D * min(D, KAPPA_D * core)``, a sweep of model worlds, a target-fortification sweep and a
  leave-one-item-out list.

Evidence levels (CONTRACT.md): a number carries the worst level of the terms it contains. The sheet-only O1 is M for
physical engines and D for casters (spell term); every D part of a tier-2 gain is reported apart by ``decompose``.
Absolute DPS is NOT validated: every ratio is within one engine family (``intent.engine`` is locked for a run).

Public API: ``Intent``, ``fingerprint``, ``versions_key``, ``evaluate``, ``evaluate_many``, ``objective_vector``,
``scalarize``, ``dominates``, ``decompose``, ``explain_gain``, ``kb_envelope``, ``supported``, ``audit``, ``Memo``.
CLI: ``python -m ddoengine.objectives --help``. Notes and measurements: src#maint-notes-objectives.

Package map (every name below is re-exported here, private ones included, so ``objectives.<name>`` keeps working)
-------------------------------------------------------------------------------------------------------------
Submodules in dependency order (a module imports only the ones above it)::

    base          paths, thresholds, enumerations, lazy sibling modules, LEGAL_BACKEND flag, rank / percentile helpers
    sheets        compute_sheet and its caches, role_sheet (tank stance), role_metrics, robust_ehp, the legality gate, item requirements
    intent_model  Intent and its validators, content access (owned_packs, content_use, content_missing)
    identity      fingerprint, versions_key (cache keys), Memo (evaluation memo)
    envelope      kb_envelope, supported, kb_baseline and the KB pool conformed to a run
    core          _evaluate_core and its parts: kit objective (O3), worlds, ablation, full block, flags, novelty
    results       _finalize (violations, vectors), scalarize, dominates, decompose, explain_gain
    evaluation    evaluate, evaluate_many and the shared spawn process pool
    auditing      audit, sample_worlds, acceptance measurements (kb_pool_ranking, label_auc, ...)
    cli           main (``python -m ddoengine.objectives``, see ``__main__.py``)

Entry points: ``evaluate``, ``evaluate_many``, ``Intent``, ``audit``, ``kb_envelope``, ``decompose``, ``versions_key``, ``fingerprint``.

Mutable state lives in exactly one submodule: ``base.LEGAL_BACKEND`` (rebound by tests and pool workers),
``evaluation._POOL`` / ``_POOL_WORKERS`` / ``_POOL_ERRORS`` (the process pool), ``intent_model._PAST_LIFE_NAMES``. Reading one of these
through this package (``objectives.LEGAL_BACKEND``) gives the live value; assigning to it here has no effect, assign it in its submodule.
Functions that tests patch are looked up in their defining submodule (``sheets.compute_sheet``, ``envelope.kb_envelope``,
``identity._file_hash``, ``identity._kb_paths``, ``core.GLASS_UNSUPPORTED_DPS``): patch them there, not on this package.
"""
from __future__ import annotations

from .base import (  # noqa: F401
    ROOT, PKG, CACHE_DIR, ENVELOPE_PATH, MEMO_PATH, OBJECTIVES_VERSION, ENVELOPE_VERSION, ENVELOPE_RHO, ENVELOPE_COMPRESS, KAPPA_D, W_D,
    GAP_FRAGILE, RWP_MIN, EHP_PHI, EHP_BYPASS, ENGINE_DISPERSION, STAT_OUTSIDE, D_SHARE_FLAG, D_MASK_EPS, MIN_MEANINGFUL_GAIN,
    NOVEL_FRACTION, GLASS_DPS_PCT, GLASS_DEF_PCT, GLASS_UNSUPPORTED_DPS, CONTENT_STEP, EHP_FLOOR_FRAC, BOSS_FORTS, N_WORLDS, KB_MIN_POOL,
    TIERS, VERDICT_RANK, ROLES, CONTENTS, PAST_LIVES, PAST_LIFE_KINDS, TOMES, D_POLICIES, BUDGET_PROFILES, TIER2_PARAMS, STAT_KEYS,
    FLAGS_REVIEW_EXCLUDED, QUESTS_XML, _engine_modules, _legal_module, _compress, _pct, _ranks, spearman, kendall_tau,
)
from .sheets import (  # noqa: F401
    _GEAR_CACHE, _GEAR_CACHE_MAX, _SC_CACHE, _SURV_P, get_scenario, _gear_result, compute_sheet, _slim, _canonical, role_of, _surv_params,
    robust_ehp, ROLE_METRIC_PARAMS, role_metrics, role_sheet, _spell_power_max, _stat_values, _components, _ap_of, _standin_legal, _legal_gate,
    _race_is_construct, item_requirements_unmet, _owned_feats, gear_requirement_errors,
)
from .intent_model import (  # noqa: F401
    _fix, _tuple, _close, _validate_names, _lives_spec, past_life_names, _validate_life, Intent, _intent, FREE_PACK, EXPANSION_PACKS,
    PACK_ALIASES, TREE_UNLOCK_PACKS, VIP_TREES, ALTER_GIFT_PACK, ALTER_GIFT_SLOTS, DARK_GIFTS, _quest_table, known_packs, _ITEM_PACKS,
    item_packs, _ITEM_PACKS_TEXT, item_packs_text, _OWNED_PACKS, owned_packs, tree_unlocked, item_accessible, is_alter_gift_feat,
    alter_gift_feats, content_use, content_missing,
)
from .identity import (  # noqa: F401
    _GEAR_ITEM_RE, canonical_gear_text, _entry_key, _name_hints, _canonical_payload, fingerprint, _file_hash, _data_files, _digest,
    _data_key, _kb_key, _engine_key, _leveling_key, versions_key, _kb_paths, Memo, _TUPLE_KEYS, _json_default, _from_stored,
    _LOCAL_MEMO, _access_key,
)
from .envelope import (  # noqa: F401
    _envelope_key, _ENV_MEM, _load_env, _save_env, _kb_row, _summarise, _build_scenario_env, _scenario_of_label, fort_label, d_split,
    credited, _build_full_env, kb_envelope, supported, engine_of_kb, _POOL_SHEETS, _kb_sheet, BASELINES, _CONFORMED, _BASELINES,
    _conform_sig, declared_access, conformed_kb_build, _conformed_sheet, kb_baseline,
)
from .core import (  # noqa: F401
    _KIT_MEMO, _kit_objective, _ENGINE_ONLY, _CASTER_ONLY, _CASTER_PARAMS, _EXTRA_WORLDS, world_table, _eff_of, _worlds, _ablation,
    _d_stats, _full_block, _ablate, FLAG_ORDER, _ordered_flags, _novelty, _illegal_core, _evaluate_core, _attach_final,
)
from .results import (  # noqa: F401
    ROLE_LOCK_ENGINES, ROLE_LOCK_RATIO, role_engine_ambiguous, _violations, _finalize, _scalar_of, scalarize, objective_vector, dominates,
    _LEVEL_ORDER, _worst, decompose, explain_gain,
)
from .evaluation import (  # noqa: F401
    _tier_variants, evaluate, _POOL_ERRORS, default_workers, _init_worker, _eval_task, shutdown_pool, _get_pool, _prewarm_envelopes,
    evaluate_many,
)
from .auditing import (  # noqa: F401
    _world_axes, sample_worlds, audit, _load_kb, kb_pool_ranking, decomposition_check, measure_timings, label_auc, acceptance_objective,
    format_ranking,
)
from .cli import (  # noqa: F401
    main,
)


_LIVE_STATE = {"LEGAL_BACKEND": "base", "_POOL": "evaluation", "_POOL_WORKERS": "evaluation", "_PAST_LIFE_NAMES": "intent_model"}


def __getattr__(name):
    """Live value of the few rebound module-level names (a ``from`` copy of them would go stale)."""
    home = _LIVE_STATE.get(name)
    if home is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib
    return getattr(importlib.import_module(f"{__name__}.{home}"), name)
