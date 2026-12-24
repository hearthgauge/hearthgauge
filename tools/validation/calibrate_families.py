"""Per-engine-family DPS calibration factors from the collected parses (finding C7, kit-vs-own-gear-and-dps-rel-scale).

    python3 tools/validation/calibrate_families.py            # print the table
    python3 tools/validation/calibrate_families.py --write    # write data/calibration/family-dps-factors.json
    python3 tools/validation/calibrate_families.py --check    # exit 1 when the committed file differs from a recomputation

Method [C, 2026-12-06]. The model's units differ by engine family (the bow reference build prices at about 0.13 of a caster while the posted parses say
1.7x). For each family F of ``FAMILY_PARSES``:

* ``parse_median`` = median ``value`` of the single-target DPS parses of the collected parses file ``parses-collectes.json`` (research notes) whose verdict is 'confirmé' or 'corrigé', whose
  ``metric`` is 'dps' and whose ``target_mode`` is 'single' (36 parses), grouped by ``build.engine``;
* ``model_ref`` = median of the top 3 ``sim.dummy.dps_model`` of the family's builds in ``data/rankings.json`` priced on their OWN gear (``gear_source`` 'own',
  ``gear_adequate``): the parses come from strong, well geared builds, so the top of the model's family is the like-for-like side (a build-by-build match does
  not exist: 29 of the 36 parses name no loadable build);
* ``factor`` = ``parse_median / model_ref``; the interval is the min / max of the parses over ``model_ref`` (n < 5) or their quartiles (n >= 5);
* a family with fewer than ``MIN_PARSES`` parses has no factor of its own: a melee style falls back to the pooled melee group ('group'), anything else gets factor 1
  and the flag ``calibration: none``.

The factor depends on the model that priced ``rankings.json`` (stamped in the file): after any change of the model, regenerate ``data/rankings.json`` and re-run
``--write``. ``score.family_calibration`` flags the file stale when the stamps differ. The posted parses are level D (self-reported, group buffs and boosts
included, the parses verification notes): the factor is a unit conversion, not a measurement of the model's accuracy.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
OUT = ROOT / "data" / "calibration" / "family-dps-factors.json"
PARSES = ROOT / "research" / "parses-collectes.json"
RANKINGS = ROOT / "data" / "rankings.json"

MIN_PARSES = 3          # [D] 2026-12-06: below this a family's median is one anecdote, not a factor (DPS-vs-parses notes: 'n < 5 anecdotal', 3 is the floor for a spread)
TOP_N = 3               # [D] 2026-12-06: size of the model's top group the parses are compared with
#: parse label -> model engines it stands for (the parses label every Arcane Trickster, Archmage and Wizard 'caster').
FAMILY_PARSES = {"caster": ("caster", "caster-cold", "dc-caster"), "warlock-eb": ("warlock-eb",), "bow": ("bow",), "repeater": ("repeater",),
                 "crossbow": ("crossbow",), "melee-thf": ("melee-thf",), "thrower": ("thrower",), "ki-caster": ("ki-caster",)}
MELEE_STYLES = ("melee-twf", "melee-thf", "melee-snb", "melee-swf", "handwraps")


def qualified_parses(doc: dict) -> list:
    """Single-target DPS parses that are confirmed or corrected: [(engine label, value)]."""
    out = []
    for e in doc.get("entries", []):
        if e.get("verdict") in ("confirmé", "corrigé") and e.get("metric") == "dps" and e.get("target_mode") == "single":
            eng = (e.get("build") or {}).get("engine")
            if eng and isinstance(e.get("value"), (int, float)):
                out.append((eng, float(e["value"])))
    return out


#: Scenario entries of ``rankings.json`` the model side can be read from: ``dummy`` (P_dummy clean room, the 2026-12-06 fit) or ``played`` (P_played, the
#: headline since the as-played wave: the integration batch refits on it, then the factors and the ranking's ``dps_cal`` share that basis).
BASES = ("dummy", "played")


def model_values(rankings: dict, basis: str = "dummy") -> dict:
    """{engine: [dps_model, ...]} of builds priced on their own adequate gear (``sim.<basis>``), best first. ``auto`` is own gear too; only ``kit`` is left out."""
    by: dict = {}
    for b in rankings.get("builds", []):
        d = ((b.get("sim") or {}).get(basis)) or {}
        if "error" in d or d.get("dps_model") is None or d.get("gear_source") not in ("own", "auto") or not d.get("gear_adequate"):
            continue
        by.setdefault(d["engine"], []).append(float(d["dps_model"]))
    return {e: sorted(v, reverse=True) for e, v in by.items()}


def _spread(vals: list) -> tuple:
    vs = sorted(vals)
    if len(vs) < 5:
        return vs[0], vs[-1]
    q = statistics.quantiles(vs, n=4, method="inclusive")
    return q[0], q[2]


def _entry(parses: list, model: list, flag: str, note: str) -> dict:
    ref = statistics.median(model[:TOP_N]) if model else None
    if len(parses) < MIN_PARSES or not ref:
        return {"factor": 1.0, "factor_lo": 1.0, "factor_hi": 1.0, "flag": "calibration: none", "n_parses": len(parses), "model_ref": ref,
                "model_n": len(model), "parse_median": statistics.median(parses) if parses else None,
                "note": f"fewer than {MIN_PARSES} parses or no model builds: no factor, raw model units"}
    lo, hi = _spread(parses)
    pm = statistics.median(parses)
    if len(model) < TOP_N:       # fewer own-gear builds than the top group: the model side is one or two builds (bow 1, repeater 1, melee-thf 2 on 2026-11 data)
        flag += f"; thin model side ({len(model)} own-gear build{'s' if len(model) != 1 else ''})"
    return {"factor": pm / ref, "factor_lo": lo / ref, "factor_hi": hi / ref, "flag": flag, "n_parses": len(parses), "parse_median": pm,
            "model_ref": ref, "model_n": len(model), "note": note}


def compute(parses_doc: dict, rankings: dict, basis: str = "dummy") -> dict:
    """The content of data/calibration/family-dps-factors.json, the model side read from ``sim.<basis>``."""
    pq, mv = qualified_parses(parses_doc), model_values(rankings, basis)
    engines: dict = {}
    for label, models in FAMILY_PARSES.items():
        vals = [v for e, v in pq if e == label]
        pool = sorted([x for m in models for x in mv.get(m, [])], reverse=True)
        engines_of = models
        entry = _entry(vals, pool, "calibration: own parses", f"median of {len(vals)} parses / median of the top {TOP_N} model builds of {', '.join(models)}")
        for m in engines_of:
            engines[m] = dict(entry, parse_label=label)
    melee_vals = [v for e, v in pq if e in MELEE_STYLES]
    melee_pool = sorted([x for m in MELEE_STYLES for x in mv.get(m, [])], reverse=True)
    grp = _entry(melee_vals, melee_pool, "calibration: group melee", f"pooled melee parses ({len(melee_vals)}) / top {TOP_N} of all melee styles")
    for m in MELEE_STYLES:
        if engines.get(m, {}).get("flag", "").startswith("calibration: own parses"):
            continue
        engines[m] = dict(grp, parse_label="melee (pooled)")
    for m in sorted(set(mv) - set(engines)):
        engines[m] = {"factor": 1.0, "factor_lo": 1.0, "factor_hi": 1.0, "flag": "calibration: none", "n_parses": 0, "parse_median": None, "model_ref": None,
                      "model_n": len(mv[m]), "note": "no parse of this family"}
    return {"_doc": __doc__.split("\n\n")[0], "method": __doc__.split("Method [C, 2026-12-06].")[1].split("The factor depends")[0].strip(),
            "evidence": "C", "date": "2026-12-06", "min_parses": MIN_PARSES, "top_n": TOP_N,
            "sources": ["parses-collectes.json, research notes (36 single-target DPS parses, verdict confirmé / corrigé; level D, self-reported)",
                        f"data/rankings.json sim.{basis}.dps_model of the own-gear builds (model units)"],
            "model_basis": dict({"engine_version": rankings.get("engine_version"), "rankings_generated": rankings.get("generated")},
                                **({"scenario": basis} if basis != "dummy" else {})),
            "families": dict(sorted(engines.items()))}


def render(doc: dict) -> str:
    """Markdown table of the factors."""
    L = ["| Engine | Parses | Parse median | Model ref (top 3) | Factor | Interval | Flag |", "|---|---|---|---|---|---|---|"]
    for e, v in doc["families"].items():
        f = lambda x: "-" if x is None else f"{x:,.0f}"
        L.append(f"| {e} | {v['n_parses']} | {f(v['parse_median'])} | {f(v['model_ref'])} | {v['factor']:.2f} | {v['factor_lo']:.2f}-{v['factor_hi']:.2f} | {v['flag']} |")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--rankings", type=Path, default=RANKINGS, help="rankings file the model side is read from")
    ap.add_argument("--basis", choices=BASES, default="dummy", help="scenario entry of rankings.json the model side is read from (integration batch: played)")
    a = ap.parse_args(argv)
    doc = compute(json.loads(PARSES.read_text(encoding="utf-8")), json.loads(a.rankings.read_text(encoding="utf-8")), a.basis)
    if a.write:
        OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    elif a.check:
        old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else None
        if old != json.loads(json.dumps(doc)):
            print("STALE: data/calibration/family-dps-factors.json differs from a recomputation. Fix: run tools/validation/calibrate_families.py --write.", file=sys.stderr)
            return 1
        return 0
    print(render(doc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
