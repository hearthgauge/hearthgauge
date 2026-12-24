"""Gear pools per slot and tier, and ``conform``: bringing a KB build's gear and feats to what an intent may use.

Depends on ``core``, ``kb``, ``access`` and ``candidates``. State: ``_TIER_ROWS`` / ``_TIER_SORTED`` (tier-row memos), ``_PLAN_MEMO``,
``_WEAPON_CLASS_INDEX``. Entry points: :func:`gear_pool`, :func:`conform`, :func:`weapon_family`, :func:`_load_build`.
"""
from __future__ import annotations

import dataclasses

from pathlib import Path

from .. import buildmodel, cache, damage, gear
from . import own as own_mod
from .core import RELATED_ENGINES, TIER_POOL_PER_SLOT, _BUILD_MEMO, _data, _field, _objectives, _sibling
from .kb import _gear_of, _records
from .access import _cap, _gear_data, _tier, access_ok, item_wearable
from .candidates import pools


_SLOT_ITEM_KEY = {"Ring1": "Ring", "Ring2": "Ring"}
_NO_TIER_SLOTS = ("Weapon1", "Weapon2", "Quiver")
_TIER_SORTED: dict = {}
_TIER_ROWS: dict = {}


def _slot_items_by_prior(key: str, max_ml: int | None = None) -> list:
    """Every item of an armour slot (level <= 36, not cosmetic), best prior first: higher item level, then more buffs and effects.
    [D] The prior only orders a pool the objective will judge; epic and legendary drops (level 26+) carry the engine-relevant bonuses."""
    cap = _cap(max_ml)
    data = _gear_data()
    ck = (key, cap, len(data.items))              # the item count changes when itemsources merges its extra items
    got = _TIER_SORTED.get(ck)
    if got is None:
        got = sorted((n for n, it in data.items.items() if key in (it.get("slots") or []) and (it.get("min_level") or 0) <= cap),
                     key=lambda n: (-(data.items[n].get("min_level") or 0),
                                    -(len(data.items[n].get("buffs") or []) + len(data.items[n].get("effects") or [])), n))
        _TIER_SORTED[ck] = got
    return got


_FEAT_REQ_NAMES: dict = {}


def _feat_requirement_key(feats) -> tuple:
    """The counts, in sorted name order, of the owned feats that some item names in a ``FeatAnySource`` requirement: the only way ``feats`` reaches
    ``access_ok("item")`` (``objectives.item_requirements_unmet`` reads ``feats.get(name, 0)`` for those names alone), so two multisets with the same
    key give the same answer for every item. The name list is read once per item index (rebuilt when the index grows)."""
    items = _gear_data().items
    got = _FEAT_REQ_NAMES.get(id(items))
    if got is None or got[0] is not items or got[1] != len(items):
        found = set()
        if len(_FEAT_REQ_NAMES) > 8:
            _FEAT_REQ_NAMES.clear()                 # datasets patched by a test do not pile up
        for it in items.values():
            req = it.get("requirements")
            if not req:
                continue
            groups = [req.get("all") or []] + list(req.get("one_of") or []) + list(req.get("none_of") or [])
            for group in groups:
                for q in group:
                    if q.get("type") == "FeatAnySource":
                        found.update(q.get("item") or ())
        got = _FEAT_REQ_NAMES[id(items)] = (items, len(items), tuple(sorted(found)))
    counts = feats if isinstance(feats, dict) else dict(feats)
    return tuple([counts.get(n, 0) for n in got[2]])


def _tier_rows(slot: str, intent, race, feats, seen: set, max_ml: int | None = None) -> list:
    """Gear-pool rows added for a restricted content tier (f2p, vip): the best ``TIER_POOL_PER_SLOT`` accessible items of an armour
    slot by prior, source ``tier``, frequency 0, no KB id (an improvised origin: the quarantine judges them).

    Round 3, section 6 item 8 of src#maint-generator-eval: the pool was only what the engine's KB builds wear, and those builds wear
    paid-pack items. Under f2p ``conform`` emptied 2 to 3 slots of every caster seed and replaced 9 to 11 others by the most frequent
    usable item, EHP fell to 0.26-0.52 of the KB median and every seed was ``fragile``. With 12 accessible items per slot judged by the
    objective the same Human Sorcerer is viable (skull 0/2/3, EHP 0.72). Weapons stay out (a weapon family is the engine); premium owns
    everything, so its pool stays the KB pool."""
    if slot in _NO_TIER_SLOTS or _objectives().owned_packs(intent) is None:
        return []
    key = _SLOT_ITEM_KEY.get(slot, slot)
    ck = (slot, _tier(intent), tuple(sorted(_field(intent, "packs", ()) or ())), race, tuple(sorted(_field(intent, "races", ()) or ())),
          _cap(max_ml), len(_gear_data().items))
    if feats is not None:
        ck += (_feat_requirement_key(feats),)     # engine loop 55: the owned feats count only through the item FeatAnySource requirements
    if ck in _TIER_ROWS:
        names = _TIER_ROWS[ck]
    else:
        names = []
        for n in _slot_items_by_prior(key, max_ml):
            if access_ok("item", n, intent, race=race, feats=feats, max_ml=max_ml):
                names.append(n)
                if len(names) >= 3 * TIER_POOL_PER_SLOT:
                    break
        if len(_TIER_ROWS) > 256:
            _TIER_ROWS.clear()
        _TIER_ROWS[ck] = names
    data = _gear_data()
    out = []
    for n in names:
        if n in seen:
            continue
        out.append({"item": n, "freq": 0, "ids": [], "augments": {}, "min_level": data.items[n].get("min_level") or 0, "source": "tier"})
        if len(out) >= TIER_POOL_PER_SLOT:
            break
    return out


#: Engine whose weapon family an engine with no weapon row of its own keeps (``damage._weapon_family`` names): the weapon in the main hand
#: decides these engines (``damage.detect_engine`` adds 80 points for a bow, crossbow, repeater or thrower in hand), so a related engine's
#: weapon of another family turns the build into another engine. [M] damage.detect_engine, 2026-11-07
WEAPON_FAMILY_OF_ENGINE = {"bow": "bow", "crossbow": "crossbow", "repeater": "repeater", "thrower": "thrower", "handwraps": "handwraps"}


def weapon_family(item: str, data=None) -> str | None:
    """Engine family the weapon ``item`` puts a build in when it is the main hand (``damage._weapon_family`` on the item's name, groups and
    type): ``bow``, ``crossbow``, ``repeater``, ``thrower``, ``handwraps`` or ``None`` (a melee weapon). [M] damage.detect_engine"""
    data = data or _gear_data()
    w = (data.items.get(item) or {}).get("weapon") or {}
    return damage._weapon_family({"name": item, "group": " ".join(w.get("groups") or []), "style": w.get("type") or ""})


def gear_pool(engine: str, slot: str, intent=None, *, race: str | None = None, feats=None, max_ml: int | None = None) -> list[dict]:
    """Gear items for a slot, most frequent first: ``{item, freq, ids, augments, min_level, source}``.

    ``source`` is ``engine`` (worn by adequate-gear KB builds of the engine), ``kit`` (the engine's reference kit, level
    D, appended with freq 0 when no KB build wears it), ``related`` (added from related engines when the engine has
    fewer than 3 distinct items for the slot) or ``tier`` (f2p / vip only: the best accessible armour items of the slot by prior,
    see :func:`_tier_rows`). Ring1 and Ring2 share one pool. Items are filtered by ``access_ok``: content
    packs of the Intent (review F7) and, review F3, the item's race / construct / feat requirements. Pass the candidate's
    ``race`` (and its owned ``feats`` multiset, for ``FeatAnySource`` items such as rune arms) to get only what that build can
    wear; without it an item is kept when some race the Intent allows can wear it, so a caller that mutates the race must
    call this again (or check ``item_wearable``) after the change.

    ``max_ml`` (round 7, keyword-only): only items with ``min_level <= max_ml`` (rule W of design 4.1 passes the band's ``lo``);
    ``None`` keeps the old level cap 36. The pool reads the item index merged with ``itemsources.extra_items()``.
    """
    data = _gear_data()
    rows, seen = [], set()

    def add(src_pool: dict, source: str):
        for item, row in src_pool.items():
            if item in seen or not access_ok("item", item, intent, race=race, feats=feats, max_ml=max_ml):
                continue
            seen.add(item)
            rows.append({"item": item, "freq": row["freq"], "ids": list(row["ids"]), "augments": dict(row["augments"]),
                         "min_level": data.items[item].get("min_level") or 0, "source": source})

    add(pools(engine, intent)["gear_by_slot"].get(slot, {}), "engine")
    kit = gear.load_kits().get(engine) or {}
    kit_slot = (kit.get("slots") or {}).get(slot) or {}
    kit_item = kit_slot.get("item")
    if kit_item and kit_item not in seen and access_ok("item", kit_item, intent, race=race, feats=feats, max_ml=max_ml):
        seen.add(kit_item)
        rows.append({"item": kit_item, "freq": 0, "ids": list(kit.get("builds") or []),
                     "augments": {a: 1 for a in (kit_slot.get("augments") or [])},
                     "min_level": data.items[kit_item].get("min_level") or 0, "source": "kit"})
    if len(rows) < 3:
        n_own = len(rows)
        for other in RELATED_ENGINES.get(engine, ()):
            add(pools(other, intent)["gear_by_slot"].get(slot, {}), "related")
        if slot == "Weapon1":
            # round 4 (findings of the generate diagnostics): the main-hand weapon decides the ranged engines, so a bow, a crossbow or a
            # repeater borrowed from a related engine made 7 of 27 gear_swap and 5 of 5 weapon_retarget children of a thrower another engine
            # (engine_mismatch, infeasible). A borrowed weapon must put the build in the engine's own weapon family.
            fams = {weapon_family(r["item"], data) for r in rows[:n_own]} or {WEAPON_FAMILY_OF_ENGINE.get(engine)}
            rows = rows[:n_own] + [r for r in rows[n_own:] if weapon_family(r["item"], data) in fams]
    rows += _tier_rows(slot, intent, race, feats, seen, max_ml)
    rows += _role_armor_rows(engine, slot, intent, race, feats, seen | {r["item"] for r in rows}, max_ml)
    rows.sort(key=lambda r: ({"engine": 0, "kit": 1, "related": 2, "tier": 3}[r["source"]], -r["freq"], r["item"]))
    return rows


#: Engines whose armour KIND is part of the role: a tank or a healer wears medium or heavy armour (PRR, MRR above the light/cloth caps);
#: a replacement of another kind (a chain shirt for a gambeson) turns a 350 PRR / 270 MRR sheet into 205 PRR / 104 MRR.
ROLE_ARMOR_KINDS = {"tank": ("Heavy", "Medium"), "healer": ("Heavy", "Medium")}   # [M] src#maint-formules-defense 4.2 (raid tanks PRR 400-500+, MRR 260-300+ need no light cap), round 6, 2026-11-12
ROLE_ARMOR_PER_KIND = 6                         # [D] accessible armours per kind added to a tank / healer pool (best prior first), round 6, 2026-11-12


def _role_armor_rows(engine: str, slot: str, intent, race, feats, seen: set, max_ml: int | None = None) -> list:
    """Pool rows (source ``tier``, frequency 0) of the best accessible Heavy and Medium armours for the tank and healer engines.

    Round 6 (src#maint-agent-eval section 7 item 1): the vip pool of a tank held the KB builds' own armours and the 12 best armours of any
    kind by prior, so ``gear_swap`` could not reach a heavy armour that a vip account owns (65 heavy and 66 medium armours of level >= 20
    are accessible at vip). The prior is the one of :func:`_tier_rows` (minimum level, then buffs and effects)."""
    kinds = ROLE_ARMOR_KINDS.get(engine)
    if slot != "Armor" or not kinds:
        return []
    data = _gear_data()
    out = []
    for kind in kinds:
        n_kind = 0
        for n in _slot_items_by_prior("Armor", max_ml):
            if (data.items[n].get("armor") or {}).get("type") != kind or n in seen:
                continue
            if access_ok("item", n, intent, race=race, feats=feats, max_ml=max_ml):
                out.append({"item": n, "freq": 0, "ids": [], "augments": {}, "min_level": data.items[n].get("min_level") or 0, "source": "tier"})
                n_kind += 1
                if n_kind >= ROLE_ARMOR_PER_KIND:
                    break
    return out


# --------------------------------------------------------------------------- seeds
@dataclasses.dataclass(frozen=True)
class GearText:
    """Stand-in for ``export.GearPlan`` while export.py is missing: only ``text()`` (the canonical kit_text layout)."""
    gear_text: str

    def text(self) -> str:
        return self.gear_text


_PLAN_MEMO: dict = {}
PLAN_MEMO_MAX = 2048          # [D] round 4: parsed gear texts kept (a seed report parses 700 texts, 100 of them different), 2026-11-08


def _gear_plan(text: str):
    """``export.GearPlan.from_text(text)`` when export.py exists, else :class:`GearText`. Memoised by text and cache object (round 4: the plan is
    a frozen dataclass of tuples, and ``seed_report`` re-parsed the same KB gear 700 times at 10 ms: 7 of its 34 profiled seconds)."""
    key = (text, id(cache.load()))
    got = _PLAN_MEMO.get(key)
    if got is not None:
        return got
    export = _sibling("export")
    out = None
    if export is not None and hasattr(export, "GearPlan"):
        try:
            out = export.GearPlan.from_text(text)
        except Exception:  # noqa: BLE001 - unparsable gear text: fall through to the fallback parse below
            out = None
    if out is None:
        return GearText(text)
    if len(_PLAN_MEMO) >= PLAN_MEMO_MAX:
        _PLAN_MEMO.clear()
    _PLAN_MEMO[key] = out
    return out


def _record_gear_text(rec: dict) -> str:
    """Canonical single-set gear text (``gear.kit_text`` layout) of a mined KB record."""
    g = rec["gear"]
    return gear.kit_text({"slots": g["slots"], "filigrees": g["filigrees"], "artifact_filigrees": g["artifact_filigrees"]},
                         f"seed {rec['id']}")


def _load_build(rid: str):
    """Fresh copy of a KB Build with its gear replaced by the canonical single-set text of the mined record."""
    import copy
    rec = _records()[rid]
    if rid not in _BUILD_MEMO:
        if rec.get("own"):
            _BUILD_MEMO[rid] = own_mod.load_own(Path(own_mod.OWN_DIR) / rec["own"]["file"])
        else:
            _BUILD_MEMO[rid] = buildmodel.load(str(buildmodel.BUILDS_DIR / f"{rec['uuid']}.json"))
    b = copy.deepcopy(_BUILD_MEMO[rid])
    plan = _gear_plan(_record_gear_text(rec))
    text = plan.text()
    chosen = (b.raw or {}).get("gear_set")
    if chosen and f"[{chosen}]" not in text:
        # a .DDOBuild names the gear set it wears; the canonical single-set text has no such block, so the name would not survive the
        # build.txt round trip and every proposal would fail the export check (fingerprint_equal)
        b.raw.pop("gear_set", None)
    return dataclasses.replace(b, gear_text=text), plan


# --------------------------------------------------------------------------- content conformance (review F3, F7)
def _gear_text_of(g: dict, label: str) -> str:
    return gear.kit_text({"slots": g["slots"], "filigrees": g.get("filigrees") or [], "artifact_filigrees": g.get("artifact_filigrees") or []}, label)


def _weapon_class(item: str, data) -> tuple:
    """Coarse class of a weapon / shield / ammunition item: a replacement must be of the same class (a sword never replaces a bow)."""
    it = data.items.get(item) or {}
    return (it.get("weapon") or {}).get("type"), (it.get("armor") or {}).get("type") if it.get("armor") else None, tuple(it.get("slots") or ())


_WEAPON_CLASS_INDEX: dict = {}


def _weapon_candidates(cls: tuple, data, max_ml: int | None = None) -> list:
    """Every item of one ``_weapon_class`` (weapon type, armour kind, slots), best prior first: higher minimum level, then more buffs and
    effects, then name. [D] The same prior as ``_slot_items_by_prior``: it only orders a pool that ``access_ok`` and the objective judge."""
    cap = _cap(max_ml)
    key = (id(data), cls, cap, len(data.items))
    got = _WEAPON_CLASS_INDEX.get(key)
    if got is None:
        names = [n for n, it in data.items.items() if (it.get("min_level") or 0) <= cap and _weapon_class(n, data) == cls]
        got = sorted(names, key=lambda n: (-(data.items[n].get("min_level") or 0),
                                           -(len(data.items[n].get("buffs") or []) + len(data.items[n].get("effects") or [])), n))
        _WEAPON_CLASS_INDEX[key] = got
    return got


def _fit_augments(item: str, texts, data) -> list:
    """The augments of ``texts`` that fit the augment slots of ``item`` together, greedily in order (as ``moves._fit_augments``)."""
    index = gear._index_for(data).with_guess(None)
    kept: list = []
    for t in texts:
        if t in kept:
            continue
        recs = gear.resolve_augments(kept + [t], data.items.get(item), index, 36)
        if all(r["def"] is not None and r["slot"] is not None for r in recs):
            kept.append(t)
    return kept


def _weapon_fallback(item: str, used: set, race, feats, intent, data, max_ml: int | None = None) -> str | None:
    """The best accessible weapon, shield or ammunition of the same class as ``item`` that is not worn elsewhere in the set, or None.

    Round 3 finding 3: ``gear_pool`` offers only what KB builds of the engine wear, so a vip or f2p run emptied the main hand (21 of 63
    delivered builds had no weapon, the DPS used an unnamed reference weapon). A weapon family is the engine, so the class stays the
    same; the access filter (packs, race, feats) is the one of every other item."""
    cls = _weapon_class(item, data)
    if cls[0] is None and cls[1] is None:
        return None
    for n in _weapon_candidates(cls, data, max_ml):
        if n != item and n not in used and access_ok("item", n, intent, race=race, feats=feats, max_ml=max_ml):
            return n
    return None


_WEAPON_LIKE_SLOTS = ("Weapon1", "Weapon2", "Quiver")


def _unusable_reasons(item: str, race: str | None, feats, intent, data) -> list:
    """Why the Intent or the race cannot use ``item``: the pack it needs and the race that cannot wear it (note texts of ``_repair_gear``)."""
    why = []
    packs = sorted(_objectives().item_packs(item, data))
    owned = _objectives().owned_packs(intent)
    if packs and owned is not None and not set(packs) & owned:
        why.append("pack " + "/".join(packs) + f" not owned with content {_tier(intent)}")
    if race is not None and not item_wearable(item, race, feats, data):
        why.append(f"a {race} cannot wear it")
    return why


def _pool_replacement(slot: str, item: str, used: set, keep_kind: bool, race, feats, intent, engine: str, data):
    """First row of ``gear_pool`` for ``slot`` that is not worn elsewhere (``used``) and keeps the weapon class (weapon slots) or the armour
    kind (``keep_kind``) of ``item``; None when no row qualifies."""
    for row in gear_pool(engine, slot, intent, race=race, feats=feats):
        if row["item"] in used:
            continue
        if slot in _WEAPON_LIKE_SLOTS and _weapon_class(row["item"], data) != _weapon_class(item, data):
            continue
        if keep_kind and (data.items[row["item"]].get("armor") or {}).get("type") != data.items[item]["armor"]["type"]:
            continue                           # round 6: a tank keeps the kind (heavy / medium) of the armour it loses
        return row
    return None


def _kb_augments(repl: dict, slot: str, by_id: dict) -> list:
    """Augments of the first KB build (``repl["ids"]``) that wears ``repl["item"]``: in ``slot`` if it can, else in any slot; empty if none."""
    for rid in repl["ids"]:
        spec = ((by_id.get(rid) or {}).get("gear") or {}).get("slots", {})
        hit = spec.get(slot) if (spec.get(slot) or {}).get("item") == repl["item"] else next(
            (v for v in spec.values() if v["item"] == repl["item"]), None)
        if hit:
            return list(hit["augments"])
    return []


def _repair_gear(g: dict, race: str | None, feats, intent, engine: str, data) -> tuple[dict, list]:
    """Replace the items of a gear set that the Intent's content or the build's race cannot use.

    Each bad slot takes the most frequent item of ``gear_pool(engine, slot, intent, race=, feats=)`` that is not worn
    elsewhere in the set (weapons, shields and ammunition only an item of the same class), with the augments of the first KB
    build that wears it; no candidate = the slot is emptied. Returns ``(gear dict, notes)``; the input is never mutated.
    """
    g = {"slots": {k: {"item": v["item"], "augments": list(v["augments"])} for k, v in g["slots"].items()},
         "filigrees": list(g.get("filigrees") or []), "artifact_filigrees": list(g.get("artifact_filigrees") or [])}
    notes, by_id = [], _records()
    for slot in sorted(g["slots"]):
        item = g["slots"][slot]["item"]
        if access_ok("item", item, intent, race=race, feats=feats):
            continue
        why = _unusable_reasons(item, race, feats, intent, data)
        used = {v["item"] for v in g["slots"].values()}
        keep_kind = slot == "Armor" and engine in ROLE_ARMOR_KINDS and (data.items.get(item, {}).get("armor") or {}).get("type") in ROLE_ARMOR_KINDS[engine]
        repl = _pool_replacement(slot, item, used, keep_kind, race, feats, intent, engine, data)
        if repl is None and keep_kind:
            fb = _weapon_fallback(item, used, race, feats, intent, data)
            if fb is not None:
                repl = {"item": fb, "source": "tier", "ids": []}
        if repl is None and slot in _WEAPON_LIKE_SLOTS:
            fb = _weapon_fallback(item, {v["item"] for v in g["slots"].values()}, race, feats, intent, data)
            if fb is not None:                           # round 3 (finding 3): keep a weapon of the same kind, the augments follow
                repl = {"item": fb, "source": "tier", "ids": []}
                g["slots"][slot] = {"item": fb, "augments": _fit_augments(fb, g["slots"][slot]["augments"], data)}
                notes.append({"op": "replace", "scope": "gear", "subject": f"{slot}: {item}", "reason": "; ".join(why) or "not accessible",
                              "detail": {"slot": slot, "was": item, "now": fb, "source": "tier"}})
                continue
        if repl is None:
            del g["slots"][slot]
            notes.append({"op": "drop", "scope": "gear", "subject": f"{slot}: {item}", "reason": "; ".join(why) or "not accessible",
                          "detail": {"slot": slot, "item": item}})
            continue
        augs = _kb_augments(repl, slot, by_id)
        g["slots"][slot] = {"item": repl["item"], "augments": augs}
        notes.append({"op": "replace", "scope": "gear", "subject": f"{slot}: {item}", "reason": "; ".join(why) or "not accessible",
                      "detail": {"slot": slot, "was": item, "now": repl["item"], "source": repl["source"]}})
    return g, notes


def conform(build, intent, engine: str | None = None, data=None) -> tuple:
    """Make a build conform to the Intent's content (review F3, F7): ``(build, notes)``, ``notes`` in the ``migration_log`` shape.

    * the Alter Dark Gift (and its level-30 upgrade) is removed unless the Chill of Ravenloft saga is owned: it is a frozen
      gene copied from the seed, so a seed from a paid-extension owner must not smuggle it into a VIP run;
    * universal and paid destiny trees the account has not unlocked (``objectives.tree_unlocked``) are removed with their AP;
    * worn items in a pack the Intent does not own, or that the build's race / construct state / feats cannot wear, are replaced
      by the most frequent usable item of the engine pool or removed (``_repair_gear``).
    Premium content (``owned_packs`` is None) only gets the race / feat repair. The input build is never mutated."""
    data = _data(data)
    engine = engine or _field(build, "engine", None)
    objectives = _objectives()
    owned = objectives.owned_packs(intent)
    notes: list = []
    if (build.raw or {}).get("own_file") and getattr(build, "reaper", None):
        # a player's own build may spend Reaper points; the generator does not search Reaper (Access.reaper_points is 0), so the strict
        # check would refuse the whole seed. The Reaper tree entries are dropped and said so; every other choice of the build stays.
        spent = len(build.reaper)
        build = dataclasses.replace(build, reaper=[])
        notes.append({"op": "drop", "scope": "tree", "subject": "Reaper trees", "reason":
                      "the generator does not search Reaper points: your Reaper choices are left out of the seed (add them back in DDO Builder)",
                      "detail": {"entries": spent}})
    if owned is not None and objectives.ALTER_GIFT_PACK not in owned:
        gone = [f for f in build.feats or [] if objectives.is_alter_gift_feat(f)]
        if gone:
            build = dataclasses.replace(build, feats=[f for f in build.feats if not objectives.is_alter_gift_feat(f)])
            for f in gone:
                notes.append({"op": "drop", "scope": "feat", "subject": str(f.get("name")), "reason":
                              f"the Alter Dark Gift needs the {objectives.ALTER_GIFT_PACK} saga (content {_tier(intent)}, not in Intent.packs)",
                              "detail": {"level": f.get("level"), "slot": f.get("slot")}})
    if owned is not None:
        locked = sorted({e.get("tree") for g in (build.enhancements or [], build.destinies or []) for e in g
                         if e.get("tree") in objectives.TREE_UNLOCK_PACKS and not objectives.tree_unlocked(e.get("tree"), owned)})
        if locked:
            build = dataclasses.replace(build, enhancements=[e for e in build.enhancements if e.get("tree") not in locked],
                                        destinies=[e for e in build.destinies if e.get("tree") not in locked])
            for t in locked:
                notes.append({"op": "drop", "scope": "tree", "subject": t, "reason":
                              f"{t} is not owned with content {_tier(intent)} (a favor, DP or pack purchase: declare it in Intent.packs)",
                              "detail": {"unlock_packs": list(objectives.TREE_UNLOCK_PACKS[t])}})
    if build.gear_text and engine:
        feats = objectives._owned_feats(build, data)
        g = _gear_of(build, None, data)
        bad = [sl for sl, spec in g["slots"].items() if not access_ok("item", spec["item"], intent, race=build.race, feats=feats)]
        if bad:
            g2, gnotes = _repair_gear(g, build.race, feats, intent, engine, data)
            build = dataclasses.replace(build, gear_text=_gear_text_of(g2, f"conformed {engine}"))
            notes += gnotes
    return build, notes
