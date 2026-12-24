#!/usr/bin/env python3
"""What the library page says of a build that can open on the workbench: its level and the items of its file
(web/data/library-builds.json), read from data/bench-builds. No figure is computed.

    python3 web/scripts/make_library_facts.py            # write
    python3 web/scripts/make_library_facts.py --check    # exit 1 when the file is out of date
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "web/data/library-builds.json"
_ITEM = re.compile(r"^\{(.+)\}\s*$")                    # an item starts its line; augments are indented, filigrees are tagged


def items(text: str) -> list:
    """Item names of the first gear set of a build file's gear text."""
    out, sets = [], 0
    for line in (text or "").splitlines():
        if line.startswith("["):
            sets += 1
            if sets > 1:
                break
        m = _ITEM.match(line)
        if m:
            out.append(m.group(1))
    return out


def facts(folder: Path = ROOT / "data/bench-builds") -> dict:
    out = {}
    for path in sorted(folder.glob("*.json")):
        d = json.loads(path.read_text(encoding="utf-8"))
        level = str(d.get("level_cap") or "")
        out[path.stem] = {"level": int(level) if level.isdigit() else None, "items": items(d.get("gear") or "")}
    return out


def render() -> str:
    return json.dumps({"builds": facts()}, ensure_ascii=False, separators=(",", ":")) + "\n"


if __name__ == "__main__":
    text = render()
    if "--check" in sys.argv:
        sys.exit(0 if OUT.is_file() and OUT.read_text(encoding="utf-8") == text else 1)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}, {len(text)} bytes")
