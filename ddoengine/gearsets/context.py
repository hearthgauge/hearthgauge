"""Shared helpers and the proposal context: data loading, bands, slot index, item source info, ``derive_spec`` / ``complete_spec``,
``Ctx`` / ``make_ctx`` (what a proposal is about), ``Metrics`` and the pre-filter proxy. Depends on ``params``.
"""
from __future__ import annotations

import contextlib
import copy
import dataclasses
import re
from collections import defaultdict
from typing import Any

from .. import wear

from .params import (
    BANDS, BASELINE_PREFS, ELEMENT_TYPES, ENGINE_ROLES, IMPLEMENT_GROUPS, ORB_TYPES, P, REFERENCE_BUILDS, ROLES, SHIELD_RANK,
    SHIELD_TYPES, SPELL_EFFECT_TYPES, is_implement,
)


class _Budget(Exception):
    """Raised inside the search when the evaluation budget is spent (caught at the phase boundary)."""


# --------------------------------------------------------------------------- small helpers
def _data(data=None):
    from .. import gear
    return gear._load_data(data)


def _clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def score_map(ratio: float) -> float:
    """Ratio to the baseline -> 0..100: ``leveling_par.score_map``, the scoring path's own curve (1 -> 70, 0.5 -> 40, a soft cap above par that tends to 100:
    2 -> 89, 4 -> 96; audit LV-05), not a private hard clamp. Unclamped J is what the search maximises."""
    from .. import leveling_par
    return leveling_par.score_map(ratio)


def mid_level(band: tuple[int, int]) -> int:
    """``round((lo + hi) / 2)`` (design 4.1; the [20] band has lo = mid = hi = 20)."""
    return int(round((band[0] + band[1]) / 2))


def parse_band(band) -> tuple[int, int]:
    """An int (the band containing that level), ``"lo-hi"``, or a (lo, hi) pair of ``BANDS``."""
    if isinstance(band, (tuple, list)) and len(band) == 2:
        out = (int(band[0]), int(band[1]))
    elif isinstance(band, str) and "-" in band:
        a, b = band.split("-", 1)
        out = (int(a), int(b))
    else:
        lv = int(band)
        hit = [b for b in BANDS if b[0] <= lv <= b[1]]
        if not hit:
            raise ValueError(f"level {lv} is outside 1..36. Fix: pass a level between 1 and 36 or one of {BANDS}.")
        out = hit[0]
    if out not in BANDS:
        raise ValueError(f"band {out} is not a gear band. Fix: use one of {BANDS}.")
    return out


def _plain_from_any(D, wtype: str, plus: int) -> dict:
    """A synthetic plain weapon of ``wtype`` built from the lowest-level real item of that type when ``leveling_gear.plain_weapon`` finds
    none (types whose every item carries buffs, such as throwing daggers): its dice and [W], no property, enchantment ``plus``."""
    best = None
    for name in sorted(D.items):
        it = D.items[name]
        if (it.get("weapon") or {}).get("type") == wtype and "Weapon1" in (it.get("slots") or ()):
            key = (int(it.get("min_level") or 0), name)
            if best is None or key < best[0]:
                best = (key, it)
    if best is None:
        raise ValueError(f"no item of weapon type {wtype!r} in the data. Fix: check the reference build of the engine.")
    it = best[1]
    w = copy.deepcopy(it["weapon"])
    dice = dict(w.get("damage_dice") or {})
    if dice:
        dice["bonus"] = 0
        w["damage_dice"] = dice
    w["dr_bypass"] = (["Magic"] if plus > 0 else []) + [d for d in (w.get("dr_bypass") or []) if d != "Magic"]
    buffs = [{"name": "WeaponEnchantment", "value1": float(plus), "bonus_type": "Enhancement", "apply_to_weapon_only": True}] if plus > 0 else []
    return {"name": f"Leveling {wtype} +{plus}", "file": f"Leveling {wtype} +{plus}", "slots": list(it.get("slots") or ["Weapon1", "Weapon2"]),
            "min_level": 0, "effects": [], "buffs": buffs, "augment_slots": [], "set_bonuses": [], "weapon": w, "material": "Steel",
            "synthetic": True, "base_item": it.get("name")}


#: Name prefix of the synthetic caster implement of the baseline (``Leveling implement <type> L<level>``); not a DDO Builder item, like ``Leveling <type> +N``.
IMPLEMENT_PREFIX = "Leveling implement "


def _is_craft(name: str) -> bool:
    return name.startswith("Cannith Crafted ")


def wears_implement(items: dict, D=None) -> bool:
    """True when ``items`` (``{slot: row or Pick}``) hold a spellcasting implement in Weapon1 or Weapon2: an item with a ``SpellcastingImplement`` buff, the
    synthetic main-hand implement of the baseline (:data:`IMPLEMENT_PREFIX`), or a Cannith Orb carrying the Cannith Spell Casting Implement augment. [E, data]"""
    from .. import leveling_gear as lg
    D = _data(D)
    for sl in ("Weapon1", "Weapon2"):
        r = items.get(sl)
        if r is None:
            continue
        name = r["item"] if isinstance(r, dict) else r.item
        augs = r.get("augments") or () if isinstance(r, dict) else r.augs
        if str(name).startswith(IMPLEMENT_PREFIX) or lg.IMPLEMENT_AUGMENT in (augs or ()) or is_implement(D.items.get(name)):
            return True
    return False


# --------------------------------------------------------------------------- item index and wear rules
_INDEX_CACHE: dict = {}


def _slot_index(D) -> dict[str, list[str]]:
    """``{slot: [item names]}`` of the items that can fill a slot at all (sorted by name; cosmetics and ML > 36 excluded)."""
    hit = _INDEX_CACHE.get(id(D))
    if hit is not None and hit[0] is D:
        return hit[1]
    out: dict[str, list[str]] = defaultdict(list)
    for name in sorted(D.items):
        it = D.items[name]
        ml = int(it.get("min_level") or 0)
        if ml > 36 or it.get("user_sets_level") and not _is_craft(name):
            continue
        if not (it.get("buffs") or it.get("effects") or it.get("weapon") or it.get("armor")):
            continue
        for s in it.get("slots") or ():
            if s.startswith("Cosmetic"):
                continue
            for phys in (("Ring1", "Ring2") if s == "Ring" else (s,)):
                out[phys].append(name)
    _INDEX_CACHE.clear()
    _INDEX_CACHE[id(D)] = (D, out)
    return out


def _item_class(it: dict) -> str:
    """'shield', 'orb' or 'weapon' for a Weapon2-capable item, else 'other'."""
    w = (it.get("weapon") or {}).get("type") or ""
    if w in SHIELD_TYPES or (it.get("armor") or {}).get("shield_bonus"):
        return "shield"
    if w in ORB_TYPES:
        return "orb"
    return "weapon" if w else "other"


_SRC_RULES = (("raid", re.compile(r"\braid\b|\bwaterworks\b|\bdemon queen\b|\bvale of twilight\b", re.I)),
              ("craft", re.compile(r"\bcraft|\bessence\b|\bcannith\b|\bcollector\b|\bgreen steel\b", re.I)),
              ("exchange", re.compile(r"\bturn in\b|\bexchange\b|\btrade\b|\bnpc\b|\bpurchase from\b", re.I)),
              ("store", re.compile(r"\bstore\b|\bddo store\b|\bastral shards\b", re.I)),
              ("event", re.compile(r"\bevent\b|\bfestival\b|\bcarnival\b|\banniversary\b|\bdrop\b.*\bholiday\b", re.I)),
              ("reward", re.compile(r"\breward\b|\bfavor\b|\bchest\b", re.I)))


def _fallback_source(name: str, it: dict, D) -> dict:
    """Source class from the free-text ``drop_location`` (D): the offline classifier of WP13 replaces it when merged."""
    text = (it or {}).get("drop_location") or ""
    cls = "unknown"
    if _is_craft(name):
        cls = "craft"
    elif text:
        cls = "quest"
        for label, rx in _SRC_RULES:
            if rx.search(text) and not (label == "reward" and cls != "quest"):
                cls = label
                break
    packs: list[str] = []
    try:
        from .. import objectives
        packs = sorted(objectives.item_packs(name, D))
    except Exception:       # noqa: BLE001 - availability is best effort
        pass
    return {"source": cls, "packs": packs, "binding": "unknown", "confidence": "D", "drop_location": text}


def source_info(name: str, D=None) -> dict:
    """``{source, packs, binding, confidence, ...}`` of an item: ``itemsources.source_of``, else the D fallback of a name it does not know."""
    D = _data(D)
    it = D.items.get(name) or {}
    from .. import itemsources
    row = itemsources.source_of(name) or {}
    if row.get("source") not in (None, "", "unknown"):          # source_of answers an "unknown" row, never an empty one, for a name the table lacks
        pack = row.get("pack")
        return {"source": row.get("source", "unknown"), "packs": [pack] if isinstance(pack, str) and pack else list(row.get("packs") or []),
                "binding": row.get("binding") or "unknown", "confidence": row.get("confidence") or "D",
                "drop_location": it.get("drop_location") or ""}
    return _fallback_source(name, it, D)


def _accessible(name: str, owned, D) -> bool:
    from .. import itemsources
    ok, _why = itemsources.accessible(name, None if owned is None else sorted(owned))
    return bool(ok)


# --------------------------------------------------------------------------- reference build and context
def _off_spec(view_off, view_shield) -> dict | None:
    if view_shield:
        t = ((view_shield.get("data") or {}).get("weapon") or {}).get("type") or view_shield.get("type") or "Large Shield"
        return {"kind": "orb" if t in ORB_TYPES else "shield", "type": t}
    if view_off:
        t = ((view_off.get("data") or {}).get("weapon") or {}).get("type")
        if t in ORB_TYPES:
            return {"kind": "orb", "type": t}
        return {"kind": "weapon", "type": t} if t else None
    return None


def derive_spec(build, engine: str, D=None) -> dict:
    """``{main, off, armor}`` types of a build's own gear (kit of the engine as a fallback for what the build does not show)."""
    from .. import gear, leveling_gear as lg
    D = _data(D)
    final = lg._resolve_final_gear(build, D)
    main = off = armor = None
    if final is not None:
        main = lg._weapon_type(final.weapon_main)
        off = _off_spec(final.weapon_off, final.shield)
        armor = (final.armor or {}).get("type")
    kit = gear.load_kits().get(engine) or {}
    slots = kit.get("slots") or {}

    def kit_item(slot):
        row = slots.get(slot)
        return D.items.get(row["item"]) if row else None
    if main is None and kit_item("Weapon1"):
        main = ((kit_item("Weapon1") or {}).get("weapon") or {}).get("type")
    if off is None and final is None and kit_item("Weapon2"):
        it = kit_item("Weapon2")
        cls = _item_class(it)
        off = {"kind": cls if cls != "other" else "weapon", "type": (it.get("weapon") or {}).get("type")}
    if armor is None and kit_item("Armor"):
        armor = ((kit_item("Armor") or {}).get("armor") or {}).get("type")
    return complete_spec({"main": main, "off": off, "armor": armor or ("Cloth" if ENGINE_ROLES[engine][0] in ("caster", "healer") else "Light")},
                         engine, D)


def complete_spec(spec: dict, engine: str, D=None) -> dict:
    """``spec`` (``main`` / ``off`` / ``armor`` types worn by the reference build) completed with what the Cannith baseline must wear (CAST-8, M1, LV-01).

    The same rules as ``leveling_gear._hands``, through :func:`leveling_gear.weapon_family`: a martial engine with no readable main hand wears the weapon
    family of its engine (``imputed``); a caster or healer engine whose main hand is missing or a launcher takes the family's implement base, and carries a
    spellcasting implement: an Orb in the off hand, or, when the main hand is two-handed or the engine keeps a shield (:data:`leveling_gear.SHIELD_CASTER_ENGINES`),
    a synthetic main-hand implement (:func:`leveling_gear.implement_weapon`). Adds ``implement`` (None, ``Weapon1`` or ``Weapon2``) and ``imputed``. [D]"""
    from .. import leveling_gear as lg
    D = _data(D)
    out = dict(spec)
    out.setdefault("implement", None)
    out.setdefault("imputed", False)
    fam = lg.weapon_family(engine, D)
    if fam is None:
        return out
    main, off = spec.get("main"), spec.get("off")
    if lg.affix_family(engine, D) in lg.CASTER_FAMILIES:
        usable = bool(main) and not any(h in main.lower() for h in lg._LAUNCHER_HINTS)
        out["main"] = main if usable else fam["main"]
        out["imputed"] = not usable
        shield = None
        if engine in lg.SHIELD_CASTER_ENGINES:
            if off and off.get("kind") == "shield":
                shield = off["type"]
            elif fam["off_kind"] == "shield" and not usable:
                shield = fam["off"]
        if shield:
            out["off"], out["implement"] = {"kind": "shield", "type": shield}, "Weapon1"
        elif lg._two_handed(out["main"], D):
            out["off"], out["implement"] = None, "Weapon1"
        else:
            out["off"], out["implement"] = {"kind": "orb", "type": "Orb"}, "Weapon2"
        return out
    if not main:
        out["main"], out["imputed"] = fam["main"], True
        out["off"] = {"kind": fam["off_kind"], "type": fam["off"]} if fam["off_kind"] and fam["off"] else None
    return out


@dataclasses.dataclass
class Ctx:
    """What a proposal is about: engine, role, the reference build and what it wears (weapon / armour types), access."""
    engine: str
    role: str
    build: Any
    build_id: str
    race: str
    spec: dict
    access: dict
    owned: Any
    group: str
    data: Any
    own_build: bool = False
    ref_kit: dict | None = None
    _snaps: dict = dataclasses.field(default_factory=dict)
    _rules: dict = dataclasses.field(default_factory=dict)

    def snapshot(self, level: int):
        """Leveling snapshot of the build at ``level`` with no gear (policy ``none``); cached."""
        sn = self._snaps.get(level)
        if sn is None:
            from .. import leveling_snapshot as ls
            sn = self._snaps[level] = ls.snapshot(self.build, level, gear="none", data=self.data)
        return sn

    def wear_rules(self, level: int):
        """Wear rules (``wear.rules_for``) of the build as it is at ``level`` (the proficiencies and arcane spell failure reductions it has
        then), with the arcane identity of the FINAL build (a level 5 sorcerer of a 20 level sorcerer plan wears robes). Cached.

        The caster and healer groups (:data:`IMPLEMENT_GROUPS`) are judged by every rule, the others only by the rules that a build cannot
        plan around: arcane spell failure, Druidic Oath, Centered (their weapon and armour types are the reference build's own, taken as
        owned by the plan, so the proficiency feats are not re-checked). [D]"""
        hit = self._rules.get(level)
        if hit is None:
            from .. import legal
            try:
                hit = wear.rules_for(self.snapshot(level).build, self.data, main=self.spec.get("main"), arcane_levels=legal.arcane_levels(self.build))
            except Exception:                      # noqa: BLE001 - a build the rules cannot read is judged by its final form
                hit = wear.rules_for(self.build, self.data, main=self.spec.get("main"))
            if self.group not in IMPLEMENT_GROUPS:
                hit = dataclasses.replace(hit, armor_kinds=frozenset(wear.ARMOR_KINDS), shield_kinds=frozenset(wear.SHIELD_KINDS), weapon_feats=None)
            self._rules[level] = hit
        return hit

    def armor_kind(self, level: int) -> str:
        """The armour kind the baseline skeleton wears at ``level``: the reference build's own (``spec["armor"]``), or the heaviest lighter kind
        the wear rules allow (a Cannith skeleton has no arcane spell failure value: ``wear.typical_asf`` of the kind is used)."""
        want = (self.spec or {}).get("armor") or "Light"
        chain = {"Heavy": ("Heavy", "Medium", "Light", "Cloth"), "Medium": ("Medium", "Light", "Cloth"), "Light": ("Light", "Cloth"),
                 "Docent": ("Docent", "Cloth"), "Cloth": ("Cloth",)}.get(want, (want, "Cloth"))
        rules = self.wear_rules(level)
        for kind in chain:
            ok, _why = wear.allowed({"name": f"Cannith Crafted {kind}", "armor": {"type": kind}}, "Armor", rules)
            if ok:
                return kind
        return "Cloth"

    def off_skeleton(self, level: int) -> str | None:
        """Cannith off-hand skeleton type of the baseline at ``level``: the reference's shield (or the largest lighter one the rules allow), else
        an orb, else None. Only for a reference off hand that is a shield or an orb."""
        off = (self.spec or {}).get("off") or {}
        if off.get("kind") not in ("shield", "orb"):
            return None
        rules = self.wear_rules(level)
        if off["kind"] == "shield":
            for t in sorted((t for t in SHIELD_RANK if SHIELD_RANK[t] <= SHIELD_RANK.get(off["type"], 2)), key=lambda t: -SHIELD_RANK[t]):
                ok, _why = wear.allowed({"name": f"Cannith Crafted {t}", "weapon": {"type": t}, "armor": {}}, "Weapon2", rules)
                if ok:
                    return t
        if off["kind"] == "orb" and off.get("type") != "Orb":
            return None                            # a rune arm has no Cannith skeleton
        ok, _why = wear.allowed({"name": "Cannith Crafted Orb", "weapon": {"type": "Orb"}, "armor": {}}, "Weapon2", rules)
        return "Orb" if ok else None


@contextlib.contextmanager
def _lenient_bonus_types():
    """Strict bonus types (``effects.strict_bonus_types``, Top Gear) are meant for the items the user brings. The buffs the kit and the derived plan add to the
    scenario (spell data such as Haste's ``Dodge`` AC bonus) are not theirs: the second pass of :meth:`Session._kit_sheet` and everything after it run without it
    (the first pass, with the gear and no kit, already checked every worn item)."""
    from .. import effects
    old = effects._STRICT_BONUS[0]
    effects._STRICT_BONUS[0] = False
    try:
        yield
    finally:
        effects._STRICT_BONUS[0] = old


class UnsupportedEngine(ValueError):
    """The engine of a build (or the one asked for) has no gear-set cell: only the 16 engines of :data:`ENGINE_ROLES` are supported."""


def _role_group(role: str) -> str:
    return role if role in BASELINE_PREFS else "melee"


def make_ctx(engine_or_build, role: str | None = None, *, access=None, data=None) -> Ctx:
    """Context for an engine name (reference build) or a build (id, path, ``Build``)."""
    from .. import buildmodel as bm, damage, gear, objectives
    D = _data(data)
    own = False
    if isinstance(engine_or_build, str) and engine_or_build in ENGINE_ROLES:
        engine = engine_or_build
        ref = REFERENCE_BUILDS.get(engine)
        if ref is None:
            raise ValueError(f"no reference build for engine {engine!r}. Fix: add it to gearsets.REFERENCE_BUILDS "
                             "(python3 tools/gen_gearsets.py refs) or pass build=.")
        build, spec, bid = bm.load(ref["id"], data=D), complete_spec({k: ref[k] for k in ("main", "off", "armor")}, engine, D), ref["id"]
    else:
        if hasattr(engine_or_build, "class_levels"):
            build = engine_or_build
        else:
            try:
                build = bm.load(str(engine_or_build), data=D)
            except Exception as e:             # noqa: BLE001 - whatever the loader says, the caller gets one message with its fix
                raise UnsupportedEngine(f"{engine_or_build!r} is neither an engine name nor a readable build ({type(e).__name__}: {e}). "
                                        f"Fix: pass one of {sorted(ENGINE_ROLES)}, a build id, a path or a Build.") from e
        from .. import scenario, stats
        sheet = stats.compute(build, scenario.get("P_leveling"))
        engine = damage.detect_engine(build, sheet)[0]
        if not engine:
            raise UnsupportedEngine(f"no engine could be detected for build {str((getattr(build, 'raw', None) or {}).get('id', '') or 'custom')[:8]!r} "
                                    f"(a blank or unparsed sheet). Fix: pass the engine name, one of {sorted(ENGINE_ROLES)}, or complete the build's feats and gear.")
        if engine.startswith("melee-") or engine == "handwraps":
            style = gear.melee_style_from_feats([f.get("name", "") for f in getattr(build, "feats", None) or ()])
            if style and engine != "handwraps":
                engine = style
        if engine not in ENGINE_ROLES:
            raise UnsupportedEngine(f"engine {engine!r} of the build has no gear-set cell. Fix: pass one of {sorted(ENGINE_ROLES)}.")
        spec, bid, own = derive_spec(build, engine, D), str((getattr(build, "raw", None) or {}).get("id", "") or "custom")[:8], True
    role = role or ENGINE_ROLES[engine][0]
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}. Fix: use one of {ROLES}.")
    acc = dict(access or {"content": "vip"})
    return Ctx(engine, role, build, bid, str(build.race or ""), spec, acc, objectives.owned_packs(acc), _role_group(role), D, own)


# --------------------------------------------------------------------------- the evaluator
@dataclasses.dataclass
class Metrics:
    """Measures of one state at one level."""
    level: int
    dps: float
    ehp: float
    trap: float
    heal: float
    threat: float
    J: float                          # objective value used by the search (ratio-based J, or S_final in criteria mode)
    S: float                          # 0..100 reading of J
    criteria: dict
    mode: str
    gol: bool = False                 # the sheet reported gear_over_level (WP1 flag): a pipeline bug, the set is rejected
    dc: float = 0.0                   # best-school total spell DC (spell_dc_total), 0 when the sheet has none
    sp: float = 0.0                   # highest spell power over the damage elements
    sp_pos: float = 0.0               # Positive spell power (the cure line of a healer)
    amp: float = 0.0                  # healing amplification
    elements: dict | None = None      # spell power per damage element (the main element of the augment screen)
    extra: float = 0.0                # the uncapped terms of J (J = S + extra)


#: Damage elements that one effect ``items`` entry stands for (the stats engine pools Negative with Poison, Light with the alignments, Force with
#: Physical and Untyped): an element is matched when it, or the entry that holds it, is named in the effect [E, data names of ``SpellPower`` effects].
_ELEMENT_ALIASES = {"Light": ("Light", "Light/Alignment"), "Chaos": ("Chaos", "Light/Alignment"), "Evil": ("Evil", "Light/Alignment"),
                    "Good": ("Good", "Light/Alignment"), "Lawful": ("Lawful", "Light/Alignment"), "Poison": ("Poison", "Negative")}
ENGINE_ELEMENT = {"caster-cold": "Cold", "healer": "Positive"}      # [D] the element of the engine's rotation when the engine names one (damage.ENGINES)


def _element_match(element: str, items) -> bool:
    return any(a in items for a in _ELEMENT_ALIASES.get(element, (element,)))


def _eff_proxy(effs, W: dict, element: str | None = None) -> float:
    """Static value of a list of effects under the weights ``W``. With ``element`` (caster and healer sets) a spell power / lore / critical
    damage effect that names other elements only keeps ``off_element_weight`` of its weight (a universal one, ``All`` or no item, keeps it all).
    A universal one has the weight of the ``Universal`` type: the Builder writes the same bonus either way (its set bonuses moved to ``All`` in 2.0.0.88)."""
    total = 0.0
    off = P("off_element_weight")
    for e, _src in effs:
        if e.get("reqs"):
            continue
        amt = (e.get("amount") or [0])[0] or 0.0
        items = e.get("items") or ()
        for t in e.get("types") or ():
            if t == "AbilityBonus":
                for ab in items:
                    total += W.get("AbilityBonus:" + ab, 0.0) * amt
                if "All" in items:
                    total += W.get("AbilityBonus:Constitution", 0.0) * amt * 2
            else:
                w = W.get(t, 0.0)
                if t in ELEMENT_TYPES:
                    if not items or "All" in items:
                        w = W.get("Universal" + t, w)
                    elif element and not _element_match(element, items):
                        w *= off
                total += w * amt
    return total


def _is_universal_caster(effs, group: str) -> bool:
    """True when an augment's effects hold a universal spell power / lore / DC / penetration effect (and a healing amplification for the healer):
    the augments a caster set always screens (Potency, Insightful Spell Power, Spell Focus Mastery ...) [D]."""
    kinds = set(SPELL_EFFECT_TYPES) | {"SpellDC", "SpellPenetrationBonus"} | ({"HealingAmplification"} if group == "healer" else set())
    for e, _src in effs:
        items = e.get("items") or ()
        if e.get("reqs") or not (set(e.get("types") or ()) & kinds):
            continue
        if (not items or "All" in items or "Global" in items) and ((e.get("amount") or [0])[0] or 0) > 0:
            return True
    return False
