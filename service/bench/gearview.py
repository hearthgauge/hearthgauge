"""The gear of a build as plain data: read it, check a change, patch only the changed blocks of the gear text, describe each line.

The engine reads the gear as text (``Build.gear_text``). An unchanged slot keeps its own lines, so sending back the received gear
prices the same text."""
from __future__ import annotations

import dataclasses

from ..errors import ServiceError
from . import texts

SLOTS = ("Helmet", "Goggles", "Necklace", "Trinket", "Cloak", "Belt", "Boots", "Gloves", "Bracers", "Ring1", "Ring2", "Armor",
         "Weapon1", "Weapon2", "Quiver")
FILIGREE_LIMITS = {"weapon": 10, "artifact": 5}
_FIL_KEYS = (("weapon_filigrees", "filigrees", "<Filigree>"), ("artifact_filigrees", "artifact_filigrees", "<ArtifactFiligree>"))
_LONE_RING = "bench_lone_ring2"


def seated(build, slots: dict):
    """``build`` remembering whether the only ring of ``slots`` is the second one. The gear text cannot say it and the engine reads a
    lone ring as the first, with the same figures, so :func:`read` puts it back."""
    raw = dict(build.raw or {})
    if "Ring2" in slots and "Ring1" not in slots:
        raw[_LONE_RING] = True
    elif not raw.pop(_LONE_RING, None):
        return build
    return dataclasses.replace(build, raw=raw)


def item_data(build):
    """The game data this build resolves against: the cache plus the items embedded in its file."""
    import copy

    from ddoengine import cache, gear
    data = gear._load_data(cache.load())
    embedded = (build.raw or {}).get("embedded_items") or {}
    if embedded:
        data = copy.copy(data)
        data.items = {**data.items, **embedded}
    return data


def read(build, data, set_name) -> dict:
    """The worn set ``set_name`` of the build's gear text: entries, their slot, their match records and the block of lines of each."""
    from ddoengine import gear
    lines = (build.gear_text or "").splitlines()
    entries = gear.parse(build.gear_text or "")
    names = gear.gear_sets(entries)
    chosen = set_name if set_name in names else (names[0] if names else None)
    mine = [e for e in entries if e["slot_header"] == chosen]
    index = gear._index_for(data).with_guess(None)
    records = [gear._match_entry(e, index, build.level) for e in mine]
    placed, _ = gear.place_items(records)
    if (build.raw or {}).get(_LONE_RING) and "Ring1" in placed and "Ring2" not in placed:
        placed["Ring2"] = placed.pop("Ring1")
    slot_of = {id(r): s for s, r in placed.items()}
    headers = [n + 1 for n, ln in enumerate(lines) if gear._HEADER_RE.match(ln)]
    starts = sorted([e["line"] for e in entries] + headers + [len(lines) + 1])
    blocks = []
    for r in records:
        start = r["entry"]["line"]
        end = next(s for s in starts if s > start)
        body = [ln for ln in lines[start - 1:end - 1] if not (gear._FIL_RE.match(ln) or gear._PLAIN_FIL_RE.match(ln))]
        blocks.append((slot_of.get(id(r)), r, body if r["entry"]["item"] else []))
    return {"set": chosen, "records": records, "placed": placed, "blocks": blocks, "data": data}


def sockets_of(rec) -> list:
    """Socket types of a matched item, each with the augment record in it (or None); augments that fit nowhere come last, socket None."""
    from ddoengine import gear
    rows = [[s["type"], None] for s in gear._item_aug_slots(rec["item"])]
    for a in rec["augments"]:                       # the sockets an augment in place adds, empty ones included
        if a["slot"] and a.get("def"):
            rows += [[t, None] for t in dict.fromkeys(gear._grants(a["def"]))]
    loose = []
    for i, a in enumerate(rec["augments"]):
        row = next((r for r in rows if r[0] == a["slot"] and r[1] is None), None) if a["slot"] else None
        if row is not None:
            row[1] = i
        elif a["slot"]:
            rows.append([a["slot"], i])
        else:
            loose.append([None, i])
    return rows + loose


def value_of(view: dict) -> dict:
    """``Gear`` of the contract from :func:`read`."""
    slots: dict = {}
    for slot, rec in view["placed"].items():
        entry = rec["entry"]
        levels = entry.get("augment_levels") or []
        augments = []
        for socket, i in sockets_of(rec):
            if i is None:
                augments.append(None)
                continue
            augments.append({"name": rec["augments"][i]["name"] or entry["augments"][i], "level": levels[i] if i < len(levels) else None,
                             "socket": socket})
        slots[slot] = {"item": rec["item_name"] or entry["item"], "augments": augments}
    out = {"slots": {s: slots[s] for s in SLOTS if s in slots}}
    for key, field, _ in _FIL_KEYS:
        out[key] = [{"name": f["name"] or f["text"], "rare": bool(f["rare"])} for r in view["records"] for f in r[field]]
    return out


def _bad(message: str, fix: str) -> ServiceError:
    return ServiceError("bad_request", message, fix)


def _check_name(value, forbidden: str = "{}\r\n") -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 200 or any(c in value for c in forbidden):
        raise _bad("a gear name is missing or holds characters that no game name has", "send names as the answer gave them")
    return value


def _augment(raw, slot: str, item: str, known: set, data):
    """One checked augment of a request, or None for an empty socket."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise _bad(f"an augment of {slot} must be an object or null", "send {name, level, socket}")
    name = _check_name(raw.get("name"))
    inline = {a["name"] for s in (data.items.get(item) or {}).get("augment_slots", []) for a in s.get("augments", [])}
    if name not in data.augments and name not in inline and name not in known:
        raise _bad(f"unknown augment {name!r} in {slot}", "pick an augment from the list")
    level, socket = raw.get("level"), raw.get("socket")
    if level is not None and (isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 100):
        raise _bad(f"augment level of {name!r} must be a whole number or null", "send the level as the answer gave it")
    if socket is not None:
        _check_name(socket, "{}[]\r\n")
    return {"name": name, "level": level, "socket": socket}


def check(value, original: dict, data) -> dict:
    """The request's ``Gear`` checked name by name against the game data (and the file's own items); raises ``bad_request``."""
    if not isinstance(value, dict) or not isinstance(value.get("slots"), dict):
        raise _bad("gear must hold a slots object", "send the gear in the shape the answer uses")
    from ddoengine import gear
    old_items = {v["item"] for v in original["slots"].values()}
    old_augments = {a["name"] for v in original["slots"].values() for a in v["augments"] if a}
    out: dict = {"slots": {}}
    for slot, row in value["slots"].items():
        if slot not in SLOTS:
            raise _bad(f"unknown slot {texts.shown(slot)}", f"use one of {list(SLOTS)}")
        if row is not None and not isinstance(row, dict):
            raise _bad(f"the slot {slot} must be an object or null", "send {item, augments}")
        if not row or not row.get("item"):
            continue
        name = _check_name(row["item"])
        if name not in data.items and name not in old_items:
            raise _bad(f"unknown item {name!r} in {slot}", "pick an item from the list")
        if name in data.items and slot not in gear._physical(data.items[name]):
            raise _bad(f"{name!r} cannot be worn in {slot}", "pick an item made for that slot")
        augments = row.get("augments") or []
        if not isinstance(augments, list) or len(augments) > 24:
            raise _bad(f"augments of {slot} must be a short list", "send one entry per socket")
        out["slots"][slot] = {"item": name, "augments": [_augment(a, slot, name, old_augments, data) for a in augments]}
    for key, _, _ in _FIL_KEYS:
        rows = value.get(key) or []
        if not isinstance(rows, list) or len(rows) > 20:
            raise _bad(f"{key} must be a list of at most 20 filigrees", "remove some filigrees")
        old = {f["name"] for f in original[key]}
        out[key] = []
        for f in rows:
            name = _check_name(f.get("name") if isinstance(f, dict) else None)
            if name not in data.filigrees and name not in old:
                raise _bad(f"unknown filigree {name!r}", "pick a filigree from the list")
            out[key].append({"name": name, "rare": bool(f.get("rare"))})
    return out


def _filled(row) -> list:
    return [(a["name"], a["level"], a["socket"]) for a in (row or {}).get("augments", []) if a]


def _block(row: dict) -> list:
    """Gear-text lines of one changed slot."""
    lines = ["{" + row["item"] + "}"]
    for a in row["augments"]:
        if a:
            lines.append("    {" + a["name"] + "}" + (f" [level {a['level']}]" if a["level"] is not None else "")
                         + (f" [slot {a['socket']}]" if a["socket"] else ""))
    return lines


def held(value: dict, data, level: int) -> tuple:
    """``(gear, notes)``: ``value`` with only the filigrees something worn can hold (sentient main hand, minor artifact, the limits
    of each and of both together), and one sentence for each thing left out. An item unknown to the game data is not judged."""
    from ddoengine.legal import gear_check
    items = {slot: data.items.get(row["item"]) for slot, row in value["slots"].items()}
    weapon, artifact = list(value["weapon_filigrees"]), list(value["artifact_filigrees"])
    notes: list = []

    def keep(rows: list, size: int, code: str, why: str) -> list:
        if len(rows) > size:
            notes.append(texts.say(code, why.format(n=len(rows) - size)))
        return rows[:size]

    main = items.get("Weapon1")
    if "Weapon1" not in items or (main is not None and not main.get("accepts_sentience")):
        weapon = keep(weapon, 0, "weapon_filigrees_no_carrier", "No weapon that can hold sentient filigrees is in the main hand: {n} weapon filigrees are not counted.")
    elif level < gear_check.SENTIENT_MIN_LEVEL:
        weapon = keep(weapon, 0, "weapon_filigrees_level", f"Sentient filigrees need character level {gear_check.SENTIENT_MIN_LEVEL}: "
                                 "{n} weapon filigrees are not counted.")
    weapon = keep(weapon, FILIGREE_LIMITS["weapon"], "weapon_filigrees_full", f"A sentient weapon holds {FILIGREE_LIMITS['weapon']} filigrees: "
                                                     "{n} more are not counted.")
    carriers = [int(i.get("min_level") or 0) for i in items.values() if i and i.get("minor_artifact")]
    if carriers:
        cap = gear_check.artifact_filigree_cap(max(carriers))
        artifact = keep(artifact, cap, "artifact_filigrees_full", f"The minor artifact worn holds {cap} filigrees: " "{n} more are not counted.")
    elif all(i is not None for i in items.values()):
        artifact = keep(artifact, 0, "artifact_filigrees_no_carrier", "No minor artifact is worn: {n} artifact filigrees are not counted.")
    artifact = keep(artifact, FILIGREE_LIMITS["artifact"], "artifact_filigrees_full", f"A minor artifact holds {FILIGREE_LIMITS['artifact']} filigrees at most: "
                                                           "{n} more are not counted.")
    total = gear_check.total_filigree_cap(level)
    if level >= gear_check.SENTIENT_MIN_LEVEL and len(weapon) + len(artifact) > total:
        why = f"At level {level} a character can wear {total} filigrees in all: " "{n} are not counted."
        notes.append(texts.say("filigrees_over_level_cap", why.format(n=len(weapon) + len(artifact) - total)))
        artifact = artifact[:max(0, total - len(weapon))]
        weapon = weapon[:total]
    return dict(value, weapon_filigrees=weapon, artifact_filigrees=artifact), notes


def apply(build, view: dict, original: dict, new: dict):
    """``build`` wearing ``new``: the same object when nothing changes, else a copy whose gear text holds the worn set only, with the
    changed blocks rewritten and every other block kept line for line. A changed gear is written with the filigrees :func:`held`
    keeps; an unchanged one is the file as it is."""
    old_slots, new_slots = original["slots"], new["slots"]
    changed = [s for s in SLOTS if (old_slots.get(s) or {}).get("item") != (new_slots.get(s) or {}).get("item")
               or _filled(old_slots.get(s)) != _filled(new_slots.get(s))]
    fil_changed = any(original[k] != new[k] for k, _, _ in _FIL_KEYS)
    if not changed and not fil_changed:
        return build
    new = held(new, view["data"], int(build.level or 36))[0]
    new_slots = new["slots"]
    kept = {slot: body for slot, _, body in view["blocks"] if slot}
    loose = [body for slot, _, body in view["blocks"] if not slot]          # cosmetic or unplaced lines stay as they are
    rewrite_all = any(r["entry"].get("declared_slot") for r in view["records"])     # "Slot: Item" lists cannot be patched line by line
    header = view["set"] if view["set"] is not None else ("Standard" if not view["records"] else None)
    lines = [f"[{header}]"] if header is not None else []
    for slot in SLOTS:
        if slot not in new_slots:
            continue
        if slot in changed or rewrite_all or slot not in kept:
            row = new_slots[slot] if slot in changed else original["slots"][slot]
            lines += _block(row)
        else:
            lines += kept[slot]
    for body in loose:
        lines += [ln for ln in body if not rewrite_all]
    for key, _, tag in _FIL_KEYS:
        lines += [tag + " {" + f["name"] + (" (Rare)" if f["rare"] else "") + "}" for f in new[key]]
    raw = dict(build.raw or {})
    if raw:
        raw["gear_sets"] = [header] if header is not None else []
        raw["gear_set"] = header
    return seated(dataclasses.replace(build, gear_text="\n".join(lines) + "\n", raw=raw), new_slots)
