"""Simulated parse: an in-game-parser style damage report computed by the engine model.

    python -m ddoengine.simparse <build_id_or_.DDOBuild_path> [--scenario P_reaper] [--duration 60] [--targets 1] [--json]
    python -m ddoengine.simparse --all [--scenario P_reaper] [--duration 60] [--targets 1] [--top 10] [--force]

The report is a MODEL output, not a recorded parse: damage/ has no calibration on post-81.4 parses
(``damage.ABSOLUTE_RELIABLE`` is False), so absolute numbers are in model units and only the ratio to a reference of the
same engine (DPS_rel, with its interval) is interpretable. The report says so on its first lines.

Sources are obtained by re-evaluating the damage model with one mechanic switched off at a time (public API of
damage/ only), so the rows add up exactly to the model total:

    weapon      main-hand hits without Doublestrike (and without the off-hand)
    offhand     off-hand hits without Doublestrike  = total(no DS) - total(no DS, no off-hand)
    doublestrike  extra hits = auto(full) - auto(DS off), main hand and off hand
    shield bash SnB bash (no Doublestrike in the model)
    sneak, imbue  as computed by damage/ (they include their own share of Doublestrike hits)
    procs         one row per proc of ddoengine.procs (structured dice, described procs, vorpal), plus any sheet proc
    actives       one row per scheduled ability of ddoengine.actives (gross, buffs included) and one NEGATIVE row for the
                  auto-attack time the animations displace, so the rows add up to the net term of damage/
    aoe           (--targets N > 1 only) Strikethrough on weapon hits and area procs on the other N - 1 enemies
    spells / ki / eldritch blast  per spell (single-entry rotations), shares applied to the rotation total

Evidence levels (E exact, M modelled, C calibrated, D default) are carried per source. English output only.

Inputs and rankings (audit 2026-11): the report carries ``inputs`` (``score.input_quality``: gear lines and source 'own' | 'kit', missing weapon,
parsed structure), the ``confidence`` split into ``input_quality`` and ``model_calibration``, and for a spell engine ``fort_interval`` (the figure with
the target's fortification applied to spell crits). ``simulate(engine=...)`` pins the engine; a ``reference_kit`` run pins the engine of the build's own
gear. ``run_all(only=..., engines=...)`` runs a subset with pinned engines and ``row_of`` is the ranking row (see tools/rank_builds.py).
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import re
import sys
import textwrap
import time
from pathlib import Path

from . import _sources, buildmodel, damage, score as score_mod, scenario as scenario_mod

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "cache" / "simparse"
DEFAULT_DURATION = 60.0
DISPLACED_AUTO = "Auto-attack time displaced"
#: What the "Actives" row means (the old label said "NOT MODELLED", which was false for every run that passes a Build).
ACTIVES_NOT_PRICED = ("not priced in this run (damage param include_actives is off or no Build was passed); a normal simulate prices the build's own "
                      "actives in actives.py: one 'Active:' row each, net of the auto-attack time they displace")
CASTER_ACTIVES_NOTE = ("casters price their actives inside spells/ (the Spell rows above already include them: cooldown-limited spells, SLAs, "
                       "Wellspring); this row is only the weapon-style actives term of damage param caster_actives (0 = none added)")

BANNER = ("SIMULATED PARSE (engine model, not a recorded parse). Absolute damage is in model units and is NOT calibrated "
          "on post-81.4 parses; read DPS_rel (ratio to a reference of the same engine) and its interval instead.")


class SimparseError(Exception):
    """A build could not be loaded or simulated; the message is user-facing."""


# --------------------------------------------------------------------------- loading
def load_build(ref: str):
    """Load a Build from a ddobuildhub id, a data/builds file, a build.txt or a .DDOBuild file (via ddobuild_import)."""
    p = Path(str(ref))
    if p.suffix.lower() == ".ddobuild":
        try:
            from . import ddobuild_import  # written by another agent; guarded import
        except ImportError as exc:
            raise SimparseError(f"cannot read {p.name}: module ddoengine.ddobuild_import is not available ({exc}). "
                                "Use a ddobuildhub build id instead.") from exc
        for fn in ("load", "import_build", "load_ddobuild", "from_file", "import_file"):
            f = getattr(ddobuild_import, fn, None)
            if callable(f):
                try:
                    b = f(str(p))
                except Exception as exc:
                    raise SimparseError(f"cannot read {p.name} with ddobuild_import.{fn}: {type(exc).__name__}: {exc}") from exc
                if hasattr(b, "class_levels"):
                    return b
                raise SimparseError(f"ddobuild_import.{fn} did not return a Build (got {type(b).__name__})")
        raise SimparseError("ddoengine.ddobuild_import has no load/import_build/load_ddobuild/from_file function")
    try:
        return buildmodel.load(str(ref))
    except (FileNotFoundError, ValueError) as exc:
        raise SimparseError(f"cannot load build {ref!r}: {exc}") from exc


def build_id(build, ref: str | None = None) -> str:
    """Stable id of a build: ddobuildhub id from the Build, else the file stem of `ref`, else a content hash."""
    bid = (build.raw or {}).get("id")
    if bid:
        return str(bid)
    if ref and Path(ref).suffix:
        return Path(ref).stem
    return "build-" + build_hash(build)[:12]


_VOLATILE_RAW = {"views", "likes", "fetched", "comments", "author_url", "description", "other_notes", "tags", "edited"}


def build_hash(build) -> str:
    """SHA-256 of the build content that can change a result (volatile page metadata excluded)."""
    d = build.to_dict()
    d["raw"] = {k: v for k, v in (d.get("raw") or {}).items() if k not in _VOLATILE_RAW}
    if build_stale(build)["declared_dead"]:          # build_stale reads the volatile description / notes: their verdict is an input of the report
        d["declared_dead"] = True                    # added only when true, so every other key stays as before
    return hashlib.sha256(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()


# --------------------------------------------------------------------------- crit split
def crit_split(w: dict, power: float, pct_phys: float = 0.0, seeker: float = 0.0, p_crit_active: float = 1.0, *,
               n_nt_hit: float | None = None) -> tuple:
    """(non_crit_part, crit_part) of damage.weapon_hit: same formula, split into hits that crit and hits that do not.

    ``non_crit_part + crit_part == damage.weapon_hit(...)[0]``, including the dice bonus ``bd`` inside [W], the separate crit flat bonus ``cb``
    and the ``n_nt_hit`` non-threat faces that beat the AC (None = all). Source: formules-degats §3.1/§10 (as damage.py) [M].
    """
    dice = w["n"] * (w["s"] + 1) / 2 + w.get("bd", 0.0)
    scaled = (dice * w["w"] + w["bonus"]) * (1 + power / 100) * (1 + pct_phys / 100)
    faces = max(0.0, min(19.0, w["F"]))
    f1920, fother, noncrit = min(2.0, faces), max(0.0, faces - 2.0), 19.0 - faces
    if n_nt_hit is not None:
        noncrit = max(0.0, min(noncrit, n_nt_hit))
    pc = max(0.0, min(1.0, p_crit_active))
    crit_base = scaled + seeker
    if w.get("cb") is not None:
        crit_base = (dice * w["w"] + w["cb"]) * (1 + power / 100) * (1 + pct_phys / 100) + seeker
    crit = (fother / 20) * pc * crit_base * w["mult"] + (f1920 / 20) * pc * crit_base * w["m1920"]
    normal = (noncrit / 20) * scaled + (fother / 20) * (1 - pc) * scaled + (f1920 / 20) * (1 - pc) * scaled
    return normal, crit


def spell_crit_share(c: float, scd: float, form: str = "v2", p_fort: float = 1.0) -> float:
    """Share of the damage of a spell that comes from critical casts, c as a fraction, scd in %. Same forms as spells.crit_expect
    (v2 default: E = 1 + c(1 + SCD/100); 'a'; 'wiki'; 'mit' = damage.py's alternative) and the same fortification factor ``p_fort`` [D: crit form not measured]."""
    c = max(0.0, min(1.0, c)) * max(0.0, min(1.0, p_fort))
    mult = {"wiki": 2.0, "a": 1.0 + scd / 100.0, "mit": 3.0 + scd / 100.0}.get(form, 2.0 + scd / 100.0)
    e = 1.0 + c * (mult - 1.0)
    return c * mult / e if e > 0 else 0.0


def _element_value(table, element: str) -> float:
    """Value of a per-element dict (or scalar) for `element`; 0 if absent."""
    if isinstance(table, dict):
        v = table.get(element)
        return float(v) if isinstance(v, (int, float)) else 0.0
    return float(table) if isinstance(table, (int, float)) else 0.0


# --------------------------------------------------------------------------- sources
def _row(name, dps, level, element, crit_frac=0.0, hits_s=None, note=""):
    return {"name": name, "dps": float(dps), "level": level, "element": element, "crit_frac": float(crit_frac),
            "hits_per_s": hits_s, "note": note}


def _physical_sources(sheet: dict, engine: str, sc: dict, ev: dict) -> tuple:
    """Source rows for a melee or ranged engine and the (crit share of weapon hits) used for the crit block."""
    vals = damage._vals(sheet)
    spec = damage.ENGINES[engine]
    rot = sc.get("rotation") if isinstance(sc.get("rotation"), dict) else None
    two = spec["style"] in ("twf", "handwraps")
    d = ev["details"]
    t = ev["terms"]
    P = ev["params"]
    # engine loop 148: the Doublestrike split is arithmetic on the evaluation itself. Two more ``evaluate`` calls without ``build=`` left out the stance
    # toggles and the build-derived values, so their gain was counted as Doublestrike. ``kept``: the share of the weapon time left after the Piercing clicks
    kept = 1.0 - (((ev.get("extras") or {}).get("immunity_bypass") or {}).get("time_frac") or 0.0)
    bash = d.get("bash_dps", 0.0) * kept
    mh, oh = d["hits_mh_min"] * d["hit_mh"], d["hits_oh_min"] * d["hit_oh"]
    swings = t["auto"] - bash
    weapon = swings * (mh / (mh + oh)) / (1.0 + d["ds_eff"] / 100.0) if mh + oh > 0 else 0.0
    offhand = swings * (oh / (mh + oh)) / (1.0 + d["ds_oh"]) if mh + oh > 0 else 0.0
    ds = swings - weapon - offhand
    # crit fractions of the main-hand and off-hand hit (same formula as damage.weapon_hit), on the values the evaluation used (``crit_inputs``)
    used = d["crit_inputs"]
    w_main = damage._weapon(used["weapon_main"], damage.ENGINES[engine]["ref"]["values"]["weapon_main"])
    if not used["weapon_main"]:                     # the stand-in also takes the sheet's all-weapons critical multiplier, as damage.physical does
        extra = damage._f(used.get("crit_mult_no_weapon"))
        w_main = dict(w_main, mult=w_main["mult"] + extra, m1920=w_main["m1920"] + extra)
    args = (used["power"], used["pct_phys"], used["seeker"], used["pc"])
    nnt = d["p_hit"] * 20.0 - d["n_threat_faces"] if d.get("hit_mode") == "ac" and d.get("p_hit") is not None else None
    n_mh, c_mh = crit_split(w_main, *args, n_nt_hit=nnt)
    f_mh = c_mh / (n_mh + c_mh) if n_mh + c_mh > 0 else 0.0
    f_oh = f_mh
    if two and used["weapon_off"]:
        n_oh, c_oh = crit_split(damage._weapon(used["weapon_off"], None), *args, n_nt_hit=nnt)
        f_oh = c_oh / (n_oh + c_oh) if n_oh + c_oh > 0 else 0.0
    hs = d.get("hits_mh_min", 0.0) / 60.0, d.get("hits_oh_min", 0.0) / 60.0
    ds_share = (1 - 1 / (1 + d["ds_eff"] / 100.0)) if d.get("ds_eff") is not None else 0.0
    rows = [_row("Weapon (main hand)", weapon, "M", "Physical", f_mh, hs[0] / (1 + d["ds_eff"] / 100.0) if d.get("ds_eff") is not None else hs[0])]
    if two:
        rows.append(_row("Off hand", offhand, "M", "Physical", f_oh, None))
    rows.append(_row("Doublestrike" if spec["kind"] == "melee" else "Doubleshot", ds, "M", "Physical", f_mh, hs[0] * ds_share,
                     f"effective {d.get('ds_eff', 0):.0f} % after the U81.4 soft cap"))
    if bash > 0:
        rows.append(_row("Shield bash", bash, "D", "Physical", 0.0, None, "no crit, no Doublestrike in the model"))
    imbues = damage._imbues(dict(vals, weapon_main=used["weapon_main"], **used["imbues"]), rot or spec["rotation"], P, used["power"])
    if imbues or t["imbue"]:
        els = sorted({str(i.get("element")) for i in imbues if i.get("element")})
        label = "/".join(els) if els else "Elemental (imbue element not described)"
        rows.append(_row("Imbues", t["imbue"], "D", label, 0.0, None, "no crit unless damage param imbue_crits"))
    rows.append(_row("Sneak attack", t["sneak"], "M", "Physical (precision)", 0.0, None, "no crit; PRR and fortification apply"))
    rows += _proc_rows(vals, rot or spec["rotation"], ev)
    rows += _active_rows(ev)
    rows += _aoe_rows(ev)
    return rows, f_mh


def _proc_rows(vals: dict, rot: dict, ev: dict) -> list:
    """One row per proc (ddoengine.procs) plus the sheet's own procs; the rows add up to ``terms['procs']``."""
    ex = (ev.get("extras") or {}).get("procs")
    total = ev["terms"]["procs"]
    if ex is None:
        sheet_procs = list(vals.get("procs") or []) + list(rot.get("procs") or [])
        return [_row("Procs", total, "D", "Magical (as described)", 0.0, None,
                     "none provided by the sheet" if not sheet_procs else f"{len(sheet_procs)} proc(s)")]
    rows = []
    for r in ex["by_proc"]:
        el = r.get("damage_type") or "Untyped"
        note = f"{r['trigger']}, {r['triggers_per_s']:.3f}/s x {r['avg_damage']:,.0f}; mitigation {r.get('mitigation', '?').upper()}; {r['source']}"
        rows.append(_row(f"Proc: {r['name']}"[:60], r["dps"], r["evidence"], el, 0.0, r["triggers_per_s"], note))
    rest = total - sum(r["dps"] for r in rows)
    if abs(rest) > 1e-9 * max(1.0, total):
        rows.append(_row("Procs (sheet / rotation)", rest, "D", "Magical (as described)", 0.0, None, "procs given by the sheet or the rotation"))
    if not rows:
        rows.append(_row("Procs", 0.0, "D", "Magical (as described)", 0.0, None,
                         f"none found; {len(ex['unquantified'])} without a damage amount, {len(ex['excluded'])} excluded"))
    elif ex["unquantified"]:
        rows[-1]["note"] += f" | {len(ex['unquantified'])} proc(s) with no damage amount in the data are counted 0"
    return rows


def _active_rows(ev: dict) -> list:
    """One row per scheduled active (gross DPS, timed buffs included) and a negative row for the displaced auto-attack time."""
    ex = (ev.get("extras") or {}).get("actives")
    total = ev["terms"]["actives"]
    if ex is None:
        return [_row("Actives", total, "D", "Physical", 0.0, None,
                     ACTIVES_NOT_PRICED if not total else "provided by the rotation")]
    rows = []
    for a in ex["view"]["abilities"].values():
        gross = a["dps_gross"] + a["dps_from_buff"]
        note = (f"{a['uses_per_min']:.1f}/min, cooldown {a['cooldown_s']:g} s{'*' if a['cooldown_assumed'] else ''}, "
                f"{a['targets_hit']} target(s), priced as {' + '.join(a['priced_as'])}")
        rows.append(_row(f"Active: {a['name']}"[:60], gross, "D", "Physical" if "weapon hit(s)" in a["priced_as"] else "Mixed", 0.0,
                         a["uses_per_min"] / 60.0, note))
    displaced = total - sum(r["dps"] for r in rows)
    rows.append(_row(DISPLACED_AUTO, displaced, "D", "Physical", 0.0, None,
                     f"{ex['view']['auto_time_lost_frac']:.0%} of the swings are replaced by abilities of {ex['animation_s']:.2f} s (animation length is level D)"))
    return rows


def _aoe_rows(ev: dict) -> list:
    """Rows of the extra-target term (``--targets`` > 1)."""
    ex = ev.get("extras") or {}
    rows = [_row(x["name"][:60], x["dps"], x["level"], "Physical", 0.0, None, "Strikethrough / area size are defaults") for x in ex.get("aoe") or []]
    rest = ev["terms"].get("aoe", 0.0) - sum(r["dps"] for r in rows)
    if abs(rest) > 1e-9 * max(1.0, ev["dps_total"]):
        rows.append(_row("Extra targets", rest, "D", "Physical", 0.0, None))
    return rows


def _spell_module_rows(model: dict, vals: dict, ev: dict) -> tuple:
    """One source row per spell of the spells.py rotation (casts, DPS, element, crit share) + Actives; returns (rows, crit of the top row)."""
    from . import spells as spells_mod
    table = spells_mod.tables()[0]
    rows, crit_top = [], 0.0
    dur = model["duration"]
    cr = model.get("crit") or {}
    form, p_fort = cr.get("form", "v2"), cr.get("p_fort", 1.0)       # the parameters spells.py really used
    for i, p in enumerate(model["per_spell"]):
        if p["via"] == "weapon":                  # the weapon side of a hybrid build (damage.hybrid)
            rows.append(_row(p["spell"], p["dps"], "D", "Physical", 0.0, p["casts"] / dur, f"{p['casts']:g} in {dur:g} s between the casts, {p['damage_per_cast']:,.0f} each"))
            continue
        e = table.get("Magic Missile" if p["spell"] == "Arcane Initiate" else p["spell"]) or {}
        part = (e.get("parts") or [{}])[0]
        el = "Force" if p["via"] == "eb" else (part.get("power") or part.get("damage") or "Force")
        if el in ("Untyped", "Physical"):
            el = "Force"
        c = spell_crit_share(_element_value(vals.get("spell_crit"), el) / 100, _element_value(vals.get("spell_crit_damage"), el), form, p_fort)
        crit_top = crit_top or c
        extra = ", ".join(x["name"] for x in p.get("extra") or [])
        note = (f"{p['casts']:g} casts in {dur:g} s, {p['damage_per_cast']:,.0f}/cast, {p['sp_per_cast']:.0f} SP"
                + (f", cooldown {p['cooldown_s']:g} s" if p.get("cooldown_s") else "")
                + (f", metamagics {'+'.join(p['metas'])}" if p.get("metas") else "") + (f", +{extra}" if extra else ""))
        label = "Eldritch Blast" if p["via"] == "eb" else f"Spell: {p['spell']}"
        rows.append(_row(label, p["dps"], "D" if p["via"] == "eb" else "M", el, c, p["casts"] / dur, note))
    rows.append(_row("Actives", ev["terms"]["actives"], "C", "Physical", 0.0, None, CASTER_ACTIVES_NOTE))
    return rows, crit_top


def _caster_sources(sheet: dict, engine: str, sc: dict, ev: dict, warnings: list | None = None) -> tuple:
    """Source rows for a caster engine (spells, ki spells or Eldritch Blast) and the crit share of the main element."""
    vals = damage._vals(sheet)
    spec = damage.ENGINES[engine]
    rot = sc.get("rotation") if isinstance(sc.get("rotation"), dict) else spec["rotation"]
    P = ev["params"]
    total = ev["terms"]["spell"]
    rows, crit = [], 0.0
    det0 = ev.get("details") or {}
    if det0.get("spell_model") and (spec["style"] != "ki" or det0.get("spell_model_used")):   # a ki engine priced by spells/ (build given)
        rows, crit = _spell_module_rows(det0["spell_model"], vals, ev)
        return rows, crit
    if spec["style"] == "eb":
        eb = dict(P["eb"], **(rot.get("eb") or {}))
        sp = lambda e: _element_value(vals.get("spell_power"), e)
        blast = eb["d8"] * 4.5 * (1 + eb["form_pct"] / 100 * sp(eb["element"]) / 100)
        pact = eb["pact_d6"] * 3.5 * (1 + sp(eb["pact_element"]) / 100)
        crit = spell_crit_share(_element_value(vals.get("spell_crit"), eb["element"]) / 100,
                                _element_value(vals.get("spell_crit_damage"), eb["element"]), P["spell_crit_form"])
        den = blast + pact
        rows.append(_row(f"Eldritch Blast ({eb['d8']}d8)", total * blast / den if den else 0, "D", eb["element"], crit,
                         eb["apm"] / 60.0, "dice, form scaling and cadence are defaults"))
        rows.append(_row(f"Pact damage ({eb['pact_d6']}d6)", total * pact / den if den else 0, "D", eb["pact_element"], crit))
    elif spec["style"] == "ki":
        names = rot.get("ki") or damage._DEFAULT_ROTATIONS["ki-caster"]["ki"]
        names = names.get("spells") if isinstance(names, dict) else names
        # the rows come from the allocation that priced the total (ki.term per_spell: the Ki budget goes to the best damage per Ki first), not from
        # one standalone evaluation per spell (engine loop 117); the full rotation keeps its ki params
        tgt = damage._target(sc, vals, P, [])
        per = damage.spell_models._ki().term(vals, rot, tgt, P, [], {}, with_interval=False).get("per_spell") or {}
        dps = {nm: float((per.get(nm) or {}).get("dps", 0.0)) for nm in names}
        den = sum(dps.values())
        for nm in names:
            share = dps[nm] / den if den else 0.0
            rows.append(_row(f"Ki spell: {nm}", total * share, "D", "Force/Fire (ki)", 0.0, None, "ki production is a default"))
    else:
        det = ev.get("details") or {}
        model = det.get("spell_model")
        if model:
            rows, crit = _spell_module_rows(model, vals, ev)
            return rows, crit
        spells = det.get("spells")
        cycle = det.get("cycle_s") or 0.0
        duty = det.get("sp_duty", 1.0)
        if not spells:
            (warnings if warnings is not None else []).append("damage.evaluate gave no structured spell rows: spell rows are unavailable, the spell total is shown as one row")
            spells = [{"spell": "rotation", "element": "Unknown", "count": 1.0, "damage": ev["per_hit"]}]
            cycle = 1.0 / ev["hits_per_s"] if ev["hits_per_s"] else 0.0
        # Row DPS = damage_i x count_i / cycle x SP duty: exactly the term of damage._spell_term (the cycle and the SP duty are
        # common to every spell, so the cycle / cooldown limit does not change the split between spells) [M].
        den = sum(x["damage"] * x["count"] for x in spells)
        for sp_ in spells:
            el = sp_["element"] or "Unknown"
            c = spell_crit_share(_element_value(vals.get("spell_crit"), el) / 100, _element_value(vals.get("spell_crit_damage"), el), P["spell_crit_form"])
            crit = c
            share = sp_["damage"] * sp_["count"] / den if den else 0.0
            rows.append(_row(f"Spell: {sp_['spell']}", total * share, "M", el, c, (sp_["count"] / cycle) if cycle else None,
                             "base damage = MIT pre-81.4 model; metamagics: " + ", ".join(P["metamagics"]) +
                             f"; SP duty {duty:.0%}"))
    rows.append(_row("Actives", ev["terms"]["actives"], "C", "Physical", 0.0, None, CASTER_ACTIVES_NOTE))
    return rows, crit


def _sneak_uptime(ev: dict, sc: dict, sheet: dict) -> float:
    """The sneak uptime the damage model used (scenario, target or derived value), not the PARAM default."""
    P = ev["params"]
    try:
        return float(damage._target(sc, damage._vals(sheet), P, [])["sneak_frac"])
    except (KeyError, TypeError, ValueError):
        return float(P["sneak_frac"])


def english_model_notes(ev: dict, spec: dict, sc: dict, sheet: dict) -> list:
    """English assumption lines built from the evaluation parameters (damage.py's own notes are French; kept raw in JSON)."""
    P, d, vals = ev["params"], ev["details"], damage._vals(sheet)
    out = []
    if spec["kind"] == "caster":
        sm = d.get("spell_model")
        if sm:
            sp = sm["sp"]
            out.append(f"Spell rotation from ddoengine/spells.py over {sm['duration']:g} s (cooldown- and SP-limited greedy schedule, "
                       f"SP {sp['used']:.0f}/{sp['budget']:.0f}{' [SP-limited]' if sp['limited'] else ''}); {len(sm['owned'])} castable spells/SLAs [D rotation, M formula]")
            for x in sm["assumptions"]:
                out.append(f"[{x['level']}] {x['text']}")
        elif spec["style"] == "spell":
            out.append(f"Spells: base damage from the pre-81.4 MIT spell model [M]; metamagics {', '.join(P['metamagics']) or 'none'} "
                       f"(+SP, +SP cost) [D]; cast time {P['cast_s']:g} s [D]; no saving throws, DoT stacks or cooldown reduction")
            out.append(f"Spell crit form '{P['spell_crit_form']}' (V2: E = 1 + c(1 + SCD/100)) [D: not measured in game]")
        elif spec["style"] == "eb":
            eb = P["eb"]
            out.append(f"Eldritch Blast: {eb['d8']}d8 + {eb['pact_d6']}d6 pact, Focused form {eb['form_pct']:.0f} % of Force SP, "
                       f"{eb['apm']:.0f} shots/min [D]")
        else:
            out.append(f"Ki spells: ki production {P['ki']['ki_per_s']:g}/s, SP and melee power combined by '{P['ki']['combine']}' [D]")
    else:
        if spec["kind"] == "melee" and P["cycle_bonus"] != 1.0:
            out.append(f"Attack cycle bonus (+10 %/+20 % on the 3rd/4th attack) averaged to x{P['cycle_bonus']:.3f} on auto/sneak/imbue [D]")
        if spec["style"] in ("twf", "handwraps"):
            oc = vals.get("offhand_chance")
            out.append("Off-hand chance " + (f"{float(oc):.0%} from the sheet" if oc is not None else "100 % assumed (sheet gives none)") + " [D]")
        out.append(f"Doublestrike {d.get('ds_eff', 0):.0f} % effective (U81.4 soft cap above 200 %) [M]")
        out.append(f"Sneak attack active {_sneak_uptime(ev, sc, sheet):.0%} of the time; no crit, PRR and fortification apply [D]")
        out.append("Imbue: " + ("none" if not ev["terms"]["imbue"] else
                                f"{'critical' if P['imbue_crits'] else 'non-critical'} hits, mitigated by {P['imbue_resist'].upper()}, "
                                "multiplied by Doublestrike [D]"))
    t = sc["target"]
    out.append(f"Target: DR {t.get('dr_frac')}, PRR {t.get('prr')}, MRR {t.get('mrr')}, fortification {t.get('fortification')}; "
               "a real Legendary Elite is not measured [D]")
    ex = ev.get("extras") or {}
    if ex.get("procs") is not None:
        pr = ex["procs"]
        out.append(f"Procs: {len(pr['by_proc'])} quantified, {len(pr['unquantified'])} with no damage amount in the data (counted 0), "
                   f"{len(pr['excluded'])} excluded (conditional, spell-only, defensive); chance defaults and scaling are level D")
    if ex.get("actives") is not None:
        v = ex["actives"]["view"]
        out.append(f"Actives: greedy cooldown schedule over {len(v['abilities'])} ability(ies), {v['auto_time_lost_frac']:.0%} of the auto-attack "
                   f"time displaced (animation {ex['actives']['animation_s']:.2f} s per use, level D); Epic Moments without a parsable bonus and "
                   f"{len(ex['actives']['unpriced'])} unpriced row(s) are not counted")
        out.append(f"Targets: {ex['n_targets']} (AoE abilities, Strikethrough and area procs scale with it; default 1 = single target) [D]")
        out.append("Not modelled: hit chance and grazing hits, crit confirmation, movement and downtime, debuffs on the target, "
                   "pets, procs on spell casts. The DPS is a sustained figure, not a recorded parse.")
    else:
        out.append("Actives: " + (CASTER_ACTIVES_NOTE if spec["kind"] == "caster" else ACTIVES_NOT_PRICED) + ".")
        out.append("Not modelled: AoE, hit chance and grazing hits, crit confirmation, movement and downtime. "
                   "The DPS is a sustained single-target auto-attack figure.")
    return out


# --------------------------------------------------------------------------- simulation
def _resolve_scenario(build, scenario_name, duration, overrides, window, engine, targets):
    """Validate the arguments and resolve ``(overrides, engine, engine_pin, scenario)`` (reference-kit engine pin, window, fight length)."""
    if duration <= 0:
        raise SimparseError("duration must be > 0")
    if int(targets) < 1:
        raise SimparseError("targets must be >= 1")
    if window is not None:
        if window <= 0:
            raise SimparseError("window must be > 0")
        overrides = dict(overrides or {}, fight_s=float(window))
    engine_pin = engine is not None or bool((overrides or {}).get("reference_kit"))
    if (overrides or {}).get("reference_kit") and engine is None:
        engine = overrides.get("reference_kit_engine")
        if not engine:
            own = {k: v for k, v in overrides.items() if k not in ("reference_kit", "reference_kit_engine")}
            engine, _ = damage.detect_engine(build, score_mod.compute_sheet(build, scenario_mod.get(scenario_name, **own)))
        overrides = dict(overrides, reference_kit_engine=engine)
    sc = scenario_mod.get(scenario_name, **(overrides or {}))
    if window is None and "fight_s" not in (overrides or {}) and not sc.get("window_s"):
        # Round 7 (WP4): the spell rotation is priced over the requested duration. Pricing it over the scenario's 30 s and scaling the rate
        # to 60 s used each 180 s cooldown (Ruin, Arcane Tempest...) twice as often as the fight allows (audit-dps-spell 1).
        sc = scenario_mod.get(scenario_name, **dict(overrides or {}, fight_s=float(duration)))
    return overrides, engine, engine_pin, sc


def _sim_rows(sheet, engine, sc, ev, spec, duration):
    """Source rows and main crit fraction of the model, plus the model warnings (spell model fallback, window mismatch)."""
    model_warnings: list = []
    if spec["kind"] == "caster":
        rows, crit_main = _caster_sources(sheet, engine, sc, ev, model_warnings)
        fell_back = [a for a in ev["assumptions"] if str(a).startswith("spells.py found no castable")]
        if fell_back and spec["style"] != "ki":
            model_warnings.append("spell_model_failed: " + fell_back[0] + " (the DPS below comes from the legacy single-filler rotation, which can be more than 20x lower)")
        for a_ in ev["assumptions"]:      # engine loop 144: a declared rotation the model could not fully read is a sheet warning too
            a_ = str(a_)
            if "unknown spell names ignored:" in a_ or "the build file's ## Rotation section was not understood" in a_:
                model_warnings.append("[rotation] " + a_)
        if abs(float(sc.get("fight_s") or duration) - duration) > 1e-9:
            model_warnings.append(f"spell window {float(sc['fight_s']):g} s differs from the requested duration {duration:g} s: cooldown-limited burst and SP are priced "
                                  f"over {float(sc['fight_s']):g} s and the rate is scaled to {duration:g} s (use window=duration / --window duration to price the rotation over {duration:g} s)")
    else:
        rows, crit_main = _physical_sources(sheet, engine, sc, ev)
    return rows, crit_main, model_warnings


def _rotation_text(spec, sources, ev, targets, sneak, declared: bool = False) -> str:
    """One-line description of the rotation the DPS comes from (``declared``: the build file's own ## Rotation is in force)."""
    if spec["kind"] == "caster":
        names = [r["name"] + f" [{r['element']}]" for r in sources if not r["name"].startswith("Actives")]
        rot_txt = ("declared rotation (build file), " if declared else "default rotation, ") + "; ".join(names) + " (cast on cooldown, sustained; actives are priced inside the spells/ rotation)"
    else:
        ex_act = (ev.get("extras") or {}).get("actives")
        rot_txt = (f"auto-attack ({spec['style']}) with {len(ex_act['view']['abilities'])} scheduled active(s) on {int(targets)} target(s); "
                   f"sneak uptime {sneak:.0%}" if ex_act else
                   f"continuous auto-attack ({spec['style']}), actives not priced in this run; sneak uptime {sneak:.0%}")
    return rot_txt


def _fort_interval(spec, ev, total_dps):
    """Fortification on / off interval of a caster's headline DPS (None for others)."""
    fort_iv = None
    iv = ev.get("interval")
    f_oo = (iv or {}).get("fort_on_off") if isinstance(iv, dict) else None
    if spec["kind"] == "caster" and isinstance(f_oo, dict) and f_oo.get("off"):
        # spells.py prices the SPELL part of the total with and without the target's fortification on spell crits (weapon crits always pay it); the rest of the
        # total (actives) is a constant, as in damage._spell_interval. Headline = fortification off; the 'on' reading is a [D] sensitivity (no current source).
        rest = total_dps - float(f_oo["off"])
        fort_iv = {"headline": total_dps, "fort_on": rest + float(f_oo["on"]), "ratio": (rest + float(f_oo["on"])) / total_dps if total_dps else 1.0,
                   "evidence": "D", "in_interval": False,
                   "note": "sensitivity only, outside the interval: spell crits ignore the target's fortification in the headline (crit_applies_to_fort False); "
                           "no current source says they pay it (old evidence: they ignore it), weapon crits always pay it. Not a ranking column."}
    return fort_iv



def _damage_interval(ev: dict) -> dict | None:
    """The damage engine's own interval of the headline (``ev['interval']``: rate, fortification, Doubleshot and imbue drivers) reduced to what the
    ranking reads: the combined envelope ``lo`` / ``hi`` (``lo_all`` / ``hi_all`` when the engine gives them, else the one-at-a-time ``lo`` / ``hi``),
    the default, ``upper_unsourced_share`` (the share of the figure that unsourced mechanics may add; None until the damage session writes it) and the
    driver names. None when the engine returns no interval (a role engine)."""
    iv = ev.get("interval")
    if not isinstance(iv, dict):
        return None
    lo = iv.get("lo_all", iv.get("lo"))
    hi = iv.get("hi_all", iv.get("hi"))
    if not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)):
        return None
    return {"lo": float(lo), "hi": float(hi), "default": iv.get("default"), "upper_unsourced_share": iv.get("upper_unsourced_share"),
            "drivers": sorted(str(k) for k in (iv.get("drivers") or ())), "evidence": iv.get("evidence") or "D"}


# --------------------------------------------------------------------------- as played (2026-12-06, owner Q2-Q5)
#: Share of the wall-clock fight a trip / stun / cower window is assumed to land, because the save and the target's immunities are unknown [D, 2026-12-06,
#: no source: the Builder XML has the durations and cooldowns, nothing on the saves or on which monsters are immune].
HELPLESS_LAND = 0.5
HELPLESS_CAP = 0.5                  # [D] 2026-12-06: the what-if never exceeds half of the fight
HELPLESS_DEFAULT_S, HELPLESS_DEFAULT_CD = 6.0, 30.0       # [D] used when the item text gives no duration / cooldown
#: Ratio of the as-played upper bound to the headline above which the interval is flagged wide [D, 2026-12-06]: the flag is computed on UPPER bounds (owner Q2).
WIDE_UPPER_RATIO = 1.10
#: Owned abilities that MAKE a target helpless, by item / feat name [E] ddowiki Helpless page (local wiki copy, Wayback copy 2026-05-14, "Crowd control effects
#: that do or don't make the target helpless"). Trip, knockdown, dazes and the paralysing weapon are NOT helpless there (Improved Trip is, with Legendary Dreadnought
#: Sundering Swings), so a text match on "trip" or "stun" would over-count; the match is on the ability name instead.
HELPLESS_MAKERS = re.compile(
    r"Stunning (?:Blow|Fist|Weaponry|Shield)|Improved Dragon'?s Roar|Greater Roar|Cower Before|Sundering Swings|Throw the Boom|Knight'?s Challenge|Dire Charge|"
    r"Mighty Slam|Soundburst|Salt Ray|Power Word: Stun|Hold (?:Person|Monster|Creature)|Ear Smash|Censure Demons|Idyllic Touch|Greater Color Spray|Earthgrab", re.I)
_STALE_DEAD = re.compile(r"\b(?:dead build|do not attempt|killed (?:with|by) (?:u|update )?\s*\d|nerfed (?:to death|into the ground)|no longer (?:works|viable))", re.I)


def build_stale(build) -> dict:
    """Stale / dropped-input flag of a Build: its ``warnings`` sorted into dropped selections, pre-81.4 ranks, missing items and a declared-dead text.

    Returns ``{"stale", "severity" ('dead' | 'dropped' | 'pre_81_4_ranks' | None), "dropped", "pre_81_4_ranks", "other_warnings", "declared_dead", "reasons"}``.
    ``stale`` is True for any of the first three (the engine priced what the XML still has, not what the author built); a consumer that needs one
    strict gate uses ``severity in ('dead', 'dropped')``. Level D (a text and warning classifier, no game rule)."""
    dropped, ranks, other = [], [], []
    for w in list(getattr(build, "warnings", None) or []):
        w = str(w)
        if "introuvable" in w and w.startswith(("[trees]", "[feats]", "[classes]", "[race]")):
            dropped.append(w)
        elif w.startswith("[rank]"):
            ranks.append(w)
        else:
            other.append(w)
    raw = getattr(build, "raw", None) or {}
    text = " ".join(str(raw.get(k) or "") for k in ("description", "other_notes", "title"))
    dead = _STALE_DEAD.search(re.sub(r"<[^>]+>", " ", text))
    reasons = ([f"the author's text says the build is dead ('{dead.group(0)}')"] if dead else [])
    names = [(m.group(1) or m.group(2) or m.group(3) or "").strip() for w in dropped for m in [re.search(r"'([^']+)' introuvable|introuvable : ([^(]+?)(?: \(|$)|dans le cache : ([^(]+?)(?: \(|$)", w)] if m]
    rnames = [m.group(1).strip() for w in ranks for m in [re.search(r"/ (.+?) : \d", w)] if m]
    reasons += [f"{len(dropped)} selection(s) / item(s) no longer in the game data were dropped ({', '.join(dict.fromkeys(n for n in names if n)) or 'see build_warnings'}); "
                "the engine priced the build without them"] if dropped else []
    reasons += [f"{len(ranks)} item(s) declare more ranks than the current game data allows ({', '.join(dict.fromkeys(rnames))}): a pre-81.4 build, ranks cut to the maximum"] if ranks else []
    sev = "dead" if dead else "dropped" if dropped else "pre_81_4_ranks" if ranks else None
    return {"stale": sev is not None, "severity": sev, "dropped": dropped, "pre_81_4_ranks": ranks, "other_warnings": other,
            "declared_dead": bool(dead), "reasons": reasons}


def helpless_sources(build) -> list:
    """Owned abilities that can leave a target helpless (stun, trip, paralyse, cower) as ``[{"name", "duration_s", "cooldown_s", "share"}]`` [E text, D numbers].

    Matches the names of the build's enhancement / destiny items (and chosen selections) and feats against ``HELPLESS_MAKERS`` (the wiki's list of effects that make
    a target helpless); duration and cooldown come from the item's own text. ``share`` = min(1, duration / cooldown) x ``HELPLESS_LAND`` (level D, no saves modelled)."""
    data = buildmodel._load_data()         # the cache of the build model (no new import between engine modules)
    out, seen = [], set()

    def add(name: str, text: str) -> None:
        if name in seen or not HELPLESS_MAKERS.search(name):
            return
        seen.add(name)
        dm = re.search(r"(?:for|lasts?|duration:?) (\d+(?:\.\d+)?) seconds?", text, re.I)
        cm = re.search(r"cooldown:?\s*(\d+(?:\.\d+)?) seconds?", text, re.I)
        dur, cd = float(dm.group(1)) if dm else HELPLESS_DEFAULT_S, float(cm.group(1)) if cm else HELPLESS_DEFAULT_CD
        out.append({"name": name, "duration_s": dur, "cooldown_s": cd, "share": round(min(1.0, dur / max(cd, 1.0)) * HELPLESS_LAND, 4)})

    for it in list(build.enhancements or []) + list(getattr(build, "destinies", None) or []):
        tree = data.trees.get(it.get("tree")) or {}
        node = next((i for i in tree.get("items") or () if i.get("name") == it.get("item")), None)
        if node is None:
            continue
        add(it["item"], node.get("description") or "")
        for sel in node.get("selections") or ():
            if sel.get("name") == it.get("selection"):
                add(f"{it['item']} ({sel['name']})", sel.get("description") or "")
    for f in build.feats or []:
        add(f["name"], (data.feats.get(f["name"]) or {}).get("description") or "")
    return out


def helpless_whatif_frac(sources: list) -> float:
    """What-if helpless share from the owned sources: the sum of their shares, capped at ``HELPLESS_CAP`` [D]."""
    return round(min(HELPLESS_CAP, sum(x["share"] for x in sources)), 4)


def _sc_for(scenario_name: str, overrides, prev: dict) -> dict:
    """Scenario rebuilt from changed ``overrides``, keeping the fight length ``_resolve_scenario`` chose."""
    return scenario_mod.get(scenario_name, **dict(overrides or {}, fight_s=prev["fight_s"]))


def _resolve_role_stance(build, scenario_name, overrides, sc, sheet, engine):
    """``defensive_stance: "auto"`` -> True when the build owns a Defensive Combat Stance and its engine is the tank (Sacred / Stalwart Defense: +10 PRR/MRR,
    +150 % threat, E; the role is D). Returns ``(overrides, sc, sheet, note)``; ``note`` is None when nothing was resolved."""
    if sc.get("defensive_stance") != "auto" or "defensive_stance_unresolved" not in ((sheet.get("values") or {}).get("assumed") or []):
        return overrides, sc, sheet, None
    eng = engine or damage.detect_engine(build, sheet)[0]
    if eng != "tank":
        return overrides, sc, sheet, {"applied": False, "engine": eng, "why": "owns a Defensive Combat Stance but its engine is not the tank"}
    overrides = dict(overrides or {}, defensive_stance=True)
    sc = _sc_for(scenario_name, overrides, sc)
    sheet = score_mod.compute_sheet(build, sc)
    on = [a for a in (sheet.get("values") or {}).get("assumed") or [] if str(a).startswith("defensive_stance=")]
    return overrides, sc, sheet, {"applied": bool(on), "engine": eng, "stance": on[0].split("=", 1)[1] if on else None,
                                  "battle_guard_stacks": sc.get("battle_guard_stacks"), "level": "E stance numbers, D role and Battle Guard stacks"}


def _prefer_weapon_set(build, scenario_name, overrides, sc, sheet, engine):
    """A weapon engine whose default gear set has no main-hand weapon takes the other set that holds one (most resolved lines first).

    gear.auto_gear_set keeps the FIRST set unless it is clearly incomplete (half the lines or 70 % of the slots): a short 'While leveling' set that lists
    two rings but no weapon is kept over a one-line set that holds the weapon, so a build whose real weapon sits in 'Mandatory endgame' was priced weaponless (b81e0677, audit
    gear-set-picks-wrong-set). Applied only when the scenario names no ``gear_set`` and asks for no reference kit. Returns ``(overrides, sc, sheet, pick)``."""
    cov = ((sheet.get("coverage") or {}).get("gear")) or {}
    names = list(cov.get("gear_sets") or [])
    if len(names) < 2 or sc.get("gear_set") is not None or sc.get("reference_kit") or (sheet.get("values") or {}).get("weapon_main"):
        return overrides, sc, sheet, None
    eng = engine or damage.detect_engine(build, sheet)[0]
    if (damage.ENGINES.get(eng) or {}).get("kind") not in ("melee", "ranged"):
        return overrides, sc, sheet, None
    first = (cov.get("gear_set") or names[0])
    best = None
    for n in names:
        if n == first:
            continue
        o2 = dict(overrides or {}, gear_set=n)
        sh2 = score_mod.compute_sheet(build, _sc_for(scenario_name, o2, sc))
        if (sh2.get("values") or {}).get("weapon_main"):
            lines = (((sh2.get("coverage") or {}).get("gear")) or {}).get("lines") or 0
            key = (lines, bool(re.search(r"end ?game|final|\bbis\b|best", str(n), re.I)), names.index(n))     # ties: an 'endgame' set, then the later one [D]
            if best is None or key > best[0]:
                best = (key, n, o2, sh2)
    if best is None:
        return overrides, sc, sheet, {"switched": False, "first": first, "sets": names, "why": "no set of this build holds a main-hand weapon"}
    _, n, o2, sh2 = best
    return o2, _sc_for(scenario_name, o2, sc), sh2, {"switched": True, "first": first, "chosen": n, "sets": names, "level": "D",
                                                      "why": f"default set {first!r} has no main-hand weapon, set {n!r} does"}


def gear_source_of(inputs: dict, sheet: dict, gear_pick) -> str:
    """'kit' (hypothetical reference kit), 'auto' (own gear but the set was chosen by gear.auto_gear_set or by the weapon rule) or 'own'."""
    if (inputs or {}).get("gear_source") == "kit":
        return "kit"
    auto = ((((sheet.get("coverage") or {}).get("gear")) or {}).get("gear_set_auto") or {}).get("switched")
    return "auto" if auto or (gear_pick or {}).get("switched") else "own"


def _child(build, scenario_name, duration, overrides, targets, engine, ref, model_params, window):
    """One secondary simulate (no further columns) on the pinned engine; never raises on a spell-window mismatch the parent already reports."""
    return simulate(build, scenario_name, duration, overrides=overrides, ref=ref, targets=targets, model_params=model_params, window=window,
                    engine=engine, columns=False)


def _as_played_columns(build, rep, scenario_name, duration, overrides, targets, ref, model_params, window, clean_room: bool = True) -> dict:
    """The as-played block: headline P_played, the clean-room P_dummy column, the 0-stack Archer's Focus low end, the helpless what-if and the
    interval with its flag. The flag is computed on the UPPER bound (owner Q2): ``wide`` when the upper bound exceeds the headline by ``WIDE_UPPER_RATIO``."""
    head, eng = rep["dps"], rep["engine"]
    cols = {"headline": {"scenario": scenario_name, "dps": head, "label": "as played (owned toggles, boosts, role stance, Archer's Focus)"}}
    base_ov = {k: v for k, v in (overrides or {}).items()}
    if clean_room:
        # engine loop 144: the clean room switches nothing on, so the stances the build file declares are left off too (auto_stances re-adds build.stances)
        clean_build = dataclasses.replace(build, stances=[]) if getattr(build, "stances", None) else build
        clean = _child(clean_build, "P_dummy", duration, {k: v for k, v in base_ov.items() if k not in scenario_mod.AS_PLAYED_KEYS}, targets, eng, ref, model_params,
                       window)
        cols["clean_room"] = {"scenario": "P_dummy", "dps": clean["dps"], "ratio_headline_to_clean": (head / clean["dps"]) if clean["dps"] else None,
                              "label": "clean room: nothing switched on (secondary column)"}
    low, notes = head, []
    af = [a for a in rep.get("assumed_flags", []) if str(a).startswith("archers_focus_stacks=")]
    if af:
        n = int(af[0].split("=")[1])
        zero = _child(build, scenario_name, duration, dict(base_ov, archers_focus_stacks=0), targets, eng, ref, model_params, window)
        cols["archers_focus"] = {"stacks": n, "improved": n == 25, "dps_at_0_stacks": zero["dps"], "dps_at_stacks": head,
                                 "gain": (head / zero["dps"] - 1.0) if zero["dps"] else None, "level": "E +5 Ranged Power per stack and cap (Feats.xml), D uptime"}
        low = min(low, zero["dps"])
        notes.append("low end = Archer's Focus at 0 stacks (a build that never stands still)")
    src = helpless_sources(build)
    high = head
    if src:
        frac = helpless_whatif_frac(src)
        hv = _child(build, scenario_name, duration, dict(base_ov, target={"helpless_frac": frac}), targets, eng, ref, model_params, window)
        cols["helpless_whatif"] = {"frac": frac, "dps": hv["dps"], "gain": (hv["dps"] / head - 1.0) if head else None, "sources": src, "level": "D",
                                   "note": "what-if only, never the headline: shares assume a landing chance of %.0f %% (saves and immunities unknown)" % (HELPLESS_LAND * 100)}
        high = max(high, hv["dps"])
        notes.append(f"high end = helpless what-if at {frac:.0%} of the fight")
    di = rep.get("damage_interval")
    if di and head:
        if di["lo"] < low:
            low = di["lo"]
            notes.append("low end = the damage model's lower reading (rate, fortification, Doubleshot drivers: %s)" % ", ".join(di["drivers"] or ["-"]))
        if di["hi"] > high:
            high = di["hi"]
            notes.append("high end = the damage model's upper reading (%s)" % ", ".join(di["drivers"] or ["-"]))
    rs = rep.get("rate_source") or {}
    ratio = (high / head) if head else 1.0
    cols["interval"] = {"low": low, "headline": head, "high": high, "flag": "wide" if ratio > WIDE_UPPER_RATIO else "narrow",
                        "rank_point_unsafe": bool(rs.get("rank_point_unsafe")), "upper_unsourced_share": (di or {}).get("upper_unsourced_share"),
                        "upper_ratio": ratio, "basis": "; ".join(notes) or "no unsourced mechanic moves the figure",
                        "level": "D", "flag_rule": f"wide when high / headline > {WIDE_UPPER_RATIO:g} (computed on the upper bound)"}
    return cols


def simulate(build, scenario_name: str = "P_reaper", duration: float = DEFAULT_DURATION, *, overrides: dict | None = None,
             ref: str | None = None, targets: int = 1, model_params: dict | None = None, window: float | None = None,
             timeline: bool = False, timeline_runs: int = 200, seed: int = 0, target_hp: float | None = None,
             engine: str | None = None, columns: bool | None = None, dps_basis: str | None = None, clean_room: bool = True) -> dict:
    """Simulated parse of a Build under a normed scenario: sources, crit, elements, assumptions, confidence, score.

    ``engine`` pins the damage engine (default: ``damage.detect_engine`` on the sheet). A reference kit changes the sheet, so the engine of a kit run
    is pinned to the engine of the build's OWN gear (EG-3: re-detecting on the kitted sheet turned a Sacred Fist healer into a melee-snb build); when
    ``overrides`` asks for ``reference_kit`` and no engine is given, the build is first read with its own gear and that engine is used for the kit too.

    The DPS includes the procs (ddoengine.procs) and the actives rotation (ddoengine.actives) of the build; ``targets`` > 1
    prices the area abilities, Strikethrough and area procs on that many enemies (default 1: sustained single target).
    ``model_params`` overrides damage.PARAMS (e.g. {"include_actives": False} for the sheet-only model of score.py).
    ``window`` (seconds, casters): length over which the spell rotation (cooldowns, SP) is priced; default None = the requested ``duration``
    (Round 7: the 30 s -> 60 s rate scaling is gone; a scenario that declares its own ``window_s``, P_dummy / P_burst / P_sustained, keeps it). An explicit window keeps the old behaviour (rate over the window, ``total_damage`` is DPS x
    ``duration`` and the report says so). ``timeline=True`` adds ``report["timeline"]``: ``timeline.run_many`` summary (DPS of the first 15 / 30 / 60 s,
    spread over ``timeline_runs`` seeded runs, time to kill ``target_hp`` or the scenario target's HP) next to the closed form.

    ``dps_basis`` 'build' adds ``score.dps_as_played`` (build-aware DPS_rel, shown first in the header; default: P_played with its columns and the CLI) and 'sheet' keeps the
    sheet-only DPS_rel alone (default elsewhere: the build-aware ratio costs a second evaluation).
    As played (2026-12-06): ``P_played`` is the headline column; ``columns`` (default True for P_played, False otherwise) adds ``report["as_played"]``:
    the clean-room P_dummy figure as a secondary column, the 0-stack Archer's Focus low end, the helpless what-if (never the headline) and the interval
    with its flag computed on the upper bound. The report also carries ``stale`` (``build_stale``: dropped selections, pre-81.4 ranks, a text that
    calls the build dead), ``gear_source`` ('own' | 'kit' | 'auto') and ``gear_set`` (the weapon rule of ``_prefer_weapon_set``).
    ``clean_room=False`` leaves the clean-room P_dummy column out of ``as_played`` (one child run less; service.report does not show it).
    """
    with damage.stance_memo(), damage.rotation_memo():     # one stance trial and one spell rotation per distinct input across the run
        return _simulate(build, scenario_name, duration, overrides, ref, targets, model_params, window, timeline, timeline_runs, seed, target_hp,
                         engine, columns, dps_basis, clean_room)


def _simulate(build, scenario_name, duration, overrides, ref, targets, model_params, window, timeline, timeline_runs, seed, target_hp, engine, columns,
              dps_basis, clean_room) -> dict:
    """Body of :func:`simulate` (inside its rotation memo scope)."""
    overrides, engine, engine_pin, sc = _resolve_scenario(build, scenario_name, duration, overrides, window, engine, targets)
    sheet = score_mod.compute_sheet(build, sc)
    overrides, sc, sheet, role_note = _resolve_role_stance(build, scenario_name, overrides, sc, sheet, engine)
    overrides, sc, sheet, gear_pick = _prefer_weapon_set(build, scenario_name, overrides, sc, sheet, engine)
    if dps_basis is None:       # the build-aware DPS_rel (about 3 s) is the headline's: P_played with its columns, or on request (the CLI)
        dps_basis = "build" if scenario_name == "P_played" and columns is not False else "sheet"
    sres = score_mod.score_scenario(build, scenario_name, sheet=sheet, engine=engine, overrides=overrides, dps_basis=dps_basis)
    engine = sres["engine"]
    spec = damage.ENGINES[engine]
    targets = max(int(targets), int(sc.get("n_targets") or 1))      # engine loop 92: the scenario key n_targets is the same axis as --targets (the larger wins)
    ev = damage.evaluate(sheet, engine, sc, params=dict(model_params or {}, n_targets=int(targets)), build=build)
    rows, crit_main, model_warnings = _sim_rows(sheet, engine, sc, ev, spec, duration)
    total_dps = ev["dps_total"]
    drift = abs(sum(r["dps"] for r in rows) - total_dps)
    sources = []
    for r in rows:
        sources.append(dict(r, damage=r["dps"] * duration, share=(r["dps"] / total_dps if total_dps else 0.0),
                            hits=(r["hits_per_s"] * duration if r["hits_per_s"] else None)))
    elements: dict = {}
    crit_damage = 0.0
    for r in sources:
        elements[r["element"]] = elements.get(r["element"], 0.0) + r["damage"]
        crit_damage += r["damage"] * r["crit_frac"]
    total_damage = total_dps * duration
    el_rows = [{"element": e, "damage": d, "share": d / total_damage if total_damage else 0.0}
               for e, d in sorted(elements.items(), key=lambda kv: -kv[1]) if d > 0]
    tgt = sc["target"]
    mult = damage.reaper_mult(sc["skull"], sc["content"])
    rot_txt = _rotation_text(spec, sources, ev, targets, _sneak_uptime(ev, sc, sheet), declared=any("documented rotation 'build-file'" in str(a_) for a_ in ev["assumptions"]))
    assumptions = {
        "scenario": {"name": sc["name"], "stances": sorted(set(sc["stances"]) | set(getattr(build, "stances", None) or ())), "buffs": list(sc["buffs"]), "level": sc.get("level"),
                     "boat_buffs": sc.get("boat"), "notes": sc.get("notes")},
        "rotation": rot_txt,
        "target": dict(tgt),
        "skulls": {"skull": sc["skull"], "content": sc["content"], "damage_dealt_multiplier": mult,
                   "source": "ddoengine.reaper (wiki Reaper_difficulty table, level M)"},
        "model": english_model_notes(ev, spec, sc, sheet),
        "model_raw": ev["assumptions"],
        "sheet_warnings": list(sheet.get("warnings") or []) + [w for w in sres.get("warnings", []) if w not in (sheet.get("warnings") or [])]
                          + model_warnings,
        "unmodelled": list(ev["unmodelled"]),
        "procs_unquantified": [dict(x) for x in (((ev.get("extras") or {}).get("procs") or {}).get("unquantified") or [])],
        "actives_unpriced": [dict(x) for x in (((ev.get("extras") or {}).get("actives") or {}).get("unpriced") or [])],
    }
    fort_iv = _fort_interval(spec, ev, total_dps)
    tl_rep = None
    if timeline:
        from . import timeline as timeline_mod
        tl_rep = timeline_mod.run_many(sheet, engine, sc, n=int(timeline_runs), seed=int(seed), duration=float(duration), target_hp=target_hp, build=build,
                                       params={"n_targets": int(targets)}).to_dict()
    stale = build_stale(build)
    conf = dict(sres["confidence"])
    if stale["stale"]:
        conf["reasons"] = list(conf.get("reasons") or []) + [f"stale build ({stale['severity']}): " + r for r in stale["reasons"]]
        conf["stale"] = True
    gear_source = gear_source_of(sres["confidence"].get("input_quality") or {}, sheet, gear_pick)
    report = {
        "timeline": tl_rep,
        "banner": BANNER, "build": {"id": build_id(build, ref), "name": build.name, "race": build.race,
                                    "classes": dict(build.class_levels), "level": build.level, "url": build.url,
                                    "game_update": build.game_update},
        "scenario": scenario_name, "overrides": overrides or {}, "duration_s": duration, "window_s": sc.get("fight_s"), "spell_model_failed": any(str(w).startswith("spell_model_failed") for w in model_warnings), "engine": engine, "targets": int(targets),
        "model_version": ev.get("model_version"),
        "total_damage": total_damage, "dps": total_dps, "hits_per_s": ev["hits_per_s"], "avg_hit": ev["per_hit"],
        "sources": sources, "sources_drift": drift,
        "crit": {"share_of_total": crit_damage / total_damage if total_damage else 0.0,
                 "crit_fraction_main": crit_main, "level": "D" if spec["kind"] == "caster" else "M",
                 "note": "damage that comes from critical hits / casts; sneak, imbue and procs do not crit in the model"},
        "elements": el_rows, "assumptions": assumptions,
        "confidence": conf, "inputs": sres["confidence"]["input_quality"],
        "actives_weapon_invented": bool(sres["confidence"]["input_quality"].get("weapon_missing")), "fort_interval": fort_iv,
        "engine_pinned": engine_pin, "rate_source": ev.get("rate_source"), "damage_interval": _damage_interval(ev), "score": sres, "dps_levels": ev["levels"],
        "engine_version": score_mod.engine_version(),
        "stale": stale, "gear_source": gear_source, "gear_set": gear_pick, "role_stance": role_note,
        "assumed_flags": list((sheet.get("values") or {}).get("assumed") or []), "as_played": None,
    }
    assumptions["build_warnings"] = list(getattr(build, "warnings", None) or [])
    if columns is None:
        columns = scenario_name == "P_played"
    if columns and scenario_name == "P_played":
        report["as_played"] = _as_played_columns(build, report, scenario_name, duration, overrides, targets, ref, model_params, window, clean_room)
    return report


# --------------------------------------------------------------------------- rendering
def _n(x: float) -> str:
    return f"{x:,.0f}"


def render(rep: dict) -> str:
    """Plain-text, in-game-parser style rendering of a ``simulate`` report (English)."""
    b, s = rep["build"], rep["score"]
    d, k, v = s["dps_rel"], s["skull_held"]["headline"], s["verdict"]
    a = rep["assumptions"]
    L = []
    L.append("=" * 78)
    L += [" " + x for x in textwrap.wrap(rep["banner"], 76)]
    L.append("=" * 78)
    L.append(f" Build    : {b['name']}  [{b['id'][:8]}]")
    L.append(f"            {b['race']}, level {b['level']}, classes {b['classes']}, engine {rep['engine']}")
    L.append(f" Scenario : {rep['scenario']}   duration {rep['duration_s']:g} s   targets {rep.get('targets', 1)}   "
             f"Reaper R{a['skulls']['skull']} (damage dealt x{a['skulls']['damage_dealt_multiplier']:.3f}, {a['skulls']['content']})")
    if rep.get("window_s") and damage.ENGINES[rep["engine"]]["kind"] == "caster":
        L.append(f"            model window {rep['window_s']:g} s (spell cooldowns and SP are priced over it"
                 + (f"; the rate is scaled to the {rep['duration_s']:g} s duration" if rep["window_s"] != rep["duration_s"] else "") + ")")
    mode = (rep.get("overrides") or {}).get("reference_kit")
    if mode:
        L.append(f" Gear     : REFERENCE KIT requested ({'always' if mode == 'force' else 'only if the build gear is inadequate'}): "
                 "hypothetical gear, level D, not the build's own")
    L.append("-" * 78)
    L.append(f" Total damage : {_n(rep['total_damage']):>14}      DPS : {_n(rep['dps']):>10}   (model units)")
    L.append(f" Hits/s       : {rep['hits_per_s']:>14.2f}      Avg hit : {_n(rep['avg_hit'])}")
    dr = d["mid"]
    apd = s.get("dps_as_played") or {}
    if apd.get("mid") is not None and apd.get("basis") == "build":
        L.append(f" DPS_rel      : {apd['mid']:>14.2f}      range {apd['lo']:.2f} - {apd['hi']:.2f}  [level {apd.get('level', 'D')}] AS PLAYED (build-aware: procs, actives, "
                 "owned imbues, auto toggles)")
        ex = apd.get("excluded_share")
        so = apd.get("sheet_only") or {}
        L.append(f"   sheet-only DPS_rel (labelled fallback, the scale of the verdict and the index): "
                 + (f"{dr:.2f} (range {d['lo']:.2f} - {d['hi']:.2f})" if dr is not None else "n/a")
                 + ("" if ex is None else f"; {ex:.0%} of the as-played DPS is outside it")
                 + ("" if not so.get("dps_rel") else f" [relative() sheet-only {so['dps_rel']:.2f}]"))
    else:
        why = apd.get("basis") or "build-aware figure not computed"
        L.append((f" DPS_rel      : {dr:>14.2f}      range {d['lo']:.2f} - {d['hi']:.2f}  [level {d['level']}] vs the engine reference" if dr is not None
                  else " DPS_rel      : n/a") + f"  SHEET-ONLY FALLBACK ({why})")
    L.append("              (the DPS above also has procs and actives; the index and the verdict use the sheet-only model: auto, sneak, imbue)")
    inp_ = rep.get("inputs") or {}
    if inp_.get("weapon_missing"):
        wt = ((damage.default_params().get("missing_weapon_types") or {}).get(rep["engine"])) or "default weapon type"
        L.append(f" WEAPON INVENTED: the build names no weapon; the model prices a {wt} (damage.PARAMS missing_weapon_types, level D): the weapon term and "
                 "every figure above are the engine's guess, not the build's")
        L.append(" actives priced against the INVENTED weapon (no weapon in build): weapon-based actives are the engine's guess, not the build's")
    L.append(f" DPS index    : {s['dps_idx']['mid']:>14.1f}      range {s['dps_idx']['lo']:.1f} - {s['dps_idx']['hi']:.1f}  [level C]")
    L.append(f" Crit share   : {rep['crit']['share_of_total']:>13.1%}       of the total damage [level {rep['crit']['level']}]")
    L.append("-" * 78)
    L.append(f" {'Source':<40}{'Damage':>11}{'DPS':>9}{'%':>7}{'Crit%':>6}{'Hits':>7}  Lv")
    for r in rep["sources"]:
        hits = _n(r["hits"]) if r["hits"] else "-"
        L.append(f" {r['name'][:39]:<40}{_n(r['damage']):>11}{_n(r['dps']):>9}{r['share']:>7.1%}{r['crit_frac']:>6.0%}{hits:>7}  {r['level']}")
        if r["note"]:
            L.append(f"   - {r['note']}")
    L.append("-" * 78)
    L.append(" By element")
    for r in rep["elements"]:
        L.append(f"   {r['element'][:40]:<42}{_n(r['damage']):>12}{r['share']:>8.1%}")
    L.append("-" * 78)
    L.append(" Defence and verdict")
    L.append(f"   EHP at R{s['ehp']['skull']}: {_n(s['ehp']['mix'])} (phys {_n(s['ehp']['phys'])}, magic {_n(s['ehp']['mag'])})  [level C]")
    L.append(f"   Skull held (solo, current): R{k[0]} / R{k[1]} / R{k[2]} (low / mid / high)  [level C]")
    L.append(f"   Verdict: {v['verdict'].upper()}  [level {v.get('level', 'D')}]")
    for r in v.get("level_reasons", []):
        L.append(f"     - level D because: {r}")
    for r in v["reasons"]:
        L.append(f"     * {r}")
    L.append("-" * 78)
    L.append(" Assumptions")
    L.append(f"   Rotation : {a['rotation']}")
    sc = a["scenario"]
    L.append(f"   Buffs    : stances {sc['stances'] or 'default'}, party/self buffs {sc['buffs'] or 'none'}, boat buffs {sc['boat_buffs']}, level {sc['level']}")
    t = a["target"]
    L.append(f"   Target   : DR {t.get('dr_frac')}, PRR {t.get('prr')}, MRR {t.get('mrr')}, fortification {t.get('fortification')}, "
             f"vulnerability {t.get('vuln')}, helpless {t.get('helpless_frac')}")
    L.append(f"   Skulls   : R{a['skulls']['skull']} ({a['skulls']['source']})")
    for m in a["model"]:
        L.append(f"   - {m}")
    ap_ = rep.get("as_played")
    if ap_:
        L.append("-" * 78)
        cr = ap_.get("clean_room")
        L.append(f" As played   : headline {rep['scenario']} {_n(ap_['headline']['dps'])} DPS"
                 + (f"; clean room (P_dummy, secondary) {_n(cr['dps'])} (x{cr['ratio_headline_to_clean'] or 0:.2f})" if cr else ""))
        if ap_.get("archers_focus"):
            af = ap_["archers_focus"]
            L.append(f"   Archer's Focus {af['stacks']} stacks: {_n(af['dps_at_stacks'])} vs {_n(af['dps_at_0_stacks'])} at 0 stacks (+{(af['gain'] or 0):.0%}) [{af['level']}]")
        if ap_.get("helpless_whatif"):
            hw = ap_["helpless_whatif"]
            L.append(f"   Helpless what-if {hw['frac']:.0%}: {_n(hw['dps'])} (+{(hw['gain'] or 0):.0%}) from {', '.join(x['name'] for x in hw['sources'][:3])} [D]")
        iv = ap_["interval"]
        L.append(f"   Interval    : {_n(iv['low'])} - {_n(iv['high'])} DPS, flag {iv['flag'].upper()} ({iv['basis']})")
    if rep.get("role_stance"):
        L.append(f"   Role stance : {rep['role_stance']}")
    if rep.get("gear_set"):
        L.append(f"   Gear set    : {rep['gear_set'].get('why')}")
    st = rep.get("stale") or {}
    if st.get("stale"):
        L.append(f"   STALE BUILD ({st['severity']}): " + " | ".join(st["reasons"]))
    L.append(f"   Gear source : {rep.get('gear_source')}")
    if a["sheet_warnings"]:
        L.append(f"   Sheet warnings: {len(a['sheet_warnings'])} (first: {a['sheet_warnings'][0][:100]})")
    if rep.get("timeline"):
        from . import timeline as timeline_mod
        L.append("-" * 78)
        L += [" " + x for x in timeline_mod.render(rep["timeline"]).splitlines()]
    L.append("-" * 78)
    c = rep["confidence"]
    L.append(f" Confidence : {c['level'].upper()}")
    iq, mc = c.get("input_quality"), c.get("model_calibration")
    if iq and mc:
        L.append(f"   input quality: {iq['level']} (gear {iq['gear_source']}, {iq['gear_lines']} line(s)); model calibration: {mc['level']}")
    fi = rep.get("fort_interval")
    if fi:
        L.append(f"   target fortification on spell crits: {_n(fi['fort_on'])} instead of {_n(fi['headline'])} (x{fi['ratio']:.2f}, sensitivity only, level D, outside the interval)")
    for r in c["reasons"]:
        L.append(f"   * {r}")
    L.append("=" * 78)
    return "\n".join(L)


# --------------------------------------------------------------------------- burst versus sustained
BURST_S = 30.0
SUSTAINED_S = 180.0


def burst_sustained(build, scenario_name: str = "P_boss", *, burst_s: float = BURST_S, sustained_s: float = SUSTAINED_S, targets: int = 1,
                    overrides: dict | None = None, ref: str | None = None) -> dict:
    """Two simulated parses of the same build: ``burst`` (the first ``burst_s`` seconds, every cooldown ready at t = 0, actives policy 'burst')
    and ``sustained`` (``sustained_s`` seconds in steady state, cooldowns longer than the window amortised). Each is a full ``simulate`` report
    priced over its own window, so a 180 s cooldown is used once in the burst and ``sustained_s / 180`` times in the sustained run. Round 7 (WP4)."""
    out: dict = {"scenario": scenario_name, "burst_s": float(burst_s), "sustained_s": float(sustained_s)}
    for key, dur, policy in (("burst", burst_s, "burst"), ("sustained", sustained_s, "sustained_single_target")):
        ov = dict(overrides or {}, actives_policy=policy, window_s=float(dur), fight_s=float(dur))
        out[key] = simulate(build, scenario_name, float(dur), overrides=ov, ref=ref, targets=targets)
    b, s = out["burst"], out["sustained"]
    out["burst_over_sustained"] = (b["dps"] / s["dps"]) if s["dps"] else None
    return out


def render_windows(res: dict) -> str:
    """Side-by-side text for ``burst_sustained``."""
    b, s = res["burst"], res["sustained"]
    L = [f"BURST vs SUSTAINED  scenario {res['scenario']}  engine {b['engine']}  build {b['build']['name']} [{b['build']['id'][:8]}]",
         f"  {'':<36}{'burst ' + format(res['burst_s'], 'g') + ' s':>16}{'sustained ' + format(res['sustained_s'], 'g') + ' s':>18}",
         f"  {'DPS':<36}{_n(b['dps']):>16}{_n(s['dps']):>18}",
         f"  {'total damage':<36}{_n(b['total_damage']):>16}{_n(s['total_damage']):>18}"]
    names = []
    for r in b["sources"] + s["sources"]:
        if r["name"] not in names:
            names.append(r["name"])
    bi = {r["name"]: r for r in b["sources"]}
    si = {r["name"]: r for r in s["sources"]}
    for nm in names[:14]:
        L.append(f"    {nm[:34]:<34}{_n(bi[nm]['dps']) if nm in bi else '-':>16}{_n(si[nm]['dps']) if nm in si else '-':>18}")
    if res.get("burst_over_sustained"):
        L.append(f"  burst / sustained DPS = {res['burst_over_sustained']:.2f}")
    L.append("  (burst: actives policy 'burst', everything ready at t=0; sustained: steady state, long cooldowns amortised; "
             "the window is the duration, no rate scaling)")
    return "\n".join(L)


# --------------------------------------------------------------------------- cache and --all
def extras_files() -> list:
    """Files hashed by ``extras_version``: the procs, actives and spell modules and their data tables (none is in score.ENGINE_FILES).
    data/spells/*.json includes rules.json (cooldowns, costs), rotations.json and groundtruth.json."""
    return ([_sources.module_path("procs"), _sources.module_path("actives"), _sources.module_path("spells")] + sorted((ROOT / "data" / "actives").glob("*.json"))
            + sorted((ROOT / "data" / "spells").glob("*.json")))


def extras_version() -> str:
    """Hash of the modules and data tables that feed the procs, actives and spell terms (they are not in score.ENGINE_FILES)."""
    h = hashlib.sha256()
    for f in extras_files():
        try:
            h.update(f.name.encode())
            h.update(_sources.source_bytes(f))
        except OSError:
            h.update(b"missing:" + f.name.encode())
    return h.hexdigest()[:16]


#: Shape of the cached report (bump when ``simulate`` adds or renames a key that ``run_all`` rows or the rankings read): simparse.py is in
#: ``score.ENGINE_FILES`` but a stale cache must never survive a change of the row fields. v2: input_quality, fort_interval, pinned engine. v4: damage_interval, row fields rank_point_unsafe / upper_unsourced_share (headline ranking).
REPORT_VERSION = "4"


def cache_key(build, scenario_name: str, duration: float, overrides: dict | None = None, targets: int = 1, engine: str | None = None) -> str:
    """Input hash: build content + engine version (damage.py included, with its MODEL_VERSION) + procs/actives version + scenario
    (+ overrides, duration, targets, pinned engine)."""
    h = hashlib.sha256()
    for part in (build_hash(build), score_mod.engine_version(), damage.MODEL_VERSION, extras_version(), scenario_name, f"{duration:g}",
                 json.dumps(overrides or {}, sort_keys=True, default=str), f"targets={int(targets)}", f"report={REPORT_VERSION}",
                 f"engine={engine or ''}"):
        h.update(part.encode())
        h.update(b"\0")
    return h.hexdigest()


def variant_tag(overrides: dict | None, engine: str | None) -> str:
    """Short hash naming the cache folder of a run with overrides or a pinned engine (empty for the plain run, whose folder name is unchanged)."""
    if not overrides and not engine:
        return ""
    return hashlib.sha1((json.dumps(overrides or {}, sort_keys=True, default=str) + "|" + (engine or "")).encode()).hexdigest()[:6]


def cache_path(scenario_name: str, bid: str, targets: int = 1, variant: str = "") -> Path:
    """data/cache/simparse/<scenario>/<build_id>.json (``<scenario>-t<N>`` for N > 1 targets, ``-<variant>`` for overrides or a pinned engine:
    a run with other overrides must not overwrite the plain run of the same build)."""
    d = scenario_name if int(targets) == 1 else f"{scenario_name}-t{int(targets)}"
    return CACHE_DIR / (f"{d}-{variant}" if variant else d) / f"{bid}.json"


def _read_cache(path: Path, key: str):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if data.get("input_hash") == key else None


def run_one_cached(ref: str, scenario_name: str, duration: float, *, force: bool = False, overrides: dict | None = None,
                   targets: int = 1, engine: str | None = None) -> tuple:
    """(report, was_cache_hit) for one build, reading/writing data/cache/simparse/<scenario>/<id>.json (``engine`` pins the damage engine)."""
    build = load_build(ref)
    bid = build_id(build, ref)
    key = cache_key(build, scenario_name, duration, overrides, targets, engine)
    path = cache_path(scenario_name, bid, targets, variant_tag(overrides, engine))
    if not force:
        hit = _read_cache(path, key)
        if hit is not None:
            return hit["report"], True
    rep = simulate(build, scenario_name, duration, overrides=overrides, ref=ref, targets=targets, engine=engine)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"input_hash": key, "engine_version": score_mod.engine_version(), "scenario": scenario_name,
                       "build_id": bid, "report": rep}, default=str, ensure_ascii=False)
    path.write_text(text, encoding="utf-8")
    return json.loads(text)["report"], False       # the report as a warm call reads it back (tuples as lists): cold and warm agree (engine loop 46)


def row_of(rep: dict) -> dict:
    """The ranking row of a simulated parse: figures, verdict, confidence and the input-quality fields the rankings print (gear lines and source,
    missing weapon, structure) plus the fortification interval of a spell engine."""
    s = rep["score"]
    c = rep["confidence"]
    iq = c.get("input_quality") or {}
    fi = rep.get("fort_interval") or {}
    rs = rep.get("rate_source") or {}
    hi_f = (float(rs["apm_hi"]) / float(rs["apm"])) if rs.get("apm") and rs.get("apm_hi") and float(rs["apm_hi"]) > float(rs["apm"]) * 1.0001 else None
    return {"rate_hi_factor": hi_f,"build_id": rep["build"]["id"], "name": rep["build"]["name"], "engine": rep["engine"], "dps": rep["dps"],
            "dps_rel": s["dps_rel"]["mid"], "dps_rel_lo": s["dps_rel"]["lo"], "dps_rel_hi": s["dps_rel"]["hi"],
            "dps_idx": s["dps_idx"]["mid"], "ehp": s["ehp"]["mix"], "skull": s["skull_held"]["headline"],
            "verdict": s["verdict"]["verdict"], "confidence": c["level"], "input_quality": iq.get("level"),
            "model_calibration": (c.get("model_calibration") or {}).get("level"), "gear_source": rep.get("gear_source") or iq.get("gear_source"),
            "gear_set": (rep.get("gear_set") or {}).get("chosen"), "stale": (rep.get("stale") or {}).get("stale"),
            "stale_severity": (rep.get("stale") or {}).get("severity"), "stale_reasons": (rep.get("stale") or {}).get("reasons") or [],
            "clean_room_dps": ((rep.get("as_played") or {}).get("clean_room") or {}).get("dps"),
            "interval": (rep.get("as_played") or {}).get("interval"),
            "damage_interval": rep.get("damage_interval"),
            "upper_unsourced_share": (rep.get("damage_interval") or {}).get("upper_unsourced_share"),
            "rank_point_unsafe": bool((rep.get("rate_source") or {}).get("rank_point_unsafe")),
            "rate_ratio_hi_lo": (rep.get("rate_source") or {}).get("ratio_hi_lo"),
            "dps_rel_as_played": ((s.get("dps_as_played") or {}).get("mid")), "dps_rel_as_played_basis": ((s.get("dps_as_played") or {}).get("basis")),
            "dps_rel_as_played_excluded": ((s.get("dps_as_played") or {}).get("excluded_share")),
            "gear_lines": iq.get("gear_lines"), "gear_ratio": iq.get("gear_ratio"), "gear_adequate": iq.get("gear_adequate"),
            "weapon_engine": iq.get("weapon_engine"), "weapon_missing": iq.get("weapon_missing"),
            "structure_complete": iq.get("structure_complete"), "input_reasons": iq.get("reasons") or [],
            "fort_on": fi.get("fort_on"), "fort_ratio": fi.get("ratio")}


def run_all(scenario_name: str, duration: float, *, force: bool = False, overrides: dict | None = None, log=None,
            targets: int = 1, only=None, engines: dict | None = None) -> dict:
    """Simulate every build of data/builds; returns {"rows", "failures", "hits", "computed", "seconds"}.

    ``only``: build id prefixes to run (default all). ``engines``: {build id prefix: engine} pins the damage engine of those builds (a kit run keeps
    the engine of the unkitted run, see ``simulate``)."""
    t0 = time.time()
    rows, failures, hits = [], [], 0
    prefixes = tuple(only) if only is not None else None
    for f in sorted(buildmodel.BUILDS_DIR.glob("*.json")):
        if prefixes is not None and not f.stem.startswith(prefixes):
            continue
        pin = next((e for k, e in (engines or {}).items() if f.stem.startswith(k)), None)
        try:
            rep, hit = run_one_cached(str(f), scenario_name, duration, force=force, overrides=overrides, targets=targets, engine=pin)
        except Exception as exc:  # noqa: BLE001 - a failing build must not stop the run; the reason is reported
            reason = f"{type(exc).__name__}: {str(exc).splitlines()[0][:120] if str(exc) else ''}"
            failures.append({"build_id": f.stem, "reason": reason})
            if log:
                log(f"FAIL {f.stem[:8]} {reason}")
            continue
        hits += hit
        rows.append(row_of(rep))
    rows.sort(key=lambda r: -(r["dps_idx"] or 0.0))
    return {"rows": rows, "failures": failures, "hits": hits, "computed": len(rows) - hits, "seconds": time.time() - t0}


def render_table(res: dict, top: int | None = None) -> str:
    """Ranking table (by DPS index = engine place x DPS_rel, the sheet-only model of score.py) and failure summary.

    ``DPS`` is the full model of simparse (auto, sneak, imbue, procs, actives); it is not what the ranking sorts on."""
    rows = res["rows"]
    L = [f"{'#':>3} {'id':8} {'engine':11} {'idx':>6} {'rel':>5} {'rel range':>11} {'DPS':>7} {'EHP':>7} {'skull':>9} {'verdict':>10} {'conf':>6}  name"]

    def line(i, r):
        sk = r["skull"]
        return (f"{i:>3} {r['build_id'][:8]:8} {r['engine']:11} {r['dps_idx'] or 0:>6.1f} {r['dps_rel'] or 0:>5.2f} "
                f"{(r['dps_rel_lo'] or 0):>5.2f}-{(r['dps_rel_hi'] or 0):<5.2f} {r['dps']:>7,.0f} {r['ehp']:>7,.0f} "
                f"R{sk[0]}/R{sk[1]}/R{sk[2]:<2} {r['verdict']:>10} {r['confidence']:>6}  {r['name'][:44]}")
    if top and len(rows) > 2 * top:
        L += [line(i + 1, r) for i, r in enumerate(rows[:top])]
        L.append("    ...")
        L += [line(len(rows) - top + i + 1, r) for i, r in enumerate(rows[-top:])]
    else:
        L += [line(i + 1, r) for i, r in enumerate(rows)]
    L.append("")
    L.append(f"{len(rows)} builds ranked, {len(res['failures'])} failure(s); cache: {res['hits']} hit(s), {res['computed']} computed; "
             f"{res['seconds']:.1f} s")
    reasons: dict = {}
    for f in res["failures"]:
        reasons.setdefault(f["reason"], []).append(f["build_id"][:8])
    for r, ids in sorted(reasons.items(), key=lambda kv: -len(kv[1])):
        L.append(f"  failure x{len(ids)}: {r}  [{', '.join(ids[:6])}{'...' if len(ids) > 6 else ''}]")
    return "\n".join(L)


# --------------------------------------------------------------------------- CLI
def default_duration(scenario_name: str) -> float:
    """Parse length when --duration is not given: the scenario's ``window_s`` (P_dummy 60, P_burst 25, P_sustained 180),
    else DEFAULT_DURATION (P0, P_reaper and P_boss keep 60 s, so their cache keys do not move)."""
    w = scenario_mod.get(scenario_name).get("window_s")
    return float(w) if w else DEFAULT_DURATION


def main(argv=None) -> int:
    """CLI entry point (see module docstring)."""
    ap = argparse.ArgumentParser(prog="python -m ddoengine.simparse", description="Simulated parse from the engine model.")
    ap.add_argument("build", nargs="?", help="ddobuildhub build id (8+ chars), data/builds file, build.txt or .DDOBuild path")
    ap.add_argument("--scenario", default="P_reaper", choices=scenario_mod.names())
    ap.add_argument("--duration", type=float, default=None,
                    help="parse length in seconds (default: the scenario's window_s for P_dummy/P_burst/P_sustained, else 60)")
    ap.add_argument("--window", default="duration", help="casters: seconds over which the spell rotation is priced; 'duration' (default, Round 7) = the --duration "
                    "value, 'scenario' = the scenario's fight length (30 s for P_boss; the rate is then scaled to --duration, the old behaviour), or a number")
    ap.add_argument("--timeline", action="store_true", help="add the event-driven timeline (ddoengine.timeline): DPS of the first 15 / 30 / 60 s, spread, time to kill")
    ap.add_argument("--runs", type=int, default=200, help="with --timeline: number of simulated fights (default 200)")
    ap.add_argument("--seed", type=int, default=0, help="with --timeline: first seed")
    ap.add_argument("--target-hp", type=float, default=None, help="with --timeline: HP of the target (default: the scenario target's HP)")
    ap.add_argument("--windows", action="store_true", help="print the burst (first 30 s) and the sustained (180 s) parse side by side")
    ap.add_argument("--targets", type=int, default=1, help="enemies hit (default 1 = single target; prices AoE actives, Strikethrough, area procs)")
    ap.add_argument("--skull", type=int, default=None, help="override the scenario's Reaper skull (0-10)")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    ap.add_argument("--all", action="store_true", help="run every KB build, cache in data/cache/simparse, print a ranking")
    ap.add_argument("--force", action="store_true", help="with --all: ignore the cache")
    ap.add_argument("--top", type=int, default=None, help="with --all: print only the top and bottom N rows")
    ap.add_argument("--reference-kit", nargs="?", const="auto", choices=("auto", "force"), default=None,
                    help="price the build with the hypothetical reference endgame kit of its engine (gear.resolve_reference_kit, level D): "
                         "'auto' (default value of the flag) only when the build's own gear is not adequate, 'force' always. "
                         "Announced in the warnings and in the report banner; never the build's real gear")
    ap.add_argument("--kit-engine", default=None, help="with --reference-kit: engine whose kit is used (default: detected from the build)")
    args = ap.parse_args(argv)
    if args.duration is None:
        args.duration = default_duration(args.scenario)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    overrides = {"skull": args.skull} if args.skull is not None else {}
    if args.reference_kit:
        overrides["reference_kit"] = True if args.reference_kit == "auto" else "force"
        if args.kit_engine:
            overrides["reference_kit_engine"] = args.kit_engine
    if args.window not in ("scenario", "duration"):
        try:
            overrides["fight_s"] = float(args.window)
        except ValueError:
            ap.error("--window must be 'scenario', 'duration' or a number of seconds")
    window = float(scenario_mod.get(args.scenario).get("fight_s") or args.duration) if args.window == "scenario" else None
    overrides = overrides or None
    try:
        if args.all:
            res = run_all(args.scenario, args.duration, force=args.force, overrides=overrides, targets=args.targets,
                          log=lambda m: print(m, file=sys.stderr))
            if args.json:
                print(json.dumps(res, default=str, indent=1))
            else:
                print(render_table(res, args.top))
            return 0
        if not args.build:
            ap.error("a build id/path or --all is required")
        build = load_build(args.build)
        if args.windows:
            res = burst_sustained(build, args.scenario, targets=args.targets, overrides=overrides, ref=args.build)
            print(json.dumps(res, default=str, indent=1, ensure_ascii=False) if args.json else render_windows(res))
            return 0
        rep = simulate(build, args.scenario, args.duration, overrides=overrides, ref=args.build, targets=args.targets, window=window,
                       timeline=args.timeline, timeline_runs=args.runs, seed=args.seed, target_hp=args.target_hp, dps_basis="build")
    except (SimparseError, damage.EngineUndetected) as exc:      # round 8: a build with no evidence of an engine is refused with its Fix line, not a traceback
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(rep, default=str, indent=1, ensure_ascii=False) if args.json else render(rep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
