#!/usr/bin/env python3
"""The piece of the workbench on the start page: two stored documents of one example, one item apart (web/src/start_demo.json).

    .venv/bin/python web/scripts/make_start_demo.py          # needs the engine and its data; run again after a change of the model
    .venv/bin/python web/scripts/make_start_demo.py --check  # exit 1 when the stored file is not what the engine gives now

Every figure comes from the workbench itself (``service.bench``): the state and the view "slots" of the example as opened, then
the same with one item changed. The file keeps only what the start page draws.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

EXAMPLE, SLOT, OTHER = "sample-1", "Gloves", "Molten Silver Gauntlets"
SHOWN = ("Gloves", "Cloak", "Boots", "Ring2")            # the strip that changes, and three the build loses something without
WHY = ("doublestrike", "fort_bypass")                    # the stats the sentence start.demo.why names
FIGURES = ("ehp_phys", "ehp_mag", "hp", "prr", "melee_power", "doublestrike")


def cut(state: dict, slots: dict) -> dict:
    """The part of a state document and of its "slots" view that web/src/start.js reads."""
    gear = state["gear"]
    return {
        "damage": {"total": state["damage"]["total"], "groups": state["damage"]["groups"]},
        "figures": [{k: f[k] for k in ("key", "label", "value", "unit", "evidence")} for f in state["figures"] if f["key"] in FIGURES],
        "defence": {"skull": state["defence"]["skull"]},
        "gear": {"value": gear["value"], "filigree_limits": gear["filigree_limits"], "filigrees": [],
                 "slots": [{"slot": s["slot"], "item": s["item"], "weapon": None,
                            "sockets": [{"type": k["type"], "augment": k["augment"]} for k in s["sockets"]],
                            "lines": [{"text": x["text"], "state": x["state"], "by": x["by"]} for x in s["lines"]]}
                           for s in gear["slots"] if s["slot"] in SHOWN]},
        "slots": {"base": slots["base"], "rows": [{k: r[k] for k in ("slot", "dps", "dps_pct", "ehp_pct")} for r in slots["rows"] if r["slot"] in SHOWN]},
    }


def build() -> dict:
    from service.bench import bench
    ask = {"v": 1, "build": {"kind": "example", "id": EXAMPLE}}
    a = bench(None, {**ask, "view": "state"})
    gear = json.loads(json.dumps(a["gear"]["value"]))
    gear["slots"][SLOT] = {"item": OTHER, "augments": gear["slots"][SLOT]["augments"]}
    b = bench(None, {**ask, "view": "state", "gear": gear})
    if b["warnings"] != a["warnings"]:
        raise SystemExit(f"the changed gear warns: {b['warnings']}. Fix: pick another item in web/scripts/make_start_demo.py.")
    return {"example": EXAMPLE, "slot": SLOT, "engine_version": a["engine_version"], "game_update": a["data"]["game_update"],
            "name": a["build"]["name"], "shown": list(SHOWN), "why": {k: [a["stats"][k]["value"], b["stats"][k]["value"]] for k in WHY},
            "a": cut(a, bench(None, {**ask, "view": "slots"})), "b": cut(b, bench(None, {**ask, "view": "slots", "gear": b["gear"]["value"]}))}


if __name__ == "__main__":
    out = ROOT / "web/src/start_demo.json"
    text = json.dumps(build(), ensure_ascii=False, separators=(",", ":")) + "\n"
    if "--check" in sys.argv[1:]:
        if not out.is_file() or out.read_text(encoding="utf-8") != text:
            raise SystemExit(f"{out.relative_to(ROOT)} is out of date. Fix: .venv/bin/python web/scripts/make_start_demo.py")
        print(f"{out.relative_to(ROOT)} is up to date")
    else:
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out.relative_to(ROOT)}, {out.stat().st_size} bytes")
