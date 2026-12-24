"""Reference-build freeze and the checks of published sets: ``freeze_reference_builds``, ``check_gearset_dict``, ``realism_problems``,
``weapon_scaling_warning``, ``rescore_set``, ``verify``. Depends on ``params``, ``context``, ``result`` and ``propose``.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .. import wear

from ..ki import KI_ENGINES   # design 1.2 I: ki engines have no scoreable claim (WP15 ``ki.validated()``), sets published rank only
from .params import (
    ARCANE_ENGINES, ENDGAME_LEVEL, ENGINE_ROLES, FLAGS, IMPLEMENT_GROUPS, P, REFERENCE_BUILDS, ROLE_GATES, ROOT, SLOTS, dc_weight,
    is_implement, is_two_handed,
)
from .context import _clamp, _data, _is_craft, _role_group, derive_spec, make_ctx, wears_implement
from .session import Session
from .result import GearSet, _levels, _mean, _score_state, _weapon_plus, engine_version, stale_reason


# --------------------------------------------------------------------------- reference builds (freeze) and verify
FORCED_REFERENCE = {"melee-twf": "b992d454", "caster": "ec85824c"}      # melee-twf: audit-gear-sets 5; caster: an ARCANE build (round 9: the old forced build 0430c451 is a Dark Apostate, a divine cleric in heavy armour)


def freeze_reference_builds(data=None) -> dict:
    """Recompute ``REFERENCE_BUILDS`` from the KB (slow: loads the catalog): the first build of each engine with readable gear."""
    from .. import buildmodel as bm, catalog, gear, leveling_early as le
    D = _data(data)
    kits = gear.load_kits()
    out = {}
    for e in ENGINE_ROLES:
        cands = list(dict.fromkeys(([FORCED_REFERENCE[e]] if e in FORCED_REFERENCE else []) + le.leveling_pool(e) + catalog.kb_ids(e)
                                   + list((kits.get(e) or {}).get("builds", []))))
        for bid in cands:
            try:
                b = bm.load(bid, data=D)
                from .. import leveling_gear as lg
                if lg._resolve_final_gear(b, D) is None:
                    continue
            except Exception:       # noqa: BLE001
                continue
            spec = derive_spec(b, e, D)
            if e in ARCANE_ENGINES:                  # the arcane kit: a plain Club + Orb + robe, the pool is not locked to it (see REFERENCE_BUILDS)
                spec = {"main": "Club", "off": {"kind": "orb", "type": "Orb"}, "armor": "Cloth"}
            out[e] = {"id": bid, "race": b.race, **spec}
            break
    return out


def check_gearset_dict(d: dict, D=None) -> list[str]:
    """Structural problems of a published set (no dependency on the test helpers): keys, flag vocabulary, rule W, swap window."""
    D = _data(D)
    errs: list[str] = []
    for k in ("engine", "role", "band", "level_lo", "level_hi", "items", "sets_active", "weapon", "scores", "delta_vs_cannith",
              "delta_vs_curated", "delta_vs_ref_kit", "ref_kit_gap", "flags", "evidence"):
        if k not in d:
            errs.append(f"missing key {k}")
    if errs:
        return errs
    lo, hi = d["level_lo"], d["level_hi"]
    for f in d["flags"]:
        if f not in FLAGS:
            errs.append(f"unknown flag {f}")
    for slot, row in d["items"].items():
        if slot not in SLOTS:
            errs.append(f"unknown slot {slot}")
        for k in ("item", "min_level", "swap_at_ml", "source", "packs", "binding", "confidence", "augments", "filigree"):
            if k not in row:
                errs.append(f"{slot}: missing {k}")
        if row.get("source") not in ("synthetic",) and row["item"] not in D.items and not _is_craft(row["item"]):
            errs.append(f"{slot}: {row['item']} not in data")
        if row.get("min_level", 0) > lo:
            errs.append(f"rule W: {slot} {row['item']} min_level {row['min_level']} > band lo {lo}")
        sw = row.get("swap_at_ml")
        if sw is not None and not lo < sw <= hi:
            errs.append(f"{slot}: swap_at_ml {sw} outside ({lo}, {hi}]")
        if row.get("source") is None or row.get("confidence") is None:
            errs.append(f"{slot}: source / confidence missing")
    return errs


def _row_item(D, row: dict | None) -> dict | None:
    """The data item of a published row (None for a synthetic ``Leveling <type> +N`` weapon)."""
    return None if not row else D.items.get(row.get("item"))


def _missing_implement_problem(items: dict, D, engine: str, role: str, lo: int) -> str | None:
    """The caster / healer problem "wears no implement although a wearable one exists at ``min_level <= lo``" (None when none applies)."""
    if wears_implement(items, D):
        return None
    try:
        ctx = make_ctx(engine, role, data=D)
        rules = ctx.wear_rules(lo)
        avail = [n for n, it in D.items.items() if is_implement(it) and 0 < int(it.get("min_level") or 0) <= lo
                 and "Weapon1" in (it.get("slots") or ()) and wear.allowed(it, "Weapon1", rules)[0]]
    except Exception:                     # noqa: BLE001 - a context that cannot be built is reported by the other gates
        avail = []
    if avail:
        return f"no spellcasting implement in Weapon1 or Weapon2 although {len(avail)} wearable implements exist at ML <= {lo} (e.g. {avail[0]})"
    return None


def _arcane_wear_problems(items: dict, D, engine: str, role: str) -> list[str]:
    """What an arcane set wears that the wear rules of its reference build refuse (arcane spell failure, shields)."""
    out: list[str] = []
    try:
        ctx = make_ctx(engine, role, data=D)
        rules = wear.rules_for(ctx.build, D, main=ctx.spec.get("main"))
        for sl in ("Armor", "Weapon2", "Weapon1"):
            it = _row_item(D, items.get(sl))
            if it is not None and not _is_craft(items[sl]["item"]):
                ok, why = wear.allowed(it, sl, rules)
                if not ok:
                    out.append(f"{sl}: {why}")
    except Exception:                         # noqa: BLE001
        pass
    return out


def _role_gate_problems(sc: dict, engine: str, role: str) -> list[str]:
    """The role gates of a published set: not below the Cannith baseline on DPS, tank EHP, healer heal and spell DC."""
    out: list[str] = []
    tol = P("gate_dps_tolerance")
    gates = ROLE_GATES.get(role, ())
    if "dps" in gates and sc.get("dps_rel") is not None and sc["dps_rel"] < 1.0 - tol:
        out.append(f"dps x{sc['dps_rel']:.2f} of the Cannith baseline")
    if "ehp" in gates and sc.get("ehp_rel") is not None and sc["ehp_rel"] < 1.0 - tol:
        out.append(f"ehp x{sc['ehp_rel']:.2f} of the Cannith baseline (a tank set is never below it)")
    if "heal" in gates and sc.get("heal_rel") is not None and sc["heal_rel"] < 1.0 - tol:
        out.append(f"heal x{sc['heal_rel']:.2f} of the Cannith baseline")
    if "dc" in gates and dc_weight(engine) > 0 and sc.get("dc") is not None and sc.get("dc_baseline") is not None \
            and sc["dc"] < sc["dc_baseline"] - P("gate_dc_tolerance"):
        out.append(f"spell DC {sc['dc']:.1f} below the baseline's {sc['dc_baseline']:.1f}")
    return out


def realism_problems(d: dict, D=None) -> list[str]:
    """What a published set does that a good player would not (round 9 guards, CAST-1 / CAST-2 / CAST-5 / M3); ``[]`` for a set without scores.

    * a martial set (melee, ranged, tank, trapsmith group) always has a Weapon1;
    * a caster or healer set wears an implement in Weapon1 or Weapon2 when one the build may wield exists at ``min_level <= lo``;
    * an arcane engine (:data:`ARCANE_ENGINES`) wears no armour or shield that the wear rules of its reference build refuse (arcane spell failure);
    * no published set is below the Cannith baseline on the figures of its role (:data:`ROLE_GATES`): DPS, DC, tank EHP, healer heal;
    * a tank wears no Buckler."""
    D = _data(D)
    out: list[str] = []
    sc = d.get("scores") or {}
    if "S_band" not in sc:
        return out
    engine, role, lo = d["engine"], d["role"], d["level_lo"]
    group = _role_group(role)
    items = d.get("items") or {}
    if group in ("melee", "ranged", "tank", "trapsmith") and "Weapon1" not in items:
        out.append("no Weapon1: a martial set is never scored without a weapon")
    if group in IMPLEMENT_GROUPS:
        missing = _missing_implement_problem(items, D, engine, role, lo)
        if missing:
            out.append(missing)
    if engine in ARCANE_ENGINES:
        out += _arcane_wear_problems(items, D, engine, role)
    out += _role_gate_problems(sc, engine, role)
    if "Weapon2" in items and is_two_handed(_row_item(D, items.get("Weapon1"))):
        out.append(f"Weapon2 {items['Weapon2'].get('item')} worn with the two-handed {items['Weapon1'].get('item')}")
    if role == "tank" and (_row_item(D, items.get("Weapon2")) or {}).get("weapon", {}).get("type") == "Buckler":
        out.append("a tank wears a Buckler")
    return out


def weapon_scaling_warning(d: dict, D=None) -> str | None:
    """M4: the Weapon1 enhancement of a published martial set against the best plain weapon of its type at ``lo`` (None when it keeps up)."""
    D = _data(D)
    if _role_group(d["role"]) not in ("melee", "ranged", "tank"):
        return None
    row = (d.get("items") or {}).get("Weapon1")
    if not row:
        return None
    m = re.match(r"^Leveling (.+) \+(\d+)$", row["item"])
    if m:
        plus, wtype = int(m.group(2)), m.group(1)
    else:
        it = D.items.get(row["item"]) or {}
        plus, wtype = _weapon_plus(it), (it.get("weapon") or {}).get("type")
    if not wtype:
        return None
    from .. import leveling_gear as lg
    want = int(lg.WEAPON_PLUS(d["level_lo"], D, wtype))
    if want and plus < P("weapon_scaling_min_ratio") * want:
        return f"weapon_scaling {d['engine']}/{d['role']}/{d['band'][0]}-{d['band'][1]}: {row['item']} is +{plus}, the best plain {wtype} at level {d['level_lo']} is +{want}"
    return None


def rescore_set(d: dict, D=None) -> dict:
    """Re-score a published set with the running code: ``{"S_band", "S_by_level"}`` of the same items on the engine's reference build."""
    D = _data(D)
    gset = GearSet.from_dict(d)
    ctx = make_ctx(d["engine"], d["role"], data=D)
    band = tuple(d["band"])
    s = Session(ctx, band, endgame=(d.get("kind") == "endgame" or band == (ENDGAME_LEVEL, ENDGAME_LEVEL)), budget=1)
    s.set_baseline()
    s.cap = 10 ** 9                                   # a re-score is not a search: no evaluation budget
    for lv in _levels(s):
        s.baseline_metrics(lv)
    ms = _score_state(s, gset.state())
    S_by = {k: ms[v].S for k, v in (("lo", s.lo), ("mid", s.mid), ("hi", s.hi))}
    return {"S_band": _clamp(_mean(S_by.values()), 0.0, 100.0), "S_by_level": S_by}


def _published_rows(e: str, sets: list | None, root: Path) -> list:
    """The published sets (dicts) of one engine: from ``sets`` when given, else from ``<root>/{leveling,endgame}-<engine>.json``."""
    rows: list = []
    if sets is not None:
        rows = [x.to_dict() if isinstance(x, GearSet) else x for x in sets if (x.engine if isinstance(x, GearSet) else x["engine"]) == e]
    else:
        for kind in ("leveling", "endgame"):
            f = root / f"{kind}-{e}.json"
            if f.exists():
                doc = json.loads(f.read_text(encoding="utf-8"))
                rows += doc.get("bands") or list((doc.get("sets") or {}).values())
    return rows


def _structure_failures(tag: str, d: dict, D) -> list[str]:
    """The failures of one published set that need no re-score: structure, baseline / kit / curated gaps, flags, realism."""
    fails = [f"{tag}: {m}" for m in check_gearset_dict(d, D)]
    if d["delta_vs_cannith"] < -1e-9:
        fails.append(f"{tag}: below the Cannith baseline ({d['delta_vs_cannith']:+.3f})")
    if d.get("kind") == "endgame" or d["band"] == [ENDGAME_LEVEL, ENDGAME_LEVEL]:
        dk = d.get("delta_vs_ref_kit")
        if dk is not None and dk < -1e-9 and not d.get("ref_kit_gap"):
            fails.append(f"{tag}: below the level-legal reference kit with no ref_kit_gap entry")
    if d["engine"] in KI_ENGINES and not {"ki_unvalidated", "rank_only"} <= set(d["flags"]):
        fails.append(f"{tag}: ki engine without ki_unvalidated + rank_only")
    if "model_hot_spot" in d["flags"] and "rank_only" not in d["flags"]:
        fails.append(f"{tag}: model_hot_spot without rank_only")
    dc = d.get("delta_vs_curated")
    if dc is not None and dc < -1e-9:
        fails.append(f"{tag}: below the curated list ({dc:+.3f})")
    fails += [f"{tag}: {m}" for m in realism_problems(d, D)]
    return fails


def _stale_failures(tag: str, d: dict, D) -> list[str]:
    """The failure of a set whose reference build changed or whose re-scored ``S_band`` moved by more than ``stale_tolerance`` (else ``[]``)."""
    fails: list[str] = []
    try:
        cur_ref = (REFERENCE_BUILDS.get(d["engine"]) or {}).get("id")
        if d.get("reference_build") and cur_ref and d["reference_build"] != cur_ref:
            fails.append(f"{tag}: stale, built for reference build {d['reference_build']}, the current one is {cur_ref}")
        else:
            now = rescore_set(d, D)
            if abs(now["S_band"] - d["scores"]["S_band"]) > P("stale_tolerance"):
                fails.append(f"{tag}: stale, published S_band {d['scores']['S_band']:.1f}, re-scored {now['S_band']:.1f} "
                             f"(tolerance {P('stale_tolerance'):g}). Fix: python3 tools/gen_gearsets.py --engine {d['engine']}")
    except Exception as exc:                          # noqa: BLE001 - a set the running code cannot score is reported, not fatal
        fails.append(f"{tag}: cannot be re-scored ({type(exc).__name__}: {exc})")
    return fails


def _check_row(d: dict, D, rescore: bool) -> tuple[list[str], list[str]]:
    """``(failures, warnings)`` of one published set."""
    tag = f"{d['engine']}/{d['role']}/{d['band'][0]}-{d['band'][1]}"
    fails = _structure_failures(tag, d, D)
    warns: list[str] = []
    w = weapon_scaling_warning(d, D) if (d.get("scores") or {}).get("S_band") is not None else None
    if w:
        warns.append(w)
    why = stale_reason(d) if rescore else None
    if why:
        warns.append(f"{tag}: {why}")
    if rescore and (d.get("scores") or {}).get("S_band") is not None:
        fails += _stale_failures(tag, d, D)
    return fails, warns


def verify(engine: str | None = None, *, sets: list | None = None, root: Path | None = None, rescore: bool | None = None, data=None) -> dict:
    """Gates of design 4.3 step 8 on published sets (``data/gearsets/*.json``, or ``sets`` given as ``GearSet`` / dicts):
    structure + rule W + item existence + sources, set score >= Cannith baseline, endgame set >= level-legal kit or a ``ref_kit_gap``,
    ki flags, hot-spot flag, and since round 9 the realism guards (:func:`realism_problems`) and, with ``rescore``, a re-score of every set by the
    running code: a set whose published ``S_band`` differs by more than ``stale_tolerance`` points, or whose reference build is not the current one,
    is stale (a failure). ``rescore`` defaults to True for the published files (about 1 s per set) and False for ``sets`` given by the caller.
    ``warnings`` lists what is not a failure: a different ``engine_version`` and the ``weapon_scaling`` of martial sets (M4)."""
    D = _data(data)
    root = Path(root) if root else ROOT / "data" / "gearsets"
    if rescore is None:
        rescore = sets is None
    engines = [engine] if engine else list(ENGINE_ROLES)
    report: dict = {"ok": True, "engines": {}, "gates": ["structure", "rule_W", "items_exist", "source_confidence", ">=cannith",
                                                          ">=ref_kit_or_gap", "ki_rank_only", "hot_spot_rank_only", "realism"]
                    + (["rescore"] if rescore else []), "engine_version": None}
    for e in engines:
        rows = _published_rows(e, sets, root)
        fails: list[str] = []
        warns: list[str] = []
        if not rows:
            report["engines"][e] = {"status": "no_data", "sets": 0, "failures": [], "warnings": [], "Fix": f"generate with python3 tools/gen_gearsets.py --out {root}"}
            continue
        for d in rows:
            row_fails, row_warns = _check_row(d, D, rescore)
            fails += row_fails
            warns += row_warns
        report["engines"][e] = {"status": "checked", "sets": len(rows), "failures": fails, "warnings": warns}
        report["ok"] = report["ok"] and not fails
    if all(v["status"] == "no_data" for v in report["engines"].values()):
        report["ok"] = False
    report["engine_version"] = engine_version() if rescore else None
    return report
