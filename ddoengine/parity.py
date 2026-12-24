"""Cross-implementation parity: our engine against the ddo-builds TypeScript engine on its four fixtures.

For each fixture (``kemton``, ``zentek``, ``maetrim``, ``yings``) this module

1. loads the ``.DDOBuild`` file with :mod:`ddoengine.ddobuild_import` and computes our StatSheet under the
   conditions of the ddo-builds snapshot (see :func:`snapshot_scenario`),
2. diffs every comparable stat against ``<fixture>.engine.snap.json`` (and the level-20 ``<fixture>.stats.snap.json``),
3. diffs the breakdown source by source (:func:`source_diff`),
4. attaches an adjudication (:data:`VERDICTS`) to each known disagreement: ours wrong, theirs wrong, input/import
   difference, or undecidable, with the rule it rests on,
5. compares damage as a relative ranking (:func:`dps_parity`, Spearman over the four builds).

Ground truth other than the rules: the ``.DDOBuild`` files embed DDO Builder's own ability totals for every gear
set (``Snapshot*`` tags). They are read here as the ``builder`` column of the ability rows (evidence M: saved at the
author's last session, with whatever buffs and potions were on).

CLI: ``python -m ddoengine.parity [--fixture kemton] [--stat hp] [--detail] [--dps] [--all]``.

Evidence levels as in the rest of the engine: E exact (Builder rule), M modelled, C calibrated, D default.
The ddo-builds code (johngalt316/ddo-builds, MIT) is only read through its published snapshot files; nothing is copied.
"""
from __future__ import annotations

import json
import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE_DIR = ROOT / "tests" / "engine" / "fixtures" / "ddo-builds"

#: fixture name -> (``.DDOBuild`` file, snapshot prefix)
FIXTURES = {
    "kemton": "kemton.DDOBuild",
    "zentek": "zentek.DDOBuild",
    "maetrim": "Maetrim_EndGameHandwrapsMonk.DDOBuild",
    "yings": "YingsMonk.DDOBuild",
}

#: A pair is "close" when it differs by at most this absolute amount or this fraction of the larger value.
TOL_ABS = 1.0
TOL_REL = 0.02
#: Larger than this relative gap the pair is a "divergence" worth adjudicating.
DIVERGE_REL = 0.10

ABILITY_KEYS = (("STR", "str"), ("DEX", "dex"), ("CON", "con"), ("INT", "int"), ("WIS", "wis"), ("CHA", "cha"))


# --------------------------------------------------------------------------- snapshot access
def snapshot(name: str, kind: str = "engine") -> dict:
    """Parsed ``<name>.<kind>.snap.json`` of the ddo-builds engine (kind ``engine``, ``stats`` or ``dps``)."""
    path = FIXTURE_DIR / f"{name}.{kind}.snap.json"
    return json.loads(path.read_text(encoding="utf-8"))


def fixture_path(name: str) -> Path:
    """Path of the ``.DDOBuild`` file of a fixture."""
    return FIXTURE_DIR / FIXTURES[name]


_CACHE: dict = {}


def load_build(name: str):
    """Imported :class:`Build` of a fixture (memoised)."""
    from . import ddobuild_import
    key = ("build", name)
    if key not in _CACHE:
        _CACHE[key] = ddobuild_import.load(fixture_path(name))
    return _CACHE[key]


def snapshot_scenario(build) -> dict:
    """Scenario that matches how the ddo-builds snapshot was computed.

    The ddo-builds engine (``tests/engine/runEngine.test.ts``) evaluates the file as saved: active stances, the active
    gear set, no Self-and-Party buffs (``activePartyBuffs`` is never filled by its parser), guild buffs up to the file's
    ``GuildLevel`` when ``ApplyGuildBuffs`` is set, Reaper stance only if the file lists it. Ours: P0 with the file's
    stances (``Build.stances``), ``guild_level`` from the file (0 = off), no scenario buffs.
    """
    from . import scenario
    raw = build.raw or {}
    gl = int(raw.get("guild_level") or 0) if raw.get("apply_guild_buffs") else 0
    return scenario.get("P0", boat=bool(gl), guild_level=gl, level=build.level)


def our_sheet(name: str) -> dict:
    """StatSheet of a fixture under :func:`snapshot_scenario` (memoised)."""
    from . import ddobuild_import
    key = ("sheet", name)
    if key not in _CACHE:
        b = load_build(name)
        _CACHE[key] = ddobuild_import.compute(b, snapshot_scenario(b))
    return _CACHE[key]


def builder_snapshot(name: str) -> dict:
    """DDO Builder's own saved ability totals for the active gear set of the active build, ``{"str": 30, ...}``.

    [M] ``Snapshot<Ability>`` tags of ``EquippedGear`` (written by DDO Builder when the file is saved). Empty dict when
    the file has none for the active set.
    """
    import xml.etree.ElementTree as ET
    from . import ddobuild_import as di
    root = ET.parse(fixture_path(name)).getroot()
    ch = root.find("Character")
    lives = ch.findall("Life")
    life = lives[di._index(di._int(ch, "ActiveLifeIndex"), len(lives), 0)]
    builds = life.findall("Build")
    build = builds[di._index(di._int(ch, "ActiveBuildIndex") if ch.find("ActiveBuildIndex") is not None else None, len(builds), len(builds) - 1)]   # absent tag: the last build, as the importer (engine loop 122)
    active = (build.findtext("ActiveGear") or "").strip()
    for g in build.findall("EquippedGear"):
        if (g.findtext("Name") or "").strip() == active:
            out = {}
            for full, short in (("Strength", "str"), ("Dexterity", "dex"), ("Constitution", "con"),
                                ("Intelligence", "int"), ("Wisdom", "wis"), ("Charisma", "cha")):
                t = g.findtext("Snapshot" + full)
                if t is not None:
                    out[short] = float(t)
            return out
    return {}


# --------------------------------------------------------------------------- source matching
_STOP = {"item", "feat", "enh", "destiny", "reaper", "guild", "past", "life", "pl", "the", "of", "to", "and", "a", "an",
         "r", "x", "a", "e", "f", "g", "d", "b", "ã", "â", "all"}


def tokens(name: str) -> frozenset:
    """Lower-case word set of a source label, without bracket prefixes, ranks, ``xN`` and category words."""
    s = re.sub(r"^\s*\[[A-Za-z]+\]", "", name or "")
    words = re.findall(r"[a-z][a-z']*", s.lower())
    return frozenset(w for w in words if w not in _STOP)


def similarity(a: frozenset, b: frozenset) -> float:
    """Jaccard similarity of two token sets (1.0 when both are empty)."""
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def their_entries(node: dict) -> list:
    """Applied sources of a ddo-builds breakdown as ``{name, bonus, value, tok, synthetic}``.

    Entries without a ``[X]`` prefix are the engine's synthetic base lines (class hit dice, ``base + racial``...).
    """
    out = []
    for s in (node or {}).get("sources", []):
        src = s["source"]
        out.append({"name": src, "bonus": s.get("bonusType", ""), "value": float(s["value"]),
                    "tok": tokens(src), "synthetic": not src.startswith("[")})
    return out


def our_entries(rows: list) -> list:
    """Applied contributions of our breakdown as the same shape. ``origin == "other"`` rows are the synthetic base."""
    out = []
    for r in rows or []:
        if not r.get("applied", True):
            continue
        pts = float(r.get("points", r.get("amount", 0)) or 0)
        srcs = list(dict.fromkeys(r.get("sources") or [r.get("source", "")]))
        name = srcs[0] + (f" (+{len(srcs) - 1} stacked)" if len(srcs) > 1 else "")
        out.append({"name": name, "bonus": r.get("bonus", ""), "value": pts, "tok": tokens(srcs[0]),
                    "synthetic": r.get("origin") == "other", "stacks": r.get("stacks", 1)})
    return out


def _aggregate(entries: list) -> list:
    """Merge entries with the same bonus type and token set (rank rows, repeated past-life copies)."""
    merged: dict = {}
    for e in entries:
        key = (e["bonus"].lower(), e["tok"], e["synthetic"])
        if key in merged:
            merged[key]["value"] += e["value"]
            merged[key]["n"] += 1
        else:
            merged[key] = {**e, "n": 1}
    return list(merged.values())


def source_diff(theirs: list, ours: list, name_min: float = 0.5) -> dict:
    """Source-by-source diff of two breakdowns.

    Synthetic base lines are summed into one ``base`` entry per side. The rest is aggregated by (bonus type, name tokens)
    and paired greedily: first on name similarity >= ``name_min`` (best first), then by equal value among what is left.
    Returns ``{"matched": [(t, o)], "only_theirs": [...], "only_ours": [...], "base": (theirs, ours)}``.
    """
    base_t = sum(e["value"] for e in theirs if e["synthetic"])
    base_o = sum(e["value"] for e in ours if e["synthetic"])
    tl = _aggregate([e for e in theirs if not e["synthetic"]])
    ol = _aggregate([e for e in ours if not e["synthetic"]])
    pairs = sorted(((similarity(t["tok"], o["tok"]), i, j) for i, t in enumerate(tl) for j, o in enumerate(ol)),
                   key=lambda x: -x[0])
    used_t, used_o, matched = set(), set(), []
    for sim, i, j in pairs:
        if sim < name_min or i in used_t or j in used_o:
            continue
        used_t.add(i)
        used_o.add(j)
        matched.append((tl[i], ol[j]))
    for i, t in enumerate(tl):
        if i in used_t:
            continue
        for j, o in enumerate(ol):
            if j in used_o or abs(o["value"] - t["value"]) > 1e-9 or similarity(t["tok"], o["tok"]) <= 0:
                continue
            used_t.add(i)
            used_o.add(j)
            matched.append((t, o))
            break
    return {"matched": matched,
            "only_theirs": [t for i, t in enumerate(tl) if i not in used_t],
            "only_ours": [o for j, o in enumerate(ol) if j not in used_o],
            "base": (base_t, base_o)}


# --------------------------------------------------------------------------- metrics
@dataclass
class Row:
    """One compared stat of one fixture."""
    fixture: str
    group: str
    stat: str
    theirs: float | None
    ours: float | None
    builder: float | None = None
    their_key: str | None = None          # path in the engine snapshot (for the source diff)
    our_key: str | None = None            # key of our breakdown
    offset: float = 0.0                   # constant known to be in theirs and not in ours (subtracted from theirs)
    note: str = ""
    verdict: dict | None = None
    status: str = field(default="", init=False)

    def __post_init__(self):
        self.status = classify(self)

    @property
    def diff(self):
        if self.theirs is None or self.ours is None:
            return None
        return self.ours - (self.theirs - self.offset)


def classify(row: Row) -> str:
    """``same`` / ``close`` / ``diverge`` / ``n/a`` from the absolute and relative gap."""
    d = row.diff
    if d is None:
        return "n/a"
    if abs(d) < 1e-9:
        return "same"
    ref = max(abs(row.ours), abs(row.theirs - row.offset), 1.0)
    if abs(d) <= TOL_ABS or abs(d) / ref <= TOL_REL:
        return "close"
    return "diverge" if abs(d) / ref > DIVERGE_REL else "off"


def _num(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _node(snap: dict, path: str):
    cur = snap
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def compare(fixture: str, with_skills: bool = False) -> list:
    """All comparable rows of a fixture (engine snapshot, level-20 stats snapshot, Builder ability totals)."""
    snap = snapshot(fixture, "engine")
    sheet = our_sheet(fixture)
    v = sheet["values"]
    truth = builder_snapshot(fixture)
    rows: list = []

    def add(group, stat, path, ours, okey, offset=0.0, note=""):
        node = _node(snap, path)
        theirs = _num(node.get("total")) if isinstance(node, dict) else None
        rows.append(Row(fixture, group, stat, theirs, _num(ours), None, path, okey, offset, note))
        return rows[-1]

    for up, lo in ABILITY_KEYS:
        r = add("abilities", up, f"abilityScores.{up}", v[lo], lo)
        r.builder = truth.get(lo)
    add("vitals", "hp", "hitPoints", v["hp"], "hp")
    for label, sk, k in (("fort", "Fortitude", "save_fort"), ("ref", "Reflex", "save_ref"), ("will", "Will", "save_will")):
        add("vitals", f"save_{label}", f"saves.{sk}", v[k], k)
    add("vitals", "prr", "prr", v["prr"], "prr")
    add("vitals", "mrr", "mrr", v["mrr"], "mrr")
    add("vitals", "dodge", "dodge", v["dodge"], "dodge")
    add("vitals", "ac", "ac", v["ac"], "ac", note="theirs is a bonus total (no armor, shield, Dex, natural armor)")
    for stat, path, key in (("melee_power", "meleePower", "melee_power"), ("ranged_power", "rangedPower", "ranged_power"),
                            ("doublestrike", "doublestrike", "doublestrike"), ("doubleshot", "doubleshot", "doubleshot"),
                            ("sneak_dice", "sneakAttackDice", "sneak_dice"), ("imbue_dice", "imbueDice", "imbue_dice"),
                            ("healing_amp", "healingAmp", "healing_amp"),
                            ("negative_healing_amp", "negativeHealingAmp", "negative_healing_amp"),
                            ("repair_amp", "repairAmp", "repair_amp")):
        add("offense", stat, path, v.get(key), key)
    add("offense", "melee_speed~alacrity", "meleeSpeed", v.get("alacrity"), "alacrity",
        note="theirs: melee speed %; ours: alacrity (different stat families)")
    # round 7 (S6, S12): rows for the new sheet keys. Their melee / ranged speed is a speed percentage over all weapons (a +30 % speed item
    # is +15 alacrity, wiki Attack_speed), not an alacrity: no extra speed row is added, the existing one carries the verdict.
    add("spell", "spell_penetration", "spellPenetration", v.get("spell_penetration"), "spell_penetration")
    # attack bonus / fortification / fort bypass: the ddo-builds snapshots carry no value for them (measured: no such key in any
    # <fixture>.*.snap.json); the rows are emitted without theirs so a future capture only has to fill the value
    for stat, key in (("attack_bonus", None), ("fortification", "fortification"), ("fort_bypass", "fort_bypass")):
        ours = ((v.get("weapon_main") or {}).get("attack_bonus") if stat == "attack_bonus" else v.get(key))
        rows.append(Row(fixture, "offense" if stat == "attack_bonus" else "vitals", stat, None, _num(ours), None, None, stat, 0.0,
                        note="no value in the ddo-builds snapshots (n/a by construction)"))
    add("spell", "universal_spell_power", "universalSpellPower", v["universal_spell_power"], "universal_spell_power")
    cl = v.get("caster_level") or {}
    add("spell", "caster_level(max class)", "casterLevel", max(cl.values()) if cl else None, None)
    for el, node in (snap.get("spellPowers") or {}).items():
        add("spell", f"spell_power.{el}", f"spellPowers.{el}", (v.get("spell_power") or {}).get(el), f"spell_power.{el}")
    for el, node in (snap.get("spellCriticalChance") or {}).items():
        add("spell", f"spell_crit.{el}", f"spellCriticalChance.{el}", (v.get("spell_crit") or {}).get(el), None)
    for el, node in (snap.get("spellCriticalDamage") or {}).items():
        add("spell", f"spell_crit_damage.{el}", f"spellCriticalDamage.{el}", (v.get("spell_crit_damage") or {}).get(el), None)
    for k, node in (snap.get("spellDCs") or {}).items():
        # [E] their breakdown lists its own synthetic base line ("casting stat mod (+N)"); our spell_dc is the item/feat
        # bonus part only (the casting-stat modifier is added per class when a spell is cast). The offset is that listed
        # line, read per row from their sources, not a statistic fitted over the rows.
        base = sum(float(x["value"]) for x in node.get("sources", []) if not x["source"].startswith("["))
        add("spell", f"spell_dc.{k}", f"spellDCs.{k}", (v.get("spell_dc") or {}).get(k), f"spell_dc.{k}", offset=base,
            note=f"theirs includes its own synthetic line 'casting stat mod' ({base:g}); compared net of it")
    if with_skills:
        for sk, node in (snap.get("skills") or {}).items():
            title = " ".join(w.capitalize() for w in sk.split("_"))
            title = {"Use Magic Device": "Use Magic Device"}.get(title, title)
            add("skills", f"skill.{title}", f"skills.{sk}", (v.get("skills") or {}).get(title), None)
    rows += weapon_rows(fixture, v)
    rows += level20_rows(fixture)
    apply_verdicts(rows)
    return rows


def weapon_rows(fixture: str, values: dict) -> list:
    """Rows from the ``melee`` block of ``<fixture>.dps.snap.json``: critical faces and multipliers, total W, damage-stat modifier (S12).

    The snapshot always evaluates the main-hand weapon as a melee weapon (see :func:`dps_parity`); ours is the ``weapon_main`` block of the
    sheet. Fixtures without a dps snapshot give no rows."""
    try:
        mel = snapshot(fixture, "dps").get("melee") or {}
    except FileNotFoundError:
        return []
    wm = values.get("weapon_main") or {}
    out = []
    for stat, key, ours in (("weapon_crit_faces", "critThreatFaces", wm.get("crit_faces")),
                            ("weapon_crit_mult", "critMultOnAll", wm.get("crit_mult")),
                            ("weapon_crit_mult_1920", "critMultOn1920", wm.get("crit_mult_1920")),
                            ("weapon_total_w", "totalW", wm.get("w")),
                            ("weapon_damage_stat_mod", "damageStatMod", wm.get("damage_mod"))):
        theirs = _num(mel.get(key))
        if theirs is not None:
            out.append(Row(fixture, "weapon", stat, theirs, _num(ours), None, f"melee.{key}", None, 0.0,
                           note="melee block of the dps snapshot (main-hand weapon read as melee)"))
    return out


def level20_rows(fixture: str) -> list:
    """Rows from ``<fixture>.stats.snap.json`` (kemton and zentek only): heroic level 20, point buy + race, no gear."""
    try:
        s20 = snapshot(fixture, "stats")
    except FileNotFoundError:
        return []
    from . import cache
    b = load_build(fixture)
    data = cache.load()
    rows = []
    bd = our_sheet(fixture)["breakdowns"]
    for up, lo in ABILITY_KEYS:
        theirs = s20["effectiveScores"][up]
        ours = sum(float(c.get("points", 0)) for c in bd.get(lo, []) if c.get("applied", True)
                   and c.get("source", "").split(":")[0].split(" (")[0] in ("Base", "Racial"))
        rows.append(Row(fixture, "level20", f"effective_{up}", float(theirs), ours, None, None, None, 0.0,
                        note="point buy + racial only (ours: Base and Racial rows of the breakdown)"))
    # BAB of the heroic classes from our class tables: sum of per-level progression
    ours_bab = heroic_bab(b, data)
    rows.append(Row(fixture, "level20", "bab", float(s20["bab"]), _num(ours_bab), None, None, None, 0.0,
                    note="heroic classes only, level 20"))
    return rows


def heroic_bab(build, data) -> float | None:
    """BAB at heroic level 20 from the cache class tables (``classes[name]["bab"]``, cumulative per class level)."""
    total = 0.0
    for cname, lv in build.class_levels.items():
        cls = data.classes.get(cname)
        table = (cls or {}).get("bab") or []
        if not table or lv <= 0:
            return None
        total += int(table[min(lv, len(table) - 1)])      # [E] ddobuilder-moteur §5.2: per-class floor, indexed by levels
    return float(total)


# --------------------------------------------------------------------------- adjudication
#: Known disagreements, checked against the Builder C++ (clone ``v2``) or the data files of both sides. Key: fixture
#: (``*`` = all) and stat-name prefix; the first match wins, so specific entries come first. Kinds:
#: ``theirs-wrong`` (ddo-builds deviates from the Builder rule), ``ours-wrong`` (a bug of ours that is still open),
#: ``input`` (different data version or import difference, neither engine is wrong), ``model`` (the two sides do not
#: measure the same thing), ``undecidable`` (no source settles it). Bugs of ours that were fixed in this wave are NOT
#: listed here: their rows now agree (see src#maint-parity-ddo-builds section 4).
VERDICTS: list = [
    {"fixture": "yings", "stat": "STR", "kind": "undecidable",
     "why": "ours applies the user stance 'Primal Scream' (+2 Morale STR/DEX/CON through a duplicated Type, two stacks of a "
            "'Stacks' table) and an artifact-filigree +2 STR; theirs applies neither. The Builder's own saved total is "
            "above both (30 vs 28 vs 26)",
     "source": "FuryOfTheWild.tree.xml (Primal Scream); BreakdownsPane.cpp:3325-3345"},
    {"fixture": "yings", "stat": "DEX", "kind": "undecidable", "why": "same Primal Scream / filigree cause as STR (Builder 65 vs ours 59 vs theirs 57)",
     "source": "see STR"},
    {"fixture": "yings", "stat": "CON", "kind": "undecidable", "why": "same Primal Scream cause as STR (Builder 63 vs ours 62 vs theirs 59)",
     "source": "see STR"},
    {"fixture": "*", "stat": "melee_power", "kind": "input",
     "why": "data version: Shintao 'To Seek Perfection' 15 vs 25, filigree 'Next Fall'/'Sucker Punch' 3 vs 5, set tiers",
     "source": "Shintao tree and SetBonuses.xml in both data sets"},
    {"fixture": "*", "stat": "save_", "kind": "theirs-wrong",
     "why": "theirs adds the ability modifier of the unmodified base score; the Builder uses the final ability total",
     "source": "BreakdownItemSave.cpp:133-139 (BaseStatToBonus of the ability breakdown Total())"},
    {"fixture": "*", "stat": "effective_", "kind": "theirs-wrong",
     "why": "stats.snap resolves the race of Bladeforged / Eladrin builds to human (no racial modifiers)",
     "source": "kemton/zentek.stats.snap.json raceResolved = human"},
    {"fixture": "kemton", "stat": "bab", "kind": "theirs-wrong",
     "why": "their BAB is 0 at level 20 for Arcane Trickster (class missing from their BAB table); the class BAB vector gives 15",
     "source": "ddobuilder-moteur.md 5.2 (per-class floor of Class.BAB[levels]); ArcaneTrickster.class.xml"},
    {"fixture": "*", "stat": "bab", "kind": "undecidable",
     "why": "both give the same heroic BAB or differ by rounding of fractional class vectors",
     "source": "ddobuilder-moteur.md 5.2"},
    {"fixture": "*", "stat": "ac", "kind": "model",
     "why": "theirs is a flat bonus list (no armor, shield, Dex, natural armor, percent); the Martial Sphere lines are a data "
            "version gap (their Feats.xml: +2 AC per stack; current data: +1% AC and +1 MRR per stack)",
     "source": "Feats.xml 'Past Life: Martial Sphere: *' in both data sets; BreakdownItemAC.cpp"},
    {"fixture": "*", "stat": "mrr", "kind": "input",
     "why": "Martial Sphere past lives give +1 MRR per stack in the current data and nothing in theirs; the Lunar Studies "
            "Stacks table is sensitive to the number of metamagic feats (ours 9, theirs 8)",
     "source": "Feats.xml (both versions); BreakdownsPane.cpp:3325-3345 (one stack per listed Type, duplicates included)"},
    {"fixture": "*", "stat": "prr", "kind": "input",
     "why": "ours adds the armor PRR derived from BAB (Light Armor: BAB x 1) and set bonuses of a newer data version",
     "source": "ddobuilder-moteur.md 5.3 (BreakdownItemPRR.cpp)"},
    {"fixture": "*", "stat": "hp", "kind": "input",
     "why": "residual: augment level scaling (Sapphire of False Life 54 vs 48), ClassLevel index of Stout of Heart (theirs "
            "reads index levels-1), and percent HP rounding (Builder: one rounding of the summed percent)",
     "source": "Effect.cpp:1049-1054 (ClassLevels used as index); BreakdownItemHitpoints.cpp:195-206"},
    {"fixture": "*", "stat": "doublestrike", "kind": "input",
     "why": "data version: selection 'Dark Imbuement' carries +2 Doublestrike/Doubleshot in their data, not in the current one",
     "source": "EnhancementTrees/Shadowdancer in both data sets"},
    {"fixture": "*", "stat": "doubleshot", "kind": "input",
     "why": "zentek: 'Inquisitive / No Holds Barred' is absent from our cache (+10); 'Dark Imbuement' data version (+2)",
     "source": "src#maint-notes-import (unmapped names); Shadowdancer tree"},
    {"fixture": "*", "stat": "ranged_power", "kind": "input",
     "why": "zentek: 'Inquisitive / No Holds Barred' absent from our cache; filigree/set tiers differ with the data version",
     "source": "src#maint-notes-import (unmapped names)"},
    {"fixture": "*", "stat": "sneak_dice", "kind": "undecidable",
     "why": "Arcane Trickster 'Sharp Magic' is a Stacks table fed by metamagic feats (each feat counts twice through its "
            "duplicated Type); the total depends on which feats count as metamagic",
     "source": "BreakdownsPane.cpp:3325-3345"},
    {"fixture": "*", "stat": "imbue_dice", "kind": "input",
     "why": "filigree set tiers ('The Long Shadow') and item set bonuses differ between data versions",
     "source": "SetBonuses.xml in both data sets"},
    {"fixture": "*", "stat": "healing_amp", "kind": "input",
     "why": "ours applies the Bladeforged -10 healing penalty and newer item data; the rest are data-version drifts",
     "source": "Bladeforged.race.xml / Feats.xml"},
    {"fixture": "*", "stat": "melee_speed", "kind": "model",
     "why": "compares ddo-builds 'melee speed %' with our 'alacrity' (Weapon_Alacrity); the two stat families differ",
     "source": "ddobuilder-moteur.md 5.0 routing table"},
    {"fixture": "maetrim", "stat": "spell_crit.", "kind": "input",
     "why": "their Monk class data grants 'Magical Training' at level 1 (+5); the current Monk class data does not",
     "source": "Classes/Monk.class.xml in both data sets (theirs line 47; absent in the cache)"},
    {"fixture": "yings", "stat": "spell_crit.", "kind": "input",
     "why": "their Monk class data grants 'Magical Training' at level 1 (+5); the current Monk class data does not",
     "source": "Classes/Monk.class.xml in both data sets (theirs line 47; absent in the cache)"},
    {"fixture": "*", "stat": "spell_crit.", "kind": "theirs-wrong",
     "why": "theirs multiplies a granted feat (Magical Training, five grants = 25); a granted copy of a feat that is already "
            "trained applies its effects only once",
     "source": "GrantedFeatsPane.cpp AddGrantedFeatEffect (stack counted, effects notified once); Class auto feats capped by MaxTimesAcquire"},
    {"fixture": "*", "stat": "spell_crit_damage", "kind": "input", "why": "newer Feats.xml / item data and the same GrantFeat rule",
     "source": "see spell_crit"},
    {"fixture": "*", "stat": "spell_power", "kind": "input",
     "why": "skill ranks (Spellcraft/Heal/Perform/Repair totals differ: ranks, tomes, Echoing Soul), Reaper-stance gating "
            "of the Dire Thaumaturge lines (stance-gated in the current data, ungated in theirs)",
     "source": "src#maint-notes-stats decision 7; Reaper tree XML in both data sets"},
    {"fixture": "*", "stat": "universal_spell_power", "kind": "input",
     "why": "Reaper-stance gating (+9 Reaper lines counted by theirs without the Reaper stance) and 'Implement in your hands'",
     "source": "src#maint-notes-stats decision 8"},
    {"fixture": "*", "stat": "spell_dc", "kind": "undecidable", "why": "net of their listed 'casting stat mod' line; the residual is the item/feat data version "
            "(for example Darstil's Gloves SpellFocusMastery 3 in theirs, 4 in the cache) and Past Life: Cleric",
     "source": "kemton/zentek.engine.snap.json spellDCs sources; Feats.xml in both data sets"},
    {"fixture": "*", "stat": "skill", "kind": "input", "why": "skill ranks and tomes", "source": "src#maint-notes-stats decision 7"},
    {"fixture": "*", "stat": "weapon_", "kind": "undecidable",
     "why": "the dps snapshot always reads the main-hand weapon as a melee weapon with its own damage-stat choice; ours reads the weapon's "
            "own ability plus the Weapon*Ability effects, so a ranged or caster weapon differs by construction",
     "source": "ddo-builds <fixture>.dps.snap.json melee block; parity.dps_parity docstring"},
]


def _check_race_resolved_human(r: Row) -> bool:
    """[E] The level-20 effective scores of a fixture whose stats snapshot resolved the race to human."""
    try:
        return str(snapshot(r.fixture, "stats").get("raceResolved", "")).lower() == "human"
    except FileNotFoundError:
        return False


def _check_bab_zero(r: Row) -> bool:
    """[E] kemton: their BAB really is 0 while ours is the class-vector value."""
    return r.theirs == 0 and (r.ours or 0) > 0


#: Value checks for the verdicts that can be verified against a row's own numbers. A verdict without an entry here is
#: attached by stat-name analogy only (``basis == "analogy"``): the cause was established on some rows of that stat and is
#: assumed for the others; nothing re-verifies it per row.
def _check_magical_training(r: Row) -> bool:
    """[E] spell_crit gap of a Monk fixture: theirs counts ``Magical Training`` (+5 per stack), the cache's Monk class does not grant it.

    Checked on the row's own numbers (the gap is a positive multiple of 5) and on the data (the class is in the build and the cache's
    ``auto_feats`` of Monk lacks the feat)."""
    try:
        from . import cache
        monk = cache.load().classes.get("Monk") or {}
        has = any((af.get("feat") or "") == "Magical Training" for af in monk.get("auto_feats") or ())
        gap = (r.theirs or 0) - (r.ours or 0)
        return (not has) and "Monk" in (load_build(r.fixture).class_levels or {}) and gap > 0 and abs(gap % 5) < 1e-9
    except Exception:  # noqa: BLE001 - report helper: any failure means the gap is not explained
        return False


def _check_spell_dc_data_version(r: Row) -> bool:
    """[M] spell_dc gap: ours exceeds theirs net of their listed base line by a small positive amount (item data version), on a fixture with
    spell DC rows of the same school family (the gap of a school is the gap of every school sharing its source)."""
    d = r.diff
    return d is not None and 0 < d <= 6


VERDICT_CHECKS: dict = {("*", "effective_"): _check_race_resolved_human, ("kemton", "bab"): _check_bab_zero,
                        ("maetrim", "spell_crit."): _check_magical_training, ("yings", "spell_crit."): _check_magical_training,
                        ("*", "spell_dc"): _check_spell_dc_data_version}


def apply_verdicts(rows: list) -> None:
    """Attach the first matching entry of :data:`VERDICTS` to every row that is not ``same`` or ``close``.

    The attached verdict is a copy carrying ``basis``: ``"checked"`` when a :data:`VERDICT_CHECKS` function confirmed it on
    the row's own values (a failed check skips the entry, so the row stays without a verdict), ``"analogy"`` otherwise.
    """
    for r in rows:
        if r.status in ("same", "close", "n/a"):
            continue
        for v in VERDICTS:
            if v["fixture"] in ("*", r.fixture) and r.stat.startswith(v["stat"]):
                chk = VERDICT_CHECKS.get((v["fixture"], v["stat"]))
                if chk is not None and not chk(r):
                    continue
                r.verdict = {**v, "basis": "checked" if chk is not None else "analogy"}
                break


def verdict_counts(rows: list) -> dict:
    """``{kind: {"checked": n, "analogy": n}}`` over the rows that carry a verdict."""
    out: dict = {}
    for r in rows:
        if r.verdict:
            out.setdefault(r.verdict["kind"], {"checked": 0, "analogy": 0})[r.verdict["basis"]] += 1
    return out


# --------------------------------------------------------------------------- DPS
def spearman(xs: list, ys: list) -> float:
    """Spearman rank correlation (average ranks for ties); ``nan`` for fewer than 2 points or a constant series."""
    def ranks(a):
        order = sorted(range(len(a)), key=lambda i: a[i])
        r = [0.0] * len(a)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and a[order[j + 1]] == a[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2 + 1
            i = j + 1
        return r
    if len(xs) < 2 or len(xs) != len(ys):
        return float("nan")
    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    sx = sum((a - mx) ** 2 for a in rx)
    sy = sum((b - my) ** 2 for b in ry)
    if sx == 0 or sy == 0:
        return float("nan")
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / (sx * sy) ** 0.5


def pairwise_agreement(xs: list, ys: list) -> tuple:
    """``(agreeing pairs, pairs)``: pairs of points ordered the same way by both series (ties count as disagreeing)."""
    agree = total = 0
    for i in range(len(xs)):
        for j in range(i + 1, len(xs)):
            total += 1
            agree += (xs[i] - xs[j]) * (ys[i] - ys[j]) > 0
    return agree, total


def dps_parity(fixtures=None) -> dict:
    """Our damage against ``<fixture>.dps.snap.json`` on the given fixtures.

    Theirs ``auto``: ``melee.totalAutoDPS`` (the snapshot always evaluates the main-hand weapon as melee), ``best``: the
    larger of that and the best single spell/SLA ``standaloneDPS``. Ours: ``damage.evaluate`` ``dps_auto`` and
    ``dps_total`` of the engine picked by ``damage.detect_engine``. Returns rows, ratios and the Spearman values.
    """
    from . import damage
    names = list(fixtures or FIXTURES)
    rows = []
    for n in names:
        b = load_build(n)
        sheet = our_sheet(n)
        sc = snapshot_scenario(b)
        engine, _ = damage.detect_engine(b, sheet)
        res = damage.evaluate(sheet, engine, sc)
        d = snapshot(n, "dps")
        mel = d.get("melee") or {}
        auto_t = _num(mel.get("totalAutoDPS"))
        best_spell = max((a["standaloneDPS"] for a in d.get("abilities", [])), default=0.0)
        rows.append({"fixture": n, "engine": engine, "ours_auto": res["dps_auto"], "ours_total": res["dps_total"],
                     "theirs_auto": auto_t, "theirs_best_ability": best_spell,
                     "theirs_best": max(auto_t or 0.0, best_spell),
                     "theirs_hit": _num(mel.get("avgPerHit")), "ours_hit": res.get("per_hit"),
                     "theirs_apm": _num(mel.get("totalEffectivePerMin")),
                     "ours_apm": (res.get("hits_per_s") or 0) * 60})
    out = {"rows": rows}
    ok = [r for r in rows if r["theirs_auto"]]
    out["spearman_auto"] = spearman([r["ours_auto"] for r in ok], [r["theirs_auto"] for r in ok])
    out["spearman_total_vs_best"] = spearman([r["ours_total"] for r in rows], [r["theirs_best"] for r in rows])
    out["pairs_auto"] = pairwise_agreement([r["ours_auto"] for r in ok], [r["theirs_auto"] for r in ok])
    out["pairs_total_vs_best"] = pairwise_agreement([r["ours_total"] for r in rows], [r["theirs_best"] for r in rows])
    for r in rows:
        r["ratio_hit"] = (r["ours_hit"] / r["theirs_hit"]) if r["theirs_hit"] and r["ours_hit"] else None
        r["ratio_apm"] = (r["ours_apm"] / r["theirs_apm"]) if r["theirs_apm"] and r["ours_apm"] else None
        r["ratio_auto"] = (r["ours_auto"] / r["theirs_auto"]) if r["theirs_auto"] else None
        r["ratio_total"] = r["ours_total"] / r["theirs_best"] if r["theirs_best"] else None
    return out


# --------------------------------------------------------------------------- summary and CLI
def summary(rows: list) -> dict:
    """Counts by status over the rows that have both values."""
    out = {"same": 0, "close": 0, "off": 0, "diverge": 0, "n/a": 0}
    for r in rows:
        out[r.status] += 1
    comparable = sum(out[k] for k in ("same", "close", "off", "diverge"))
    out["comparable"] = comparable
    out["within"] = out["same"] + out["close"]
    out["net_rows"] = sum(1 for r in rows if r.offset and r.status != "n/a")      # compared net of a listed base line
    return out


def _fmt(x, w=9):
    if x is None:
        return f"{'-':>{w}}"
    return f"{x:>{w}.1f}" if abs(x - round(x)) > 1e-9 else f"{int(round(x)):>{w}d}"


def format_rows(rows: list, show_all: bool = False) -> str:
    """Fixed-width English table of rows (``close``/``same`` hidden unless ``show_all``)."""
    lines = [f"{'group':<10}{'stat':<30}{'theirs':>9}{'ours':>9}{'diff':>9}{'builder':>9}  {'status':<8} verdict"]
    for r in rows:
        if not show_all and r.status in ("same", "close", "n/a") and r.group != "abilities":
            continue
        d = r.diff
        vtxt = ""
        if r.verdict:
            vtxt = f"{r.verdict['kind']} ({r.verdict.get('basis', 'analogy')}): {r.verdict['why']}"
        lines.append(f"{r.group:<10}{r.stat:<30}{_fmt(r.theirs)}{_fmt(r.ours)}"
                     f"{(('%+.1f' % d) if d is not None else '-'):>9}{_fmt(r.builder)}  {r.status:<8} {vtxt}")
    return "\n".join(lines)


def format_sources(fixture: str, row: Row) -> str:
    """Source-by-source diff block of one row."""
    if not row.their_key or not row.our_key:
        return ""
    snap = snapshot(fixture, "engine")
    node = _node(snap, row.their_key)
    ours = our_sheet(fixture)["breakdowns"].get(row.our_key, [])
    d = source_diff(their_entries(node), our_entries(ours))
    out = [f"  sources of {row.stat}: theirs base {d['base'][0]:g} / ours base {d['base'][1]:g}"]
    for t, o in d["matched"]:
        flag = "" if abs(t["value"] - o["value"]) < 1e-9 else "   <-- value differs"
        tflag = "" if t["bonus"].lower() == o["bonus"].lower() else f" (type {t['bonus']} vs {o['bonus']})"
        out.append(f"    = {t['value']:>7g} | {o['value']:>7g}  {t['name'][:52]}{tflag}{flag}")
    for t in d["only_theirs"]:
        out.append(f"    T {t['value']:>7g} |         -  {t['name'][:60]} [{t['bonus']}]")
    for o in d["only_ours"]:
        out.append(f"    O         - | {o['value']:>7g}  {o['name'][:60]} [{o['bonus']}]")
    return "\n".join(out)


def report(fixtures=None, stat: str | None = None, detail: bool = False, show_all: bool = False) -> str:
    """Full English report for the CLI."""
    out = []
    for n in fixtures or FIXTURES:
        b = load_build(n)
        raw = b.raw or {}
        out.append(f"== {n}: {b.race}, {dict(b.class_levels)}, level {b.level}, gear set {raw.get('gear_set')!r}, "
                   f"guild level {raw.get('guild_level')}, {len(b.stances)} stances")
        rows = compare(n, with_skills=(stat or "").startswith("skill"))
        if stat:
            rows = [r for r in rows if stat.lower() in r.stat.lower() or stat.lower() == r.group]
            show_all = True
        out.append(format_rows(rows, show_all))
        s = summary(rows)
        out.append(f"-- {s['within']}/{s['comparable']} within tolerance "
                   f"(same {s['same']}, close {s['close']}, off {s['off']}, diverge {s['diverge']}; "
                   f"{s['net_rows']} rows compared net of their listed base line)")
        vc = verdict_counts(rows)
        if vc:
            out.append("-- verdicts: " + ", ".join(f"{k} {v['checked']} checked + {v['analogy']} by analogy" for k, v in vc.items()))
        if detail or stat:
            for r in rows:
                if r.status in ("off", "diverge") or stat:
                    blk = format_sources(n, r)
                    if blk:
                        out.append(blk)
        out.append("")
    return "\n".join(out)


def format_dps(res: dict) -> str:
    """English table for :func:`dps_parity`."""
    lines = [f"{'fixture':<9}{'engine':<10}{'ours auto':>11}{'theirs auto':>12}{'ratio':>7}{'hit x':>7}{'apm x':>7}"
             f"{'ours total':>12}{'theirs best':>12}{'ratio':>7}"]
    for r in res["rows"]:
        lines.append(f"{r['fixture']:<9}{r['engine']:<10}{r['ours_auto']:>11.0f}{(r['theirs_auto'] or 0):>12.0f}"
                     f"{(r['ratio_auto'] or 0):>7.2f}{(r['ratio_hit'] or 0):>7.2f}{(r['ratio_apm'] or 0):>7.2f}"
                     f"{r['ours_total']:>12.0f}{r['theirs_best']:>12.0f}{(r['ratio_total'] or 0):>7.2f}")
    lines.append(f"Spearman (auto, n={len([r for r in res['rows'] if r['theirs_auto']])}): {res['spearman_auto']:.2f}; "
                 f"(ours total vs theirs best, n={len(res['rows'])}): {res['spearman_total_vs_best']:.2f}")
    lines.append("Pairs ordered the same: auto %d/%d, total vs best %d/%d." % (*res["pairs_auto"], *res["pairs_total_vs_best"]))
    lines.append("Caveat: n=4 points in two clusters (crossbow builds against handwraps monks), so a high Spearman on auto "
                 "mostly says the clusters are ordered; the engines disagree on the crossbow builds (auto ratio 0.25 to 0.48) "
                 "and 'total vs best' is NOT a ranking agreement (their best ability is a spell/SLA we do not model).")
    return "\n".join(lines)


def main(argv=None) -> int:
    """CLI: ``python -m ddoengine.parity [--fixture kemton] [--stat hp] [--detail] [--dps] [--all]``."""
    import argparse
    ap = argparse.ArgumentParser(prog="python -m ddoengine.parity",
                                 description="Parity of our engine against the ddo-builds engine on its 4 fixtures.")
    ap.add_argument("--fixture", action="append", choices=list(FIXTURES), help="fixture(s); default all")
    ap.add_argument("--stat", help="substring of a stat name (or a group); shows the source-by-source diff")
    ap.add_argument("--detail", action="store_true", help="source diff of every disagreement")
    ap.add_argument("--all", action="store_true", help="also list rows that agree")
    ap.add_argument("--dps", action="store_true", help="DPS ranking parity instead of the stat table")
    args = ap.parse_args(argv)
    if args.dps:
        print(format_dps(dps_parity(args.fixture)))
        return 0
    print(report(args.fixture, args.stat, args.detail, args.all))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
