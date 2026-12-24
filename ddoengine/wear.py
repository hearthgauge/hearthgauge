"""Class and race wear rules: what a build may wear (design src#maint-gearopt-design section 1; notes in src#maint-notes-wear).

Pure Python, stdlib only. ``rules_for(build)`` derives a frozen :class:`WearRules` once per build; ``allowed(item, slot, rules)`` judges one
cache item for one slot. Every rule is grounded in the DDO Builder data (class XML, Stances.xml, enhancement trees) or the item cache;
the rules a source does not settle are flagged in ``WearRules.notes``.
"""
from __future__ import annotations

import collections
from dataclasses import dataclass, field

from ddoengine import cache, legal

ARMOR_KINDS = ("Cloth", "Light", "Medium", "Heavy", "Docent")
SHIELD_KINDS = ("Buckler", "Small Shield", "Large Shield", "Tower Shield")
RUNE_ARM_TYPES = frozenset({"Rune Arm", "RuneArm"})
DRUID_CLASSES = frozenset({"Druid", "Blight Caster"})          # [E] both classes grant the feat "Druidic Oath" (Druid/Blightcaster .class.xml)
FORCE_OF_NATURE = "NPForceOfNature"                            # [E] Druid_NaturesProtector.tree.xml, tier 5
CENTERED_FALLBACK = frozenset({"Empty", "Kama", "Shuriken", "Handwraps", "Quarterstaff", "Unarmed"})   # [E] WeaponGroupings.xml group Centered
SACRED_FIST_CENTERED_WEAPONS = frozenset({"Handwraps", "Quarterstaff"})     # [D] design 1: Sacred Fist centered only with these
MONK_CENTERED_SHARE = 0.5                                      # [D] a Monk build whose weapon is unknown counts as Centered from this share of Monk levels

#: Item ``material`` values that count as metal. Classification of every value found in the cache (8887 items) in src#maint-notes-wear.
#: Ambiguous ones are classified metal on purpose: refusing a doubtful item only loses an option, wearing it breaks the Druidic Oath.
METAL_MATERIALS = frozenset({
    "Steel", "Adamantine", "Mithral", "Dwarven Iron", "Flametouched Iron", "Cold Iron", "Spiritforged Iron", "Planeforged Steel",
    "Magesteel", "Copper", "Byeshk", "Blueshine", "Rust", "Feysteel (page does not exist)", "Dragontouched",
    "Gold", "Silver", "Platinum",
})


@dataclass(frozen=True)
class WearRules:
    armor_kinds: frozenset = frozenset({"Cloth", "Docent"})
    shield_kinds: frozenset = frozenset()
    orb_ok: bool = True
    rune_arm_ok: bool = True
    no_metal_armor: bool = False
    no_metal_shield: bool = False
    centered: bool = False
    arcane_levels: int = 0
    max_asf: int = 100
    notes: tuple = ()
    # Addition to the frozen interface (defaulted, so the design signature still holds): arcane spell failure reductions of the build
    # (Armored Arcana ...) as ((armour type or "Shield", percent), ...), negative numbers, same reading as legal.arcane_failure.
    asf_reduction: tuple = field(default=())
    centered_weapons: frozenset = CENTERED_FALLBACK
    # Weapon proficiency feats owned from any source (legal.gear_owned_feats plus the build's feats); None = not checked (hand-made rules).
    weapon_feats: frozenset | None = None
    # Raw arcane spell failure of a Docent from the build's construct body feat (legal.gear_check.body_feat_asf), [E] Feats.xml.
    docent_asf: int = 0


def _main_weapon_type(build, D):
    """Type of the build's main weapon: the Weapon1 of its gear text, else the weapon type gearopt itself uses
    (``gearsets.make_ctx(build).spec["main"]``, derived from the build's feats and enhancements); None when neither resolves."""
    text = getattr(build, "gear_text", None)
    if text:
        try:
            from ddoengine import gear
            res = gear.resolve(gear.parse(text), int(build.level or 36), D)
            w = ((res.slots or {}).get("Weapon1") or {}).get("data") or {}
            main = (w.get("weapon") or {}).get("type")
            if main:
                return main
        except Exception:  # noqa: BLE001 - best effort: gear text that cannot be resolved means "main weapon unknown"
            pass
    try:
        from ddoengine import gearsets
        return (gearsets.make_ctx(build, data=D).spec or {}).get("main")
    except Exception:  # noqa: BLE001 - best effort: any failure means "main weapon unknown"
        return None


def _owned_feats(build, D) -> collections.Counter:
    try:
        owned = legal.gear_owned_feats(build, data=D)
    except Exception:  # noqa: BLE001 - best effort: no legality data means no owned feats from gear
        owned = collections.Counter()
    for f in build.feats or []:
        if f.get("name"):
            owned[f["name"]] = max(owned[f["name"]], 1)
    return owned


def _druidic_oath(build, notes: list) -> tuple[bool, bool, bool]:
    """Druidic Oath restrictions: ``(no_metal_armor, no_metal_shield, rune_ok)``; appends its notes."""
    no_metal_armor = no_metal_shield = True
    rune_ok = False
    notes.append("Druidic Oath (Druid / Blight Caster): no metal armour, no metal shield or orb, no rune arm; an item whose material is unknown "
                 "(no material in the data, scraping leftovers, every Cannith Crafted skeleton) is refused like a metal one, except cloth "
                 "armour [Druid.class.xml feat Druidic Oath; ddocompendium Druid: metal orbs and rune arms]")
    if any(e.get("internal") == FORCE_OF_NATURE for e in build.enhancements or []):
        no_metal_shield = False
        notes.append("Nature's Protector tier 5 Force of Nature owned: metal shields and orbs allowed, metal armour still refused. "
                     "NON VERIFIE: the enhancement text says 'armor or shields', forum posters say shields only, armour kept refused to stay safe")
    return no_metal_armor, no_metal_shield, rune_ok


def _centered(build, D, levels: dict, main, centered_weapons: frozenset, notes: list) -> bool:
    """Whether the Monk / Sacred Fist Centered stance applies; appends its note."""
    monk, sf = levels.get("Monk", 0), levels.get("Sacred Fist", 0)
    if main is None and (monk or sf):
        main = _main_weapon_type(build, D)
    centered = False
    if monk:
        total = sum(levels.values()) or 1
        if main is None:                                          # weapon unknown: only a build that is mostly Monk is taken as Centered
            centered = monk / total >= MONK_CENTERED_SHARE
            why = (f"main weapon unknown, Monk share {monk}/{total} " + (">=" if centered else "<") + f" {MONK_CENTERED_SHARE:g}")
        else:
            centered = main in centered_weapons
            why = f"main weapon {main!r} " + ("is" if centered else "is not") + " a Centered weapon"
        notes.append("Centered (Monk): " + ("applied (" + why + "): armour Cloth or Docent only, no shield, no orb, no rune arm, weapons in the "
                     f"Centered group {sorted(centered_weapons)}" if centered else f"not applied ({why})")
                     + " [Stances.xml Centered, Monk.class.xml description]")
    elif sf:
        centered = main in SACRED_FIST_CENTERED_WEAPONS
        notes.append("Centered (Sacred Fist): " + ("applied, main weapon " + repr(main) if centered else
                     f"not applied, main weapon {main!r} is not handwraps or a quarterstaff") + " [inference from the shared Centered stance, NOT VERIFIED]")
    return centered


def _asf_reductions(build, D) -> tuple:
    """Arcane spell failure reductions as ((armour type or "Shield", percent), ...); ``()`` when they cannot be computed."""
    try:
        pairs = []
        for typ, stance in legal._ARMOR_STANCES.items():
            pairs.append((typ, int(legal._held_totals(build, D, {"ArcaneSpellFailure"}, stance).get("ArcaneSpellFailure", 0))))
        pairs.append(("Docent", int(legal._held_totals(build, D, {"ArcaneSpellFailure"}, None).get("ArcaneSpellFailure", 0))))
        pairs.append(("Shield", int(legal._held_totals(build, D, {"ArcaneSpellFailureShields"}).get("ArcaneSpellFailureShields", 0))))
        return tuple(pairs)
    except Exception:  # noqa: BLE001 - best effort: any failure of the legality helpers means "no known reduction"
        return ()


def rules_for(build, data=None, *, main=None, arcane_levels=None) -> WearRules:
    """Wear rules of a build. ``main``: the type of the build's main weapon when the caller already knows it (gearopt passes the
    ``gearsets`` spec), so that a Monk dip is not mistaken for a Centered build. ``arcane_levels``: the arcane class levels that decide the
    arcane spell failure rule, when they are not those of ``build`` itself (gearsets judges a leveling snapshot of a build by the arcane levels
    of the FINAL build: a level 5 sorcerer of a 20 level sorcerer plan wears robes, not the plate its 5 levels would allow)."""
    D = data if data is not None else cache.load()
    levels = {c: int(n) for c, n in (build.class_levels or {}).items()}
    owned = _owned_feats(build, D)
    notes = []

    armor = {"Cloth", "Docent"}                                   # Docent: item requirements restrict it to constructs
    for kind, feat in legal._ARMOR_PROF.items():
        if owned.get(feat):
            armor.add(kind)
    notes.append("armour kinds " + "/".join(k for k in ARMOR_KINDS if k in armor) +
                 " from owned proficiency feats (class auto_feats and chosen feats, legal.gear_owned_feats); Cloth always; Docent left to item requirements")
    shields = {k for k, feat in legal.SHIELD_PROFICIENCY.items() if owned.get(feat)}
    notes.append("shield kinds " + (", ".join(k for k in SHIELD_KINDS if k in shields) or "none") +
                 " from Shield Proficiency (General) and Tower Shield Proficiency (legal.SHIELD_PROFICIENCY)")

    orb_ok = rune_ok = True
    no_metal_armor = no_metal_shield = False
    if any(levels.get(c) for c in DRUID_CLASSES) or owned.get("Druidic Oath"):
        no_metal_armor, no_metal_shield, rune_ok = _druidic_oath(build, notes)

    centered_weapons = frozenset((getattr(D, "weapon_groups", None) or {}).get("Centered") or CENTERED_FALLBACK)
    centered = _centered(build, D, levels, main, centered_weapons, notes)
    if centered:
        armor &= {"Cloth", "Docent"}
        shields = set()
        orb_ok = rune_ok = False

    arc = legal.arcane_levels(build) if arcane_levels is None else max(int(arcane_levels), legal.arcane_levels(build))
    max_asf = 0 if arc >= legal.MIN_ARCANE_LEVELS else 100
    red = ()
    if max_asf == 0:
        red = _asf_reductions(build, D)
        notes.append(f"arcane caster ({arc} arcane levels >= {legal.MIN_ARCANE_LEVELS}): arcane spell failure after the build's reductions must be 0 "
                     "[legal.arcane_failure, design 1]")
    wfeats = frozenset(f for f, n in owned.items() if n and "Weapon Proficiency:" in f) | legal.gear_check.effect_weapon_feats(owned, D)
    notes.append(f"weapon proficiency: Weapon1 and Weapon2 weapons need Simple / Martial / Exotic Weapon Proficiency: <type> from any source "
                 f"({len(wfeats)} owned; legal.check_gear rule gear.proficiency, legal.gear_owned_feats)")
    return WearRules(frozenset(armor), frozenset(shields), orb_ok, rune_ok, no_metal_armor, no_metal_shield, centered, arc, max_asf,
                     tuple(notes), red, centered_weapons, wfeats,
                     legal.gear_check.body_feat_asf(build, D, owned) if max_asf == 0 else 0)


#: Values of ``material`` that name no material (wiki scraping leftovers, or no value at all): the item cannot be classified.
UNCLASSIFIED_MATERIALS = frozenset({"", "Unknown Material", "Category:No Material items", "Special:Categories", "Enhancement bonus",
                                    "Sentient Weapon"})


def _is_metal(item: dict) -> bool:
    return (item.get("material") or "") in METAL_MATERIALS


def _unclassified(item: dict) -> bool:
    """True when the material of ``item`` cannot be established (so a no-metal build refuses it): no material or a scraping leftover, and
    every Cannith Crafted skeleton (its material is chosen at the forge, the cache has none)."""
    return (item.get("material") or "") in UNCLASSIFIED_MATERIALS or str(item.get("name") or "").startswith("Cannith Crafted ")


def _metal_or_doubtful(item: dict) -> str:
    """Empty when ``item`` is surely not metal, else the reason."""
    if _is_metal(item):
        return f"metal ({item.get('material')})"
    if _unclassified(item):
        return f"material unknown ({item.get('material') or 'none in the data'}), refused rather than risk metal"
    return ""


def typical_asf(kind: str, shield: bool = False) -> int:
    """Typical arcane spell failure of an armour kind or shield type for an item with no value (``legal.gear_check.typical_asf``, shared
    with ``legal.check_gear``): the largest value the cache records for that kind. Cloth, Docent and orbs have none."""
    return legal.gear_check.typical_asf(kind, shield)


def _asf(item_armor: dict, kind: str, rules: WearRules, wtype: str | None = None) -> int:
    """Arcane spell failure of a worn armour (``kind`` an armour type) or shield (``kind == "Shield"``, ``wtype`` its type) after the build's
    reductions. A MISSING value is not 0: for any armour other than Cloth / Docent and any shield other than an orb it is the typical value of
    the same kind (``typical_asf``), so a crafted skeleton is refused for an arcane build unless the reductions cover it."""
    raw = item_armor.get("arcane_spell_failure")
    if raw is None:
        raw = typical_asf(wtype, True) if kind == "Shield" and wtype else typical_asf(kind) if kind not in ("Shield", "Cloth", "Docent") else 0
    if kind == "Docent":
        raw = int(raw) + rules.docent_asf
    return max(0, int(raw) + dict(rules.asf_reduction).get(kind, 0))


def _feat_in_table(wtype: str, D=None) -> str | None:
    """Proficiency feat of a type that no weapon group lists (Throwing Hammer), shared with ``legal.check_gear``."""
    return legal.gear_check.feat_in_table(wtype, D)


def weapon_feat(item: dict) -> str | None:
    """Proficiency feat a weapon needs (``Martial Weapon Proficiency: Longsword``), None for shields, orbs and unclassified weapons."""
    w = item.get("weapon") or {}
    wtype, groups = w.get("type"), w.get("groups") or ()
    if not wtype or wtype in SHIELD_KINDS or wtype == "Orb" or wtype in RUNE_ARM_TYPES:
        return None
    kind = "Martial" if "Martial" in groups else "Exotic" if "Exotic" in groups else "Simple" if "Simple" in groups else None
    return f"{kind} Weapon Proficiency: {wtype}" if kind else _feat_in_table(wtype)


def type_feat(wtype: str, D=None) -> str | None:
    """Proficiency feat of a weapon TYPE (from the weapon groups of the cache), None when the type needs none."""
    D = D if D is not None else cache.load()
    for kind in ("Martial", "Exotic", "Simple"):
        if wtype in ((getattr(D, "weapon_groups", None) or {}).get(kind) or ()):
            return f"{kind} Weapon Proficiency: {wtype}"
    return _feat_in_table(wtype, D)


_FEAT_NAMES: set = set()


def proficient(item: dict, rules: WearRules) -> bool:
    """True when ``rules`` (the owned proficiency feats) cover the weapon ``item``; unchecked when the rules carry no feat list or the
    feat does not exist in the cache (legal.check_gear only judges feats of the cache)."""
    if rules.weapon_feats is None:
        return True
    feat = weapon_feat(item)
    if not feat:
        return True
    if not _FEAT_NAMES:
        _FEAT_NAMES.update(cache.load().feats)
    return feat not in _FEAT_NAMES or feat in rules.weapon_feats


def _allowed_armor(item: dict, name: str, arm: dict, rules: WearRules) -> tuple[bool, str]:
    kind = arm.get("type")
    if kind and kind not in rules.armor_kinds:
        return False, f"{name}: {kind} armour needs a proficiency this build lacks" + (" (centered)" if rules.centered else "")
    if rules.no_metal_armor and kind != "Cloth":                # a robe or outfit is cloth by its armour type
        why = _metal_or_doubtful(item)
        if why:
            return False, f"{name}: armour {why} breaks the Druidic Oath"
    if rules.max_asf < 100 and kind and _asf(arm, kind, rules) > rules.max_asf:
        return False, f"{name}: {_asf(arm, kind, rules)}% arcane spell failure for an arcane caster" + \
            _asf_note(arm, kind, rules)
    return True, ""


def _asf_note(arm: dict, kind: str, rules: WearRules) -> str:
    """Message suffix naming where a missing arcane-spell-failure figure comes from."""
    if arm.get("arcane_spell_failure") is not None:
        return ""
    if kind == "Docent" and rules.docent_asf:
        return " (from the construct body feat: the item has no value in the data)"
    return " (typical value of the kind: the item has no value in the data)"


def _allowed_shield(item: dict, name: str, arm: dict, wtype: str, rules: WearRules) -> tuple[bool, str]:
    if rules.centered:
        return False, f"{name}: a shield breaks Centered"
    if wtype not in rules.shield_kinds:
        return False, f"{name}: {wtype} needs a shield proficiency this build lacks"
    if rules.no_metal_shield and _metal_or_doubtful(item):
        return False, f"{name}: shield {_metal_or_doubtful(item)} breaks the Druidic Oath"
    if rules.max_asf < 100 and _asf(arm, "Shield", rules, wtype) > rules.max_asf:
        return False, f"{name}: {_asf(arm, 'Shield', rules, wtype)}% arcane spell failure for an arcane caster" + \
            ("" if arm.get("arcane_spell_failure") is not None else " (typical value of the kind: the item has no value in the data)")
    return True, ""


def _allowed_offhand(item: dict, name: str, arm: dict, wtype, rules: WearRules) -> tuple[bool, str]:
    """Weapon2 checks by what the item is: a shield, an orb or a rune arm."""
    if wtype in SHIELD_KINDS:
        return _allowed_shield(item, name, arm, wtype, rules)
    if wtype == "Orb":
        if rules.centered or not rules.orb_ok:
            return False, f"{name}: an orb breaks Centered"
        if rules.no_metal_shield and _metal_or_doubtful(item):
            return False, f"{name}: orb {_metal_or_doubtful(item)} breaks the Druidic Oath"
    elif wtype in RUNE_ARM_TYPES:
        if not rules.rune_arm_ok:
            return False, f"{name}: a rune arm breaks " + ("Centered" if rules.centered else "the Druidic Oath")
    return True, ""


def allowed(item: dict, slot: str, rules: WearRules) -> tuple[bool, str]:
    """``(True, "")`` when ``rules`` let the build wear ``item`` in ``slot``, else ``(False, reason)``."""
    name = item.get("name") or "item"
    arm = item.get("armor") or {}
    wtype = (item.get("weapon") or {}).get("type")
    if slot == "Armor":
        return _allowed_armor(item, name, arm, rules)
    if slot in ("Weapon1", "Weapon2"):
        if rules.centered and wtype and wtype not in rules.centered_weapons and wtype not in SHIELD_KINDS + ("Orb",) + tuple(RUNE_ARM_TYPES) + ("Cosmetic Shield",):
            return False, f"{name}: {wtype} is not a Centered weapon"
        if not proficient(item, rules):
            return False, f"{name}: needs {weapon_feat(item)}, which this build does not own"
    if slot == "Weapon2":
        return _allowed_offhand(item, name, arm, wtype, rules)
    return True, ""
