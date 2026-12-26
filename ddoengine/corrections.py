"""Local correction layer for upstream DDO Builder data (video round, 2026-11-20).

The DDO Builder XML (and the cache built from it) is upstream: never edited here. ``data/data-corrections.json`` lists small,
sourced overrides applied once per ``Data`` object, in memory, by ``cache.load()`` right after the memoised object is built (so every
reader of ``cache.load()``, whatever runs first, sees the same corrected data, and a cache rebuild does not lose them).
``gear._apply_local_corrections`` is an idempotent fallback for ``Data`` objects built elsewhere (``cache._load_from_disk``, hand-made).
The merge of ``itemsources.extra_items()`` into ``data.items`` stays gear-scoped (``gear._merge_extra_items``).

Rules of the layer:

* every entry carries ``id``, ``evidence`` (``frame-confirmed`` / ``family-inferred`` / ``tooltip`` / ``release-notes``), ``source`` (frames, XML lines);
* every entry that replaces a value states the upstream value it expects (``old``). If upstream no longer has it (a Builder data
  refresh fixed it, or changed it), the entry is skipped and listed in ``status(data)["skipped"]`` with the reason: a correction never
  overrides a newer upstream value silently;
* applied entries are listed in ``status(data)["applied"]``; an entry naming several items that matched only some of them is still
  applied but lists the others in ``status(data)["partial"]`` (``{"id", "unmatched": [...]}``); a corrected set carries ``"local_correction": true``.

Operations (``op``): ``fill_set_tiers``, ``add_set_tier``, ``set_set_amount``, ``set_augment_amount``, ``set_augment_min_level``, ``split_augment_effect`` (one effect with several types given one bonus type each), ``set_itembuff_amount``, ``item_buff_field``,
``item_buff_exclude_items`` (applied only while upstream has no exclude list, engine loop 144), ``item_augment_slot``, ``tree_item_effect_amount``, ``tree_item_add_effect`` (enhancement tree items, Update 81.x audit,
2026-12-13), ``tree_item_drop_duplicate_effect`` (an effect listed twice on one tree item, engine loop 44), ``tree_display_effect_amount`` (every effect of a tree that carries one display name, Pale Master audit, 2026-12-15),
``feat_effect_amount`` (an effect amount of one feat, same audit), ``tree_item_drop_effect_type`` (one type of an effect that carries several, engine loop 49),
``filigree_effect_to_rare`` (an effect the Builder XML leaves un-flagged although the description calls it the rare part, engine loop 137),
``selection_effect_add_requirement`` (a requirement the Builder XML omits on an effect of one selection of a tree item, engine loop 137).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORRECTIONS_PATH = ROOT / "data" / "data-corrections.json"
APPLIED_ATTR = "_local_corrections"

_EFFECT_DEFAULTS = {"types": [], "bonus": "Artifact", "atype": "Simple", "amount": [0.0], "items": [], "value": None,
                    "stack_source": None, "percent": False, "as_item": False, "rank": None, "display": None, "weapon": None,
                    "item_specific": False, "rare": False, "cap": None, "dice": None, "reqs": None, "raw": {}}


def load_corrections(path=None) -> list:
    """Entries of the corrections file (empty when the file is absent)."""
    p = Path(path) if path else CORRECTIONS_PATH
    if not p.exists():
        return []
    return list(json.loads(p.read_text(encoding="utf-8")).get("corrections", []))


def make_effect(spec: dict) -> dict:
    """Effect dict in the cache schema from a compact spec (``types``, ``bonus``, ``amount``, ``items``)."""
    eff = copy.deepcopy(_EFFECT_DEFAULTS)
    eff.update(copy.deepcopy(spec))
    eff["amount"] = [float(a) for a in eff["amount"]]
    return eff


def _same_effect(effects: list, spec: dict) -> bool:
    return any(set(e.get("types") or []) == set(spec["types"]) and e.get("bonus") == spec.get("bonus", "Artifact")
               for e in effects)


def _dict(data, attr):
    v = getattr(data, attr, None)
    return v if isinstance(v, dict) else {}


def _first_effect(effects, types, item=None):
    for e in effects or []:
        if types in (e.get("types") or []) and (item is None or item in (e.get("items") or [])):
            return e
    return None


_PARTIAL: list = []                                   # filled by _apply_one, drained by apply_corrections


def _op_set_tiers(data, c: dict, op: str) -> str | None:
    """``fill_set_tiers`` / ``add_set_tier``."""
    sets = _dict(data, "sets")
    s = sets.get(c["set"])
    if not isinstance(s, dict):
        return f"set {c['set']!r} not in data"
    tiers = s.setdefault("tiers", [])
    if op == "add_set_tier":
        spec = c["tier"]
        for t in tiers:
            if t.get("count") == spec["count"] and any(_same_effect(t.get("effects") or [], e) for e in spec["effects"]):
                return "upstream already has the effect"
        tiers.append({"count": spec["count"], "effects": [make_effect(e) for e in spec["effects"]],
                      "description": spec["description"]})
    else:
        done = 0
        for spec in c["tiers"]:
            for t in tiers:
                if t.get("count") == spec["count"] and t.get("description") == spec["description"]:
                    if t.get("effects"):
                        continue                  # upstream filled it: nothing to replace
                    t["effects"] = [make_effect(e) for e in spec["effects"]]
                    done += 1
        if not done:
            return "upstream tiers are filled or absent"
    s["local_correction"] = True
    return None


def _op_set_set_amount(data, c: dict) -> str | None:
    s = _dict(data, "sets").get(c["set"])
    if not isinstance(s, dict):
        return f"set {c['set']!r} not in data"
    n = 0
    for t in s.get("tiers") or []:
        if t.get("count") != c["count"]:
            continue
        e = _first_effect(t.get("effects"), c["type"])
        if e is not None and e.get("amount") == [float(c["old"])]:
            e["amount"] = [float(c["new"])]
            if c.get("description"):
                t["description"] = c["description"]
            n += 1
    if not n:
        return "upstream amount is no longer the expected one"
    s["local_correction"] = True
    return None


def _op_set_augment_amount(data, c: dict) -> str | None:
    a = _dict(data, "augments").get(c["augment"])
    if not a:
        return f"augment {c['augment']!r} not in data"
    e = _first_effect(a.get("effects"), c["type"])
    if e is None or e.get("amount") != [float(c["old"])]:
        return f"upstream amount is {None if e is None else e.get('amount')}, expected [{c['old']}]"
    e["amount"] = [float(c["new"])]
    if c.get("description"):
        a["description"] = c["description"]
    a["local_correction"] = True
    return None


def _op_split_augment_effect(data, c: dict) -> str | None:
    """Split one augment effect that carries several types under one bonus: each type of ``split`` gets its own bonus, the others keep ``bonus``.

    Skipped unless an effect still has exactly ``types``, the bonus ``bonus`` and the amount ``old``."""
    a = _dict(data, "augments").get(c["augment"])
    if not a:
        return f"augment {c['augment']!r} not in data"
    effects = a.get("effects") or []
    for i, e in enumerate(effects):
        if set(e.get("types") or []) == set(c["types"]) and e.get("bonus") == c["bonus"] and e.get("amount") == [float(c["old"])]:
            parts = [dict(copy.deepcopy(e), types=[t for t in e["types"] if t not in c["split"]])]
            parts += [dict(copy.deepcopy(e), types=[t], bonus=bonus) for t, bonus in c["split"].items()]
            a["effects"] = effects[:i] + [p for p in parts if p["types"]] + effects[i + 1:]
            a["local_correction"] = True
            return None
    return "upstream effect is no longer the expected one"


def _op_set_augment_min_level(data, c: dict) -> str | None:
    a = _dict(data, "augments").get(c["augment"])
    if not a:
        return f"augment {c['augment']!r} not in data"
    if a.get("min_level") != c["old"]:
        return f"upstream minimum level is {a.get('min_level')}, expected {c['old']}"
    a["min_level"] = c["new"]
    a["local_correction"] = True
    return None


def _op_set_itembuff_amount(data, c: dict) -> str | None:
    variants = _dict(data, "itembuffs").get(c["template"])
    if not variants:
        return f"buff template {c['template']!r} not in data"
    n = 0
    for v in variants:
        e = _first_effect(v.get("effects"), c["type"], c.get("item"))
        if e is not None and e.get("amount") == [float(c["old"])]:
            if c.get("new_items") is not None:                 # optional: re-key the Item list too (guarded by ``item``)
                e["items"] = list(c["new_items"])
            e["amount"] = [float(c["new"])]
            n += 1
    if not n:
        return "upstream amount is no longer the expected one"
    return None


def _op_item_buff(data, c: dict, op: str) -> str | None:
    """``item_buff_field`` / ``item_buff_exclude_items``."""
    done, unmatched = 0, []
    for iname in c["items"]:
        item = _dict(data, "items").get(iname)
        n = 0
        for b in (item or {}).get("buffs") or []:
            if b.get("name") != c["buff"]:
                continue
            if op == "item_buff_field":
                if b.get(c["field"]) == c["old"]:
                    b[c["field"]] = c["new"]
                    n += 1
            elif not b.get("exclude_items"):     # expected upstream value: no exclude list (absent or empty); a changed list is left alone
                b["exclude_items"] = list(c["exclude"])
                n += 1
        done += n
        if not n:
            unmatched.append(iname)
    if done and unmatched:
        _PARTIAL.append({"id": c.get("id", "<no id>"), "unmatched": unmatched})
    return None if done else "no item buff matched (absent or upstream value changed)"


def _op_item_augment_slot(data, c: dict) -> str | None:
    item = _dict(data, "items").get(c["item"])
    if not item:
        return f"item {c['item']!r} not in data"
    done = 0
    for slot in item.get("augment_slots") or []:
        if slot.get("type") == c["old"]:
            slot["type"] = c["new"]
            done += 1
    return None if done else f"no slot {c['old']!r} (upstream changed)"


def _op_weapon_group_drop(data, c: dict) -> str | None:
    """Take the weapon types ``weapons`` out of the weapon group ``group``, in the group table and on every item of those types.

    Only a type that is also in the group ``while_in`` is touched: an upstream file that stops listing it there means another rule. The group
    lists of the items are replaced, never edited in place (items of one type may share one list)."""
    table = _dict(data, "weapon_groups")
    hit = {w for w in c["weapons"] if w in (table.get(c["group"]) or ()) and w in (table.get(c["while_in"]) or ())}
    if not hit:
        return f"no longer in the group {c['group']!r} (upstream changed)"
    table[c["group"]] = [w for w in table[c["group"]] if w not in hit]
    for item in _dict(data, "items").values():
        weapon = item.get("weapon") or {}
        if weapon.get("type") in hit and c["group"] in (weapon.get("groups") or ()):
            weapon["groups"] = [g for g in weapon["groups"] if g != c["group"]]
    return None


def _tree_item(data, tree: str, name: str):
    t = _dict(data, "trees").get(tree)
    for it in (t or {}).get("items") or []:
        if it.get("name") == name:
            return it
    return None


def _op_tree_item_effect_amount(data, c: dict) -> str | None:
    """Replace ``old`` by ``new`` in the amount of the effects of one tree item that match ``type`` (and ``items`` when given)."""
    it = _tree_item(data, c["tree"], c["item"])
    if it is None:
        return f"tree item {c['tree']!r} / {c['item']!r} not in data"
    n = 0
    for e in it.get("effects") or []:
        if c["type"] in (e.get("types") or []) and set(c.get("items") or []) <= set(e.get("items") or []) \
                and e.get("amount") == [float(c["old"])]:
            e["amount"] = [float(c["new"])]
            n += 1
    return None if n else "upstream amount is no longer the expected one"


def _op_tree_display_effect_amount(data, c: dict) -> str | None:
    """Replace ``old`` by ``new`` in the amount of every effect of a tree whose display name is ``display`` (all items of the tree).

    For an upstream effect repeated on several items under one display name (the Pale Master "per Core" effects, Builder data)."""
    t = _dict(data, "trees").get(c["tree"])
    if not t:
        return f"tree {c['tree']!r} not in data"
    n = 0
    for it in t.get("items") or []:
        for e in it.get("effects") or []:
            if e.get("display") == c["display"] and e.get("amount") == [float(c["old"])]:
                e["amount"] = [float(c["new"])]
                n += 1
    return None if n else "upstream amount is no longer the expected one (or the display name is absent)"


def _op_tree_item_drop_duplicate_effect(data, c: dict) -> str | None:
    """Keep one of the identical effects of a tree item (same ``type``, ``items``, ``old`` amount, bonus and requirements) and drop the others.

    For an effect the upstream file lists twice on one item: the pool fuses identical entries of one source into stacks, so a Simple
    effect counts twice (Vile Chemist Hidden Blades III, Builder data)."""
    it = _tree_item(data, c["tree"], c["item"])
    if it is None:
        return f"tree item {c['tree']!r} / {c['item']!r} not in data"
    effects = it.get("effects") or []
    hits = [i for i, e in enumerate(effects)
            if c["type"] in (e.get("types") or []) and list(e.get("items") or []) == list(c.get("items") or [])
            and e.get("amount") == [float(c["old"])] and (c.get("bonus") is None or e.get("bonus") == c["bonus"])]
    # Only effects with the same requirements are duplicates: a stance or weapon condition makes a different effect.
    groups: dict[str, list[int]] = {}
    for i in hits:
        groups.setdefault(repr(effects[i].get("reqs")), []).append(i)
    dups = [g for g in groups.values() if len(g) > 1]
    if not dups:
        return "upstream no longer lists the effect twice"
    for i in sorted((i for g in dups for i in g[1:]), reverse=True):
        del effects[i]
    return None


def _op_feat_effect_amount(data, c: dict) -> str | None:
    """Replace ``old`` by ``new`` in the amount of the effects of one feat that match ``type`` (and ``items`` when given)."""
    f = _dict(data, "feats").get(c["feat"])
    if not f:
        return f"feat {c['feat']!r} not in data"
    n = 0
    for e in f.get("effects") or []:
        if c["type"] in (e.get("types") or []) and set(c.get("items") or []) <= set(e.get("items") or []) \
                and e.get("amount") == [float(c["old"])]:
            e["amount"] = [float(c["new"])]
            n += 1
    return None if n else "upstream amount is no longer the expected one"


def _op_tree_item_add_effect(data, c: dict) -> str | None:
    """Append one effect to a tree item unless it already carries an effect of the same types (upstream filled it)."""
    it = _tree_item(data, c["tree"], c["item"])
    if it is None:
        return f"tree item {c['tree']!r} / {c['item']!r} not in data"
    spec = c["effect"]
    if _same_effect(it.get("effects") or [], dict(spec, bonus=spec.get("bonus", "Artifact"))):
        return "upstream already has the effect"
    it.setdefault("effects", []).append(make_effect(spec))
    return None


def _op_tree_item_drop_effect_type(data, c: dict) -> str | None:
    """Remove ``type`` from the types of the effects of one tree item that carry it with another type and the amount ``old``.

    For an upstream effect that bundles two types under one amount while the source lists only one of them (the Savant cores 3 and 4:
    "+1 Caster Level and +1 Maximum Caster Level" in the Builder data, "+1 Caster Level" only in the game text). The other types, the amount,
    the bonus and the requirements stay; an effect whose only type is ``type`` is left alone."""
    it = _tree_item(data, c["tree"], c["item"])
    if it is None:
        return f"tree item {c['tree']!r} / {c['item']!r} not in data"
    n = 0
    for e in it.get("effects") or []:
        types = list(e.get("types") or [])
        if c["type"] in types and len(types) > 1 and set(c.get("items") or []) <= set(e.get("items") or []) \
                and e.get("amount") == [float(c["old"])]:
            e["types"] = [t for t in types if t != c["type"]]
            n += 1
    return None if n else "upstream no longer bundles the type with another one (or the amount differs)"


def _op_filigree_effect_to_rare(data, c: dict) -> str | None:
    """Move the effect of filigree ``filigree`` that matches ``type`` and the amount ``old`` from ``effects`` to ``rare_effects``.

    For a filigree whose description lists "Rare: +N ..." while the Builder XML omits the ``<Rare/>`` tag on that effect, so the rare bonus
    was credited on every copy. Skipped when upstream already has rare effects (it was fixed) or the effect is absent."""
    f = _dict(data, "filigrees").get(c["filigree"])
    if not f:
        return f"filigree {c['filigree']!r} not in data"
    if f.get("rare_effects"):
        return "upstream already lists rare effects"
    for i, e in enumerate(f.get("effects") or []):
        if c["type"] in (e.get("types") or []) and e.get("amount") == [float(c["old"])]:
            moved = f["effects"].pop(i)
            moved["rare"] = True
            f["rare_effects"] = [moved]
            return None
    return "upstream effect is no longer the expected one"


def _op_selection_effect_add_requirement(data, c: dict) -> str | None:
    """AND one requirement into the effects of a tree item selection that match ``type`` and the amount ``old``.

    Only effects that carry no requirement of the same ``type`` and ``item`` yet are changed (an upstream fix is never doubled)."""
    it = _tree_item(data, c["tree"], c["item"])
    if it is None:
        return f"tree item {c['tree']!r} / {c['item']!r} not in data"
    sel = next((s for s in it.get("selections") or [] if s.get("name") == c["selection"]), None)
    if sel is None:
        return f"selection {c['selection']!r} not in data"
    req = {"type": c["requirement"]["type"], "item": list(c["requirement"].get("item") or []), "value": c["requirement"].get("value")}
    n = 0
    for e in sel.get("effects") or []:
        if c["type"] not in (e.get("types") or []) or e.get("amount") != [float(c["old"])]:
            continue
        reqs = e.get("reqs") or {"all": [], "one_of": [], "none_of": []}
        if any(r.get("type") == req["type"] and list(r.get("item") or []) == req["item"] for r in reqs.get("all") or []):
            continue
        e["reqs"] = dict(reqs, all=list(reqs.get("all") or []) + [dict(req)])
        n += 1
    return None if n else "upstream effect is gone, changed or already carries the requirement"


def _apply_one(data, c: dict) -> str | None:
    """Apply one entry; ``None`` when applied, otherwise the reason it was skipped."""
    op = c["op"]
    if op in ("fill_set_tiers", "add_set_tier"):
        return _op_set_tiers(data, c, op)
    if op == "set_set_amount":
        return _op_set_set_amount(data, c)
    if op == "set_augment_amount":
        return _op_set_augment_amount(data, c)
    if op == "set_augment_min_level":
        return _op_set_augment_min_level(data, c)
    if op == "split_augment_effect":
        return _op_split_augment_effect(data, c)
    if op == "set_itembuff_amount":
        return _op_set_itembuff_amount(data, c)
    if op in ("item_buff_field", "item_buff_exclude_items"):
        return _op_item_buff(data, c, op)
    if op == "item_augment_slot":
        return _op_item_augment_slot(data, c)
    if op == "weapon_group_drop":
        return _op_weapon_group_drop(data, c)
    if op == "tree_item_effect_amount":
        return _op_tree_item_effect_amount(data, c)
    if op == "tree_item_add_effect":
        return _op_tree_item_add_effect(data, c)
    if op == "tree_display_effect_amount":
        return _op_tree_display_effect_amount(data, c)
    if op == "tree_item_drop_duplicate_effect":
        return _op_tree_item_drop_duplicate_effect(data, c)
    if op == "feat_effect_amount":
        return _op_feat_effect_amount(data, c)
    if op == "tree_item_drop_effect_type":
        return _op_tree_item_drop_effect_type(data, c)
    if op == "filigree_effect_to_rare":
        return _op_filigree_effect_to_rare(data, c)
    if op == "selection_effect_add_requirement":
        return _op_selection_effect_add_requirement(data, c)
    return f"unknown op {op!r}"


def apply_corrections(data, path=None) -> dict:
    """Apply the corrections to ``data`` once (idempotent per object); returns ``{applied, skipped, error}``."""
    status = getattr(data, APPLIED_ATTR, None)
    if status is not None:
        return status
    status = {"applied": [], "skipped": [], "partial": [], "error": None}
    try:
        setattr(data, APPLIED_ATTR, status)
    except AttributeError:
        return status
    try:
        entries = load_corrections(path)
    except Exception as exc:  # noqa: BLE001 - a broken file must not break every gear lookup
        status["error"] = f"corrections file unreadable: {exc!r}"
        return status
    for c in entries:
        cid = c.get("id", "<no id>") if isinstance(c, dict) else "<not an entry>"
        del _PARTIAL[:]
        try:
            why = _apply_one(data, c)
        except Exception as exc:  # noqa: BLE001 - one bad entry must not stop the others
            why = f"error {exc!r}"
        status["partial"].extend(_PARTIAL)
        del _PARTIAL[:]
        if why is None:
            status["applied"].append(cid)
        else:
            status["skipped"].append({"id": cid, "why": why})
    return status


def status(data) -> dict:
    """What the layer did on ``data`` (applies it first when needed)."""
    return apply_corrections(data)
