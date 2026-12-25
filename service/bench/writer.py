"""The ``.DDOBuild`` of a whole character: :func:`write` gives the file of a request's build, gear included.

An opened file is edited in place: only the parts the character or the gear changed are rewritten, so the other lives, builds,
gear sets, elements and comments stay byte for byte. A library or new build gets a complete file. Either way the result is read
back with the site's own importer and has to give the same character and the same figures before it is returned.

The blocks follow what DDO Builder writes, and what it refuses a file without (the ``as_builder_writes`` lists of the sample
generator, ``tests/engine/fixtures/synthetic-samples/generate.py``)."""
from __future__ import annotations

import collections
import contextlib
import dataclasses
import re
from xml.etree import ElementTree as ET

from ..errors import ServiceError
from . import exportview, gearview, itemfiles, texts

ABILITIES = ("Strength", "Dexterity", "Constitution", "Intelligence", "Wisdom", "Charisma")
SHORT = dict(zip(ABILITIES, ("Str", "Dex", "Con", "Int", "Wis", "Cha")))
SKILL_TOMES = ("Balance", "Bluff", "Concentration", "Diplomacy", "DisableDevice", "Haggle", "Heal", "Hide", "Intimidate", "Jump", "Listen",
               "MoveSilently", "OpenLock", "Perform", "Repair", "Search", "SpellCraft", "Spot", "Swim", "Tumble", "UMD")
NO_TREE = "No selection"
REAPER_TREES = ("Dire Thaumaturge", "Dread Adversary", "Grim Barricade")
#: kind of the character -> (block of the file, places DDO Builder shows, tag of the shown list)
TREE_BLOCKS = {"enhancements": ("EnhancementSpendInTree", 7, "Enhancement_SelectedTrees"),
               "reaper": ("ReaperSpendInTree", 3, "Reaper_SelectedTrees"),
               "destinies": ("DestinySpendInTree", 4, "Destiny_SelectedTrees")}
#: trees whose DDO Builder file is past version 1 (2026-12-25), for a release without the tree files
NEWER_TREES = {"Henshin Mystic": "2", "Ninja Spy": "2", "Shintao": "2", "Tabaxi": "2"}
UNLOCKS = ("UniversalTree", "EpicDestinyTree", "Favor")
NOTE = "Written by the Hearthgauge workbench. Figures are estimates for comparing versions of a build."
HEROIC = 20
#: what a build of the library holds that the importer reads from no file: its spell list and the rotation written for its page
NOT_HELD = ("spells_text", "rotation_text", "id")


def _refuse(why: str, fix: str = "Change that in the workbench, then download again.") -> ServiceError:
    return ServiceError("unsupported_engine", f"This build cannot be written into a DDO Builder file: {why}.", fix)


# --------------------------------------------------------------------------- what the file has to say

def tree_version(name: str, data) -> str:
    """The version DDO Builder's tree file gives ("1" when it gives none)."""
    from ddoengine import cache
    path = cache.DATA_DIR / "EnhancementTrees" / str((data.trees.get(name) or {}).get("file") or "")
    if not path.is_file():
        return NEWER_TREES.get(name, "1")
    found = re.search(r"<Version>\s*(\d+)\s*</Version>", path.read_text(encoding="utf-8"))
    return found.group(1) if found else "1"


def _max_times(name: str, data) -> int:
    from ddoengine import buildmodel
    return int((data.feats.get(name) or {}).get("max_times") or buildmodel.PAST_LIFE_MAX)


def _known_feat(feat: dict, data) -> bool:
    return feat.get("name") in data.feats and not feat.get("unresolved")


def _tree_unlock(tree: str, kind: str, data) -> str | None:
    """The special feat that opens a destiny or a universal tree in DDO Builder."""
    name = tree if kind == "destiny" else f"{tree} Tree" if kind == "universal" else None
    return name if name in data.feats else None


def _special(build, data) -> tuple:
    """``(character, life, favor)`` counts of the special feats of a build: past lives, tomes, unlocks, favor."""
    from ddoengine import buildmodel
    from .character import COUNTERS
    character, life, favor = collections.Counter(buildmodel.past_life_feats(build, data)), collections.Counter(), collections.Counter()
    for f in build.feats or []:
        if f.get("special") and not f.get("level") and _known_feat(f, data):
            acquire = data.feats[f["name"]].get("acquire")
            {"UniversalTree": life, "Favor": favor}.get(acquire, character)[f["name"]] += 1
    for key, name in COUNTERS.items():              # a build may state the tome without holding the feat that carries it
        want = min(int((build.tomes or {}).get(key) or 0), _max_times(name, data))
        if want > character[name]:
            character[name] = want
    return character, life, favor


def _needed_unlocks(build, data) -> list:
    """The unlock feats of the trees the build spends in."""
    rows = [(e["tree"], (data.trees.get(e["tree"]) or {}).get("kind", "class")) for e in [*build.enhancements, *build.destinies]]
    return list(dict.fromkeys(u for u in (_tree_unlock(t, k, data) for t, k in rows) if u))


def builder_points(build, champion: bool, data) -> int | None:
    """The build points DDO Builder gives the character whatever the file says (``Build::DetermineBuildPoints``): by the number of heroic and
    racial past lives, and with none of them the second pool when the file carries the ``Champion`` flag."""
    pools = (data.races.get(build.race) or {}).get("build_points") or []
    lives = sum(int(n or 0) for g in ("class", "race") for n in ((build.past_lives or {}).get(g) or {}).values())
    at = min(lives + 1, 3) if lives else int(champion)
    return pools[at] if at < len(pools) else None


def _champion(build, data) -> bool:
    """Whether the file needs the flag: the second pool of a race with no past life."""
    return bool(build.point_buy) and builder_points(build, False, data) != build.point_buy == builder_points(build, True, data)


def _picks(entries: list, data) -> list:
    """``entries`` with a choice left unsaid filled in when another bought rank needs one named choice of it (DDO Builder drops both else)."""
    held = {(e.get("internal"), e.get("selection")) for e in entries}
    needed = {}
    for e in entries:
        item = next((i for i in (data.trees.get(e["tree"]) or {}).get("items") or () if i["internal"] == e.get("internal")), {})
        choice = next((s for s in item.get("selections") or () if s["name"] == e.get("selection")), {})
        for part in (item, choice):
            for rule in (part.get("requirements") or {}).get("all") or ():
                if rule.get("type") == "Enhancement" and len(rule.get("item") or ()) == 2:
                    needed[rule["item"][0]] = rule["item"][1]
    return [dict(e, selection=needed[e["internal"]]) if not e.get("selection") and (e.get("internal"), None) in held and e.get("internal") in needed
            else e for e in entries]


def _check_writable(build) -> None:
    """Refuse, in the player's words, what the format has no way to hold."""
    if not build.race:
        raise _refuse("no race is chosen", "Choose a race, then download again.")
    if not build.alignment:
        raise _refuse("no alignment is chosen", "Choose an alignment, then download again.")
    if build.base_stats is None:
        raise _refuse("the starting ability scores are not set", "Set the six scores, then download again.")
    if any(not 8 <= v <= 18 for v in build.base_stats.values()):
        raise _refuse("a starting score is outside 8 to 18", "Put the starting scores back between 8 and 18.")
    ups = {int(k) for k in build.ability_level_ups or {}}
    missing = [n for n in range(4, int(build.level) + 1, 4) if n not in ups]
    if missing:
        raise _refuse(f"no ability is raised at level {missing[0]}", f"Choose the ability raised at level {missing[0]}, then download again.")
    if any(n % 4 or n > build.level for n in ups):
        raise _refuse("an ability is raised at a level that gives no raise", "Keep raises on levels 4, 8, 12 and so on.")


def _left_out(build, data) -> list:
    """What a complete file does not hold because the game data has no such name."""
    out = [f"{f['name']} (feat)" for f in build.feats or [] if not _known_feat(f, data)]
    out += [f"{e.get('item')} in {e.get('tree')}" for e in [*build.enhancements, *build.destinies, *build.reaper] if e.get("unresolved")]
    return out


def _points_of(grid: dict, level: int) -> list:
    """``[(skill, points)]`` of one heroic level of a skill grid."""
    out = []
    for skill in sorted(grid):
        row = grid[skill] or ()
        points = int(round(float(row[level - 1] or 0))) if len(row) >= level else 0
        if points:
            out.append((skill, points))
    return out


def _assumed_grid(build, data) -> dict:
    """The skill points of a build that states none, spent as the figure assumes them: maximum ranks in the skills that count."""
    from ddoengine.stats.consts import SKILL_ABILITY, SPELL_POWER_SKILL
    skills = sorted((set(SPELL_POWER_SKILL.values()) | {"Spellcraft", "Intimidate"}) & set(SKILL_ABILITY))
    levels = min(HEROIC, len(build.classes_by_level or []))
    grid = {}
    for skill in skills:
        row = []
        for n in range(levels):
            own = (data.classes.get(build.classes_by_level[n]) or {}).get("class_skills")
            mine = own is None or skill in own or (skill == "Spellcraft" and "Spell Craft" in own)
            row.append((4 if n == 0 else 1) * (1 if mine else 2))
        grid[skill] = row
    return grid


def _class_of(build, level: int) -> str:
    if level <= HEROIC:
        classes = build.classes_by_level or []
        return (classes[level - 1] if level <= len(classes) else "") or "Unknown"
    return "Epic" if level <= 30 else "Legendary"


def _skill_points(build, level: int, data) -> int:
    from ddoengine import legal
    if level > min(HEROIC, len(build.classes_by_level or [])):
        return 0
    try:
        return max(0, int(legal.skill_points_at(build, level, data=data)))
    except (KeyError, ValueError, IndexError):
        return 0


def _chosen(build, data) -> list:
    """The feats a player picked in a slot, each with the level and the slot kind a file has to name."""
    out = []
    for f in build.feats or []:
        if f.get("special") and not f.get("level") or not _known_feat(f, data):
            continue
        level = max(1, int(f.get("level") or 1))
        slot = f.get("slot") or ("Standard" if level <= HEROIC else "Epic Feat" if level <= 30 else "Legendary Feat")
        out.append({"level": level, "name": f["name"], "slot": slot})
    return out


# --------------------------------------------------------------------------- blocks

def _el(tag: str, text=None, children=()) -> ET.Element:
    el = ET.Element(tag)
    if text is not None:
        el.text = str(text)
    el.extend(children)
    return el


def _feat_el(name: str, kind: str, level: int) -> ET.Element:
    if kind == "Alter Dark Gift":                       # DDO Builder tells the second gift from the first by a space at the end of its name
        name = name.rstrip() + " "
    return _el("TrainedFeat", children=[_el("FeatName", name), _el("Type", kind), _el("LevelTrainedAt", level)])


def _skill_els(points: list) -> list:
    return [_el("TrainedSkill", children=[_el("Skill", skill)]) for skill, n in points for _ in range(n)]


def _entry_el(entry: dict) -> ET.Element:
    el = _el("TrainedEnhancement", children=[_el("EnhancementName", entry.get("internal") or entry.get("item"))])
    if entry.get("selection"):
        spelled = itemfiles.spellings()["selection"].get(entry.get("internal")) or {}
        el.append(_el("Selection", spelled.get(entry["selection"], entry["selection"])))
    el.append(_el("Ranks", entry.get("ranks") or 0))
    return el


def _tree_el(tag: str, tree: str, entries: list, data) -> ET.Element:
    order = {it["internal"]: (it.get("tier") or 0, n) for n, it in enumerate((data.trees.get(tree) or {}).get("items") or ())}
    rows = sorted(entries, key=lambda e: order.get(e.get("internal"), (99, 0)))
    return _el(tag, children=[_el("TreeName", tree), _el("TreeVersion", tree_version(tree, data)), *map(_entry_el, rows)])


def _level_el(build, level: int, feats: list, data) -> ET.Element:
    grid = (build.raw or {}).get("skills_grid") or {}
    points = _points_of(grid, level) if level <= HEROIC else []
    el = _el("LevelTraining", children=[_el("Class", _class_of(build, level)), _el("SkillPointsAvailable", _skill_points(build, level, data)),
                                        _el("SkillPointsSpent", sum(n for _, n in points)), *_skill_els(points)])
    el.extend(_feat_el(f["name"], f["slot"], f["level"] - 1) for f in feats)
    return el


def _shown(kind: str, build, before: list, data) -> list:
    """The trees DDO Builder shows, in their places: the ones shown before stay where they are while there is room."""
    used = list(dict.fromkeys(e["tree"] for e in getattr(build, kind)))
    places = TREE_BLOCKS[kind][1]
    if kind == "reaper":
        return list(REAPER_TREES)
    racial = [build.race] if kind == "enhancements" and build.race in data.trees else []
    old = [t for t in before if t != NO_TREE and t in data.trees
           and not (kind == "enhancements" and data.trees[t].get("kind") == "racial")]
    keep = [t for t in dict.fromkeys(old) if t not in racial]
    new = [t for t in used if t not in keep and t not in racial]
    while len(racial) + len(keep) + len(new) > places and any(t not in used for t in keep):
        keep.remove([t for t in keep if t not in used][-1])
    names = (racial + keep + new)[:places]
    return names + [NO_TREE] * (places - len(names))


def _shown_el(kind: str, build, before: list, data) -> ET.Element:
    el = _el(TREE_BLOCKS[kind][2], children=[_el("TreeName", n) for n in _shown(kind, build, before, data)])
    tier5 = next((e["tree"] for e in getattr(build, kind) if e.get("tier") == 5), None)
    if tier5 and kind != "reaper":
        el.append(_el("Tier5Tree", tier5))
    return el


def _add_sockets(item: ET.Element, row: dict, data) -> None:
    """Sockets for the augments a library build names that its item does not show (a crafted item): the file holds the item's own
    copy, so it holds them too."""
    free = [(s.findtext("Type") or "").strip().lower() for s in item.findall("ItemAugment")]
    for a in row["augments"]:
        if not a:
            continue
        types = [a["socket"]] if a["socket"] else list((data.augments.get(a["name"]) or {}).get("type") or ())
        found = next((t.lower() for t in types if t.lower() in free), None)
        if found:
            free.remove(found)
        elif types:
            item.append(_el("ItemAugment", children=[_el("Type", types[0])]))


def _item_el(slot: str, row: dict, data) -> ET.Element:
    el = exportview._from_data(row["item"], data)
    el = ET.fromstring(ET.tostring(el))
    el.tag = exportview._XML_TAGS.get(slot, slot)
    _add_sockets(el, row, data)
    exportview._fill_augments(el, row, data)
    return el


def _filigree_els(tag: str, rows: list) -> list:
    return [_el(tag, children=[_el("Name", f["name"])] + ([_el("Rare")] if f["rare"] else [])) for f in rows]


def _gear_el(set_name: str, gear: dict, data) -> ET.Element:
    el = _el("EquippedGear", children=[_el("Name", set_name)])
    el.extend([_item_el(slot, gear["slots"][slot], data) for slot in gearview.SLOTS if slot in gear["slots"]])
    el.append(_el("NumFiligrees", len(gear["weapon_filigrees"])))
    el.extend(_filigree_els("Filigree", gear["weapon_filigrees"]))
    el.extend(_filigree_els("ArtifactFiligree", gear["artifact_filigrees"]))
    return el


# --------------------------------------------------------------------------- a complete file

def complete(build, gear: dict, set_name: str, data) -> bytes:
    """A whole ``.DDOBuild`` holding ``build`` wearing ``gear`` (``Gear`` of the workbench)."""
    _check_writable(build)
    raw = build.raw or {}
    assumed = not isinstance(raw.get("skills_grid"), dict)
    if assumed:
        build = dataclasses.replace(build, raw={**raw, "skills_grid": _assumed_grid(build, data)})
    character, life, favor = _special(build, data)
    for name in _needed_unlocks(build, data):
        counts = life if data.feats[name].get("acquire") == "UniversalTree" else character
        counts[name] = counts[name] or 1
    kinds = lambda counts: [_feat_el(n, data.feats[n].get("acquire") or "Special", 0) for n in sorted(counts) for _ in range(counts[n])]
    tomes = build.tomes or {}
    skill_tomes = {name.replace(" ", ""): v for name, v in (raw.get("skill_tomes") or {}).items()}
    skill_tomes["UMD"] = (raw.get("skill_tomes") or {}).get("Use Magic Device", 0)
    skill_tomes["SpellCraft"] = (raw.get("skill_tomes") or {}).get("Spellcraft", 0)

    classes = list(dict.fromkeys(c for c in build.classes_by_level or [] if c))[:3]
    spend = _el("AbilitySpend", children=([_el("Champion")] if _champion(build, data) else []) + [_el("AvailableSpend", build.point_buy or 0)]
                + [_el(f"{SHORT[a]}Spend", build.base_stats.get(a, 8) - 8) for a in ABILITIES])
    feats = collections.defaultdict(list)
    for f in _chosen(build, data):
        feats[min(f["level"], build.level)].append(f)
    body = _el("Build", children=[_el("Level", build.level)] + [_el(f"Class{n + 1}", c) for n, c in enumerate((classes + ["Unknown"] * 3)[:3])]
               + [spend] + [_level_el(build, n, feats[n], data) for n in range(1, build.level + 1)])
    body.set("version", "1")
    body.append(_el("ActiveStances", children=[_el("Stances", itemfiles.stance_spelling(s, classes)) for s in build.stances or []]))
    body.extend([_shown_el(kind, build, [], data) for kind in ("destinies", "enhancements", "reaper")])
    for kind, (tag, _, _) in TREE_BLOCKS.items():
        entries = _picks([e for e in getattr(build, kind) if not e.get("unresolved")], data)
        body.extend([_tree_el(tag, tree, [e for e in entries if e["tree"] == tree], data) for tree in dict.fromkeys(e["tree"] for e in entries)])
    body.append(_el("ActiveAttackChain"))
    body.append(_el("ActiveGear", set_name))
    body.append(_gear_el(set_name, gear, data))
    body.append(_el("FavorFeats", children=kinds(favor)))
    left = _left_out(build, data)
    note = [NOTE] + ([f"Built from {build.url}"] if build.url else []) \
        + (["Not in this file, the game data has no such name: " + "; ".join(left)] if left else []) \
        + (["The build states no skill ranks: the file holds the maximum in the skills the figures assume."] if assumed else []) \
        + (["This site's library page also reads the build's spell list and rotation, which a file does not hold."]
           if raw.get("spells_text") or raw.get("rotation_text") else [])
    body.append(_el("Notes", "\n".join(note)))
    ups = {int(k): v for k, v in (build.ability_level_ups or {}).items()}
    last = ups[max(ups)] if ups else ABILITIES[0]
    body.extend(_el(f"Level{n}", ups.get(n, last)) for n in range(4, 41, 4))

    living = _el("Life", children=[_el("Name", build.name or "New character"), _el("Race", build.race), _el("Alignment", build.alignment),
                                   _el("SpecialFeats", children=kinds(life)), body])
    living.set("version", "1")
    guild = raw.get("guild_level")
    person = _el("Character", children=[_el(f"{SHORT[a]}Tome", tomes.get(a, 0)) for a in ABILITIES]
                 + [_el("SpecialFeats", children=kinds(character)),
                    _el("SkillTomes", children=[_el(s, skill_tomes.get(s, 0)) for s in SKILL_TOMES]), living,
                    _el("GuildLevel", 200 if guild is None else guild),
                    _el("ApplyGuildBuffs", int(raw.get("apply_guild_buffs") is not False)), _el("ActiveLifeIndex", 0), _el("ActiveBuildIndex", 0)])
    person.set("version", "1")
    root = _el("DDOBuilderCharacterData", children=[person])
    ET.indent(root, "  ")
    return (ET.tostring(root, encoding="unicode") + "\n").encode("utf-8")


# --------------------------------------------------------------------------- editing an opened file

class _Edits:
    """Changes to the bytes of an XML file, element by element; everything not named stays as it is."""

    def __init__(self, raw: bytes):
        self.raw = raw
        self.newline = b"\r\n" if b"\r\n" in raw else b"\n"
        self.root = exportview._spans(raw)
        self.gone: dict = {}            # start -> (end, bytes)
        self.adds: dict = {}            # (parent start, child start or None) -> (parent, child, [elements])

    def read(self, node) -> ET.Element:
        return exportview._element(self.raw, node)

    def text(self, node, tag: str) -> str:
        child = next(iter(node.all(tag)), None)
        return (self.read(child).text or "").strip() if child else ""

    def _level(self, node) -> int:
        return len(exportview._indent_of(self.raw, node.start)) // 2

    def _lines(self, node) -> tuple:
        """The span of a node with its indentation and line end."""
        start, end = node.start, node.end
        if exportview._indent_of(self.raw, start):
            start = self.raw.rfind(b"\n", 0, start) + 1
        if self.raw[end:end + len(self.newline)] == self.newline:
            end += len(self.newline)
        return start, end

    def remove(self, node) -> None:
        start, end = self._lines(node)
        self.gone[start] = (end, b"")

    def replace(self, node, el) -> None:
        self.gone[node.start] = (node.end, exportview._xml(el, self._level(node), self.newline))

    def set(self, parent, tag: str, value) -> None:
        """The text of the child ``tag`` of ``parent``, added when the file has none."""
        node = next(iter(parent.all(tag)), None)
        if node is None:
            self.add(parent, _el(tag, value))
        elif (self.read(node).text or "").strip() != str(value):
            self.replace(node, _el(tag, value))

    def add(self, parent, el, before=None) -> None:
        self.adds.setdefault((parent.start, before.start if before else None), (parent, before, []))[2].append(el)

    def apply(self) -> bytes:
        raw, newline = self.raw, self.newline
        edits = [(start, end, new) for start, (end, new) in self.gone.items()]
        for parent, before, elements in self.adds.values():
            pad = exportview._indent_of(raw, parent.start)
            level = len(pad) // 2 + 1
            if parent.close == parent.end:              # <Tag />: the whole element is written again
                el = self.read(parent)
                el.extend(elements)
                edits.append((parent.start, parent.end, exportview._xml(el, level - 1, newline)))
                continue
            node = before.start if before else parent.close
            at = raw.rfind(b"\n", 0, node) + 1 if exportview._indent_of(raw, node) else node
            edits.append((at, at, b"".join(pad + b"  " + exportview._xml(el, level, newline) + newline for el in elements)))
        out = raw
        for start, end, new in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
            out = out[:start] + new + out[end:]
        return out


def activate(raw: bytes, life: int, build: int, gear_set: int | None = None) -> bytes:
    """``raw`` with that life and build marked active, and the gear set number ``gear_set`` of it: nothing else of the file moves."""
    edits = _Edits(raw)
    character = edits.root.all("Character")[0]
    edits.set(character, "ActiveLifeIndex", life)
    edits.set(character, "ActiveBuildIndex", build)
    if gear_set is not None:
        node = character.all("Life")[life].all("Build")[build]
        name = edits.text(node.all("EquippedGear")[gear_set], "Name")
        if name:
            edits.set(node, "ActiveGear", name)
    return edits.apply()


def _by_name(edits, block, rs) -> list:
    """``[(node, feat name)]`` of the ``TrainedFeat`` of a block."""
    out = []
    for node in block.all("TrainedFeat"):
        raw_name = edits.text(node, "FeatName")
        if raw_name:
            out.append((node, rs.feat(raw_name)[0] or raw_name))
    return out


def _edit_special(edits, character, life, old, new, rs, data) -> None:
    """Past lives, tomes, unlocks: set the number of ``TrainedFeat`` of each name whose number changed."""
    old_character, old_life, old_favor = _special(old, data)
    new_character, new_life, new_favor = _special(new, data)
    had = old_character + old_life
    want = new_character + new_life
    for name in _needed_unlocks(new, data):          # DDO Builder empties a universal tree whose unlock the file lacks
        if not want[name]:
            (new_life if data.feats[name].get("acquire") == "UniversalTree" else new_character)[name] = 1
            want[name] = 1
    blocks = [(owner, next(iter(owner.all("SpecialFeats")), None)) for owner in (character, life)]
    fresh: dict = collections.defaultdict(list)        # which block -> elements
    for name in sorted(had.keys() | want.keys()):
        if had[name] == want[name]:
            continue
        held = [node for _, block in blocks if block for node, n in _by_name(edits, block, rs) if n == name]
        for node in held[want[name]:]:
            edits.remove(node)
        acquire = data.feats[name].get("acquire") or "Special"
        fresh[1 if acquire == "UniversalTree" else 0] += [_feat_el(name, acquire, 0) for _ in range(want[name] - len(held))]
    for at, elements in fresh.items():
        owner, block = blocks[at]
        if block is None:
            edits.add(owner, _el("SpecialFeats", children=elements), next(iter(owner.all("Life" if at == 0 else "Build")), None))
        else:
            for el in elements:
                edits.add(block, el)
    added = new_favor - old_favor                      # DDO Builder keeps favor rewards in the build
    if added:
        build_node = life.all("Build")[new.raw["build_index"]]
        block = next(iter(build_node.all("FavorFeats")), None)
        present = {n for _, n in _by_name(edits, block, rs)} if block else set()
        elements = [_feat_el(n, "Favor", 0) for n in sorted(added) if n not in present]
        if block is None:
            edits.add(build_node, _el("FavorFeats", children=elements))
        else:
            for el in elements:
                edits.add(block, el)


def _edit_levels(edits, node, old, new, rs, data) -> None:
    """Classes, chosen feats and skills, level by level."""
    from ddoengine import ddobuild_import
    blocks = node.all("LevelTraining")
    level = new.level
    cut = level if level < old.level else len(blocks)
    for block in blocks[cut:]:
        edits.remove(block)
    wanted = collections.Counter((f["level"], f["name"], f["slot"]) for f in _chosen(new, data))
    wanted.update((max(1, int(f.get("level") or 1)), f["name"], f.get("slot")) for f in new.feats
                  if not _known_feat(f, data) and not f.get("special"))
    taken: dict = {}                                   # block number -> TrainedFeat nodes that leave
    for n, block in enumerate(blocks[:cut], start=1):
        for tf in block.all("TrainedFeat"):
            raw_name, kind = edits.text(tf, "FeatName"), edits.text(tf, "Type")
            if not raw_name or raw_name.lower() == "no selection" or kind in ddobuild_import.AUTO_FEAT_TYPES:
                continue
            at = int(edits.text(tf, "LevelTrainedAt") or n - 1) + 1
            key = (max(1, at), rs.feat(raw_name)[0] or raw_name, kind or None)
            if not wanted[key] and not kind:
                key = (key[0], key[1], "Standard" if at <= HEROIC else "Epic Feat" if at <= 30 else "Legendary Feat")
            if wanted[key]:
                wanted[key] -= 1
            else:
                taken.setdefault(n, []).append((tf, kind))
    last = max(cut, level if level > old.level else 0)
    fresh: dict = collections.defaultdict(list)
    for (at, name, slot), count in wanted.items():
        fresh[max(1, min(at, last or 1))] += [{"level": at, "name": name, "slot": slot} for _ in range(count)]

    grid_old, grid_new = (old.raw.get("skills_grid") or {}), (new.raw.get("skills_grid") or {})
    for n, block in enumerate(blocks[:cut], start=1):
        leaving = taken.get(n, [])
        for f in fresh.pop(n, []):
            el = _feat_el(f["name"], f["slot"], f["level"] - 1)
            at = next((i for i, (_, kind) in enumerate(leaving) if kind == f["slot"]), None)
            if at is None:
                edits.add(block, el)
            else:
                edits.replace(leaving.pop(at)[0], el)
        for tf, _ in leaving:
            edits.remove(tf)
        if n > HEROIC:
            continue
        if _class_of(old, n) != _class_of(new, n):
            edits.set(block, "Class", _class_of(new, n))
        if _skill_points(old, n, data) != _skill_points(new, n, data):
            edits.set(block, "SkillPointsAvailable", _skill_points(new, n, data))
        points = _points_of(grid_new, n)
        if points != _points_of(grid_old, n):
            held = block.all("TrainedSkill")
            for skill in held:
                edits.remove(skill)
            before = next((c for c in block.all("TrainedFeat")), None)
            if before is not None and before.start in edits.gone:
                before = None
            for el in _skill_els(points):
                edits.add(block, el, before)
            edits.set(block, "SkillPointsSpent", sum(p for _, p in points))
    after = node.children[node.children.index(blocks[-1]) + 1] if blocks and node.children[-1] is not blocks[-1] else None
    for n in range(len(blocks) + 1, level + 1 if level > old.level else 0):
        edits.add(node, _level_el(new, n, fresh.pop(n, []), data), after)


def _edit_trees(edits, node, old, new, rs, data) -> None:
    """The spent ranks tree by tree, then the list of trees DDO Builder shows."""
    from ddoengine import ddobuild_import, buildmodel
    index = ddobuild_import._internal_index(rs)
    skipped = {"enhancements": {"approx": collections.Counter()}}
    value = lambda e: (e.get("internal") or e.get("item"), e.get("selection"), e.get("ranks"))
    after = next(iter(node.all("ActiveAttackChain") or node.all("ActiveGear")), None)
    for kind, (tag, _, shown_tag) in TREE_BLOCKS.items():
        had, want = getattr(old, kind), getattr(new, kind)
        changed = [t for t in dict.fromkeys(e["tree"] for e in [*had, *want])
                   if sorted(map(repr, (value(e) for e in had if e["tree"] == t))) != sorted(map(repr, (value(e) for e in want if e["tree"] == t)))]
        for tree in changed:
            blocks = [b for b in node.all(tag) if (edits.text(b, "TreeName") in data.trees and edits.text(b, "TreeName") == tree)
                      or rs.tree(edits.text(b, "TreeName"))[0] == tree]
            entries = [e for e in want if e["tree"] == tree]
            if not blocks:
                if entries:
                    edits.add(node, _tree_el(tag, tree, entries, data), after)
                continue
            if not entries:
                for block in blocks:
                    edits.remove(block)
                continue
            left = list(entries)
            cached = data.trees.get(tree)
            for block in blocks:
                for trained in block.all("TrainedEnhancement"):
                    internal = edits.text(trained, "EnhancementName")
                    item = cached and ddobuild_import._locate_enhancement(cached, tree, internal, rs, buildmodel.Warnings(), skipped, index)
                    ident = item["internal"] if item else internal
                    entry = next((e for e in left if (e.get("internal") or e.get("item")) == ident), None)
                    if entry is None:
                        edits.remove(trained)
                        continue
                    left.remove(entry)
                    held = next((e for e in had if e["tree"] == tree and (e.get("internal") or e.get("item")) == ident), None)
                    if held is None or value(held) != value(entry):
                        edits.replace(trained, _entry_el(entry))
            for entry in left:
                edits.add(blocks[-1], _entry_el(entry))
        if changed or (kind == "enhancements" and old.race != new.race):
            shown = next(iter(node.all(shown_tag)), None)
            before = [(edits.read(c).text or "").strip() for c in shown.all("TreeName")] if shown else []
            if shown is None:
                edits.add(node, _shown_el(kind, new, before, data), next(iter(node.all(TREE_BLOCKS["enhancements"][0])), after))
            else:
                edits.replace(shown, _shown_el(kind, new, before, data))


def patch(raw: bytes, old, new, data) -> bytes:
    """``raw`` (the file ``old`` was read from) with what differs between ``old`` and the build ``new`` written in."""
    from ddoengine import buildmodel
    head = raw.lstrip(b"\xef\xbb\xbf \t\r\n")[:200]
    declared = re.match(rb"<\?xml[^>]*encoding=[\"']([^\"']+)", head)
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or (declared and declared.group(1).lower() not in (b"utf-8", b"us-ascii")):
        raise _refuse("the file is not saved as UTF-8", "Open it in DDO Builder, save it again, then load it here.")
    rs = buildmodel.Resolver(data)
    edits = _Edits(raw)
    character = edits.root.all("Character")[0]
    life = character.all("Life")[old.raw["life_index"]]
    node = life.all("Build")[old.raw["build_index"]]
    if new.race != old.race or new.alignment != old.alignment or new.base_stats != old.base_stats \
            or new.ability_level_ups != old.ability_level_ups or new.level != old.level:
        _check_writable(new)
    if new.name != old.name:
        edits.set(life, "Name", new.name)
    if new.race != old.race:
        edits.set(life, "Race", new.race)
        stances = next(iter(node.all("ActiveStances")), None)
        for s in stances.all("Stances") if stances else ():
            if (edits.read(s).text or "").strip() == old.race:
                edits.replace(s, _el("Stances", itemfiles.stance_spelling(new.race)))
    if new.alignment != old.alignment:
        edits.set(life, "Alignment", new.alignment)
    for a in ABILITIES:
        if (new.tomes or {}).get(a, 0) != (old.tomes or {}).get(a, 0):
            edits.set(character, f"{SHORT[a]}Tome", new.tomes.get(a, 0))
    _edit_special(edits, character, life, old, new, rs, data)
    if new.level != old.level:
        edits.set(node, "Level", new.level)
    if new.classes_by_level != old.classes_by_level:
        classes = list(dict.fromkeys(c for c in new.classes_by_level if c))[:3]
        for n, name in enumerate((classes + ["Unknown"] * 3)[:3], start=1):
            edits.set(node, f"Class{n}", name)
    if new.base_stats != old.base_stats or new.point_buy != old.point_buy:
        spend = next(iter(node.all("AbilitySpend")), None)
        if spend is None:
            raise _refuse("the file holds no ability scores", "Open it in DDO Builder, set the scores, save it, then load it here.")
        flag = next(iter(spend.all("Champion")), None)
        if _champion(new, data) and flag is None:
            edits.add(spend, _el("Champion"), next(iter(spend.children), None))
        elif flag is not None and builder_points(new, False, data) == new.point_buy:
            edits.remove(flag)
        edits.set(spend, "AvailableSpend", new.point_buy or 0)
        for a in ABILITIES:
            edits.set(spend, f"{SHORT[a]}Spend", new.base_stats[a] - 8)
    if new.ability_level_ups != old.ability_level_ups:
        ups = {int(k): v for k, v in new.ability_level_ups.items()}
        for n, ability in ups.items():
            edits.set(node, f"Level{n}", ability)
    _edit_levels(edits, node, old, new, rs, data)
    _edit_trees(edits, node, old, new, rs, data)
    return edits.apply()


# --------------------------------------------------------------------------- reading it back

def _same(build, data) -> str:
    """``legal.canonical_key`` of what a file can say of a build: without names the game data lacks, without the unlock and favor
    feats DDO Builder keeps apart, the tome counters as the file counts them."""
    from ddoengine import legal
    from .character import COUNTERS
    feats = [dict(f, level=max(1, int(f.get("level") or 1)) if not f.get("special") else 0) for f in build.feats or []
             if _known_feat(f, data) and not (f.get("special") and (f["name"] in COUNTERS.values()
                                                                    or data.feats[f["name"]].get("acquire") in UNLOCKS))]
    tomes = {a: int((build.tomes or {}).get(a, 0)) for a in ABILITIES}
    for key, name in COUNTERS.items():
        count = min(int((build.tomes or {}).get(key) or 0), _max_times(name, data))
        if count:
            tomes[key] = count
    lives = {g: {n: c for n, c in (v or {}).items() if c} for g, v in (build.past_lives or {}).items()}
    lists = {k: _picks([e for e in getattr(build, k) if not e.get("unresolved")], data) for k in TREE_BLOCKS}
    return legal.canonical_key(dataclasses.replace(build, feats=feats, tomes=tomes, past_lives=lives, **lists))


def _ranks(build) -> dict:
    """``{skill: points at each heroic level}`` of the skills with a point spent."""
    grid = (build.raw or {}).get("skills_grid") or {}
    out = {}
    for level in range(1, min(HEROIC, int(build.level)) + 1):
        for skill, points in _points_of(grid, level):
            out[(skill, level)] = points
    return out


@contextlib.contextmanager
def _carrying(out: bytes, kept: dict):
    """While the figures are compared, read ``out`` as holding what no file holds (:data:`NOT_HELD`), so that only the file is
    judged."""
    if not kept:
        yield
        return
    from . import source
    build = source._parsed(out)
    key = source.parsed_key(out)
    source._PARSED[key] = dataclasses.replace(build, raw={**(build.raw or {}), **kept})
    try:
        yield
    finally:
        source._PARSED.pop(key, None)


def _check(out: bytes, raw, w, request: dict, opened: bool) -> None:
    """Read the written file back: same character, same gear, same figures. Raises instead of letting a file that differs go out."""
    from . import bench, source
    base = {k: request[k] for k in ("conditions", "engine") if request.get(k) is not None}
    if opened and source.pick_of(request.get("build")):          # the same choice of the written file
        base["build"] = request["build"]
    again = exportview.wanted(out, base)
    wrote = w.original
    if not opened and not isinstance((wrote.raw or {}).get("skills_grid"), dict):
        wrote = dataclasses.replace(wrote, raw={**(wrote.raw or {}), "skills_grid": _assumed_grid(wrote, w.data)})
    if _same(again.original, again.data) != _same(w.original, w.data) or _ranks(again.original) != _ranks(wrote):
        raise _refuse("the written file does not read back as the same character", "Undo the last change to the character and try again.")
    priced = w.before if w.build is w.original else exportview._written(w)
    set_name = w.view["set"] if opened else again.view["set"]
    seen = gearview.seated(again.original, priced["slots"])
    written = gearview.value_of(gearview.read(seen, again.data, set_name))
    if exportview._worn(written) != exportview._worn(priced):
        raise _refuse("the written file does not read back with the same gear", "Follow the gear list on this page in DDO Builder instead.")
    if opened:
        typed = exportview.typed_values(raw, w.original, set_name, w.before, priced, w.data)
        if exportview.typed_values(out, again.original, set_name, written, written, again.data) != typed:
            raise _refuse("the written file does not keep the values typed for its augments")
    # an emptied weapon slot is priced as empty by the workbench and as a stand-in weapon from a file: not comparable
    if w.removed or (w.build is not w.original and priced != exportview._priced(w)):
        return
    asked = {k: v for k, v in request.items() if k not in ("view", "gear")}
    if w.build is not w.original:
        asked["gear"] = w.after
    # the importer does not read the favor rewards of a build, where DDO Builder keeps them: they are left out of both sides
    favor = _special(w.original, w.data)[2] - _special(w.opened, w.data)[2] if opened else _special(w.original, w.data)[2]
    if favor:
        if not asked.get("character"):
            from .character import read
            asked["character"] = read(w.original)
        asked["character"] = dict(asked["character"], unlocks=[u for u in asked["character"].get("unlocks", []) if u not in favor])
    there = bench(raw, asked)
    kept = {} if opened else {k: v for k in NOT_HELD if (v := (w.original.raw or {}).get(k))}
    with _carrying(out, kept):
        here = bench(out, dict(base, engine=there["build"]["engine"]["value"]))
    written_figures, asked_figures = exportview._figures(here), exportview._figures(there)
    if not opened and not isinstance((w.original.raw or {}).get("skills_grid"), dict):      # the ranks now stated add skill lines
        written_figures = (written_figures[0], {k: v for k, v in written_figures[1].items() if k in asked_figures[1]}, written_figures[2])
    if written_figures != asked_figures:
        raise _refuse("the written file does not give the same figures", "Follow the build text of the export in DDO Builder instead.")


def write(opened, w, request: dict) -> bytes:
    """The ``.DDOBuild`` of ``w`` (:func:`exportview.wanted`): ``opened`` edited, or a complete file when there is none. With
    ``build.pick``, the life, build and gear set picked are the active ones of the file written."""
    if opened is not None:
        from . import source
        pick = source.pick_of(request.get("build"))
        chosen = None
        if pick:
            info = w.opened.raw
            chosen = (info["life_index"], info["build_index"],
                      info["gear_sets"].index(info["gear_set"]) if "gear_set" in pick else None)
        if w.original is w.opened and w.build is w.original:
            return activate(opened, *chosen) if chosen else opened
        out = opened if w.build is w.original else exportview._splice(opened, w)
        if w.original is not w.opened:
            out = patch(out, w.opened, w.original, w.data)
        if chosen:
            out = activate(out, *chosen)
    else:
        gear = w.before if w.build is w.original else exportview._written(w)
        try:
            out = complete(w.original, gear, w.view["set"] or "Standard", w.data)
        except ServiceError:
            raise
        except (KeyError, ValueError, TypeError) as exc:
            raise _refuse(f"a part of it is not in the game data ({texts.shown(str(exc))})") from None
    _check(out, opened, w, request, opened is not None)
    return out
