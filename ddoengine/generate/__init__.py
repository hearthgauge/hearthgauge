"""Build generator: search, proposal selection and outputs (GENERATOR-DESIGN.md sections 9 and 10).

Pipeline of :func:`run` (deterministic for a given ``Intent``; ``workers`` only changes speed):

A. seeds      ``catalog.seed_report`` -> ``moves.seed_candidate`` -> tier-1 evaluation (``seed@run``; ``seed@published`` is the
              as-published KB build, reported beside it)
B. local      Late Acceptance Hill Climbing (history 20), one restart chain per engine seed, batches of about ``2 x workers``
              children, maximising ``W_mid - 3 x violation``, adaptive operator weights, plateau rescue (kick) after 40 steps
C. NSGA-II    population 48 from the archive elites, ``p_cross = 0.4``, Deb constrained domination on the three objectives of
              D3 (``vector_lo`` every 5th generation, ``vector`` otherwise), niche cap 6, objective-epsilon dedupe, 25% cap on
              improvised members, stop on budget or hypervolume stall
D. polish     coordinate pass over the gear slots of the front (<= 10% of the budget), then tier 2 on up to 24 front members
E. selection  peak / sturdy / lowgear / balanced / wildcard with the gates of 9.3 (legal strict, audit RWP, export checks),
              quarantine of improvised components (ablation, "novelty must pay"), outputs of section 10

The evaluation budget counts DISTINCT fingerprints requested by the search (tier 1), whether the memo had them or not, so a
rerun consumes the same budget and takes the same decisions. Tier-2, audit, ablation and published-seed evaluations are counted
separately. Nothing here scores a build: every number comes from ``objectives``; ``moves`` makes the children.

CLI: ``python -m ddoengine.generate --engine melee-twf --budget-evals 400 --workers 4 --out data/generated``.

Package map (submodule -> role; each depends only on the ones listed before it, ``cli`` and ``pipeline`` last):

* ``params``     constants, ``DEFAULT_OPTIONS``, paths (``CACHE_DIR``, ``STATE_DIR``, ``OUT_DIR``), ``GenerateError``
* ``selection``  Pareto machinery, NSGA-II survivors, finalists, role rankings, ``select_proposals``
* ``runstate``   ``_Run`` (entries, counters, checkpoint/resume), ``run_id``, ``resolve_budget``, JSON helpers
* ``explain``    access-log summary, access advice, short-run reasons, final diagnostics
* ``search``     phases A to D: ``_setup``, ``_phase_seed``, ``_phase_local``, ``_phase_nsga``, ``_phase_polish``, ``_tier2``
* ``packaging``  provenance, requirements summary, generated names, ``_export_package``
* ``gates``      quarantine, seed and published comparisons, ``_gate``, ``_make_accept``, ``reference_rank``
* ``report``     ``_proposal_json``, diversity block, ``format_report``
* ``pipeline``   :func:`run` and ``_finish`` (phase E, outputs)
* ``cli``        argument parser, ``acceptance`` checks, :func:`main`

Entry points: :func:`run`, :func:`main`, :func:`run_id`, :func:`select_proposals`, :func:`pick_finalists`, :func:`select_survivors`,
:func:`format_report`, :func:`acceptance`. Module-level state that tests rebind (``CACHE_DIR``, ``STATE_DIR``) lives in ``params``:
rebind ``generate.params.CACHE_DIR``, not the copy re-exported here.

CLI: ``python -m ddoengine.generate --engine melee-twf --budget-evals 400 --workers 4 --out data/generated``.
"""
from __future__ import annotations

from .. import catalog, moves, objectives  # noqa: F401  (module objects that callers reach as generate.<name>)
from .params import (  # noqa: F401
    ROOT, OUT_DIR, CACHE_DIR, GENERATE_VERSION, _default_state_dir, STATE_DIR, BUDGET_PROFILES, SPLIT_SEED, SPLIT_LOCAL,
    SPLIT_NSGA, SPLIT_POLISH, LAMBDA_VIOLATION, LAHC_HISTORY, STALL_STEPS, MAX_FAILED_KICKS, NSGA_POP, P_CROSS, RESCORE_EVERY,
    NICHE_MAX, EPS_DEDUP, HV_PATIENCE, HV_MIN_GAIN, TIER2_MAX, MIN_PICK_DISTANCE, CHARACTERS_PER_PICK, REFUSALS_PER_CHARACTER,
    STURDY_FLOOR, LOWGEAR_FLOOR, CREDIT_EVERY, ROLES, SEED_TIER2_TOL, LOCAL_BATCH, CHECKPOINT_SECONDS, CHECKPOINT_RETRIES,
    TIME_LIMIT_FAST_S, DOMINANCE_TOL, ANCHOR_MIN_SHARE, SEED_TIER1_TOL, D_SHARE_MIN_GAIN, SEED_TIER2_ABS, SEED_GATE_DEFAULT,
    NEAR_IDENTICAL_DISTANCE, HINT_WORDS, SHEET_TERMS, ALL_TERMS, COMPONENT_TERMS, LEVEL_ORDER, DIAG_MOVE_KINDS, CHILD_RETRIES,
    LIMITATIONS, GenerateError, _Halt, _fix, DEFAULT_OPTIONS,
)
from .selection import (  # noqa: F401
    fscore, _vec, _objective_index, _improvised, _niche, entry_dominates, nondominated_sort, crowding, rank_and_crowd, _hv2,
    hypervolume, hv_points, pareto_front, select_survivors, distinct_by_vector, character_reps, pick_finalists, _with_characters, _dps_lo,
    _ehp, _independence, _tier1_lo, _novelty_fraction, final_rank_eligible, _final_lo, role_rankings, select_proposals,
    audit_figures,
)
from .runstate import (  # noqa: F401
    jsonable, _write_json, _write_text, resolve_budget, non_default_options, run_id, _Run, _clear_dir,
)
from .explain import (  # noqa: F401
    CONTENT_ORDER, PACK_NOT_OWNED, summarize_access_log, describe_access_changes, _alt_content_report, access_advice,
    explain_short, _NUMBER, refusal_summary, refusal_text, short_reason_text, _structure, refusal_kind, final_diagnostics,
)
from .search import (  # noqa: F401
    _gear_ok_child, _make_child, _published_scores, _preflight_export, _setup, _published_pool, _phase_seed, _phase_local,
    _phase_nsga, _gear_variants, _graft_polished, _phase_polish, _tier2,
)
from .packaging import (  # noqa: F401
    _origin_kind, component_evidence, aggregate_provenance, _worst_level, content_requirements_extra, requires_summary,
    _name_hints, generated_name, leveling_v2_block, leveling_block, _export_package,
)
from .gates import (  # noqa: F401
    _adhoc_entry, _revert_provenance, quarantine, _seed_tier2, gain_resolution, d_share_report, seed_comparison, dominated_reason,
    anchor_share_beaten, WEAPON_ENGINES, weapon_issue, _gate, _final_foci, _make_accept, _pool_row, _dominates_lo, _dominated_by,
    published_comparison, reference_rank, below_seed_tier1,
)
from .report import (  # noqa: F401
    ROLE_NOTES, role_note, _chosen_trees, _worn_items, diversity_report, diversity_text, _front_rows, _leveling_keys,
    _round7_keys, _proposal_json, format_report,
)
from .pipeline import (  # noqa: F401
    run, _finish,
)
from .cli import (  # noqa: F401
    acceptance_checks, acceptance_ok, acceptance, _csv, role_of_engine, build_parser, _bad, _intent_fields, _options_from_args,
    main,
)
