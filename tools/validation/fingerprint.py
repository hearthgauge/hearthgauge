#!/usr/bin/env python3
"""Behaviour fingerprint of the engine: a hash of what the numbers are, not of the files that make them.

``engine_version`` hashes engine modules and the data cache, so a data refresh or a provenance rewrite changes it without
changing a number. The behaviour fingerprint hashes the canonical report outputs instead (Reaper band, relative index and
evidence letters) on the public synthetic builds, one per engine family, plus the survival band of every manifest sheet. A change
of the fingerprint after a freeze means "the numbers moved": the claims state reverts to S0 until a new freeze passes
(05-validation D8).

    python3 tools/validation/fingerprint.py            print engine_version, data_version and the fingerprint

The fixtures are public (synthetic builds), so the public CI can recompute it. It loads the data cache, so it refuses when the cache
is stale (loading would rebuild it silently); see rank_agreement.py.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = ROOT / "tests" / "engine" / "fixtures" / "synthetic"
FIXTURES = ("synthetic-melee.DDOBuild", "synthetic-caster.DDOBuild", "synthetic-handwraps.DDOBuild", "synthetic-fullgear.DDOBuild")
SCENARIOS = ("P_reaper",)
VERSION = 1


def _round(x, nd=6):
    return round(x, nd) if isinstance(x, float) else x


def digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def report_numbers(rep: dict) -> dict:
    """The numbers of one report that a player reads: index, band and evidence letters per scenario."""
    out = {"engine": (rep.get("engine") or {}).get("value"), "scenarios": {}}
    for name, sc in sorted((rep.get("scenarios") or {}).items()):
        d, s = sc.get("dps_rel") or {}, sc.get("skull_solo_current") or {}
        out["scenarios"][name] = {"dps_rel": [_round(d.get("value")), _round(d.get("lo")), _round(d.get("hi")), d.get("evidence")],
                                  "skull": [s.get("value"), s.get("lo"), s.get("hi"), s.get("evidence")]}
    held = (rep.get("skull_held") or {}).get("solo_current") or {}
    out["skull_held"] = [held.get("value"), held.get("lo"), held.get("hi"), held.get("evidence")]
    return out


def sheet_numbers(manifest_path: Path | None = None) -> dict:
    """Survival band of every manifest sheet (declared-sheet path), keyed by unit id."""
    p = manifest_path or ROOT / "validation" / "rank" / "manifest.json"
    if not p.exists():
        return {}
    sys.path.insert(0, str(ROOT))
    from ddoengine import survival
    try:
        from ddoengine import damage
        place = {e: spec["place"]["mid"] for e, spec in damage.ENGINES.items()}
    except Exception:  # noqa: BLE001 - optional engine table: without it the placement map is empty
        place = {}
    out = {}
    for u in json.loads(p.read_text(encoding="utf-8"))["units"]:
        idx = place.get(u.get("engine"), survival.DEFAULT_DPS_IDX[survival.CALIBRATION_ANCHOR])
        try:
            ev = survival.evaluate({"values": dict(u["sheet"])}, {"content": "quests"}, float(idx), {"role": "tank" if u.get("engine") == "tank" else None})
        except ValueError:      # a declared sheet without hit points has no survival band; it is recorded as such, not skipped
            out[u["unit_id"]] = None
            continue
        out[u["unit_id"]] = {c: (list(map(_round, b)) if b else None) for c, b in ev["skull"].items()}
    return out


def behavior_fingerprint(fixtures=FIXTURES, fixture_dir: Path = FIXTURE_DIR) -> str:
    sys.path.insert(0, str(ROOT))
    service_report = importlib.import_module("service.report")
    parts = {"version": VERSION, "builds": {}, "sheets": sheet_numbers()}
    for name in fixtures:
        data = (fixture_dir / name).read_bytes()
        parts["builds"][name] = report_numbers(service_report.report(data))
    return digest(parts)


def engine_info() -> dict:
    sys.path.insert(0, str(ROOT))
    from ddoengine import score
    service_report = importlib.import_module("service.report")
    return {"engine_version": score.engine_version(), "data_version": service_report.data_version(),
            "behavior_fingerprint": behavior_fingerprint()}


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from ddoengine import cache
    if not cache.cache_is_fresh():
        print("error: the data cache is stale or missing; loading it would rebuild it silently. Fix: stop and rebuild it deliberately.", file=sys.stderr)
        sys.exit(2)
    print(json.dumps(engine_info(), indent=1))
