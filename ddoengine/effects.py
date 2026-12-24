"""Agrégateur d'effets de ddoengine : règles de cumul de DDO Builder V2.

Module PUR (bibliothèque standard seulement, aucune lecture de XML) qui réécrit
les règles décrites dans ``src#maint-ddobuilder-moteur`` :

* §2  : montant d'un ``Effect`` selon son ``AType`` (:func:`amount`) ;
* §3  : conditions d'activité (``Requirements``, :func:`reqs_met`) ;
* §4  : cumul par type de bonus (``Total()``, ``RemoveNonStacking``, fusion en
  stacks) dans :class:`Pool` ;
* §8  : bizarreries du Builder, pilotées par ``BUILDER_FIDELITY``.

Tout ce que ce module calcule est de niveau de preuve ``"E"`` (règle exacte du
Builder), sauf les points signalés ``[D]`` (défaut supposé) dans le code et dans
``src#maint-notes-effects``.

Les ``Effect`` sont des dict au format du contrat (``CONTRACT.md`` §1) ; les
``Req`` sont ``{"all": [...], "one_of": [[...]], "none_of": [[...]]}``.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: True = garde les bizarreries du Builder (EnemyType toujours faux, dé moyen
#: +0,5, décalage d'un niveau des plafonds de PV Reaper). False = corrections
#: documentées (§8). Un ``Context.builder_fidelity`` non None prime sur ce réglage.
BUILDER_FIDELITY = True

MAX_BAB = 25             # [E] MAX_BAB du Builder (ddobuilder-moteur §2.2)
MAX_CASTER_LEVEL = 40    # [E] borne du niveau de lanceur (§2.2, ClassCasterLevel)
ORIGINS = ("other", "feat", "item")

# ---------------------------------------------------------------------------
# Types de bonus (§4.1)
# ---------------------------------------------------------------------------

# [E] BonusTypes.xml du Builder, relevé le 05/11/2026 : 11 types "Always".
_DEFAULT_ALWAYS = (
    "Armor Enhancement", "Destiny", "Mythic", "Penalty", "Reaper",
    "Shield Enhancement", "Stacking", "Temporary", "Unique", "Untyped", "Weapon DR",
)
# [E] idem : 63 types "Highest Only" (« Competence » et « Competence » + espace
# final sont deux noms distincts, voir §4.1).
_DEFAULT_HIGHEST = (
    "Action Boost", "Alchemical", "Artifact", "Armor", "Base", "Centered",
    "Circumstance", "Class", "Combat Style", "Competence", "Competence ",
    "Deflection", "Determination", "Divine", "Enchantment", "Enhancement",
    "Elemental Energy", "Elemental Spell Power", "Eternal Faith", "Equipment",
    "Exceptional", "Epic", "False Life", "Feat", "Festive", "Fortune",
    "Greater Elemental Energy", "Greater Elemental Spell Power", "Guild",
    "Implement", "Improved Elemental Energy", "Improved Elemental Spell Power",
    "Insightful", "Inspiration", "Inherent", "Keen", "Legendary",
    "Legendary Elemental Energy", "Legendary Elemental Spell Power", "Level Up",
    "Luck", "Morale", "Music", "Natural Armor", "Not Set", "Orb", "Pirate",
    "Primal", "Profane", "Psionic", "Quality", "Rage", "Racial", "Resistance",
    "Sacred", "Shield", "Silver Flame", "Size", "Special", "Spooky", "Universal",
    "Vitality", "Weapon Enchantment",
)

_fallback_modes: dict | None = None


_MODE_OF: dict = {}


def _mode_of(value) -> str:
    """Normalise un mode de cumul en ``"always"`` ou ``"highest"``."""
    try:
        return _MODE_OF[value]           # engine loop 44: a pure function of the (immutable) string, read by every ``bonus_mode``
    except (KeyError, TypeError):
        mode = "highest" if str(value).strip().lower().startswith("high") else "always"
        if value.__class__ is str and len(_MODE_OF) < 256:
            _MODE_OF[value] = mode
        return mode


def reset_bonus_cache() -> None:
    """Oublie la table de bonus de repli (utile aux tests)."""
    global _fallback_modes
    _fallback_modes = None


def _fallback_bonus_modes() -> dict:
    """Table de bonus quand ``ctx.data`` est None : cache JSON, sinon table intégrée.

    Ordre : ``data/cache/bonustypes.json`` s'il existe et se lit ; sinon la
    table [E] intégrée ci-dessus (copie des 74 types de BonusTypes.xml). Dans
    les deux cas un nom inconnu est traité comme ``always``.
    """
    global _fallback_modes
    if _fallback_modes is None:
        modes = None
        path = ROOT / "data" / "cache" / "bonustypes.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw:
                modes = {str(k): _mode_of(v) for k, v in raw.items()}
        except (OSError, ValueError):
            modes = None
        if modes is None:
            modes = {n: "always" for n in _DEFAULT_ALWAYS}
            modes.update({n: "highest" for n in _DEFAULT_HIGHEST})
        _fallback_modes = modes
    return _fallback_modes


def _data_attr(data, name: str):
    """Lit ``name`` sur un objet ``Data`` ou un dict ; None si absent."""
    if data is None:
        return None
    if isinstance(data, dict):
        return data.get(name)
    return getattr(data, name, None)


class UnknownBonusType(ValueError):
    """A bonus type the data does not define, met while strict mode is on (see :func:`strict_bonus_types`)."""


_STRICT_BONUS = [False]


class strict_bonus_types:
    """Context manager (app milestone M5): inside it an unknown bonus type raises :class:`UnknownBonusType` instead of stacking as
    ``"always"`` without a word. Off by default: the rest of the engine keeps the Builder's behaviour (unknown = always). The check
    only applies when the context carries the real ``bonustypes`` table (the built-in fallback table is partial). Not thread-safe,
    like the other module-level state of the engine (one process per job)."""

    def __enter__(self):
        self._old = _STRICT_BONUS[0]
        _STRICT_BONUS[0] = True
        return self

    def __exit__(self, *exc):
        _STRICT_BONUS[0] = self._old
        return False


def bonus_mode(bonus: str, ctx: "Context | None" = None) -> str:
    """Mode de cumul d'un type de bonus : ``"highest"`` ou ``"always"`` (inconnu = always, sauf sous :class:`strict_bonus_types`)."""
    table = _data_attr(ctx.data, "bonustypes") if ctx is not None else None
    real = table is not None
    if table is None:
        table = _fallback_bonus_modes()
    if bonus in table:
        return _mode_of(table[bonus])
    norm = getattr(table, "_normalized", None)
    if _STRICT_BONUS[0] and real and bonus and not (norm and str(bonus).strip().lower() in norm()):
        raise UnknownBonusType(f"bonus type {bonus!r} is not defined in BonusTypes.xml. "
                               "Fix: update data/ddobuilder (tools/update_data.py) or correct the item that carries it.")
    return "always"


# ---------------------------------------------------------------------------
# Contexte
# ---------------------------------------------------------------------------

@dataclass
class Context:
    """État du build nécessaire pour évaluer montants et conditions (contrat §2).

    Les 24 premiers champs sont ceux du contrat ; les suivants sont des
    extensions facultatives (valeur par défaut neutre).
    """
    total_level: int = 36
    class_levels: dict = field(default_factory=dict)
    base_class_levels: dict = field(default_factory=dict)
    abilities_base: dict = field(default_factory=dict)
    abilities_total: dict = field(default_factory=dict)
    bab: int = 0
    stances: set = field(default_factory=set)
    feats: dict = field(default_factory=dict)
    enhancements: dict = field(default_factory=dict)
    ap_by_tree: dict = field(default_factory=dict)
    set_counts: dict = field(default_factory=dict)
    sliders: dict = field(default_factory=dict)
    race: str = ""
    alignment: str = ""
    skills: dict = field(default_factory=dict)
    weapon_main: dict | None = None
    weapon_off: dict | None = None
    slots: dict = field(default_factory=dict)
    enemy_types: set = field(default_factory=set)
    strikethrough: float = 0.0
    data: object = None
    # --- extensions (non prévues au contrat, toutes facultatives) ---
    classes_by_level: list = field(default_factory=list)  # classe prise à chaque niveau héroïque
    eval_level: int | None = None        # niveau d'évaluation 1-based (None = total_level)
    caster_levels: dict = field(default_factory=dict)     # classe -> niveau de lanceur
    feats_trained: dict | None = None    # dons entraînés seulement (None = comme feats)
    feats_pre_grant: dict | None = None  # dons avant les GrantFeat des améliorations (None = comme feats) : exigence "Feat"
    current_slot: str | None = None      # emplacement de la source évaluée (ItemSlot)
    starting_world: str | None = None    # monde de départ (sinon lu dans data.races)
    builder_fidelity: bool | None = None  # None = réglage du module
    _cache: dict = field(default_factory=dict, repr=False, compare=False)

    @property
    def level(self) -> int:
        """Niveau d'évaluation 1-based (``eval_level`` ou ``total_level``)."""
        return self.eval_level if self.eval_level is not None else self.total_level


def fidelity(ctx: "Context | None" = None) -> bool:
    """Vrai si les bizarreries du Builder doivent être conservées pour ce contexte."""
    if ctx is not None and ctx.builder_fidelity is not None:
        return bool(ctx.builder_fidelity)
    return BUILDER_FIDELITY


# ---------------------------------------------------------------------------
# Caractéristiques
# ---------------------------------------------------------------------------

_ABILITY_NAMES = ("Strength", "Dexterity", "Constitution", "Intelligence", "Wisdom", "Charisma")
_ABILITY_ALIASES = {n[:3].lower(): n for n in _ABILITY_NAMES}
_ABILITY_ALIASES.update({n.lower(): n for n in _ABILITY_NAMES})


def base_stat_to_bonus(value: float) -> int:
    """Modificateur de caractéristique : ``floor((valeur - 10) / 2)`` (BaseStatToBonus)."""
    return int(math.floor((value - 10) / 2.0))


def ability_name(raw) -> str | None:
    """Nom canonique d'une caractéristique ("Str", "SnapshotCharisma"... -> "Charisma")."""
    if not raw:
        return None
    name = str(raw)
    if name.startswith("Snapshot"):
        name = name[len("Snapshot"):]
    return _ABILITY_ALIASES.get(name.strip().lower(), name)


def _ability_base(ctx: Context, raw) -> float | None:
    """Valeur de base (8 + point buy + racial + montées + tomes) ou None si inconnue."""
    name = ability_name(raw)
    return ctx.abilities_base.get(name) if name else None


def _ability_total(ctx: Context, raw) -> float | None:
    """Total de la caractéristique ; repli sur la base tant que la 2e passe manque."""
    name = ability_name(raw)
    if not name:
        return None
    if name in ctx.abilities_total:
        return ctx.abilities_total[name]
    return ctx.abilities_base.get(name)


# ---------------------------------------------------------------------------
# Montant d'un effet (§2.2)
# ---------------------------------------------------------------------------

def _amounts(effect: dict) -> list:
    """Vecteur ``Amount`` de l'effet (liste de floats, éventuellement vide)."""
    return effect.get("amount") or []


def _pick(vec: list, index) -> float:
    """``vec[index]`` borné à ``[0, len-1]`` ; 0.0 si le vecteur est vide."""
    if not vec:
        return 0.0
    i = max(0, min(int(index), len(vec) - 1))
    return float(vec[i])


def _source(effect: dict):
    """Source de stacks : ``StackSource``, à défaut le premier ``Item``."""
    src = effect.get("stack_source")
    if src:
        return src
    items = effect.get("items") or []
    return items[0] if items else None


def _a_simple(e, ctx, n):
    vec = e.get("amount")                 # == ``_pick(_amounts(e), 0) * n``: index 0 of the vector, 0.0 when it is empty
    return (float(vec[0]) if vec else 0.0) * n


def _a_stacks(e, ctx, n):
    return _pick(_amounts(e), n - 1)


def _a_total_level(e, ctx, n):
    return _pick(_amounts(e), ctx.total_level - 1) * n


def _a_base_class_level(e, ctx, n):
    return _pick(_amounts(e), ctx.base_class_levels.get(_source(e), 0)) * n


def _a_class_level(e, ctx, n):
    return _pick(_amounts(e), ctx.class_levels.get(_source(e), 0)) * n


def _a_class_caster_level(e, ctx, n):
    cl = min(ctx.caster_levels.get(_source(e), 0), MAX_CASTER_LEVEL)
    return _pick(_amounts(e), cl) * n


def _a_set_bonus_count(e, ctx, n):
    return _pick(_amounts(e), ctx.set_counts.get(_source(e), 0)) * n


def _a_feat_count(e, ctx, n):
    # Au-delà du vecteur, le Builder logue une erreur et prend le dernier élément.
    return _pick(_amounts(e), ctx.feats.get(_source(e), 0)) * n


def _a_ap_count(e, ctx, n):
    return _pick(_amounts(e), 0) * ctx.ap_by_tree.get(_source(e), 0)


def _a_ability_value(e, ctx, n):
    # [M] Ten Thousand Stars (seul usage d'AbilityValue) : tooltip "+1 Ranged Power per Wisdom",
    # mesuré 163 -> 215 = score total (modificateur 21). Le Builder lit la base
    # (Feats.xml:8654) : écart sourcé par le jeu. Repli sur la base tant que la 2e passe manque.
    return float(_ability_total(ctx, _source(e)) or 0.0)


def _capped_total(e, ctx) -> float:
    total = float(_ability_total(ctx, _source(e)) or 0.0)
    cap = e.get("cap")
    return min(total, float(cap)) if cap is not None else total


def _a_ability_total(e, ctx, n):
    return _capped_total(e, ctx)


def _a_half_ability_total(e, ctx, n):
    # [D] « idem /2.0 » : le plafond s'applique avant la division (voir NOTES).
    return _capped_total(e, ctx) / 2.0


def _a_ability_total_index(e, ctx, n):
    # Le Builder indexe avec min(total, N) : on borne à N-1 (bug latent évité).
    total = _ability_total(ctx, _source(e)) or 0.0
    return _pick(_amounts(e), int(total))


def _ability_mod(e, ctx) -> int:
    total = _ability_total(ctx, _source(e))
    return base_stat_to_bonus(total if total is not None else 10)


def _a_ability_mod(e, ctx, n):
    return float(_ability_mod(e, ctx))


def _a_half_ability_mod(e, ctx, n):
    return float(int(_ability_mod(e, ctx) / 2.0))     # troncature vers zéro


def _a_third_ability_mod(e, ctx, n):
    return float(int(_ability_mod(e, ctx) / 3.0))


def _a_slider(e, ctx, n):
    return _pick(_amounts(e), 0) * float(ctx.sliders.get(_source(e), 0.0))


def _a_slider_value_lookup(e, ctx, n):
    items = e.get("items") or []
    slider = float(ctx.sliders.get(items[0], 0.0)) if items else 0.0
    return _pick(_amounts(e), ctx.class_levels.get(e.get("stack_source"), 0)) * slider


def _a_bab(e, ctx, n):
    return _pick(_amounts(e), 0) * min(ctx.bab, MAX_BAB)


def _a_half_strikethrough(e, ctx, n):
    return ctx.strikethrough / 2.0


def _a_zero(e, ctx, n):
    return 0.0


_AMOUNT_HANDLERS = {
    "": _a_simple, "Simple": _a_simple, "Stacks": _a_stacks,
    "TotalLevel": _a_total_level, "BaseClassLevel": _a_base_class_level,
    "ClassLevel": _a_class_level, "ClassCasterLevel": _a_class_caster_level,
    "SetBonusCount": _a_set_bonus_count, "FeatCount": _a_feat_count,
    "APCount": _a_ap_count, "AbilityValue": _a_ability_value,
    "AbilityTotal": _a_ability_total, "HalfAbilityTotal": _a_half_ability_total,
    "AbilityTotalIndex": _a_ability_total_index, "AbilityMod": _a_ability_mod,
    "HalfAbilityMod": _a_half_ability_mod, "ThirdAbilityMod": _a_third_ability_mod,
    "Slider": _a_slider, "SliderValue": _a_slider,
    "SliderValueLookup": _a_slider_value_lookup, "BAB": _a_bab,
    "HalfStrikethrough": _a_half_strikethrough,
    "Dice": _a_zero, "CriticalDice": _a_zero, "NotNeeded": _a_zero,
    "SpellInfo": _a_zero, "SLA": _a_zero,
}


def amount(effect: dict, ctx: Context, stacks: int = 1) -> float:
    """Montant d'un effet selon son ``AType`` (ddobuilder-moteur §2.2).

    ``stacks`` est le compteur de fusion (1 par défaut). Un AType absent vaut
    ``Simple`` ; un AType inconnu vaut 0 (voir src#maint-notes-effects).
    """
    handler = _AMOUNT_HANDLERS.get(effect.get("atype") or "")
    if handler is None:
        return 0.0
    return float(handler(effect, ctx, stacks))


# ---------------------------------------------------------------------------
# Requirements (§3)
# ---------------------------------------------------------------------------

def _items(req: dict) -> list:
    """Liste ``Item`` d'un Requirement (accepte une chaîne seule)."""
    it = req.get("item")
    if it is None:
        return []
    return [it] if isinstance(it, str) else list(it)


def _first(req: dict):
    items = _items(req)
    return items[0] if items else None


def _value(req: dict) -> float | None:
    """``Value`` du Requirement en float, None si absent ou illisible."""
    v = req.get("value")
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _at_least(have: float, req: dict) -> bool:
    """``have >= Value`` ; sans ``Value``, ``have > 0``."""
    v = _value(req)
    return have > 0 if v is None else have >= v


def _is_construct(ctx: Context) -> bool:
    info = _race_info(ctx)
    for key in ("is_construct", "construct", "IsConstruct"):
        if key in info:
            return bool(info[key])
    raw = info.get("raw")
    if isinstance(raw, dict) and "IsConstruct" in raw:
        return bool(raw["IsConstruct"])
    return ctx.race in ("Warforged", "Bladeforged")     # [D] repli sans données


def _race_info(ctx: Context) -> dict:
    races = _data_attr(ctx.data, "races")
    info = races.get(ctx.race) if isinstance(races, dict) else None
    return info if isinstance(info, dict) else {}


def _base_of(ctx: Context, cls: str) -> str:
    """Classe de base d'une classe (archétype/prestige) ; elle-même par défaut."""
    classes = _data_attr(ctx.data, "classes")
    info = classes.get(cls) if isinstance(classes, dict) else None
    if isinstance(info, dict) and info.get("base_class"):
        return info["base_class"]
    return cls


def _class_at(ctx: Context, level0: int) -> str | None:
    """Classe prise au niveau 0-based ``level0`` ; Epic 21-30, Legendary au-delà [D]."""
    seq = ctx.classes_by_level
    if 0 <= level0 < len(seq):
        return seq[level0]
    if level0 >= 20 and seq:
        return "Epic" if level0 < 30 else "Legendary"
    return None


def _levels_up_to(ctx: Context, level0: int, same) -> int:
    """Nombre de niveaux (jusqu'à ``level0`` inclus) dont la classe vérifie ``same``."""
    n = sum(1 for c in ctx.classes_by_level[:level0 + 1] if same(c))
    if same("Epic"):
        n += max(0, min(level0 + 1, 30) - 20)
    if same("Legendary"):
        n += max(0, level0 + 1 - 30)
    return n


def _element_names(ctx: Context, internal: str) -> set:
    """Noms d'élément correspondant à un InternalName (via ``data.trees`` si dispo)."""
    data = ctx.data
    cache = ctx._cache
    if cache.get("enh_data_id") != id(data):
        # the mapping is a function of the data object alone: shared by every context of that object (the entry keeps the object alive, so its id
        # cannot be reused), instead of being rebuilt over every tree for each new context
        hit = _ENH_MAP_MEMO.get(id(data))
        if hit is None or hit[0] is not data:
            mapping: dict = {}
            trees = _data_attr(data, "trees")
            for tree in (trees or {}).values():
                for item in tree.get("items", []):
                    if item.get("internal"):
                        mapping.setdefault(item["internal"], set()).add(item.get("name"))
            if len(_ENH_MAP_MEMO) >= 8:
                _ENH_MAP_MEMO.clear()
            hit = _ENH_MAP_MEMO[id(data)] = (data, mapping)
        cache["enh_map"], cache["enh_data_id"] = hit[1], id(data)
    return {internal} | cache["enh_map"].get(internal, set())


_ENH_MAP_MEMO: dict = {}


def enhancement_ranks(ctx: Context, internal: str, selection: str | None = None) -> int:
    """Rangs entraînés d'une amélioration (nom ou InternalName), sélection facultative."""
    names = _element_names(ctx, internal)
    best = 0
    for key, ranks in ctx.enhancements.items():
        if len(key) < 2 or key[1] not in names:
            continue
        if selection is not None and (key[2] if len(key) > 2 else None) != selection:
            continue
        best = max(best, ranks)
    return best


_REQ_HANDLERS: dict = {}


def _req(*names):
    """Enregistre un évaluateur de Requirement sous un ou plusieurs types."""
    def deco(fn):
        for n in names:
            _REQ_HANDLERS[n] = fn
        return fn
    return deco


@_req("Ability")
def _r_ability(req, ctx):
    have = _ability_base(ctx, _first(req))
    v = _value(req)
    return have is not None and (v is None or have >= v)


@_req("AbilityGreaterCondition")
def _r_ability_greater(req, ctx):
    items = _items(req)
    if len(items) < 2:
        return False
    a, b = _ability_base(ctx, items[0]), _ability_base(ctx, items[1])
    return a is not None and b is not None and a > b


@_req("Alignment")
def _r_alignment(req, ctx):
    return ctx.alignment.lower() in {str(i).lower() for i in _items(req)} if ctx.alignment else False


@_req("AlignmentType")
def _r_alignment_type(req, ctx):
    full = (ctx.alignment or "").strip().lower()
    words = set(full.split())
    # [E] l'alignement entier (« True Neutral ») ou un de ses mots (« Good », « Lawful ») convient
    return any(str(i).lower() == full or str(i).lower() in words for i in _items(req))


@_req("BAB")
def _r_bab(req, ctx):
    v = _value(req)
    return v is None or ctx.bab >= v


@_req("BaseClass", "BaseClassMinLevel")
def _r_base_class(req, ctx):
    return _at_least(ctx.base_class_levels.get(_first(req), 0), req)


@_req("Class", "ClassMinLevel")
def _r_class(req, ctx):
    return _at_least(ctx.class_levels.get(_first(req), 0), req)


@_req("ClassAtLevel")
def _r_class_at_level(req, ctx):
    level0, cls = ctx.level - 1, _first(req)
    if _class_at(ctx, level0) != cls:
        return False
    v = _value(req)
    return v is None or _levels_up_to(ctx, level0, lambda c: c == cls) == v


@_req("BaseClassAtLevel")
def _r_base_class_at_level(req, ctx):
    level0, base = ctx.level - 1, _first(req)
    cls = _class_at(ctx, level0)
    if cls is None or _base_of(ctx, cls) != base:
        return False
    v = _value(req)
    return v is None or _levels_up_to(ctx, level0, lambda c: _base_of(ctx, c) == base) == v


@_req("Enhancement")
def _r_enhancement(req, ctx):
    items = _items(req)
    if not items:
        return False
    ranks = enhancement_ranks(ctx, items[0], items[1] if len(items) > 1 else None)
    return _at_least(ranks, req)


@_req("Exclusive")
def _r_exclusive(req, ctx):
    # [D] Le groupe exclusif est vérifié à l'entraînement ; un effet actif
    # provient d'une amélioration déjà valide, donc la condition tient.
    return True


@_req("Feat", "FeatAnySource")
def _r_feat(req, ctx):
    # [E] "Feat" = the feat is owned BEFORE enhancement grants (chosen, class, race, past life): an enhancement that grants the
    # feat and gives a bonus "if you already have it" (Unyielding Sentinel: Deific Resilience, +5% HP) must not satisfy its own
    # requirement. "FeatAnySource" counts the feats granted by enhancements too. ``feats_pre_grant`` None = no split (same as feats).
    pool = ctx.feats
    if req.get("type") == "Feat" and ctx.feats_pre_grant is not None:
        pool = ctx.feats_pre_grant
    return pool.get(_first(req), 0) >= (_value(req) or 1)


@_req("FeatTrained")
def _r_feat_trained(req, ctx):
    pool = ctx.feats if ctx.feats_trained is None else ctx.feats_trained
    return pool.get(_first(req), 0) >= (_value(req) or 1)


def _groups(weapon: dict | None) -> set:
    """Types et groupes d'une arme ``{"type", "groups"}`` (vide si pas d'arme)."""
    if not weapon:
        return set()
    names = set(weapon.get("groups") or ())
    if weapon.get("type"):
        names.add(weapon["type"])
    return names


def _in_weapon(weapon: dict | None, items: list, one_handed_wraps: bool) -> bool:
    names = _groups(weapon)
    if one_handed_wraps and weapon and weapon.get("type") == "Handwraps":
        names.add("One Handed")          # cas spécial du Builder (§3.2)
    return any(i in names for i in items)


@_req("GroupMember", "WeaponClassMainHand")
def _r_group_main(req, ctx):
    return _in_weapon(ctx.weapon_main, _items(req), True)


@_req("GroupMember2", "WeaponClassOffHand")
def _r_group_off(req, ctx):
    return _in_weapon(ctx.weapon_off, _items(req), False)


@_req("WeaponGroup")
def _r_weapon_group(req, ctx):
    return _in_weapon(ctx.weapon_main, _items(req), True) or _in_weapon(ctx.weapon_off, _items(req), False)


@_req("WeaponTypesEquipped")
def _r_weapon_types(req, ctx):
    items = _items(req)
    if "All" in items:
        return bool(ctx.weapon_main or ctx.weapon_off)
    if len(items) >= 2:
        # [E] deux Item = une paire (main, secondaire), ex. Rapier/Rapier ou Dagger/Kukri
        return _in_weapon(ctx.weapon_main, items[:1], False) and _in_weapon(ctx.weapon_off, items[1:2], False)
    return _in_weapon(ctx.weapon_main, items, False) or _in_weapon(ctx.weapon_off, items, False)


@_req("ItemSlot")
def _r_item_slot(req, ctx):
    slot = _first(req)
    if ctx.current_slot is not None:
        return ctx.current_slot == slot
    return bool(ctx.slots.get(slot))     # [D] repli : l'emplacement est occupé


def _slot_entry(ctx: Context, slot):
    entry = ctx.slots.get(slot)
    return entry if isinstance(entry, dict) and entry else None


def _slot_type_names(entry: dict) -> set:
    """Chaînes décrivant le type de l'objet d'un emplacement (arme, armure, bouclier)."""
    names: set = set()
    layers = [entry]
    if isinstance(entry.get("data"), dict):
        layers.append(entry["data"])
    for layer in layers:
        for key in ("type", "weapon_type", "armor", "armor_type", "shield", "shield_type", "weapon"):
            v = layer.get(key)
            if isinstance(v, dict):
                v = v.get("type")
            if isinstance(v, str) and v:
                names.add(v)
    return names


@_req("ItemTypeInSlot")
def _r_item_type_in_slot(req, ctx):
    items = _items(req)
    if len(items) < 2:
        return False
    entry = _slot_entry(ctx, items[0])
    if items[1] == "Empty":
        return entry is None
    return entry is not None and items[1] in _slot_type_names(entry)


@_req("MaterialType")
def _r_material(req, ctx):
    items = _items(req)
    if len(items) < 2:
        return False
    entry = _slot_entry(ctx, items[1])
    if entry is None:
        return False
    for layer in (entry, entry.get("data") if isinstance(entry.get("data"), dict) else {}):
        if layer.get("material") == items[0]:
            return True
    return False


@_req("Level", "SpecificLevel")
def _r_level(req, ctx):
    v = _value(req)
    return v is None or ctx.level >= v


@_req("Race")
def _r_race(req, ctx):
    return ctx.race in _items(req)


@_req("RaceConstruct")
def _r_race_construct(req, ctx):
    return _is_construct(ctx)


@_req("NotConstruct")
def _r_not_construct(req, ctx):
    return not _is_construct(ctx)


@_req("Skill")
def _r_skill(req, ctx):
    return _at_least(ctx.skills.get(_first(req), 0), req)


@_req("StartingWorld")
def _r_starting_world(req, ctx):
    info = _race_info(ctx)
    raw = info.get("raw") if isinstance(info.get("raw"), dict) else {}
    world = ctx.starting_world or info.get("starting_world") or info.get("StartingWorld") \
        or raw.get("StartingWorld")
    return world is not None and world == _first(req)


_PERCENT_STANCE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)%\s*(.+)$")


@_req("Stance")
def _r_stance(req, ctx):
    name = _first(req)
    if name is None:
        return False
    if name in ctx.stances or name.casefold() in {str(x).casefold() for x in ctx.stances}:   # the XML spells one Longbow item in lowercase
        return True
    m = _PERCENT_STANCE.match(name)
    if not m:
        return False
    threshold, slider = float(m.group(1)), float(ctx.sliders.get(m.group(2), 0.0))
    return slider >= threshold if threshold >= 0 else slider < abs(threshold)


@_req("EnemyType")
def _r_enemy_type(req, ctx):
    if fidelity(ctx):
        return False                      # [E] toujours faux dans le Builder
    return any(i in ctx.enemy_types for i in _items(req))


def requirement_met(req: dict, ctx: Context) -> bool:
    """Évalue un Requirement ``{"type", "item", "value"}`` (§3.2) ; type inconnu = faux [D]."""
    handler = _REQ_HANDLERS.get(req.get("type"))
    return bool(handler(req, ctx)) if handler else False


def reqs_met(reqs: dict | None, ctx: Context) -> bool:
    """Bloc ``Requirements`` : ET des directes, OU de chaque ``one_of``, NON-OU de chaque ``none_of``.

    ``None`` ou bloc vide = vrai. Un groupe ``one_of`` vide est ignoré [D].
    """
    if not reqs:
        return True
    for r in reqs.get("all") or ():
        if not requirement_met(r, ctx):
            return False
    for group in reqs.get("one_of") or ():
        if group:
            for r in group:
                if requirement_met(r, ctx):
                    break
            else:
                return False
    for group in reqs.get("none_of") or ():
        for r in group:
            if requirement_met(r, ctx):
                return False
    return True


def stance_names(reqs: dict | None) -> set:
    """Names of the stances a ``Requirements`` block asks for (round 7, WP1): direct and ``one_of`` Stance requirements.

    Slider-style stance names (``"50% Slider"``, :data:`_PERCENT_STANCE`) are not stances and are left out; ``none_of`` groups
    (stances that must be OFF) are not returned. Used by ``stats`` to tell which stances an effect depends on (offensive toggles,
    ``stances_available``).
    """
    if not reqs:
        return set()
    out: set = set()
    groups = [list(reqs.get("all") or ())]
    for group in reqs.get("one_of") or ():
        groups.append(list(group or ()))
    for group in groups:
        for r in group:
            if r.get("type") == "Stance":
                for name in _items(r):
                    if name and not _PERCENT_STANCE.match(str(name)):
                        out.add(name)
    return out


#: Effect type -> sheet key (``stats`` values) that exports it, round 7 (design 5.1 and 2.1 S3-S14). The single list of what the sheet
#: now reads from the pool beyond the pre-round-7 routing; ``test_effects`` checks every name is a real effect type of the data and
#: that the pool can total it.
EXPORTED_EFFECT_TYPES = {
    "Weapon_Alacrity": "alacrity_by_class", "WeaponAlacrityClass": "alacrity_by_class",
    "Weapon_DamageCritical": "crit_damage_bonus", "Weapon_AttackCritical": "crit_confirm_bonus",
    "WeaponAttackBonusCriticalClass": "crit_confirm_bonus", "Weapon_VorpalRange": "vorpal_range",
    "SongDoublestrike": "song_ds", "SongDoubleshot": "song_dshot",
    "SpellPenetrationBonus": "spell_penetration", "SongSpellPenetration": "spell_penetration",
    "CasterLevelSpell": "spell_cl", "CasterLevelSchool": "spell_cl", "MaxCasterLevel": "spell_max_cl",
    "MaxCasterLevelSpell": "spell_max_cl", "MaxCasterLevelSchool": "spell_max_cl", "SongCasterLevel": "spell_cl",
    "SpellPointCostPercent": "sp_cost_pct", "SpellCostReduction": "sp_cost_reduction",
    "SaveNoFailOn1": "no_nat1_fail", "EnergyResistance": "energy_res", "EnergyAbsorbance": "energy_abs", "DR": "dr_flat",
    "UnconsciousRange": "unconscious_range", "MovementSpeed": "movement_speed_pct", "Displacement": "concealment",
    "ShieldEnchantment": "ac (PARAMS ac_shield_enchant)", "ThreatBonusMelee": "threat", "ThreatBonusRanged": "threat",
    "ThreatBonusSpell": "threat", "Regeneration": "hp_regen_hps", "HealingAmplification": "healing_amp_by_school",
    "NegativeHealingAmplification": "healing_amp_by_school", "RepairAmplification": "healing_amp_by_school",
    "SkillBonus": "skill_totals", "SkillBonusAbility": "skill_totals",
    **{"MetamagicCost" + m: "metamagic_cost" for m in ("Empower", "Maximize", "Intensify", "Quicken", "Heighten", "Enlarge", "Extend", "Accelerate",
                                                      "Embolden", "EmpowerHealing", "EschewMaterials")},
}


# ---------------------------------------------------------------------------
# Pool et cumul (§4)
# ---------------------------------------------------------------------------

class Breakdown:
    """Résultat de :meth:`Pool.total` : total, base avant pourcentages, détail.

    ``contributions`` is built on first read from the internal rows (most totals of a compute only read ``total``); the same
    list object is returned on every later read. Same constructor, equality and repr as the former dataclass."""
    __slots__ = ("total", "base", "_contributions", "_rows")

    def __init__(self, total: float = 0.0, contributions: list | None = None, base: float = 0.0, *, _rows: list | None = None):
        self.total = total
        self.base = base
        self._rows = _rows
        self._contributions = (contributions if contributions is not None else []) if _rows is None else None

    @property
    def contributions(self) -> list:
        if self._contributions is None:
            self._contributions = [_finish(r) for r in self._rows]
            self._rows = None
        return self._contributions

    @contributions.setter
    def contributions(self, value: list) -> None:
        self._contributions, self._rows = value, None

    def __eq__(self, other):
        if other.__class__ is not self.__class__:
            return NotImplemented
        return (self.total, self.contributions, self.base) == (other.total, other.contributions, other.base)

    __hash__ = None

    def __repr__(self) -> str:
        return f"Breakdown(total={self.total!r}, contributions={self.contributions!r}, base={self.base!r})"

    def __float__(self) -> float:
        return float(self.total)


class Entry:
    """Effet mono-type stocké dans un :class:`Pool` (avec son compteur de stacks).

    Invariant (engine loop 38): ``effect`` may be one dict shared by the pools of every build (a feat or enhancement effect registered by
    :func:`freeze`, with a shared ``types`` list). Never edit it in place; copy first, as ``gear.py`` does."""
    __slots__ = ("effect", "type", "origin", "source", "sources", "stacks", "list_name", "slot",
                 "bonus", "percent", "display", "value", "reqs", "atype", "vec0")

    def __init__(self, effect: dict, type_: str, origin: str, source: str, list_name: str, slot=None):
        self.slot = slot
        self.effect = effect
        # Fields ``Pool._row`` reads on every total, read once: ``effect`` may be shared (see the class docstring) and nothing edits an entry's effect.
        get = effect.get
        self.bonus = get("bonus") or ""
        self.percent = bool(get("percent"))
        self.display = get("display")
        self.value = get("value")
        self.reqs = get("reqs")
        self.atype = get("atype") or ""
        vec = get("amount")
        try:
            # what ``_a_simple`` multiplies by the stacks; None = let the handler read it (and raise) at total time as before
            self.vec0 = (float(vec[0]) if vec else 0.0)
        except (TypeError, ValueError, IndexError, KeyError):
            self.vec0 = None
        self.type = type_
        self.origin = origin
        self.source = source
        self.sources = [source]
        self.stacks = 1
        self.list_name = list_name

    def clone(self) -> "Entry":
        """A copy that shares the (never edited) ``effect`` and owns the two fields a later ``Pool.add`` of a twin edits, ``stacks`` and ``sources``."""
        c = _new_entry_obj(Entry)
        c.effect, c.type, c.origin, c.source, c.slot = self.effect, self.type, self.origin, self.source, self.slot
        c.sources, c.stacks, c.list_name = list(self.sources), self.stacks, self.list_name
        c.bonus, c.percent, c.display, c.value = self.bonus, self.percent, self.display, self.value
        c.reqs, c.atype, c.vec0 = self.reqs, self.atype, self.vec0
        return c


_new_entry_obj = object.__new__


def _identity(effect: dict) -> tuple:
    """Identité d'un effet pour la fusion (§4.4) : tous les champs sauf rank, source, raw."""
    return (
        effect.get("display"), tuple(effect.get("types") or ()), effect.get("bonus") or "",
        tuple(effect.get("items") or ()), effect.get("atype") or "", tuple(effect.get("amount") or ()),
        effect.get("value"), effect.get("stack_source"), bool(effect.get("percent")),
        effect.get("weapon"), bool(effect.get("as_item")), bool(effect.get("rare")),
        bool(effect.get("item_specific")), effect.get("cap"),
        _dumps_key(effect.get("dice")),
        _dumps_key(effect.get("reqs")),
    )


_DUMPS: dict = {}


def _dumps_key(x) -> str:
    """``json.dumps(x, sort_keys=True, default=str)`` (``"null"`` for the very common None without going through the encoder).

    The ``reqs`` and ``dice`` objects of the data are shared by every copy of an effect and never modified in place (they are
    replaced, ``gear._merge_reqs``), so the string is kept per object identity (the entry holds the object: its id cannot be reused)."""
    if x is None:
        return "null"
    hit = _DUMPS.get(id(x))
    if hit is not None and hit[0] is x:
        return hit[1]
    s = json.dumps(x, sort_keys=True, default=str)
    if len(_DUMPS) >= 65536:
        _DUMPS.clear()
    _DUMPS[id(x)] = (x, s)
    return s


#: ``id(effect) -> (effect, fusable, display, as_item, rest, {type: single-type copy})`` of the data effects registered by :func:`freeze` (engine loop 38). ``rest`` is the
#: type-independent tail of the fusion key built by ``Pool._add_one``; the entry holds the effect, so its id cannot be reused. Cleared at the cap.
_FROZEN: dict = {}
_FROZEN_CAP = 262144   # [D] about 10 times the effects of the feats and enhancement trees, 2026-12-08


def freeze(effect: dict) -> dict:
    """Register ``effect`` (a feat or enhancement effect of the data, shared by every build and never edited: the caller's promise) so that
    ``Pool.add`` reads the fields of its fusion key once instead of at every add. Returns ``effect``. The key built from the registered fields
    equals the one built from the dict, so a frozen and an unfrozen twin still fuse."""
    hit = _FROZEN.get(id(effect))
    if hit is not None and hit[0] is effect:
        return effect
    get = effect.get
    dice, reqs = get("dice"), get("reqs")
    rest = (get("bonus") or "", tuple(get("items") or ()), get("atype") or "", tuple(get("amount") or ()),
            get("value"), get("stack_source"), bool(get("percent")), get("weapon"), bool(get("as_item")), bool(get("rare")),
            bool(get("item_specific")), get("cap"), "null" if dice is None else _dumps_key(dice),
            "null" if reqs is None else _dumps_key(reqs))
    if len(_FROZEN) >= _FROZEN_CAP:
        _FROZEN.clear()
    _FROZEN[id(effect)] = (effect, get("bonus") != "Unique", get("display"), bool(get("as_item")), rest, {})
    return effect


def _list_of(origin: str, effect: dict) -> str:
    """Liste de cumul : ``other``, ``feat`` ou ``item`` (``as_item`` d'un don -> ``item``)."""
    if origin == "other":
        return "other"
    if origin == "item" or effect.get("as_item"):
        return "item"
    return "feat"


def compile_add(effect: dict, origin: str, source: str, slot: str | None = None) -> list:
    """What ``Pool.add(effect, origin, source, slot)`` would do, as ops for :meth:`Pool.add_compiled`: one ``(key, effect, type, origin, source, slot,
    list_name, frozen)`` per single-type copy, ``key`` being the fusion key (None: never fused) built exactly as ``Pool._add_one`` builds it."""
    if origin not in ORIGINS:
        raise ValueError(f"origin doit être dans {ORIGINS}, reçu {origin!r}")
    ops = []
    frozen = _FROZEN.get(id(effect))
    if frozen is not None and frozen[0] is not effect:
        frozen = None
    get = effect.get
    for type_ in effect.get("types") or ():
        if frozen is not None:
            display = frozen[2]
            if origin == "item" and not display:
                display = source
            list_name = "other" if origin == "other" else "item" if (origin == "item" or frozen[3]) else "feat"
            key = (list_name, (display, (type_,)) + frozen[4], slot) if frozen[1] else None
            ops.append((key, effect, type_, origin, source, slot, list_name, frozen if (frozen[2] or origin != "item") else None))
            continue
        display = get("display")
        if origin == "item" and not display:
            display = source
        list_name = "other" if origin == "other" else "item" if (origin == "item" or get("as_item")) else "feat"
        key = None
        if get("bonus") != "Unique":
            dice, reqs = get("dice"), get("reqs")
            key = (list_name, (
                display, (type_,), get("bonus") or "", tuple(get("items") or ()), get("atype") or "", tuple(get("amount") or ()),
                get("value"), get("stack_source"), bool(get("percent")), get("weapon"), bool(get("as_item")), bool(get("rare")),
                bool(get("item_specific")), get("cap"), "null" if dice is None else _dumps_key(dice),
                "null" if reqs is None else _dumps_key(reqs),
            ), slot)
        ops.append((key, effect, type_, origin, source, slot, list_name, None))
    return ops


class Pool:
    """Toutes les sources d'un build avant routage vers les statistiques."""

    def __init__(self) -> None:
        self._entries: list = []
        self._fused: dict = {}
        # type -> [(insertion index, entry)] in insertion order: select() reads only the requested types instead of scanning
        # every entry (a compute runs a few hundred totals over a pool of several hundred entries).
        self._by_type: dict = {}

    def __len__(self) -> int:
        return len(self._entries)

    def clone(self) -> "Pool":
        """An independent pool equal to this one (same entries in the same order, same fusion keys): the entries are copies (:meth:`Entry.clone`), so
        adding to the copy, or fusing a twin into one of its entries, never touches this pool. Engine loop 53: ``stats`` keeps the pool of the
        gear-independent sources of a build and starts each sheet from a copy."""
        new = Pool.__new__(Pool)
        entries = [e.clone() for e in self._entries]
        new._entries = entries
        # insertion index == position in ``_entries`` (``_new_entry`` stores ``len(self._entries)`` before appending)
        new._by_type = {t: [(i, entries[i]) for i, _e in lst] for t, lst in self._by_type.items()}
        pos = {id(e): i for i, e in enumerate(self._entries)}
        new._fused = {k: entries[pos[id(e)]] for k, e in self._fused.items()}
        return new

    @property
    def entries(self) -> list:
        """Toutes les entrées (copie de la liste), dans l'ordre d'ajout."""
        return list(self._entries)

    def add(self, effect: dict, origin: str, source: str, slot: str | None = None) -> None:
        """Ajoute un effet (éclaté en copies mono-type, fusionné en stacks si identique).

        ``slot`` (facultatif) : emplacement de l'objet source, posé dans ``ctx.current_slot`` pendant
        l'évaluation des requirements de l'entrée (``ItemSlot``).
        """
        if origin not in ORIGINS:
            raise ValueError(f"origin doit être dans {ORIGINS}, reçu {origin!r}")
        for type_ in effect.get("types") or ():
            self._add_one(effect, type_, origin, source, slot)

    def extend(self, effects, origin: str, source: str, slot: str | None = None) -> None:
        """Ajoute plusieurs effets issus de la même source."""
        for effect in effects:
            self.add(effect, origin, source, slot)

    def add_compiled(self, ops: list) -> None:
        """Adds what :func:`compile_add` returned for a series of ``add`` calls: the same entries in the same order as those calls made, with the
        fusion keys already built (a key is a pure function of the arguments of the call, never of the pool)."""
        fused = self._fused
        for key, effect, type_, origin, source, slot, list_name, frozen in ops:
            if key is not None:
                twin = fused.get(key)
                if twin is not None:
                    twin.stacks += 1
                    twin.sources.append(source)
                    continue
            self._new_entry(effect, type_, origin, source, slot, list_name, key, frozen)

    def _add_one(self, effect: dict, type_: str, origin: str, source: str, slot=None) -> None:
        # The fusion key is built from ``effect`` directly (what ``_identity`` of the single-type copy would read: types == (type_,),
        # display defaulted to the source name for an item), so a twin hit, the common case, copies nothing.
        frozen = _FROZEN.get(id(effect))
        if frozen is not None and frozen[0] is effect:         # a data effect registered by ``freeze``: its type-independent key fields are read once
            display = frozen[2]
            if origin == "item" and not display:
                display = source
            list_name = "other" if origin == "other" else "item" if (origin == "item" or frozen[3]) else "feat"
            key = None
            if frozen[1]:                                      # not a Unique bonus: fusable
                key = (list_name, (display, (type_,)) + frozen[4], slot)
                twin = self._fused.get(key)
                if twin is not None:
                    twin.stacks += 1
                    twin.sources.append(source)
                    return
            return self._new_entry(effect, type_, origin, source, slot, list_name, key, frozen if (frozen[2] or origin != "item") else None)
        get = effect.get
        display = get("display")
        if origin == "item" and not display:
            display = source                  # §4.4 : nom de l'objet = DisplayName
        if origin == "other":
            list_name = "other"
        elif origin == "item" or get("as_item"):
            list_name = "item"
        else:
            list_name = "feat"
        key = None
        if get("bonus") != "Unique":
            dice, reqs = get("dice"), get("reqs")
            key = (list_name, (
                display, (type_,), get("bonus") or "", tuple(get("items") or ()), get("atype") or "", tuple(get("amount") or ()),
                get("value"), get("stack_source"), bool(get("percent")), get("weapon"), bool(get("as_item")), bool(get("rare")),
                bool(get("item_specific")), get("cap"), "null" if dice is None else _dumps_key(dice),
                "null" if reqs is None else _dumps_key(reqs),
            ), slot)
            twin = self._fused.get(key)
            if twin is not None:
                twin.stacks += 1
                twin.sources.append(source)
                return
        self._new_entry(effect, type_, origin, source, slot, list_name, key)

    def _new_entry(self, effect: dict, type_: str, origin: str, source: str, slot, list_name: str, key, frozen=None) -> None:
        """Stores the first entry of a fusion key (``key`` None: never fused). ``frozen`` (the :func:`freeze` record, only when the entry's dict
        does not depend on the source) shares one single-type copy of the effect between the pools: nothing edits an entry's effect."""
        # Shallow copy: the Entry fields cached for Pool.total (amount, reqs, atype, bonus, percent, value) assume nobody edits the
        # nested lists of the caller's effect after add() (none does in ddoengine/, grep 2026-12-11).
        if frozen is not None:
            mono = frozen[5].get(type_)
            if mono is None:
                mono = frozen[5][type_] = dict(effect, types=[type_])
        else:
            mono = dict(effect)
            mono["types"] = [type_]
            if origin == "item" and not mono.get("display"):
                mono["display"] = source
        entry = Entry(mono, type_, origin, source, list_name, slot)
        self._by_type.setdefault(type_, []).append((len(self._entries), entry))
        self._entries.append(entry)
        if key is not None:
            self._fused[key] = entry

    def select(self, types: set, affects=None) -> list:
        """Entrées dont le type ∈ ``types`` et pour lesquelles ``affects(effect)`` est vrai (dans l'ordre d'ajout).

        A predicate that carries ``item_names`` (``stats.helpers._item_in`` / ``_item_only``: true when the effect's ``items`` meet that set) is written out
        in the scan instead of being called on every entry (engine loop 44); the result is the same list."""
        by = self._by_type
        if affects is not None:
            names = getattr(affects, "item_names", None)
            if names is not None:
                return self._select_items(types, names)
        if isinstance(types, str):
            pairs = by.get(types, ())
        else:
            if types.__class__ is not set:
                types = set(types)            # a set has no duplicates; any other iterable is deduplicated as before
            lists = [by[t] for t in types if t in by]
            if not lists:
                return []
            # one type: already in insertion order; several: merge back to the global insertion order
            pairs = lists[0] if len(lists) == 1 else sorted(p for lst in lists for p in lst)
        if affects is None:
            return [e for _, e in pairs]
        return [e for _, e in pairs if affects(e.effect)]

    def _select_items(self, types, names) -> list:
        """``select(types, p)`` for a predicate ``p`` true when ``effect["items"]`` meets ``names`` (a set of strings), in the order of the pool: the
        predicate written out in the scan (no call per entry)."""
        by = self._by_type
        if isinstance(types, str):
            types = (types,)
        elif types.__class__ is not set:
            types = set(types)
        lists = []
        for t in types:
            pairs = by.get(t)
            if pairs:
                match = [p for p in pairs if not names.isdisjoint(p[1].effect.get("items") or ())]
                if match:
                    lists.append(match)
        if not lists:
            return []
        if len(lists) == 1:
            return [e for _, e in lists[0]]
        return [e for _, e in sorted(p for lst in lists for p in lst)]

    # -- Total() ----------------------------------------------------------

    def total(self, types: set, ctx: Context, affects=None, base_extra: float = 0.0, memo: dict | None = None) -> Breakdown:
        """Cumule les effets sélectionnés comme ``Total()`` du Builder (§4.2).

        ``memo`` (engine loop 40): a dict the caller owns for a run of totals on one pool and one unchanged ``ctx`` (the 57 spell-power totals
        of ``compute_spells``, where most elements select the same few entries). It maps an :class:`Entry` to its pristine row, so an entry selected
        by several totals is evaluated once. A total never hands out a stored row: it works on a copy (``total`` writes ``points`` and ``reason``
        into it), ``sources`` list included. A memo of whole totals was tried and was slower (copying the rows costs more than it saves)."""
        return self.total_of(self.select(types, affects), ctx, base_extra, memo)

    def total_of(self, selected: list, ctx: Context, base_extra: float = 0.0, memo: dict | None = None) -> Breakdown:
        """:meth:`total` of entries already selected (``select(types, affects)``, in pool order): a caller that needs the selection itself reads it once."""
        if not selected and not base_extra:
            # Engine loop 44: nothing selected (about a quarter of the totals of a sheet): the general path below gives exactly this
            # (no rows, ``base = float(base_extra) + sum([])``, total == base).
            base = float(base_extra) + 0
            return Breakdown(total=base, base=base, _rows=[])
        row = self._row
        rows, rows_other, rows_feat, rows_item = [], [], [], []
        if memo is None:
            for e in selected:
                r = row(e, ctx)
                rows.append(r)
                lst = e.list_name                 # == r["list"]
                (rows_other if lst == "other" else rows_feat if lst == "feat" else rows_item).append(r)
        else:
            for e in selected:
                r = memo.get(e)
                if r is None:
                    r = memo[e] = row(e, ctx)
                r = dict(r, sources=list(r["sources"]))
                rows.append(r)
                lst = e.list_name
                (rows_other if lst == "other" else rows_feat if lst == "feat" else rows_item).append(r)
        if base_extra:
            rows.insert(0, _base_row(base_extra))
        main = rows_other + rows_feat if rows_other else rows_feat
        temps = ()
        if rows_item:
            items = [r for r in rows_item if r["active"]]
            # a single row cannot be dominated; the strict mode still checks its bonus type (``bonus_mode`` raises on an unknown one)
            if len(items) > 1 or (items and _STRICT_BONUS[0]):
                _remove_non_stacking(items, ctx)
            kept = [r for r in items if not r["dominated_by"]]
            temps = [r for r in kept if r["bonus"] == "Temporary"]
            main = main + [r for r in kept if r["bonus"] != "Temporary"]
        plain = [r for r in main if r["active"] and not r["percent"]]
        base = float(base_extra) + sum([r["amount"] for r in plain])
        total = base
        for r in main:
            if r["active"] and r["percent"]:
                r["points"] = float(int(base * r["amount"] / 100.0 + 0.5))
                total += r["points"]
        for r in temps:
            if r["percent"]:
                r["reason"] = "percent ignored (Temporary)"   # SumItems ignore les Percent
            else:
                r["points"] = r["amount"]
                total += r["points"]
        for r in plain:
            r["points"] = r["amount"]
        return Breakdown(total=total, base=base, _rows=rows)

    @staticmethod
    def _row(entry: Entry, ctx: Context) -> dict:
        reqs = entry.reqs
        if not reqs:
            active = True
        elif entry.slot is None:
            active = reqs_met(reqs, ctx)
        else:
            previous = ctx.current_slot
            ctx.current_slot = entry.slot
            try:
                active = reqs_met(reqs, ctx)
            finally:
                ctx.current_slot = previous
        stacks = entry.stacks
        handler = _AMOUNT_HANDLERS.get(entry.atype)
        if handler is None:
            amt = 0.0
        elif handler is _a_simple and entry.vec0 is not None:
            amt = float(entry.vec0 * stacks)          # == float(_a_simple(effect, ctx, stacks))
        else:
            amt = float(handler(entry.effect, ctx, stacks))
        return {
            "source": entry.source, "sources": list(entry.sources), "origin": entry.origin,
            "bonus": entry.bonus, "amount": amt,
            "applied": False, "dominated_by": None, "percent": entry.percent,
            "stacks": stacks, "type": entry.type, "list": entry.list_name,
            "display": entry.display, "points": 0.0, "active": active,
            "reason": None if active else "requirements not met", "value": entry.value,
        }


def _base_row(value: float) -> dict:
    """Ligne de détail pour ``base_extra`` (terme maison de l'appelant)."""
    return {"source": "(base_extra)", "sources": ["(base_extra)"], "origin": "other",
            "bonus": "Base", "amount": float(value), "applied": True, "dominated_by": None,
            "percent": False, "stacks": 1, "type": "", "list": "other", "display": None,
            "points": float(value), "active": True, "reason": None, "value": None}


def _remove_non_stacking(rows: list, ctx: Context) -> list:
    """RemoveNonStacking (§4.3) : marque ``dominated_by`` sur les lignes supprimées.

    Suppression immédiate élément par élément : à égalité de valeur absolue, le
    premier de la liste disparaît. ``Item`` n'est pas comparé ; ``Value`` et
    ``Percent`` le sont. Seuls les bonus « highest » sont concernés.
    """
    modes: dict = {}                # bonus type -> mode, read once per call (engine loop 44: ``bonus_mode`` was called for every row)
    for i, s in enumerate(rows):
        bonus = s["bonus"]
        mode = modes.get(bonus)
        if mode is None:
            mode = modes[bonus] = bonus_mode(bonus, ctx)
        if mode != "highest":
            continue
        # ``_dominates(t, s)`` written out: same bonus, same Percent, same Value (both None or equal), |s| <= |t|
        percent, value, size = s["percent"], s["value"], abs(s["amount"])
        for j, t in enumerate(rows):
            if j == i or t["dominated_by"] or t["bonus"] != bonus or t["percent"] != percent:
                continue
            other = t["value"]
            if (other is None) != (value is None) or other != value:
                continue
            if size <= abs(t["amount"]):
                s["dominated_by"] = t["display"] or t["source"]
                break
    return rows


def _dominates(t: dict, s: dict) -> bool:
    """Vrai si ``t`` fait disparaître ``s`` (même bonus, Value et Percent ; |s| <= |t|)."""
    if t["bonus"] != s["bonus"] or t["percent"] != s["percent"]:
        return False
    if (t["value"] is None) != (s["value"] is None) or t["value"] != s["value"]:
        return False
    return abs(s["amount"]) <= abs(t["amount"])


def _finish(row: dict) -> dict:
    """Finalise une ligne de détail : calcule ``applied`` et retire les champs internes."""
    out = dict(row)
    active = out.pop("active")
    dominated = out["dominated_by"]
    if dominated:
        out["reason"] = "dominated (highest only)"
    reason = out["reason"]
    ignored = bool(reason) and reason.startswith("percent ignored")
    out["applied"] = bool(out["applied"] or (active and not dominated and not ignored))
    return out
