"""``python -m service upgrades FILE.DDOBuild``: the few gear changes that help a build most, from the gear it wears (no whole-set solver).

A thin layer over :func:`ddoengine.gearopt.upgrades.upgrades` (the search, its rules and its constants are documented there): bytes in,
:class:`ServiceError` out, and for every change where the new item drops (the engine's item-source table: quest, pack, raid, rare chest),
what the character gains and loses with the evidence letter of each figure, the index before and after, and an independent legality check of
the set reached (``legal.check_gear``). ``verify=True`` re-evaluates the starting build and every cumulative step through ``service.report``,
the public path, and returns its figures next to the engine's.

Figures are indexes (100 = the build as it wears its gear), never an absolute DPS; evidence D (the objective of the role is a design choice,
not a measurement of the game).
"""
from __future__ import annotations

import dataclasses
import time
from typing import Callable

from . import SCHEMA_VERSION, SERVICE_VERSION
from .errors import ServiceError
from .importer import load_build

KIND = "upgrades"
MESSAGE = ("Single gear changes from the gear this build wears, picked one after the other and each evaluated on the set reached so far, "
           "with the engine's own objective. Indexes, not absolute DPS; evidence D (design objective, not validated against the game).")


def _as_build(x):
    if isinstance(x, (bytes, bytearray, memoryview)):
        return load_build(bytes(x))
    if hasattr(x, "class_levels") and hasattr(x, "race"):
        return x
    raise ServiceError("bad_request", f"build must be a Build or the bytes of a .DDOBuild file, got {type(x).__name__}",
                       "read the file in binary mode and pass its bytes")


def _split_fix(exc: Exception) -> tuple[str, str]:
    msg, sep, fix = str(exc).partition("Fix:")
    return msg.strip().rstrip("."), (fix.strip() if sep else "check the inputs")


def _source(name: str, items: dict) -> dict:
    """Where an item drops, from the engine's item-source table (``itemsources``): text, quest, pack, raid / rare flags and the evidence letter."""
    from ddoengine import itemsources
    it = items.get(name) or {}
    alts = itemsources.item_alternatives(name, items)
    rec = itemsources.source_of(name)
    text = (it.get("drop_location") or "").strip()
    return {"where": text or None, "source": rec.get("source"), "quest": rec.get("quest"), "pack": rec.get("pack"),
            "raid_only": bool(alts) and all(a["raid"] for a in alts), "raid_possible": any(a["raid"] for a in alts),
            "rare_chest_only": bool(text) and itemsources.rare_only(text),
            "evidence": rec.get("confidence") or "D", "known": bool(alts) and rec.get("source") != "unknown"}


def _decorate(rep: dict, items: dict) -> None:
    for ch in rep["changes"]:
        for row in ch["out"] + [ch["in"]]:
            row.update(_source(row["item"], items))


def _legal(build, P, before: dict, after: dict, swapped=()) -> dict:
    """Independent legality check (``legal.check_gear``: levels, hands, augment colours, requirements, minor artifact, proficiencies) of the set
    reached; the problems the gear you wear already has are reported apart, only the new ones count against the changes."""
    from ddoengine import legal
    from ddoengine.gearopt.refine import state_text
    try:
        b_rep = legal.check_gear(build, state_text(P, before)[0], filigrees=True)
        a_rep = legal.check_gear(build, state_text(P, after)[0], filigrees=True)
    except Exception as exc:                                        # noqa: BLE001 - said, never fatal
        return {"checked": False, "error": f"{type(exc).__name__}: {exc}"}
    def norm(e) -> str:                                             # the same problem with another item in the slot is not a new problem
        text = str(e)
        for n in sorted(swapped, key=len, reverse=True):
            text = text.replace(n, "<swapped item>")
        return text
    old = {norm(e) for e in b_rep["errors"]}
    new = [str(e) for e in a_rep["errors"] if norm(e) not in old]
    return {"checked": True, "ok": not new, "new_errors": new[:10], "already_in_your_gear": sorted(str(e) for e in b_rep["errors"])[:10],
            "warnings": [str(w) for w in a_rep["warnings"] if norm(w) not in {norm(x) for x in b_rep["warnings"]}][:10]}


def _report_figures(build, state_text_: str, scenario: str, role: str | None) -> dict:
    """The public report's relative figures of the build wearing ``state_text_`` (dps_rel and the solo skull of each scored scenario)."""
    from .report import report
    rep = report(dataclasses.replace(build, gear_text=state_text_), scenario=scenario, role=role)
    if not rep.get("scored"):
        return {"scored": False, "reason": (rep.get("not_scored") or {}).get("reason")}
    return {"scored": True, "scenarios": {n: {"dps_rel": s["dps_rel"]["value"], "skull_solo_current": s["skull_solo_current"]["value"]}
                                         for n, s in rep["scenarios"].items()}}


def _objective_figures(P, state_text_: str, build) -> dict:
    """The objective's own figures (dps, ehp, ... of ``Problem.figures``) of the build wearing a gear text, through the ordinary text path
    (``stats.compute`` on the build with its gear text replaced, no ``GearResult`` built by the search): it checks that the set the search
    evaluated is the set the text describes."""
    from ddoengine import stats
    sheet = stats.compute(dataclasses.replace(P.ebuild, gear_text=state_text_), P.sc)
    return {k: float(v) for k, v in P.figures(sheet).items()}


def _verify(build, P, rep: dict, scenario: str, role: str | None) -> dict:
    """Start, then every cumulative step, through two paths: ``service.report`` (the public figures, fixed scenarios) and the text path of the
    objective's own scenario. ``{"steps": [{"label", "figures", "objective_text_path", "objective_ratio", "engine_ratio"}]}``."""
    from ddoengine.gearopt.refine import state_text
    from ddoengine.gearopt.upgrades import _swap_state
    st = rep["_start_state"]
    txt = state_text(P, st)[0]
    steps = [{"label": "as worn (the engine's reading of your gear)", "figures": _report_figures(build, txt, scenario, role), "objective_text_path": _objective_figures(P, txt, build)}]
    for ch in rep["changes"]:
        st = _swap_state(P, st, ch["slot"], ch["in"]["item"])
        txt = state_text(P, st)[0]
        steps.append({"label": f"+ {ch['slot']}: {ch['in']['item']}", "figures": _report_figures(build, txt, scenario, role),
                      "objective_text_path": _objective_figures(P, txt, build),
                      "engine_parts_after": ch["parts_after"]})
    base = steps[0]["figures"]
    b0 = steps[0]["objective_text_path"]
    for s in steps[1:]:
        f, o = s["figures"], s["objective_text_path"]
        if base.get("scored") and f.get("scored"):
            s["dps_rel_ratio"] = {n: (f["scenarios"][n]["dps_rel"] / base["scenarios"][n]["dps_rel"] if base["scenarios"][n]["dps_rel"] else None)
                                  for n in f["scenarios"]}
        s["objective_ratio"] = {k: (o[k] / b0[k] if b0.get(k) else None) for k in o}
    return {"scenario": scenario, "paths": ["service.report on the build with its gear text replaced by the set of each step (public figures, fixed scenarios)",
                                            "stats.compute + the objective's figures on the same text, in the scenario the search used (" + P.scenario_name + ")"],
            "steps": steps}


def upgrades(build, *, top: int = 3, role: str | None = None, content: str | None = None, level: int | None = None, workers: int | None = None,
             fast: bool = False, rotation=None, craft: bool = False, no_raid: bool = False, no_rare_chest: bool = False, verify: bool = False,
             verify_scenario: str = "P_reaper", progress: Callable | None = None) -> dict:
    """Report of the best single gear changes of a build (see the module docstring). ``build``: a ``Build`` or the bytes of a ``.DDOBuild``;
    ``fast``: the sheet DPS model instead of the build's own spells; ``craft``: also propose Cannith Crafted items; ``no_raid`` / ``no_rare_chest``:
    leave out items whose every source is a raid / a rare chest. Raises :class:`ServiceError` (``bad_request``, ``unsupported_engine``, ``data_error``)."""
    from ddoengine import effects, gearsets
    from ddoengine.gearopt import upgrades as eng
    from .report import data_version
    from ddoengine import score
    b = _as_build(build)
    prof = None
    if no_raid or no_rare_chest:
        from ddoengine.gearopt import profile_filter as pf
        prof = pf.from_options(None, no_raid=no_raid, no_rare_chest=no_rare_chest)
    t0 = time.perf_counter()
    try:
        res = eng.upgrades(b, role=role, content=content, level=level, top=top, workers=workers, dps_model="sheet" if fast else "build",
                           rotation=rotation, no_craft=not craft, profile=prof, progress=progress)
    except effects.UnknownBonusType as exc:
        msg, fix = _split_fix(exc)
        raise ServiceError("data_error", msg, fix) from None
    except gearsets.UnsupportedEngine as exc:
        msg, fix = _split_fix(exc)
        raise ServiceError("unsupported_engine", msg, fix) from None
    except ValueError as exc:                                       # UpgradeError, unknown role / content / level
        msg, fix = _split_fix(exc)
        raise ServiceError("bad_request", msg, fix) from None
    P = res.pop("_problem")
    start = res.pop("_start_state")
    final = res.pop("_final_state")
    rep = {"schema_version": SCHEMA_VERSION, "service_version": SERVICE_VERSION, "kind": KIND, "absolute_reliable": False, "validated": False,
           "evidence": "D", "message": MESSAGE, "engine_version": score.engine_version(), "data_version": data_version(),
           "role_label": ("role chosen by you" if res["role_given"] else
                          f"role derived from the engine '{res['engine']}': pass --role to change it (roles: caster = damage, dc_caster = save DC, melee, ranged...)"),
           "craft_proposed": bool(craft), "filters": {"no_raid": bool(no_raid), "no_rare_chest": bool(no_rare_chest)}, **res}
    _decorate(rep, P.D.items)
    swapped = {r["item"] for ch in rep["changes"] for r in ch["out"] + [ch["in"]]}
    rep["legality"] = _legal(b, P, start, final, swapped) if rep["changes"] else None
    if verify and rep["changes"]:
        rep["_start_state"] = start
        try:
            rep["verification"] = _verify(b, P, rep, verify_scenario, role)
        except ServiceError:
            raise
        except Exception as exc:                                    # noqa: BLE001 - the public path could not read the set: said, the answer stays
            rep["verification"] = {"error": f"{type(exc).__name__}: {exc}"}
        rep.pop("_start_state", None)
    rep["service_seconds"] = round(time.perf_counter() - t0, 1)
    return rep


def _fmt_item(row: dict | None) -> str:
    return "(empty)" if not row else f"{row['item']} (minimum level {row['minimum_level']})"


def _flags(row: dict) -> str:
    out = []
    if row.get("raid_only"):
        out.append("RAID")
    elif row.get("raid_possible"):
        out.append("raid or other")
    if row.get("rare_chest_only"):
        out.append("RARE chest")
    return " [" + ", ".join(out) + "]" if out else ""


def _group(rows: list, limit: int = 6) -> str:
    """Figures as text; stats of one family that moved the same way (spell_crit.Chaos / Evil / Good ...) are written once."""
    groups: dict = {}
    for m in rows:
        root, dot, sub = m["stat"].partition(".")
        groups.setdefault((root, m["before"], m["after"], m["delta"], m["evidence"]), []).append(sub if dot else "")
    parts = []
    for (root, b, a, d, ev), subs in groups.items():
        name = root if not subs[0] else (f"{root}.{subs[0]}" if len(subs) == 1 else f"{root}.{{{'/'.join(subs)}}}")
        parts.append(f"{name} {b:g} -> {a:g} ({d:+g}) [{ev}]")
    more = f" (+{len(parts) - limit} more in --json)" if len(parts) > limit else ""
    return "; ".join(parts[:limit]) + more


def _sets_text(rows: list) -> str:
    return "; ".join(f"{r['set']} {r['pieces_before']} -> {r['pieces_after']} pieces (tiers {r['tiers_before']} -> {r['tiers_after']} of {r['tiers_total']}) [E]" for r in rows)


def _figure(m: dict) -> str:
    return f"{m['stat']} {m['before']:g} -> {m['after']:g} ({m['delta']:+g}) [{m['evidence']}]"


def summary(rep: dict) -> str:
    """Plain-text rendering of an :func:`upgrades` report."""
    ex = ", ".join(f"{k}^{v:g}" for k, v in rep["objective"]["exponents"].items())
    out = [f"{rep['build']} (level {rep['level']}): engine {rep['engine']}, role {rep['role']} ({rep['role_label']})",
           f"objective J = {ex} [D]; evaluated at level {rep['level']}, content {rep['content']}, scenario {rep['scenario']}, "
           f"DPS model {rep['dps_model']}" + ("" if rep["dps_model"] == "build" else " (sheet model: credits every element)"),
           f"{rep['singles_evaluated']} single swaps evaluated from the gear you wear, {rep['improving_singles']} improve the objective by at least "
           f"{rep['min_gain'] * 100:.1f}% [D]; {rep['evaluations']} engine evaluations on {rep['workers']} worker(s), {rep['seconds']} s",
           "never an item above level " + str(rep["level"]) + ", never one the build cannot wear; Cannith Crafted items " +
           ("included" if rep["craft_proposed"] else "not proposed (their value is in affixes you must craft)")]
    for n in rep["start_notes"][1:]:
        n = n.removeprefix("seed gear: ")
        out.append(("worn but not counted by the engine: " + n.removeprefix("baseline piece dropped: ")) if n.startswith("baseline piece dropped") else "note: " + n)
    out += ["warning: " + w for w in rep["warnings"]]
    if rep["no_change_helps"]:
        out.append("")
        out.append("No single change from the gear you wear improves the objective by a meaningful amount: the set you wear is a local optimum for "
                   "single swaps among all the items of the game that you may wear at level " + str(rep["level"]) + ". This is the model's verdict "
                   "(evidence D), not a proof.")
        for r in rep["ranking"][:3]:
            out.append(f"  closest: {r['slot']}: {r['item']} (J x{r['J_ratio']:.3f})")
        return "\n".join(out)
    out += ["", f"Best {len(rep['changes'])} single change(s), picked one after the other (every remaining swap is evaluated again on the set reached so far, "
            "so overlapping changes are not counted twice):"]
    for i, ch in enumerate(rep["changes"], 1):
        old = "; ".join(_fmt_item(r) for r in ch["out"]) if ch["out"] else "(empty)"
        out.append(f"{i}. {ch['slot']}: {old}  ->  {_fmt_item(ch['in'])}")
        inn = ch["in"]
        cls = f" ({inn['source']})" if inn.get("source") and inn["source"] not in ("quest", "unknown", "raid") else ""
        out.append(f"   drops: {inn.get('where') or 'source unknown to the engine'}" + (f" (pack {inn['pack']})" if inn.get("pack") else "") + cls + _flags(inn)
                   + f" [{inn['evidence']}]")
        alone = f"; alone from your set x{ch['J_ratio_alone']:.3f}" if ch.get("J_ratio_alone") else ""
        out.append(f"   index {ch['index_before']:.1f} -> {ch['index_after']:.1f} (x{ch['J_ratio']:.3f} on the set reached before this change{alone}) [D]")
        pb, pa = ch["parts_before"], ch["parts_after"]
        out.append("   objective parts: " + "; ".join(f"{k} x{pa[k] / pb[k]:.3f}" for k in pb if pb[k]) + " [D]")
        down = [f"{k} x{pa[k] / pb[k]:.3f}" for k in pb if pb[k] and pa[k] / pb[k] < 0.999]
        if down:
            out.append("   trade-off: this change LOWERS " + ", ".join(down) + " and is picked for what the other figures gain [D]")
        if ch.get("hit_chance_driven"):
            out.append(f"   caution: the gain is mostly hit chance: your attack bonus rises against the assumed monster (armour class {ch.get('target_ac')}, evidence D); "
                       "the index overstates it when your real target is easier to hit (the public report's fixed scenarios show far less)")
        gains = [m for m in ch["moves"] if m["delta"] > 0]
        losses = [m for m in ch["moves"] if m["delta"] < 0]
        out.append("   gains: " + (_group(gains) or "none"))
        out.append("   loses: " + (_group(losses) or "nothing the sheet shows"))
        if ch["sets"]:
            out.append("   sets: " + _sets_text(ch["sets"]))
        au = ch["augments"]
        out.append(f"   augments: {len(au['moved'])} moved from the old item" + (f", {len(au['dropped'])} dropped (no slot of their kind: {', '.join(au['dropped'])})" if au["dropped"] else "")
                   + f"; {au['new_item_empty']} slot(s) of the new item stay empty (the old item filled {au['old_item_filled']} of {au['old_item_slots']}, none are assumed filled)")
        if ch["filigrees_lost"]:
            out.append(f"   filigrees lost with it: {', '.join(ch['filigrees_lost'])}")
        floors = [f"{k} {v['value']:g}/{v['min']:g}" for k, v in ch["floors_after"].items() if ch["floors_before"].get(k, {}).get("ok") != v["ok"]]
        if floors:
            out.append("   floors that change: " + "; ".join(floors))
    t = rep["together"]
    out.append("")
    out.append(f"The {len(rep['changes'])} together: index 100.0 -> {t['index_after']:.1f} (x{t['J_ratio']:.3f}) [D]"
               + (f"; each taken alone from your set they would multiply to x{t['sum_of_picks_alone']:.3f}" if t.get("sum_of_picks_alone") else ""))
    ind = rep.get("independent_together")
    if ind:
        out.append(f"   the {len(ind['slots'])} best singles chosen independently ({', '.join(ind['slots'])}) give x{ind['J_ratio']:.3f} together: "
                   + ("the greedy choice is better or equal" if t["J_ratio"] >= ind["J_ratio"] - 1e-9 else "the independent choice is better"))
    gains = [m for m in t["moves"] if m["delta"] > 0]
    losses = [m for m in t["moves"] if m["delta"] < 0]
    out.append("   gains: " + (_group(gains, 8) or "none"))
    out.append("   loses: " + (_group(losses, 8) or "nothing the sheet shows"))
    lg = rep.get("legality")
    if lg:
        out.append("legality of the final set (legal.check_gear): " + ("not checked: " + lg.get("error", "") if not lg["checked"] else
                   "ok, no problem that your current gear does not already have" if lg["ok"] else "PROBLEMS: " + "; ".join(lg["new_errors"])))
    v = rep.get("verification")
    if v and "steps" in v:
        out.append("")
        out.append(f"Check of the sets through two paths: the public report ({v['scenario']}, fixed scenarios) and the objective's own scenario ({rep['scenario']}) on the gear text:")
        for s in v["steps"]:
            f, o = s["figures"], s["objective_text_path"]
            rep_txt = ("not scored (" + str(f.get("reason")) + ")") if not f.get("scored") else "  ".join(
                (f"{n} dps_rel x{s['dps_rel_ratio'][n]:.3f}" if s.get("dps_rel_ratio", {}).get(n) else f"{n} dps_rel (reference)") for n in f["scenarios"])
            ratio = s.get("objective_ratio")
            if ratio:
                eng = s.get("engine_parts_after") or {}
                sp = rep["start_parts"]
                obj = "  ".join(f"{k} x{r:.3f}" + (f" (search: x{eng[k] / sp[k]:.3f})" if eng.get(k) and sp.get(k) else "") for k, r in ratio.items() if r)
            else:
                obj = "reference (as worn)"
            out.append(f"  {s['label']}")
            out.append(f"      report: {rep_txt}")
            out.append(f"      objective figures on the text, against as worn: {obj}")
    elif v:
        out.append("verification failed: " + v.get("error", ""))
    out.append("Evidence letters: [E] exact from the game data, [M] modelled or sourced, [C] calibrated, [D] default guess. Indexes, never an absolute DPS.")
    return "\n".join(out)
