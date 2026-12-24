"""Generate ``service/report.share-allowlist.json`` from ``service/report.schema.json`` (API-14).

    python3 tools/make_share_allowlist.py [--check]

The gateway serves a shared report through this allow-list (``gateway/share_filter.py``): a key the list does not name never leaves the
server. Rule: every top-level field of the schema is public (its ``*_key`` / ``*_params`` siblings travel with it), except the Labs-only
blocks of ``EXCLUDED`` and the two sub-trees of ``PARTIAL``. A new top-level field of the schema is public by default and shows up in the
diff of this file; a new Labs-only block must be added to ``EXCLUDED`` on purpose.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "service" / "report.schema.json"
OUT = ROOT / "service" / "report.share-allowlist.json"
#: Labs-only: never served from a share (03-api.md 5.1). ``warnings`` is raw engine text that can quote the build.
EXCLUDED = {"rating_matrix", "not_rated", "warnings", "warnings_key",
            "stale_reasons"}         # as-played wave 2026-12-06: names the build's dropped selections, like ``warnings``
#: served only in part: the group-context skull and the per-source detail / unmodelled list stay private.
PARTIAL = {"skull_held": {"solo_current": True}, "detail": {"scenario": True, "ehp": True},
           # as-played wave 2026-12-06: the detection verdict travels, its free-text reasons (they can quote the build title) stay private
           "detection": {"inferred_engine": True, "used_engine": True, "status": True, "excluded": True, "flags": True}}


def build() -> dict:
    props = json.loads(SCHEMA.read_text(encoding="utf-8"))["properties"]
    out = {}
    for k in props:
        if k in EXCLUDED:
            continue
        out[k] = PARTIAL.get(k, True)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="exit 1 when the file on disk differs")
    a = ap.parse_args(argv)
    text = json.dumps(build(), indent=1, sort_keys=True) + "\n"
    if a.check:
        ok = OUT.exists() and OUT.read_text(encoding="utf-8") == text
        print("share allow-list up to date" if ok else f"{OUT.name} is stale. Fix: python3 tools/make_share_allowlist.py")
        return 0 if ok else 1
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(build())} fields)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
