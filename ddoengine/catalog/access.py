"""Access model (D10, level D): free / VIP / premium tables, class, race, tree, feat and item access checks, past lives, intent checks.

Depends on ``core`` and the engine module ``objectives`` (imported lazily). Entry points: :func:`access_ok`, :func:`allowed_classes`,
:func:`allowed_races`, :func:`item_wearable`, :func:`past_lives_for`, :func:`check_intent`, :func:`content_requirements`.
"""
from __future__ import annotations

import dataclasses

from .. import buildmodel, cache, gear
from .core import CONTENT_LEVELS, CatalogError, _data, _field, _objectives


# --------------------------------------------------------------------------- access tables (level D)
# Source for every table below: src#maint-complements-acces-vip-f2p sections 2-4 (state of 2026-10-23, update U82.0.1),
# the same file legal.py's tables come from (a cross-module test keeps both identical). Level D: store status and prices
# change, and the file itself marks some rows [NON VERIFIE].
#: Free classes for every account: 12 base classes (Druid, Monk, Warlock free since U53) plus 6 free archetypes [D] 2026-10-23.
F2P_CLASSES = frozenset({"Barbarian", "Bard", "Cleric", "Fighter", "Paladin", "Ranger", "Rogue", "Sorcerer", "Wizard",
                         "Druid", "Monk", "Warlock", "Sacred Fist", "Dark Apostate", "Stormsinger", "Blight Caster",
                         "Dark Hunter", "Acolyte of the Skin"})


#: VIP adds Alchemist and four archetypes. Artificer and Favored Soul are purchase/favor only (premium tier) [D] 2026-10-23.
VIP_CLASSES = F2P_CLASSES | {"Alchemist", "Dragon Lord", "Dragon Disciple", "Arcane Trickster", "Wild Mage"}
#: 11 free races (4 base + 7 free for life since U53) [D] 2026-10-23.
F2P_RACES = frozenset({"Human", "Elf", "Dwarf", "Halfling", "Dragonborn", "Drow", "Gnome", "Half-Elf", "Half-Orc",
                       "Tiefling", "Wood Elf"})


#: VIP adds the paid races and Deep Gnome, the only iconic race VIP unlocks [D] 2026-10-23.
VIP_RACES = F2P_RACES | {"Warforged", "Aasimar", "Shifter", "Tabaxi", "Eladrin", "Dhampir", "Duergar", "Deep Gnome"}
#: Universal trees cost 495 DP (or a favor path); no free account owns one for sure [D] 2026-10-23.
F2P_UNIVERSAL_TREES: frozenset = frozenset()
#: Destinies: 12 of 13 free; Machrotechnic is a paid destiny (995 DP), not VIP [D] 2026-10-23.
PAID_DESTINIES = frozenset({"Machrotechnic"})
#: What is NOT checked and therefore permissive in every tier (listed in every report) [D].
#: Review F7: universal trees follow ``objectives.TREE_UNLOCK_PACKS`` (VIP gives Harper Agent and Horizon Walker, the other four are
#: favor / DP / pack purchases declared in ``Intent.packs``), items follow ``objectives.item_packs`` (Quests.xml), and the Alter Dark
#: Gift needs the Chill of Ravenloft saga.
UNVERIFIED = ("Artificer/Favored Soul favor paths are not modelled (premium tier only)",
              "Horizon Walker is VIP-free according to the Compendium only [NON VERIFIE]",
              "item packs: only items whose drop_location names a Quests.xml quest or pack are gated (about 63% of the items); events, crafting and shop items are allowed in every tier",
              "feats, Reaper trees and sets: permissive")


def access_tables(data=None) -> dict:
    """The access model as plain data: ``{tier: {"races","classes","universal_trees","destinies",...}}`` (level D).

    Representation (D10): ``content`` is a total order f2p < vip < premium, each tier a superset of the previous one.
    f2p = the free races/classes/destinies of the account; vip = f2p plus what VIP unlocks (Warforged, Aasimar, Shifter,
    Tabaxi, Eladrin, Dhampir, Duergar, Deep Gnome; Alchemist and four archetypes) and the universal trees VIP gives (Harper
    Agent, Horizon Walker: review F7, the other four are favor / DP / pack purchases, declare them in ``Intent.packs``);
    premium = everything in the cache (Artificer, Favored Soul, the other iconic races, Machrotechnic).
    Class and tree requirements gate trees; items follow their drop pack (``item_packs``); feats are permissive (``UNVERIFIED``).
    """
    data = _data(data)
    objectives = _objectives()
    classes = _heroic_classes(data)
    races = sorted(data.races)
    universal = sorted(n for n, t in data.trees.items() if t.get("kind") == "universal")
    destinies = sorted(n for n, t in data.trees.items() if t.get("kind") == "destiny")
    tier_trees = {t: sorted(n for n in universal if objectives.tree_unlocked(n, objectives.owned_packs({"content": t}))) for t in ("f2p", "vip")}
    return {
        "f2p": {"races": sorted(r for r in races if r in F2P_RACES), "classes": sorted(c for c in classes if c in F2P_CLASSES),
                "universal_trees": tier_trees["f2p"],
                "destinies": sorted(d for d in destinies if d not in PAID_DESTINIES), "level": "D", "verified": False},
        "vip": {"races": sorted(r for r in races if r in VIP_RACES), "classes": sorted(c for c in classes if c in VIP_CLASSES),
                "universal_trees": tier_trees["vip"], "destinies": sorted(d for d in destinies if d not in PAID_DESTINIES),
                "level": "D", "verified": False},
        "premium": {"races": races, "classes": sorted(classes), "universal_trees": universal, "destinies": destinies,
                    "level": "D", "verified": False},
        "unverified": list(UNVERIFIED),
        "source": "src#maint-complements-acces-vip-f2p sections 2-4 (2026-10-23)",
    }


def _heroic_classes(data) -> list[str]:
    """Playable heroic classes of the cache (``Epic``, ``Legendary`` and ``Unknown`` are level pools, not classes)."""
    return sorted(c for c in data.classes if c not in ("Epic", "Legendary", "Unknown"))


_TABLES: dict = {}


def _tables(data) -> dict:
    """Memoised :func:`access_tables` (the cache object is process-wide)."""
    hit = _TABLES.get(id(data))
    if hit is None or hit[0] is not data:
        hit = (data, access_tables(data))
        _TABLES.clear()
        _TABLES[id(data)] = hit
    return hit[1]


def _tier(intent) -> str:
    tier = _field(intent, "content", "vip") or "vip"
    if tier not in CONTENT_LEVELS:
        raise CatalogError(f"unknown content tier {tier!r}. Fix: use one of {', '.join(CONTENT_LEVELS)}.")
    return tier


def allowed_classes(intent=None, data=None) -> list[str]:
    """Heroic classes an Intent may use: the content tier minus ``intent.ban_classes`` (sorted)."""
    data = _data(data)
    ban = set(_field(intent, "ban_classes", ()) or ())
    return [c for c in _tables(data)[_tier(intent)]["classes"] if c not in ban]


def allowed_races(intent=None, data=None) -> list[str]:
    """Races an Intent may use: the content tier intersected with ``intent.races`` when given (sorted); an empty list is "not given"."""
    data = _data(data)
    races = _tables(data)[_tier(intent)]["races"]
    want = _field(intent, "races", None)
    want = set(want) if want else None      # empty = no restriction, as in check_intent and cold_start_report
    return [r for r in races if want is None or r in want]


def _req_pairs(tree: dict, types: tuple) -> list[tuple]:
    """``(type, item)`` pairs of the requirements of the given types, in ``all`` and in every ``one_of`` group."""
    req = tree.get("requirements") or {}
    out = []
    for group in [req.get("all") or []] + list(req.get("one_of") or []):
        for q in group:
            if q.get("type") in types:
                out += [(q["type"], i) for i in (q.get("item") or [])]
    return out


def _req_items(tree: dict, types: tuple) -> list[str]:
    """Item names of the requirements of the given types."""
    return [i for _, i in _req_pairs(tree, types)]


def item_wearable(name: str, race: str | None = None, feats=None, data=None) -> bool:
    """True when the item's own requirements (``Race``, ``RaceConstruct``, ``NotConstruct``, ``FeatAnySource``) hold for a race
    and an owned-feat multiset (``None`` leaves that requirement unevaluated). Review F3: a Docent is not for a Gnome."""
    data = _data(data)
    it = data.items.get(name)
    return bool(it) and not _objectives().item_requirements_unmet(it, race, dict(feats) if feats is not None else None, data)


def _item_ok_for_any_race(name: str, intent, data, feats=None) -> bool:
    """An item some race of the Intent's allowed races can wear (race-agnostic pools: the candidate's own race filters later)."""
    objectives = _objectives()
    it = data.items.get(name)
    if not it or not it.get("requirements"):
        return True
    races = allowed_races(intent, data)
    if not races:
        return True
    return any(not objectives.item_requirements_unmet(it, r, dict(feats) if feats is not None else None, data) for r in races)


ITEM_ML_CAP = 36    # [E] level cap (update 81.4): no item above ML 36 is wearable; ``max_ml`` can only lower it


def _cap(max_ml) -> int:
    """The effective item-level ceiling: ``ITEM_ML_CAP`` when ``max_ml`` is None, else ``min(ITEM_ML_CAP, max_ml)``."""
    return ITEM_ML_CAP if max_ml is None else min(ITEM_ML_CAP, int(max_ml))


def _gear_data():
    """The cache data with the extra items of ``itemsources`` merged in (``gear._load_data``, round 7 design 4.2)."""
    return gear._load_data(None)


def access_ok(kind: str, name: str, intent=None, *, race: str | None = None, feats=None, max_ml: int | None = None) -> bool:
    """True when ``name`` is usable under the Intent's content tier (D10, level D). f2p subset vip subset premium.

    kind: ``class`` | ``race`` | ``tree`` | ``item`` | ``feat``. Unknown names are False. Trees follow the class/race
    requirement in the cache; universal and paid destiny trees follow ``objectives.tree_unlocked`` (tier plus
    ``Intent.packs``). Items: level <= 36, not cosmetic-only, in a pack the Intent owns (``objectives.item_accessible``,
    review F7) and wearable (review F3): with ``race`` (and ``feats``) given, by that race; without, by at least one race
    the Intent allows. Feats: permissive except the trailing-space "Alter Dark Gift" variants (frozen genes, D14).
    ``max_ml`` (round 7, items only, keyword-only): an item above it is refused; ``None`` keeps the level cap 36 of ``ITEM_ML_CAP``.
    """
    data = _gear_data() if kind == "item" else cache.load()
    if kind == "class":
        return name in set(allowed_classes(intent, data))
    if kind == "race":
        return name in set(allowed_races(intent, data))
    if kind == "tree":
        tree = data.trees.get(name)
        if tree is None:
            return False
        if tree.get("kind") == "class":
            need = _req_pairs(tree, ("Class", "BaseClass"))
            if not need:
                return True
            ok = set(allowed_classes(intent, data))
            ok_base = {data.classes[c].get("base_class") or c for c in ok if c in data.classes}
            # Class: that exact class; BaseClass: the class or any archetype of it (an archetype shares its base class's trees)
            return any((i in ok) if typ == "Class" else (i in ok or i in ok_base) for typ, i in need)
        if tree.get("kind") == "racial":
            need = _req_items(tree, ("Race",))
            return not need or any(r in set(allowed_races(intent, data)) for r in need)
        _tier(intent)                                       # validates the content tier
        if tree.get("kind") in ("universal", "destiny"):
            return _objectives().tree_unlocked(name, _objectives().owned_packs(intent))
        return tree.get("kind") == "reaper"
    if kind == "item":
        it = data.items.get(name)
        if not it or (it.get("min_level") or 0) > _cap(max_ml):
            return False
        slots = it.get("slots") or []
        if not slots or all(str(s).startswith("Cosmetic") for s in slots):
            return False
        if not _objectives().item_accessible(name, _objectives().owned_packs(intent), data):
            return False
        if race is not None:
            return item_wearable(name, race, feats, data)
        return _item_ok_for_any_race(name, intent, data, feats)
    if kind == "feat":
        return name in data.feats and not name.endswith(" ")
    raise CatalogError(f"unknown kind {kind!r}. Fix: use class, race, tree, item or feat.")


def past_lives_for(intent, seed=None, data=None) -> dict:
    """Past lives implied by ``intent.past_lives``: ``none`` -> empty, ``max`` -> 3 of everything accessible, ``keep-seed`` -> the seed's.

    Same shape as ``Build.past_lives`` (``{"class","race","epic","iconic"}`` name -> count) so it can fill ``legal.Access.past_lives``.
    ``max`` uses the cache feats named ``Past Life: ...`` by ``acquire`` kind (E, like ``buildmodel``) filtered by the
    content tier (D): classes the account may play (archetypes included from vip), races it may play, iconic races only
    in the premium tier, every epic sphere. The Completionist-style feats whose name is no class are ignored.
    """
    data = _data(data)
    mode = _field(intent, "past_lives", "keep-seed") or "keep-seed"
    empty = {"class": {}, "race": {}, "epic": {}, "iconic": {}}
    if mode == "none" or _field(intent, "reincarnated", True) is False:
        return empty
    if mode == "custom":                                   # app M4 lot B: the lives the player really has
        out = {k: {} for k in empty}
        for kind, name, count in _field(intent, "past_lives_spec", ()) or ():
            out[kind][name] = int(count)
        return out
    if mode == "keep-seed":
        src = _field(seed, "past_lives", None) if seed is not None else None
        return {k: dict((src or {}).get(k) or {}) for k in empty}
    if mode != "max":
        raise CatalogError(f"unknown past_lives mode {mode!r}. Fix: use keep-seed, none or max.")
    classes, races = set(allowed_classes(intent, data)), set(allowed_races(intent, data))
    out = {k: {} for k in empty}
    for fname in sorted(data.feats):
        if not fname.startswith("Past Life: "):
            continue
        kind = data.feats[fname].get("acquire")
        rest = fname[len("Past Life: "):]
        if kind == "EpicPastLife":
            out["epic"][rest.rsplit(": ", 1)[-1]] = buildmodel.PAST_LIFE_MAX
        elif kind == "HeroicPastLife":
            canon = rest.rsplit(" - ", 1)[-1]                      # "Ranger - Dark Hunter" is the Dark Hunter life
            if canon in classes:
                out["class"][canon] = buildmodel.PAST_LIFE_MAX
        elif kind in ("RacialPastLife", "IconicPastLife"):
            race = (buildmodel.race_for_tail(rest, races) if kind == "IconicPastLife"      # iconic feat tail = race name minus its racial prefix
                    else rest if rest in races else None)                                  # racial lives keep the exact-name rule
            if race:
                out["iconic" if kind == "IconicPastLife" else "race"][race] = buildmodel.PAST_LIFE_MAX
    return out


def content_requirements(build, intent=None, data=None) -> dict:
    """What a build needs from the account beyond the free game (review F7): ``{"packs": {pack: [items]}, "expansions": [packs],
    "trees": [...], "alter_gift": [...], "missing": {...}}``. ``missing`` is the part the Intent's content does not cover (empty
    for a conformed build). Level D (drop_location text and the store state of 2026-10-23); items with no known pack are not listed."""
    data = _data(data)
    objectives = _objectives()
    use = objectives.content_use(build, objectives.get_scenario("P0"), data)
    packs: dict = {}
    for item, ps in use["items"].items():
        for p_ in ps:
            packs.setdefault(p_, []).append(item)
    return {"packs": {k: sorted(v) for k, v in sorted(packs.items())},
            "expansions": sorted(p_ for p_ in packs if p_ in objectives.EXPANSION_PACKS),
            "trees": use["trees"], "alter_gift": use["alter_gift"],
            "missing": objectives.content_missing(use, objectives.owned_packs(intent)) if intent is not None else None, "level": "D"}


def check_intent(intent, data=None) -> None:
    """Fail loudly, with the right advice, when an Intent asks for something that cannot exist or cannot be reached (review F07).

    Unknown race / class / pack names (typos) are listed with their closest matches; a required class that is banned, outside
    the content tier or missing from every accessible race is reported as such, so the user is not told to "pick an engine
    with KB builds" for a mistyped ``--race``. Raises :class:`CatalogError` (a ``ValueError`` ending in ``Fix:``)."""
    data = _data(data)
    objectives = _objectives()
    classes = set(_heroic_classes(data))
    races = _field(intent, "races", None) or ()
    must, ban = _field(intent, "must_classes", ()) or (), _field(intent, "ban_classes", ()) or ()
    packs = _field(intent, "packs", ()) or ()
    for what, names, universe in (("race", races, set(data.races)), ("class", must, classes), ("class", ban, classes),
                                  ("pack, paid universal tree or destiny", packs, objectives.known_packs(data))):
        for name in names:
            if name not in universe:
                raise CatalogError(f"unknown {what} {name!r}.{objectives._close(name, universe)} "
                                   f"Fix: pass an existing {what} name (case-sensitive, as in the data cache).")
    tier = _tier(intent)
    if races and not allowed_races(intent, data):
        raise CatalogError(f"none of the races {', '.join(races)} is accessible with content {tier!r}. "
                           f"Fix: use --access {'premium' if tier != 'premium' else 'vip'} or pick a race of the tier "
                           f"({', '.join(sorted(_tables(data)[tier]['races'])[:8])}, ...).")
    acc = set(allowed_classes(intent, data))
    for c in must:
        if c in ban:
            raise CatalogError(f"class {c!r} is both required and banned. Fix: remove it from one of the two lists.")
        if c not in acc:
            raise CatalogError(f"required class {c!r} is not accessible with content {tier!r}. Fix: use --access premium, or drop the class.")


def _relax(intent):
    """The Intent without the constraints a cold start repairs itself (races, required classes); content access and bans stay."""
    if isinstance(intent, dict):
        return dict(intent, races=None, must_classes=())
    if dataclasses.is_dataclass(intent):
        return dataclasses.replace(intent, races=None, must_classes=())
    import types
    return types.SimpleNamespace(**{**vars(intent), "races": None, "must_classes": ()})


def _unaccessible(rec: dict, intent, *, relax: bool = False) -> str | None:
    """Reason a mined record cannot serve this Intent (race, class, must_classes), or None.

    ``relax=True`` ignores ``intent.races`` and ``must_classes`` (content tier, bans and tree access still apply): the cold
    start takes such records as donors and repairs the race / class split itself (review F07)."""
    data = cache.load()
    if relax:
        intent = _relax(intent)
    if rec["race"] not in set(allowed_races(intent, data)):
        if rec["race"] in set(allowed_races(_relax(intent), data)):     # the tier allows it: the player's own races filter refuses it
            return f"race {rec['race']} is not one of the requested races ({', '.join(_field(intent, 'races', None) or ())})"
        return f"race {rec['race']} not accessible ({_tier(intent)})"
    ok = set(allowed_classes(intent, data))
    bad = [c for c in rec["split"] if c not in ok]
    if bad:
        return f"class {', '.join(sorted(bad))} not accessible or banned ({_tier(intent)})"
    trees = sorted({e[0] for e in rec["enh"] + rec["dest"] if e[7] > 0})
    # a universal / paid destiny tree the account has not unlocked is dropped by conform() (logged), it does not reject the donor
    bad_t = [t for t in trees if not access_ok("tree", t, intent) and (data.trees.get(t) or {}).get("kind") not in ("universal", "destiny")]
    if bad_t:
        return f"tree {', '.join(bad_t)} not accessible ({_tier(intent)})"
    miss = [m for m in (_field(intent, "must_classes", ()) or ()) if m not in rec["split"]]
    if miss:
        return f"lacks required class {', '.join(miss)}"
    return None
