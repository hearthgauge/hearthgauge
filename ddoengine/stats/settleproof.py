"""Proof that one more round of ``settle`` would change nothing (engine loop 66).

``settle`` repeats four steps until a round leaves the state as it found it: ``auto_stances``, ``refresh_abilities``, ``compute_bab`` and
``expand_granted_feats``. The last round of every sheet is such a no-op; this module shows it BEFORE running it, from the inputs the steps read
and not from their outputs: a round repeats the previous one exactly when what the previous round changed (the ability totals, the BAB, the
feats, the pool entries of the four types the steps select, the main-hand groups the stance step reads) is read by none of the requirements and
amounts of those entries nor by the automatic stances. Any requirement type that is not listed here makes the answer "unknown" (run the round).

Depends on nothing else of the engine (pure functions over the pool, the entries and the data)."""
from __future__ import annotations

#: Pool types the settle steps select: ``AddGroupWeapon`` (weapon groups, ``auto_stances``), ``AbilityBonus`` (``refresh_abilities``),
#: ``OverrideBAB`` (``compute_bab``) and ``GrantFeat`` (``expand_granted_feats``).
SETTLE_TYPES = ("AddGroupWeapon", "AbilityBonus", "OverrideBAB", "GrantFeat")

#: Requirement types that read nothing a settle round changes (build, race, class levels, gear slots, skills, stances of the same pass, sliders).
_STATIC = frozenset({"Ability", "AbilityGreaterCondition", "Alignment", "AlignmentType", "BaseClass", "BaseClassMinLevel", "Class", "ClassMinLevel",
                     "ClassAtLevel", "BaseClassAtLevel", "Enhancement", "Exclusive", "ItemSlot", "ItemTypeInSlot", "MaterialType", "Level",
                     "SpecificLevel", "Race", "RaceConstruct", "NotConstruct", "Skill", "StartingWorld", "Stance", "EnemyType"})
_FEAT = frozenset({"Feat", "FeatAnySource", "FeatTrained"})                 # read ``ctx.feats`` by the name of the first item
_WEAPON = frozenset({"GroupMember", "GroupMember2", "WeaponClassMainHand", "WeaponClassOffHand", "WeaponGroup", "WeaponTypesEquipped"})
#: Amount types (``AType``) by what they read; anything else reads nothing a round changes.
_ATYPE_ABILITY = frozenset({"AbilityValue", "AbilityTotal", "HalfAbilityTotal", "AbilityTotalIndex", "AbilityMod", "HalfAbilityMod", "ThirdAbilityMod"})

_SCAN: dict = {}                    # id(reqs) -> (reqs, (kinds, feat names)): the reqs dicts are shared and never edited (``effects.freeze``)
_AUTO: list = [None]                # [(data, (kinds, feat names) of the automatic stances)]: one tuple read once, so a reader never pairs one data with another's value
_CAP = 100_000


def _walk(node, kinds: set, feats: set) -> None:
    """Collects the requirement types and, for a feat requirement, its first item name, from a requirement block of any nesting."""
    if isinstance(node, dict):
        kind = node.get("type")
        if kind is not None:                       # one requirement {"type", "item", "value"}; a block has the keys all / one_of / none_of
            kinds.add(kind)
            if kind in _FEAT:
                it = node.get("item")
                feats.add(it if isinstance(it, str) or it is None else (it[0] if it else None))
            return
        for v in node.values():
            _walk(v, kinds, feats)
    elif isinstance(node, (list, tuple)):
        for v in node:
            _walk(v, kinds, feats)


def scan(reqs) -> tuple:
    """``(kinds, feat names)`` of a requirement block, cached by the identity of the block."""
    if not reqs:
        return (), ()
    hit = _SCAN.get(id(reqs))
    if hit is not None and hit[0] is reqs:
        return hit[1]
    kinds, feats = set(), set()
    _walk(reqs, kinds, feats)
    out = (frozenset(kinds), frozenset(feats))
    if len(_SCAN) > _CAP:
        _SCAN.clear()
    _SCAN[id(reqs)] = (reqs, out)
    return out


def auto_footprint(data) -> tuple:
    """``(kinds, feat names)`` read by the automatic stances of ``data`` (computed once per data object)."""
    cached = _AUTO[0]
    if cached is not None and cached[0] is data:
        return cached[1]
    kinds, feats = set(), set()
    for st in data.stances.values():
        if st.get("auto") and st.get("auto_reqs"):
            _walk(st["auto_reqs"], kinds, feats)
    out = (frozenset(kinds), frozenset(feats))
    _AUTO[0] = (data, out)
    return out


_PLAN: list = [None]                # [(data, plan of the automatic stances)], read once like _AUTO


def _req_items(node, refs: set, flags: list) -> None:
    """Fills ``refs`` with the stance names an automatic stance's requirements test and ``flags`` with ``[reads weapon groups, unknown type]``."""
    if isinstance(node, dict):
        kind = node.get("type")
        if kind is not None:
            if kind == "Stance":
                it = node.get("item")
                refs.add(it if isinstance(it, str) or it is None else (it[0] if it else None))
            elif kind in _WEAPON:
                flags[0] = True
            elif kind not in _STATIC and kind not in _FEAT and kind != "BAB":
                flags[1] = True
            return
        for v in node.values():
            _req_items(v, refs, flags)
    elif isinstance(node, (list, tuple)):
        for v in node:
            _req_items(v, refs, flags)


def auto_plan(data) -> list:
    """``[(name, auto_reqs, stance names tested, reads weapon groups, unknown)]`` of the automatic stances, in the order of ``data.stances``.

    Inside one ``auto_stances`` call only the stance set and the weapon groups move, and a requirement reads them through the types ``Stance``
    and the weapon types only: an automatic stance that tested False can turn True in a later pass only if it tests a stance added since,
    or reads weapon groups that were rewritten (``unknown`` = a type this proof does not know: always tested again)."""
    cached = _PLAN[0]
    if cached is not None and cached[0] is data:
        return cached[1]
    plan = []
    for n, st in data.stances.items():
        if st.get("auto") and st.get("auto_reqs"):
            refs, flags = set(), [False, False]
            _req_items(st["auto_reqs"], refs, flags)
            plan.append((n, st["auto_reqs"], frozenset(refs), flags[0], flags[1]))
    _PLAN[0] = (data, plan)
    return plan


def pool_signature(pool) -> tuple:
    """``(entries, stacks)`` of each settle type: a pool only grows and fused twins only add stacks, so it changes when the pool does."""
    by = pool._by_type
    out = []
    for t in SETTLE_TYPES:
        lst = by.get(t)
        out.append((len(lst), sum(e.stacks for _, e in lst)) if lst else (0, 0))
    return tuple(out)


def ability_signature(pool) -> tuple:
    """``(entries, stacks)`` of the ``AbilityBonus`` entries (what the six ability totals select)."""
    lst = pool._by_type.get("AbilityBonus")
    return (len(lst), sum(e.stacks for _, e in lst)) if lst else (0, 0)


def weapon_read_state(ctx) -> tuple | None:
    """What ``auto_stances`` and ``resolve_as_played_sliders`` read of the main hand before the groups are rewritten."""
    w = ctx.weapon_main
    if not w or w.get("empty"):
        return None
    g = w.get("groups") or ()
    return ("Melee" in g, "All Ranged" in g or "Ranged" in g)


def round_is_fixed(pool, data, *, abilities_changed: bool, bab_changed: bool, feats_changed: set, pool_changed: bool, weapon_changed: bool,
                   archers_focus: bool, past_life_stances: bool) -> bool:
    """True when a further settle round provably repeats the one that just ran (see the module docstring); False when unknown."""
    if pool_changed or weapon_changed:
        return False
    if feats_changed:
        if archers_focus and "Precise Shot" in feats_changed:
            return False
        if past_life_stances:
            feats = data.feats
            if any((feats.get(n) or {}).get("acquire") == "EpicPastLife" for n in feats_changed):
                return False
    kinds, names = set(), set()
    k, f = auto_footprint(data)
    kinds |= k
    names |= f
    by = pool._by_type
    for t in SETTLE_TYPES:
        for _, e in by.get(t, ()):
            k, f = scan(e.reqs)
            if k:
                if t == "AddGroupWeapon" and not _WEAPON.isdisjoint(k):
                    return False
                kinds |= k
                names |= f
            if t in ("AbilityBonus", "OverrideBAB"):
                a = e.atype
                if a in _ATYPE_ABILITY:
                    if abilities_changed:
                        return False
                elif a == "BAB":
                    if bab_changed:
                        return False
                elif a == "FeatCount":
                    if feats_changed:
                        return False
    for kind in kinds:
        if kind in _STATIC or kind in _WEAPON:
            continue
        if kind in _FEAT:
            continue
        if kind == "BAB":
            if bab_changed:
                return False
            continue
        return False                                      # a requirement type this proof does not know
    if feats_changed and not names.isdisjoint(feats_changed):
        return False
    if feats_changed and None in names:
        return False
    return True
