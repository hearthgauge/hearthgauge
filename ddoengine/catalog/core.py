"""Shared constants, the error type, lazy-sibling helpers and the module-level memo dicts of the catalog package.

Depends on nothing inside the package (only ``pathlib`` and the engine module ``cache``). Every other submodule imports its constants from here.
The two memo dicts ``_POOLS`` and ``_BUILD_MEMO`` live here because ``kb.build_catalog`` clears them while ``candidates`` and
``gearfit`` fill them; they are only ever mutated in place, never rebound.
"""
from __future__ import annotations

from pathlib import Path

from .. import cache


ROOT = Path(__file__).resolve().parent.parent.parent
GEN_DIR = ROOT / "data" / "generated"          # owned output directory (catalog-*.json)
CATALOG_VERSION = "1"                          # bump when the mined structure changes
ALLOW_DUPLICATE_NAMES = False                  # [D] D14: never BUY an element whose display name is duplicated in the cache
FROZEN_SLOT_TYPES = ("Alter Dark Gift",)       # [D] D14: slot content copied from the seed, excluded from feat pools
SEED_MAX_LOG = 20                              # [D] migration notes allowed per KB seed; the 49 KB builds that pass strict need 1..16, 2026-11-06
SEED_COUNT = 12                                # [D] spec 7.1 "take at most 12"
SEED_MIN_BEFORE_RELATED = 6                    # [D] spec 7.1 step (3)
MIN_ENGINE_SEEDS = 3                           # [D] spec 7.1 step (4): fewer KB seeds than this triggers cold start
TIER_POOL_PER_SLOT = 12                        # [D] items per armour slot added to a restricted tier's gear pool (best prior first), round 3, 2026-11-07


FEAT_FREQ_WEIGHT, FEAT_UNIFORM_WEIGHT = 0.6, 0.4   # [D] D21 operator weights without screening


TEMPLATE_GREEDY_AP = 24                        # [D] AP of a greedy tree template when the KB never used the tree, 2026-11-06
CONTENT_LEVELS = ("f2p", "vip", "premium")
RING_SLOTS = ("Ring1", "Ring2")
#: Engines that share enough structure to lend components through transplant/crossover (never as search seeds) [D].
RELATED_ENGINES = {                            # [D] spec 7.1 step (3) plus the ranged family, 2026-11-06
    "melee-swf": ("melee-twf", "melee-snb", "melee-thf", "handwraps"),
    "melee-twf": ("melee-swf", "melee-snb", "melee-thf", "handwraps"),
    "melee-snb": ("melee-swf", "melee-twf", "melee-thf", "tank"),
    "melee-thf": ("melee-swf", "melee-twf", "melee-snb", "handwraps"),
    "handwraps": ("melee-twf", "melee-swf", "melee-thf", "ki-caster"),
    "ki-caster": ("handwraps",),
    "caster": ("caster-cold", "dc-caster"),
    "caster-cold": ("caster", "dc-caster"),
    "dc-caster": ("caster", "caster-cold"),
    "warlock-eb": ("caster", "dc-caster"),
    "bow": ("crossbow", "repeater", "thrower"),
    "crossbow": ("bow", "repeater", "thrower"),
    "repeater": ("crossbow", "bow", "thrower"),
    "thrower": ("bow", "crossbow", "repeater"),
    "tank": ("melee-snb",),
    "healer": ("caster",),
}


class CatalogError(ValueError):
    """Raised for unusable arguments or missing data; the message ends with a ``Fix:`` sentence.

    A ``ValueError`` so that the generate CLI (which reports ``ValueError`` and exits 2) prints it as is (review F07)."""


# --------------------------------------------------------------------------- lazy sibling imports
def _sibling(name: str):
    """Import a Wave-1 sibling module (legal, objectives, export); ``None`` when it is missing or broken."""
    try:
        import importlib
        return importlib.import_module(f"{__package__.rpartition('.')[0]}.{name}")
    except Exception:  # noqa: BLE001 - missing file or an unfinished sibling (any import-time error): degrade, never crash
        return None


def _objectives():
    """``ddoengine.objectives`` (a plain import: it sits below this module in the layering and has no top-level sibling import)."""
    from .. import objectives
    return objectives


def _field(obj, name, default=None):
    """Duck-typed read of an Intent field (the real Intent lives in objectives.py, tests may pass a stand-in)."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _data(data=None):
    return data if data is not None else cache.load()


_POOLS: dict = {}
_BUILD_MEMO: dict = {}
