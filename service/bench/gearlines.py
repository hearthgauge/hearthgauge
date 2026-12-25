"""``gear`` of the answer: every slot with its sockets, its effect lines and their state, the sets and the filigrees."""
from __future__ import annotations

from . import gearview, texts
from .explain import Explainer


def _clip(text: str, size: int = 220) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= size else text[: size - 3].rstrip() + "..."


def _plain_line(name: str, proc_names: set, text: str = "") -> dict:
    """A line for an enchantment that gives no number to the sheet: counted when the damage model prices it as an on-hit effect."""
    counted = name in proc_names
    return {"text": _clip(text or texts.humanise(name)), "state": "counted" if counted else "not_counted", "by": "",
            "stat": "dps" if counted else ""}


def _procs(ev: dict) -> dict:
    """``{(item name, enchantment name)}`` of the priced on-hit effects, keyed by source item."""
    out: dict = {}
    for p in (((ev.get("extras") or {}).get("procs") or {}).get("by_proc") or []):
        source = str(p.get("source") or "")
        if source.startswith("Augment: "):            # "Augment: Unleash the Lightning on Demise, the Beginning of the Fall"
            name = str(p.get("name"))
            out.setdefault(source.removeprefix(f"Augment: {name} on ").strip(), set()).add(name)
            continue
        _, where = texts.source_name(source)
        item, _, buff = where.partition(" [")
        out.setdefault(item.strip(), set()).add(buff.rstrip("] ") or str(p.get("name")))
    return out


def _source_of(name: str, item: dict) -> dict:
    from ddoengine import itemsources
    rec = itemsources.source_of(name)
    text = texts.drop_place(item.get("drop_location"))
    return {"where": _clip(text, 160), "pack": str(rec.get("pack") or ""), "raid": bool(rec.get("raid"))}


def _weapon(item: dict) -> dict | None:
    w = item.get("weapon")
    if not w or not w.get("damage_dice"):
        return None
    d = w["damage_dice"]
    dice = f"{d.get('n', 1):g}d{d.get('s', 0):g}" + (f"+{d['bonus']:g}" if d.get("bonus") else "")
    low = (w.get("crit_low") or 20) - (w.get("crit_range") or 1) + 1
    return {"type": str(w.get("type") or ""), "dice": dice, "multiplier": w.get("w"), "crit": f"{f'{low}-20' if low < 20 else '20'} / x{w.get('crit_mult')}",
            "handed": "two-handed" if "Two Handed" in (w.get("groups") or []) else "one-handed"}


def _item_lines(ex: Explainer, data, rec: dict, source: str, procs: set) -> tuple:
    """(lines of the item itself, names of its enchantments the model does not read)."""
    from ddoengine import gear
    item = rec["item"]
    out = ex.lines(source)
    missed = []
    totals: dict = {}
    for b in item.get("buffs", []):
        totals[b["name"]] = totals.get(b["name"], 0) + 1
    seen: dict = {}
    for b in item.get("buffs", []):
        name = b["name"]
        occ = seen.get(name, 0)
        seen[name] = occ + 1
        effects, ok = gear.resolve_buff(b, data.itembuffs.get(name), None, occ, totals[name], getattr(data, "bonustypes", None))
        if effects and not ok and {t for e in effects for t in e["types"]} <= {e.type for e in ex.by_source.get(source, ())}:
            continue                                  # Keen, Impact: no amount in the data, but the sheet reads their presence
        if not effects or not ok:
            line = _plain_line(name, procs)
            out.append(line)
            if line["state"] == "not_counted":
                missed.append(line["text"])
    return out, missed


def build(ex: Explainer, data, view: dict, ev: dict, level: int, min_slots=gearview.SLOTS) -> tuple:
    """``(slots, sets, filigrees, names not counted)`` for the worn set ``view``."""
    from ddoengine import gear
    gear_result = ex.e.gear
    procs = _procs(ev)
    labels = {slot: src for src, slot in ex.gear_slots.items() if src.startswith("Item: ") and not ex.is_augment(src)}
    augment_labels: dict = {}
    for src, slot in ex.gear_slots.items():
        parts = ex.augment_parts(src)
        if parts:
            augment_labels.setdefault((slot, *parts[1:]), src)
    slots, missed = [], []
    for slot in min_slots:
        rec = view["placed"].get(slot)
        if rec is None:
            if slot != "Quiver":
                slots.append({"slot": slot, "item": "", "min_level": 0, "known": True, "sockets": [], "lines": [], "sets": [],
                              "source": {"where": "", "pack": "", "raid": False}, "minor_artifact": False, "weapon": None})
            continue
        item = rec["item"] or {}
        name = rec["item_name"] or rec["entry"]["item"]
        at = "Ring1" if slot == "Ring2" and slot not in gear_result.slots else slot        # the engine's slot of a lone second ring
        lines, sockets = [], []
        if rec["item"]:
            source = labels.get(at) or gear._source(name, at)
            lines, lost = _item_lines(ex, data, rec, source, procs.get(name, set()))
            missed += [(text, name) for text in lost]
        for socket, i in gearview.sockets_of(rec) if rec["item"] else []:
            if i is None:
                sockets.append({"type": socket, "augment": "", "fits": True})
                continue
            aug = rec["augments"][i]
            aug_name = aug["name"] or aug["text"]
            sockets.append({"type": socket or "", "augment": aug_name, "fits": socket is not None and aug["def"] is not None})
            if aug["def"] is None or socket is None:
                why = "no socket of this item takes it" if aug["def"] is not None else "this augment is not in the game data"
                lines.append({"text": f"{aug_name}: {why}", "state": "inactive", "by": "", "stat": ""})
                continue
            src = augment_labels.get((at, socket, aug_name))
            found = ex.lines(src) if src else []
            for line in found:
                line["text"] = f"{aug_name}: {line['text']}"
            added = list(dict.fromkeys(gear._grants(aug["def"])))
            if added:
                what = f"{'an' if added[0][0] in 'AEIOU' else 'a'} {added[0]} augment socket" if len(added) == 1 else f"augment sockets: {texts.joined(added)}"
                lines.append({"text": f"{aug_name}: adds {what}", "state": "counted", "by": "", "stat": ""})
            if not found and not added:
                text = aug["def"].get("description") or aug_name
                line = _plain_line(aug_name, procs.get(name, set()), f"{aug_name}: {text}" if text != aug_name else aug_name)
                if not aug["def"].get("set_bonuses"):
                    lines.append(line)
                    if line["state"] == "not_counted":
                        missed.append((aug_name, name))
                else:
                    lines.append({"text": f"{aug_name}: adds a set piece", "state": "counted", "by": "", "stat": ""})
            lines += found
        worn = (gear_result.slots.get(at) or {}).get("sets") or []
        slots.append({"slot": slot, "item": name, "min_level": int(item.get("min_level") or 0), "known": rec["item"] is not None,
                      "sockets": sockets, "lines": lines, "sets": list(dict.fromkeys(worn)), "source": _source_of(name, item),
                      "minor_artifact": bool(item.get("minor_artifact")), "weapon": _weapon(item)})
    return slots, _sets(ex, data, gear_result), _filigrees(ex, data, view), missed


def _sets(ex: Explainer, data, gear_result) -> list:
    out = []
    for name, pieces in sorted(gear_result.set_counts.items()):
        sdef = data.sets.get(name)
        if not sdef:
            continue
        tiers = []
        for tier in sdef["tiers"]:
            active = tier["count"] <= pieces
            lines = ex.lines(f"Set: {name} ({tier['count']})") if active else []
            tiers.append({"count": tier["count"], "active": active, "text": _clip(tier.get("description")), "lines": lines})
        out.append({"name": name, "pieces": int(pieces), "tiers": tiers})
    return out


def _filigrees(ex: Explainer, data, view: dict) -> list:
    out = []
    for key, label, kind in (("filigrees", "Filigree", "weapon"), ("artifact_filigrees", "Artifact Filigree", "artifact")):
        rows = [f for r in view["records"] for f in r[key]]
        for n, f in enumerate(rows, 1):
            name = f["name"] or f["text"]
            lines = ex.lines(f"{label} {n}: {name}")
            if not lines:
                text = (data.filigrees.get(name) or {}).get("description") or name
                lines = [{"text": _clip(text), "state": "not_counted" if f["name"] else "inactive", "by": "", "stat": ""}]
            out.append({"kind": kind, "name": name, "rare": bool(f["rare"]), "lines": lines})
    return out
