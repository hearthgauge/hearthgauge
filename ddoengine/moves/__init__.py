"""Mutation operators, crossover and repair of the build generator (design GENERATOR-DESIGN.md section 7.2 and 8).

A *move* takes a legal :class:`Candidate` (build + gear + provenance) and returns another legal Candidate or ``None``.
Legality is never assumed: an operator builds its change with the constructive primitives of :mod:`legal` (``fill_tree``,
``schedule_feats``, ``feat_options``, ``purchasable``, ``allocate_stats``), and the result is verified with
``legal.check(access=strict)`` and ``legal.check_gear``. A child that fails is sent through :func:`repair` (pipeline R1..R7);
a child that repair cannot fix is rejected (``None``, counted as ``illegal_after_repair``). Nothing illegal leaves this module.

Public API (design 7.2): ``OPERATORS``, ``MoveContext``, ``make_context``, ``seed_candidate``, ``mutate``, ``crossover``,
``repair``, ``random_legal``, ``structural_distance``, ``Candidate``, ``Prov``. Additions (optional, the design allows them):
``mutate_ex`` (also returns the operator names), ``make_candidate``, ``check_candidate`` (fresh strict legality),
``components`` / ``current_records`` / ``coverage`` (provenance bookkeeping), ``improvised_components`` / ``ablation_variant`` /
``ablate`` (quarantine, design 7.2), ``update_weights`` (probability matching), ``measure`` and a CLI
(``python -m ddoengine.moves --measure``). Round 3 (2026-11-07): ``fill_unspent`` / ``unspent_points`` (no build leaves heroic AP,
destiny points or starting-stat points unspent while a legal purchase exists; called at the end of ``repair`` and of every
committed move), ``blocked_feats`` (fighting-style chains the gear never uses are not added), ``random_legal_ex`` (the negative
control samples feasible builds).

Determinism: every random choice goes through the ``random.Random`` passed in, over sorted sequences (no set iteration),
and no clock or pid enters a decision. The operators never evaluate; the final fill (``fill_unspent``) and the feasibility
check of ``random_legal`` call ``objectives.evaluate`` (a pure function of the build), so determinism still holds.

Evidence levels follow CONTRACT.md. Every non-exact constant carries ``# [M|C|D] source, date``.


Package map (submodule -> role; each depends only on the ones above it; the order is the import order):

    constants     constants and MoveError
    core          Prov, Candidate, MoveContext, shared helpers, provenance bookkeeping (components, coverage, _reconcile)
    gate          legality gate (_is_legal, _gear_ok), gear item primitives, commit checks, tier-1 feasibility
    repair_steps  repair R1..R4 (classes, stats, enhancement and destiny trees) and the gear repair
    repair_feats  repair R5 (feats), blocked_feats and the feat helpers (empty_feat_slots, _with_feats)
    selections    normalize: dead elements and selections, retired feats
    fill          fill of the unspent points (unspent_points, _fill_build, purchase options)
    commit        _commit, repair (R1..R7 pipeline), _apply_fill, fill_unspent, fill_empty_feats
    seeds         seed_candidate and fit_gear
    foci          spell schools and elements of a caster's foci (spell_profile, retarget_candidate)
    ops_basic     feat operators and op_stat_shift
    ops_tree      enhancement / destiny operators, item_swap, selection_swap
    ops_gear      class, race, gear, weapon, augment, filigree, stance operators and transplant
    search        OPERATORS registry, crossover, mutate / mutate_ex, feasible_start, random_legal, update_weights
    analysis      structural_distance, check_candidate, quarantine ablation, measure and the CLI

Entry points: ``make_context``, ``seed_candidate``, ``mutate`` / ``mutate_ex``, ``crossover``, ``repair``, ``normalize``,
``random_legal``, ``fill_unspent``, ``ablate``, ``measure``. Every name of the former single module ``ddoengine/moves.py``, private ones
included, is re-exported here, so ``moves.<name>`` keeps working. A test that patches a function must patch the submodule
that looks it up (for example ``moves.commit._empty_count``, ``moves.seeds._tier1_feasibility``, ``moves.search._same_access``),
not the package. ``python -m ddoengine.moves --measure`` runs the measurement CLI (``__main__.py``).
"""

from __future__ import annotations

from .constants import (  # noqa: F401
    MOVES_VERSION, ABILITIES, FROZEN_FEAT_SLOTS, MAX_FIXPOINT_ROUNDS, OP_PROB_GEOMETRIC, MAX_OPS, AP_SHIFT_MAX, ABLATION_MIN,
    IMPROVISED_MAX_SHARE, WEIGHT_FLOOR, TRANSPLANT_MAX_SHARE, CLASS_SHIFT_MAX_SHARE, FEAT_FILL_MAX_OPTIONS,
    FEAT_FILL_REPEAT_OPTIONS, FEAT_FLOOR_WEIGHT, KB_ITEM_FLOOR, CHAIN_MAX, GEAR_NEVER_TOLERATED, FILL_MAX_OPTIONS, FILL_MAX_STEPS,
    RANDOM_CHUNK, RANDOM_RETRIES, FEAS_ROUNDS, CLIMB_EHP_BONUS, CLIMB_EHP_CAP, FEAS_TRIES, FILL_SCORED_STEPS, SHIFT_PICKS,
    FIT_GEAR_ROWS, FIT_GEAR_KB_ROWS, FILL_NEW_TREES, FILL_LAMBDA, FEAT_MEMORY_TOP, VALUE_POOL_MIN, FEAT_FILL_VALUE_OPTIONS,
    FEAT_FILL_FINAL_OPTIONS, ABILITY_MAX, DEFAULT_WEIGHTS, SINGLETON_COMPONENTS, CROSSOVER_KINDS, MoveError,
    ITEM_ML_CAP, DUMP_RANKS, _VALUE_TYPES, RETIRE_BY_VALUE, SCHOOLS, FOCUS_MIN_SHARE, FOCUS_FAMILIES,
    FOCUS_DEAD_SHARE, _DMG_WORDS, _DMG_GROUPS, DISABLED,
)
from .core import (  # noqa: F401
    Prov, component_key, Candidate, make_candidate, _judged, MoveContext, make_context, _pick, _class_at, _feat_entry,
    _sorted_feats, _tree_group, _tree_entries, _drop_tree, _put_tree, _tree_ap, _trees_of, _spent_kinds, _ap_total, _tree_cap,
    _wishes, _rebuild, _is_core, _kb_origin, _rec, _parent_ids, components, current_records, coverage, improvised_components,
    _compact, _reconcile,
)
from .gate import (  # noqa: F401
    _gear_deps, _wear_gated, _feat_gated, _gear_report, _gear_ok, _is_legal, _errors, _log, _added_dup_names, _intent_violation,
    _iconic_conflict, _is_dup, _frozen_violation, _item_def, _two_handed, _fit_augments, _worn, _put_item, _tier1_feasibility,
    _tier1_climb_check, _null_score,
)
from .repair_steps import (  # noqa: F401
    _split_of, _repair_classes, _stat_priority, _repair_stats, _ability_needs, _kb_wishes, _repair_trees, _spend_leftover,
    _plan_without_item, _plan_without_augment, _owned_gear_feats, _is_artifact, _ml_cap, _item_usable, _pool_freq, _swap_out,
    _shield_feats_needed, _repair_gear, _pool_of, _item_weight,
)
from .repair_feats import (  # noqa: F401
    _protected_feats, _item_feat_needs, _feat_family, blocked_feats, _prefer_usable, _fill_empty_slots, _restore_levels,
    _repair_feats, _filler_rank, _sched_feats, _feat_support, _with_feats, empty_feat_slots, _fill_options, _with_feat_in_slot,
    _fill_pool,
)
from .selections import (  # noqa: F401
    _weapon_type_names, wielded_types, _effect_scope, element_alive, _sel_ability, _links_of, _normalize_selections,
    _dead_elements, _retire_feats, normalize,
)
from .fill import (  # noqa: F401
    unspent_points, _tree_room, _fill_default_score, _purchase_key, _purchase_options, _purchase_build, _stat_options,
    _fill_build, _keep_origin,
)
from .commit import (  # noqa: F401
    _apply_fill, fill_unspent, _tree_scopes, _trees_signature, _diff_records, repair, _commit, _refill_empties, _finalize,
    _origin_of, _empty_count, fill_empty_feats, _edit_size,
)
from .seeds import (  # noqa: F401
    _static_fill, _fill_gift_upgrade, fit_gear, seed_candidate,
)
from .foci import (  # noqa: F401
    spell_profile, focus_off_rotation, retarget_candidate, _retarget_foci,
)
from .ops_basic import (  # noqa: F401
    op_feat_swap, op_feat_fill, op_feat_chain, op_feat_reorder, _spend_pool, op_stat_shift,
)
from .ops_tree import (  # noqa: F401
    _template_for, _rebuild_with_feats, _tree_record, _install, _swap_tree, op_tree_swap, op_destiny_swap, _leaf_remove,
    _buy_best, _shift, op_ap_shift, op_destiny_shift, op_item_swap, op_selection_swap,
)
from .ops_gear import (  # noqa: F401
    _tree_classes, op_class_shift, op_race_swap, op_gear_swap, _damage_word, op_weapon_retarget, op_augment_swap,
    op_filigree_swap, op_stance_toggle, _donors, _graft, _graft_gear, op_transplant,
)
from .search import (  # noqa: F401
    OPERATORS, _same_access, _x_feats, _x_tree, _x_gear, _x_split, crossover, _enabled, _choose_op, mutate_ex, mutate,
    feasible_start, random_legal_ex, random_legal, update_weights,
)
from .analysis import (  # noqa: F401
    _features, structural_distance, check_candidate, _drop_items, ablation_variant, ablate, _percentile, measure, _print_measure,
    main,
)
