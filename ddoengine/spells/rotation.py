"""The build-aware rotation: spell_rotation (the main entry point), its uncertainty interval, burst/sustained windows and the
one-at-a-time sensitivity, plus the Magical Ambush spec. Depends on params, tables, spellbook, formula, eldritch, options, solver.
"""
from __future__ import annotations

from .. import itemdamage
from .params import MODEL_VERSION, PARAM_RANGES, _defaults
from .tables import rules, spell_slots, tables, tree_mech
from .spellbook import names_scope, _owned_names, _owns, apply_rotation, archetypes, build_rotation, canonical_spell, known_spells, known_spells_coverage, owned_spells, resolve_rotation
from .formula import pooled_vuln, _meta_sp, immune_f, _scale_all, _tab, _target, _uptime, apply_actives, crit_expect
from .eldritch import _override_dice, _soul_eater_entries, eb_best_essence, eb_mantles, eb_aura_alternative, eb_shape_table, eb_shot, soul_eater_spec, mage_hand_rows, spellcast_proc_rows, tree_proc_rows
from .options import _drained, build_options, price_scope, cast_override_key, cast_overrides, resolve_regen, resolve_window, sp_pool, spell_cdr, wellspring_active, wellspring_temp_sp, wellspring_uptime
from .solver import solve_rotation, sp_binding
from .assumptions import build_assumptions, unsourced_cooldown_spells


class _SheetBuild:
    """Duck-typed build of a sheet-only caster: class levels, character level and the feat list of the sheet context (no enhancements, destinies or Reaper tree)."""

    def __init__(self, sheet: dict, class_levels: dict):
        ctx = (sheet or {}).get("context") if isinstance(sheet, dict) else None
        ctx = ctx or {}
        vals = sheet.get("values", sheet) if isinstance(sheet, dict) else {}
        self.class_levels = dict(class_levels or {})
        self.level = int(ctx.get("level") or vals.get("level") or 36)
        fn = ctx.get("feat_names") if isinstance(ctx.get("feat_names"), dict) else {}
        self.feats = [{"name": n} for n in fn]
        self.enhancements, self.destinies, self.reaper = [], [], []
        self.raw = {}
        self.name = "sheet-only"


def _ambush_spec(build, sheet: dict, P: dict, scenario: dict | None = None) -> dict | None:
    """Magical Ambush (Arcane Trickster feat): +1d6 Force per sneak die on each projectile of an instantaneous damaging spell."""
    vals = sheet.get("values", sheet)
    on = P["magical_ambush"]
    if on is None:
        on = (getattr(build, "class_levels", {}) or {}).get("Arcane Trickster", 0) >= 1
    dice = float(vals.get("sneak_dice") or 0)
    if not on or dice <= 0:
        return None
    enh = {e.get("item") or "" for e in list(getattr(build, "enhancements", []) or [])}
    scale = 1.0 if any("Master of Trickery" in x for x in enh) else 0.5
    if isinstance(build, _SheetBuild) and scale < 1.0 and P.get("ambush_master_assumed") is not False:
        mt = rules()["magical_ambush"]["sheet_model_master_of_trickery"]
        if (getattr(build, "class_levels", {}) or {}).get("Arcane Trickster", 0) >= mt["assume_at_level"]:
            scale = 1.0                               # D: sheet-only assumption (rules.json magical_ambush.sheet_model_master_of_trickery)

    def per_proj(metas):
        ce = crit_expect(_tab(vals.get("spell_crit"), "Force"), _tab(vals.get("spell_crit_damage"), "Force"), P["spell_crit_form"],
                         _target(scenario)["p_fort"] if P["crit_applies_to_fort"] else 1.0) if P["ambush_crit"] else 1.0
        tg = _target(scenario)          # the ambush dice are Force and ride on the spell: vulnerability / Reaper and the claim's stated debuffs apply to them, MRR does not (Force bypasses MRR, as in spell_hit and the Eldritch Blast)
        return dice * 3.5 * (1 + scale * (_tab(vals.get("spell_power"), "Force") + _meta_sp(metas)) / 100.0) * ce * tg["glob"] * P["debuff_mult"] * immune_f(tg, "Force")
    return {"per_proj": per_proj, "dice": dice, "scale": scale}


def _build_metamagics(build, params: dict | None, P: dict) -> tuple:
    """Metamagic feats the build owns (Empower / Maximize / Intensify / Quicken), or the PARAMS list for a declared sheet or an explicit ``metamagics`` param."""
    feats = {f["name"] for f in getattr(build, "feats", []) or []}
    return tuple(m for m in ("Empower", "Maximize", "Intensify", "Quicken") if f"{m} Spell" in feats) \
        if (build is not None and feats and "metamagics" not in (params or {})) else tuple(P["metamagics"])


def _ruin_intensified(build, P: dict):
    """The ``ruin_intensified`` param, or (when it is None) whether the build owns the Ruin Intensified enhancement."""
    ruin_i = P["ruin_intensified"]
    if ruin_i is None:
        ruin_i = any("Ruin Intensified" in (e.get("item") or "") for e in list(getattr(build, "enhancements", []) or []))
    return ruin_i


def _use_cantrips(P: dict, scenario: dict | None, cantrips: bool | None) -> bool:
    """Whether the free time is filled with the cantrip option: the argument, else PARAMS, else the scenario."""
    return bool(P["cantrips"] or (scenario or {}).get("cantrips")) if cantrips is None else bool(cantrips)


def _eb_shots(P: dict, R: dict, vals: dict) -> tuple:
    """Eldritch Blast shots per second and where the value comes from. Returns (shots, "declared" | "rules")."""
    shots = P["eb_shots_per_s_override"] if P["eb_shots_per_s_override"] is not None else vals.get("eb_shots_per_s_override")
    shots_src = "declared"
    if shots is None:
        shots = P["eb_shots_per_s"] if P["eb_shots_per_s"] is not None else R["eb"]["shots_per_s"]["v"]
        shots_src = "rules"
    return float(shots), shots_src


def _cl_elem_bonus(names: set, build) -> dict:
    """{element: caster level bonus} of the owned tree_mechanics.json ``cl_bonus`` rows (Season's Herald Elder of Winter / Hierophant / Time and Tide):
    the sheet's caster_level is keyed by class and misses them. A season row needs its stance in the build's stances; a build that declares no season
    stance is taken in Winter (D)."""
    st = set(getattr(build, "stances", None) or []) if build is not None else set()
    if not ({"Elder of Winter", "Child of Summer"} & st):
        st = st | {"Elder of Winter"}
    out: dict = {}
    for r in tree_mech().get("cl_bonus", []):
        if r["enh"] in names and (not r.get("stance") or r["stance"] in st):
            for el in r["elements"]:
                out[el] = out.get(el, 0.0) + float(r["cl"])
    return out


def _harmonic_resonance(sheet: dict, names: set, P: dict) -> dict:
    """Fatesinger Harmonic Resonance: +10 % Sonic damage taken per stack on the target, 3 stacks, 20 s each, 20 % chance per weapon attack or offensive spell
    [E Fatesinger.tree.xml:429-445]. A caster at about 1-2 offensive casts per second gains 0.2-0.4 stacks per second, so the 3 stacks are held (D); it
    multiplies every Sonic part of every spell (``_elem_mult``), not only the three Shouts it used to (at 0 stacks by default). PARAMS harmonic_resonance_stacks
    overrides the count (0 = off)."""
    P["_harmonic"] = 0.0
    if not any(n.endswith("Harmonic Resonance") for n in names):
        return sheet
    h = rules()["spell_overrides"]["Shout"]["harmonic"]
    st = P["harmonic_resonance_stacks"]
    st = float(h["max_stacks"]) if st is None else min(float(st), float(h["max_stacks"]))
    if st <= 0:
        return sheet
    vals = dict(sheet.get("values", sheet))
    em = dict(vals.get("_elem_mult") or {})
    em["Sonic"] = float(em.get("Sonic", em.get("*", 1.0))) * (1.0 + h["per_stack"] * st)
    vals["_elem_mult"] = em
    P["_harmonic"] = st
    return dict(sheet, values=vals) if "values" in sheet else vals


def _strickened_scenario(se_spec: dict | None, R: dict, P: dict, shots: float, scenario: dict | None) -> tuple:
    """Strickened Form: the vulnerability the Stricken stacks add to the target. Returns (extra_vuln, scenario carrying it); the scenario is unchanged
    (and extra_vuln 0.0) unless Stricken and Strickened Form are both on."""
    extra_vuln = 0.0
    scen = scenario
    if se_spec and se_spec["stricken"] and se_spec["strickened_form"]:
        SF = R["soul_eater"]["strickened_form"]
        # shared timer (each new stack refreshes the whole pile, as the tree text 'stacks up to 20 times' reads, D): the pile climbs to the cap
        # whenever a stack lands at least once per stack duration; the per-stack-timer reading min(20, shots/s x 3 s) is the PARAMS range floor
        stacks = P["strickened_stacks"] if P["strickened_stacks"] is not None else (
            float(SF["max_stacks"]) if shots * SF["stack_duration_s"] >= 1.0 else shots * SF["stack_duration_s"])
        extra_vuln = stacks * SF["per_stack_pct"] / 100.0
        t0 = dict((scenario or {}).get("target") or {})
        t0["vuln"] = pooled_vuln(t0.get("vuln"), extra_vuln)      # one pool of 20 stacks, as the weapon path
        scen = dict(scenario or {}, target=t0)
    return extra_vuln, scen


def _eb_stream(build, sheet: dict, P: dict, R: dict, vals: dict, cls: dict, scenario: dict | None, n_targets: int, own: dict) -> tuple:
    """Eldritch Blast stream: declared overrides, best essence, Soul Eater maintenance, Strickened Form vulnerability, shape choice. Adds the Soul Eater
    spells to ``own`` in place. Returns (has_eb, eb, dice, ess_info, se_spec, scen): everything but has_eb is None for a build without the stream, and ``scen``
    is the scenario the options are priced with (it carries the Strickened Form vulnerability)."""
    ov = _override_dice(P["eb_dice_override"]) or _override_dice(vals.get("eb_dice_override"))
    has_eb = bool(cls.get("Warlock") or cls.get("Acolyte of the Skin") or ov)
    eb = dice = ess_info = se_spec = None
    scen = scenario
    if has_eb:
        shots, shots_src = _eb_shots(P, R, vals)
        se_spec = soul_eater_spec(build, sheet, P)
        extra_vuln, scen = _strickened_scenario(se_spec, R, P, shots, scenario)
        ess_info = eb_best_essence(build, sheet, params=P, scenario=scen, class_levels=cls)
        eb = ess_info["shot"]
        dice = eb["dice"]
        shp = eb_shape_table(build, sheet, params=P, scenario=scen, n_targets=n_targets, shots_per_s=shots, dice=dice, essence=eb["essence"])
        P["_eb_alt_shape"] = eb_aura_alternative(shp, P)       # engine loop 104: the Aura is a 5 s blocking cast, the caller solves it against this shape
        ch = shp["choice"]
        if shp["shape"] != "Focused":
            eb = ch["shot"]
        shape, tm = shp["shape"], ch["targets"]
        eb.update({"shots_per_s": shots, "shots_src": shots_src, "shape": shape, "targets": tm, "strickened_vuln": extra_vuln, "period_s": ch["period_s"],
                   "shape_rows": {k: {"dps": v["dps"], "targets": v["targets"], "period_s": v["period_s"], "evidence": v["evidence"]} for k, v in shp["rows"].items()}})
        if se_spec:
            for nm, ent in _soul_eater_entries(se_spec).items():
                own[nm] = {"via": "sla", "class": "Warlock", "level": 0, "sp_fixed": 0.0, "cooldown": float(ent["cooldown_desc"]), "entry": ent, "must": True}
    return has_eb, eb, dice, ess_info, se_spec, scen


def _eb_option(eb: dict, P: dict) -> dict:
    """The Eldritch Blast stream as one option of the rotation (0 SP, no cooldown; ranked last under the priority policy)."""
    return {"spell": "Eldritch Blast", "via": "eb", "metas": [], "damage": eb["damage"] * eb["targets"], "cast_s": eb["period_s"], "cast_class": "eb", "sp": 0.0,
            "cooldown": 0.0, "group": "eb", "projectiles": 1, "cl": 0, "targets": eb["targets"], "extra": [], "dot": False,
            "rank": (10 ** 6 if P["rotation_policy"] == "priority" else None), "must": False}


#: Warlock tree SLAs built on the Eldritch Blast [E tree texts, engine fidelity step 2 sources, 'Warlock shapes']:
#: (owned enhancement suffix, option name, blasts, Spell Power %, cooldown s, extra Light / Evil dice (n, sides, element), area)
EB_SLAS = (
    ("Soul Eater: Eldritch Wave", "Eldritch Wave", 3, 150.0, 8.0, None, True),           # Warlock_SoulEater.tree.xml:977-981, three blasts, large cone
    ("Tainted Scholar: Eldritch Ball", "Eldritch Ball", 1, 150.0, 6.0, None, True),      # Warlock_TaintedScholar.tree.xml:1070-1073, 4 Depravity (not priced)
    ("Enlightened Spirit: Eldritch Burst", "Eldritch Burst", 1, 100.0, 5.0, (1, 6, "Light"), True),   # lower rank of Spirit Blast, same 5 s cooldown (skipped when Spirit Blast is owned)
    ("Enlightened Spirit: Spirit Blast", "Spirit Blast", 1, 100.0, 5.0, (4, 6, "Light"), True),    # Warlock_EnlightenedSpirit.tree.xml:1080-1087
    ("Acolyte of the Skin: Glare of the Pit", "Glare of the Pit", 1, 100.0, 5.0, (4, 6, "Evil"), True),
)


def _eb_sla_options(build, sheet: dict, P: dict, R: dict, scen: dict | None, n_targets: int, eb: dict, names: set) -> list:
    """Options of the owned Eldritch Blast SLAs (EB_SLAS): ``blasts`` Eldritch Blast shots at the stated Spell Power scaling plus the extra dice, every target
    in the area, own cooldown, 0 SP, instant-SLA cast time. A higher rank of the same line (Spirit Blast over Eldritch Burst) is the one listed."""
    out = []
    vals = sheet.get("values", sheet)
    for enh, nm, blasts, pct, cd, extra, area in EB_SLAS:
        if not any(n.endswith(enh) for n in names):
            continue
        if nm == "Eldritch Burst" and any(n.endswith("Enlightened Spirit: Spirit Blast") for n in names):
            continue                                       # higher rank owned: one shared 5 s cooldown, not counted twice
        sh = eb_shot(build, sheet, params=P, scenario=scen, dice=eb.get("dice"), essence=eb.get("essence"), form_pct=pct)
        dmg = float(sh["damage"]) * blasts
        if extra:
            n_, s_, el = extra
            sp = float(_tab(vals.get("spell_power"), el) or 0.0)
            tgt = _target(scen)
            dmg += n_ * (s_ + 1) / 2.0 * (1 + sp / 100.0) * tgt["mrr_f"] * tgt["glob"] * P["debuff_mult"] * immune_f(tgt, el)
        tm = float(n_targets) if area else 1.0
        cdn = cd * (1.0 - float(P.get("_cdr") or 0.0))
        base = R["cast_time"]["classes"]["instant_sla"]["v"]
        if nm in R["cast_time"]["per_spell"]:                 # same precedence as formula.cast_time_s: per-spell rule, then PARAMS cast_class_s, then the class constant (engine loop 90)
            base = R["cast_time"]["per_spell"][nm]["v"]
        elif P["cast_class_s"] and "instant_sla" in P["cast_class_s"]:
            base = P["cast_class_s"]["instant_sla"]
        cast_s = base * P["cast_s"] / R["cast_time"]["default"]["v"] / _uptime(P)
        cast_class = "instant_sla"
        ov = cast_override_key(nm, nm, P, R)
        if ov is not None:                             # a measured cast time (PARAMS cast_s_overrides / rules.json cast_time.overrides) replaces the class constant
            cast_s, cast_class = cast_overrides(P, R)[ov] / _uptime(P), "override"
        out.append({"spell": nm, "via": "sla", "metas": [], "damage": dmg * tm, "cast_s": cast_s,
                    "cast_class": cast_class, "sp": 0.0, "cooldown": cdn, "group": nm, "projectiles": blasts, "cl": 0, "targets": tm, "extra": [], "dot": False,
                    "rank": None, "must": False})
    return out


def _pool_at(pool_eff: float, Tw: float, econ: dict, P: dict) -> float:
    """The SP pool of a window ``Tw``: ``pool_eff`` plus the temporary SP of Pull from the Wellspring (:func:`wellspring_temp_sp`); an unlimited pool stays unlimited."""
    if pool_eff >= 1e11 or not econ["wellspring"]["on"]:
        return pool_eff
    return pool_eff + wellspring_temp_sp(Tw, dict(P, wellspring=True), None)


def _ki_capped(opts: list, Tw: float, P: dict) -> list:
    """The options of a window ``Tw`` with the casts of the Ki-priced spells (Ki Bolt, Incinerating Wave: no SP, a Ki cost in ``o["ki"]``) capped by the Ki budget
    ``ki_pool + ki_per_s x Tw``. The budget goes to the spell with the most damage per Ki first, as ``ki.py`` allocates it; a spell the Ki cannot feed at its cooldown
    gets ``max_casts`` (the group cap of the solver). No Ki-priced option: the list itself. [D] ``ki_pool`` and ``ki_per_s`` of PARAMS, 2026-12-16 (engine loop 111)."""
    best: dict = {}
    for o in opts:
        if o.get("ki"):
            cd = max(o["cooldown"], o["cast_s"] or 0.0)
            dpk = o["damage"] / o["ki"]
            if o["group"] not in best or dpk > best[o["group"]][0]:
                best[o["group"]] = (dpk, o["ki"], cd)
    if not best:
        return opts
    budget, caps = P["ki_pool"] + P["ki_per_s"] * Tw, {}
    for g, (_, cost, cd) in sorted(best.items(), key=lambda kv: -kv[1][0]):
        free = Tw / cd if cd > 0 else 1e9
        n = min(free, max(0.0, budget) / cost)
        if n < free - 1e-9:
            caps[g] = int(n + 1e-9)
            budget -= caps[g] * cost                     # [M] engine loop 113, 2026-12-16: the Ki of a fractional cast the cap forbids stays in the budget
        else:
            budget -= n * cost
    return [dict(o, max_casts=caps[o["group"]]) if o.get("ki") and o["group"] in caps else o for o in opts]


def _best_total(sl: dict, triggered) -> dict:
    """The plan of a solve (itself or one of its ``alts``) that deals the most once ``triggered(plan)`` = (proc DPS, other DPS that follows the casts) is added, with its ``proc_dps``.
    The solver compares the damage of the options only: it could leave spells out for 1 % more Eldritch Blast and lose the Attune the Arcane procs, 38 % of the total
    [M: the same prices as the report, 2026-12-25]."""
    best, top = None, 0.0
    for p in [sl] + sl.pop("alts", []):
        pr, other, T = triggered(p)
        tot = p["damage"] / T + pr + other
        if best is None or tot > top * (1 + 1e-9):
            best, top = dict(p, proc_dps=pr, total_dps=tot), tot
    return best


def _make_solve_at(opts_all: list, pool_eff: float, use_cantrips: bool, econ: dict, P: dict, triggered):
    """The window solver of one rotation: ``solve_at(Tw, rg)`` over the priced options ``opts_all`` with the SP pool ``pool_eff``; ``triggered(plan, Tw)`` prices what the
    casts of a plan set off (:func:`_best_total`)."""
    n_cast = next((i for i, o in enumerate(opts_all) if o["via"] == "weapon"), len(opts_all))      # the weapon options of a hybrid build come last

    def solve_at(Tw: float, rg: float) -> dict:
        """The better plan of the window with and without the weapon options (``damage.hybrid``): the solver is a heuristic, so more options can solve lower. The
        plan of a hybrid build carries ``spells_only_dps``."""
        if n_cast == len(opts_all):                     # no weapon side; the list can be empty (a build without a damage spell)
            return solve_options(opts_all, Tw, rg)
        spells = solve_options(opts_all[:n_cast], Tw, rg) if n_cast else None
        mixed = solve_options(opts_all, Tw, rg)
        if spells and spells["total_dps"] > mixed["total_dps"] * (1 + 1e-9):
            mixed = spells
        return dict(mixed, spells_only_dps=spells["total_dps"] if spells else 0.0,
                    weapon_dps=sum(n * opts_all[i]["damage"] for i, n in mixed["casts"].items() if i >= n_cast) / Tw)

    def solve_options(opts_all: list, Tw: float, rg: float) -> dict:
        """Solve window ``Tw`` with regeneration ``rg``; with cantrips and Sparks of Magic the SP the cantrip casts return is added in two fixed-point passes.
        A plan's ``sp_drain_per_s`` (self-buffs, heals) is taken off the regeneration first (:func:`_drained`)."""
        pe = _pool_at(pool_eff, Tw, econ, P)
        rg = _drained(rg, pe, Tw, P)
        opts = _ki_capped(opts_all, Tw, P)
        ci = next((i for i, o in enumerate(opts) if o["via"] == "cantrip"), None) if use_cantrips else None

        def solve(rows: list, r: float) -> dict:
            return _best_total(solve_rotation(rows, Tw, pe, r), lambda p: (*triggered(p, Tw), Tw))
        sl = solve(opts, rg)
        if use_cantrips and econ["sparks_sp"] > 0:
            for _ in range(2):
                n = sl["casts"].get(ci, 0.0) if ci is not None else 0.0
                sl = solve(opts, rg + n * econ["sparks_sp"] / Tw)
        if ci is not None and ci == len(opts) - 1:
            # [M] engine loop 25, 2026-12-08: the cantrip is a free filler, so a rotation with it is never below the one without it; the solver is a heuristic
            # (a superset of options can solve lower), so the option list without the cantrip (same indices, it is last) is solved too and the better plan kept
            bare = solve(opts[:ci], rg)
            if bare["total_dps"] > sl["total_dps"] * (1 + 1e-9):
                sl = bare
        return sl
    return solve_at


def _option_rows(sol: dict, opts: list, T: float) -> list:
    """One per-spell row for each option the solution casts."""
    per = []
    aura = sol.get("aura") or {}                   # damage credited to each persistent-aura option by where its casts land in the window (engine loop 20)
    for i, n in sol["casts"].items():
        o = opts[i]
        dmg = aura[i] / n if i in aura and n else o["damage"]
        per.append({"spell": o["spell"], "via": o["via"], "casts": n, "dps": dmg * n / T, "damage_per_cast": dmg,
                    "sp_per_cast": o["sp"], "dmg_per_sp": (dmg / o["sp"]) if o["sp"] else None, "metas": o["metas"], "cl": o["cl"],
                    "cooldown_s": o["cooldown"], "projectiles": o["projectiles"], "extra": o["extra"], "cast_s": o.get("cast_s")})
    return per


def _swing_share(per: list, T: float) -> float:
    """Share of the window spent on the plain swings of a hybrid build, the only weapon option that carries on-hit item effects (``damage.hybrid.weapon_side``)."""
    return sum(r["casts"] * float(r.get("cast_s") or 0.0) for r in per if r["via"] == "weapon" and r["spell"] == "Weapon swings") / T if T else 0.0


def _window_procs(names: set, sheet: dict, amb: dict | None, vals: dict, sol: dict, opts: list, per: list, T: float, P: dict, scen: dict | None) -> tuple:
    """The on-spellcast, tree and Mage Hand proc rows of the window ``T`` solved as ``sol`` (``per`` = its option rows): returns (spellcast rows, tree rows)."""
    casts_total = sum(n for i, n in sol["casts"].items() if opts[i]["via"] not in ("cantrip", "weapon"))
    swinging = _swing_share(per, T)
    procs = spellcast_proc_rows(vals, casts_total / T if T else 0.0, P, scen, swinging)
    tprocs = tree_proc_rows(names, per, {k: v for k, v in tables()[0].items()}, sheet, T, P, scen, P["_char_level"])
    tprocs += mage_hand_rows(names, sheet, amb, T, P, scen, P["_char_level"])
    return procs, tprocs


def _blast_share(sol: dict, opts: list, eb: dict, T: float) -> float:
    """Share of the window ``T`` spent on Eldritch Blast shots."""
    return sum(sol["casts"].get(i, 0) * eb["period_s"] for i, o in enumerate(opts) if o["via"] == "eb") / T


def _mantles(build, sheet: dict, P: dict, vals: dict, scen: dict | None, eb: dict) -> list:
    """The destiny mantles the Eldritch Blast stream triggers, priced for a stream without a pause (``dps_when_blasting``)."""
    cl_w = max((float(x) for x in (vals.get("caster_level") or {}).values()), default=28.0) if isinstance(vals.get("caster_level"), dict) else 28.0
    return eb_mantles(build, sheet, P, eb["pact_name"], cl_w, scen, shots_per_s=1.0 / eb["period_s"] if eb["period_s"] > 0 else 1.5)


def _mantle_rows(per: list, build, sheet: dict, P: dict, vals: dict, scen: dict | None, sol: dict, opts: list, eb: dict, T: float) -> list:
    """Destiny mantle procs of the Eldritch Blast stream: they run on the clock while EB fires (share of time spent blasting). Appends their rows to ``per``
    and returns the mantles."""
    blast_share = _blast_share(sol, opts, eb, T)
    mantles = _mantles(build, sheet, P, vals, scen, eb)
    for m in mantles:
        m["dps"] = m["dps_when_blasting"] * blast_share
        per.append({"spell": f"EB mantle: {m['name']}", "via": "eb", "casts": 0, "dps": m["dps"], "damage_per_cast": m["damage_per_proc"], "sp_per_cast": 0.0,
                    "dmg_per_sp": None, "metas": [], "cl": 0, "cooldown_s": 5.0, "projectiles": 1, "extra": []})
    return mantles


def _proc_rows(procs: list) -> list:
    """Per-spell rows of the on-spellcast procs."""
    per = []
    for pr in procs:
        per.append({"spell": f"On-spellcast proc: {pr['buff']}", "via": "proc", "casts": 0, "dps": pr["dps"], "damage_per_cast": pr["damage"], "sp_per_cast": 0.0,
                    "dmg_per_sp": None, "metas": [], "cl": 0, "cooldown_s": pr["cooldown_s"], "projectiles": 1, "extra": []})
    return per


def _window_summaries(runs: dict, T: float, P: dict, wsolve: dict, _fast: bool) -> tuple:
    """The burst and sustained windows of a rotation (each priced and solved for itself, never rescaled; ``wsolve[Tw]`` is the solve of window ``Tw`` with its SP budget
    and stated regeneration) with the sustained regeneration interval. Returns (windows, name of the window ``T``); ({}, "custom") for a fast (variant) run."""
    if _fast:
        return {}, "custom"
    burst_T, sustained_T = float(P["burst_window_s"]), float(P["sustained_window_s"])
    windows_out = {}
    for nm, Tw in (("burst", burst_T), ("sustained", sustained_T)):
        r_, h = runs[Tw], wsolve[Tw]
        windows_out[nm] = {"window_s": Tw, "dps": r_["damage"] / Tw + h.get("proc_dps", 0.0), "sp_regen": h["stated"], "sp_used": r_["sp_used"], "sp_budget": h["budget"], "limited": sp_binding(r_, h["budget"]),
                           **({"weapon_dps": r_["weapon_dps"]} if "weapon_dps" in r_ else {})}
    wname = "burst" if abs(T - burst_T) < 1e-9 else ("sustained" if abs(T - sustained_T) < 1e-9 else "custom")
    lo_r, hi_r = PARAM_RANGES["sp_regen_sustained_per_s"]
    sus = windows_out["sustained"]
    hs = wsolve[sustained_T]
    pts = [hs["solve_at"](sustained_T, rg + hs["passive"]) for rg in (lo_r, hi_r)]
    sus_pts = [p["damage"] / sustained_T + p["proc_dps"] for p in pts]
    windows_out["sustained"] = dict(sus, interval=[min([sus["dps"]] + sus_pts), max([sus["dps"]] + sus_pts)], sp_regen_range=[lo_r, hi_r], evidence="D",
                                    note="180 s window with stated SP regeneration (default sp_regen_sustained_per_s, interval over PARAM_RANGES); the 60 s figure is a pool-limited burst "
                                         "(regeneration 0), so the sustained figure is the one to read for a long fight")
    return windows_out, wname


def _crit_info(P: dict, scenario: dict | None) -> dict:
    """The spell crit convention of the result: form, whether fortification applies, the p_fort used and the evidence level."""
    return {"form": P["spell_crit_form"], "applies_to_fort": bool(P["crit_applies_to_fort"]),
            "p_fort": _target(scenario)["p_fort"] if P["crit_applies_to_fort"] else 1.0, "level": "C" if not P["crit_applies_to_fort"] else "D"}


def _rotation_result(C: dict) -> dict:
    """The result dict of ``spell_rotation`` (without the interval) from the rotation context ``C``."""
    dps, T, wname, stated_regen, passive_regen = C["dps"], C["T"], C["wname"], C["stated_regen"], C["passive_regen"]
    windows_out, crit_info, n_targets, per, eb = C["windows_out"], C["crit_info"], C["n_targets"], C["per"], C["eb"]
    eb_dps, spell_dps, pool, sol, pool_eff = C["eb_dps"], C["spell_dps"], C["pool"], C["sol"], C["pool_eff"]
    regen, P, econ, amb, build = C["regen"], C["P"], C["econ"], C["amb"], C["build"]
    own_all, rot_report, ess_info, mantles, procs = C["own_all"], C["rot_report"], C["ess_info"], C["mantles"], C["procs"]
    A, runs = C["assumptions"], C["runs"]
    out = {"dps": dps, "duration": T, "window_s": T, "window": {"name": wname, "window_s": T, "sp_regen": stated_regen, "sp_regen_passive": passive_regen,
                                                               "scaled_from_other_window": False},
           "windows": windows_out, "crit": crit_info, "n_targets": n_targets, "per_spell": per, "eb": eb, "eb_dps": eb_dps, "spell_dps": spell_dps,
           "sp": {"pool": pool, "used": sol["sp_used"], "budget": _pool_at(pool_eff, T, econ, P) + _drained(regen, _pool_at(pool_eff, T, econ, P), T, P) * T, "per_s": sol["sp_used"] / T, "limited": sp_binding(sol, _pool_at(pool_eff, T, econ, P) + _drained(regen, _pool_at(pool_eff, T, econ, P), T, P) * T)},
           "economy": econ, "wellspring": econ["wellspring"], "interval": None,
           "ambush": ({"dice": amb["dice"], "scale": amb["scale"]} if amb else None), "archetypes": archetypes(build) if build is not None else [],
           "owned": {k: v["via"] for k, v in own_all.items()}, "rotation": rot_report, "essence": (ess_info or {}).get("essence"), "mantles": mantles, "spellcast_procs": procs,
           "assumptions": A,
           "spells_only_dps": sol.get("spells_only_dps"),      # a hybrid build (weapon options): the same window without the weapon; None otherwise
           "unmodelled": ["DoT stacking beyond the cooldown, the riders' Melee Power scaling on ki spells (priced in ki.py only; spells here price Master of X once per cast at Spell Power, see axis master_x_per_target), the Ki pool of ki spells beyond a flat budget (their casts cost 0 SP here and are capped by ki_pool + ki_per_s x window, level D; Orchid Blossom Ki gain and the Ki axis of the interval are not modelled), Primal Thorn / Sky Mantle procs, imbue dice on spells (interval axis only), "
                          "summons, cantrip damage (placeholder, Spells.xml has none), SP regeneration sources beyond the stated rate, spell slots, Time Stop, "
                          "Epic Moment, Accelerate travel time (needs captures)"],
           "dps_by_duration": {int(t): r["damage"] / t + C["wsolve"][t].get("proc_dps", 0.0) for t, r in runs.items()}, "model_version": MODEL_VERSION}
    return out


def unholy_avatar_active(build) -> bool:
    """Pale Master Unholy Avatar owned with a Pale Shroud core (Wizard_PaleMaster.tree.xml PaleUnholyAvatar: "bypasses an Undead's natural resistance to
    Negative Energy ... Only works while in a Shroud form" [E text]; a Pale Master who bought it plays in a Shroud form [D]). Same test as
    damage.core.unholy_avatar in the physical damage path."""
    owned = shroud = False
    for e in getattr(build, "enhancements", None) or []:
        if e.get("unresolved"):
            continue
        if e.get("internal") == "PaleUnholyAvatar" or str(e.get("item") or "").endswith("Unholy Avatar"):
            owned = True
        if e.get("tree") == "Pale Master" and "Shroud" in str(e.get("selection") or "") and "Shroud" in str(e.get("item") or ""):
            shroud = True
    return owned and shroud


def _negative_bypass(scenario: dict | None, build) -> dict | None:
    """The scenario with ``damage_params.negative_immunity_bypass`` set from the build (:func:`unholy_avatar_active`) when the target is undead and the
    caller did not set the flag. The first damaging hit that heals before the strip (20-30 s) is not priced [D]."""
    sc = scenario or {}
    t = sc.get("target") or {}
    if build is None or "undead" not in {str(x).strip().lower() for x in (t.get("enemy_types") or ())}:
        return scenario
    dp = dict(sc.get("damage_params") or {})
    if dp.get("negative_immunity_bypass") is not None:
        return scenario
    dp["negative_immunity_bypass"] = unholy_avatar_active(build)
    return dict(sc, damage_params=dp)


def spell_rotation(build, sheet: dict, duration: float | None = None, n_targets: int = 1, *, scenario: dict | None = None,
                   owned: dict | None = None, class_levels: dict | None = None, extra_owned=(), params: dict | None = None,
                   rotation=None, window_s: float | None = None, sp_regen: float | None = None, cantrips: bool | None = None,
                   interval: bool | str = True, _fast: bool = False, _probe: bool = False) -> dict:
    """A rotation of the build (see :func:`_spell_rotation`). A run with a sensitivity interval opens a pricing scope (engine loop 14, no output change): the variants it
    re-solves price an option once when its inputs are equal (the cast-time axes change only the cast times)."""
    with names_scope():
        if interval and not _fast:
            with price_scope():
                return _spell_rotation(build, sheet, duration, n_targets, scenario=scenario, owned=owned, class_levels=class_levels, extra_owned=extra_owned, params=params,
                                       rotation=rotation, window_s=window_s, sp_regen=sp_regen, cantrips=cantrips, interval=interval, _fast=_fast, _probe=_probe)
        return _spell_rotation(build, sheet, duration, n_targets, scenario=scenario, owned=owned, class_levels=class_levels, extra_owned=extra_owned, params=params,
                               rotation=rotation, window_s=window_s, sp_regen=sp_regen, cantrips=cantrips, interval=interval, _fast=_fast, _probe=_probe)


def _spell_rotation(build, sheet: dict, duration: float | None = None, n_targets: int = 1, *, scenario: dict | None = None,
                    owned: dict | None = None, class_levels: dict | None = None, extra_owned=(), params: dict | None = None,
                    rotation=None, window_s: float | None = None, sp_regen: float | None = None, cantrips: bool | None = None,
                    interval: bool | str = True, _fast: bool = False, _probe: bool = False, _win: dict | None = None) -> dict:
    """Sustained spell rotation of a build for its StatSheet (``stats.compute(...)`` result or its ``values``, or a declared-stats dict).

    ``rotation``: a documented rotation (key of data/spells/rotations.json, list of spell names, or dict {set | tiers, burst}); also read from
    params['rotation']. With one, the pool is the listed spells the build owns (the solver still picks the best metamagic / Quicken option and,
    under policy 'set', the best spell among them); without one, the pool is everything the class levels unlock minus rules.json
    not_in_default_rotation (Acid Well). Declared Eldritch Blast dice / shots per second are read from params or from the sheet keys
    ``eb_dice_override`` and ``eb_shots_per_s_override``.

    Returns {"dps", "duration", "n_targets", "spell_dps", "eb_dps", "per_spell": [{spell, casts, dps, share, damage_per_cast, sp_per_cast,
    metas, cl, cooldown_s, projectiles, extra}], "sp": {pool, used, budget, per_s, limited}, "eb", "ambush", "archetypes", "owned", "rotation",
    "assumptions": [{text, level, source}], "unmodelled", "dps_by_duration": {60: ..., 180: ..., duration: ...}}.
    Warlocks add the Eldritch Blast stream on the time the rotation leaves free. `build` may be None when `owned`/`class_levels` are given.

    Round 7 additions (design 2.4): ``window_s`` / ``duration`` the window solved (default: PARAMS / scenario window_s / 60 s; never rescaled from another window),
    ``sp_regen`` the stated regeneration (default: scenario, PARAMS, else 0 below 180 s and ``sp_regen_sustained_per_s`` from 180 s), ``cantrips`` the free filler.
    New result keys: ``window`` {name, window_s, sp_regen, ...}, ``windows`` {"burst": 30 s pool only, "sustained": 180 s stated regen} each with dps and the SP use,
    ``interval`` {dps, lo, hi, evidence, axes: fortification on / off (x0.565 Sorc, x0.506 Wizard in the audit), sustained SP regeneration range, EB shot rate range and imbue
    riders, spells-known list}, ``economy``, ``wellspring``. ``interval=True`` (default) re-prices the same rotation per variant (milliseconds); ``"full"`` re-solves every variant (slow); ``False`` skips; ``_fast`` is internal (variant runs); ``_probe`` (engine loop 18, with ``_fast`` and no interval) returns ``{"dps": ...}`` only when no stacking variant applies
    (the report, the assumptions and the result dict are then never read by a caller that wants the DPS alone); otherwise the full result."""
    if (params or {}).get("known_spells") == "best_legal":
        if build is None:
            raise ValueError("known_spells='best_legal' needs a build (it reads the class levels and slots of the build).\n"
                             "Fix: pass the build, or known_spells=None for the whole class pool.")
        return _best_legal_rule(build, sheet, duration, n_targets, params, dict(scenario=scenario, owned=owned, class_levels=class_levels,
                                extra_owned=extra_owned, rotation=rotation, window_s=window_s, sp_regen=sp_regen, cantrips=cantrips), interval, _fast)
    scenario_arg = scenario
    P = _defaults(params)
    if rotation is not None:
        P["rotation"] = rotation
    R = rules()
    vals = sheet.get("values", sheet)
    T0 = resolve_window(P, scenario, window_s if window_s else duration)
    if build is not None:
        feats = {f.get("name") for f in (getattr(build, "feats", None) or []) if isinstance(f, dict)}
        P["_ws_owned"] = "Wellspring of Power" in feats
        P["_ws_pull"] = any(n.endswith("Pull from the Wellspring") for n in _owned_names(build))
        P["_cdr"], P["_cdr_parts"] = spell_cdr(_owned_names(build), P)
    elif P.get("spell_cooldown_reduction"):
        P["_cdr"], P["_cdr_parts"] = spell_cdr(set(), P)
    if wellspring_active(scenario, P):
        P["_ws_u"] = wellspring_uptime(T0, P)           # the Eldritch Blast stream is priced with the same Wellspring uptime as the spell options (eb_shot)
    cls = dict(class_levels or getattr(build, "class_levels", {}) or {})
    mm = _build_metamagics(build, params, P)
    kn = P["known_spells"]
    kn_partial = None
    if kn == "auto":
        kn = known_spells(build)
        if kn:
            # a list that leaves spell levels empty is an unfinished export (ddobuildhub ec85824c fills level 9 only), not the author's choice:
            # it is used only when it fills every unlocked spell level but one; else the full class pool [D, threshold PARAMS known_spells_missing_levels]
            got, top = known_spells_coverage(build, cls)
            if got and top and len(got & set(range(1, top + 1))) < top - int(P["known_spells_missing_levels"]):
                kn_partial, kn = (sorted(got), top), None
            elif got and max(got) > top:
                # the list is the FINAL build's; a leveling snapshot (fewer class levels) knows other spells on the way [D]
                kn_partial, kn = (sorted(got), top), None
    if P["rotation"] is None and P["build_rotation"] and build is not None and (br := build_rotation(build)):
        P["rotation"], P["rotation_policy"] = br["spec"], br["policy"]
    names = _owned_names(build) if build is not None else set()
    if build is not None:                                       # epic feats as 'Feat: <name>' (tree_mechanics.json rows owned by a feat: Master of X)
        names |= {f"Feat: {f.get('name')}" for f in (getattr(build, "feats", None) or []) if isinstance(f, dict) and f.get("name")}
    P["_cl_elem"] = _cl_elem_bonus(names, build)
    clm = vals.get("caster_level") or {}
    P["_caster_level"] = max((float(x) for x in clm.values()), default=20.0) if isinstance(clm, dict) else float(clm or 20)
    P["_char_level"] = float(getattr(build, "level", 0) or 0) or P["_caster_level"]
    sheet_in = sheet                                            # the caller's sheet: every re-solve (axes, variants, best_legal) starts from it, so the actives are not applied twice
    sheet, act_rows = apply_actives(sheet, names, T0, P)        # tree clickies at their uptime over the window (tree_mechanics.json actives)
    sheet = _harmonic_resonance(sheet, names, P)
    if P.get("_mk"):
        v_ = dict(sheet.get("values", sheet))
        v_["spell_power"] = _scale_all(v_.get("spell_power"), 6.0 * P["_mk"])
        v_["spell_crit_damage"] = _scale_all(v_.get("spell_crit_damage"), 4.0 * P["_mk"])
        sheet = dict(sheet, values=v_) if "values" in sheet else v_
    vals = sheet.get("values", sheet)
    own_all = owned if owned is not None else owned_spells(build, cls, extra_owned, known=kn)
    # the best_legal list is the engine's pick, not a memorised choice: rules.json not_in_default_rotation fillers stay out as in the whole-pool solve
    P["_declared_spells"] = {canonical_spell(k) or k for k in kn} if kn and P.get("_spell_rule") != "best_legal" else set()
    rot = resolve_rotation(P["rotation"], P["rotation_policy"])
    own, rot_report = apply_rotation(own_all, rot, P, R)
    own = dict(own)
    scenario = _negative_bypass(scenario, build)                # undead target: Pale Master Unholy Avatar strips the Negative immunity (shared flag with damage/)
    scenario_in = scenario                                      # the caller's scenario: variants and the interval re-solve from it (the Lunar vulnerability below is not stacked twice)
    if P.get("_mk"):                                            # Master of Knowledge variant (_stack_variants): Arcane Bolt / Blast on cooldown, Mental Honing on the sheet
        for k in KNOWLEDGE_SLAS:
            if k in own:
                own[k] = dict(own[k], must=True)
    if P.get("_lunar"):                                         # Lunar Imbuement variant (see _lunar_variant): the strike is cast on cooldown, the target vulnerable
        for k in LUNAR_STRIKES:
            if k in own:
                own[k] = dict(own[k], must=True)
        t0 = dict((scenario or {}).get("target") or {})
        t0["vuln"] = pooled_vuln(t0.get("vuln"), P["_lunar"] / 100.0)
        scenario = dict(scenario or {}, target=t0)
    ruin_i = _ruin_intensified(build, P)
    amb = _ambush_spec(build, sheet, P, scenario)
    pool = sp_pool(vals, P)
    stated_regen, passive_regen = resolve_regen(vals, P, scenario, T0, sp_regen)
    regen = stated_regen + passive_regen
    use_cantrips = _use_cantrips(P, scenario, cantrips)

    # ---- Eldritch Blast stream: declared overrides, best essence, Soul Eater maintenance, Strickened Form vulnerability, mantles
    has_eb, eb, dice, ess_info, se_spec, scen = _eb_stream(build, sheet, P, R, vals, cls, scenario, n_targets, own)
    alt_shape = P.pop("_eb_alt_shape", None) if not P.get("_eb_shape_pass") else None
    if alt_shape:
        # the table kept the Eldritch Aura (5 s blocking cast, standalone dps): solve it and the best other shape, keep the higher rotation dps (engine loop 104)
        # no ``_win`` here: a run that fills ``_win`` returns {}, and these two runs are read for their DPS (engine loop 148)
        kw = dict(scenario=scenario_arg, owned=owned, class_levels=class_levels, extra_owned=extra_owned, rotation=rotation, window_s=window_s, sp_regen=sp_regen,
                  cantrips=cantrips, interval=False, _fast=True)
        d_aura = _spell_rotation(build, sheet_in, duration, n_targets, params=dict(params or {}, _eb_shape_pass=True), **kw)["dps"]
        d_alt = _spell_rotation(build, sheet_in, duration, n_targets, params=dict(params or {}, eb_shape=alt_shape, _eb_shape_pass=True), **kw)["dps"]
        if d_alt > d_aura:
            return _spell_rotation(build, sheet_in, duration, n_targets, scenario=scenario_arg, owned=owned, class_levels=class_levels, extra_owned=extra_owned,
                                   params=dict(params or {}, eb_shape=alt_shape, _eb_shape_pass=True), rotation=rotation, window_s=window_s, sp_regen=sp_regen,
                                   cantrips=cantrips, interval=interval, _fast=_fast, _probe=_probe, _win=_win)
    opts = build_options(sheet, own, params=P, n_targets=n_targets, scenario=scen, ambush=amb, allowed_metas=mm, ruin_intensified=bool(ruin_i),
                         sp_regen=stated_regen, window_s=T0, cantrips=use_cantrips, names=names)
    econ = dict(opts.economy)
    if has_eb and eb is not None:
        opts.append(_eb_option(eb, P))
        opts.extend(_eb_sla_options(build, sheet, P, R, scen, n_targets, eb, names))
    opts.extend(o for o in P.get("weapon_options") or () if o["spell"] not in own)      # the weapon side of a hybrid build, last (damage.hybrid)
    pool_eff = pool + P["burst_sp"] if pool > 0 else 1e12
    blasting = sum(m["dps_when_blasting"] for m in _mantles(build, sheet, P, vals, scen, eb)) if has_eb and eb is not None else 0.0

    def triggered(plan: dict, Tw: float) -> tuple:
        rows = _window_procs(names, sheet, amb, vals, plan, opts, _option_rows(plan, opts, Tw), Tw, P, scen)
        return sum(pr["dps"] for part in rows for pr in part), (blasting * _blast_share(plan, opts, eb, Tw) if blasting else 0.0)
    solve_at = _make_solve_at(opts, pool_eff, use_cantrips, econ, P, triggered)
    T = T0
    runs: dict = {}
    wins = {T}
    if not _fast:
        wins |= {float(P["burst_window_s"]), 60.0, float(P["sustained_window_s"])}

    def regen_for(Tw: float) -> float:
        return resolve_regen(vals, P, scenario, Tw, sp_regen)[0] + passive_regen
    wsolve: dict = {}
    for Tw in sorted(wins):
        if Tw == T:
            runs[Tw] = solve_at(Tw, regen)
            continue
        # [M] engine loop 90, 2026-12-16: every other window is priced for itself (Wellspring uptime, Eldritch Blast shot mix, clicky uptimes all depend on the window)
        h: dict = {}
        _spell_rotation(build, sheet_in, Tw, n_targets, scenario=scenario_arg, owned=owned, class_levels=class_levels, extra_owned=extra_owned,
                        params=dict(params or {}, _variant_inner=True), rotation=rotation, window_s=Tw, sp_regen=sp_regen, cantrips=cantrips, interval=False, _fast=True, _win=h)
        runs[Tw] = h["run"]
        wsolve[Tw] = h
    wsolve[T] = dict(run=runs[T], solve_at=solve_at, stated=stated_regen, passive=passive_regen,
                     budget=_pool_at(pool_eff, T, econ, P) + _drained(regen, _pool_at(pool_eff, T, econ, P), T, P) * T)
    sol = runs[T]
    per = _option_rows(sol, opts, T)
    # [M] engine loop 134, 2026-12-16: the proc DPS (spellcast, tree, Mage Hand) of each window is priced for that window (T = Tw) and added to its
    # dps_by_duration / burst / sustained figure, so dps == dps_by_duration[T] holds for builds with procs
    procs, tprocs = _window_procs(names, sheet, amb, vals, sol, opts, per, T, P, scen)
    proc_dps = sum(pr["dps"] for pr in procs) + sum(pr["dps"] for pr in tprocs)
    wsolve[T]["proc_dps"] = proc_dps
    if _win is not None:                            # a window re-priced by the caller (see above): hand back its solve, SP budget and proc DPS, nothing else is read
        _win.update(wsolve[T])
        return {}
    mantles = []
    if has_eb and eb is not None:
        mantles = _mantle_rows(per, build, sheet, P, vals, scen, sol, opts, eb, T)
    per.extend(_proc_rows(procs))
    for pr in tprocs:
        per.append({"spell": f"Tree proc: {pr['name']}", "via": "proc", "casts": 0, "dps": pr["dps"], "damage_per_cast": pr["damage"], "sp_per_cast": 0.0,
                    "dmg_per_sp": None, "metas": [], "cl": 0, "cooldown_s": pr["cooldown_s"], "projectiles": 1, "extra": [], "procs": pr["procs"],
                    "triggers": pr.get("triggers") or []})
    per.sort(key=lambda r: -r["dps"])
    dps = sum(r["dps"] for r in per)
    eb_dps = sum(r["dps"] for r in per if r["via"] == "eb")
    spell_dps = dps - eb_dps - sum(r["dps"] for r in per if r["via"] == "weapon")
    for r in per:
        r["share"] = r["dps"] / dps if dps else 0.0
    if _probe and _fast and not interval and (P.get("_variant_inner") or not _stack_variants(names, own, P, T0, scenario_in)):
        return {"dps": dps}                             # a DPS-only re-solve with no stacking variant to try: nothing else of the result is read (engine loop 18)
    ctx = dict(P=P, R=R, vals=vals, T=T, pool=pool, stated_regen=stated_regen, passive_regen=passive_regen, sp_regen=sp_regen, scenario=scenario_in,
                    econ=econ, use_cantrips=use_cantrips, opts=opts, kn=kn, per=per, names=names, rot_report=rot_report, amb=amb, ruin_i=ruin_i,
                    eb=eb, dice=dice, ess_info=ess_info, se_spec=se_spec, mantles=mantles, procs=procs, sol=sol, scen=scen, params=params,
                    build=build, sheet=sheet, sheet_in=sheet_in, n_targets=n_targets, owned=owned, class_levels=class_levels, extra_owned=extra_owned,
                    rotation=rotation, cantrips=cantrips, own=own, mm=mm, proc_dps=proc_dps, has_eb=has_eb, wsolve=wsolve,
                    kn_partial=kn_partial, act_rows=act_rows, tprocs=tprocs)
    A = build_assumptions(ctx)
    ctx.update(dps=dps, eb_dps=eb_dps, spell_dps=spell_dps, own_all=own_all, pool_eff=pool_eff, regen=regen, runs=runs, assumptions=A,
               crit_info=_crit_info(P, scenario))
    ctx["windows_out"], ctx["wname"] = _window_summaries(runs, T, P, wsolve, _fast)
    out = _rotation_result(ctx)
    lv = _lunar_variant(out, own, names, P, build, sheet_in, T0, n_targets, scenario_in, owned, class_levels, extra_owned, params, rotation, sp_regen, cantrips, window_s,
                        interval=interval, _fast=_fast)
    if lv is not None:
        return lv
    if interval and not _fast:
        out["interval"] = _interval(out, interval == "full", ctx)
        if kn and build is not None and P.get("_spell_rule") != "best_legal":
            out["best_legal"] = _best_legal(out, ctx)
    return out


LUNAR_STRIKES = ("Moon Lance", "Gloomspear")
KNOWLEDGE_SLAS = ("Arcane Bolt", "Arcane Blast")


def _avg_stacks(T: float, net_per_s: float, cap: float) -> float:
    """Average stack count over a window of T s of a pile that starts at 0, climbs at ``net_per_s`` and stops at ``cap`` [M arithmetic]."""
    if net_per_s <= 0 or T <= 0:
        return 0.0
    t_cap = cap / net_per_s
    return net_per_s * T / 2.0 if T <= t_cap else (t_cap * cap / 2.0 + (T - t_cap) * cap) / T


def _stack_variants(names: set, own: dict, P: dict, T: float, scenario: dict | None) -> list:
    """Stacking effects a cast feeds and the greedy solver cannot see (a cast that raises every other spell): [(key, value, text, source)].
    * Lunar Imbuement (Magus of the Eclipse): each Moon Lance / Gloomspear hit gives the target 5 Vulnerable stacks (+1 % damage taken each, 20 max, one lost
      per 3 s) [E MagusOfTheEclipse.tree.xml:990-1000]; on its 6 s cooldown the pile reaches 20 and averages 20 - (6 / 3) / 2 = 19 (D: decay read from the text).
    * Master of Knowledge (epic feat): each Arcane Bolt / Arcane Blast cast gives one Mental Honing stack (+6 Universal Spell Power, +4 % Spell Critical Damage,
      15 max, one removed every 6 s) [E Epic.class.xml:3268-3300]; both on cooldown (5 s, 6 s) climb at 1/5 + 1/6 - 1/6 = 0.2 stack/s from 0 (D: decay per
      6 s even while stacking), averaged over max(window, PARAMS mk_horizon_s). Skipped when the scenario already sets the 'Mental Honing' slider."""
    out = []
    if any(n.endswith("Lunar Imbuement") for n in names) and any(k in own for k in LUNAR_STRIKES):
        cd = 6.0
        st = 20.0 - (cd / 3.0) / 2.0 if 5.0 > cd / 3.0 else 2.5
        out.append(("_lunar", st, f"Lunar Imbuement: Moon Lance / Gloomspear cast on its 6 s cooldown keeps the target at about {st:g} Vulnerable stacks (+{st:g} % damage "
                    "taken; 5 per hit, 20 max, one lost per 3 s); the +5 Spell Power for 12 s is not priced", "MagusOfTheEclipse.tree.xml:990-1000"))
    has = [k for k in KNOWLEDGE_SLAS if k in own]
    if "Feat: Master of Knowledge" in names and has and not ((scenario or {}).get("sliders") or {}).get("Mental Honing"):
        gain = sum(1.0 / float(own[k].get("cooldown") or 6.0) for k in has)
        H = max(T, float(P.get("mk_horizon_s") or 0.0))   # D: stack averaging horizon (param mk_horizon_s; 0 = the solver window)
        st = _avg_stacks(H, gain - 1.0 / 6.0, 15.0)
        if st > 0:
            out.append(("_mk", st, f"Master of Knowledge: {' and '.join(has)} cast on cooldown feed Mental Honing, {st:.1f} stacks on average over {H:g} s (+{6 * st:.0f} Universal "
                        f"Spell Power, +{4 * st:.0f} % Spell Critical Damage; 15 max, one removed every 6 s; the horizon is param mk_horizon_s, 0 = the {T:g} s window, and the SP budget stays priced over the window)", "Epic.class.xml:3268-3300"))
    return out


def _lunar_variant(out, own, names, P, build, sheet, T0, n_targets, scenario, owned, class_levels, extra_owned, params, rotation, sp_regen, cantrips, window_s,
                   interval=True, _fast=False):
    """Re-solve with each stacking effect of ``_stack_variants`` (its feeding casts forced on cooldown, the stacks priced) and keep it when it beats the plain
    solve; effects are tried in turn on top of the best result so far. Returns the best variant result, or None when none applies or none wins."""
    if P.get("_variant_inner"):
        return None
    best, bp, notes = out, dict(params or {}), []
    for key, val, text, src in _stack_variants(names, own, P, T0, scenario):
        tp = dict(bp, **{key: val, "_variant_inner": True})
        lv = spell_rotation(build, sheet, T0, n_targets, scenario=scenario, owned=owned, class_levels=class_levels, extra_owned=extra_owned,
                            params=tp, rotation=rotation, sp_regen=sp_regen, cantrips=cantrips, window_s=window_s, interval=False, _fast=True)
        if lv["dps"] > best["dps"]:
            notes.append({"text": f"{text}; without it {best['dps']:,.0f}", "level": "E/D", "source": src})
            best, bp = lv, dict(bp, **{key: val})
        else:
            out["assumptions"].append({"text": f"{text}: forcing it gives {lv['dps']:,.0f}, not above {best['dps']:,.0f}; not used", "level": "D", "source": src})
    if best is out:
        return None
    lv = spell_rotation(build, sheet, T0, n_targets, scenario=scenario, owned=owned, class_levels=class_levels, extra_owned=extra_owned,
                        params=dict(bp, _variant_inner=True), rotation=rotation, sp_regen=sp_regen, cantrips=cantrips, window_s=window_s, interval=interval, _fast=_fast)
    lv["assumptions"].extend(notes)
    lv["stack_variants"] = {k: v for k, v in bp.items() if k in ("_lunar", "_mk")}
    lv["plain_dps"] = out["dps"]
    return lv



def _solve_variant(L: dict, extra: dict, **kw) -> float:
    """DPS of a full re-solve of the rotation context ``L`` with the extra params ``extra`` (and optionally another ``sp_regen``)."""
    T = L["T"]
    pp = dict(L["params"] or {}, **extra)
    r = spell_rotation(L["build"], L["sheet_in"], T, L["n_targets"], scenario=L["scenario"], owned=L["owned"], class_levels=L["class_levels"], extra_owned=L["extra_owned"],
                       params=pp, rotation=L["rotation"], sp_regen=kw.get("sp_regen", L["sp_regen"]), cantrips=L["cantrips"], interval=False, _fast=True, _probe=True)
    return r["dps"]


def _reprice(L: dict, Pv: dict, scen_v: dict | None = None) -> float:
    """DPS of the rotation ``sol`` (same casts) with the parameters ``Pv`` (and the scenario ``scen_v``): options re-priced, EB stream and mantles scaled by the shot ratio;
    the on-spellcast procs are a constant of the variants (their rate does not change)."""
    T, sol, opts = L["T"], L["sol"], L["opts"]
    scen = L["scen"]
    amb_v = _ambush_spec(L["build"], L["sheet"], Pv, L["scenario"])
    ov = build_options(L["sheet"], L["own"], params=Pv, n_targets=L["n_targets"], scenario=scen_v or scen, allowed_metas=L["mm"], ambush=amb_v,
                       ruin_intensified=bool(L["ruin_i"]), sp_regen=L["stated_regen"], window_s=T, cantrips=L["use_cantrips"], names=L["names"],
                       want=frozenset(sol["casts"]))      # only the options the rotation casts are read below (engine loop 18)
    tot = 0.0
    aura = sol.get("aura") or {}
    sla_v = None                    # the Eldritch Blast SLA options, priced again under the variant (engine loop 82): they sit after the EB option, past ``ov``
    for i, n in sol["casts"].items():
        if i >= len(ov) and opts[i]["via"] == "sla" and L["eb"] is not None:
            if sla_v is None:
                sla_v = {o["spell"]: o for o in _eb_sla_options(L["build"], L["sheet"], Pv, L["R"], scen_v or scen, L["n_targets"], L["eb"], L["names"])}
            tot += sla_v.get(opts[i]["spell"], opts[i])["damage"] * n
        elif i < len(ov):
            if i in aura and ov[i].get("aura") and opts[i]["aura"][0]:
                tot += aura[i] * ov[i]["aura"][0] / opts[i]["aura"][0]      # the credited seconds of the rotation, at the re-priced damage per aura second (engine loop 20)
                continue
            tot += ov[i]["damage"] * n
        elif opts[i]["via"] == "weapon":
            tot += opts[i]["damage"] * n
        elif L["eb"] is not None and opts[i]["via"] == "eb":
            tot += opts[i]["damage"] * n * Pv.get("_eb_ratio", 1.0)
    mant = sum(m["dps"] for m in L["mantles"]) * Pv.get("_eb_ratio", 1.0) * T
    return (tot + mant) / T + L["proc_dps"]


def _eb_ratio(L: dict, Pv: dict, scen_v: dict | None = None) -> float:
    """Shot damage ratio variant / default of the chosen EB shape (same dice, same form)."""
    P, scen = L["P"], L["scen"]
    e0 = L["eb"]
    if e0 is None:
        return 1.0
    a0 = eb_shot(L["build"], L["sheet"], params=P, scenario=scen, dice=e0["dice"], essence=e0["essence"], form_pct=e0["form_pct"])["damage"]
    a1 = eb_shot(L["build"], L["sheet"], params=Pv, scenario=scen_v or scen, dice=e0["dice"], essence=e0["essence"], form_pct=e0["form_pct"])["damage"]
    return a1 / a0 if a0 else 1.0


def _axis_fortification(ax: dict, base: dict, full: bool, L: dict) -> None:
    """Axis ``fort_on`` (or ``fort_off`` when fortification already applies): spell crits subject to / free of the target's fortification."""
    P, head = L["P"], base["dps"]
    t_sc = (L["scenario"] or {}).get("target") or {}
    f_rng = t_sc.get("fortification_range")
    if not P["crit_applies_to_fort"]:
        if _target(L["scenario"])["p_fort"] < 1.0 or f_rng:
            Pv = dict(P, crit_applies_to_fort=True)
            sc_v = None
            if f_rng and len(f_rng) == 2:           # the era's fortification bracket of the claim (validate.ERA_FORT_RANGE): the variant prices the HIGH end of it
                ps = L.get("scen") or L["scenario"] or {}          # the priced scenario: it carries the Strickened Form / Lunar Imbuement vulnerability
                sc_v = dict(ps, target=dict(ps.get("target") or t_sc, fortification=float(f_rng[1])))
            Pv["_eb_ratio"] = _eb_ratio(L, Pv, sc_v)
            d = _solve_variant(L, {"crit_applies_to_fort": True}) if (full and sc_v is None) else _reprice(L, Pv, sc_v)
            ax["fort_on"] = {"dps": d, "evidence": "D", "what": "spell crits subject to the target fortification (sensitivity, outside lo / hi)"
                             + (f" (era bracket {f_rng[0]:g}-{f_rng[1]:g}, high end priced)" if sc_v else ""),
                             "method": "re-solved" if (full and sc_v is None) else "re-priced, same rotation"}
        else:
            ax["fort_on"] = {"dps": head, "evidence": "D", "what": "target has no fortification: no effect", "method": "none"}
    else:
        Pv = dict(P, crit_applies_to_fort=False)
        Pv["_eb_ratio"] = _eb_ratio(L, Pv)
        ax["fort_off"] = {"dps": _solve_variant(L, {"crit_applies_to_fort": False}) if full else _reprice(L, Pv), "evidence": "D", "what": "spell crits ignore fortification (sensitivity, outside lo / hi)",
                          "method": "re-solved" if full else "re-priced, same rotation"}


def _axis_eb_rate(ax: dict, base: dict, full: bool, L: dict) -> None:
    """Axes ``eb_rate_hi`` / ``eb_rate_hi_imbue``: the upper Eldritch Blast shot rate (warlocks whose rate is the rules.json default)."""
    P, head = L["P"], base["dps"]
    if L["has_eb"] and P["eb_shots_per_s_override"] is None and L["eb"] is not None and L["eb"].get("shots_src") == "rules":
        lo_r, hi = PARAM_RANGES["eb_shots_per_s"]
        eb_part = sum(r["dps"] for r in base["per_spell"] if r["via"] == "eb")
        others = head - eb_part
        light_extra = not any(r["name"].startswith(("Spiritual", "imbue dice")) for r in L["eb"]["riders"]) and bool(L["eb"]["dice"].get("imbue") or L["vals"].get("imbue_dice"))
        for nm, rate, imb in (("eb_rate_hi", hi, False), ("eb_rate_hi_imbue", hi, True)) if light_extra else (("eb_rate_hi", hi, False),):
            if full:
                d = _solve_variant(L, dict({"eb_shots_per_s": rate}, **({"eb_imbue_light": True} if imb else {})))
            else:
                Pv = dict(P, eb_imbue_light=True) if imb else P
                f = (_eb_ratio(L, Pv) if imb else 1.0) * rate / L["eb"]["shots_per_s"]
                d = others + f * eb_part
            ax[nm] = {"dps": d, "evidence": "D", "what": f"EB {rate:g} shots/s (range {lo_r:g}-{hi:g}, rules.json 1.5 is the low end)" + (" and the declared imbue dice as Light riders" if imb else ""),
                      "method": "re-solved" if full else "EB stream scaled"}


def _axis_spiritual_retribution(ax: dict, L: dict) -> None:
    """Axis ``no_spiritual_retribution``: the declared imbue dice are not Spiritual Retribution riders."""
    P = L["P"]
    if L["eb"] is not None and L["vals"].get("eb_spiritual_retribution") and P["eb_declared_riders"] and not _owns(L["names"], "Spiritual Retribution"):
        Pv = dict(P, eb_declared_riders=False)
        Pv["_eb_ratio"] = _eb_ratio(L, Pv)
        ax["no_spiritual_retribution"] = {"dps": _reprice(L, Pv), "evidence": "D", "what": "the declared imbue dice are not Spiritual Retribution riders (ownership is the author's list, not a build)",
                                          "method": "re-priced, same rotation"}


def _axis_crit_forms(ax: dict, L: dict) -> None:
    """Axes ``crit_form_<form>``: the other spell crit conventions."""
    P = L["P"]
    # spell crit convention: v2 / a / wiki / mit differ by what a crit multiplies (src#maint-notes-spells section 3, crit_study); none is measured in game (level D)
    for form in ("v2", "a", "wiki", "mit"):
        if form == P["spell_crit_form"]:
            continue
        Pv = dict(P, spell_crit_form=form)
        Pv["_eb_ratio"] = _eb_ratio(L, Pv)
        ax[f"crit_form_{form}"] = {"dps": _reprice(L, Pv), "evidence": "D", "what": f"spell crit convention '{form}' instead of '{P['spell_crit_form']}'", "method": "re-priced, same rotation"}


def _axis_debuff(ax: dict, L: dict) -> None:
    """Axes ``debuff_lo`` / ``debuff_hi``: the community range of the debuff multiplier."""
    P = L["P"]
    rng = P["debuff_mult_range"]
    if rng:
        for nm, x in (("debuff_lo", rng[0]), ("debuff_hi", rng[1])):
            Pv = dict(P, debuff_mult=float(x))
            Pv["_eb_ratio"] = _eb_ratio(L, Pv)
            ax[nm] = {"dps": _reprice(L, Pv), "evidence": "D", "what": f"debuff multiplier {x:g} (the claim's stated debuffs, community range {rng[0]:g}-{rng[1]:g})", "method": "re-priced, same rotation"}


def _axis_cast_uptime(ax: dict, L: dict) -> None:
    """Axis ``cast_uptime_lo``: a lower casting uptime (movement, retargeting, buff refresh)."""
    P = L["P"]
    lo_u = PARAM_RANGES["cast_uptime"][0]
    if P["cast_uptime"] > lo_u + 1e-9:
        ax["cast_uptime_lo"] = {"dps": _solve_variant(L, {"cast_uptime": lo_u}), "evidence": "D", "what": f"casting uptime {lo_u:g} instead of {P['cast_uptime']:g}: movement, retargeting and buff refresh "
                                f"(every cast time divided by it; physical engines already pay displaced swings)", "method": "re-solved"}


def _axis_no_weapon(ax: dict, L: dict) -> None:
    """Axis ``no_weapon`` of a hybrid build: the fight is spent on spells only (the headline weaves weapon swings where they pay)."""
    only = L["sol"].get("spells_only_dps")
    if only:
        ax["no_weapon"] = {"dps": only, "evidence": "D", "what": "spells only: no weapon swing and no special weapon attack between the casts", "method": "solved without the weapon options"}


def _axis_cast_s(ax: dict, L: dict) -> None:
    """Axes ``cast_s_lo`` / ``cast_s_hi`` (the class cast time is a D assumption: no capture in the repo) and ``sla_cast_0_5`` (spell-like abilities cast in 0.5 s).
    No headline change: the number is shown as an interval only until a combat-log capture exists."""
    lo, hi = PARAM_RANGES["cast_s"]
    for nm, x in (("cast_s_lo", lo), ("cast_s_hi", hi)):
        ax[nm] = {"dps": _solve_variant(L, {"cast_s": x}), "evidence": "D", "what": f"base cast time {x:g} s instead of {L['P']['cast_s']:g} s (no capture of the class cast times)", "method": "re-solved"}
    ax["sla_cast_0_5"] = {"dps": _solve_variant(L, {"cast_class_s": dict((L["params"] or {}).get("cast_class_s") or {}, instant_sla=0.5)}), "evidence": "D",
                          "what": "spell-like abilities cast in 0.5 s (headline: the rules.json class time)", "method": "re-solved"}


def _axis_inevitable(ax: dict, L: dict) -> None:
    """Axis ``inevitable_refresh``: a new Inevitable proc refreshes the running DoT instead of stacking with it (headline = stacking)."""
    if L["P"].get("inevitable_dot", "stack") == "stack" and any(pr.get("hits", 1) > 1 for pr in L.get("tprocs") or []):
        ax["inevitable_refresh"] = {"dps": _solve_variant(L, {"inevitable_dot": "refresh"}), "evidence": "D", "method": "re-solved",
                                    "what": "an Inevitable proc refreshes the running DoT instead of stacking (ticks per proc = 1 + spacing / tick)"}


def _axis_item_effects(ax: dict, base: dict, L: dict) -> None:
    """Axis ``item_effects_off``: the stacking item effects whose tick is not measured (``itemdamage`` ``open``) deal nothing, the low end
    their weapon side takes too; the swings of a hybrid build lose theirs as well (``open_dps`` of the option)."""
    dps = sum(pr["dps"] for pr in base.get("spellcast_procs") or [] if (itemdamage.EFFECTS.get(pr.get("effect")) or {}).get("open"))
    swings = next((o for o in L["P"].get("weapon_options") or () if o.get("open_dps")), None)
    if swings and base.get("duration"):
        dps += swings["open_dps"] * _swing_share(base["per_spell"], base["duration"])
    if dps > 0:
        ax["item_effects_off"] = {"dps": base["dps"] - dps, "evidence": "D", "method": "re-priced", "what": "item effects that deal damage over time counted as nothing (how often they tick is not measured)"}


def _axis_master_x(ax: dict, L: dict) -> None:
    """Axis ``master_x_per_target``: Master of X riders land on every target of an area cast instead of once per cast (headline = once per cast)."""
    if L["n_targets"] > 1 and not L["P"].get("master_x_per_target", False) and any(
            str(x.get("name", "")).startswith("Master of") for p in L.get("per") or [] for x in p.get("extra") or []):
        ax["master_x_per_target"] = {"dps": _solve_variant(L, {"master_x_per_target": True}), "evidence": "D", "method": "re-solved",
                                     "what": "Master of X riders on every target of an area cast ('once per cast' read per target)"}


def _axis_windows(ax: dict, base: dict, L: dict) -> None:
    """Axes ``window_burst`` / ``window_sustained``: the other windows, when the claim states none."""
    P, T = L["P"], L["T"]
    if not P["window_stated"] and base.get("windows"):
        mant_dps = sum(m["dps"] for m in L["mantles"])
        for nm, key in (("window_burst", "burst"), ("window_sustained", "sustained")):
            w = (base.get("windows") or {}).get(key)
            if w and abs(w["window_s"] - T) > 1e-9:
                ax[nm] = {"dps": w["dps"] + mant_dps, "evidence": "D", "what": f"{key} window {w['window_s']:g} s instead of {T:g} s (the claim states none)",
                          "method": "solved for that window"}


def _axis_regen_and_known(ax: dict, base: dict, full: bool, L: dict) -> None:
    """Axes ``sp_regen_lo`` / ``sp_regen_hi`` and ``known_spells`` (full mode only)."""
    P = L["P"]
    if full and base["window_s"] >= P["sustained_window_s"] - 1e-9 and L["sp_regen"] is None and not (L["scenario"] or {}).get("sp_regen") and not P["sp_regen_per_s"]:
        lo_, hi_ = PARAM_RANGES["sp_regen_sustained_per_s"]
        ax["sp_regen_lo"] = {"dps": _solve_variant(L, {}, sp_regen=lo_), "evidence": "D", "what": f"sustained regeneration {lo_:g}/s", "method": "re-solved"}
        ax["sp_regen_hi"] = {"dps": _solve_variant(L, {}, sp_regen=hi_), "evidence": "D", "what": f"sustained regeneration {hi_:g}/s", "method": "re-solved"}
    if full and L["kn"] and P["known_spells"] == "auto" and L["build"] is not None:
        ax["known_spells"] = {"dps": _solve_variant(L, {"known_spells": None}), "evidence": "D", "what": "every class spell instead of the spells listed in the build", "method": "re-solved"}


def _slot_capped_list(build, cls: dict, extra_owned, per_spell: list) -> tuple:
    """(spells kept, capped levels) of a whole-class-pool solve: per class and spell level, the class spells ranked by their DPS in ``per_spell``, cut to
    the class's slots (data/spells/spell_slots.json, Builder class files [E]). Free spells (Cure / Inflict families) and SLAs are outside the budget."""
    own = owned_spells(build, cls, extra_owned, known=None)
    by_spell: dict = {}
    for r in per_spell:
        by_spell[r["spell"]] = by_spell.get(r["spell"], 0.0) + float(r.get("dps") or 0.0)
    keep, capped = [], []
    groups: dict = {}
    for k, v in own.items():
        if v.get("via") == "class" and not v.get("free") and int(v.get("level") or 0) > 0:
            groups.setdefault((v["class"], int(v["level"])), []).append(k)
    for (c, lv), names_ in sorted(groups.items()):
        slots = spell_slots(c, int(cls.get(c, 0)))
        cap = slots[lv - 1] if 0 < lv <= len(slots) else len(names_)
        ranked = sorted(names_, key=lambda n: -by_spell.get(n, 0.0))
        used = [n for n in ranked if by_spell.get(n, 0.0) > 0]
        if len(used) > cap:
            capped.append(f"{c} {lv}: {len(used)} > {cap}")
        keep.extend(ranked[:cap])
    return keep, capped


def _best_legal_rule(build, sheet: dict, duration, n_targets: int, params: dict, kw: dict, interval, _fast: bool) -> dict:
    """``known_spells='best_legal'``: one spell rule for every build, whatever its file declares (a ranking across builds). The build's own ``## Spells``
    list, ``## Rotation`` and documented rotation are ignored; the pool is the whole class pool solved once, cut to the class's spell slots by
    :func:`_slot_capped_list`, then solved again on that legal list [E slots / D selection: the order of the first solve picks the spells]. An explicit
    ``rotation`` argument or ``params['rotation']`` still applies. Adds ``spell_rule`` {rule, spells, capped, evidence} to the result."""
    cls = dict(kw.get("class_levels") or getattr(build, "class_levels", {}) or {})
    base = dict(params, known_spells=None, build_rotation=False)
    full = spell_rotation(build, sheet, duration, n_targets, params=base, interval=False, _fast=True, **kw)
    keep, capped = _slot_capped_list(build, cls, kw.get("extra_owned"), full["per_spell"])
    # an empty list (no class spell) would read as 'no list' (the whole pool uncapped): the whole-pool solve is then the answer
    out = spell_rotation(build, sheet, duration, n_targets, params=dict(base, known_spells=keep or None, _spell_rule="best_legal"), interval=interval, _fast=_fast, **kw)
    out["spell_rule"] = {"rule": "best_legal", "spells": sorted({r["spell"] for r in out["per_spell"] if r.get("via") == "class"}), "capped": capped,
                         "evidence": "E slots / D selection"}
    out.setdefault("assumptions", []).append({"text": "spell rule 'best_legal': the build's own spell list and rotation are ignored; the whole class pool is cut to "
                                              "the class's spell slots by damage (" + ("; ".join(capped) if capped else "no slot cap binds") + ")",
                                              "level": "D", "source": "spells.rotation._best_legal_rule"})
    return out


def _best_legal(out: dict, L: dict) -> dict:
    """The as-played / best-legal pair (audit findings spell-slots-unconstrained and greedy-nonmonotone): the headline is the build as played (its own
    spell list and rotation); ``best_legal`` re-solves on the whole class pool, then keeps per class and spell level only the spells that fill the
    class's slots (data/spells/spell_slots.json, Builder class files [E]) by their damage in that solve, and solves again on that legal list [D: the
    order of the first solve picks the spells]. Free spells (Cure / Inflict families) and SLAs are outside the budget. Returns {dps, as_played, gap,
    spells, capped}."""
    build, cls = L["build"], dict(L["class_levels"] or getattr(L["build"], "class_levels", {}) or {})
    base = dict(L["params"] or {}, known_spells=None, rotation=None)
    kw = dict(scenario=L["scenario"], owned=L["owned"], class_levels=L["class_levels"], extra_owned=L["extra_owned"], sp_regen=L["sp_regen"], cantrips=L["cantrips"],
              interval=False, _fast=True)
    full = spell_rotation(build, L["sheet_in"], L["T"], L["n_targets"], params=base, **kw)
    keep, capped = _slot_capped_list(build, cls, L["extra_owned"], full["per_spell"])
    if not capped:
        dps, src = full["dps"], full
    else:
        src = spell_rotation(build, L["sheet_in"], L["T"], L["n_targets"], params=dict(base, known_spells=keep), **kw)
        dps = src["dps"]
    return {"dps": dps, "as_played": out["dps"], "gap": (dps / out["dps"] - 1.0) if out["dps"] else None, "capped": capped,
            "spells": sorted({r["spell"] for r in src["per_spell"] if r.get("via") == "class"}), "evidence": "E slots / D selection",
            "what": "whole class pool within the class's spell slots (best legal) vs the build's own list and rotation (as played)"}


def _axis_mrr(ax: dict, L: dict) -> None:
    """Axis ``target_mrr_hi``: a target with Magical Resistance Rating (PARAMS mrr_axis, D 60) when the build's choice depends on MRR being 0: an Utterdark
    (Evil, reduced by MRR) Eldritch Blast against Force (not reduced) [M: wiki Eldritch Blast essences; boss MRR not stated, range 0-100]. Re-solved, so the
    essence is chosen again at that MRR."""
    if L["eb"] is None or (L.get("ess_info") or {}).get("essence") != "Utterdark" or L["build"] is None:
        return
    mrr = float(L["P"]["mrr_axis"])
    t0 = dict((L["scenario"] or {}).get("target") or {})
    if float(t0.get("mrr") or 0.0) >= mrr:
        return
    sv = dict(L["scenario"] or {}, target=dict(t0, mrr=mrr))
    r = spell_rotation(L["build"], L["sheet_in"], L["T"], L["n_targets"], scenario=sv, owned=L["owned"], class_levels=L["class_levels"], extra_owned=L["extra_owned"],
                       params=L["params"], rotation=L["rotation"], sp_regen=L["sp_regen"], cantrips=L["cantrips"], interval=False, _fast=True)
    ax["target_mrr_hi"] = {"dps": r["dps"], "evidence": "D", "what": f"target MRR {mrr:g} instead of {float(t0.get('mrr') or 0):g}: Utterdark (Evil) loses to MRR, Force does not "
                           f"(essence re-chosen: {(r.get('eb') or {}).get('essence') or r.get('essence')})", "method": "re-solved"}


def _axis_attune_chance(ax: dict, base: dict, L: dict) -> None:
    """Axis ``attune_chance_lo``: Attune the Arcane at the XML stance text's 25 % per matching cast (PARAM_RANGES attune_chance) with the renewal-rate proc count
    instead of 'always' (headline: the enhancement text, chance 1.0). Only for an owner whose attune_chance is not set. Re-priced: the procs do not move the rotation."""
    P = L["P"]
    cur = [pr for pr in L.get("tprocs") or [] if pr["name"].startswith("Attune the Arcane")]
    if not cur or P.get("attune_chance") is not None:
        return
    lo = PARAM_RANGES["attune_chance"][0]
    new = tree_proc_rows(L["names"], L["per"], dict(tables()[0]), L["sheet"], L["T"], dict(P, attune_chance=lo), L["scen"], P["_char_level"])
    d = base["dps"] - sum(pr["dps"] for pr in cur) + sum(pr["dps"] for pr in new if pr["name"].startswith("Attune the Arcane"))
    ax["attune_chance_lo"] = {"dps": d, "evidence": "D", "method": "re-priced, same rotation",
                              "what": f"Attune the Arcane procs on {lo:.0%} of the matching casts (XML stance text) with the 5 s cooldown wait counted, instead of every cast (enhancement text)"}


def _axis_unsourced_cooldown(ax: dict, L: dict) -> None:
    """Axis ``unsourced_cooldown_hi``: the spells flagged 'cooldown unsourced' get a cooldown of PARAM_RANGES unsourced_cooldown_s (high end), re-solved."""
    if L["P"].get("unsourced_cooldown_s") or not unsourced_cooldown_spells(L):
        return
    hi = PARAM_RANGES["unsourced_cooldown_s"][1]
    ax["unsourced_cooldown_hi"] = {"dps": _solve_variant(L, {"unsourced_cooldown_s": hi}), "evidence": "D", "method": "re-solved",
                                   "what": f"spells with no cooldown source ({', '.join(n for n, _c, _s in unsourced_cooldown_spells(L)[:3])}) get a {hi:g} s cooldown instead of casting back to back"}


_SENSITIVITY_AXES = ("fort_on", "fort_off")      # level D sensitivities: shown, never part of the caster interval


def _interval(base: dict, full: bool, L: dict) -> dict:
    """Interval of the headline DPS over the D hypotheses that move a caster number (design 1.2 C, 2.4 Q8). The headline is the default choice (fortification off for
    spell crits, EB 1.5 shots/s, no known-spells list); every axis changes ONE hypothesis. Axes:
    * ``fort_on``: ``crit_applies_to_fort`` True (spell crits lose the target's fortification like weapon crits): x0.565 Sorc / x0.506 Wizard in the audit. No source
      says spell crits pay fortification, so it is a level D SENSITIVITY: reported under ``sensitivities`` and kept OUT of lo / hi (lead decision, as-played b9e01fc);
    * ``eb_rate_hi`` (warlocks, rate not declared): 3.1 shots/s and imbue dice as Light riders (upper edge of the community-author-22 claim), evidence D;
    * ``sp_regen_lo`` / ``sp_regen_hi`` (window >= 180 s, regeneration not stated) and ``known_spells`` (the build lists its spells): ``full`` mode only.
    Default (fast) mode re-prices the SAME rotation (same cast counts) with the variant and scales the EB stream, so it costs a few milliseconds and no new solve; ``full``
    re-solves every variant (slower, exact for the variant). lo = min over the headline and the axes, hi = max; not a confidence interval."""
    head = base["dps"]
    ax: dict = {}
    _axis_fortification(ax, base, full, L)
    _axis_eb_rate(ax, base, full, L)
    _axis_spiritual_retribution(ax, L)
    _axis_crit_forms(ax, L)
    _axis_debuff(ax, L)
    _axis_cast_uptime(ax, L)
    _axis_no_weapon(ax, L)
    _axis_cast_s(ax, L)
    _axis_inevitable(ax, L)
    _axis_item_effects(ax, base, L)
    _axis_master_x(ax, L)
    _axis_windows(ax, base, L)
    _axis_regen_and_known(ax, base, full, L)
    _axis_mrr(ax, L)
    if L["P"].get("fidelity_axes"):                    # caster fidelity axes (PARAMS fidelity_axes, on by default since 2026-12-07.2)
        _axis_attune_chance(ax, base, L)
        _axis_unsourced_cooldown(ax, L)
    sens = {k: ax[k] for k in _SENSITIVITY_AXES if k in ax}
    pts = [head] + [v["dps"] for k, v in ax.items() if k not in sens]
    return {"dps": head, "lo": min(pts), "hi": max(pts), "evidence": "D", "axes": ax, "sensitivities": sens, "mode": "full" if full else "fast",
            "fort_on_off": {"off": head, "on": ax.get("fort_on", {}).get("dps", head), "ratio": (ax["fort_on"]["dps"] / head) if "fort_on" in ax and head else 1.0},
            "note": "headline = default hypotheses; lo / hi = one-at-a-time extremes of the D axes (PARAM_RANGES), not a confidence interval"}



def windows(build, sheet: dict, *, scenario: dict | None = None, n_targets: int = 1, params: dict | None = None, rotation=None, **kw) -> dict:
    """Burst (30 s, pool only) and sustained (180 s, stated regeneration) DPS of a build side by side (design 2.4 Q1). Each window is solved for itself, never rescaled
    from the other. Returns {"burst": {...}, "sustained": {...}, "ratio": sustained / burst, "regen_range": [lo, hi, dps_lo, dps_hi]} (the regeneration range of
    ``PARAM_RANGES['sp_regen_sustained_per_s']`` is solved in the sustained window)."""
    P = _defaults(params)
    out = {}
    for nm, T in (("burst", P["burst_window_s"]), ("sustained", P["sustained_window_s"])):
        r = spell_rotation(build, sheet, T, n_targets, scenario=scenario, params=params, rotation=rotation, interval=False, _fast=True, **kw)
        out[nm] = {"window_s": T, "dps": r["dps"], "sp_regen": r["window"]["sp_regen"], "sp": r["sp"]}
    lo, hi = PARAM_RANGES["sp_regen_sustained_per_s"]
    d = [spell_rotation(build, sheet, P["sustained_window_s"], n_targets, scenario=scenario, params=params, rotation=rotation, sp_regen=x, interval=False, _fast=True, **kw)["dps"]
         for x in (lo, hi)]
    out["regen_range"] = [lo, hi, d[0], d[1]]
    out["ratio"] = out["sustained"]["dps"] / out["burst"]["dps"] if out["burst"]["dps"] else 0.0
    return out


def sensitivity(build, sheet: dict, *, duration: float | None = None, scenario: dict | None = None, n_targets: int = 1, params: dict | None = None, rotation=None, **kw) -> dict:
    """One-at-a-time sweep of the D parameters of ``PARAM_RANGES`` plus the cast-time set (0.75 / 1.0 / 1.5 / 2.0 s, design Q2): {param: {value: dps}} at the same window.
    Applicable axes only (EB rate for warlocks, regeneration for windows >= 180 s)."""
    out = {}
    base = spell_rotation(build, sheet, duration, n_targets, scenario=scenario, params=params, rotation=rotation, interval=False, _fast=True, **kw)
    T = base["window_s"]

    def run(**extra):
        return spell_rotation(build, sheet, T, n_targets, scenario=scenario, params=dict(params or {}, **extra), rotation=rotation, interval=False, _fast=True, **kw)["dps"]
    out["cast_s"] = {v: run(cast_s=v) for v in rules()["cast_time"]["sensitivity_s"]}
    if base["eb"] is not None:
        out["eb_shots_per_s"] = {v: run(eb_shots_per_s=v) for v in (PARAM_RANGES["eb_shots_per_s"][0], 2.0, PARAM_RANGES["eb_shots_per_s"][1])}
    out["sp_regen"] = {v: spell_rotation(build, sheet, T, n_targets, scenario=scenario, params=params, rotation=rotation, sp_regen=v, interval=False, _fast=True, **kw)["dps"]
                       for v in (0.0, *PARAM_RANGES["sp_regen_sustained_per_s"], 15.0)}
    out["debuff_mult"] = {v: run(debuff_mult=v) for v in PARAM_RANGES["debuff_mult"]}
    out["_base"] = {"window_s": T, "dps": base["dps"]}
    return out
