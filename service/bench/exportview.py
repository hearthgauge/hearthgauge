"""View "export": the build as text with the present gear, what changed against the gear of the build and where it drops, a gear list
to follow in DDO Builder, and (:func:`ddobuild`, apart from the view) the ``.DDOBuild`` of the build (:mod:`writer`).

Nothing here computes a figure. Gear is written into an opened file by rewriting the changed ``EquippedGear`` entries only: an item
comes from the file itself when it already holds one of that name, else from the game data's ``.item`` file, and every other byte of
the upload is kept."""
from __future__ import annotations

import collections
import copy
import dataclasses
import re
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.parsers import expat

from ..errors import ServiceError
from . import conditions, gearview, itemfiles, source, state, texts

ROOT = Path(__file__).resolve().parent.parent.parent
ITEMS = ROOT / "data" / "ddobuilder" / "Output" / "DataFiles" / "Items"
SLOT_NAMES = {"Ring1": "First ring", "Ring2": "Second ring", "Weapon1": "Main hand", "Weapon2": "Off hand"}
_XML_TAGS = {"Weapon1": "MainHand", "Weapon2": "OffHand"}
_TYPED = ("Value", "Value2")          # the numbers a player types for some augments
_FIL_KINDS = (("weapon_filigrees", "Filigree", "Weapon filigrees"), ("artifact_filigrees", "ArtifactFiligree", "Artifact filigrees"))
NOTE = "Gear written by the Hearthgauge workbench. Figures are estimates for comparing versions of a build."


@dataclasses.dataclass
class Wanted:
    """The build of a request and the gear it asks for, on the gear set the site prices."""
    opened: object          # the build as read
    original: object        # ``opened`` with the character of the request (the same object when it changes nothing)
    build: object           # the build wearing the requested gear (``original`` when nothing changes)
    data: object
    view: dict              # ``gearview.read`` of the original
    before: dict            # ``Gear`` of the build
    after: dict             # ``Gear`` asked for
    cond: dict
    engine: str | None
    removed: frozenset      # weapon slots the request emptied
    left_out: list          # sentences for the filigrees of a changed gear that nothing worn can hold


def wanted(raw, request: dict) -> Wanted:
    """Read the build, the conditions and the gear of a request the way view "state" does."""
    from ddoengine import damage

    from . import _worn_set
    engine = request.get("engine")
    if engine is not None and (not isinstance(engine, str) or engine not in damage.ENGINES):
        raise ServiceError("bad_request", f"unknown fighting style {texts.shown(engine)}", "use a value of build.engine.choices")
    cond = conditions.normalise(request.get("conditions"))
    opened, build = source.load_request(raw, request)
    data = gearview.item_data(build)
    view = gearview.read(build, data, _worn_set(build, engine))
    before = gearview.value_of(view)
    after, changed, removed, left_out = before, build, frozenset(), []
    if request.get("gear") is not None:
        after = gearview.check(request["gear"], before, data)
        removed = frozenset(s for s in ("Weapon1", "Weapon2") if s in before["slots"] and s not in after["slots"])
        changed = gearview.apply(build, view, before, after)
        if changed is not build:
            left_out = gearview.held(after, data, int(build.level or 36))[1]
    return Wanted(opened, build, changed, data, view, before, after, cond, engine, removed, left_out)


# --------------------------------------------------------------------------- where things drop

def _clip(text, size: int = 200) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= size else text[: size - 3].rstrip() + "..."


def _listed(names: list, size: int = 4) -> str:
    names = list(dict.fromkeys(names))
    return texts.joined(names[:size]) + (f" (and {len(names) - size} more)" if len(names) > size else "")


def item_source(name: str, data) -> dict:
    """``{where, pack, raid}`` of an item."""
    from ddoengine import itemsources
    rec = itemsources.source_of(name)
    where = _clip(texts.drop_place((data.items.get(name) or {}).get("drop_location")))
    return {"where": where or "The game data does not say where it drops.", "pack": str(rec.get("pack") or ""), "raid": bool(rec.get("raid"))}


def augment_source(name: str, data) -> dict:
    """``{where, pack, raid}`` of an augment, from its description."""
    from ddoengine import itemsources
    adef = data.augments.get(name)
    out = {"where": "The game data does not say where it comes from.", "pack": "", "raid": False}
    if not adef:
        return out
    src = itemsources.augment_source(adef)
    alts = src["alts"]
    if src["kind"] == "drop" and alts:
        out["where"] = "Drops in " + _listed([a["quest"] + (" (rare chest)" if a["rare"] else "") for a in alts])
    elif src["kind"] == "recipe" and alts:
        out["where"] = "Crafted from drops of " + _listed([a["quest"] for a in alts])
    elif src["kind"] == "generic":
        out["where"] = "Random loot."
    elif src["kind"] == "event":
        out["where"] = "Festival or event reward."
    elif src["kind"] == "crafting":
        out["where"] = "Made by crafting or bought from a vendor; the game data does not say more."
    out["raid"] = bool(alts) and all(a["raid"] for a in alts)
    packs = [sorted(a["packs"]) for a in alts]
    if packs and len({tuple(p) for p in packs}) == 1:
        out["pack"] = ", ".join(packs[0])
    return out


def filigree_source(name: str, data) -> dict:
    """``{where, pack, raid}`` of a filigree; the game data only names its menu."""
    from ddoengine import itemsources
    fdef = data.filigrees.get(name)
    out = {"where": "The game data does not say where it drops.", "pack": "", "raid": False}
    if not fdef:
        return out
    src = itemsources.filigree_source(fdef)
    out["pack"], out["raid"] = str(src["pack"] or ""), bool(src["raid"])
    if src["raid"]:
        out["where"] = "Raid filigree."
    elif src["event"]:
        out["where"] = "Festival filigree."
    elif src["pack"]:
        out["where"] = f"Probably from the {src['pack']} pack (read from its group name)."
    elif src["menu"]:
        out["where"] = f"Listed in the group {src['menu']}; the game data has no drop place."
    return out


# --------------------------------------------------------------------------- changes and gear list

def _keys(row) -> collections.Counter:
    """``(name, chosen level)`` of the augments of a gear slot."""
    return collections.Counter((a["name"], a["level"]) for a in (row or {}).get("augments", []) if a)


def _filigree_name(f: dict) -> str:
    return f["name"] + (" (rare)" if f["rare"] else "")


def augment_detail(name: str, level, item: str, data, build_level: int, typed: dict | None = None) -> str:
    """What a player has to pick or type in DDO Builder for one augment: its level choice and its typed value; "" when nothing."""
    from ddoengine import gear
    record = data.items.get(item)
    inline = gear._inline_defs(record, name)
    adef = inline[0][0] if inline else data.augments.get(name) or {}
    values = adef.get("level_values") or []
    parts = []
    if adef.get("choose_level") and values:
        index = level if level is not None else gear._augment_value_index(adef, record, build_level)
        index = max(0, min(index, len(values) - 1))
        levels = adef.get("levels") or []
        second = adef.get("level_values2")
        value = f"{values[index]:g}" + (f" and {second[min(index, len(second) - 1)]:g}" if second else "")
        parts.append(f"level {int(levels[index]) if index < len(levels) else index + 1}, value {value}"
                     + ("" if level is not None else " (the build holds no choice, this one is assumed)"))
    if typed:
        parts.append("type the value " + " and ".join(typed[k] for k in _TYPED if k in typed))
    elif adef.get("enter_value"):
        parts.append("type your own value, none is known here")
    return "; ".join(parts)


def _origins(before: dict, after: dict) -> dict:
    """``{slot of the new gear: slot where the same item was worn before}``; an item that was not worn has no entry."""
    old = {s: r["item"] for s, r in before["slots"].items()}
    new = {s: r["item"] for s, r in after["slots"].items()}
    left: dict = collections.defaultdict(list)
    for slot in gearview.SLOTS:
        if slot in old and old[slot] != new.get(slot):
            left[old[slot]].append(slot)
    out = {}
    for slot in gearview.SLOTS:
        if slot in new:
            if old.get(slot) == new[slot]:
                out[slot] = slot
            elif left[new[slot]]:
                out[slot] = left[new[slot]].pop(0)
    return out


def _row(kind: str, slot: str, new: str = "", old: str = "", source_of_it: dict | None = None, moved: str = "", detail: str = "") -> dict:
    return {"kind": kind, "slot": slot, "new": new, "old": old, "from": moved, "detail": detail,
            **(source_of_it or {"where": "", "pack": "", "raid": False})}


def changes(before: dict, after: dict, data, build_level: int = 0, typed: dict | None = None) -> list:
    """One row per item, augment or filigree put on, moved or taken off; only a thing not worn before says where it comes from."""
    label = {slot: SLOT_NAMES.get(slot, slot) for slot in gearview.SLOTS}
    origin = _origins(before, after)
    used = set(origin.values())
    items, augments = [], []
    added: dict = {}         # slot -> augments the slot's item did not hold
    off: dict = {}           # slot -> augments that item no longer holds
    loose = [(name, slot) for slot, row in before["slots"].items() if slot not in used for name, _ in _keys(row).elements()]
    for slot in gearview.SLOTS:
        old, new = before["slots"].get(slot), after["slots"].get(slot)
        old_item, new_item = (old or {}).get("item", ""), (new or {}).get("item", "")
        if old_item != new_item:
            if slot in origin:
                items.append(_row("item", label[slot], new_item, old_item, moved=label[origin[slot]]))
            elif new_item:
                items.append(_row("item", label[slot], new_item, old_item, item_source(new_item, data)))
            elif slot not in used:
                items.append(_row("item", label[slot], old=old_item))
        if new:
            had = _keys(before["slots"].get(origin.get(slot)))
            added[slot] = list((_keys(new) - had).elements())
            off[slot] = had - _keys(new)

    def take(name: str, slot: str):
        """The slot an augment that is now in ``slot`` can come from: its own (another level), else one that gives it up."""
        for other in [slot] + [s for s in off if s != slot]:
            key = next((k for k in off[other].elements() if k[0] == name), None)
            if key:
                off[other] -= collections.Counter([key])
                return other
        for n, (held, other) in enumerate(loose):
            if held == name:
                del loose[n]
                return other
        return None

    def detail(slot: str, name: str, level) -> str:
        return augment_detail(name, level, after["slots"][slot]["item"], data, build_level,
                              ((typed or {}).get(slot) or {}).get(name))

    fresh = []
    for slot, keys in added.items():
        for name, level in keys:
            came = take(name, slot)
            if came is None:
                fresh.append((slot, name, level))
            elif came == slot:
                augments.append(_row("augment", label[slot], name, name, detail=detail(slot, name, level)))
            else:
                augments.append(_row("augment", label[slot], name, moved=label[came], detail=detail(slot, name, level)))
    for slot, name, level in fresh:
        replaced = next(off[slot].elements(), None)
        if replaced:
            off[slot] -= collections.Counter([replaced])
        augments.append(_row("augment", label[slot], name, replaced[0] if replaced else "", augment_source(name, data),
                             detail=detail(slot, name, level)))
    for slot, left in off.items():
        augments += [_row("augment", label[slot], old=name) for name, _ in left.elements()]

    out = items + augments
    held = {key: collections.Counter((f["name"], f["rare"]) for f in before[key]) for key, _, _ in _FIL_KINDS}
    wanted_now = {key: collections.Counter((f["name"], f["rare"]) for f in after[key]) for key, _, _ in _FIL_KINDS}
    gone = {key: held[key] - wanted_now[key] for key in held}
    for key, _, name_of_list in _FIL_KINDS:
        for name, rare in (wanted_now[key] - held[key]).elements():
            shown = _filigree_name({"name": name, "rare": rare})
            came = next((k for k in gone if k != key and gone[k][(name, rare)] > 0), None)
            if came:
                gone[came] -= collections.Counter([(name, rare)])
                out.append(_row("filigree", name_of_list, shown, moved=next(t for k, _, t in _FIL_KINDS if k == came)))
            else:
                out.append(_row("filigree", name_of_list, shown, source_of_it=filigree_source(name, data)))
    for key, _, name_of_list in _FIL_KINDS:
        out += [_row("filigree", name_of_list, old=_filigree_name({"name": n, "rare": r})) for n, r in gone[key].elements()]
    return out


def _change_line(c: dict) -> str:
    if not c["new"]:
        return f"{c['slot']}: take off {c['old']}"
    detail = f" [{c['detail']}]" if c["detail"] else ""
    instead = f" instead of {c['old']}" if c["old"] else ""
    if c["from"]:
        return f"{c['slot']}: move {c['new']}{detail} here from {c['from']}{instead}"
    if c["new"] == c["old"]:
        return f"{c['slot']}: keep {c['new']} and set it to{detail or ' its default'}"
    line = f"{c['slot']}: put in {c['new']}{detail}{instead}"
    extra = [c["where"].rstrip("."), f"pack: {c['pack']}" if c["pack"] else "", "raid" if c["raid"] else ""]
    return line + " (" + "; ".join(x for x in extra if x) + ")"


def gear_list(w: Wanted, typed: dict | None = None) -> str:
    """The whole gear, slot by slot, as a player enters it in DDO Builder."""
    if not w.after["slots"] and not w.before["slots"]:
        return "This build holds no gear.\n"
    origin = _origins(w.before, w.after)
    lines = [f"Gear set: {w.view['set']}", ""] if w.view["set"] else []
    for slot in gearview.SLOTS:
        row = w.after["slots"].get(slot)
        label = SLOT_NAMES.get(slot, slot)
        if not row:
            if w.before["slots"].get(slot) and slot not in origin.values():
                lines.append(f"{label}: nothing (take off {w.before['slots'][slot]['item']})")
            elif w.before["slots"].get(slot):
                lines.append(f"{label}: nothing ({w.before['slots'][slot]['item']} moves to another slot)")
            continue
        came = origin.get(slot)
        if came is None:
            mark = " [new]"
        elif came != slot:
            mark = f" [moved from {SLOT_NAMES.get(came, came)}]"
        else:
            mark = " [augments changed]" if _keys(w.before["slots"][slot]) != _keys(row) else ""
        level = int((w.data.items.get(row["item"]) or {}).get("min_level") or 0)
        lines.append(f"{label}: {row['item']}" + (f" (minimum level {level})" if level else "") + mark)
        for a in row["augments"]:
            if a:
                detail = augment_detail(a["name"], a["level"], row["item"], w.data, w.build.level,
                                        ((typed or {}).get(slot) or {}).get(a["name"]))
                lines.append(f"    {a['socket'] + ' socket' if a['socket'] else 'Augment'}: {a['name']}"
                             + (f" [{detail}]" if detail else ""))
    for key, _, label in _FIL_KINDS:
        if w.after[key]:
            lines += ["", f"{label}:"] + [f"    {n}. {_filigree_name(f)}" for n, f in enumerate(w.after[key], 1)]
    return "\n".join(lines) + "\n"


def build_text(build) -> str:
    """``ddoengine.export`` text of the build, without its internal notes and ids; "" when the build cannot be written."""
    from ddoengine import export
    try:
        text = export.to_buildtxt(build)
    except export.ExportError:
        return ""
    head, sep, rest = text.partition("\n## Notes\n")
    if not sep:
        return text
    cut = rest.find("\n## ")
    head = "\n".join(ln for ln in head.split("\n") if not ln.startswith("Id: ")).rstrip("\n")
    return f"{head}\n\n## Notes\n- {NOTE}\n" + (rest[cut:] if cut >= 0 else "")


def _current_stances(w: Wanted):
    """The build of the text: without the stances the build as opened offered and a changed one no longer does."""
    if w.build is w.opened or not w.build.stances:
        return w.build
    gone = state.offered_stances(w.opened) - state.offered_stances(w.build)
    kept = [s for s in w.build.stances if s not in gone]
    return w.build if kept == list(w.build.stances) else dataclasses.replace(w.build, stances=kept)


def export(raw, request: dict) -> dict:
    """The ``view: "export"`` document."""
    from ddoengine import score

    from ..rules import rules_block
    w = wanted(raw, request)
    spec = request.get("build") or {}
    if spec.get("kind") == "example":
        raw = source._examples()[str(spec.get("id"))].read_bytes()
    typed = typed_values(raw, w.original, w.view["set"], w.before, w.after, w.data)
    rows = changes(w.before, w.after, w.data, w.build.level, typed)
    listing = gear_list(w, typed)
    build = build_text(_current_stances(w))
    change_text = "".join(_change_line(c) + "\n" for c in rows) or "No change: this is the gear of the build.\n"
    warnings = list(w.left_out)
    own_file = spec.get("kind", "file") == "file"
    differs = ([] if own_file and w.original is w.opened else points_differ(w)) + (file_differs(w) if own_file else [])
    if any(d["code"] == "filigrees_not_written" for d in differs):
        warnings.append(texts.say("filigrees_not_written", "A downloaded .DDOBuild file does not hold the filigrees left out."))
    if not build:
        warnings.append(texts.say("no_build_text", "This build holds something the text format cannot write; the gear list is complete."))
    checked = rules_block(w.build)
    if any(c["severity"] == "error" for c in checked.get("checks", [])):
        warnings.append(texts.say("rules_broken",
                                  "Some rules of the game are broken with this gear or build: see the Rules tab before you follow it."))
    text = f"CHANGES\n{change_text}\nGEAR\n{listing}" + (f"\nBUILD\n{build}" if build else "")
    return {"kind": "bench-export", "schema": 1, "engine_version": score.engine_version(), "text": text, "build_text": build,
            "gear_text": listing, "changes": rows, "warnings": warnings, "warning_codes": texts.codes(warnings),
            "file_differs": differs}


# --------------------------------------------------------------------------- writing the .DDOBuild

@dataclasses.dataclass
class _Node:
    tag: str
    start: int
    end: int = 0
    close: int = 0          # where the end tag starts
    children: list = dataclasses.field(default_factory=list)

    def all(self, tag: str) -> list:
        return [c for c in self.children if c.tag == tag]


def _spans(raw: bytes) -> _Node:
    """The element tree of ``raw`` with the byte span of every element. ``raw`` has already been checked by the importer."""
    parser = expat.ParserCreate()
    root = _Node("", 0)
    stack = [root]

    def start(tag, _attrs):
        node = _Node(tag, parser.CurrentByteIndex)
        stack[-1].children.append(node)
        stack.append(node)

    def end(_tag):
        node = stack.pop()
        at = parser.CurrentByteIndex
        first = raw.index(b">", node.start) + 1
        if raw[first - 2:first] == b"/>":
            node.close = node.end = first
        else:
            node.close, node.end = at, raw.index(b">", at) + 1

    parser.StartElementHandler, parser.EndElementHandler = start, end
    parser.Parse(raw, True)
    return root.children[0]


def _element(raw: bytes, node: _Node) -> ET.Element:
    return ET.fromstring(raw[node.start:node.end])


def _matched(el: ET.Element, data) -> str:
    """The game-data name of a gear element of a file, as the importer and the gear reader name it."""
    from ddoengine import ddobuild_import, gear
    name = ddobuild_import._clean_name((el.findtext("Name") or "").strip())
    return gear.match_item(name, data)[0] or name


def _refuse(why: str) -> ServiceError:
    return ServiceError("unsupported_engine", f"This gear cannot be written into a DDO Builder file: {why}.",
                        "Follow the gear list on this page in DDO Builder instead.")


def _from_data(name: str, data) -> ET.Element:
    stem = (data.items.get(name) or {}).get("file") or name
    path = ITEMS / f"{stem}.item"
    if Path(stem).name == stem and path.is_file():
        for el in ET.parse(path).getroot().findall("Item"):
            if (el.findtext("Name") or "").strip() == name:
                return el
    el = itemfiles.element(name)          # a release holds no item files, only the bundle made from them
    if el is None:
        raise _refuse(f"this site holds no full copy of {name}")
    return el


def _set_child(el: ET.Element, tag: str, value) -> None:
    child = el.find(tag)
    if value is None:
        if child is not None:
            el.remove(child)
        return
    if child is None:
        child = ET.SubElement(el, tag)
    child.text = str(value)


def _values_of(item) -> dict:
    """``{augment name: {"Value": typed, ...}}`` of a gear element: DDO Builder keeps the numbers the player typed for some augments."""
    if item is None:
        return {}
    out = {}
    for s in item.findall("ItemAugment"):
        typed = {tag: s.findtext(tag) for tag in _TYPED if s.findtext(tag) is not None}
        if typed:
            out[(s.findtext("SelectedAugment") or "").strip()] = typed
    return out


def _file_gear(raw: bytes, original, set_name, before: dict, data) -> tuple:
    """``(gear set node, the other sets, {slot: node of the item worn}, {item name: element})`` of the set ``set_name`` of the file.
    Raises when the file does not hold that set."""
    info = original.raw or {}
    try:
        life = _spans(raw).all("Character")[0].all("Life")[info["life_index"]]
        sets = life.all("Build")[info["build_index"]].all("EquippedGear")
        gear_set = sets[info["gear_sets"].index(set_name if set_name is not None else info.get("gear_set"))]   # None: an empty set
    except (KeyError, IndexError, ValueError, expat.ExpatError):
        raise _refuse("the gear set the site uses is not found in the file") from None
    pool: dict = {}         # an item of that name already in the file is the best copy to reuse, the priced set first
    worn = []
    for s in [gear_set] + sets:
        for child in s.children:
            if child.tag not in ("Name", "Filigree", "ArtifactFiligree", "NumFiligrees") and not child.tag.startswith("Snapshot") \
                    and any(c.tag == "Name" for c in child.children):
                el = _element(raw, child)
                name = _matched(el, data)
                pool.setdefault(name, el)
                if s is gear_set:
                    worn.append((child, name))
    nodes: dict = {}
    taken: set = set()
    for same_tag in (True, False):
        for slot in gearview.SLOTS:
            item = (before["slots"].get(slot) or {}).get("item")
            if not item or slot in nodes:
                continue
            node = next((c for c, name in worn if name == item and c.start not in taken
                         and (not same_tag or c.tag == _XML_TAGS.get(slot, slot))), None)
            if node is not None:
                nodes[slot] = node
                taken.add(node.start)
    return gear_set, sets, nodes, pool


def _typed_of(raw: bytes, file_gear: tuple, before: dict, after: dict) -> dict:
    _, _, nodes, pool = file_gear
    out = {}
    for slot, row in after["slots"].items():
        same = (before["slots"].get(slot) or {}).get("item") == row["item"]
        el = _element(raw, nodes[slot]) if same and slot in nodes else pool.get(row["item"])
        held = {a["name"] for a in row["augments"] if a}
        out[slot] = {name: value for name, value in _values_of(el).items() if name in held}
    return out


def typed_values(raw, original, set_name, before: dict, after: dict, data) -> dict:
    """``{slot: {augment: typed values}}`` of the gear ``after``, taken from the item's own copy in the file; {} without a
    ``.DDOBuild``. The values follow the item when it changes slot."""
    if not raw or "life_index" not in (original.raw or {}):
        return {}
    try:
        return _typed_of(raw, _file_gear(raw, original, set_name, before, data), before, after)
    except ServiceError:
        return {}


def _fill_augments(item: ET.Element, row: dict, data) -> None:
    """Select the requested augments in the sockets of a gear element; refuses one that no socket of it can hold."""
    from ddoengine import gear
    typed = _values_of(item)          # of the copy the item comes from: the values belong to the item, not to the slot
    sockets = item.findall("ItemAugment")
    was_in = {(s.findtext("SelectedAugment") or "").strip(): (s.findtext("Type") or "").strip() for s in sockets}
    for s in sockets:
        for tag in ("SelectedAugment", "SelectedLevelIndex", *_TYPED):
            _set_child(s, tag, None)
    wanted_augments = [a for a in row["augments"] if a]
    granted = set()
    for a in wanted_augments:          # the item's own choices are not among the game's augments
        for adef in [data.augments.get(a["name"]) or {}] + [d for d, _, _ in gear._inline_defs(data.items.get(row["item"]), a["name"])]:
            granted.update(t.lower() for t in gear._grants(adef))
    dynamic = {t.lower() for t in gear.DYNAMIC_SLOTS} | {t.lower() for t in gear.REAPER_SLOT.values()}
    free = list(sockets)
    for a in wanted_augments:
        types = [a["socket"]] if a["socket"] else list((data.augments.get(a["name"]) or {}).get("type") or ())
        if not types and a["name"] in was_in:          # an augment the game data no longer has stays where the file has it
            types = [was_in[a["name"]]]
        socket = next((s for kind in types for s in free if (s.findtext("Type") or "").strip().lower() == kind.lower()), None)
        if socket is None:
            kind = next((t for t in types if t.lower() in granted | dynamic), None)
            if kind is None:
                raise _refuse(f"{a['name']} fits no socket of {row['item']}")
            socket = ET.SubElement(item, "ItemAugment")
            ET.SubElement(socket, "Type").text = kind
        else:
            free.remove(socket)
        _set_child(socket, "SelectedAugment", itemfiles.augment_spelling(a["name"], socket.findtext("Type")))
        _set_child(socket, "SelectedLevelIndex", a["level"])
        for tag, value in typed.get(a["name"], {}).items():
            _set_child(socket, tag, value)


def _xml(el: ET.Element, level: int, newline: bytes) -> bytes:
    el = copy.deepcopy(el)
    el.tail = None
    ET.indent(el, space="  ", level=level)
    return ET.tostring(el, encoding="unicode").encode("utf-8").replace(b"\r\n", b"\n").replace(b"\n", newline)


def _indent_of(raw: bytes, at: int) -> bytes:
    head = raw[raw.rfind(b"\n", 0, at) + 1:at]
    return head if not head.strip() else b""


def _priced(w: Wanted) -> dict:
    """The gear of a changed build as it is priced: without the filigrees nothing worn can hold, so that the file read again gives
    the same figures."""
    return gearview.held(w.after, w.data, int(w.original.level or 36))[0]


def _written(w: Wanted) -> dict:
    """The gear a downloaded file holds: what is counted, and with an empty main hand its weapon filigrees too, which the format
    keeps on the gear set and not on the weapon."""
    priced = _priced(w)
    if "Weapon1" not in w.after["slots"]:
        priced = dict(priced, weapon_filigrees=w.after["weapon_filigrees"])
    return priced


def points_differ(w: Wanted) -> list:
    """DDO Builder gives build points by the past lives of the file: said when it will not keep the number shown here."""
    from . import writer
    b = w.original
    if not b.point_buy or b.point_buy == (there := writer.builder_points(b, True, w.data)) or there is None \
            or b.point_buy == writer.builder_points(b, False, w.data):
        return []
    return [{"code": "build_points_recounted", "names": [], "text": f"DDO Builder counts build points from the past lives in the file: it will "
             f"give {there} instead of {b.point_buy}. Add the past lives, or choose {there} points."}]


def file_differs(w: Wanted) -> list:
    """What a downloaded file of a changed gear cannot hold as the page shows it: ``[{code, text, names}]``."""
    if w.build is w.original:
        return []
    out = []

    def add(code: str, text: str, names: list = ()) -> None:
        out.append({"code": code, "text": text, "names": list(names)})

    written = _written(w)
    for key, _, label in _FIL_KINDS:
        lost = collections.Counter(map(_filigree_name, w.after[key])) - collections.Counter(map(_filigree_name, written[key]))
        if lost:
            add("filigrees_not_written", f"{label} the file does not hold, because nothing worn can hold them.", list(lost.elements()))
    if "Weapon1" in w.removed:
        add("main_hand_empty", "The file cannot say that the main hand is empty on purpose: opened again, a stand-in weapon may be "
                               "assumed and the figure is then higher.")
        if written["weapon_filigrees"]:
            add("filigrees_kept_counted", "The weapon filigrees stay in the file; opened again they are counted, weapon or not.",
                [_filigree_name(f) for f in written["weapon_filigrees"]])
    if "Weapon2" in w.removed:
        add("off_hand_empty", "The file cannot say that the off hand is empty on purpose: a build that fights with two weapons may be "
                              "assumed to hold a second one when it is opened again.")
    return out


def _splice(raw: bytes, w: Wanted) -> bytes:
    """``raw`` with the changed entries of the priced gear set rewritten, holding the filigrees of :func:`_written`."""
    gear_set, _, worn, pool = _file_gear(raw, w.original, w.view["set"], w.before, w.data)
    newline = b"\r\n" if b"\r\n" in raw else b"\n"
    edits: list = []        # (start, end, new bytes), never overlapping
    inserts: list = []      # elements to add to the gear set

    def replace(node: _Node, el) -> None:
        if el is None:
            start = raw.rfind(b"\n", 0, node.start) + 1 if _indent_of(raw, node.start) else node.start
            end = node.end + len(newline) if raw[node.end:node.end + len(newline)] == newline else node.end
            edits.append((start, end, b""))
        else:
            level = len(_indent_of(raw, node.start)) // 2
            edits.append((node.start, node.end, _xml(el, level, newline)))

    used: set = {node.start for node in worn.values()}
    for slot in gearview.SLOTS:
        old, new = w.before["slots"].get(slot), w.after["slots"].get(slot)
        if (old or {}).get("item") == (new or {}).get("item") and gearview._filled(old) == gearview._filled(new):
            continue
        tag, node = _XML_TAGS.get(slot, slot), None
        if old:
            node = worn.get(slot)
            if node is None:
                raise _refuse(f"{old['item']} is not found in the file")
        el = None
        if new:
            if old and old["item"] == new["item"]:
                el = _element(raw, node)
            elif new["item"] in pool:
                el = copy.deepcopy(pool[new["item"]])
            else:
                el = copy.deepcopy(_from_data(new["item"], w.data))
            el.tag = tag
            _fill_augments(el, new, w.data)
        if node is not None and node.tag == tag:
            replace(node, el)
        else:
            if node is not None:
                replace(node, None)
            empty = next((c for c in gear_set.all(tag) if c.start not in used), None)
            if empty is not None and el is not None:
                used.add(empty.start)
                replace(empty, el)
            elif el is not None:
                inserts.append(el)
    priced = _written(w)
    for key, tag, _ in _FIL_KINDS:
        if w.before[key] == priced[key]:
            continue
        nodes = gear_set.all(tag)
        total = max(len(nodes), len(priced[key]))
        rows = []
        for n in range(total):
            el = ET.Element(tag)
            f = priced[key][n] if n < len(priced[key]) else None
            ET.SubElement(el, "Name").text = f["name"] if f else None
            if f and f["rare"]:
                ET.SubElement(el, "Rare")
            rows.append(el)
        for node, el in zip(nodes, rows):
            replace(node, el)
        inserts += rows[len(nodes):]
        if tag == "Filigree":
            count = gear_set.all("NumFiligrees")
            el = ET.Element("NumFiligrees")
            el.text = str(total)
            if count:
                replace(count[0], el)
            else:
                inserts.append(el)
    if inserts:
        base = _indent_of(raw, gear_set.start)
        level = len(base) // 2 + 1
        at = raw.rfind(b"\n", 0, gear_set.close) + 1 if _indent_of(raw, gear_set.close) else gear_set.close
        edits.append((at, at, b"".join(base + b"  " + _xml(el, level, newline) + newline for el in inserts)))
    out = raw
    for start, end, new in sorted(edits, reverse=True):
        out = out[:start] + new + out[end:]
    return out


def _worn(value: dict) -> tuple:
    """What a gear holds, for comparison: items, augments by name, filigrees."""
    return ({s: (r["item"], sorted((n, -1 if lv is None else lv) for n, lv in _keys(r).elements())) for s, r in value["slots"].items()},
            [sorted((f["name"], f["rare"]) for f in value[key]) for key, _, _ in _FIL_KINDS])


def _figures(doc: dict) -> tuple:
    return ([(f["key"], f["value"]) for f in doc["figures"]], {k: s["value"] for k, s in doc["stats"].items()},
            [(r["key"], r["ehp"]) for r in doc["defence"]["rows"]])


def file_name(raw: bytes, request: dict | None = None) -> str:
    """A name for the download that any system takes: ``<build name>-workbench.DDOBuild``, ASCII letters, digits and dashes."""
    build = source.load_request(raw, request)[1] if request else source.load(raw, None)
    stem = re.sub(r"[^A-Za-z0-9]+", "-", build.name or "").strip("-")[:40].strip("-")
    return f"{stem or 'build'}-workbench.DDOBuild"


def ddobuild(raw: bytes, request: dict) -> bytes:
    """The ``.DDOBuild`` of the build of ``request``, with its character and its gear (:mod:`writer`): an uploaded or example file
    edited where it changed, else a complete file. Raises ``ServiceError`` (``unsupported_engine``) when it cannot be written
    faithfully.

    The check is the engine's own reading of the file. Checked in DDO Builder 2.0.0.88 itself on 2026-12-25: changed gear, another
    life or gear set of the file, and complete files (docs/bench.md, view "ddobuild")."""
    from . import writer
    spec = request.get("build") or {"kind": "file"}
    opened = None
    if spec.get("kind", "file") == "file" and raw and raw.lstrip(b"\xef\xbb\xbf \t\r\n").startswith((b"<", b"\xff\xfe", b"\xfe\xff")):
        opened = raw
    elif spec.get("kind") == "example":
        path = source._examples().get(str(spec.get("id")))
        opened = path.read_bytes() if path and path.suffix.lower() == ".ddobuild" else None
    return writer.write(opened, wanted(raw, request), request)
