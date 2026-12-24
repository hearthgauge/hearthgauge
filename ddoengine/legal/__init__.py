"""Legality checker and repair primitives for DDO builds (generator design section 3).

``check`` verifies a :class:`ddoengine.buildmodel.Build` against rules read from the DDO Builder XML cache (level E) and a
small table of hand-coded game rules (level M, each with a source). It never raises on an illegal build: it returns a report
``{"ok", "errors", "warnings", "violations", "budgets", ...}``. The constructive primitives (``schedule_feats``,
``fill_tree``, ``allocate_stats``, ``migrate`` ...) let a search build legal candidates instead of repairing illegal ones.

Strictness lives in ``Access.mode``: ``strict`` (undeclared inputs and legacy ranks are errors), ``lenient`` (undeclared inputs
are warnings and assumed empty), ``audit`` (undeclared inputs assume the permissive endgame envelope, each assumption is a
warning). Legality is a property of the final level-36 state plus a feat timeline (principle L1): no purchase order is generated.

Evidence levels: E exact (XML data), M modelled (game rule from the wiki), D default (assumed). Every non-E constant carries
``# [M|D] source, date``.

This package replaces the former single module ``ddoengine/legal.py``; every old name (private ones included) is re-exported below.

Package map (a submodule only imports the ones listed before it)::

    rules         constants, level grids, F2P / VIP lists, the RULES code table, RULES_VERSION
    legal_index   _Report (violation collector), LegalIndex, index(), small cache helpers
    access        Access, declared_inputs, access_from_intent, max_past_lives, epic past-life DP, level_dp / builder_dp_budget (the Builder's destiny budget)
    model         _Model (resolved build state), feat slots and matching, granted_feats, context_at
    check_build   rules on classes, race, alignment, stats, feats, skills (fit_skills)
    check_trees   rules on enhancement / destiny / Reaper trees and choice links
    engine_rules  fighting style vs weapons, class thresholds, engine-dead feats, alignment-half feats
    gear_check    arcane failure, shields, check_gear (worn gear legality, opt-in filigree carriers)
    checker       check() and budgets(): the entry point that runs every rule
    feat_ops      apply_access, canonical_key, allocate_stats, feat_options, schedule_feats
    tree_ops      tree_access, purchasable, fill_tree, element_closure, migrate
    declared      check_declared, declared_access: the one answer for a build file (CLI, ddodata.py check, service.rules)
    cli           kb_builds, audit_kb, main (``python -m ddoengine.legal`` through ``__main__.py``)

Entry points: ``check_declared`` (a build file as it declares itself: what every front door uses), ``check``, ``check_gear``, ``Access`` / ``access_from_intent``, ``migrate``, ``fill_tree``, ``schedule_feats``,
``allocate_stats``, ``purchasable`` / ``tree_access``, ``feat_options``, ``canonical_key``.

State: each cache lives in exactly one submodule (``_INDEX`` in legal_index, ``_MAXLIVES`` in access, ``_STYLE_CACHE`` and
``_DEAD_MEMO`` in engine_rules, ``_LINK_FWD`` / ``_LINK_REV`` in check_trees, ``_APPROX_RE`` in model, rebound there: not
re-exported on purpose). The submodules are named so that none shadows a function (``legal.check`` and ``legal.index`` are functions).
"""

# ruff: noqa: F401  (re-exports: the old import paths of ddoengine.legal)
from __future__ import annotations

from .rules import (ROOT, RULES_VERSION, ABILITIES, POINT_COST, STD_FEAT_LEVELS, ABILITY_RAISE_LEVELS, HEROIC_LEVELS, MAX_CLASSES,
    HEROIC_AP, MAX_RACIAL_TOME_AP, MAX_UNIVERSAL_AP, DESTINY_DP_BASE, DESTINY_DP_BONUS_MAX, MAX_CLASS_UNIVERSAL_TREES,
    MAX_RACIAL_TREES, MAX_DESTINY_TREES, MAX_REAPER_TREES, ALTER_DARK_GIFT, ALTER_DARK_GIFT_LEVEL, UPDATE_814_DATE,
    LEGACY_ELEMENT_COST, PLAYABLE_ALIGNMENTS, MODES, CONTENTS, GRANTED_LABELS, TREE_KINDS, F2P_CLASSES, VIP_CLASSES, F2P_RACES,
    VIP_RACES, _RULE_ROWS, RULES, _SOFT_IN_LOOSE)
from .legal_index import (_is_soft, _Report, _PAST_KIND, LegalIndex, _enh_refs, _INDEX, index, _feat, _base_of, _alignments_of,
    allowed_alignments, _racial_ap_from_lives, _req_text, _ap_of, _item_costs)
from .access import (Access, declared_inputs, _from_build_fields, VIP_UNIVERSAL_TREES, accessible_universal_trees,
    access_from_intent, heroic_classes, _MAXLIVES, max_past_lives, EPIC_LIFE_DP, epic_past_life_dp, fate_point_dp, level_dp, builder_dp_budget)
from .model import (_Inputs, _resolve_inputs, _Model, _describe, _SLOT_ALIAS, _slot_supply, _approx_feats, _feat_fits,
    _eff_groups, _kuhn, _match_slots, feat_slots, granted_feats, _grant_names, _enhancement_grants, context_at, explain_feat,
    _owned_counter, _slot_of, _slot_options)
from .check_build import (_loose, _class_accessible, _race_accessible, _check_classes, _check_race, _check_alignment,
    _check_stats, _check_feats, _skill_budget, skill_points_at, _grid_of, _grid_spent, _check_skill_grid, fit_skills)
from .check_trees import (_entry_rows, _enh_gap, _edited_before, _check_trees, CHOICE_LINKS, _LINK_FWD, _LINK_REV, _link_conflict,
    _check_choice_links)
from .engine_rules import (STYLE_CHAINS, _STYLE_STANCES_SEEN, _STYLE_CACHE, _STYLE_CACHE_MAX, _weapon_ctx_dict, gear_stances,
    style_mismatch, CLASS_THRESHOLD_FEATS, class_threshold_unmet, class_threshold_issues, SPELL_ENGINES, MELEE_ENGINES,
    _WEAPON_ONLY_EFFECTS, _MISSILE_ONLY_FEATS, _DEAD_MEMO, _EB_UNSURE_EFFECTS, _is_weapon_effect, feat_is_weapon_only, dead_feats,
    engine_dead_feats_held, _ALIGNMENT_STANCES, alignment_half_feats)
from .gear_check import (ARCANE_CLASSES, MIN_ARCANE_LEVELS, arcane_levels, _ARMOR_STANCES, _effect_applies, _held_totals,
    arcane_failure, SHIELD_PROFICIENCY, worn_problems, _ARMOR_PROF, _NON_EXACT_OK, _gear_text, MAX_MINOR_ARTIFACTS, SENTIENT_FILIGREES, SENTIENT_MIN_LEVEL, artifact_filigree_cap, total_filigree_cap, _gear_filigree_carriers, _owned_feats,
    gear_owned_feats, gear_context, _gear_req_text, _gear_describe, _item_unmet, item_needs_feats, item_blockers,
    _auto_acquire_hint, check_gear)
from .checker import (_check_style, budgets_at, check, budgets)
from .feat_ops import (apply_access, canonical_key, allocate_stats, feat_options, schedule_feats, _prereq_closure)
from .tree_ops import (_entries_of, tree_access, dependents, _exclusive_groups, element_closure, _tree_spent, purchasable,
    taken_elsewhere, fill_tree, migrate)
from .declared import (REAPER_POINTS_MAX, declared_access, check_declared)
from .cli import (kb_builds, audit_kb, main)
