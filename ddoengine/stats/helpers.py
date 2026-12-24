"""Small pure helpers: synthetic effects and rows (``synth``, ``named``, ``_row``), item-name matchers, tome cap per level, and the Reaper
enhancement-purchase simulation (``simulate_purchase*``). Depends on ``consts`` and ``effects`` (``freeze``)."""
from __future__ import annotations


from .. import effects as fx
from .consts import TOME_CAPS

TOME_MAX = 8   # [E] last tier of the tome cap table (+8 from level 22, Life.cpp); the rule stats.tome allows 0..8, 2026-12-16


# --------------------------------------------------------------------------- aides
def synth(types, bonus, amount, items=(), display=None, atype="Simple", reqs=None, **extra) -> dict:
    """Effect synthétique au format du contrat (effets « maison » du Builder : base, racial, armure...)."""
    eff = {"types": list(types), "bonus": bonus, "atype": atype, "amount": [float(amount)], "items": list(items),
           "value": None, "stack_source": None, "percent": False, "as_item": False, "rank": None,
           "display": display, "weapon": None, "item_specific": False, "rare": False, "cap": None,
           "dice": None, "reqs": reqs, "raw": {}}
    eff.update(extra)
    return eff


def stance_req(name: str) -> dict:
    """Bloc Req « la stance `name` est active »."""
    return {"all": [{"type": "Stance", "item": [name], "value": None}], "one_of": [], "none_of": []}


def tome_cap(level: int) -> float:
    """Plafond de bonus de tome à un niveau donné (+8 à partir de 22)."""
    for upto, cap in TOME_CAPS:
        if level <= upto:
            return cap
    return TOME_MAX


def _row(source: str, amount: float, bonus: str = "Base", origin: str = "other", **extra) -> dict:
    """Ligne de détail « maison » (même clés que ``Breakdown.contributions``)."""
    row = {"source": source, "sources": [source], "origin": origin, "bonus": bonus, "amount": float(amount),
           "applied": True, "dominated_by": None, "percent": False, "stacks": 1, "type": "", "list": origin,
           "display": source, "points": float(amount), "reason": None, "value": None}
    row.update(extra)
    return row


#: ``(id(effect), name) -> (effect, named effect)``; the entry holds the effect, so its id cannot be reused. Cleared at the cap.
_NAMED: dict = {}
_NAMED_CAP = 131072   # [D] about 5 times the effects of the feats and enhancement trees, 2026-12-08


def named(effect: dict, name: str) -> dict:
    """Copie de `effect` dont le DisplayName vaut `name` s'il n'en a pas [E].

    DDO Builder donne à chaque effet de don le nom du don (``Feat.cpp:100-105``) et à chaque effet d'amélioration le nom
    de l'élément, suivi de ``: sélection`` (``EnhancementTreeItem.cpp:495-520``). Le DisplayName fait partie de
    l'identité d'un effet (``Effect.cpp:962``) : deux dons différents aux effets identiques ne fusionnent donc pas en
    stacks (cinq vies passées raciales « +1 Dex » donnent +5, pas un seul « Stacks » indexé à 15), seuls les
    exemplaires d'une même source fusionnent.
    """
    key = (id(effect), name)
    hit = _NAMED.get(key)
    if hit is not None and hit[0] is effect:
        return hit[1]
    if effect.get("display"):
        out = effect
    else:
        out = dict(effect)
        out["display"] = name
    # Engine loop 38: the effects of feats and enhancements are shared data nobody edits; the copy is made once per (effect, name) and registered
    # for ``Pool.add`` (``fx.freeze``), so each build re-reading the same feat neither copies nor re-reads the fields of its fusion key.
    if len(_NAMED) >= _NAMED_CAP:
        _NAMED.clear()
    _NAMED[key] = (effect, fx.freeze(out))
    return out


def _pct(base: float, pct: float) -> int:
    """Pourcentage du Builder : ``int(base * pct / 100 + 0,5)`` [E] §4.2."""
    return int(base * pct / 100.0 + 0.5)


_KEEN_BASE_3 = {"Falchion", "Great Crossbow", "Kukri", "Rapier", "Scimitar"}


_KEEN_BASE_2 = {"Bastard Sword", "Dagger", "Great Sword", "Heavy Crossbow", "Khopesh", "Light Crossbow", "Longsword",
                "Repeating Heavy Crossbow", "Repeating Light Crossbow", "Shortsword", "Throwing Dagger"}


_KEEN_BASE_0 = {"Buckler", "Small Shield", "Large Shield", "Tower Shield", "Orb", "Rune Arm", "RuneArm"}


def _keen_base_range(wtype) -> int:
    """Faces added by Keen / Impact / Improved Critical for a weapon type [E] GlobalSupportFunctions.cpp:2305-2350 (WeaponBaseCriticalRange)."""
    if wtype in _KEEN_BASE_3:
        return 3
    if wtype in _KEEN_BASE_2:
        return 2
    if wtype in _KEEN_BASE_0:
        return 0
    return 1


def _ability_list(value) -> list:
    """``attack_ability`` / ``damage_ability`` of a weapon block: a string (one tag, items-extra, tests) or a list (several tags)."""
    if not value:
        return []
    return [value] if isinstance(value, str) else [a for a in value if a]


def _items_match(names):
    """Prédicat sur un Effect : `Item` vide, `All` ou l'un des `names`."""
    names = set(names)

    def affects(effect: dict) -> bool:
        items = effect.get("items") or ()
        return not items or "All" in items or not names.isdisjoint(items)
    return affects


def _item_in(*names):
    """Prédicat sur un Effect : l'un des `names` ou `All` dans `Item` (vide = faux).

    ``item_names`` lets ``Pool.select`` write the test out in its scan instead of calling the predicate (engine loop 44); the predicate itself is unchanged."""
    # [D] the Builder data spells some element tokens in lowercase (the Cleansed Scepter augment lists "poison"): the lowercase form of each name
    # is accepted too, 2026-12-16
    names = frozenset(names) | {"All"} | {n.lower() for n in names if isinstance(n, str)}

    def affects(effect: dict) -> bool:
        return not names.isdisjoint(effect.get("items") or ())
    affects.item_names = names
    return affects


def _item_in_or_empty(*names):
    """Like :func:`_item_in`, but an EMPTY ``Item`` counts as every name (a ``SpellPower`` effect written without an Item reads "+N Universal Spell Power":
    the Melony's Melody Rare effect; the Builder names the element nowhere) [E, 2026-12-16]. It carries no ``item_names``: ``Pool.select`` calls it."""
    base = _item_in(*names)

    def affects(effect: dict) -> bool:
        return not effect.get("items") or base(effect)
    return affects


def _item_only(*names):
    """Prédicat sur un Effect : l'un des `names` dans `Item`, sans compter `All` (vide = faux)."""
    names = frozenset(names)

    def affects(effect: dict) -> bool:
        return not names.isdisjoint(effect.get("items") or ())
    affects.item_names = names
    return affects


#: Abilities behind the three saves of a selection-only Reaper item (Reflex / Fortitude / Will), for the weakest-save pick.
_SAVE_ABILITY = {"Reflex Save": "Dexterity", "Fortitude Save": "Constitution", "Will Save": "Wisdom"}
#: Tie order of the weakest-save pick: the save a Reaper monster most often lands on first [D, 2026-12-16].
_SAVE_ORDER = ("Will Save", "Reflex Save", "Fortitude Save")


def pick_selection(item: dict, caster: bool, abilities: dict | None = None) -> str | None:
    """Policy selection of a simulated Reaper purchase for an item whose effects all sit in its selections [D, 2026-12-16].

    The XML gives Bulwark/Shroud, Reflex/Fortitude/Will and the ability items no effect without a choice, so a simulated purchase that leaves the
    selection empty spends points for nothing. Pick: PRR for Bulwark/Shroud, MRR for a caster; the highest base ability among the offered ones
    for an ability item (the build's primary stat); the weakest save (lowest governing base ability, ties Will, Reflex, Fortitude); the first
    selection for any other. ``None`` when the item has item-level effects or no selection (nothing to choose)."""
    sels = [s.get("name") for s in item.get("selections") or () if s.get("name")]
    if not sels or item.get("effects"):
        return None
    ab = abilities or {}
    if "PRR" in sels and "MRR" in sels:
        return "MRR" if caster else "PRR"
    if all(n in _SAVE_ABILITY for n in sels):
        order = [n for n in _SAVE_ORDER if n in sels]
        return min(order, key=lambda n: ab.get(_SAVE_ABILITY[n], 10))
    if all(n.startswith("+1 ") for n in sels):
        return max(sels, key=lambda n: ab.get(n[3:], 0))
    return sels[0]


def simulate_purchase(tree: dict, budget: int, pick=None) -> list:
    """Achat simulé de `budget` PA dans un arbre : éléments par ``min_spent`` puis niveau, tous les rangs [D].

    Respecte ``min_spent`` (PA déjà dépensés dans l'arbre) ; renvoie des entrées au format du build. ``pick(item)`` (facultatif) donne la
    sélection d'un élément qui n'a d'effets que dans ses sélections (:func:`pick_selection`).
    """
    entries, spent = [], 0
    items = sorted(tree.get("items") or (), key=lambda it: (it.get("min_spent") or 0, it.get("tier") or 0, it.get("xpos") or 0))
    for it in items:
        costs = it.get("costs") or [1]
        ranks = int(it.get("ranks") or 1)
        bought, ap = 0, 0
        while bought < ranks:
            cost = costs[min(bought, len(costs) - 1)]
            if spent + ap + cost > budget or spent < (it.get("min_spent") or 0):
                break
            ap += cost
            bought += 1
        if bought:
            entries.append({"tree": tree["name"], "item": it["name"], "selection": pick(it) if pick else None, "ranks": bought,
                            "internal": it.get("internal"), "ap": ap, "simulated": True})
            spent += ap
    return entries


def item_min_level(item: dict) -> int:
    """Niveau de personnage requis par une amélioration (exigence ``Level`` de l'XML, 0 sans exigence) [E]."""
    lv = 0
    for req in (item.get("requirements") or {}).get("all") or ():
        if req.get("type") == "Level" and isinstance(req.get("value"), (int, float)):
            lv = max(lv, int(req["value"]))
    return lv


def simulate_purchase_at_level(tree: dict, budget: int, level: int, pick=None) -> list:
    """Comme :func:`simulate_purchase`, mais n'achète que les améliorations dont le niveau requis est atteint à ``level`` [D].

    Même ordre (``min_spent``, palier, colonne), même respect de ``min_spent`` ; une amélioration trop haute est sautée, pas bloquante
    (elle l'est de fait pour celles qui exigent ses PA dépensés). Pour ``level >= 36`` le résultat est celui de ``simulate_purchase``."""
    entries, spent = [], 0
    items = sorted(tree.get("items") or (), key=lambda it: (it.get("min_spent") or 0, it.get("tier") or 0, it.get("xpos") or 0))
    for it in items:
        if item_min_level(it) > int(level):
            continue
        costs = it.get("costs") or [1]
        ranks = int(it.get("ranks") or 1)
        bought, ap = 0, 0
        while bought < ranks:
            cost = costs[min(bought, len(costs) - 1)]
            if spent + ap + cost > budget or spent < (it.get("min_spent") or 0):
                break
            ap += cost
            bought += 1
        if bought:
            entries.append({"tree": tree["name"], "item": it["name"], "selection": pick(it) if pick else None, "ranks": bought,
                            "internal": it.get("internal"), "ap": ap, "simulated": True})
            spent += ap
    return entries
