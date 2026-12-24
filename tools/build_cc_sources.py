"""Build ``data/leveling/cc-sources.json``: the crowd-control sources read by criterion K9 (round 7 design 3.2, WP9).

Offline, deterministic, no network. Reads the DDO Builder data through ``ddoengine.cache`` (``Spells.xml``, ``Classes/*.class.xml``,
``Feats.xml``, ``ItemBuffs.xml`` are already parsed there). A source is kept when its description names a CC effect (paralysis / hold,
stun, sleep, daze, fear, slow) and it carries a saving-throw DC (spells, feats) or its own DC text (weapon buffs).

Row schema (design 3.2 K9 plus additive fields): ``{name, kind: spell|feat|enhancement|item, class, castable_level, school,
save: Fort|Will|Ref|none, dc, effect, duration_s, cooldown_s, sp_cost, evidence}`` and the additive ``spell_level``,
``duration_per_cl_s``, ``proc_chance``, ``dc_ability``, ``source``. ``castable_level`` is the CLASS level at which the class gets the
spell (first class level with a slot of the spell's level, ``Classes/*.class.xml`` SpellSlots); ``class`` is ``"*"`` for sources not
tied to a class. ``cooldown_s`` is 0 for spells (no cooldown in the data) and a documented hypothesis [D] for feats. ``duration_s`` and
``duration_per_cl_s`` are parsed from the description ("6 seconds per caster level", "for 20 seconds"); a duration that cannot be
parsed is left 0 and the row flagged ``duration_unparsed``.

    python3 tools/build_cc_sources.py            # write data/leveling/cc-sources.json
    python3 tools/build_cc_sources.py --check    # exit 1 if the committed file differs from a fresh build
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "leveling" / "cc-sources.json"

EFFECTS = (   # (effect, regex on the lowercase description); first match wins, order = severity
    ("Paralyze", r"paraly[sz]|\bheld\b|freezes in place|\bhold\b"),
    ("Stun", r"\bstun"),
    ("Sleep", r"\bsleep|slumber|fall asleep"),
    ("Daze", r"\bdaze|\bdazed"),
    ("Fear", r"\bfear|terrif|panic|frighten|cower|flee"),
    ("Slow", r"\bslow"),
)
#: spells whose text mentions a CC word but are not CC on enemies (cures, buffs, self-protection)
SKIP_START = re.compile(r"^(this spell )?(frees|removes|cures|protects|grants|gives|ends|dispels)\b", re.I)
SKIP_NAMES = re.compile(r"(^|\s)(panacea|phantasmal killer|freedom|remove|neutralize|protection|dispel|death ward|greater heroism|heroism)\b", re.I)
SAVE_OF = {"fortitude": "Fort", "fort": "Fort", "reflex": "Ref", "will": "Will"}
#: [D] feat CC cooldowns are not in the data; Stunning Blow and the like are tactical attacks with a short shared cooldown
FEAT_COOLDOWN_S = 6.0
FEAT_DURATION_S = 6.0
EVIDENCE_SPELL = "M"       # the save type, DC rule and class level come from the XML; effect class and duration from the description text
EVIDENCE_FEAT = "D"


def _duration(desc: str) -> tuple[float, float, bool]:
    """(base seconds, seconds per caster level, parsed) from a description."""
    d = desc.lower().replace("\n", " ")
    m = re.search(r"(\d+)\s*seconds?\s*(?:\+|plus)\s*(\d+)\s*seconds?\s*per\s*caster\s*level", d)
    if m:
        return float(m.group(1)), float(m.group(2)), True
    m = re.search(r"(\d+)\s*seconds?\s*per\s*caster\s*level", d)
    if m:
        return 0.0, float(m.group(1)), True
    m = re.search(r"(?:for|lasts?|duration of|maximum of)\s*(?:up to\s*)?(\d+)\s*seconds?", d)
    if m:
        return float(m.group(1)), 0.0, True
    m = re.search(r"(\d+)\s*seconds?", d)
    if m:
        return float(m.group(1)), 0.0, True
    m = re.search(r"(\d+)\s*minutes?", d)
    if m:
        return 60.0 * float(m.group(1)), 0.0, True
    return 0.0, 0.0, False


def _effect_of(desc: str) -> str | None:
    d = desc.lower()
    first = d.split(".")[0]
    for eff, rx in EFFECTS:
        if re.search(rx, first) or re.search(rx, d[:240]):
            return eff
    return None


def _first_class_level(classes: dict, cls: str, spell_level: int) -> int | None:
    """First class level with a spell slot of ``spell_level`` (Classes/*.class.xml SpellSlots), else None."""
    slots = (classes.get(cls) or {}).get("spell_slots") or {}
    for lv in sorted(slots, key=lambda x: int(x)):
        row = slots[lv]
        if len(row) >= spell_level and row[spell_level - 1] > 0:
            return int(lv)
    return None


def build_rows() -> list[dict]:
    from ddoengine import cache
    import xml.etree.ElementTree as ET
    D = cache.load()
    spells_xml = ET.parse(Path(cache.DATA_DIR) / "Spells.xml").getroot()
    descs = {s.findtext("Name"): (s.findtext("Description") or "") for s in spells_xml.findall("Spell")}
    rows: list[dict] = []
    for name in sorted(D.spells):
        e = D.spells[name]
        dc = e.get("dc") or {}
        desc = descs.get(name, "")
        vs = str(dc.get("versus") or "").lower()
        save = SAVE_OF.get(vs)
        if not dc or not save or str(dc.get("type", "")).lower().startswith("half"):
            continue
        if SKIP_START.match(desc.strip()) or SKIP_NAMES.search(name):
            continue
        eff = _effect_of(desc)
        if eff is None:
            continue
        base, per_cl, ok = _duration(desc)
        for cls, lv in sorted((e.get("level_by_class") or {}).items()):
            sl = abs(int(lv))
            if sl < 1:
                continue
            cl = _first_class_level(D.classes, cls, sl)
            if cl is None:
                continue
            sp = (e.get("cost_by_class") or {}).get(cls)
            rows.append({
                "name": name, "kind": "spell", "class": cls, "castable_level": cl, "spell_level": sl, "school": e.get("school") or "",
                "save": save, "dc": None, "dc_ability": (D.classes.get(cls) or {}).get("casting_stat"), "effect": eff,
                "duration_s": base, "duration_per_cl_s": per_cl, "cooldown_s": 0.0, "sp_cost": sp, "proc_chance": 1.0,
                "evidence": EVIDENCE_SPELL if ok else "D", "flags": [] if ok else ["duration_unparsed"],
                "source": "Spells.xml SpellDC + Classes/*.class.xml SpellSlots (data/ddobuilder)",
            })
    for name in sorted(D.feats):
        f = D.feats[name]
        for dcr in f.get("dc") or []:
            t = str(dcr.get("DCType", ""))
            if not re.search(r"stun|trip|daze|paraly|sleep|fear|slow|hold", t, re.I):
                continue
            save = SAVE_OF.get(str(dcr.get("DCVersus", "")).lower())
            if not save:
                continue
            eff = "Stun" if re.search("stun", t, re.I) else "Paralyze" if re.search("paraly|hold", t, re.I) else _effect_of(t) or "Daze"
            amount = (dcr.get("Amount") or [None])[0]
            rows.append({
                "name": name, "kind": "feat", "class": "*", "castable_level": 1, "school": "", "save": save, "dc": amount,
                "dc_ability": dcr.get("ModAbility"), "effect": eff, "duration_s": FEAT_DURATION_S, "duration_per_cl_s": 0.0,
                "cooldown_s": FEAT_COOLDOWN_S, "sp_cost": 0, "proc_chance": 1.0, "evidence": EVIDENCE_FEAT,
                "flags": ["cooldown_hypothesis_D", "duration_hypothesis_D"],
                "source": "Feats.xml DC block (tactical attack); DC = Amount + ability modifier",
            })
            break
    # weapon buffs with their own DC text (ItemBuffs.xml): a proc, not an activation
    rows.append({
        "name": "Paralyzing (weapon)", "kind": "item", "class": "*", "castable_level": 1, "school": "", "save": "Will", "dc": 17,
        "dc_ability": None, "effect": "Paralyze", "duration_s": 60.0, "duration_per_cl_s": 0.0, "cooldown_s": 0.0, "sp_cost": 0,
        "proc_chance": 0.05, "evidence": "D", "flags": ["proc_chance_hypothesis_D", "owned_only_if_listed"],
        "source": "ItemBuffs.xml 'Paralyzing': DC 17 Will, 1 minute (proc chance not in the data: hypothesis)",
    })
    return rows


def build() -> dict:
    rows = build_rows()
    return {
        "version": 1,
        "doc": "Crowd-control sources for K9 (design 3.2), built offline by tools/build_cc_sources.py from the DDO Builder data in the cache. "
               "Level D as a whole: effect class and duration are read from description text, feat cooldowns and the weapon proc chance are "
               "hypotheses, and no K9 weight above 0.05 is allowed until a sweep supports it (design 3.2, 3.3). A null dc is computed from the "
               "sheet at use (spell_dc_total, or the feat base + ability modifier).",
        "schema": ["name", "kind", "class", "castable_level", "school", "save", "dc", "effect", "duration_s", "cooldown_s", "sp_cost", "evidence"],
        "n_sources": len(rows),
        "sources": rows,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build data/leveling/cc-sources.json (K9 sources).")
    ap.add_argument("--check", action="store_true", help="exit 1 when the committed file is stale")
    a = ap.parse_args(argv)
    doc = build()
    text = json.dumps(doc, indent=1, sort_keys=False, ensure_ascii=False) + "\n"
    if a.check:
        cur = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if cur != text:
            print("data/leveling/cc-sources.json is stale. Fix: run python3 tools/build_cc_sources.py", file=sys.stderr)
            return 1
        print("cc-sources.json up to date")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {doc['n_sources']} sources")
    return 0


if __name__ == "__main__":
    sys.exit(main())
