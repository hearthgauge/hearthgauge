"""Feuille de stats d'un build : ``compute(build, scenario, gear) -> StatSheet`` (contrat §5).

Rassemble les sources d'effets (race, classes, dons, vies passées, améliorations rang par rang,
destinées, Reaper, équipement, sets, filigranes, buffs du scénario) dans un ``effects.Pool``,
construit le ``effects.Context`` (caractéristiques d'abord, puis le reste) et applique la table de
routage Effect -> statistique de ``src#maint-ddobuilder-moteur`` §5.0 et les formules §5.1-5.11.

Niveaux de preuve (contrat) : E exact (règle du Builder / donnée XML), M modélisé, C calibré,
D défaut supposé. Chaque statistique a son niveau dans ``levels`` ; les choix non évidents sont
dans ``src#maint-notes-stats``. Écriture originale d'après la spécification, aucun code du
Builder n'est repris.

MAP OF THE PACKAGE (submodule -> role; dependencies flow downward, nothing imports ``engine`` except ``api``)::

    consts        constants, PARAMS / PARAM_RANGES (round-7 constants with evidence level), effect-type sets, tables
    helpers       synth / named / _row, item-name matchers, tome_cap, Reaper purchase simulation (simulate_purchase*)
    base          BaseMixin: engine state (__init__), pool / context plumbing, abilities, BAB, feats, skills
    buildmemo     the gear-independent sources of a build (abilities, feats, trees; buffs and feat effects after the gear) kept per build and replayed (engine loop 53)
    settleproof   pure helpers that show a further ``settle`` round would repeat the last one; the automatic-stance plan (engine loop 66)
    sources       SourcesMixin: tree entries (enhancements, destinies, Reaper), gear resolution + memo, reference kit, buffs
    stances       StancesMixin: automatic stances, owned / available stances, toggles
    sheet_values  SheetValuesMixin: run / settle driver, HP, misc values, assumptions, sheet(); EPIC_HP_MODE lives here
    defense       DefenseMixin: AC, saves, defence exports
    spellvalues   SpellValuesMixin: spell power / crit / DC, caster levels, spell points, spell exports
    weapons       WeaponsMixin: offence values, weapon blocks, damage riders, round-7 numbers, alacrity, crit exports
    exports       ExportsMixin: utility and sustain exports
    engine        _Engine = the mixins above composed (one class, one ``self``)
    api           compute(), truncate_build()
    cli           gold_report(), main() (``python -m ddoengine.stats``, see __main__.py)

Entry points: ``compute`` (a build -> sheet), ``truncate_build`` (build at a character level), ``_Engine`` (source collection only),
``simulate_purchase`` / ``simulate_purchase_at_level`` (Reaper trees), ``tome_cap``, ``synth`` / ``named`` (effect helpers),
``reset_gear_memo`` (tests), ``gold_report`` / ``main`` (CLI).

Rebindable state: ``EPIC_HP_MODE`` is read by ``sheet_values`` only, so a test sets ``ddoengine.stats.sheet_values.EPIC_HP_MODE`` (the name
re-exported here is a copy of the default). ``_GEAR_MEMO`` lives in ``sources``, the kept build starts in ``buildmemo`` (``buildmemo.reset()`` forgets them); ``compute`` is looked up on this package by callers, so
rebinding ``stats.compute`` still works.
"""

# ruff: noqa: F401
from .consts import (
    ABILITIES, SHORT, FULL, MAX_BAB, METAMAGIC_STANCES, EPIC_STANCES_DEFAULT, GUILD_LEVEL_DEFAULT, SKILL_LEVEL_CAP, PARAMS,
    PARAM_RANGES, SWF_ALACRITY_FEATS, ALACRITY_GENERIC, ALACRITY_BUCKETS, OFFENSIVE_TYPES, HASTE_BUFFS,
    SPELL_BUFF_FALLBACK, ACP_MULTIPLIER, _param, TOME_CAPS, SKILL_ABILITY, TRAINED_ONLY_SKILLS, SPELL_POWER_SKILL,
    SP_CASTING_STATS, SPELL_ELEMENTS, SPELL_SCHOOLS, WEAPON_DAMAGE_TYPES, WEAPON_ATTACK_TYPES, SAVES, STYLE_STANCES,
)
from .helpers import (
    synth, stance_req, tome_cap, _row, named, _pct, _KEEN_BASE_3, _KEEN_BASE_2, _KEEN_BASE_0, _keen_base_range, _ability_list,
    _items_match, _item_in, _item_only, simulate_purchase, item_min_level, simulate_purchase_at_level,
)
from .sources import (
    _GEAR_MEMO, _gear_copy, reset_gear_memo, SourcesMixin,
)
from .sheet_values import (
    EPIC_HP_MODE, SheetValuesMixin,
)
from .api import (
    truncate_build, compute,
)
from .cli import (
    parse_conditions, GOLD_WHATIF, GOLD_KIND, gold_report, main,
)
from .engine import (
    _Engine,
)
