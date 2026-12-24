"""Exact gear optimiser (design src#maint-gearopt-design section 3; notes and measured acceptance in src#maint-notes-gearopt).

One item per slot, the augments of every augment slot, the filigrees: chosen by CP-SAT (OR-Tools) over every combination of the
candidate pool, under the wear rules (``wear.py``) and the role floors (``criteria.py``). The objective is the engine's own: every
effect of every candidate is reduced to ``(query, bonus type, amount)`` where a query is what the stats engine totals in one
``Pool.total`` call (a pool of effect types and the Item name it is read for); the stacking rules of ``effects.Pool`` (highest only per
``(query, bonus, value)`` group, the largest absolute amount wins whatever its sign, the non-gear rows of the engine's item list as
constant members, "always" types summed, set tiers by joint counts with the sets an augment suppresses, augment slots aggregated per
slot type, filigree slots by artifact level) are encoded exactly; the value of one unit of each query is the finite difference of
``log J`` on the engine itself. Everything the linear model
cannot see (weapon dice, armour AC and PRR, caps, thresholds) is closed by evaluating the K best solutions with the real engine and
re-linearising at the best one.

OR-Tools is optional: the module imports without it and :func:`optimise` raises :class:`SolverMissing` (``Fix:`` line included).

Map of the package (each submodule opens with a docstring saying what it holds and what it depends on; the import graph is a DAG,
``base`` <- ``problem`` <- ``linear`` <- ``model`` / ``refine`` <- ``report`` <- ``search`` <- ``cli``):

* ``base``     constants, pools and name universes, ``mob_save`` / ``dc_landing``, ``Contrib``, ``Opt``, small item-name helpers.
* ``problem``  ``Problem`` (context, scenario, evaluator, wear rules, candidates, weights; the opt-in ``rotation`` / ``dps_model`` / ``element``
               options with ``dps_of``, the one DPS function; ``state_from_build_gear``) and ``run_parallel`` (fork workers; owns ``_W``).
* ``linear``   ``totals``, ``prune`` / ``dominated``, ``shortlist``, ``EMPTY``, ``sig``: the linear stacking model without the solver.
* ``model``    ``Model`` (the CP-SAT encoding), ``SolverMissing``, ``_require_solver``, the optional ``cp_model`` import (owner of that name).
* ``refine``   filigree legality, ``top_moves``, ``_runner_ups``, ``local_search``, ``strip_useless``, ``state_text``.
* ``report``   ``finalise`` and its justification / floors / caps / sets helpers, ``dps_scales``.
* ``search``   ``round_candidates``, ``_solve_round``, ``optimise``, ``optimise_leveling``, ``_seed_state`` (``seed_gear``).
* ``cli``      ``render_md``, ``main`` (``python -m ddoengine.gearopt`` runs it through ``__main__.py``); the opt-in flags ``--rotation``,
               ``--dps-model`` (sheet | build | sheet-rotation), ``--fast-rotation``, ``--main-element``, ``--seed-gear`` live in ``_add_rotation_args`` / ``_rotation_kw``.
* ``filsets``  ``probe``: the opt-in ``fil_sets`` pass (forced filigree set tiers and pairs scored by the real evaluator); ``search`` calls it, ``cli`` has
               ``--fil-sets`` / ``--fil-sets-max``. Depends on ``base``, ``linear``, ``problem``, ``refine``.
* ``mrrcouple`` the opt-in ``mrr_coupling`` helpers (queries, ``eff_of``, ``value``, ``summary``); ``Problem._mrr_coupling_weights`` measures the effective-MRR curve,
               ``Model._add_mrr_coupling`` encodes ``eff = min(raw, cap)``, ``linear.model_value`` prices it; ``cli`` has ``--mrr-coupling``. Depends on nothing.
* ``quick``    the opt-in ``quick`` mode (``optimise(quick=SECONDS)``, ``--quick``): ``budget_of``, the constants (default 90 s, 2 rounds), ``top_changes`` (the changes of
               the start set that matter most). ``search`` plans the rounds and writes ``result['quick']``; ``Model.solve(wall=)`` is the wall-clock solve. Depends on ``linear``, ``refine``.
* ``upgrades``  the single-swap mode (``upgrades()``, ``python -m service upgrades``): no solver; shortlist by the linear model, evaluate each swap with the engine, pick greedily; the augments of the replaced item
               move with it, nothing is assumed filled. Depends on ``base``, ``problem``, ``linear``, ``refine``, ``search``. Not re-exported here (import it from the submodule).
* ``buildswap`` ``replace_gear_block`` (text swap of the ``## Gear`` section, used by ``cli`` for ``--write-build``; standard library only).
* ``profile_filter``  opt-in account profile (``item_ok``, ``augment_ok``, ``filter_filigrees``): ``Problem`` calls it, late, only when ``profile`` is not None;
  patch these names there. ``optimise(profile=)`` and the ``--profile`` flags of ``cli`` feed it; rules in ``ddoengine/accountprofile.py``.

Entry points: ``optimise``, ``optimise_leveling``, ``render_md``, ``main``, ``Problem``, ``totals``, ``prune``, ``shortlist``, ``fil_legal``.

Module state lives in exactly one submodule: ``model.cp_model`` (tests fake a missing solver by setting it there), ``problem._W``
(the problem shared with fork workers, rebound by ``run_parallel``; not re-exported), ``search.Model`` / ``search.round_candidates``
(what ``_solve_round`` looks up). Names re-exported here are for old import paths; rebinding them here changes nothing.
"""
from __future__ import annotations

from .. import cache, criteria, gear, gearsets, stats, wear                    # noqa: F401  (old ``gearopt.<module>`` access)
from .. import effects as fx                                                    # noqa: F401
from ..criteria import load_criteria            # noqa: F401  (design 2: ``gearopt.load_criteria(role)``)
from .base import (  # noqa: F401
    ABILITIES, ALACRITY_POOL, AMOUNT_UNIT, AUG_COST, BAD_SLOT_PREFIXES, CASTER_ROLES, CONTENT_SKULL,
    CURVE_MIN, Contrib, DC_SAVE_MIX, DC_SAVE_PER_SKULL, DC_SAVE_R10, EHP_CAP, ENDGAME_SCENARIO, ENERGY_NAMES,
    ENGINE_CAPPED, ENGINE_TO_ROLE, FLOOR_PENALTY, INTRINSIC_SLOTS, ITEM_READ, LIGHT_POOLED, LS_LIMIT, LS_PASSES,
    LS_SOLVER, LS_TOP, NAME_UNIVERSE, ORB_TYPES, Opt, POOL_MEMBERS, ROOT, SAVE_NAMES, SCALE, SENTIENT_FILIGREES,
    SENTIENT_MIN_LEVEL, SHIELD_KINDS, SHORTLIST, SHORTLIST_PER_KIND, SKILL_NAMES, SLOTS, SOLVER_DTIME_PER_S,
    SOLVER_WALL_CAP, SPELL_ELEMENTS, SPELL_SCHOOLS, STEP_BY_TYPE, STEP_DEFAULT, TYPE_POOLS, UNOBTAINABLE, W_EPS,
    artifact_filigree_cap, dc_landing, family, mob_save, total_filigree_cap, _LEVEL_SUFFIX, _flat, _is_craft, _members,
    _pid, _slot_key, _tier_rank)
from .problem import (  # noqa: F401
    Problem, concave_lines, run_parallel, _worker)
from .linear import (  # noqa: F401
    EMPTY, dominated, item_kind, lin_state, lin_total, model_value, prune, shortlist, sig, totals, _vec, _with_slot)
from .model import (  # noqa: F401
    HAVE_ORTOOLS, Model, SolverMissing, _require_solver)
from .refine import (  # noqa: F401
    fil_legal, fil_limits, local_search, state_text, strip_useless, top_moves, _MOVE_SKIP, _fixed_opt, _plain_swaps,
    _relevant, _role_stats, _runner_ups, _swap_names, _wear_clean)
from .report import (  # noqa: F401
    RANK_ONLY_ENGINES, dps_scales, finalise, _cap_row, _duplicate_set_warnings, _justify, _level_clean, _pct,
    _sets_active, _unpriced)
from .search import (  # noqa: F401
    Result, optimise, optimise_leveling, round_candidates, _solve_round)
from .cli import (  # noqa: F401
    main, render_md)
