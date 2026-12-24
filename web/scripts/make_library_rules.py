#!/usr/bin/env python3
"""The rules verdict of each library build that opens on the workbench, as the workbench itself says it (web/data/library-rules.json):
``[broken rules, warnings to check]``, ``null`` when the rules could not be checked. The build page shows the same verdict.
Run it again after an engine or data change (about two minutes of CPU).

    .venv/bin/python web/scripts/make_library_rules.py            # write
    .venv/bin/python web/scripts/make_library_rules.py --check    # exit 1 when the file is out of date
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "web/data/library-rules.json"


def verdict(ident: str) -> list | None:
    """``[errors, warnings]`` of one library build, read from the workbench document."""
    from service.bench import bench
    rules = bench(None, {"view": "state", "build": {"kind": "library", "id": ident}})["rules"]
    if any(n.get("code") == "rules_not_checked" for n in rules["notes"]):
        return None
    return [len(rules["errors"]), len(rules["notes"])]


def render() -> str:
    ids = sorted(p.stem for p in (ROOT / "data/bench-builds").glob("*.json") if re.fullmatch(r"[0-9a-f]{8}", p.stem))
    return json.dumps({"builds": {i: verdict(i) for i in ids}}, separators=(",", ":")) + "\n"


if __name__ == "__main__":
    text = render()
    if "--check" in sys.argv:
        sys.exit(0 if OUT.is_file() and OUT.read_text(encoding="utf-8") == text else 1)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}, {len(text)} bytes")
