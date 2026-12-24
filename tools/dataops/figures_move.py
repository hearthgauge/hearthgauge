"""What a data release moved, and whether the engine itself moved. Pure functions, stdlib only (the unattended cycle calls them; the tests pin them).

An update of the DDO Builder data changes the figures of the library builds, and so it changes the golden digest of the engine
(tests/engine/golden/engine_digest.json), whose inputs are the data. The cycle must tell the two apart, and must never write a golden itself:

* engine defect: the digest computed on the OLD data with the unchanged code is not the golden. The base is broken, whatever the data does.
* data release: the same code on the NEW data gives another digest. That is expected. The cycle lists the entries and the library builds that moved
  by more than a stated amount, puts them in the alert line, and leaves the golden to the owner (``engine_digest.py compute --out`` in the batch
  that accepts the data).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

#: The stated amounts. A damage index or a leveling score that moves by more than SHIFT of its old value (the old value is floored at FLOOR so a build
#: that was near zero does not count as a huge move), or a solo Reaper skull that moves by SKULL or more, is "moved". HOLD is the move that stops an
#: automatic promotion: the owner reads it first.
SHIFT = 0.05
FLOOR = 0.05
SKULL = 1.0
HOLD = 0.25


def digest_verdict(golden: dict, now: dict, strict: bool = False) -> dict:
    """Compare a computed digest with the golden. ``kind`` is one of:
    same (nothing moved), engine (inputs equal, entries differ: the engine moved), data (inputs differ: a data release; ``changed`` lists the entries
    that differ), unjudged (inputs equal but a golden entry is missing)."""
    field = "strict" if strict else "tolerant"
    g, n = golden["entries"], now["entries"]
    changed = sorted(k for k in g if k in n and g[k][field] != n[k][field])
    missing = sorted(k for k in g if k not in n)
    added = sorted(k for k in n if k not in g)
    same_inputs = golden["info"]["inputs"] == now["info"]["inputs"]
    inputs_moved = sorted(k for k in set(golden["info"]["inputs"]) | set(now["info"]["inputs"]) if golden["info"]["inputs"].get(k) != now["info"]["inputs"].get(k))
    if same_inputs:
        kind = "same" if not (changed or missing or added) else "engine"
    else:
        kind = "data"
    return {"kind": kind, "changed": changed, "missing": missing, "added": added, "inputs_moved": inputs_moved, "entries": len(n)}


def _walk(x, path=""):
    if isinstance(x, bool):
        return
    if isinstance(x, (int, float)):
        yield path, float(x)
    elif isinstance(x, dict):
        for k in sorted(x):
            yield from _walk(x[k], f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from _walk(v, f"{path}[{i}]")


def dump_moves(old_dir: Path, new_dir: Path, keys: list[str]) -> dict:
    """For each digest entry that differs: how many numbers moved and the biggest relative move (path, old, new). Reads the canonical dumps
    written by ``engine_digest.py compute --dump``."""
    out = {}
    for k in keys:
        f = k.replace(":", "__") + ".json"
        try:
            old = dict(_walk(json.loads((Path(old_dir) / f).read_text())))
            new = dict(_walk(json.loads((Path(new_dir) / f).read_text())))
        except (OSError, ValueError):
            out[k] = {"moved": None, "note": "no dump to compare"}
            continue
        moved = [(p, old[p], new[p]) for p in old if p in new and not math.isclose(old[p], new[p], rel_tol=1e-9, abs_tol=1e-12)]
        shape = len(set(old) ^ set(new))
        best = max(moved, key=lambda t: abs(t[2] - t[1]) / max(abs(t[1]), FLOOR), default=None)
        out[k] = {"moved": len(moved), "numbers": len(old), "shape_changes": shape,
                  "biggest": None if best is None else {"path": best[0], "old": round(best[1], 6), "new": round(best[2], 6),
                                                         "shift": round(abs(best[2] - best[1]) / max(abs(best[1]), FLOOR), 4)}}
    return out


def _val(row: dict | None, key: str):
    v = (row or {}).get(key)
    return None if not v else v.get("value")


def figure_moves(old: dict, new: dict, names: dict | None = None, shift: float = SHIFT, skull: float = SKULL, hold: float = HOLD, edited=()) -> dict:
    """The library builds whose figures moved. ``old`` and ``new`` are data/library-figures.json documents. ``edited`` holds the ids (or id prefixes) of the builds whose
    own content changed on ddobuildhub in the same cycle: their move is the author's edit, not the data release, and is listed apart. Returns moved (sorted by size),
    new and removed ids, builds that stopped or started to score, the biggest shift, and ``hold`` (True when a move CAUSED BY THE DATA is above the promotion hold)."""
    names = names or {}
    edited = {str(e)[:8] for e in edited}
    o = {r["id"]: r for r in old.get("builds", [])}
    n = {r["id"]: r for r in new.get("builds", [])}
    moved, flipped = [], []
    biggest = 0.0
    for bid in sorted(set(o) & set(n)):
        a, b = o[bid], n[bid]
        if bool(a.get("scored")) != bool(b.get("scored")):
            flipped.append({"id": bid, "name": names.get(bid), "was": "scored" if a.get("scored") else "not scored", "now": "scored" if b.get("scored") else "not scored",
                            "reason": b.get("reason") or a.get("reason")})
            continue
        if not b.get("scored"):
            continue
        parts = {}
        for key in ("damage", "leveling"):
            x, y = _val(a, key), _val(b, key)
            if x is None or y is None:
                continue
            s = (y - x) / max(abs(x), FLOOR)
            if abs(s) > shift:
                parts[key] = {"old": x, "new": y, "shift": round(s, 4)}
                biggest = max(biggest, abs(s))
        x, y = _val(a, "reaper"), _val(b, "reaper")
        if x is not None and y is not None and abs(y - x) >= skull:
            parts["reaper"] = {"old": x, "new": y, "shift": round(y - x, 4)}
        if parts:
            size = max((abs(p["shift"]) for k, p in parts.items() if k != "reaper"), default=0.0)
            moved.append({"id": bid, "name": names.get(bid), "size": size, "cause": "edited" if bid[:8] in edited else "data", **parts})
    moved.sort(key=lambda m: (-m["size"], m["id"]))
    return {"compared": len(set(o) & set(n)), "moved": moved, "new": sorted(set(n) - set(o)), "removed": sorted(set(o) - set(n)), "flipped": flipped,
            "shift_rule": f"damage index or leveling score by more than {shift:.0%} of the old value (old value floored at {FLOOR}), or solo skull by {skull:g} or more",
            "biggest_shift": round(biggest, 4), "hold": any(m["size"] > hold and m["cause"] == "data" for m in moved),
            "by_data": sum(m["cause"] == "data" for m in moved), "by_edit": sum(m["cause"] == "edited" for m in moved)}


def alert_line(verdict: dict | None, moves: dict | None, limit: int = 6) -> str:
    """One short sentence for the owner's alert."""
    bits = []
    if verdict:
        if verdict["kind"] == "data":
            bits.append(f"data release: digest golden is behind the data ({len(verdict['changed'])} of {verdict['entries']} entries moved, golden not touched)")
        elif verdict["kind"] == "same":
            bits.append("digest unchanged")
    if moves:
        m = [x for x in moves["moved"] if x.get("cause", "data") == "data"]
        edits = len(moves["moved"]) - len(m)
        if m:
            def one(x):
                label = (x["name"] or x["id"])[:28]
                big = max((v["shift"] for k, v in x.items() if k in ("damage", "leveling")), key=abs, default=None)
                return f"{label} {big:+.0%}" if big is not None else f"{label} skull {x['reaper']['old']:g}->{x['reaper']['new']:g}"
            top = ", ".join(one(x) for x in m[:limit])
            bits.append(f"{len(m)} of {moves['compared']} library builds moved by more than the stated amount because of the data ({top}{', ...' if len(m) > limit else ''})")
        else:
            bits.append(f"no library build moved by more than the stated amount because of the data ({moves['compared']} compared)")
        if edits:
            bits.append(f"{edits} more moved because the author edited the build")
        if moves["new"]:
            bits.append(f"{len(moves['new'])} new")
        if moves["flipped"]:
            bits.append(f"{len(moves['flipped'])} changed scored state")
    return "; ".join(bits)
