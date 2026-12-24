"""Candidate pools mined from the knowledge base (KB), access filters and seed selection for the build generator.

Design: ``ddoengine/GENERATOR-DESIGN.md`` section 7.1 (frozen). Everything here is a *prior* for the search, never a
score: pools say what published builds of an engine contain, access filters say what an account may use, seeds are the
starting points of a run. Numbers about damage or survival come from the engine (``objectives/``), not from here.

Layering: this module imports only the existing engine modules at top level. ``legal`` (migration, strict check),
``objectives`` (Intent, versions_key, evaluate) and ``export`` (GearPlan) are Wave-1 siblings written in parallel, so they
are imported lazily inside functions and every function degrades to a documented fallback when one is missing
(the fallback is reported in the ``migration_log`` / ``reason`` of the record, never silent).

Access model (D10, level D): see :func:`access_tables` and ``src#maint-notes-catalog``.
Evidence levels follow CONTRACT.md: E data read from the cache, M modelled, C calibrated, D default.

Package map (each submodule opens with a docstring saying what it holds and what it depends on; import order = dependency order):

* ``core``       constants, ``CatalogError``, ``_sibling`` (lazy import of legal / objectives / export), ``_field``, ``_data``, memo dicts ``_POOLS`` and ``_BUILD_MEMO``
* ``own``        the player's own builds (``data/my-builds/``): files, ids, loading, ``add_build``, ``add_hub_page``, ``remove_build``
* ``kb``         KB listing and hash, mining into records, JSON cache: ``build_catalog``, ``kb_ids``, ``role_ids``, ``engine_of``, ``engine_sizes``
* ``access``     access tables and checks: ``access_ok``, ``allowed_classes``, ``allowed_races``, ``item_wearable``, ``past_lives_for``, ``check_intent``
* ``candidates`` pools mined from the KB: ``pools``, ``pool_sizes``, ``splits``, ``feat_weights``, ``tree_templates``, ``feat_chain``, ``buyable``
* ``gearfit``    gear pools and conformance of a build to an intent: ``gear_pool``, ``conform``, ``weapon_family``, ``_load_build``
* ``adapt``      ``adapt_published`` and the cold start: ``cold_start_report``, ``cold_start``
* ``selection``  ``seed_report``, ``seeds``, ``seed_survey``, ``seed_candidates``, ``screen`` (``COLD_ATTEMPTS`` lives here)
* ``report``     ``summary``, ``write_summary`` and the ``python -m ddoengine.catalog`` CLI (``__main__.py``)

Every name of the former single module ``ddoengine/catalog.py``, private ones included, is re-exported below.
Rebinding a re-exported name on this package (``catalog._records = f``) is propagated to the submodules that still hold
the old object. Names that tests patch with mock.patch (``COLD_ATTEMPTS``, ``_tier_rows``, ``_TIER_ROWS``, ``_TIER_SORTED``,
``_sibling``) are best patched on the submodule that reads them (``selection``, ``gearfit``, and every submodule that calls ``_sibling``), not on this package.
"""
from __future__ import annotations

from .core import (  # noqa: F401
    ALLOW_DUPLICATE_NAMES, _BUILD_MEMO, CATALOG_VERSION, CatalogError, CONTENT_LEVELS, _data, FEAT_FREQ_WEIGHT,
    FEAT_UNIFORM_WEIGHT, _field, FROZEN_SLOT_TYPES, GEN_DIR, MIN_ENGINE_SEEDS, _objectives, _POOLS, RELATED_ENGINES, RING_SLOTS,
    ROOT, SEED_COUNT, SEED_MAX_LOG, SEED_MIN_BEFORE_RELATED, _sibling, TEMPLATE_GREEDY_AP, TIER_POOL_PER_SLOT,
)
from .kb import (  # noqa: F401
    base_notices, base_present, build_catalog, _CATALOG, NO_BASE_NOTICES, no_builds_message, _own_record, _catalog_path, _DATA_MEMO, _dup_names, engine_of, engine_sizes, _entry, _gear_of, _HASH_MEMO, _id8, _seed_id,
    _kb_files, _kb_hash, kb_ids, _kb_signature, _memo, _mine, _real_contradictions, _record, _records, role_ids, _role_member,
    _TANK_SAYS, _tree_index,
)
from .own import add_build, add_hub_page, is_own_id, load_own, own_files, own_id, remove_build, source_info  # noqa: F401
from .access import (  # noqa: F401
    access_ok, access_tables, allowed_classes, allowed_races, _cap, check_intent, content_requirements, F2P_CLASSES, F2P_RACES,
    F2P_UNIVERSAL_TREES, _gear_data, _heroic_classes, ITEM_ML_CAP, _item_ok_for_any_race, item_wearable, PAID_DESTINIES,
    past_lives_for, _relax, _req_items, _req_pairs, _TABLES, _tables, _tier, _unaccessible, UNVERIFIED, VIP_CLASSES, VIP_RACES,
)
from .candidates import (  # noqa: F401
    buyable, feat_chain, _feat_universe, feat_weights, _median, _pool_cache_key, pool_sizes, pools, _split_key, splits,
    tree_templates,
)
from .gearfit import (  # noqa: F401
    conform, _fit_augments, _gear_plan, gear_pool, _gear_text_of, GearText, _load_build, _NO_TIER_SLOTS, _PLAN_MEMO,
    PLAN_MEMO_MAX, _record_gear_text, _repair_gear, ROLE_ARMOR_KINDS, ROLE_ARMOR_PER_KIND, _role_armor_rows, _SLOT_ITEM_KEY,
    _slot_items_by_prior, _TIER_ROWS, _tier_rows, _TIER_SORTED, _weapon_candidates, _weapon_class, _WEAPON_CLASS_INDEX,
    _weapon_fallback, weapon_family, WEAPON_FAMILY_OF_ENGINE,
)
from .adapt import (  # noqa: F401
    adapt_published, _cold_incoherent, cold_start, cold_start_report, _legal_prepare, _ns, _seed_name, _shift_class, _swap_race,
)
from .selection import (  # noqa: F401
    COLD_ATTEMPTS, COLD_KEEP, _distance, _diversify, _features, _no_seed_hint, _quality, screen, seed_candidates, seed_report,
    seed_survey, seeds,
)
from .report import (  # noqa: F401
    main, summary, write_summary,
)


# Compatibility with the former single module: ``catalog.X = new`` (research drivers, monkeypatching) used to rebind the
# one global every function read. After the split each submodule holds its own name binding, so rebinding a re-exported
# name here is propagated to every submodule whose binding is still the same object as the old package value.
import sys as _sys  # noqa: E402
import types as _types  # noqa: E402

_SUBMODULES = ("core", "own", "kb", "access", "candidates", "gearfit", "adapt", "selection", "report")


class _CatalogModule(_types.ModuleType):
    def __setattr__(self, name, value):
        old = self.__dict__.get(name, _types.ModuleType)
        super().__setattr__(name, value)
        if old is _types.ModuleType or name.startswith("__"):
            return
        for sub in _SUBMODULES:
            mod = _sys.modules.get(f"{__name__}.{sub}")
            if mod is not None and mod.__dict__.get(name, _types.ModuleType) is old:
                setattr(mod, name, value)


_sys.modules[__name__].__class__ = _CatalogModule
