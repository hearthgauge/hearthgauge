"""Paths and the JSON/XML tables: rules.json / spells.json / slas.json loading (_CACHE), Spells.xml parsing, dice conflicts and build_tables().
Depends on nothing else in the package; every other submodule reads data through here.
"""
from __future__ import annotations

import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent.parent
DATA = ROOT / "data" / "spells"
XML = ROOT / "data" / "ddobuilder" / "Output" / "DataFiles" / "Spells.xml"

_CACHE: dict = {}


def rules() -> dict:
    """data/spells/rules.json (memoised)."""
    if "rules" not in _CACHE:
        _CACHE["rules"] = json.loads((DATA / "rules.json").read_text(encoding="utf-8"))
    return _CACHE["rules"]


def compendium() -> dict:
    """data/spells/compendium.json ``spells`` (memoised): per-spell cooldown (with per-class values), SP cost and DoT stacks read from the
    ddocompendium.com spell pages after U81.4 [E]. Empty dict when the file is absent."""
    if "compendium" not in _CACHE:
        f = DATA / "compendium.json"
        _CACHE["compendium"] = json.loads(f.read_text(encoding="utf-8")).get("spells", {}) if f.exists() else {}
    return _CACHE["compendium"]


def compendium_cooldown(name: str, cls: str | None) -> float | None:
    """Cooldown of a class spell for the class that casts it [E compendium]: the class value, else the page default ('*'), else the single value,
    else the slowest listed class (conservative when the caster's class is not listed). None when the page gives none."""
    c = compendium().get(name)
    if not c:
        return None
    by = c.get("cooldown_by_class") or {}
    if cls and cls in by:
        return float(by[cls])
    if "*" in by:
        return float(by["*"])
    if c.get("cooldown_s") is not None:
        return float(c["cooldown_s"])
    return max(by.values()) if by else None


def dot_stacks(name: str, e: dict) -> int:
    """How many instances of a DoT can tick at once on one target: the entry's own ``stacks`` (tree texts), else the compendium page
    ('Stacks up to N times') [E], else 1 (one instance at a time, the old rule, D)."""
    d = e.get("dot") or {}
    if d.get("stacks"):
        return int(d["stacks"])
    c = compendium().get(name) or {}
    return int(c.get("dot_stacks") or 1)


def spell_slots(cls: str, class_level: int) -> list:
    """Spell slots (or spells known) per spell level of ``cls`` at ``class_level`` (data/spells/spell_slots.json, DDO Builder class files) [E]; [] when unknown."""
    if "spell_slots" not in _CACHE:
        f = DATA / "spell_slots.json"
        rows = json.loads(f.read_text(encoding="utf-8")).get("classes", {}) if f.exists() else {}
        local = DATA.parent / "cache" / "spell_slots.json"       # the public copy ships the table without its class rows: the setup writes them here
        if not rows and local.exists():
            rows = json.loads(local.read_text(encoding="utf-8")).get("classes", {})
        _CACHE["spell_slots"] = rows
    rows = _CACHE["spell_slots"].get(cls) or {}
    lv = max((int(k) for k in rows if int(k) <= int(class_level)), default=None)
    return list(rows[str(lv)]) if lv is not None else []


def tree_mech() -> dict:
    """data/spells/tree_mechanics.json (memoised): damage mechanics of enhancement and destiny trees that Spells.xml and slas.json miss
    (wave engine-dps-fidelity, 2026-12-06). Sections: ``spells`` (SLAs, Epic Strikes and tree spells with their own dice, cost, cooldown and
    ownership keys), ``overrides`` (an owned enhancement changes the dice, ceiling or damage of a spell), ``riders`` (extra dice on every cast of
    some spells), ``procs`` (rate-limited extra blasts on spellcast: destiny mantles, Attune the Arcane), ``actives`` (clickies that raise Spell
    Power or crits for part of the window, priced by their uptime). Every row carries ``ev`` and ``src`` (tree file and line)."""
    if "tree_mech" not in _CACHE:
        f = DATA / "tree_mechanics.json"
        _CACHE["tree_mech"] = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    return _CACHE["tree_mech"]


_PRIMER = re.compile(r"Primer Element:\s*(\w+)")


def tables() -> tuple:
    """(spells, slas): dict name -> entry and list of SLA rows, read from data/spells/*.json (memoised)."""
    if "spells" not in _CACHE:
        _CACHE["spells"] = {s["name"]: s for s in json.loads((DATA / "spells.json").read_text(encoding="utf-8"))}
        _CACHE["slas"] = json.loads((DATA / "slas.json").read_text(encoding="utf-8"))
        for s in _CACHE["spells"].values():                         # Bombardier primer element, read from the Spells.xml description prefix "Primer Element: X" [E], engine loop 135
            m = _PRIMER.match(s.get("desc") or "")
            if m and not s.get("primer"):
                s["primer"] = m.group(1)
        for k, v in rules().get("extra_spells", {}).items():        # hand-entered spells whose Spells.xml row has no damage block
            _CACHE["spells"].setdefault(k, v)
        for k, v in tree_mech().get("spells", {}).items():         # tree SLAs / Epic Strikes missing from Spells.xml (tree texts, E)
            if k.startswith("_"):
                continue
            entry = {"name": k, "school": v.get("school"), "parts": v["parts"], "max_cl": v.get("max_cl"), "cost_xml": None,
                     "metamagics": v.get("metamagics", []), "save": v.get("save"), "cooldown_desc": v.get("cooldown_s"), "cost_desc": v.get("sp"),
                     "dot": v.get("dot"), "desc": v.get("text", ""), "level_by_class": {}, "cost_by_class": {}, "text_parsed": True,
                     "epic_strike": bool(v.get("epic_strike")), "hits": v.get("hits"), "area": v.get("area"), "max_targets": v.get("max_targets"), "per": v.get("per", "caster level"),
                     "_ev": v.get("ev"), "_src": v.get("src")}
            if k in _CACHE["spells"] and not v.get("replace"):
                continue
            _CACHE["spells"][k] = entry
            # a replaced SLA row of the derived table (slas.json) is dropped, not shadowed (first-match lookups see only the override); only rows of the override's own tree and owner keys
            if v.get("replace") and v.get("own"):
                _CACHE["slas"] = [r for r in _CACHE["slas"] if not (r["spell"] == k and r["enh"] in v["own"] and r.get("tree") == v.get("tree") and not r.get("tree_mech"))]
            for key in v.get("own", []):
                _CACHE["slas"].append({"enh": key, "tree": v.get("tree"), "spell": k, "class": "None", "sp": float(v.get("sp") or 0.0),
                                       "max_cl": float(v.get("max_cl") or 0.0), "cooldown": float(v.get("cooldown_s") or 0.0), "ranks_listed": 1,
                                       "tree_mech": True, "via": v.get("via", "sla")})
        for k, v in rules().get("max_cl_u814", {}).get("rows", {}).items():      # [E|M] per row (max_cl_ev), U81.4 release notes: damage spells max CL 20 (25 single target), 2026-12-13
            if k in _CACHE["spells"] and v.get("v"):
                _CACHE["spells"][k] = dict(_CACHE["spells"][k], max_cl=v["v"], max_cl_ev=v.get("ev"))
        for k, v in rules().get("dice_overrides", {}).items():      # reviewed dice conflicts (design 2.4 Q6): only rows with apply true and a parts list
            # a row may also set max_cl, hits (strikes on one target per cast: Meteor Swarm's 4 meteors) and dot, 2026-12-06
            if isinstance(v, dict) and v.get("apply") and any(v.get(f) for f in ("parts", "max_cl", "hits", "dot")) and k in _CACHE["spells"]:
                upd = {f: v[f] for f in ("parts", "max_cl", "hits", "dot") if v.get(f)}
                _CACHE["spells"][k] = dict(_CACHE["spells"][k], **upd, dice_overridden=True, _override_src=v.get("src"))
        for v in rules().get("sla_overrides", {}).get("rows", []):      # [E|C] per row (ev, src): U81.4 max CL / cooldown, and the SP cost, of a tree SLA whose Builder XML row keeps an old number, 2026-12-14; sp since engine loop 71, 2026-12-15
            for r in _CACHE["slas"]:
                if r["enh"] == v["enh"] and not r.get("tree_mech"):
                    r.update({f: float(v[f]) for f in ("max_cl", "cooldown", "sp") if v.get(f) is not None}, sla_ev=v.get("ev"))
    return _CACHE["spells"], _CACHE["slas"]


# --------------------------------------------------------------------------- table generation
_HEAL = re.compile(r"^(Curative Admixture: Cure|Cure |Heal|Vigor|Greater Vigor|Lesser Vigor|Regenerate|Panacea|Healing |Wall of Healing|"
                   r"Rejuvenation|Close Wounds|Renewal|Repair |Reconstruct|Deconstruct|Protection|Stoneskin|Toughen|Fire Shield)", re.I)
_TXT_DICE = re.compile(r"(\d+)d(\d+)(?:\s*\+\s*(\d+))?\s+(?:points of\s+)?([A-Za-z]+)\s+damage\s+per\s+(caster|character)\s+level", re.I)


def _ival(x, d=0):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return d


def _dice(el):
    if el is None:
        return None
    return [_ival(el.findtext("Number")), _ival(el.findtext("Sides")), _ival(el.findtext("Bonus"))]


def _xml_parts(s, desc: str) -> tuple:
    """Damage parts of a Spells.xml row: the SpellDamage dice, else (Epic Strike / SLA rows) the 'NdS per caster level' text. Returns (parts, text_parsed)."""
    parts = []
    for sd in s.findall("SpellDamage"):
        sdice = sd.find("SpellDice")
        if sdice is None:
            continue
        step = sdice.findtext("PerCasterLevels")
        parts.append({"damage": sd.findtext("Damage") or "", "power": sd.findtext("SpellPower") or sd.findtext("Damage") or "",
                      "base": _dice(sdice.find("BaseDice")), "bonus": _dice(sdice.find("BonusDice")), "step": _ival(step) if step else None})
    text_parsed = False
    if not parts:
        m = _TXT_DICE.search(desc)
        if m and re.search(r"Epic Strike|SLA", desc):
            parts = [{"damage": m.group(4).capitalize(), "power": m.group(4).capitalize(), "base": None,
                      "bonus": [int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)], "step": None}]
            text_parsed = True
    return parts, text_parsed


def _parse_xml_spell(s) -> dict | None:
    name = s.findtext("Name")
    desc = " ".join((s.findtext("Description") or "").split())
    parts, text_parsed = _xml_parts(s, desc)
    if not parts:
        return None
    if _HEAL.search(name or "") or (all(p["power"] in ("Positive", "Repair", "Rust", "All", "Adamantine", "") for p in parts)
                                    and not re.search(r"Slay|Harm|Disrupt", name or "")):
        return None
    cd = re.search(r"[Cc]ool ?down:?\s*(?:of\s*)?\[?((?:\d+/)*\d+)\]?\s*(mins?|minutes?|seconds?)?", desc)
    cost_d = re.search(r"(?:[Cc]osts?|Spell Point Cost|Activation [Cc]ost):?\s*\[?(\d+)", desc)
    ticks = re.search(r"every (\d+) seconds", desc)
    dur = re.search(r"(?:for|lasts?|duration of)\s+(\d+) seconds", desc)
    dc = s.find("SpellDC")
    metas = [t for t in ("Empower", "Maximize", "Intensify", "Quicken", "Embolden", "Heighten", "Enlarge") if s.find(t) is not None]
    return {
        "name": name, "school": s.findtext("School") or "", "parts": parts, "text_parsed": text_parsed,
        "max_cl": _ival(s.findtext("MaxCasterLevel"), 0) or None, "cost_xml": _ival(s.findtext("Cost"), 0) or None,
        "metamagics": metas, "save": ({"type": dc.findtext("DCType"), "versus": dc.findtext("DCVersus")} if dc is not None else None),
        "cooldown_desc": (float(cd.group(1).split("/")[-1]) * (60.0 if (cd.group(2) or "").startswith("min") else 1.0)) if cd else None, "cost_desc": int(cost_d.group(1)) if cost_d else None,
        "dot": ({"interval": int(ticks.group(1)), "duration": int(dur.group(1))} if (ticks and dur) else None),
        "desc": desc[:260],
        **({"primer": _PRIMER.match(desc).group(1)} if _PRIMER.match(desc) else {}),
    }


_DICE = re.compile(r"(?<![\d.])(\d+)d(\d+)(?:\s*\+\s*(\d+))?")
_DICE_SKIP = re.compile(r"(?:max(?:imum)?(?: of)?|up to|to a max|total of|capped at)\s*$", re.I)


_DESC_DICE: dict = {}


def _desc_dice(raw: str) -> list:
    """The dice expressions of a spell description that count for :func:`dice_conflicts` (outside 'max of ...' totals, at most 12 dice), as ``(n, s, b)``. A pure function of
    the text, memoised by it (engine loop 12: ``spell_rotation`` asked for every spell's dice about 12,000 times in a leveling proposal)."""
    hit = _DESC_DICE.get(raw)
    if hit is None:
        desc = " ".join(raw.split())
        hit = []
        for m in _DICE.finditer(desc):
            if _DICE_SKIP.search(desc[max(0, m.start() - 16):m.start()]):
                continue
            t = (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
            if t[0] > 12:
                continue
            hit.append(t)
        if len(_DESC_DICE) >= 4096:
            _DESC_DICE.clear()
        _DESC_DICE[raw] = hit
    return list(hit)


#: Module state of :func:`dice_conflicts` on the loaded tables (mutated, never rebound; engine loop 18): ``ref`` the spells dict, its size and the rules object (the scan reads the rules only through the ``dice_overridden`` flag set at load, but the memo follows both like ``_class_spells``), kept alive so that its id cannot
#: be reused, ``rows`` the stored result.
_DICE_MEMO: dict = {"ref": None, "rows": None}


def dice_conflicts(spells=None) -> list:
    """Spells.xml damage dice against the dice written in the same spell's description (design 2.4 Q6): a regex cross-check of every parsed row. A conflict is a
    description dice expression (n d s + b, outside 'max of ...' totals) whose (n, s, b) matches NO dice of the XML parts while no XML dice has the same (n, s) or the
    bonus differs: e.g. Incinerating Wave XML 1d3+1 vs text 1d6+3, Ki Bolt XML 1d6 Force vs text 1d4. Returns [{spell, xml: [[n, s, b]], text: [[n, s, b]], kind}].
    Unreviewed: the XML row is kept unless rules.json dice_overrides applies an override [E for the detection, D for which side is right].
    On the loaded tables (``spells`` None) the result is memoised (2.5 ms per scan, once per rotation report; engine loop 18, no output change): a hit returns a copy that
    shares no list or dict with the stored result."""
    if spells is None:
        sp = tables()[0]
        ref = _DICE_MEMO["ref"]
        if ref is None or ref[0] is not sp or ref[1] != len(sp) or ref[2] is not rules():
            _DICE_MEMO["rows"] = _dice_conflicts_scan(sp)
            _DICE_MEMO["ref"] = (sp, len(sp), rules())
        return [{"spell": r["spell"], "xml": [list(x) for x in r["xml"]], "text": [list(x) for x in r["text"]], "kind": r["kind"]} for r in _DICE_MEMO["rows"]]
    return _dice_conflicts_scan(spells)


def _dice_conflicts_scan(spells: dict) -> list:
    """The scan behind :func:`dice_conflicts`."""
    out = []
    for name, e in spells.items():
        xml = set()
        for p in e.get("parts", []):
            for k in ("base", "bonus"):
                d = p.get(k)
                if d and (d[0] or d[1]):
                    xml.add((d[0], d[1], d[2] if len(d) > 2 else 0))
        if not xml or e.get("dice_overridden"):        # an applied rules.json override is a reviewed conflict (Iceberg, Thunderstroke post-U81.4), 2026-12-06
            continue
        txt = _desc_dice(e.get("desc") or "")
        bad = [t for t in txt if t not in xml and not any(x[0] == t[0] and x[1] == t[1] and x[2] == t[2] for x in xml)]
        if bad and not any(t in xml for t in txt):
            out.append({"spell": name, "xml": sorted(map(list, xml)), "text": sorted(map(list, set(txt))), "kind": "dice differ"})
    return sorted(out, key=lambda r: r["spell"])


def build_tables(write: bool = True) -> tuple:
    """Regenerate spells.json / slas.json. Needs data/ddobuilder (Spells.xml) and the cache (cache.load())."""
    import xml.etree.ElementTree as ET
    from .. import cache
    data = cache.load()
    root = ET.parse(XML).getroot()
    spells = []
    for s in root:
        e = _parse_xml_spell(s)
        if not e:
            continue
        cs = data.spells.get(e["name"], {})
        e["level_by_class"] = cs.get("level_by_class", {})
        e["cost_by_class"] = cs.get("cost_by_class", {})
        spells.append(e)
    slas = []
    for tname, tr in data.trees.items():
        for it in tr["items"]:
            groups = [(it["name"], it.get("effects", []))] + [(it["name"] + " / " + x["name"], x.get("effects", [])) for x in it.get("selections", []) or []]
            for enh, effs in groups:
                for ef in effs:
                    if "SpellLikeAbility" not in ef["types"] or not ef["items"]:
                        continue
                    am = ef["amount"]
                    sets = [am[i:i + 4] for i in range(0, len(am) - 3, 4)] or [[0, 0, 0, 0]]
                    best = min(sets, key=lambda a: (a[3] if a[3] > 0 else 999))
                    slas.append({"enh": enh, "tree": tname, "spell": ef["items"][0], "class": ef["items"][1] if len(ef["items"]) > 1 else "None",
                                 "sp": best[1], "max_cl": best[2], "cooldown": best[3], "ranks_listed": len(sets)})
    if write:
        DATA.mkdir(parents=True, exist_ok=True)
        (DATA / "spells.json").write_text(json.dumps(spells, indent=1, ensure_ascii=False), encoding="utf-8")
        (DATA / "slas.json").write_text(json.dumps(slas, indent=1, ensure_ascii=False), encoding="utf-8")
        _CACHE.pop("spells", None)
        (DATA / "dice_conflicts.json").write_text(json.dumps({"_doc": "Spells.xml dice vs description text (spells.dice_conflicts, design 2.4 Q6); regenerated by --build-tables. Not applied: only rules.json dice_overrides rows with apply true change a spell.",
                                                              "conflicts": dice_conflicts({e["name"]: e for e in spells})}, indent=1, ensure_ascii=False), encoding="utf-8")
    return spells, slas
