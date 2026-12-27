"""Validation against the ground truth, claim grouping, the crit-form study and the CLI main(). Depends on rotation and the data modules.
"""
from __future__ import annotations

import json
from .tables import DATA, build_tables, dice_conflicts, rules, tables
from .spellbook import documented_rotation
from .formula import _uptime, cast_time_s, spell_hit
from .options import cast_override_key, cast_overrides
from .params import _defaults
from .rotation import sensitivity, spell_rotation, windows


def validate(params: dict | None = None, scenario_name: str = "P_boss", duration: float = 60.0, variants: bool = False) -> list:
    """Run the spell model on data/spells/groundtruth.json; rows {id, claim, model, ratio (claim/model), ln_resid, spells, claim_group, independent, window_s}.

    ``duration`` is the spell window in seconds (the rotation is cooldown-limited, so the DPS depends on it): 60 by default, whereas the scoreboard of
    ``validate --tier bronze`` runs P_boss at its 30 s scenario window; ``dps_by_window`` gives both. With ``variants=True`` every case that has a documented
    rotation also gets ``model_no_rotation`` (unrestricted pool, no author list) and ``model_priority`` (the listed order read as a strict priority instead of a free
    choice among the listed spells), so the optimism of the 'set' policy and of registering a rotation on the scored build can be read next to the headline number.
    ``independent`` is False when the rotation or the rules were taken from the very source of the claim (not independent evidence)."""
    import math
    from .. import scenario, simparse, stats
    gt = json.loads((DATA / "groundtruth.json").read_text(encoding="utf-8"))
    sc = scenario.get(scenario_name)
    rows = []

    def run(c, P, rot, T):
        if c["kind"] == "build":
            b = simparse.load_build(c["build"])
            return spell_rotation(b, stats.compute(b, sc), T, 1, scenario=sc, params=P, rotation=rot)
        return spell_rotation(None, c["sheet"], T, 1, scenario=sc, class_levels=c["class_levels"], extra_owned=c.get("extra_owned", ()), params=P, rotation=rot)

    for c in gt["cases"]:
        P = dict(c.get("params") or {})
        P.update(params or {})
        rot = P.get("rotation") or c.get("rotation")
        r = run(c, P, rot, float(duration))
        row = {"id": c["id"], "claim": c["claim"], "model": r["dps"], "ratio": c["claim"] / max(r["dps"], 1e-9),
               "ln_resid": math.log(max(r["dps"], 1e-9) / c["claim"]), "dps_180": r["dps_by_duration"].get(180),
               "dps_by_window": {k: v for k, v in r["dps_by_duration"].items() if k in (60, 180) or k == int(duration)},
               "window_s": float(duration), "claim_group": c.get("claim_group", c["id"]), "independent": bool(c.get("independent", False)),
               "interval": [r["interval"]["lo"], r["interval"]["hi"]], "in_interval": r["interval"]["lo"] <= c["claim"] <= r["interval"]["hi"],
               "ln_resid_interval": (0.0 if r["interval"]["lo"] <= c["claim"] <= r["interval"]["hi"] else
                                     (math.log(r["interval"]["lo"] / c["claim"]) if c["claim"] < r["interval"]["lo"] else math.log(r["interval"]["hi"] / c["claim"]))) if r["interval"]["lo"] > 0 else None,
               "rotation": rot, "top": [(p["spell"], round(p["dps"])) for p in r["per_spell"][:4]]}
        if variants and rot:
            r0 = run(c, dict(P, rotation=None), None, float(duration))
            r1 = run(c, dict(P, rotation_policy="priority"), rot, float(duration))
            row["model_no_rotation"], row["ratio_no_rotation"] = r0["dps"], c["claim"] / max(r0["dps"], 1e-9)
            row["model_priority"], row["ratio_priority"] = r1["dps"], c["claim"] / max(r1["dps"], 1e-9)
        rows.append(row)
    return rows


def claim_groups(rows: list) -> dict:
    """De-duplicated summary of ``validate`` rows: one point per ``claim_group`` (geometric mean of the rows of a group, e.g. the 25k and 35k
    statements about the same Warlock build count once). Returns {n_rows, n_groups, n_independent_groups, rms_ln, median_abs_ln, groups: {group: ln_resid}}."""
    import math
    by: dict = {}
    for r in rows:
        by.setdefault(r["claim_group"], []).append(r)
    g = {k: sum(x["ln_resid"] for x in v) / len(v) for k, v in by.items()}
    gi = {k: sum(x.get("ln_resid_interval") or 0.0 for x in v) / len(v) for k, v in by.items()}
    ind = {k for k, v in by.items() if all(x["independent"] for x in v)}
    vals = sorted(abs(x) for x in g.values())
    n = len(vals)
    med = (vals[n // 2] if n % 2 else 0.5 * (vals[n // 2 - 1] + vals[n // 2])) if n else 0.0
    return {"n_rows": len(rows), "n_groups": len(g), "n_independent_groups": len(ind),
            "rms_ln": math.sqrt(sum(x * x for x in g.values()) / n) if n else 0.0, "median_abs_ln": med, "groups": g,
            "rms_ln_interval": math.sqrt(sum(x * x for x in gi.values()) / n) if n else 0.0, "groups_interval": gi,
            "rms_ln_independent": (math.sqrt(sum(g[k] ** 2 for k in ind) / len(ind)) if ind else None),
            "rms_ln_independent_interval": (math.sqrt(sum(gi[k] ** 2 for k in ind) / len(ind)) if ind else None)}


def _crit_variant_table(variants: list, scenario_name: str) -> dict:
    """Per variant (form, fortification) of the spell crit: ln(model / claim) of each claim and the model DPS of each ground-truth row."""
    import math
    table = {}
    for form, fort in variants:
        rows = validate({"spell_crit_form": form, "crit_applies_to_fort": fort}, scenario_name)
        d = {r["id"]: r for r in rows}
        _wl = math.sqrt(d["e8167fa8-25k"]["model"] * d["e8167fa8-35k"]["model"]) if "e8167fa8-25k" in d else None
        res = {k: math.log(d[k]["model"] / d[k]["claim"]) for k in ("community-author-8-noboost", "community-author-8-boosted", "b7f87373-100k", "krishna-may-33k")}
        res["e8167fa8"] = math.log(d["e8167fa8-25k"]["model"] / math.sqrt(25000 * 35000))
        table[(form, fort)] = {"ln_resid": res, "model": {k: d[k]["model"] for k in d}}
    return table


def _crit_loco(table: dict, variants: list, subsets: dict) -> dict:
    """Leave-one-claim-out selection of the variant on each claim subset, with the fixed-variant RMS and mean residuals: {subset: {folds, rms_*, mean_fixed}}."""
    import math
    loco: dict = {}
    for sname, sub in subsets.items():
        folds = []
        for h in sub:
            rest = [k for k in sub if k != h]
            best = min(variants, key=lambda v: sum(table[v]["ln_resid"][k] ** 2 for k in rest))
            folds.append({"held_out": h, "chosen": f"{best[0]}{'+fort' if best[1] else ''}", "resid_chosen": table[best]["ln_resid"][h],
                          "resid_default_v2": table[("v2", False)]["ln_resid"][h], "resid_a": table[("a", False)]["ln_resid"][h]})
        rms = lambda xs: math.sqrt(sum(x * x for x in xs) / len(xs))
        loco[sname] = {"folds": folds, "rms_loco_selected": rms([f["resid_chosen"] for f in folds]),
                              "rms_fixed": {f"{f}{'+fort' if fo else ''}": rms([table[(f, fo)]["ln_resid"][k] for k in sub]) for f, fo in variants},
                              "mean_fixed": {f"{f}{'+fort' if fo else ''}": sum(table[(f, fo)]["ln_resid"][k] for k in sub) / len(sub) for f, fo in variants}}
    return loco


def _greater_ruin_rows() -> list:
    """Greater Ruin per hit (post 436299) in each Spell Power / metamagic / Ruin Intensified case, with the band 60-80k check."""
    # Greater Ruin per hit (post 436299): Alchemist, cold SP 1092 crit 51/121, force SP 755 crit 47/96; 60-80k 'fairly consistently', crit state not stated.
    rows = []
    e = tables()[0]["Greater Ruin"]
    for sp_name, sp_val, scd in (("force row (lower bound of Universal)", 755, 96), ("cold row", 1092, 121)):
        for metas in ((), ("Empower", "Maximize", "Intensify")):
            for ri in (False, True):
                sheet = {"spell_power": {"Untyped": sp_val}, "spell_crit": {"Untyped": 0}, "spell_crit_damage": {"Untyped": scd}, "caster_level": {"Alchemist": 28}, "level": 36}
                h = spell_hit("Greater Ruin", sheet, 28, metas=metas, params={"spell_crit_form": "a"}, entry=e)
                nc = h["damage"] * (2.0 if ri else 1.0)
                rows.append({"sp_source": sp_name, "sp": sp_val, "scd": scd, "metas": list(metas), "ruin_intensified": ri, "non_crit": nc,
                             "crit_a": nc * (1 + scd / 100.0), "crit_v2": nc * (2 + scd / 100.0), "band": [60000, 80000]})
    for r in rows:
        r["in_band"] = [k for k in ("non_crit", "crit_a", "crit_v2") if 60000 <= r[k] <= 80000]
    return rows


def crit_form_study(scenario_name: str = "P_boss") -> dict:
    """Spell crit form and fortification-on-spell-crits: residuals of every variant on every DPS claim, leave-one-claim-out selection, and the
    Greater Ruin per-hit band (post 436299). Nothing is fitted: the variants are discrete model forms, so 'leave one out' means: choose the
    variant that minimises the squared ln residual on the other claims, then score it on the held-out claim.

    Claims: the Wizard (2 points), the Arcane Trickster title claim, the Warlock e8167fa8 (25k and 35k are ONE claim, geometric mean) and community-author-22.
    Warlock claims carry large unmodelled terms (EB rate, DoTs), so the table also gives the spell-only subset (Wizard + AT)."""
    variants = [("v2", False), ("a", False), ("wiki", False), ("v2", True), ("a", True)]
    table = _crit_variant_table(variants, scenario_name)
    ids = ["community-author-8-noboost", "community-author-8-boosted", "b7f87373-100k", "e8167fa8", "krishna-may-33k"]
    subsets = {"all5": ids, "spell_only": ids[:3]}
    out = {"variants": [f"{f}{'+fort' if fo else ''}" for f, fo in variants], "table": {f"{f}{'+fort' if fo else ''}": v["ln_resid"] for (f, fo), v in table.items()},
           "loco": _crit_loco(table, variants, subsets)}
    out["greater_ruin_per_hit"] = _greater_ruin_rows()
    return out


def cast_time_audit(result: dict, params: dict | None = None) -> list:
    """Cast-time source of every spell of a rotation result: [{spell, class, cast_s, source}], ``source`` = 'override' (a measured value of rules.json
    cast_time.overrides / PARAMS cast_s_overrides) or 'class constant' (a D value: the spell still needs a combat-log measurement). EB, procs and cantrips are skipped."""
    P, R, spells = _defaults(params), rules(), tables()[0]
    out = []
    for r in result.get("per_spell") or []:
        key = r["spell"]
        if r.get("via") in ("eb", "proc", "cantrip", "mantle", "weapon") or key.startswith(("Tree proc", "EB mantle")):
            continue
        name = key.removesuffix(" (SLA)")
        e = spells.get(name) or {}
        own = {"via": "sla" if (r.get("via") in ("sla", "epic") or key.endswith("(SLA)")) else r.get("via")}
        sec, cls = cast_time_s(name, e, own, P, R)
        ov = cast_override_key(key, name, P, R)
        out.append({"spell": key, "class": "override" if ov else cls, "cast_s": cast_overrides(P, R)[ov] if ov else sec * _uptime(P), "source": "override" if ov else "class constant"})
    return out


def _print_cast_audit(a, r: dict, prm: dict | None) -> None:
    """``--cast-audit``: the spells of the rotation that still use a class cast-time constant (the ones to measure)."""
    rows = cast_time_audit(r, prm)
    todo = [x for x in rows if x["source"] != "override"]
    print(f"cast times: {len(rows) - len(todo)} measured override(s), {len(todo)} spell(s) on a class constant (D, unmeasured):")
    for x in todo:
        print(f"  {x['spell']:<32}{x['class']:<14}{x['cast_s']:g} s")


def _build_parser():
    """The argparse parser of the CLI (``python -m ddoengine.spells``)."""
    import argparse
    ap = argparse.ArgumentParser(prog="ddoengine.spells")
    ap.add_argument("build", nargs="?")
    ap.add_argument("--build-tables", action="store_true")
    ap.add_argument("--scenario", default="P_boss")
    ap.add_argument("--duration", type=float, default=60.0, help="spell window in seconds (also used by --validate); the bronze scoreboard prices casters over the scenario window (30 s for P_boss)")
    ap.add_argument("--targets", type=int, default=1)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--validate", action="store_true", help="run data/spells/groundtruth.json and print claim/model ratios")
    ap.add_argument("--crit-study", action="store_true", help="spell crit form / fortification residuals, leave-one-claim-out, Greater Ruin per-hit band")
    ap.add_argument("--rotation", default=None, help="documented rotation key of data/spells/rotations.json (default: looked up by build id prefix)")
    ap.add_argument("--windows", action="store_true", help="burst (30 s) and sustained (180 s) DPS of the build, each solved for its own window")
    ap.add_argument("--sensitivity", action="store_true", help="one-at-a-time sweep of the D parameters (cast time, EB rate, SP regeneration, debuffs)")
    ap.add_argument("--interval", action="store_true", help="re-solve every interval variant (fortification, EB rate, regeneration, spells known): slower, exact")
    ap.add_argument("--dice-conflicts", action="store_true", help="Spells.xml dice vs description text conflicts (data/spells/dice_conflicts.json)")
    ap.add_argument("--wellspring", action="store_true", help="price Wellspring of Power (+150 Universal Spell Power, +20 %% Spell Critical Damage, 30 s / 180 s)")
    ap.add_argument("--cantrips", action="store_true", help="fill the free time with the cantrip option (placeholder damage, Sparks of Magic)")
    ap.add_argument("--cast-audit", action="store_true", help="list the rotation spells that use the default cast-time constant (to measure; override via rules.json cast_time.overrides)")
    ap.add_argument("--kill-equivalent", action="store_true", help="with --control: also print kill_equivalent_dps (kills per minute x trash mob HP; opt-in, feeds no score)")
    ap.add_argument("--trash", action="store_true", help="with --control: the target is an ordinary mob (no boss flag, no hp); the default scenario target is a boss, where death effects never land (0 kills/min)")
    ap.add_argument("--control", action="store_true", help="declared DC / control axis: save-or-die and save-or-disable spells (DC, target save, chance to land, casts per minute); adds no DPS")
    ap.add_argument("--regen", type=float, default=None, help="stated SP regeneration per second (default: 0 below 180 s, 15 from 180 s)")
    return ap


def _print_validate(a) -> int:
    """``--validate``: ground-truth claims against the model, then the claim-group statistics."""
    rows = validate(scenario_name=a.scenario, duration=a.duration, variants=True)
    print(f"spell window {a.duration:g} s, scenario {a.scenario} (the bronze scoreboard uses the scenario window instead)")
    for r in rows:
        v = (f"  | no rotation {r['model_no_rotation']:>8,.0f} (x{r['ratio_no_rotation']:.2f})  priority {r['model_priority']:>8,.0f} (x{r['ratio_priority']:.2f})"
             if "model_priority" in r else "")
        print(f"{r['id']:<20} claim {r['claim']:>8,.0f}  model {r['model']:>8,.0f} (180 s {r['dps_180']:>8,.0f})  claim/model {r['ratio']:.2f}  "
              f"{'independent' if r['independent'] else 'NOT independent'}  interval [{r['interval'][0]:,.0f}, {r['interval'][1]:,.0f}] {'contains' if r['in_interval'] else 'misses'} the claim{v}  top {r['top']}")
    cg = claim_groups(rows)
    print(f"{cg['n_rows']} rows = {cg['n_groups']} distinct claim groups ({cg['n_independent_groups']} independent of the rotation / rules source); "
          f"RMS ln(model/claim) {cg['rms_ln']:.2f}, median |ln| {cg['median_abs_ln']:.2f}; "
          f"distance to the model interval [lo, hi] (0 inside): RMS {cg['rms_ln_interval']:.2f}")
    ind = cg["rms_ln_independent"]
    if ind is not None:
        print(f"independent claims only: RMS ln {ind:.2f} on the headline, {cg['rms_ln_independent_interval']:.2f} to the interval (design target <= 0.35 on independent claims)")
    return 0


def _print_crit_study(a) -> int:
    """``--crit-study``: spell crit form residuals, leave-one-claim-out and the Greater Ruin per-hit band."""
    st = crit_form_study(a.scenario)
    print("ln(model/claim) per variant (negative = model low):")
    print(f"{'variant':<10}" + "".join(f"{k[:16]:>18}" for k in next(iter(st['table'].values()))))
    for v, rr in st["table"].items():
        print(f"{v:<10}" + "".join(f"{x:>18.2f}" for x in rr.values()))
    for sname, L in st["loco"].items():
        print(f"-- leave-one-claim-out, subset {sname}: RMS of the selected variant {L['rms_loco_selected']:.2f}; fixed-variant RMS {({k: round(x, 2) for k, x in L['rms_fixed'].items()})}")
        for f in L["folds"]:
            print(f"   held out {f['held_out']:<18} chosen {f['chosen']:<8} resid {f['resid_chosen']:+.2f} | v2 {f['resid_default_v2']:+.2f} | a {f['resid_a']:+.2f}")
    print("Greater Ruin per hit (band 60-80k):")
    for r in st["greater_ruin_per_hit"]:
        print(f"   SP {r['sp']:>5} ({r['sp_source'][:10]}) metas {len(r['metas'])} intens {int(r['ruin_intensified'])}: non-crit {r['non_crit']:>9,.0f}  crit a {r['crit_a']:>9,.0f}  crit v2 {r['crit_v2']:>9,.0f}  in band {r['in_band']}")
    return 0


def _print_control(b, sheet: dict, sc: dict, a) -> int:
    """``--control``: the DC / control axis of a build (``control.control_axis``); ``--json`` prints it whole."""
    from .control import control_axis, trash_scenario
    sc = trash_scenario(sc) if getattr(a, "trash", False) else sc
    r = control_axis(b, sheet, sc, n_targets=a.targets, control_params={"kill_equivalent": 1.0} if getattr(a, "kill_equivalent", False) else None)
    if a.json:
        print(json.dumps(r, indent=1, default=str))
        return 0
    print(f"{b.name}: control axis, {r['kills_per_min']:.2f} kills/min, {r['disables_per_min']:.2f} disables/min (time share {r['time_share']:.2f}, level {r['levels']['kills_per_min']}; "
          f"scenario level {r['scenario']['level']}, skull {r['scenario']['skull']}, death-immune share {r['params']['death_immune_frac']['v']:g} [{r['params']['death_immune_frac']['level']}])")
    if (sc.get("target") or {}).get("boss") and r["kills_per_min"] == 0:
        print("  boss target: death effects never land here by design (boss_death_immune, level D); use --trash for the kills on ordinary mobs")
    if "kill_equivalent_dps" in r:
        print(f"  kill-equivalent {r['kill_equivalent_dps']:,.0f} DPS (kills/min / 60 x {r['kill_equivalent']['trash_hp']:,.0f} hp of the trash mob, level D; not a DPS of the rotation)")
    for x in r["control"]:
        pf = "n/a" if x["p_fail"] is None else f"{x['p_fail']:.0%}"
        cpm = "n/a" if x["casts_per_min"] is None else f"{x['casts_per_min']:.1f}"
        print(f"  {x['spell']:<28}{x['effect']:<10} DC {x['dc']:>5.0f} vs save {x['target_save']:>5.1f} -> fail all saves {pf:>4} (R10 ref {('n/a' if x['p_fail_r10'] is None else format(x['p_fail_r10'], '.0%'))}) "
              f"{cpm} casts/min ({x['limit']}){' rider' if x['rider'] else ''}{'' if x['counted'] else ' not counted'}  [{x['levels']['p_fail']}]" + (f" ({x['note']})" if x["note"] else ""))
    return 0


def _print_build_report(a) -> int:
    """``<build>``: windows, sensitivity or the rotation of a build (the default report)."""
    from .. import scenario, simparse, stats
    b = simparse.load_build(a.build)
    sc = scenario.get(a.scenario)
    rot = a.rotation or (documented_rotation(a.build) and a.build)
    sheet = stats.compute(b, sc)
    if a.control:
        return _print_control(b, sheet, sc, a)
    prm = {"wellspring": True} if a.wellspring else {}
    if a.cantrips:
        prm = dict(prm or {}, cantrips=True)
    if a.windows:
        w = windows(b, sheet, scenario=sc, n_targets=a.targets, params=prm, rotation=rot)
        print(f"{b.name}: burst {w['burst']['window_s']:g} s {w['burst']['dps']:,.0f} DPS (regen {w['burst']['sp_regen']:g}/s) | sustained {w['sustained']['window_s']:g} s "
              f"{w['sustained']['dps']:,.0f} DPS (regen {w['sustained']['sp_regen']:g}/s; {w['regen_range'][0]:g}/s -> {w['regen_range'][2]:,.0f}, {w['regen_range'][1]:g}/s -> {w['regen_range'][3]:,.0f}); "
              f"sustained / burst {w['ratio']:.2f}")
        return 0
    if a.sensitivity:
        sv = sensitivity(b, sheet, duration=a.duration, scenario=sc, n_targets=a.targets, params=prm, rotation=rot)
        print(f"{b.name}: window {sv['_base']['window_s']:g} s, headline {sv['_base']['dps']:,.0f} DPS")
        for k, row in sv.items():
            if k != "_base":
                print(f"  {k:<16}" + "  ".join(f"{x:g}: {d:,.0f}" for x, d in row.items()))
        return 0
    r = spell_rotation(b, sheet, a.duration, a.targets, scenario=sc, rotation=rot, params=prm, sp_regen=a.regen, interval="full" if a.interval else True)
    if a.json:
        print(json.dumps(r, indent=1, default=str))
        return 0
    if a.cast_audit:
        _print_cast_audit(a, r, prm)
        return 0
    print(f"{b.name}: {r['dps']:,.0f} DPS over {r['duration']:.0f} s ({r['n_targets']} target); spells {r['spell_dps']:,.0f}, EB {r['eb_dps']:,.0f}; "
          f"SP {r['sp']['used']:.0f}/{r['sp']['budget']:.0f}")
    for p in r["per_spell"][:12]:
        print(f"  {p['spell']:<28}{p['dps']:>10,.0f} DPS  x{p['casts']:<3} {p['damage_per_cast']:>10,.0f}/cast  {p['sp_per_cast']:.0f} SP  {','.join(p['metas'])}")
    iv = r.get("interval")
    if iv:
        print(f"  interval [{iv['lo']:,.0f}, {iv['hi']:,.0f}] (headline {iv['dps']:,.0f}, evidence {iv['evidence']}, {iv['mode']}); " + "; ".join(f"{k} {v['dps']:,.0f} ({v['what']})" for k, v in iv["axes"].items()))
    for x in r["assumptions"]:
        print(f"  [{x['level']}] {x['text']}")
    return 0


def main(argv=None) -> int:
    """CLI: --build-tables, or <build id|path> [--scenario P_boss] [--duration 60] [--targets N] [--json]."""

    ap = _build_parser()
    a = ap.parse_args(argv)
    if a.dice_conflicts:
        for r in dice_conflicts():
            print(f"{r['spell']:<28} XML {r['xml']}  text {r['text']}  ({r['kind']})")
        return 0
    if a.validate:
        return _print_validate(a)
    if a.crit_study:
        return _print_crit_study(a)
    if a.build_tables:
        s, sl = build_tables()
        print(f"spells.json: {len(s)} spells, slas.json: {len(sl)} SLA rows")
        return 0
    if not a.build:
        ap.print_help()
        return 2
    return _print_build_report(a)
