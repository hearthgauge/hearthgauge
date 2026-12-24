"""Worn gear: arcane spell failure, shield proficiency (``worn_problems``) and the gear legality checker ``check_gear`` with its item
requirement helpers. Depends on ``rules``, ``legal_index``, ``access`` and ``model``."""
from __future__ import annotations

import collections

from .. import cache
from .. import effects as fx
from .legal_index import _Report, _req_text, index
from .access import Access
from .model import granted_feats


# --------------------------------------------------------------------------- arcane spell failure and shields (round 3)

#: Classes whose spells are arcane (subject to arcane spell failure). [M] ddowiki "Arcane spell failure" / class pages; the divine
#: lines (Cleric, Dark Apostate, Favored Soul, Druid, Paladin, Ranger) and the Alchemist / Artificer / Dragon Disciple (not
#: established) are left out on purpose: a missed arcane class only means no warning. 2026-11-07
ARCANE_CLASSES = frozenset({"Wizard", "Sorcerer", "Bard", "Warlock", "Stormsinger", "Wild Mage", "Acolyte of the Skin", "Arcane Trickster"})
MIN_ARCANE_LEVELS = 10      # [D] a build with fewer arcane class levels is not an arcane caster for the armour rule, 2026-11-07


def arcane_levels(build) -> int:
    """Levels of arcane casting classes in the heroic split of ``build``."""
    return sum(int(n) for c, n in (build.class_levels or {}).items() if c in ARCANE_CLASSES)


_ARMOR_STANCES = {"Light": "Light Armor", "Medium": "Medium Armor", "Heavy": "Heavy Armor", "Cloth": "Cloth Armor"}


def _effect_applies(ef: dict, armor_stance: str | None) -> bool:
    """An effect without requirements always applies; one gated only by armour-type stances applies when the worn armour has one of
    them (Armored Arcana: Light or Medium Armor); any other gate (a destiny mantle stance ...) is treated as not met."""
    reqs = ef.get("reqs")
    if not reqs:
        return True
    groups = [(reqs.get("all") or [])] + [g for g in reqs.get("one_of") or []]
    if reqs.get("none_of"):
        return False
    names = set()
    for grp in groups:
        for r in grp:
            if r.get("type") != "Stance" or not set(r.get("item") or []) <= set(_ARMOR_STANCES.values()):
                return False
            names |= set(r.get("item") or [])
    return bool(armor_stance) and armor_stance in names


def _held_totals(build, D, types: set, armor_stance: str | None = None) -> dict:
    """Rank-aware sum of the enhancement and destiny effects of the given types (selection effects of the chosen selection included):
    ``{type: total}``. A multi-valued amount is read per rank (``[-5, -10, -15]`` at rank 2 is -10) [E]. Effects gated by anything but
    the worn armour type are left out (:func:`_effect_applies`)."""
    idx = index(D)
    out: dict = collections.defaultdict(float)
    for e in list(build.enhancements or []) + list(build.destinies or []):
        it = (idx.items_by_tree.get(e.get("tree")) or {}).get(e.get("internal"))
        if not it:
            continue
        ranks = int(e.get("ranks") or 1)
        effs = list(it.get("effects") or [])
        for s in it.get("selections") or []:
            if s.get("name") == e.get("selection"):
                effs += list(s.get("effects") or [])
        for ef in effs:
            if not _effect_applies(ef, armor_stance):
                continue
            for t in ef.get("types") or []:
                if t in types and ef.get("amount"):
                    am = ef["amount"]
                    out[t] += am[min(ranks, len(am)) - 1] if len(am) > 1 else am[0]
    return dict(out)


#: Warforged / Bladeforged body feats that add their own arcane spell failure while a Docent is worn, strongest first (the Builder makes them
#: exclusive: Composite Plating is the automatic one and excludes the other two). [E] Feats.xml of the Builder data, effect
#: ``ArcaneSpellFailure`` (Composite Plating 5, Mithral Body 15, Adamantine Body 35), read from the feat effects of the cache. 2026-12-16
BODY_FEATS = ("Adamantine Body", "Mithral Body", "Composite Plating")


def body_feat_asf(build, D=None, owned=None) -> int:
    """Arcane spell failure (percent) the construct body feat of the build puts on a Docent: the ``ArcaneSpellFailure`` effect of the strongest
    of ``BODY_FEATS`` owned (``owned``: the feats from any source, default ``gear_owned_feats`` plus the chosen feats; the automatic Composite
    Plating of a Warforged / Bladeforged counts, the three feats exclude each other). 0 for a build without one. [E] feat effects of the cache."""
    D = D if D is not None else cache.load()
    if owned is None:
        owned = collections.Counter(gear_owned_feats(build, data=D))
    have = {f.get("name") if isinstance(f, dict) else f for f in (getattr(build, "feats", None) or [])}
    have |= {f for f, n in owned.items() if n}
    for name in BODY_FEATS:
        if name in have:
            for ef in ((D.feats.get(name) or {}).get("effects") or []):
                if "ArcaneSpellFailure" in (ef.get("types") or []) and ef.get("amount"):
                    return int(ef["amount"][0])
    return 0


_SHIELD_KINDS = ("Buckler", "Small Shield", "Large Shield", "Tower Shield")      # shield types that carry an arcane spell failure (orbs have none)
_TYPICAL_ASF: dict = {}


def typical_asf(kind: str, shield: bool = False) -> int:
    """Typical arcane spell failure of an armour kind (``shield=False``) or of a shield type (``shield=True``): the largest value the cache
    records for that kind, used when an item has no ``arcane_spell_failure`` at all (a Cannith Crafted skeleton: the real value is chosen at
    the forge). Cloth, Docent and orbs have none. [E] item ``armor.arcane_spell_failure`` of the cache."""
    if not _TYPICAL_ASF:
        for it in cache.load().items.values():
            arm = it.get("armor") or {}
            v = arm.get("arcane_spell_failure")
            if v is None:
                continue
            wt = (it.get("weapon") or {}).get("type")
            key = ("S", wt) if wt in _SHIELD_KINDS else ("A", arm.get("type")) if arm.get("type") else None
            if key:
                _TYPICAL_ASF[key] = max(_TYPICAL_ASF.get(key, 0), int(v))
    return _TYPICAL_ASF.get(("S" if shield else "A", kind), 0)


def feat_in_table(wtype: str, D=None) -> str | None:
    """Proficiency feat of a type that no weapon group lists (Throwing Hammer): the ``<Kind> Weapon Proficiency: <type>`` feat of the feat table, if any."""
    feats = (D if D is not None else cache.load()).feats
    for kind in ("Martial", "Exotic", "Simple"):
        if f"{kind} Weapon Proficiency: {wtype}" in feats:
            return f"{kind} Weapon Proficiency: {wtype}"
    return None


def effect_weapon_feats(owned, D=None) -> frozenset:
    """Weapon proficiency feats granted by effect: ``<Kind> Weapon Proficiency: <type>`` for every type listed after ``Proficiency`` in an
    ``AddGroupWeapon`` effect of an owned feat (Gnomish Proficiencies, Follower of ..., Half-Elf Dilettante ...). Shared by ``wear.rules_for``
    and ``check_gear`` (gear.proficiency). [E] feat effects of the cache."""
    D = D if D is not None else cache.load()
    out = set()
    for name, n in owned.items():
        if not n:
            continue
        for e in ((D.feats.get(name) or {}).get("effects") or ()):
            items = e.get("items") or ()
            if "AddGroupWeapon" in (e.get("types") or ()) and items and items[0] == "Proficiency":
                for t in items[1:]:
                    kind = None
                    for k in ("Martial", "Exotic", "Simple"):
                        if t in ((getattr(D, "weapon_groups", None) or {}).get(k) or ()):
                            kind = k
                            break
                    feat = f"{kind} Weapon Proficiency: {t}" if kind else feat_in_table(t, D)
                    if feat:
                        out.add(feat)
    return frozenset(out)


def _augment_asf(effects, etype: str, armor_stance: str | None = None) -> int:
    """Net arcane spell failure change (percent) of resolved augment ``effects`` of one ``etype``: per bonus type the strongest reduction
    counts (same-type bonuses do not stack), penalties (positive amounts, the Cannith shield augment) add up. [E] augment effects of the
    cache, bonus types Enhancement / Equipment. 2026-12-16"""
    best: dict = {}
    pen = 0.0
    for ef in effects or ():
        if etype not in (ef.get("types") or ()) or not ef.get("amount") or not _effect_applies(ef, armor_stance):
            continue
        am = float(ef["amount"][0])
        if am < 0:
            best[ef.get("bonus")] = min(best.get(ef.get("bonus"), 0.0), am)
        else:
            pen += am
    return int(sum(best.values()) + pen)


def worn_augment_effects(res, D, level: int, gearmod) -> dict:
    """``{slot: [resolved augment effects]}`` of the Armor and Weapon2 entries of a resolved gear text (``gear.resolve`` result), the two
    slots whose augments change arcane spell failure (:func:`arcane_failure`). ``gearmod`` is the ``gear`` module (passed in: no import between engine modules here)."""
    out: dict = {}
    for d in res.details or []:
        slot = d.get("slot")
        if slot not in ("Armor", "Weapon2"):
            continue
        item = ((res.slots or {}).get(slot) or {}).get("data")
        for _text, name, _method, _aslot in d.get("augments", []):
            adef = D.augments.get(name) if name else None
            if adef:
                out.setdefault(slot, []).extend(gearmod.augment_effects(adef, item, level)[0])
    return out


def arcane_failure(build, worn: dict, D=None, augments: dict | None = None) -> dict:
    """Arcane spell failure of the worn armour and shield after the reductions of the build's enhancements: ``{"armor", "shield",
    "total", "armor_item", "shield_item", "reduction", "shield_reduction"}`` (percent). ``worn`` is ``{slot: item name}``.
    Armour failure is cut by ``ArcaneSpellFailure`` effects (Armored Arcana -100, Subtle Force, Arcane Fluidity ...), shield failure by
    ``ArcaneSpellFailureShields``; neither goes below 0. ``augments`` (``{slot: [resolved effects]}``, :func:`worn_augment_effects`):
    the augments slotted in the worn Armor add their ``ArcaneSpellFailure`` effects and those in the Weapon2 shield their
    ``ArcaneSpellFailureShields`` effects (engine loop 122); None counts none. [E] item ``armor.arcane_spell_failure`` and tree and augment
    effects of the cache."""
    D = D if D is not None else cache.load()
    a_item, s_item = worn.get("Armor"), worn.get("Weapon2")
    a_type = (((D.items.get(a_item) or {}).get("armor") or {}).get("type") if a_item else None)
    red = _held_totals(build, D, {"ArcaneSpellFailure", "ArcaneSpellFailureShields"}, _ARMOR_STANCES.get(a_type))
    a_raw = 0
    if a_item:
        a_val = ((D.items.get(a_item) or {}).get("armor") or {}).get("arcane_spell_failure")
        # a MISSING value is not 0 (a Cannith Crafted skeleton: the value is chosen at the forge): the typical value of the kind, as in wear
        a_raw = int(a_val) if a_val is not None else typical_asf(a_type) if a_type not in (None, "Cloth", "Docent") else 0
        if a_type == "Docent":
            a_raw += body_feat_asf(build, D)      # the construct's own body feat is the Docent's failure
    s_it = (D.items.get(s_item) or {}) if s_item else {}
    s_arm, s_wt = (s_it.get("armor") or {}), (s_it.get("weapon") or {}).get("type")
    s_raw = 0
    if s_arm.get("shield_bonus") or s_wt in _SHIELD_KINDS:
        s_val = s_arm.get("arcane_spell_failure")
        s_raw = int(s_val) if s_val is not None else typical_asf(s_wt, True) if s_wt in _SHIELD_KINDS else 0
    red_a = int(red.get("ArcaneSpellFailure", 0))
    red_s = int(red.get("ArcaneSpellFailureShields", 0))
    if augments and a_item:
        red_a += _augment_asf(augments.get("Armor"), "ArcaneSpellFailure", _ARMOR_STANCES.get(a_type))
    if augments and s_raw:
        red_s += _augment_asf(augments.get("Weapon2"), "ArcaneSpellFailureShields")
    a = max(0, a_raw + red_a)
    s = max(0, s_raw + red_s)
    return {"armor": a, "shield": s, "total": a + s, "armor_item": a_item, "shield_item": s_item if s_raw else None,
            "reduction": red_a, "shield_reduction": red_s}


#: Shield type (``weapon.type`` of the item) to the proficiency feat. [E] feats "Shield Proficiency (General)" (bucklers, small and large
#: shields) and "Tower Shield Proficiency" of the cache; orbs need none. 2026-11-07
SHIELD_PROFICIENCY = {"Buckler": "Shield Proficiency (General)", "Small Shield": "Shield Proficiency (General)",
                      "Large Shield": "Shield Proficiency (General)", "Tower Shield": "Tower Shield Proficiency"}


def worn_problems(build, worn: dict, D=None, owned=None, augments: dict | None = None) -> list:
    """Wear problems of the armour and shield of ``worn`` (``{slot: item name}``) for ``build``: ``[(code, subject, message)]`` with
    ``gear.arcane_failure`` (an arcane caster keeps spell failure after the reductions) and ``gear.shield_proficiency`` (shield worn without
    the feat). ``owned`` is the feats the build owns from any source (``gear_owned_feats``); None skips the proficiency rule. ``augments``:
    see :func:`arcane_failure`."""
    D = D if D is not None else cache.load()
    out = []
    if arcane_levels(build) >= MIN_ARCANE_LEVELS:
        info = arcane_failure(build, worn, D, augments)
        if info["total"] > 0:
            parts = [f"{n} {v}%" for n, v in ((info["armor_item"], info["armor"]), (info["shield_item"], info["shield"])) if n and v]
            out.append(("gear.arcane_failure", " | ".join(n for n in (info["armor_item"], info["shield_item"]) if n),
                        f"{arcane_levels(build)} arcane levels with {info['total']}% arcane spell failure ({', '.join(parts)}) "
                        f"and nothing in the build removes it"))
    s_item = worn.get("Weapon2")
    if s_item and owned is not None:
        it = D.items.get(s_item) or {}
        typ = (it.get("weapon") or {}).get("type")
        feat = SHIELD_PROFICIENCY.get(typ)
        if feat and feat in D.feats and not owned.get(feat):
            out.append(("gear.shield_proficiency", s_item, f"{s_item} ({typ}) needs {feat}"))
    return out


# --------------------------------------------------------------------------- gear legality (decision D15)

# [M] ddowiki Armor / Weapon proficiency: armor type -> proficiency feat. Level D: only warnings, 2026-11-06
_ARMOR_PROF = {"Light": "Light Armor Proficiency", "Medium": "Medium Armor Proficiency", "Heavy": "Heavy Armor Proficiency"}
_NON_EXACT_OK = {"exact", "norm", "choice"}


def _gear_text(build, gear) -> str:
    if gear is None:
        return build.gear_text or ""
    if isinstance(gear, str):
        return gear
    if hasattr(gear, "text"):
        return gear.text()
    raise ValueError("gear must be a gear text, a GearPlan or None. Fix: pass export.GearPlan, str or None.")


MAX_MINOR_ARTIFACTS = 1     # [M] ddowiki Minor Artifact + src#maint-equipement ("un Minor Artifact maximum"); KB 94 builds with gear: 58 wear one, 36 none, 0 two, 2026-11-06

# Filigree carriers. Mirrors of ``gearopt.base`` (legal must not import gearopt: import-graph ratchet); a test pins them equal.
SENTIENT_FILIGREES = 10     # [M] src#maint-mecaniques 558-564: a sentient weapon holds 10 filigrees, 2026-12-07
SENTIENT_MIN_LEVEL = 20     # [M] src#maint-equipement line 71: sentient weapons need character level 20+, 2026-12-07


def artifact_filigree_cap(ml: int) -> int:
    """Filigree slots of a Minor Artifact by its minimum level: 3 (ML29), 4 (ML30-32), 5 (ML33+) [M] src#maint-mecaniques 564."""
    return 5 if ml >= 33 else 4 if ml >= 30 else 3


def total_filigree_cap(level: int) -> int:
    """All worn filigrees (sentient weapon + artifact) by character level: 15 from 33, 14 at 30-32, 13 at 29, 11 at 20-28 [M] mecaniques.md 560."""
    return 15 if level >= 33 else 14 if level >= 30 else 13 if level >= 29 else 11 if level >= 20 else 0


def _owned_feats(build, level, D, acc) -> collections.Counter:
    """Feats the build owns for gear purposes: granted (race, class, past lives, automatic, enhancement grants) + chosen."""
    try:
        owned = granted_feats(build, level, D, acc)
        for b_ in build.feats or []:
            if b_.get("name"):
                owned[b_["name"]] += 1
    except Exception:  # noqa: BLE001 - best effort: any failure while counting granted feats leaves the gear check with none
        owned = collections.Counter()
    return owned


def gear_owned_feats(build, access=None, data=None) -> collections.Counter:
    """Feats the build owns from any source (granted + chosen), the set :func:`check_gear` judges item requirements against."""
    D = data if data is not None else cache.load()
    acc = access if access is not None else Access.from_build(build)
    return _owned_feats(build, int(build.level or 36), D, acc)


def gear_context(build, owned, data=None) -> "fx.Context":
    """An :class:`effects.Context` for judging item requirements: the build's race and the feats it owns from any source."""
    D = data if data is not None else cache.load()
    return fx.Context(total_level=int(build.level or 36), race=build.race or "", feats=dict(owned), feats_trained=dict(owned),
                      alignment=build.alignment or "", data=D)


def _gear_req_text(r: dict) -> str:
    t, items = r.get("type"), "/".join(str(i) for i in (r.get("item") or []))
    return {"Race": f"race {items}", "RaceConstruct": "a construct race (Warforged, Bladeforged)", "NotConstruct": "a non-construct race",
            "Feat": f"feat {items}", "FeatAnySource": f"feat {items} (from any source)"}.get(t) or _req_text(r)


def _gear_describe(unmet: list) -> str:
    parts = []
    for kind, r in unmet:
        if kind == "all":
            parts.append(_gear_req_text(r))
        elif kind == "one_of":
            parts.append("one of (" + " | ".join(_gear_req_text(x) for x in r) + ")")
        else:
            parts.append("not (" + " | ".join(_gear_req_text(x) for x in r) + ")")
    return "; ".join(parts)


def _item_unmet(item: dict, ctx) -> list:
    """Unmet parts of ``item['requirements']`` (``[(kind, req)]`` as :meth:`_Model.unmet`); empty when the item has none."""
    reqs = (item or {}).get("requirements")
    if not reqs:
        return []
    out = []
    for r in reqs.get("all") or ():
        if not fx.requirement_met(r, ctx):
            out.append(("all", r))
    for g in reqs.get("one_of") or ():
        if g and not any(fx.requirement_met(r, ctx) for r in g):
            out.append(("one_of", list(g)))
    for g in reqs.get("none_of") or ():
        hit = [r for r in g if fx.requirement_met(r, ctx)]
        if hit:
            out.append(("none_of", hit))
    return out


def item_needs_feats(item: dict) -> bool:
    """True when the cache item's requirements name a feat (``Feat`` / ``FeatAnySource``): only then is the build's feat list read."""
    reqs = (item or {}).get("requirements") or {}
    blocks = list(reqs.get("all") or ()) + [r for g in reqs.get("one_of") or () for r in g] + [r for g in reqs.get("none_of") or () for r in g]
    return any(r.get("type") in ("Feat", "FeatAnySource", "FeatTrained") for r in blocks)


def item_blockers(build, item_name: str, owned=None, access=None, data=None) -> list[str]:
    """Why ``build`` (its race and feats) cannot use the cache item ``item_name``: ``[]`` when nothing blocks it. Used by the gear
    operators to avoid proposing an item that :func:`check_gear` would refuse."""
    D = data if data is not None else cache.load()
    item = D.items.get(item_name) or {}
    if not item.get("requirements"):
        return []
    if owned is None:
        if item_needs_feats(item):
            acc = access if access is not None else Access.from_build(build)
            owned = _owned_feats(build, int(build.level or 36), D, acc)
        else:
            owned = {}                      # race / construct requirements need no feat list
    unmet = _item_unmet(item, gear_context(build, owned, D))
    return [_gear_describe([u]) for u in unmet]


def _auto_acquire_hint(D, feat: str) -> str:
    """Where a proficiency feat comes free (cache ``auto_acquire``), e.g. the Dwarven Axe for Dwarves with a martial class."""
    block = ((D.feats.get(feat) or {}).get("auto_acquire") or {})
    groups = list(block.get("one_of") or ())
    if not groups:
        return ""
    parts = []
    for g in groups:
        parts.append("/".join(str((r.get("item") or [""])[0]) for r in g))
    return f" (granted automatically by: {' and '.join(parts)})"


def _gear_resolution_issues(rep: _Report, res, cov: dict, acc: Access) -> None:
    """``gear.unresolved`` (lines the resolver could not place, matches made only by fuzzy / guess / ambiguity) and ``gear.slot``."""
    for u in cov.get("unresolved", []) or []:
        rep.add("gear.unresolved", "gear", u, f"gear line not resolved: {u}", detail={"line": u})
    for r in cov.get("review", []) or []:
        if r.get("set") != res.gear_set:
            continue
        if r.get("method") in ("fuzzy", "guess", "ambiguous"):
            rep.add("gear.unresolved", "gear", r.get("text"), f"{r.get('kind')} {r.get('text')!r} matched {r.get('resolved_to')!r} "
                    f"only by {r.get('method')} (confidence {r.get('confidence')})", detail=r,
                    severity=None if acc.mode == "strict" else "warning")
    for w in res.warnings or []:
        if str(w).startswith("item ignored, no free slot"):
            rep.add("gear.slot", "gear", w, str(w), fix="replace_slot")


def _gear_levels(rep: _Report, res, level: int) -> None:
    """``gear.level``: an item whose minimum level is above the build's level."""
    for slot, ent in (res.slots or {}).items():
        item = ent.get("data") or {}
        ml = int(item.get("min_level") or 0)
        if ml > level:
            rep.add("gear.level", "gear", ent.get("item"), f"{ent.get('item')} needs level {ml}, build is level {level}",
                    detail={"slot": slot, "min_level": ml}, fix="replace_slot")


def _gear_hands_and_augments(rep: _Report, res, main, off, shield) -> None:
    """``gear.twohander`` (two-hander with an off-hand or shield) and ``gear.augment`` (augment that fits no slot)."""
    if main and "Two Handed" in (main.get("groups") or ()) and (off or shield):
        rep.add("gear.twohander", "gear", main.get("name"), f"two-handed {main.get('name')} together with off-hand "
                f"{(off or shield).get('name')}", fix="replace_slot")
    for d in res.details or []:
        for text_, name, method, slot_t in d.get("augments", []):
            if method and slot_t is None:
                rep.add("gear.augment", "gear", f"{d.get('item')}/{text_}", f"augment {text_!r} fits no slot of {d.get('item')}",
                        detail={"item": d.get("item")}, fix="replace_slot")


def _gear_augment_levels(rep: _Report, res, level: int, D) -> None:
    """``gear.augment_level`` (warning): an augment whose minimum level is above the build's level, the rule gearopt and the set builder
    already apply when they pick augments."""
    for d in res.details or []:
        for text_, name, _method, _slot in d.get("augments", []):
            adef = D.augments.get(name) if name else None
            ml = int((adef or {}).get("min_level") or 0)
            if ml > level:
                rep.add("gear.augment_level", "gear", f"{d.get('item')}/{name}",
                        f"Augment {name} needs level {ml}, build is level {level}. Fix: replace it with a lower tier.",
                        detail={"item": d.get("item"), "min_level": ml}, fix="replace_slot", severity="warning")


def _gear_restricted_slots(rep: _Report, res) -> None:
    """``gear.restricted_slot``: an item whose ``restricted_slots`` (Builder ``RestrictedSlots``) names a slot where another item is worn.
    [E] DDO Builder V2 commit 27b87a15, ``Build::SetGear`` (Build.cpp): setting an item clears the items worn in its restricted slots ("Item revoked as
    slot restricted"), and ``EquippedGear::IsSlotRestricted`` (EquippedGear.cpp, drawn as cannot-equip in InventoryDialog.cpp) refuses the slot, so the
    Builder cannot hold both items."""
    slots = res.slots or {}
    for slot, ent in slots.items():
        for blocked in (ent.get("data") or {}).get("restricted_slots") or ():
            other = slots.get(blocked)
            if blocked != slot and other:
                rep.add("gear.restricted_slot", "gear", ent.get("item"), f"{ent.get('item')} blocks the {blocked} slot, which holds {other.get('item')}",
                        detail={"slot": slot, "blocked": blocked, "other": other.get("item")}, fix="replace_slot")


def _gear_requirements(rep: _Report, res, gctx) -> None:
    """``gear.requirement``: item requirements (E) Race, RaceConstruct, NotConstruct, FeatAnySource of the cache item, judged on the
    build's race and feats."""
    for slot, ent in (res.slots or {}).items():
        item = ent.get("data") or {}
        unmet = _item_unmet(item, gctx)
        if unmet:
            rep.add("gear.requirement", "gear", ent.get("item"),
                    f"{ent.get('item')} in {slot} cannot be used by this build: needs {_gear_describe(unmet)}",
                    detail={"slot": slot, "unmet": [_req_text(r) if k == "all" else [_req_text(x) for x in r] for k, r in unmet]},
                    fix="replace_slot")


def _gear_minor_artifacts(rep: _Report, res) -> None:
    """``gear.minor_artifact``: more than :data:`MAX_MINOR_ARTIFACTS` Minor Artifacts equipped (M)."""
    arts = [(slot, ent.get("item")) for slot, ent in (res.slots or {}).items() if (ent.get("data") or {}).get("minor_artifact")]
    if len(arts) > MAX_MINOR_ARTIFACTS:
        names = " | ".join(f"{n} ({sl})" for sl, n in arts)
        rep.add("gear.minor_artifact", "gear", " | ".join(n for _sl, n in arts),
                f"{len(arts)} Minor Artifacts equipped, at most {MAX_MINOR_ARTIFACTS}: {names}",
                detail={"items": [n for _sl, n in arts], "slots": [sl for sl, _n in arts]}, fix="replace_slot")


def _gear_filigree_carriers(rep: _Report, entries: list, res, level: int) -> None:
    """Filigree carriers (M, opt-in): ``gear.filigree_artifact`` and ``gear.filigree_sentient`` (errors: no carrier at all), plus
    ``gear.filigree_sentient_count`` / ``gear.filigree_artifact_count`` / ``gear.filigree_total`` (warnings: over the allowance).
    Lines are counted in the gear set the resolver kept, resolved or not."""
    mine = [e for e in entries if e.get("slot_header") == res.gear_set]
    n_sent = sum(len(e.get("filigrees") or ()) for e in mine)
    n_art = sum(len(e.get("artifact_filigrees") or ()) for e in mine)
    if not (n_sent or n_art):
        return
    for kind, key in (("Filigree", "filigrees"), ("ArtifactFiligree", "artifact_filigrees")):
        names = collections.Counter(str(f).strip().lower() for e in mine for f in (e.get(key) or ()))
        for nm, c in sorted(names.items()):
            if c > 1:    # [M] a filigree goes once per carrier (sentient weapon, artifact); the weapon + artifact pair stays legal, 2026-12-16
                rep.add("gear.filigree_duplicate", "gear", kind, f"{kind} {nm!r} is listed {c} times on one carrier. "
                        f"Fix: remove {c - 1} {kind} line(s).", detail={"name": nm, "count": c, "carrier": kind}, fix="remove_filigrees")
    arts = [(slot, ent) for slot, ent in (res.slots or {}).items() if (ent.get("data") or {}).get("minor_artifact")]
    if n_art and not arts:
        rep.add("gear.filigree_artifact", "gear", "ArtifactFiligree",
                f"{n_art} <ArtifactFiligree> line(s) but no Minor Artifact is worn: they have no carrier. "
                "Fix: wear a Minor Artifact or remove the <ArtifactFiligree> lines.",
                detail={"count": n_art}, fix="remove_filigrees")
    w1 = (res.slots or {}).get("Weapon1")
    w1_item = (w1 or {}).get("data") or {}
    sentient_ok = bool(w1 and w1_item.get("accepts_sentience") and level >= SENTIENT_MIN_LEVEL)
    if n_sent and not sentient_ok:
        why = ("no Weapon1 is worn" if not w1 else f"{w1.get('item')} does not accept a sentient jewel" if not w1_item.get("accepts_sentience")
               else f"the build is level {level}, sentient weapons need level {SENTIENT_MIN_LEVEL}")
        rep.add("gear.filigree_sentient", "gear", "Filigree",
                f"{n_sent} <Filigree> line(s) but {why}: they have no carrier. "
                "Fix: wear a sentient-capable Weapon1 at level 20+ or remove the <Filigree> lines.",
                detail={"count": n_sent, "weapon1": (w1 or {}).get("item")}, fix="remove_filigrees")
    if n_sent > SENTIENT_FILIGREES:
        rep.add("gear.filigree_sentient_count", "gear", "Filigree",
                f"{n_sent} sentient filigrees, a sentient weapon holds {SENTIENT_FILIGREES}. Fix: remove {n_sent - SENTIENT_FILIGREES} <Filigree> line(s).",
                detail={"count": n_sent, "cap": SENTIENT_FILIGREES}, fix="remove_filigrees", severity="warning")
    if n_art and arts:
        ml = max(int((ent.get("data") or {}).get("min_level") or 0) for _s, ent in arts)
        cap = artifact_filigree_cap(ml)
        if n_art > cap:
            rep.add("gear.filigree_artifact_count", "gear", "ArtifactFiligree",
                    f"{n_art} artifact filigrees, a Minor Artifact of level {ml} holds {cap}. Fix: remove {n_art - cap} <ArtifactFiligree> line(s).",
                    detail={"count": n_art, "cap": cap, "min_level": ml}, fix="remove_filigrees", severity="warning")
    if level >= SENTIENT_MIN_LEVEL and n_sent + n_art > total_filigree_cap(level):
        cap = total_filigree_cap(level)
        rep.add("gear.filigree_total", "gear", "Filigree",
                f"{n_sent + n_art} filigrees worn, level {level} allows {cap}. Fix: remove {n_sent + n_art - cap} filigree line(s).",
                detail={"count": n_sent + n_art, "cap": cap}, fix="remove_filigrees", severity="warning")


def _gear_proficiencies(rep: _Report, build, res, main, off, D, owned, acc: Access, gearmod) -> None:
    """``gear.proficiency`` (armor and weapons, warnings, level D) plus the round 3 worn-gear problems (arcane spell failure, shield
    proficiency)."""
    armor = res.armor
    if armor and (armor.get("armor") or {}).get("type") in _ARMOR_PROF:
        feat = _ARMOR_PROF[armor["armor"]["type"]]
        if feat in D.feats and not owned.get(feat):
            rep.add("gear.proficiency", "gear", feat, f"{armor.get('name')} needs {feat}", severity="warning")
    worn = {slot: ent.get("item") for slot, ent in (res.slots or {}).items()}
    asf_aug = worn_augment_effects(res, D, int(build.level or 36), gearmod)
    for code, subj, msg in worn_problems(build, worn, D, owned, asf_aug):  # round 3: arcane spell failure, shield proficiency
        rep.add(code, "gear", subj, msg, severity="error" if acc.mode == "strict" else "warning", fix="replace_slot",
                detail={"items": [worn.get("Armor"), worn.get("Weapon2")]})
    granted = effect_weapon_feats(owned, D)                              # engine loop 114: AddGroupWeapon "Proficiency" effects
    for w in (main, off):
        if not w:
            continue
        wtype, groups = w.get("type"), w.get("groups") or ()
        kind = "Martial" if "Martial" in groups else "Exotic" if "Exotic" in groups else "Simple" if "Simple" in groups else None
        feat = f"{kind} Weapon Proficiency: {wtype}" if kind else feat_in_table(wtype, D) if wtype else None   # Throwing Hammer: no weapon group lists it
        if feat and feat in D.feats and not owned.get(feat) and feat not in granted:
            hint = _auto_acquire_hint(D, feat)
            rep.add("gear.proficiency", "gear", feat, f"{w.get('name')} needs {feat}{hint}", severity="warning")


def check_gear(build, gear=None, access=None, data=None, *, filigrees: bool = False) -> dict:
    """Gear legality: item resolved, fits a slot, level, two-hander versus off-hand, augment colour (exact slot matching), item
    requirements (race, construct, feat from any source), at most one Minor Artifact, proficiencies.

    ``filigrees=True`` (opt-in, default output unchanged) adds the filigree carrier and capacity rules: a Minor Artifact for
    ``<ArtifactFiligree>``, a sentient-capable Weapon1 at level 20+ for ``<Filigree>``, and the allowances by level, plus ``gear.filigree_duplicate`` (same filigree twice on one carrier).

    Same result shape as :func:`check` (scope ``gear``). Strict mode makes unresolved and fuzzy matches errors; in the other
    modes they are warnings. Proficiency feats are warnings (level D).
    """
    from .. import gear as gearmod
    D = data if data is not None else cache.load()
    acc = access if access is not None else Access.from_build(build)
    rep = _Report(acc.mode)
    text = _gear_text(build, gear)
    entries = gearmod.parse(text)
    level = int(build.level or 36)
    if not entries:
        rep.add("gear.unresolved", "gear", "gear", "no gear lines", severity="warning")
        return {"ok": True, "errors": [], "warnings": rep.warnings(), "violations": rep.items, "budgets": {}, "mode": acc.mode}
    res = gearmod.resolve_shared(text, entries, level, D)         # engine loop 51: the sheet's gear cache resolves the same text next
    cov = res.coverage or {}
    _gear_resolution_issues(rep, res, cov, acc)
    _gear_levels(rep, res, level)
    _gear_augment_levels(rep, res, level, D)
    main, off, shield = res.weapon_main, res.weapon_off, res.shield
    _gear_hands_and_augments(rep, res, main, off, shield)
    _gear_restricted_slots(rep, res)
    owned = _owned_feats(build, level, D, acc)
    gctx = gear_context(build, owned, D)
    _gear_requirements(rep, res, gctx)
    _gear_minor_artifacts(rep, res)
    if filigrees:
        _gear_filigree_carriers(rep, entries, res, level)
    _gear_proficiencies(rep, build, res, main, off, D, owned, acc, gearmod)
    ok = not any(v["severity"] == "error" for v in rep.items)
    return {"ok": ok, "errors": rep.errors(), "warnings": rep.warnings(), "violations": rep.items, "mode": acc.mode,
            "budgets": {"slots": sorted((res.slots or {}).keys()), "coverage": {k: cov.get(k) for k in ("lines", "resolved", "ratio")}}}
