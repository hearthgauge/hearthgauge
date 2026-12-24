"""Generator of the four SYNTHETIC public fixtures (REPO-20): ``python3 tests/engine/fixtures/synthetic/generate.py``.

The four characters (a two-handed melee, a spell caster, a handwraps monk and a full-gear archer) are invented here: no player's
file, name, gear choice or note is used. Every choice below (feats, enhancements, items, augments) is a name that exists in the
engine cache (derived from the DDO Builder XML, src#ddobuilder-xml); the file is accepted by the engine importer without an
"unmapped" warning, and the feats and enhancements are scheduled with ``ddoengine.legal`` so that the builds are legal.

Output: ``synthetic-<name>.DDOBuild`` next to this file. Gear is written as ``<Name>`` plus the level and the buffs copied from
the cache item, so the importer takes the cache item (no embedded copy). The generator only reads the cache, it never rebuilds it.

``--check`` regenerates in memory and fails if a file on disk differs (``test_synthetic_fixtures`` runs it).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ddoengine import buildmodel as bm            # noqa: E402
from ddoengine import cache, legal                # noqa: E402

ABBR = {"Strength": "Str", "Dexterity": "Dex", "Constitution": "Con", "Intelligence": "Int", "Wisdom": "Wis", "Charisma": "Cha"}
SLOT_TAG = {"Weapon1": "MainHand", "Weapon2": "OffHand"}
SLOT_ORDER = ("Helmet", "Necklace", "Trinket", "Cloak", "Belt", "Goggles", "Gloves", "Boots", "Bracers", "Armor", "MainHand", "OffHand",
              "Quiver", "Ring1", "Ring2")
DESTINY_FEATS = ["Divine Crusader", "Draconic Incarnation", "Exalted Angel", "Fatesinger", "Fury of the Wild", "Grandmaster of Flowers",
                 "Legendary Dreadnought", "Machrotechnic", "Magus of the Eclipse", "Primal Avatar", "Shadowdancer", "Shiradi Champion",
                 "Unyielding Sentinel"]
GEM = {a: f"Diamond of Exceptional {a}" for a in ABBR}
COLOURS = ("Red", "Green", "Blue", "Orange", "Purple", "Colorless", "Yellow")

SPECS = {
    "melee": dict(
        name="Synthetic Melee", race="Human", alignment="Chaotic Good", level=30, classes=[("Barbarian", 20)],
        spend={"Strength": 10, "Constitution": 8}, tomes=7, ups=["Strength"] * 5 + ["Constitution"] * 2, gem="Strength",
        stances=["Two Handed Fighting", "Power Attack"],
        feats=["Power Attack", "Cleave", "Two Handed Fighting", "Great Cleave", "Toughness", "Improved Two Handed Fighting", "Diehard",
               "Greater Two Handed Fighting", "Epic Barbarian Damage Reduction", "Perfect Two Handed Fighting"],
        racial=[("HumanCore1", 1, "Melee and Ranged Power"), ("HumanCore2", 1, "+1 Strength"), ("HumanCore3", 1, "Melee and Ranged Power")],
        trees=[("Frenzied Berserker", 58)], destinies=[("Legendary Dreadnought", 40)],
        gear={"Helmet": "Mythic Emerald Gaze", "Necklace": "Epic Locus of Vol", "Trinket": "Epic Brawn's Spirits",
              "Cloak": "Legendary Sailcloth Cloak", "Belt": "Epic Snakeskin Belt", "Goggles": "Epic Glimpse of the Soul",
              "Gloves": "Sanctified Gages", "Boots": "Goatskin Boots (Level 28)", "Bracers": "Epic Jidz-Tet'ka",
              "Armor": "Leathers of the Celestial Sage", "Weapon1": "Legendary Antique Greataxe",
              "Ring1": "Legendary Perfect Pinnacle", "Ring2": "Legendary Ring of Baphomet"},
        filigrees=[],
    ),
    "caster": dict(
        name="Synthetic Caster", race="Half-Elf", alignment="Neutral Good", level=30, classes=[("Sorcerer", 20)],
        spend={"Charisma": 10, "Constitution": 8}, tomes=7, ups=["Charisma"] * 5 + ["Constitution"] * 2, gem="Charisma",
        stances=["Empower Spell", "Maximize Spell"],
        feats=["Spell Focus: Evocation", "Greater Spell Focus: Evocation", "Spell Penetration", "Greater Spell Penetration", "Empower Spell",
               "Maximize Spell", "Combat Casting", "Quicken Spell", "Toughness", "Epic Spell Power: Fire", "Epic Spell Power: Force"],
        racial=[("HalfElfCore1", 1, None)],
        trees=[("Fire Savant", 58)], destinies=[("Magus of the Eclipse", 40)],
        gear={"Helmet": "Perfected Darkstorm Helm", "Necklace": "Epic Locus of Vol", "Trinket": "Epic Blasting Chime",
              "Cloak": "Legendary Hermia's Owlfeather Cloak", "Belt": "Epic Belt of Thoughtful Rememberance", "Goggles": "Legendary Amethyst Loupe",
              "Gloves": "Sanctified Gages", "Boots": "Epic Boots of the Innocent", "Bracers": "Legendary Bracers of the Demon's Consort",
              "Armor": "Robe of the Celestial Sage", "Weapon1": "Legendary Magnetic Resonating Quarterstaff",
              "Ring1": "Legendary Perfect Pinnacle", "Ring2": "Clouded Dreams"},
        filigrees=[],
    ),
    "handwraps": dict(
        name="Synthetic Handwraps", race="Dwarf", alignment="Lawful Good", level=30, classes=[("Monk", 20)],
        spend={"Dexterity": 8, "Strength": 6, "Constitution": 4, "Wisdom": 2}, tomes=7,
        ups=["Strength"] * 4 + ["Dexterity"] * 3, gem="Strength",
        stances=["Handwraps", "Two Weapon Fighting", "Centered"],
        feats=["Two Weapon Fighting", "Improved Two Weapon Fighting", "Greater Two Weapon Fighting", "Stunning Fist", "Dodge", "Toughness",
               "Improved Martial Arts", "Weapon Focus: Bludgeoning Weapons"],
        racial=[("DwarfCore1", 1, None)],
        sel={"U51GrandmasterOfFlowersCore3": "Lawful"}, trees=[("Ninja Spy", 58)], destinies=[("Grandmaster of Flowers", 40)],
        gear={"Helmet": "Perfected Helm of the Red Dragon", "Necklace": "Epic Locus of Vol", "Trinket": "Legendary Brawn's Spirits",
              "Cloak": "Legendary Mantle of Aosu'riel", "Belt": "Epic Chord of Reprisals", "Goggles": "Legendary Sandstorm Glasses",
              "Boots": "Legendary Stone Shoes", "Bracers": "Legendary Jidz-Tet'ka",          # no Gloves: Platinum Knuckles block the slot
              "Armor": "Robe of the Celestial Sage", "Weapon1": "Legendary Platinum Knuckles",
              "Ring1": "Legendary Perfect Pinnacle", "Ring2": "Legendary Ring of Baphomet"},
        filigrees=[],
    ),
    "fullgear": dict(
        name="Synthetic Fullgear", race="Wood Elf", alignment="Neutral Good", level=30, classes=[("Ranger", 20)],
        spend={"Dexterity": 10, "Constitution": 8}, tomes=7, ups=["Dexterity"] * 5 + ["Constitution"] * 2, gem="Dexterity",
        stances=["Precision", "Doubleshot"],
        feats=["Point Blank Shot", "Precise Shot", "Weapon Focus: Ranged Weapons", "Toughness", "Improved Critical: Ranged Weapons"],
        racial=[("WoodElfCore1", 1, None)],
        trees=[("Deepwood Stalker", 58)], destinies=[("Shadowdancer", 40)],
        gear={"Helmet": "Mythic Seraphim", "Necklace": "Epic Locus of Vol", "Trinket": "Perfected Dragon's Eye",
              "Cloak": "Legendary Hermia's Owlfeather Cloak", "Belt": "Legendary Snakeskin Belt", "Goggles": "Legendary Amethyst Loupe",
              "Gloves": "Sanctified Gages", "Boots": "Legendary Sparksoles", "Bracers": "Legendary Jidz-Tet'ka",
              "Armor": "Leathers of the Celestial Sage", "Weapon1": "Legendary Shatterbow", "Quiver": "Epic Quiver of Alacrity",
              "Ring1": "Legendary Ring of Baphomet", "Ring2": "Legendary Perfect Pinnacle"},
        filigrees=["Dreadbringer: +3 Ranged Power", "Deadly Rain: +3 Ranged Power", "Crackshot Negotiator: +3 Ranged Power",
                   "Celerity: +1 Dexterity", "Prowess: +1 Dexterity", "Next Fall: +1 Dexterity"],
    ),
}


def _t(tag: str, text) -> str:
    return f"<{tag}>{escape(str(text))}</{tag}>"


def _num(v) -> str:
    return ("%g" % v) if isinstance(v, float) else str(v)


# ------------------------------------------------------------------------------------------------ model of the draft
def draft(spec: dict, D) -> bm.Build:
    cbl = [c for c, n in spec["classes"] for _ in range(n)]
    b = bm.Build(name=spec["name"], source="ddobuild", race=spec["race"], alignment=spec["alignment"], level=spec["level"],
                 classes_by_level=cbl, class_levels={c: n for c, n in spec["classes"]}, point_buy=36)
    b.base_stats = {a: 8 + spec["spend"].get(a, 0) for a in ABBR}
    b.tomes = {a: spec["tomes"] if a == spec["gem"] else 0 for a in ABBR}
    b.ability_level_ups = {4 * (i + 1): a for i, a in enumerate(spec["ups"])}
    return b


def schedule(spec: dict, b: bm.Build, D) -> list:
    res = legal.schedule_feats(b, spec["feats"], data=D)
    if res["unplaced"]:
        raise SystemExit(f"{spec['name']}: feats not placed: {res['unplaced']}")
    return sorted(res["placed"], key=lambda p: (p["level"], p["slot"]))


def autofill(b: bm.Build, D, placed: list) -> list:
    """Fill the feat slots still empty with the first legal option (the cache decides, the result is deterministic)."""
    rep = legal.check(b, data=D, at_level=b.level)
    for lv, typ in rep["budgets"]["feat_slots"]["empty"]:
        if (lv, typ) in rep["budgets"]["feat_slots"]["unfillable"]:
            continue
        owned = [p["name"] for p in placed]
        opts = [o for o in legal.feat_options(b, (lv, typ), owned=owned, data=D) if o not in owned]
        if opts:
            placed.append({"level": lv, "slot": typ, "name": opts[0]})
    return sorted(placed, key=lambda p: (p["level"], p["slot"]))


def wishes_for(tree: dict, prefer=(), skip=(), sel_override=None) -> list:
    """Core items first, then every non-clickable item by tier: ``fill_tree`` adds prerequisites and stops at the budget."""
    items = [it for it in tree["items"] if not it.get("clickie") and it["internal"] not in skip]
    order = {n: i for i, n in enumerate(prefer)}
    items.sort(key=lambda it: (order.get(it["internal"], 99), it["tier"], tree["items"].index(it)))
    out = []
    for it in items:
        sel = (it.get("selections") or [{}])[0].get("name") if it.get("selections") else None
        out.append((it["internal"], it["ranks"], (sel_override or {}).get(it["internal"], sel)))
    return out


def fill(spec: dict, b: bm.Build, D) -> None:
    b.enhancements, b.destinies = [], []
    taken = {"exclusive": set(), "tier5": False, "internals": set()}
    racial = spec["racial"]
    r = legal.fill_tree(b, spec["race"], racial, 40, data=D, taken_elsewhere=taken)
    b.enhancements += r["entries"]
    spent = {spec["race"]: r["spent"]}
    for tname, budget in spec["trees"]:
        tr = D.trees[tname]
        left = budget - sum(v for k, v in spent.items() if k != spec["race"])
        res = legal.fill_tree(b, tname, wishes_for(tr, spec.get("prefer", {}).get(tname, ()), spec.get("skip", ()), spec.get("sel")), left, data=D, taken_elsewhere=taken)
        b.enhancements += res["entries"]
        spent[tname] = res["spent"]
    for tname, budget in spec["destinies"]:
        tr = D.trees[tname]
        res = legal.fill_tree(b, tname, wishes_for(tr, spec.get("prefer", {}).get(tname, ()), spec.get("skip", ()), spec.get("sel")), budget, data=D, pool="destiny",
                              taken_elsewhere=taken)
        b.destinies += res["entries"]
        spent[tname] = res["spent"]
    spec["_spent"] = spent


# ------------------------------------------------------------------------------------------------ XML
def _item_xml(slot_tag: str, name: str, D, gem: str) -> list[str]:
    it = D.items[name]
    out = [f"<{slot_tag}>", _t("Name", name), _t("MinLevel", it["min_level"]), "<EquipmentSlot>"]
    out += [f"<{s}/>" for s in it["slots"]]
    out.append("</EquipmentSlot>")
    for bf in it["buffs"]:
        out.append("<Buff>")
        out.append(_t("Type", bf["name"]))
        if bf.get("value1") is not None:
            out.append(_t("Value1", _num(bf["value1"])))
        if bf.get("bonus_type"):
            out.append(_t("BonusType", bf["bonus_type"]))
        out.append("</Buff>")
    for slot in it["augment_slots"]:
        typ = slot["type"] if isinstance(slot, dict) else slot
        out.append("<ItemAugment>")
        out.append(_t("Type", typ))
        if typ in COLOURS:
            out += [_t("SelectedAugment", gem), _t("SelectedLevelIndex", 0)]
        out.append("</ItemAugment>")
    out.append(f"</{slot_tag}>")
    return out


def _trees_xml(tag: str, entries: list, trees_order: list) -> list[str]:
    out = []
    for tname in trees_order:
        rows = [e for e in entries if e["tree"] == tname]
        if not rows:
            continue
        out += [f"<{tag}>", _t("TreeName", tname), _t("TreeVersion", 1)]
        for e in rows:
            out += ["<TrainedEnhancement>", _t("EnhancementName", e["internal"])]
            if e.get("selection"):
                out.append(_t("Selection", e["selection"]))
            out += [_t("Ranks", e["declared_ranks"]), "</TrainedEnhancement>"]
        out.append(f"</{tag}>")
    return out


def to_xml(spec: dict, b: bm.Build, placed: list, D) -> str:
    L = spec["level"]
    out = ["<DDOBuilderCharacterData>", '<Character version="1">']
    out += [_t(f"{ABBR[a]}Tome", spec["tomes"] if a == spec["gem"] else 0) for a in ABBR]
    out.append("<SpecialFeats>")
    for f in DESTINY_FEATS:
        out += ["<TrainedFeat>", _t("FeatName", f), _t("Type", "EpicDestinyTree"), _t("LevelTrainedAt", 0), "</TrainedFeat>"]
    out.append("</SpecialFeats>")
    out += ["<Life>", _t("Name", spec["name"]), _t("Race", spec["race"]), _t("Alignment", spec["alignment"]),
            '<Build version="1">', _t("Level", L)]
    for i in range(3):
        out.append(_t(f"Class{i + 1}", spec["classes"][i][0] if i < len(spec["classes"]) else "Unknown"))
    out += ["<AbilitySpend>", _t("AvailableSpend", 36)]
    out += [_t(f"{ABBR[a]}Spend", spec["spend"].get(a, 0)) for a in ABBR]
    out.append("</AbilitySpend>")
    by_level: dict = {}
    for p in placed:
        by_level.setdefault(p["level"], []).append(p)
    cbl = list(b.classes_by_level) + ["Epic"] * (L - len(b.classes_by_level))
    for lv in range(1, L + 1):
        out += ["<LevelTraining>", _t("Class", cbl[lv - 1]), _t("SkillPointsAvailable", 0), _t("SkillPointsSpent", 0)]
        for p in by_level.get(lv, []):
            out += ["<TrainedFeat>", _t("FeatName", p["name"]), _t("Type", p["slot"]), _t("LevelTrainedAt", lv - 1), "</TrainedFeat>"]
        out.append("</LevelTraining>")
    names = [spec["race"]] + [t for t, _ in spec["trees"]]
    out += _trees_xml("EnhancementSpendInTree", b.enhancements, names)
    out += _trees_xml("DestinySpendInTree", b.destinies, [t for t, _ in spec["destinies"]])
    out.append("<ActiveStances>")
    out += [_t("Stances", s) for s in spec["stances"]]
    out.append("</ActiveStances>")
    out += ["<EquippedGear>", _t("Name", "Standard")]
    gear = spec["gear"]
    for tag in SLOT_ORDER:
        key = next((k for k in gear if SLOT_TAG.get(k, k) == tag), None)
        if key:
            out += _item_xml(tag, gear[key], D, GEM[spec["gem"]])
    for fil in spec.get("filigrees", []):
        out += ["<Filigree>", _t("Name", fil), "<Rare/>", "</Filigree>"]
    out.append("</EquippedGear>")
    out += [_t("ActiveGear", "Standard"), "<FavorFeats/>", "<Notes/>"]
    for i, a in enumerate(spec["ups"]):
        out.append(_t(f"Level{4 * (i + 1)}", a))
    out += ["</Build>", "</Life>", _t("GuildLevel", 0), _t("ApplyGuildBuffs", 0), _t("ActiveLifeIndex", 0), _t("ActiveBuildIndex", 0),
            "</Character>", "</DDOBuilderCharacterData>"]
    return indent(out)


def indent(lines: list[str]) -> str:
    depth, out = 0, []
    for ln in lines:
        closing = ln.startswith("</")
        if closing:
            depth -= 1
        out.append("  " * depth + ln)
        if ln.startswith("<") and not closing and not ln.endswith("/>") and "</" not in ln:
            depth += 1
    return "\n".join(out) + "\n"


def make(name: str, D=None) -> tuple[str, bm.Build, dict]:
    D = D or cache.load()
    spec = SPECS[name]
    b = draft(spec, D)
    placed = schedule(spec, b, D)
    b.feats = [{"level": p["level"], "name": p["name"], "slot": p["slot"], "class": None} for p in placed]
    placed = autofill(b, D, placed)
    b.feats = [{"level": p["level"], "name": p["name"], "slot": p["slot"], "class": None} for p in placed]
    fill(spec, b, D)
    return to_xml(spec, b, placed, D), b, spec


def report_text(path: Path) -> str:
    """The report of a fixture as the golden stores it (default request, sorted keys, UTF-8)."""
    import json
    from service import load_build, report
    return json.dumps(report(load_build(Path(path).read_bytes())), indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="fail if a file on disk differs from the regenerated one")
    ap.add_argument("--goldens", action="store_true", help="write synthetic-<name>.report.json from the fixture files on disk")
    ap.add_argument("names", nargs="*", help="build names (default: all)")
    a = ap.parse_args(argv)
    if a.goldens:
        for name in a.names or list(SPECS):
            src = HERE / f"synthetic-{name}.DDOBuild"
            (HERE / f"synthetic-{name}.report.json").write_text(report_text(src), encoding="utf-8")
            print(f"wrote synthetic-{name}.report.json")
        return 0
    D = cache.load()
    bad = 0
    for name in a.names or list(SPECS):
        xml, b, spec = make(name, D)
        path = HERE / f"synthetic-{name}.DDOBuild"
        if a.check:
            if not path.exists() or path.read_text(encoding="utf-8") != xml:
                print(f"DIFFERS: {path.name}")
                bad += 1
        else:
            path.write_text(xml, encoding="utf-8")
            print(f"wrote {path.name} ({len(xml)} bytes); AP spent {spec['_spent']}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
