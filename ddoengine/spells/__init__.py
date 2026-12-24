"""Spell model for casters (ddoengine/spells/, 2026-11-06, wave "spells").

Public entry points
-------------------
* ``spell_rotation(build, sheet, duration=60, n_targets=1, **kw) -> dict``: cooldown- and SP-limited sustained
  rotation, per-spell DPS and assumptions with evidence levels (integration hook for damage.py / simparse.py).
* ``sheet_rotation(sheet, class_levels, ..., loader=None)``: the sheet-only caster price of the generator's tier 1 (class spell list, fluid LP ``solve_fluid``; round 4;
  round 7: signature options Eldritch Blast stream / Magical Ambush / Arcane Initiate, or the full ``spell_rotation`` when a build is known).
* ``build_options(..., sp_regen=None, window_s=None, cantrips=False)``: priced options of a rotation (round 7: SP economy, windows, cast-time classes, Wellspring).
* ``windows(...)``, ``sensitivity(...)``: burst (30 s) / sustained (180 s) windows and the one-at-a-time sensitivity of the D parameters (``PARAM_RANGES``).
* ``spell_hit(spell, sheet, cl, ...)``: one cast, formula term by term.
* ``eb_shot(build, sheet, ...)``: Eldritch Blast shot (blast + pact + riders).
* ``control_axis(build, sheet, scenario)``: the declared DC / control axis (save-or-die and save-or-disable spells: DC, target save, chance to land, casts per minute, kills per minute); additive, never touches ``spell_rotation`` (CLI ``--control``).
* ``owned_spells(build, class_levels=None, extra=())``: spells and SLAs the build can cast.
* ``build_tables()``: regenerates data/spells/spells.json and slas.json from the DDO Builder XML (Spells.xml)
  and the cached enhancement trees. Runtime reads only the JSON tables and data/spells/rules.json.

Evidence levels: E exact data, M modelled from a cited source, C calibrated, D default/assumed.
Notes and sources: src#maint-notes-spells. Python stdlib only.

Package map (submodule: role)
--------------------------------
* ``params``: Model version, the tunable parameters (PARAMS: default, evidence level, source) and their sensitivity ranges (PARAM_RANGES).
* ``tables``: Paths and the JSON/XML tables: rules.json / spells.json / slas.json loading (_CACHE), Spells.xml parsing, dice conflicts and build_tables().
* ``spellbook``: What a build can cast and what a cast costs: owned names, known/owned spells, archetypes, zone/AoE tests, SP cost, cooldown and ``cooldown_source`` (tree / compendium / rules / xml / None),
* ``formula``: The damage formula, one cast at a time: caster level, projectiles, base damage, crit expectation, saves, spell resistance,
* ``eldritch``: Eldritch Blast and on-cast procs: dice, shot, shapes, essences, Soul Eater, mantles, spellcast procs, ``renewal_proc_count``. Depends on params, tables, spellbook, formula.
* ``options``: The priced options of a rotation: SP economy (cost reduction, pool, regen, windows, Wellspring), hit counts, build_options, ``cast_overrides`` / ``cast_override_key`` (measured per-spell cast seconds).
* ``solver``: The rotation solvers over priced options: greedy simulation (_simulate, _simulate_scan), solve_rotation (LP seeds, _drop_search, _polish), the fluid LP solve_fluid, and the runs of the cast loop kept across solves (_GCACHE, engine loop 29).
* ``rotation``: The build-aware rotation: spell_rotation (the main entry point), its uncertainty interval, burst/sustained windows and the
* ``assumptions``: The assumptions list of one rotation (build_assumptions) and ``unsourced_cooldown_spells`` (the guard, shown with PARAMS ``fidelity_axes``).
* ``sheet``: Sheet-only caster price (tier 1 of the generator): class levels and metamagics read from a sheet, sheet_rotation. Depends on spellbook, eldritch, options, solver, rotation.
* ``control``: The DC / control axis (``control_axis``, ``CONTROL_DECLARED``, ``CONTROL_PARAMS``): reads the tables and the sheet only, no DPS. Depends on params, tables, spellbook, formula, options. No import outside the package.
* ``study``: Validation against the ground truth, claim grouping, the crit-form study, ``cast_time_audit`` (``--cast-audit``: spells still on a class cast-time constant) and the CLI main(). Depends on rotation and the data modules.
* ``__main__``: ``python -m ddoengine.spells`` runs ``study.main``.

Every public and private name of the former single module is re-exported here, so ``spells.<name>`` keeps working.
Module-level state lives in exactly one submodule (``tables._CACHE``, ``spellbook._MEMO_*``) and is only mutated, never rebound.
"""
from __future__ import annotations

from .params import (  # noqa: F401
    MODEL_VERSION,
    PARAMS,
    PARAM_RANGES,
    _defaults,
)
from .tables import (  # noqa: F401
    DATA,
    ROOT,
    XML,
    _CACHE,
    _DICE,
    _DICE_SKIP,
    _HEAL,
    _TXT_DICE,
    _dice,
    _ival,
    _parse_xml_spell,
    build_tables,
    compendium,
    compendium_cooldown,
    dot_stacks,
    spell_slots,
    tree_mech,
    dice_conflicts,
    rules,
    tables,
)
from .spellbook import (  # noqa: F401
    TARGET_CONDITIONAL,
    _KNOWN,
    _MEMO_AOE,
    _MEMO_AOE_HITS,
    _MEMO_ZONE,
    _ZONE,
    _cooldown,
    _is_aoe,
    _is_zone,
    _owned_names,
    _owns,
    _sp_cost,
    apply_rotation,
    archetypes,
    build_rotation,
    canonical_spell,
    cooldown_source,
    documented_rotation,
    known_spells,
    known_spells_coverage,
    owned_spells,
    resolve_rotation,
    rotations,
    target_allows,
)
from .formula import (  # noqa: F401
    _PHYS,
    _TOUCH,
    _TOUCH_NAMES,
    _avg,
    _cap_bonus,
    _casting_mod,
    _halves_on_save,
    _lookup,
    _matches,
    _mech_rows,
    _max_cl_bonus,
    effective_cl,
    _meta_sp,
    _norm_saves,
    _scale_all,
    _scenario_flag,
    _spell_elements,
    _tab,
    _target,
    _uptime,
    active_uptime,
    apply_actives,
    cast_time_s,
    crit_expect,
    crit_share,
    is_touch,
    knowledge_bonus,
    part_base,
    projectiles,
    resolve_save_chance,
    spell_base_damage,
    spell_hit,
    spell_mults,
    sr_chance,
    target_save_chance,
    touch_chance,
    tree_overrides,
    tree_riders,
)
from .eldritch import (  # noqa: F401
    _PROC_CD,
    _PROC_DICE,
    _PROC_SCALE,
    _eb_shot,
    _norm_name,
    _override_dice,
    _soul_eater_entries,
    eb_best_essence,
    eb_dice,
    eb_mantles,
    eb_shape_table,
    eb_shapes_owned,
    eb_shot,
    mage_hand_rows,
    renewal_proc_count,
    soul_eater_spec,
    spellcast_proc_rows,
    spellcast_proc_specs,
    tree_proc_rows,
)
from .options import (  # noqa: F401
    OptionList,
    _build_options_core,
    _drained,
    _hit_count,
    _is_aoe_hits,
    _meta_efficiency,
    _sparks_sp,
    build_options,
    cast_override_key,
    cast_overrides,
    resolve_regen,
    resolve_window,
    sp_cost_reduction,
    sp_pool,
    spell_cdr,
    zone_pack_on,
    zones_on,
    wellspring_active,
    wellspring_temp_sp,
    wellspring_uptime,
)
from .solver import (  # noqa: F401
    _simulate,
    _simulate_scan,
    solve_fluid,
    solve_rotation,
)
from .rotation import (  # noqa: F401
    _SheetBuild,
    _ambush_spec,
    _interval,
    sensitivity,
    spell_rotation,
    windows,
)
from .assumptions import unsourced_cooldown_spells  # noqa: F401
from .sheet import (  # noqa: F401
    _default_loader,
    sheet_class_levels,
    sheet_metamagics,
    sheet_rotation,
)
from .control import CONTROL_DECLARED, CONTROL_PARAMS, control_axis, trash_scenario  # noqa: F401
from .study import (  # noqa: F401
    cast_time_audit,
    claim_groups,
    crit_form_study,
    main,
    validate,
)
