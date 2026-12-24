"""First ground truth on stats: the ``Snapshot*`` ability totals of a ``.DDOBuild`` against the engine's sheet (app milestone M5).

DDO Builder writes, in every ``EquippedGear`` set of a saved build, the six ability totals it computed for that set
(``SnapshotStrength`` ... ``SnapshotCharisma``; audit 05 section 6 action 7). They are the only numbers about gear that the repository
holds which come from outside the engine. This module computes the engine's totals for each stored gear set under the conditions of
``ddoengine.parity.snapshot_scenario`` and compares:

* **per ability and set**: snapshot, engine, difference; counts of exact, within 1 and within 2 points;
* **between sets of one build** (what a Top Gear ranking relies on): over the pairs of gear sets whose snapshot differs for an ability,
  how often the engine orders the pair the same way, ties, or the other way. Pair concordance is a count of pairs, not a correlation.

Evidence M (the snapshot is whatever the author had active when saving: potions, buffs, the Reaper trait): a disagreement is not
automatically an engine error, an agreement is not a proof of the item ranking. Only abilities are covered, no other stat.

CLI: ``python3 -m service.gearcheck FILE.DDOBuild [...] [--json]``.
"""
from __future__ import annotations

import itertools
import json
import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from .errors import ServiceError
from .importer import check_bytes, load_build

ABILITIES = (("Strength", "str"), ("Dexterity", "dex"), ("Constitution", "con"), ("Intelligence", "int"), ("Wisdom", "wis"), ("Charisma", "cha"))


def snapshots(raw: bytes) -> dict:
    """``{set name: {"str": 30.0, ...}}`` of the active build of a ``.DDOBuild`` (only the sets that carry ``Snapshot*`` tags)."""
    from ddoengine import ddobuild_import as di
    root = ET.fromstring(check_bytes(raw))
    ch = root.find("Character")
    lives = ch.findall("Life")
    life = lives[di._index(di._int(ch, "ActiveLifeIndex"), len(lives), 0)]
    builds = life.findall("Build")
    build = builds[di._index(di._int(ch, "ActiveBuildIndex") if ch.find("ActiveBuildIndex") is not None else None, len(builds), len(builds) - 1)]
    out: dict = {}
    sets = build.findall("EquippedGear")
    for g, name in zip(sets, di._unique_set_names(sets)):         # the importer's names: sanitised, never empty, unique
        try:
            vals = {short: float(g.findtext("Snapshot" + full)) for full, short in ABILITIES if g.findtext("Snapshot" + full) is not None}
        except ValueError:
            raise ServiceError("input_rejected", f"a Snapshot tag of gear set {name!r} is not a number",
                               "export the character again from DDO Builder") from None
        if not all(math.isfinite(v) for v in vals.values()):
            raise ServiceError("input_rejected", f"a Snapshot tag of gear set {name!r} is not a finite number",
                               "export the character again from DDO Builder")
        if vals:
            out[name] = vals
    return out


def engine_abilities(build, set_names) -> dict:
    """``{set name: {"str": 31.0, ...}}`` from the engine's sheet of each gear set, under the snapshot conditions of the parity module."""
    from ddoengine import ddobuild_import as di, parity, stats
    sc = di.file_scenario(build, parity.snapshot_scenario(build))
    out = {}
    for n in set_names:
        sheet = stats.compute(build, sc, gear=di.gear_result(build, gear_set=n))
        out[n] = {short: float(sheet["values"][short]) for _full, short in ABILITIES}
    return out


def check(raw: bytes) -> dict:
    """Comparison report of one ``.DDOBuild`` (bytes). Raises :class:`ServiceError` for a hostile or unreadable file."""
    build = load_build(raw)
    try:
        snap = snapshots(raw)
    except ET.ParseError as exc:
        raise ServiceError("input_rejected", f"not a readable DDO Builder file ({exc})", "export the character again from DDO Builder") from None
    if not snap:
        return {"build": build.name, "sets": [], "summary": None, "pairs": None, "skipped": [], "note": "no Snapshot* tag in the active build"}
    from ddoengine import gear
    present = set(gear.gear_sets(gear.parse(build.gear_text or "")))
    skipped = [{"set": n, "reason": "the set holds no item the importer could read"} for n in snap if n not in present]
    snap = {n: v for n, v in snap.items() if n in present}       # an empty set would silently fall back to another set in the engine
    if not snap:
        return {"build": build.name, "sets": [], "summary": None, "pairs": None, "skipped": skipped, "note": "no readable gear set with Snapshot* tags"}
    eng = engine_abilities(build, list(snap))
    rows = []
    for n, vals in snap.items():
        for _full, short in ABILITIES:
            if short in vals:
                rows.append({"set": n, "ability": short, "snapshot": vals[short], "engine": eng[n][short], "diff": eng[n][short] - vals[short]})
    d = [abs(r["diff"]) for r in rows]
    summary = {"cells": len(rows), "exact": sum(x < 0.5 for x in d), "within_1": sum(x <= 1.0 for x in d), "within_2": sum(x <= 2.0 for x in d),
               "engine_higher": sum(r["diff"] > 0.5 for r in rows), "engine_lower": sum(r["diff"] < -0.5 for r in rows)}
    pairs = {"compared": 0, "same_order": 0, "engine_tie": 0, "opposite_order": 0}
    per_ability: dict = {}
    for _full, short in ABILITIES:
        p = {"compared": 0, "same_order": 0, "engine_tie": 0, "opposite_order": 0}
        for a, b in itertools.combinations(snap, 2):
            if short not in snap[a] or short not in snap[b] or snap[a][short] == snap[b][short]:
                continue
            p["compared"] += 1
            want = snap[a][short] < snap[b][short]
            ea, eb = eng[a][short], eng[b][short]
            if abs(ea - eb) < 0.5:
                p["engine_tie"] += 1
            elif (ea < eb) == want:
                p["same_order"] += 1
            else:
                p["opposite_order"] += 1
        per_ability[short] = p
        for k in pairs:
            pairs[k] += p[k]
    return {"build": build.name, "level": int(build.level or 0), "sets": rows, "skipped": skipped, "summary": summary, "pairs": pairs, "pairs_by_ability": per_ability,
            "evidence": "M", "note": "snapshot = what DDO Builder had active when the file was saved (buffs, potions); abilities only"}


def render(name: str, rep: dict) -> str:
    out = [f"{name}: {rep['build']}"]
    if not rep["sets"]:
        return "\n".join(out + [rep["note"]])
    s, p = rep["summary"], rep["pairs"]
    out.append(f"  cells {s['cells']}: exact {s['exact']}, within 1 {s['within_1']}, within 2 {s['within_2']}; engine higher {s['engine_higher']}, lower {s['engine_lower']}")
    out.append(f"  set pairs with a different snapshot: {p['compared']}; same order {p['same_order']}, engine tie {p['engine_tie']}, opposite {p['opposite_order']}")
    return "\n".join(out)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in args
    files = [a for a in args if not a.startswith("--")]
    if not files:
        print("usage: python3 -m service.gearcheck FILE.DDOBuild [...] [--json]", file=sys.stderr)
        return 2
    res = {}
    try:
        for f in files:
            res[f] = check(Path(f).read_bytes())
    except (ServiceError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps(res, indent=1))
    else:
        for f, r in res.items():
            print(render(Path(f).name, r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
