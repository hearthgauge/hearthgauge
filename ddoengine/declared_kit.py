"""Declared kit of a declared-stats case: the enhancements, destinies, stances and weapon the claim's OWN posted sheet lists.

A declared-stats case (no build file) prices the sheet numbers only (power, doubleshot, sneak, weapon line). The player's post also lists the
tree choices, the active stances and the equipped weapon; those decide the actives (Hunt's End, Pluck of a String, Epic Moment), the procs of the
weapon (Dripping with Magma, 3rd Degree Burns) and the owned imbue. ``kit_from_case`` turns the case field ``declared_kit`` into a light
``buildmodel.Build`` (never a full build: no class split, no gear sheet) that ``damage.evaluate(..., build=kit)`` and ``actives`` / ``procs``
read like any build. Everything comes from the case's quoted text, nothing is added.

Case field::

    "declared_kit": {"source": "<doc path + lines>", "trees_text": ["Inquisitive - Points spent: 41", "Core1 Inquisitive", ...],
                     "gear": ["Heavy Crossbow of the Undying Age", ...], "stances": ["Dual Shooter", ...], "level": 36}

``trees_text`` is the Builder text block of the post (``Tree - Points spent: N`` then ``Core1 ...`` / ``Tier2 Name: Choice - 3 Ranks``), parsed by
``ddodata.parse_tree_text`` and resolved by ``buildmodel.resolve_trees`` exactly as for a pasted build.
"""
from __future__ import annotations

import re

from . import buildmodel

_HEADER = re.compile(r"^(?P<tree>.+?)\s+-\s+Points spent:\s*\d+\s*$")
_ENTRY = re.compile(r"^(?P<kind>Core|Tier)(?P<n>\d+)\s+(?P<rest>.+?)\s*$")
_RANKS = re.compile(r"\s+-\s+(?P<r>\d+)\s+Ranks?\s*$")


def parse_doc_trees(lines) -> list:
    """Blocks ``{"tree", "entries": [{name, choice, ranks, tier}]}`` of the Google-Doc tree listing (``Tree - Points spent: N`` / ``Core1 X`` /
    ``Tier2 Name: Choice - 3 Ranks``), the same shape ``ddodata.parse_tree_text`` returns for the ddobuildhub format."""
    out, cur = [], None
    for line in lines:
        h = _HEADER.match(line)
        if h:
            cur = {"tree": h.group("tree").strip(), "entries": []}
            out.append(cur)
            continue
        m = _ENTRY.match(line)
        if not m or cur is None:
            continue
        rest = m.group("rest")
        r = _RANKS.search(rest)
        ranks = int(r.group("r")) if r else 1
        rest = _RANKS.sub("", rest)
        name, _, choice = rest.partition(": ")
        cur["entries"].append({"name": name.strip(), "choice": choice.strip() or None, "ranks": ranks,
                               "tier": 0 if m.group("kind") == "Core" else int(m.group("n"))})
    return [b for b in out if b["entries"]]


def _active_destiny_only(des: list, stances, w) -> list:
    """Only ONE epic destiny is active at a time (wiki Epic_destiny): the post's ``Mantle: <Name> Destiny Mantle`` stance names it, and the clickies
    of a destiny the player has points in but did not slot (Fatesinger's Pluck of a String next to a Shiradi mantle) must not be priced [M]."""
    names = [m.group(1).strip().lower() for m in (re.match(r"(?:Mantle:\s*)?(.+?)\s+Destiny Mantle\s*$", s_) for s_ in stances) if m]
    if not names or not des:
        return des
    keep = [e for e in des if any(n in str(e.get("tree", "")).lower() for n in names)]
    if not keep:
        return des
    dropped = sorted({e.get("tree") for e in des} - {e.get("tree") for e in keep})
    if dropped:
        w.add("destinies", f"only the mantled destiny is priced; not priced: {', '.join(map(str, dropped))}")
    return keep


def kit_from_case(case: dict):
    """``buildmodel.Build`` of the case's ``declared_kit`` (None when the case has none)."""
    kit = (case or {}).get("declared_kit")
    if not kit:
        return None
    data = buildmodel._load_data()
    rs = buildmodel.Resolver(data)
    w = buildmodel.Warnings()
    enh, des, rea = [], [], []
    for block in parse_doc_trees(kit.get("trees_text") or []):
        tree_name, _how = rs.tree(block["tree"])
        if tree_name is None:
            w.add("trees", f"tree not found: {block['tree']}")
            continue
        tree = rs.trees[tree_name]
        kind = tree.get("kind", "class")
        (rea if kind == "reaper" else des if kind == "destiny" else enh).extend(buildmodel._resolve_block(tree, block, w))
    des = _active_destiny_only(des, kit.get("stances") or [], w)
    gear = ["[Standard]"] + ["{" + g + "}" for g in (kit.get("gear") or [])]
    b = buildmodel.Build(name=f"declared kit of {case.get('id')}", source=str(kit.get("source") or "declared_kit"),
                         level=int(kit.get("level") or 36), enhancements=enh, destinies=des, reaper=rea,
                         gear_text="\n".join(gear), stances=list(kit.get("stances") or []), warnings=list(w.items))
    return b
