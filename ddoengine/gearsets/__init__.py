"""Gear set proposer (round 7, WP12; maintainer design, sections 4.1, 4.3, 4.3a, 4.4).

Proposes, per engine, a wear-legal gear set for each leveling band and an endgame ("HL") set for each (engine, role) cell.

* **Rule W (4.1)**: an item belongs to the set of band ``[lo, hi]`` iff ``min_level <= lo``. Items with ``min_level`` in ``(lo, hi]`` are
  never scored; the best of them is recorded as ``swap_at_ml`` / ``swap_to`` on the slot.
* **Search (4.3)**: Cannith baseline (frozen, :func:`baseline_cannith`) -> per-slot pool -> proxy pre-filter -> single-item marginals ->
  top K -> set seeds -> coordinate ascent with weapon-pair and ring-pair coupling -> augment phase -> filigree phase (endgame, and
  levels >= ``sentient_min_level``) -> hysteresis (chain) -> sanity gates.
* **Objective**: per role, ``leveling_criteria.criteria_from_sheet`` scored by ``leveling_score.level_score`` (WP9 / WP10, policy
  ``given``); the set is judged by the criteria score S of the band's levels, the Cannith baseline being the reference.
* **Evidence**: every constant is in ``PARAMS`` (value, evidence letter, source) and ``PARAM_RANGES`` (D constants), nothing is fitted
  on a claim (design 1.3, 1.4). Availability data (binding, drop rate, source) is D unless ``itemsources`` supplies it.

* **Round 9 realism (package C-gearsets)**: the pool follows the wear rules of the build at the band's lo (``wear.rules_for``: proficiencies, arcane
  spell failure, shields) and, for the caster and healer groups, is not locked to the reference build's weapon type (any wearable
  item with a ``SpellcastingImplement`` buff may fill Weapon1 or Weapon2, a two-hander empties the off hand); the scenario carries the engine
  (so the healer's cure line is priced); the objective adds uncapped terms to the saturating criteria score (DPS, DC, heal, EHP floor, :data:`ROLE_EXTRA`);
  the augment phase always screens the universal spell-power augments and the build's main element; the gates refuse a set below the Cannith baseline
  on DPS, DC, EHP (tank) or heal (healer); published sets carry ``engine_version`` and ``verify`` re-scores them.

Public API (design section 5.3): ``BANDS``, ``propose_leveling``, ``propose_endgame``, ``verify``; plus ``propose_leveling_chain``,
``baseline_cannith``, ``GearSet``, ``generate_all`` and the CLI ``python3 -m ddoengine.gearsets {leveling,endgame,all,verify,refs}``.
Everything is deterministic: ties break on the item name, the evaluation budget is a count, not a clock.

Package map (a submodule only imports the ones above it; the first line of each says what it depends on):

* ``params``: constants: bands, ENGINE_ROLES, SLOTS, PARAMS / PARAM_RANGES, baseline prefs, REFERENCE_BUILDS, Pick
* ``context``: helpers, slot index, derive_spec / complete_spec, Ctx / make_ctx, Metrics, proxy
* ``session``: Session: baseline state and scored measures of one band
* ``pools``: Pools: candidate items per slot (rule W, access, types), OWNED_POLICY
* ``search``: Searcher: coordinate ascent, seeds, augment and filigree phases
* ``result``: GearSet, flags, hysteresis, RANKING_REVISION, engine_version, stale_reason
* ``propose``: _run / _run_impl and propose_leveling / propose_leveling_chain / propose_endgame / baseline_cannith / cells
* ``verify``: freeze_reference_builds, check_gearset_dict, realism_problems, rescore_set, verify
* ``cli``: generate_all, write_index, main (``python -m ddoengine.gearsets``)

Entry points: ``propose_leveling``, ``propose_leveling_chain``, ``propose_endgame``, ``baseline_cannith``, ``verify``, ``generate_all``, ``make_ctx``, ``GearSet``, ``main``.
Every name that the module used to define is re-exported here (private ones included): patch a function in the submodule that calls it
(``ddoengine.gearsets.propose._run_impl``), not here.
"""

from ..ki import KI_ENGINES  # noqa: F401
from .params import (  # noqa: F401
    ROOT, BANDS, ENDGAME_LEVEL, ENGINE_ROLES, ROLES, SLOTS, FLAGS, PARAMS, PARAM_RANGES, P, all_params, ROLE_EXTRA, ROLE_GATES,
    UNOBTAINABLE, IMPLEMENT_ENGINES, IMPLEMENT_GROUPS, SPELL_EFFECT_TYPES, ELEMENT_TYPES, DAMAGE_ELEMENTS, dc_weight, is_implement,
    data_suspect, is_two_handed, EHP_ROLE, TRAP_SKILLS, BASELINE_PREFS, BASELINE_WEAPON_PLUS, ARCANE_ENGINES, REFERENCE_BUILDS, Pick,
    SHIELD_TYPES, ORB_TYPES, SHIELD_RANK, _PW_COMMON, _PW, HEAVY_ENGINES,
)
from .context import (  # noqa: F401
    _Budget, _data, _clamp, score_map, mid_level, parse_band, _plain_from_any, IMPLEMENT_PREFIX, _is_craft, wears_implement, _INDEX_CACHE,
    _slot_index, _item_class, _SRC_RULES, _fallback_source, source_info, _accessible, _off_spec, derive_spec, complete_spec, Ctx,
    _lenient_bonus_types, UnsupportedEngine, _role_group, make_ctx, Metrics, _ELEMENT_ALIASES, ENGINE_ELEMENT, _element_match, _eff_proxy,
    _is_universal_caster,
)
from .session import (  # noqa: F401
    Session,
)
from .pools import (  # noqa: F401
    _with, _free_off_hand, _minor_artifacts, OWNED_POLICY, Pools,
)
from .search import (  # noqa: F401
    Searcher,
)
from .result import (  # noqa: F401
    GearSet, _unpriced_sets, _build_items, _sets_active, _levels, _mean, _score_state, _mean_J, _swap_annotations, _hysteresis,
    _race_locked, _flags, RANKING_REVISION, RANKING_FILES, engine_version, stale_reason, _weapon_plus, weapon_scaling, _ensure_weapon,
    _regressions,
)
from .propose import (  # noqa: F401
    _run, _run_impl, propose_leveling, propose_leveling_chain, propose_endgame, baseline_cannith, cells,
)
from .verify import (  # noqa: F401
    FORCED_REFERENCE, freeze_reference_builds, check_gearset_dict, _row_item, realism_problems, weapon_scaling_warning, rescore_set, verify,
)
from .cli import (  # noqa: F401
    _engine_task, write_index, generate_all, _print_set, main,
)
