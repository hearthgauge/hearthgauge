"""Survie : PV effectifs, marge Reaper, skull tenu (intervalle) et garde-fous de viabilité.

Formules : src#maint-synthese §5.2 (EHP), §5.4 (skull tenu), §5.5 (garde-fous) et
src#maint-formules-defense §5. Les tables Reaper viennent de ddoengine.reaper (wiki U81.4).

    mit_phys = (1-d)(1-pConc)(1-pInc) * pAC * 100/(100+PRR) * crit(s)
    mit_mix  = phi*mit_phys + (1-phi)*100/(100+MRR_eff)
    EHP0(s)  = (HP+PVt) / (T(s) * mit_mix)
    margin(s)= HP_eff(s) * DMG_ctx(s) * dps_idx / (T(s) * mit_mix)
    S*       = max{s : margin(s) >= theta}      theta calibré sur un ancrage (calibrate)

Unités : dodge, concealment, incorporeality, fortification, healing_amp et fort_bypass sont en
POURCENTS (40 = 40 %), comme dans StatSheet et data/anchors.json. L'échelle de ``dps_idx`` doit
être la même à la calibration et à l'évaluation (voir src#maint-notes-survival).
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from . import reaper

ROOT = Path(__file__).resolve().parent.parent
#: Public anchor file read by the engine (data/anchors.json, REPO-9): same entry layout as the private benchmarks file, minus handles, URLs,
#: names and notes; every entry carries a ``source_id`` of data/sources.json and an opaque ``unit`` (one per author, rule 1.4).
BENCH = ROOT / "data" / "anchors.json"
#: Private source of the anchors (forum handles, URLs, French notes); never exported. ``write_anchors`` derives ``BENCH`` from it.
BENCH_SOURCE = ROOT / "data" / "benchmarks.json"
SOURCES_PATH = ROOT / "data" / "sources.json"
#: Fields of a benchmark entry the engine reads; everything else stays in the private file.
ANCHOR_FIELDS = ("id", "anchor", "calibrate", "engine", "gear_tier", "era", "stats", "claims", "dps_abs")

CONTEXTS = ("solo_current", "solo_old", "group")
CONTENTS = ("quests", "raids")
SKULLS = reaper.SKULLS
_EPS = 1e-9

# Paramètres du modèle, hors seuils theta. Chaque ligne : valeur, niveau de preuve, source, date.
_BASE_PARAMS = {
    "phi": 0.6,                    # [C] part physique des dégâts reçus ; heuristique ddoeval, plage 0,5-0,8 (formules-defense §5.4), 05/11/2026
    "phi_grid": (0.5, 0.6, 0.8),   # [C] balayage de l'intervalle de skull (synthese §5.4)
    "p_crit": 0.125,               # [D] probabilité de crit d'un monstre ; 0,125 x (3-1) = pénalité max 1,25 de ddoeval, 05/11/2026
    "mult_crit": 3.0,              # [D] multiplicateur de crit des monstres, plage 2-3, 05/11/2026
    "bypass_mob": 210.0,           # [D] bypass de fortification des monstres, déduit du seuil 310 % (synthese §2.2 n°19), 05/11/2026
    "ac_mob_attack": None,         # [D] bonus d'attaque des monstres ; None = pAC désactivé (A_mob inconnu, formules-defense §5.5)
    "ac_bounds": (0.05, 0.95),     # [D] bornes du jet d'AC (supposées, formules-defense §1)
    "fight_s": 30.0,               # [D] durée nominale « en combat » pour convertir l'autosoin en PV (synthese §5.4)
    "defaults_missing": {"dodge": 25.0, "fortification": 300.0},   # [D] si la feuille ne les donne pas (ddoeval.complete), 05/11/2026
    "theta_tolerance_skulls": 1,   # [C] tolérance des claims de joueurs : 1-2 morts (formules-defense §5.6)
    "role": None,                  # rôle pour les garde-fous : melee|caster|tank|ranged ; None = melee
}
PARAM_RANGES = {"phi": (0.5, 0.8), "p_crit": (0.05, 0.125), "mult_crit": (2.0, 3.0), "bypass_mob": (100.0, 250.0),
                "fight_s": (20.0, 45.0)}
PARAM_LEVELS = {"phi": "C", "p_crit": "D", "mult_crit": "D", "bypass_mob": "D", "ac_mob_attack": "D",
                "ac_bounds": "D", "fight_s": "D", "defaults_missing": "D", "theta": "C",
                "theta_tolerance_skulls": "C"}
_MODEL_KEYS = ("p_crit", "mult_crit", "bypass_mob", "ac_mob_attack", "ac_bounds", "fight_s", "defaults_missing",
               "theta_tolerance_skulls")

#: Opaque public ids (data/anchors.json). The id-to-author map lives only in the private data/benchmarks.json (``anchor_id`` field).
CALIBRATION_ANCHOR = "anchor-01"   # the single melee calibration anchor (a Ravager Dragon Lord)
TANK_ANCHORS = ("anchor-04", "anchor-05")   # the two anchored tank builds

# Ancrage embarqué (copie de data/anchors.json, 23/08/2026). dps_idx = indice ddoeval.dps_index de
# ce build (Place melee-snb 45 x DPS_rel 1,0) mesuré le 05/11/2026 : [D] tant que damage.relative n'a pas
# remplacé ddoeval ; à recalibrer avec calibrate() dès que l'échelle de damage.py est fixée.
DEFAULT_ANCHORS = [{
    "id": CALIBRATION_ANCHOR, "anchor": True, "date": "2026-08-23", "dps_idx": 45.0,
    "stats": {"level": 36, "hp": 4900, "prr": 343, "mrr": 164, "mrr_cap": 0, "dodge": 31, "ac": 313,
              "fortification": 377, "melee_power": 358, "doublestrike": 97, "fort_bypass": 122},
    "claims": {"solo_current": 6, "solo_old": 8, "group": 10},
}]
DEFAULT_DPS_IDX = {CALIBRATION_ANCHOR: 45.0}


# --------------------------------------------------------------------------- entrées
def _num(v, default=0.0) -> float:
    """Nombre, ou `default` si v est None / non numérique."""
    ok = isinstance(v, (int, float)) and not isinstance(v, bool)
    return float(v) if ok else float(default)


def _pick(v: dict, key: str, default: float, assumed: list) -> float:
    """Lit un nombre de la feuille ; sinon `default`, en le notant dans `assumed`."""
    if isinstance(v.get(key), (int, float)):
        return float(v[key])
    assumed.append(f"{key} absent de la feuille : {default:g} supposé [D]")
    return float(default)


def _armor_cap(v: dict):
    """Cap de MRR : mrr_cap de la feuille quand la clé est présente (None/0 = aucun cap, stance moyenne/lourde), sinon 50 (tissu) / 100 (léger) selon armor_type."""
    if "mrr_cap" in v:
        return v["mrr_cap"]
    return {"cloth": 50, "robe": 50, "light": 100}.get(v.get("armor_type"))


def _effective_mrr(v: dict, assumed: list) -> float:
    """mrr_eff de la feuille, sinon MRR plafonné par le cap de l'armure."""
    if isinstance(v.get("mrr_eff"), (int, float)):
        return float(v["mrr_eff"])
    mrr, cap = _pick(v, "mrr", 0.0, assumed), _armor_cap(v)
    if cap and "mrr_cap" not in v:
        assumed.append(f"mrr_cap absent : cap {cap} déduit du type d'armure {v.get('armor_type')!r} [M]")
    return min(mrr, float(cap)) if cap else mrr


def _effective_dodge(v: dict, defaults: dict, assumed: list) -> float:
    """Dodge permanent (dodge_eff, ou dodge plafonné par dodge_cap) + dodge temporaire hors cap, plafond dur 95."""
    if isinstance(v.get("dodge_eff"), (int, float)):
        perm = float(v["dodge_eff"])
    else:
        perm = _pick(v, "dodge", defaults["dodge"], assumed)
        if v.get("dodge_cap"):
            perm = min(perm, float(v["dodge_cap"]))
    return min(95.0, perm + _num(v.get("dodge_temp")))


def read_inputs(sheet: dict, params: dict) -> dict:
    """Extrait de la feuille (ou d'un dict de valeurs) les grandeurs défensives, en pourcents."""
    v = sheet.get("values", sheet)
    if not isinstance(v.get("hp"), (int, float)):
        raise ValueError("la feuille n'a pas de PV (values['hp'])")
    dflt, assumed = params["defaults_missing"], []
    return {"hp": float(v["hp"]), "temp_hp": _num(v.get("temp_hp")), "prr": _pick(v, "prr", 0.0, assumed),
            "mrr": _effective_mrr(v, assumed), "dodge": _effective_dodge(v, dflt, assumed),
            "fort": _pick(v, "fortification", dflt["fortification"], assumed),
            "conc": _num(v.get("concealment")), "inc": _num(v.get("incorporeality")), "ac": v.get("ac"),
            "self_heal": _num(v.get("self_heal")), "hamp": _num(v.get("healing_amp")), "assumed": assumed}


# --------------------------------------------------------------------------- mitigation
def p_hit_ac(ac: float, attack: float, bounds=(0.05, 0.95)) -> float:
    """Chance d'être touché au jet d'AC : (attaque + 10,5) / (2 AC), bornée (formules-defense §1) [M, bornes D]."""
    if not ac or ac <= 0:
        return bounds[1]
    return min(bounds[1], max(bounds[0], (attack + 10.5) / (2 * ac)))


def crit_factor(fort: float, p: dict) -> float:
    """1 + p_crit (1-neg) (mult_crit-1), neg = clamp((Fort - bypass_mob)/100, 0, 1) [C]."""
    neg = min(1.0, max(0.0, (fort - p["bypass_mob"]) / 100))
    return 1 + p["p_crit"] * (1 - neg) * (p["mult_crit"] - 1)


def _mit_parts(inp: dict, s: int, p: dict) -> tuple:
    """phi-independent part of ``mitigation`` at skull s: ``(phys, m_mrr, crit, p_conc, p_inc, m_prr, p_ac)``."""
    p_conc = max(0.0, inp["conc"] - reaper.conc_bypass(s)) / 100
    p_inc = max(0.0, inp["inc"] - reaper.inc_bypass(s)) / 100
    m_prr = 100 / (100 + max(inp["prr"], 0.0))     # PRR négatif : formule non documentée, traité comme 0
    m_mrr = 100 / (100 + max(inp["mrr"], 0.0))
    p_ac = 1.0
    if p.get("ac_mob_attack") is not None and isinstance(inp.get("ac"), (int, float)):
        p_ac = p_hit_ac(inp["ac"], p["ac_mob_attack"], p["ac_bounds"])
    crit = crit_factor(inp["fort"], p)
    phys = (1 - inp["dodge"] / 100) * (1 - p_conc) * (1 - p_inc) * p_ac * m_prr * crit
    return phys, m_mrr, crit, p_conc, p_inc, m_prr, p_ac


def _mit_dict(parts: tuple, phi: float) -> dict:
    """The ``mitigation`` dict of the parts of ``_mit_parts`` at ``phi`` (a fresh dict each call)."""
    phys, m_mrr, crit, p_conc, p_inc, m_prr, p_ac = parts
    return {"phys": phys, "mag": m_mrr, "mix": phi * phys + (1 - phi) * m_mrr, "crit": crit,
            "p_conc": p_conc, "p_inc": p_inc, "m_prr": m_prr, "m_mrr": m_mrr, "p_ac": p_ac}


def mitigation(inp: dict, s: int, phi: float, p: dict) -> dict:
    """Facteurs de mitigation au skull s : phys, mag (mMRR), mix, et leurs composantes."""
    return _mit_dict(_mit_parts(inp, s, p), phi)


def _all_parts(inp: dict, p: dict) -> dict:
    """``_mit_parts`` of every skull, computed once per call (they do not depend on phi, content or dps)."""
    return {s: _mit_parts(inp, s, p) for s in SKULLS}


def ehp_tables(inp: dict, p: dict, phi: float | None = None, parts: dict | None = None) -> tuple[dict, dict, dict]:
    """(EHP0, EHP physique, EHP magique) par skull, en PV de dégâts bruts R0 encaissés."""
    phi = p["phi"] if phi is None else phi
    parts = parts or _all_parts(inp, p)
    hp_tot = inp["hp"] + inp["temp_hp"]
    mix, phys, mag = {}, {}, {}
    for s in SKULLS:
        m, t = _mit_dict(parts[s], phi), reaper.dmg_taken(s)
        mix[s], phys[s], mag[s] = (_div_or_inf(hp_tot, t * m["mix"]), _div_or_inf(hp_tot, t * m["phys"]),
                                   _div_or_inf(hp_tot, t * m["mag"]))
    return mix, phys, mag


def _margin_base(inp: dict, content: str, dps_idx: float, fight_s: float, parts: dict) -> list:
    """Per skull ``(s, numerator, dmg_taken, phys, mag)`` of ``margins``: none of them depends on phi."""
    out = []
    dps = max(dps_idx, 0.0)
    for s in SKULLS:
        heal = fight_s * inp["self_heal"] * reaper.self_heal_combat(s) * (100 + inp["hamp"]) / 100
        hp_eff = inp["hp"] + inp["temp_hp"] + heal
        out.append((s, hp_eff * reaper.dmg_dealt(s, content) * dps, reaper.dmg_taken(s), parts[s][0], parts[s][1]))
    return out


def _margins_at(base: list, phi: float) -> dict:
    """``margins`` at one phi from ``_margin_base`` (same operations, same order: bit-identical)."""
    return {s: num / (dt * (phi * phys + (1 - phi) * mag)) for s, num, dt, phys, mag in base}


def margins(inp: dict, content: str, dps_idx: float, phi: float, p: dict, fight_s: float) -> dict:
    """margin(s) = HP_eff * DMG_ctx * dps_idx / (T * mit_mix), HP_eff = PV + PVt + fight_s * autosoin * H_self * (1+HAMP)."""
    return _margins_at(_margin_base(inp, content, dps_idx, fight_s, _all_parts(inp, p)), phi)


def max_skull(marg: dict, theta: float) -> int:
    """Plus grand skull dont la marge atteint theta (0 si aucun)."""
    ok = [s for s, m in marg.items() if m >= theta * (1 - _EPS)]
    return max(ok) if ok else 0


# --------------------------------------------------------------------------- calibration
def phi_key(phi: float) -> str:
    """Clé texte d'un phi dans les tables de theta (0.6 -> '0.6')."""
    return f"{phi:g}"


def _neighbour_margin(m: dict, s: int, up: bool, n: int = 1) -> float:
    """Marge du skull n plus loin (s+n si up, sinon s-n), extrapolée géométriquement hors de 1..10 (n = theta_tolerance_skulls)."""
    t = s + n if up else s - n
    if t in m:
        return m[t]
    if up:
        return m[10] * (m[10] / m[9]) ** (t - 10)
    return m[1] * (m[1] / m[2]) ** (1 - t)


def _tol_steps(p: dict) -> int:
    """Number of skulls of the claim tolerance (``theta_tolerance_skulls``, at least 1)."""
    return max(1, int(p.get("theta_tolerance_skulls", 1)))


def _anchor_problem(a: dict) -> str | None:
    """Raison pour laquelle un ancrage est inutilisable, ou None."""
    st = a.get("stats") or {}
    if not all(isinstance(st.get(k), (int, float)) for k in ("hp", "prr", "mrr")):
        return "stats sans hp/prr/mrr"
    if not any(c in CONTEXTS for c in (a.get("claims") or {})):
        return "aucun claim solo_current/solo_old/group"
    if not isinstance(a.get("dps_idx"), (int, float)) or a["dps_idx"] <= 0:
        return "dps_idx manquant ou <= 0"
    return None


def _anchor_points(a: dict, phi: float, content: str, p: dict) -> dict:
    """{contexte: (marge au skull déclaré, marge un skull plus loin, marge un skull plus près)} d'un ancrage."""
    inp = read_inputs({"values": a["stats"]}, p)
    m = margins(inp, content, float(a["dps_idx"]), phi, p, p["fight_s"])
    out = {}
    for ctx, s in a["claims"].items():
        if ctx in CONTEXTS and isinstance(s, int) and 1 <= s <= 10:
            out[ctx] = (m[s], _neighbour_margin(m, s, True, _tol_steps(p)), _neighbour_margin(m, s, False, _tol_steps(p)))
    return out


def _combine(points: list) -> dict:
    """theta d'un contexte : mid = moyenne géométrique ; min/max = marges voisines extrêmes (tolérance d'un skull)."""
    return {"mid": math.exp(sum(math.log(x[0]) for x in points) / len(points)),
            "min": min(x[1] for x in points), "max": max(x[2] for x in points)}


def calibrate(anchors: list[dict], params: dict | None = None) -> dict:
    """Recalcule theta par contenu, contexte et phi depuis des profils {stats, claims, dps_idx}.

    theta_mid = moyenne géométrique des marges des ancrages à leur skull déclaré ; theta_min / theta_max =
    marges un skull plus loin / plus près (tolérance des claims). Un ancrage sans PV/PRR/MRR, sans claim ou
    sans dps_idx > 0 est écarté et listé dans « skipped ». Un theta est calibré pour chaque phi de la grille.
    """
    p = dict(_BASE_PARAMS, **{k: v for k, v in (params or {}).items() if k != "theta"})
    phis = sorted({*p["phi_grid"], p["phi"]})
    used, skipped = [], []
    good = []
    for a in anchors:
        reason = _anchor_problem(a)
        if reason:
            skipped.append({"id": a.get("id") or a.get("name") or "?", "reason": reason})
        else:
            good.append(a)
            used.append(a.get("id") or a.get("name") or "?")
    theta = {c: {ctx: {} for ctx in CONTEXTS} for c in CONTENTS}
    for content in CONTENTS:
        for phi in phis:
            by_ctx = {ctx: [] for ctx in CONTEXTS}
            for a in good:
                for ctx, pt in _anchor_points(a, phi, content, p).items():
                    by_ctx[ctx].append(pt)
            for ctx, pts in by_ctx.items():
                if pts:
                    theta[content][ctx][phi_key(phi)] = _combine(pts)
    if not good:
        raise ValueError("aucun ancrage exploitable : " + "; ".join(f"{s['id']}: {s['reason']}" for s in skipped))
    return {"theta": theta, "anchors": used, "skipped": skipped, "phi_grid": tuple(phis),
            "tolerance_skulls": p["theta_tolerance_skulls"], "date": "2026-11-05", "level": "C"}


def load_anchors(dps_idx: dict | None = None, path: Path | str | None = None) -> list[dict]:
    """Ancrages (`anchor: true`) de data/anchors.json, avec dps_idx fourni par id (défaut : DEFAULT_DPS_IDX)."""
    idx = dict(DEFAULT_DPS_IDX, **(dps_idx or {}))
    builds = json.loads(Path(path or BENCH).read_text(encoding="utf-8"))["builds"]
    return [dict(b, dps_idx=idx[b["id"]]) if b["id"] in idx else dict(b) for b in builds if b.get("anchor")]


_DEFAULT_THETA = calibrate(DEFAULT_ANCHORS, _BASE_PARAMS)["theta"]
# DEFAULT_PARAMS daté : theta calibré le 05/11/2026 sur l'ancrage de calibration avec phi dans la grille 0,5/0,6/0,8.
DEFAULT_PARAMS = dict(_BASE_PARAMS, theta=_DEFAULT_THETA, date="2026-11-05", ranges=PARAM_RANGES,
                      param_levels=PARAM_LEVELS, anchors_used=[CALIBRATION_ANCHOR])


def resolve_params(params: dict | None) -> dict:
    """Fusionne `params` sur DEFAULT_PARAMS ; recalibre theta si le modèle change et que theta n'est pas fourni."""
    user = dict(params or {})
    merged = dict(DEFAULT_PARAMS, **user)
    if "theta" not in user:
        wanted = {phi_key(x) for x in (*merged["phi_grid"], merged["phi"])}
        known = set(_DEFAULT_THETA["quests"]["group"])
        changed = any(merged[k] != DEFAULT_PARAMS[k] for k in _MODEL_KEYS)
        if user.get("anchors") or changed or wanted - known:
            cal = calibrate(user.get("anchors") or DEFAULT_ANCHORS, merged)
            merged["theta"], merged["anchors_used"] = cal["theta"], cal["anchors"]
    return merged


# --------------------------------------------------------------------------- évaluation
LEVELS = {"ehp": "C", "ehp_phys": "C", "ehp_mag": "M", "margin": "C", "skull": "C", "guards": "D",
          "reaper_tables": "M", "conc_incorp_bypass": "M", "mit_prr_mrr_dodge": "M"}


def skull_interval(inp: dict, content: str, ctx: str, dps_idx: float, p: dict, fight_s: float, _memo: dict | None = None):
    """(lo, mid, hi) du skull tenu : lo = phi/theta les plus sévères, hi = les plus cléments, mid = phi central.

    ``_memo`` (private): the margins by float phi plus the keys "parts" and "base". It is valid for ONE fixed (inp, content, dps_idx, fight_s)
    only (the contexts of one ``evaluate`` or ``solo_skull`` call, which differ only by theta): never reuse it for another dps_idx or input."""
    lo, hi, mid = [], [], None
    memo = {} if _memo is None else _memo
    for phi in sorted({*p["phi_grid"], p["phi"]}):
        th = p["theta"].get(content, {}).get(ctx, {}).get(phi_key(phi))
        if th is None:
            return None
        m = memo.get(phi)
        if m is None:
            base = memo.get("base")
            if base is None:
                base = memo["base"] = _margin_base(inp, content, dps_idx, fight_s, memo.get("parts") or _all_parts(inp, p))
            m = memo[phi] = _margins_at(base, phi)
        lo.append(max_skull(m, th["max"]))
        hi.append(max_skull(m, th["min"]))
        if phi == p["phi"]:
            mid = max_skull(m, th["mid"])
    return (min(lo + [mid]), mid, max(hi + [mid]))


def assumptions(inp: dict, p: dict, content: str, dps_idx: float) -> list[str]:
    """Liste lisible des hypothèses qui pèsent sur le résultat."""
    out = list(inp["assumed"])
    out.append(f"part physique phi={p['phi']} (plage 0,5-0,8) [C] ; crit monstre p={p['p_crit']}, x{p['mult_crit']:g}, "
               f"bypass de fortification {p['bypass_mob']:g} [D]")
    out.append("jet d'AC ignoré (bonus d'attaque des monstres inconnu)" if p["ac_mob_attack"] is None
               else f"jet d'AC pris en compte, bonus d'attaque monstre {p['ac_mob_attack']} [D]")
    out.append(f"theta calibré sur {', '.join(p.get('anchors_used', []))} ; dps_idx={dps_idx:g} doit suivre la "
               "même échelle que celle de la calibration [C]")
    out.append(f"table Reaper U81.4, contenu « {content} » ; jets de sauvegarde, one-shots et DC non modélisés")
    return out


def _check_content(scenario: dict) -> str:
    content = scenario.get("content", "quests")
    if content not in CONTENTS:
        raise ValueError(f"content inconnu : {content!r}")
    return content


def evaluate(sheet: dict, scenario: dict, dps_idx: float, params: dict | None = None) -> dict:
    """Survie d'un build : EHP et marge par skull, skull tenu (lo, mid, hi) par contexte, garde-fous."""
    p = resolve_params(params)
    inp = read_inputs(sheet, p)
    content = _check_content(scenario)
    fight_s = float(scenario.get("fight_s", p["fight_s"]))
    parts = _all_parts(inp, p)
    ehp, ehp_phys, ehp_mag = ehp_tables(inp, p, parts=parts)
    memo = {"parts": parts}
    marg = memo.setdefault(p["phi"], _margins_at(memo.setdefault("base", _margin_base(inp, content, dps_idx, fight_s, parts)), p["phi"]))
    s0 = scenario.get("skull", 0)
    return {"ehp": ehp, "ehp_phys": ehp_phys, "ehp_mag": ehp_mag, "margin": marg,
            "skull": {ctx: skull_interval(inp, content, ctx, dps_idx, p, fight_s, memo) for ctx in CONTEXTS},
            "guards": run_guards(sheet, scenario, p),
            "params": {k: v for k, v in p.items() if k != "anchors"},
            "assumptions": assumptions(inp, p, content, dps_idx), "levels": dict(LEVELS),
            "at_scenario_skull": {"skull": s0, "ehp": ehp[s0], "margin": marg[s0]} if s0 in ehp else None,
            "mitigation": {s: _mit_dict(parts[s], p["phi"]) for s in SKULLS}}


def solo_skull(sheet: dict, scenario: dict, dps_idx: float, params: dict | None = None):
    """``evaluate(...)["skull"]["solo_current"]`` without the tables, guards and texts that ``evaluate`` also builds."""
    p = resolve_params(params)
    inp = read_inputs(sheet, p)
    content = _check_content(scenario)
    return skull_interval(inp, content, "solo_current", dps_idx, p, float(scenario.get("fight_s", p["fight_s"])))


# --------------------------------------------------------------------------- garde-fous (synthese §5.5)
def _guard(name, ok, value, rule, source, level="D", applies=True, kind="defense", soft=False) -> dict:
    """Résultat normalisé d'un garde-fou ; ok None = non évaluable faute de donnée.

    ``soft`` (round 7, design E7): True for the static range of a tank, which is a warning (``guard_misses`` still lists it) and no longer
    the verdict: the tank verdict is ``tank_verdict`` (EHP_time and TTL)."""
    return {"name": name, "ok": ok, "value": value, "rule": rule, "source": source, "level": level,
            "applies": applies, "kind": kind, "soft": soft}


def _vals(sheet_or_values: dict) -> dict:
    """Le dict `values` d'une feuille, ou le dict lui-même."""
    return sheet_or_values.get("values", sheet_or_values)


def guard_hp_prr_floor(sheet: dict) -> dict:
    """Plancher PV >= 2000 et PRR >= 200 (DPS à distance en Reaper)."""
    v = _vals(sheet)
    hp, prr = v.get("hp"), v.get("prr")
    ok = None if hp is None or prr is None else hp >= 2000 and prr >= 200
    return _guard("plancher PV et PRR", ok, {"hp": hp, "prr": prr}, "HP >= 2000 et PRR >= 200",
                  "community-author-32, 08/12/2025, fil 24634 [JOUEUR] (seuil bas pour DPS à distance, appliqué à tous)")


# bornes basses des fourchettes publiées par rôle : (clé de feuille, minimum)
_ROLE_RANGES = {
    "melee": (("hp", 5000), ("prr", 285), ("mrr_eff", 130), ("dodge_eff", 30), ("fortification", 310)),
    "caster": (("hp", 3000), ("prr", 100), ("mrr_eff", 100)),
    "tank": (("hp", 7000), ("prr", 400), ("mrr_eff", 260), ("fortification", 420)),
}
_ROLE_SOURCES = {
    "melee": "formules-defense §4.2 / synthese §5.5 : DPS de mêlée R10 capable, PV 5000-7000, PRR 285-400, MRR 130-170, "
             "dodge 30-48 %, fort 310-380 % [JOUEUR] (valeurs de builds qui tiennent, pas un seuil officiel)",
    "caster": "formules-defense §4.2 : casters purs PV 3000-4500, PRR 100-220, MRR plafonné à 100 en léger [JOUEUR]",
    "tank": "formules-defense §4.2 : tanks de raid PV 7000-9000, PRR 400-500+, MRR 260-300+, fort 420 [JOUEUR]",
}


def guard_defense_range(sheet: dict, role: str | None = None) -> dict:
    """Bornes basses de la fourchette de défense publiée pour le rôle (melee, caster, tank)."""
    v, role = _vals(sheet), role or "melee"
    rng = _ROLE_RANGES.get(role)
    if rng is None:
        return _guard("fourchette de défense", None, None, f"pas de fourchette pour le rôle {role!r}", "-",
                      applies=False)
    got = {k: v.get(k, v.get(k.replace("_eff", ""))) for k, _ in rng}
    ok = None if any(x is None for x in got.values()) else all(got[k] >= lo for k, lo in rng)
    return _guard(f"fourchette de défense ({role})", ok, got, ", ".join(f"{k} >= {lo}" for k, lo in rng),
                  _ROLE_SOURCES[role], soft=(role == "tank"))


def guard_misses(sheet: dict, role: str | None = None) -> list[str]:
    """The stats of ``_ROLE_RANGES[role]`` (and the HP / PRR floor) that a sheet leaves under their minimum, as ``"prr 224 < 400"`` strings.

    The text companion of :func:`guard_shortfall`: same rows, same missing-stat rule; empty when nothing is short."""
    v, role = _vals(sheet), role or "melee"
    rows = list(_ROLE_RANGES.get(role) or ())
    if not rows:
        return []
    rows += [("hp", 2000), ("prr", 200)]
    out = []
    for key, lo in rows:
        got = v.get(key, v.get(key.replace("_eff", "")))
        if isinstance(got, (int, float)) and got < lo:
            out.append(f"{key} {got:g} < {lo}")
    return out


def guard_shortfall(sheet: dict, role: str | None = None) -> float:
    """Relative distance of a sheet to the hard guards of a role: sum over the stats of ``_ROLE_RANGES[role]`` plus the HP / PRR floor of
    ``max(0, (minimum - value) / minimum)``; 0.0 when every stat reaches its minimum, when a stat is missing or when the role has no range.

    Round 6 (src#maint-agent-eval section 7 item 1): for a tank or healer the verdict is decided by these guards alone (the skull and
    DPS axes are exempt), so the generator's violation was a flat 0.01 whatever the distance to the guard and the search had no gradient to
    climb: 647 of 688 tank candidates stayed ``fragile`` and none moved toward the range. Level D (the ranges are player norms)."""
    v, role = _vals(sheet), role or "melee"
    rows = list(_ROLE_RANGES.get(role) or ())
    if not rows:
        return 0.0
    rows += [("hp", 2000), ("prr", 200)]                 # guard_hp_prr_floor
    short = 0.0
    for key, lo in rows:
        got = v.get(key, v.get(key.replace("_eff", "")))
        if not isinstance(got, (int, float)):
            continue
        short += max(0.0, (lo - got) / lo)
    return short


def guard_crit_immunity(sheet: dict) -> dict:
    """Fortification >= 310 % : immunité aux crits d'un DPS de mêlée."""
    fort = _vals(sheet).get("fortification")
    return _guard("immunité aux crits", None if fort is None else fort >= 310, fort, "Fortification >= 310 %",
                  "community-author-24, Google Doc cité par survie-soins §8.2 [JOUEUR] (norme de joueur, pas une formule)")


def guard_fort_bypass(sheet: dict) -> dict:
    """Fort Bypass offensif >= 175 sur les boss Reaper récents (borne basse de la plage 175-200)."""
    fb = _vals(sheet).get("fort_bypass")
    return _guard("fort bypass offensif", None if fb is None else fb >= 175, fb,
                  "Fort Bypass >= 175 (plage 175-200)", "fil 31059, 10/2026 (community players) [JOUEUR]",
                  kind="offense")


def guard_mrr_under_cap(sheet: dict) -> dict:
    """MRR utile : le MRR brut ne dépasse pas le cap de l'armure (50 tissu, 100 léger), sinon l'excès est perdu."""
    v = _vals(sheet)
    src = "wiki Magical_Resistance_Rating, copie du 04/03/2026 (U78)"
    mrr, cap = v.get("mrr"), _armor_cap(v)
    if mrr is None:
        return _guard("MRR sous le cap", None, None, "MRR <= cap de l'armure", src, "M")
    if not cap:
        return _guard("MRR sous le cap", True, {"mrr": mrr, "cap": None}, "pas de cap (medium/heavy)", src, "M")
    return _guard("MRR sous le cap", mrr <= cap, {"mrr": mrr, "cap": cap, "perdu": max(0, mrr - cap)},
                  "MRR <= cap (50 tissu, 100 léger)", src, "M")


def guard_tank_intimidate(sheet: dict, role: str | None = None) -> dict:
    """Tank barbare : Intimidate >= 120 (values['intimidate'] ou values['skills']['Intimidate'])."""
    v = _vals(sheet)
    if role != "tank":
        return _guard("Intimidate du tank", None, None, "rôle tank seulement", "fil 28077 [JOUEUR]", applies=False)
    val = v.get("intimidate", (v.get("skills") or {}).get("Intimidate"))
    return _guard("Intimidate du tank", None if val is None else val >= 120, val, "Intimidate >= 120",
                  "fil 28077 [JOUEUR] (tank barbare)")


def run_guards(sheet: dict, scenario: dict | None = None, params: dict | None = None) -> list[dict]:
    """Garde-fous applicables au rôle (params['role'] ou scenario['role'], défaut melee), chacun avec sa source."""
    role = (params or {}).get("role") or (scenario or {}).get("role") or "melee"
    out = [guard_hp_prr_floor(sheet), guard_defense_range(sheet, role), guard_crit_immunity(sheet),
           guard_fort_bypass(sheet), guard_mrr_under_cap(sheet), guard_tank_intimidate(sheet, role)]
    return [g for g in out if g["applies"]]


# =====================================================================================================================
# Round 7 (WP6): physical / magical / elemental EHP, hit models, saves, sustain, time-to-live, absolute-kill-time skull,
# tank verdict by EHP_time.  Everything below is ADDITIVE: the legacy API above (evaluate, mitigation, ehp_tables, margins,
# calibrate, guards) keeps its signatures and its numbers.  Design: src#maint-round7-design 2.6 (E1-E9).
# Units: dodge, concealment, PRR, MRR, fortification, healing_amp are in percent / rating points as on the sheet; EHP values are
# in "damage dealt by the monster at the skull of the call" (Reaper damage-taken multiplier included in D_s), time in seconds.
# =====================================================================================================================
from . import sustain

ELEMENTS = ("Fire", "Cold", "Electric", "Acid", "Sonic", "Force", "Light", "Negative", "Poison")
HIT_MODELS = ("d20", "wiki_ratio")
ABSORB_ORDERS = ("before_mrr", "after_mrr")
NEG_PRR_FORMS = ("off", "linear")

#: Round 7 constants.  Each: value; the evidence letter and the source are in PARAMS_META; D constants have a PARAM_RANGES entry
#: (numeric) or a PARAM_CHOICES entry (categorical) so a sweep can vary them (design 1.3.1).
PARAMS = {
    "ac_mob_model": "wiki_ratio",   # which hit model gives the POINT estimate; ehp_report always reports both ends
    "atk_per_cr": 2.5,              # monster attack bonus = atk_per_cr x CR when the monster row has none
    "hit_bounds": (0.05, 0.95),     # natural 1 always misses, natural 20 always hits
    "neg_prr_form": "off",          # negative PRR: "off" = treated as 0, "linear" = 1 + |PRR|/100
    "absorb_order": "before_mrr",   # elemental absorption position (see _taken_elem)
    "crit_cap": 1.25,               # cap of the monster crit factor
    "p_crit": _BASE_PARAMS["p_crit"],           # monster crit probability, read by crit_factor_r7 (same value as the legacy model)
    "mult_crit": _BASE_PARAMS["mult_crit"],     # monster crit multiplier, read by crit_factor_r7
    "bypass_mob": _BASE_PARAMS["bypass_mob"],   # monster fortification bypass; default of the monster fort_bypass (a monster row wins)
    "min_tick": 1.0,                # minimum damage / heal per tick (U40)
    "mob_cr": 36.0,                 # monster level when neither the monster row nor the target gives one
    "mob_dmg_per_cr": 15.0,         # base hit of a monster at Reaper 0 = mob_dmg_per_cr x CR (monster row dmg_per_hit wins)
    "mob_swings_per_s": 0.7,        # monster swings per second against the player (monster row dps_in / dmg_per_hit wins)
    "mob_dc_offset": 18.0,          # monster save DC = CR + offset (monster row dc wins)
    "boss_hp": 1_000_000.0,         # kill-time denominator of the absolute skull model (target hp wins)
    "raid_skull": 10,               # skull of the tank verdict and default report skull when the scenario gives none
    "temp_dodge_uptime": 0.0,       # fraction of time Uncanny Dodge style temporary dodge is up (scenario key wins)
    "abs_kill_time": False,         # skull held from absolute kill time (damage.evaluate DPS) instead of place x dps_rel
    "ttl_cap_s": 3600.0,            # time-to-live reported when healing exceeds incoming damage
    "t_pull_s": None,               # minimum time-to-live of a tank; None = the weakest anchored tank's TTL x (1 - tank_tolerance)
    "tank_tolerance": 0.25,         # relative slack under the weakest anchored tank EHP_time
    "one_shot_p": 0.25,             # save failure probability above which a save-or-die flag is raised
}
PARAMS_META = {
    "ac_mob_model": ("D", "d20 roll rule is E but needs the monster attack bonus (D); wiki_ratio is C (src#maint-formules-defense row 'AC / chance d'etre touche', WK-AC). Default is wiki_ratio because d20 with 2.5 x CR saturates at the 5 % floor for every endgame AC on the sheet; both ends are always reported"),
    "atk_per_cr": ("D", "no sourced monster attack table in the repository (audit-ehp section 2, design E2); 2.5 x CR reproduces the audit sweep. NOT calibrated on skull anchors (E6)"),
    "hit_bounds": ("E", "d20 natural 1 / natural 20 (wiki Attack roll)"),
    "neg_prr_form": ("D", "negative PRR is 'non documentee' in src#maint-formules-defense; both forms reported in the interval"),
    "absorb_order": ("D", "'pas apres l'absorption: non precise' (src#maint-formules-defense); both orders reported"),
    "crit_cap": ("D", "x1.25 = p_crit 0.125 x (mult 3 - 1), the ddoeval maximum penalty; a hard maximum of the Round 7 crit factor: p_crit above 0.125 or mult_crit above 3 has no effect unless crit_cap is raised too, 2026-12-16"),
    "p_crit": ("D", "monster crit probability, 0.125 (ddoeval maximum penalty 1.25 = p_crit x (mult_crit - 1)); same constant as the legacy model, 2026-12-16"),
    "mult_crit": ("D", "monster crit multiplier, range 2-3; same constant as the legacy model, 2026-12-16"),
    "bypass_mob": ("D", "monster fortification bypass, 210 from the 310 % threshold; same constant as the legacy model, default of the monster fort_bypass, 2026-12-16"),
    "min_tick": ("E", "U40 release notes: damage and healing ticks have a minimum of 1"),
    "mob_cr": ("D", "carried from the former P_boss constant (CR 36), no source"),
    "mob_dmg_per_cr": ("D", "no monster damage table in the repository; scale only (cancels in the calibrated skull thresholds)"),
    "mob_swings_per_s": ("D", "no source; scale only"),
    "mob_dc_offset": ("D", "no source; monster rows (WP2 monsters.monster_at) override it"),
    "boss_hp": ("D", "no source; scale only (cancels in theta_abs)"),
    "raid_skull": ("C", "anchor-04 and anchor-01 group claims are R10 (data/anchors.json)"),
    "temp_dodge_uptime": ("D", "duty cycle of Uncanny Dodge is unknown; WP2 scenario key temp_dodge_uptime"),
    "abs_kill_time": ("D", "design E6: replaces place x dps_rel; off by default (1.3.2) until DPS is within tolerance"),
    "ttl_cap_s": ("D", "presentation cap"),
    "t_pull_s": ("D", "pull length a tank must outlive; the monster damage scale is D, so by default it is anchored on the weakest anchored tank's own TTL under the same model"),
    "tank_tolerance": ("D", "slack under the weakest anchored tank; claims carry +-1 skull"),
    "one_shot_p": ("D", "threshold of the save-or-die flag"),
}
PARAM_RANGES.update({"atk_per_cr": (1.5, 3.5), "crit_cap": (1.0, 1.5), "mob_cr": (30.0, 40.0), "mob_dmg_per_cr": (8.0, 25.0),
                     "mob_swings_per_s": (0.4, 1.2), "mob_dc_offset": (10.0, 26.0), "temp_dodge_uptime": (0.0, 1.0),
                     "boss_hp": (300_000.0, 3_000_000.0), "tank_tolerance": (0.1, 0.4),
                     "one_shot_p": (0.1, 0.5), "ttl_cap_s": (600.0, 7200.0)})
PARAM_CHOICES = {"ac_mob_model": HIT_MODELS, "absorb_order": ABSORB_ORDERS, "neg_prr_form": NEG_PRR_FORMS,
                 "abs_kill_time": (False, True)}
#: One monster-bypass assumption for fortification, shared with score.fort_floor and the crit-immunity guard (design E2).
FORT_BYPASS_MOB = _BASE_PARAMS["bypass_mob"]


class EhpError(ValueError):
    """Bad argument to the Round 7 survival API; the message ends with a ``Fix:`` line."""


def _fix(msg: str, fix: str) -> EhpError:
    return EhpError(f"{msg}\nFix: {fix}")


def r7_params(params: dict | None = None, scenario: dict | None = None) -> dict:
    """PARAMS merged with scenario keys (ac_mob_model, temp_dodge_uptime) and an explicit ``params`` dict; validated."""
    p = dict(PARAMS)
    sc = scenario or {}
    for k in ("ac_mob_model", "temp_dodge_uptime", "abs_kill_time"):
        if sc.get(k) is not None:
            p[k] = sc[k]
    if sc.get("ac_mob_attack") is not None:
        p["ac_mob_attack_fixed"] = float(sc["ac_mob_attack"])
    p.update({k: v for k, v in (params or {}).items() if v is not None})
    for k, choices in PARAM_CHOICES.items():
        if p.get(k) not in choices:
            raise _fix(f"unknown value for {k}: {p.get(k)!r}", f"use one of {list(choices)}")
    return p


# --------------------------------------------------------------------------- sheet inputs
def _dict_num(d) -> dict:
    """{name: number} with title-cased names; anything else is dropped."""
    out = {}
    for k, x in (d or {}).items():
        if isinstance(x, (int, float)) and not isinstance(x, bool):
            out[str(k).strip().title()] = float(x)
    return out


def _nn1_by_save(v: dict) -> dict:
    """Per-save 'natural 1 does not fail' flags {fort, ref, will}: the sheet's ``no_nat1_fail_by_save`` (keys Fortitude / Reflex / Will), else the scalar
    ``no_nat1_fail`` (the Reflex value, Improved Evasion) for Reflex only."""
    by = v.get("no_nat1_fail_by_save")
    if isinstance(by, dict):
        return {"fort": bool(by.get("Fortitude")), "ref": bool(by.get("Reflex")), "will": bool(by.get("Will"))}
    return {"fort": False, "ref": bool(v.get("no_nat1_fail")), "will": False}


def read_inputs_r7(sheet: dict, scenario: dict | None = None, p: dict | None = None) -> dict:
    """Defensive inputs of Round 7 (legacy ``read_inputs`` plus the 5.1 sheet keys), every fallback listed in ``assumed``.

    Differences with ``read_inputs``: temporary dodge is NOT added at full value but weighted by ``temp_dodge_uptime``; PRR keeps its
    sign (``prr_raw``); ``temp_hp`` adds ``temp_hp_static``; the Round 7 keys of design 5.1 are read with the documented fallbacks."""
    p = p or r7_params(None, scenario)
    v = sheet.get("values", sheet)
    base = read_inputs(sheet, DEFAULT_PARAMS)
    assumed = list(base["assumed"])
    if isinstance(v.get("dodge_eff"), (int, float)):
        perm = float(v["dodge_eff"])
    else:
        perm = _pick(v, "dodge", DEFAULT_PARAMS["defaults_missing"]["dodge"], [])
        if v.get("dodge_cap"):
            perm = min(perm, float(v["dodge_cap"]))
    perm = min(95.0, perm)
    if "prr_raw" in v and isinstance(v["prr_raw"], (int, float)):
        prr = float(v["prr_raw"])
    else:
        prr = base["prr"]
    ex = {"prr": prr, "dodge_perm": perm, "dodge_temp": _num(v.get("dodge_temp_available", v.get("dodge_temp"))),
          "dr_pct": min(100.0, max(0.0, _num(v.get("dr_pct")))),
          "temp_hp": base["temp_hp"] + _num(v.get("temp_hp_static")),
          "energy_res": _dict_num(v.get("energy_res")), "energy_abs": _dict_num(v.get("energy_abs")),
          "dr_flat": _dict_num(v.get("dr_flat")), "evasion": bool(v.get("evasion")), "no_nat1_fail": bool(v.get("no_nat1_fail")),
          "no_nat1_fail_by_save": _nn1_by_save(v),
          "shield_type": v.get("shield_type"), "unconscious_range": _num(v.get("unconscious_range")),
          "save_fort": v.get("save_fort"), "save_ref": v.get("save_ref"), "save_will": v.get("save_will"),
          "hamp": base["hamp"], "incoming_hamp": _num(v.get("incoming_healing_amp")), "lsamp": _num(v.get("incoming_healing_amp")),
          "ac": base["ac"]}
    out = dict(base, **ex, assumed=assumed)
    if not isinstance(v.get("ac"), (int, float)):
        out["assumed"].append("ac absent from the sheet: hit chance at the upper bound of ac_bounds (0.95 by default) assumed [D]")
    return out


# --------------------------------------------------------------------------- hit model, PRR, crit
def p_hit_model(ac, attack: float, model: str, bounds=(0.05, 0.95)) -> float:
    """Chance a monster swing hits.  ``d20``: clamp((21 + ATK - AC)/20) [E roll rule, D ATK]; ``wiki_ratio``: clamp((ATK + 10.5)/(2 AC)) [C].

    Both are non-increasing in AC.  A sheet without AC (None, 0) gives the upper bound (nothing known to avoid hits)."""
    if model not in HIT_MODELS:
        raise _fix(f"unknown ac_mob_model {model!r}", f"use one of {list(HIT_MODELS)}")
    if not isinstance(ac, (int, float)) or ac <= 0:
        return bounds[1]
    raw = (21 + attack - ac) / 20 if model == "d20" else (attack + 10.5) / (2 * ac)
    return min(bounds[1], max(bounds[0], raw))


def prr_factor(prr: float, neg_form: str = "off") -> float:
    """Fraction of physical damage kept by PRR: 100/(100+PRR); negative PRR per ``neg_prr_form`` ("off": as 0, "linear": 1 + |PRR|/100)."""
    if neg_form not in NEG_PRR_FORMS:
        raise _fix(f"unknown neg_prr_form {neg_form!r}", f"use one of {list(NEG_PRR_FORMS)}")
    if prr >= 0:
        return 100.0 / (100.0 + prr)
    return 1.0 if neg_form == "off" else 1.0 + abs(prr) / 100.0


def crit_factor_r7(fort: float, p: dict) -> float:
    """Monster crit factor, ``crit_factor`` capped by ``crit_cap``; the bypass is ``fort_bypass_mob`` when given, else ``bypass_mob``."""
    q = dict(_BASE_PARAMS)
    q["p_crit"] = p.get("p_crit", q["p_crit"])
    q["mult_crit"] = p.get("mult_crit", q["mult_crit"])
    q["bypass_mob"] = p.get("fort_bypass_mob", p.get("bypass_mob", FORT_BYPASS_MOB))
    return min(p["crit_cap"], crit_factor(fort, q))


def pick_kill_hp(m: dict, tgt: dict, p: dict, ev: dict, out: dict) -> float:
    """HP used as the kill-time denominator of the absolute skull model (see ``monster_model``)."""
    def num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    for src, key in ((tgt, "hp"), (m, "boss_hp"), (m, "hp")):
        if num(src.get(key)):
            out["evidence"]["kill_hp"] = ev.get(key, "D")
            return float(src[key])
    out["evidence"]["kill_hp"] = "D"
    return float(p["boss_hp"])


def monster_model(scenario: dict | None, monster: dict | None, p: dict) -> dict:
    """Monster used for the incoming side: the ``monster`` row (monsters.monster_at shape) over the scenario target over D defaults.

    Keys: cr, attack_bonus, dmg_per_hit, swings_per_s, dc, hp, fort_bypass, evidence ("E/M/C/D" per field)."""
    sc = scenario or {}
    tgt = sc.get("target") if isinstance(sc.get("target"), dict) else {}
    m = dict(monster or {})
    ev = dict(m.get("evidence") or {})
    cr = m.get("level") or m.get("cr") or sc.get("monster_level") or ((tgt.get("level") or tgt.get("cr")) if tgt else None) or p["mob_cr"]
    cr = float(cr)
    out = {"cr": cr, "evidence": {}}

    def pick(key, *alts, default, tag):
        for src in (m, tgt):
            for k in (key, *alts):
                if isinstance(src.get(k), (int, float)) and not isinstance(src.get(k), bool):
                    out["evidence"][key] = ev.get(key, "D")
                    return float(src[k])
        out["evidence"][key] = tag
        return float(default)

    fixed = p.get("ac_mob_attack_fixed")
    out["attack_bonus"] = fixed if fixed is not None else pick("attack_bonus", default=p["atk_per_cr"] * cr, tag="D")
    out["dmg_per_hit"] = pick("dmg_per_hit", default=p["mob_dmg_per_cr"] * cr, tag="D")
    dps_in = m.get("dps_in")
    out["swings_per_s"] = (float(dps_in) / out["dmg_per_hit"] if isinstance(dps_in, (int, float)) and out["dmg_per_hit"] > 0
                           else p["mob_swings_per_s"])
    sk = m.get("skull")
    if sk and isinstance(sk, (int, float)) and not isinstance(sk, bool):
        # monsters.monster_at already multiplies the R-n row by reaper.dmg_taken(skull); _core applies it again per skull: undo it here (swings_per_s above is a ratio, unchanged)
        out["dmg_per_hit"] /= reaper.dmg_taken(int(sk))
    out["dc"] = pick("dc", default=cr + p["mob_dc_offset"], tag="D")
    out["hp"] = pick("hp", default=p["boss_hp"], tag="D")
    # kill-time denominator: the target hp wins, then the row boss_hp (the row hp is a regular mob), then hp, then the boss_hp default
    kill_hp = pick_kill_hp(m, tgt, p, ev, out)
    if kill_hp != out["hp"]:        # reported only when it differs from hp, so reports without a monster row keep their keys
        out["kill_hp"] = kill_hp
    else:
        out["evidence"].pop("kill_hp", None)
    out["fort_bypass"] = pick("fort_bypass_mob", "fort_bypass", default=p.get("bypass_mob", FORT_BYPASS_MOB), tag="D")
    return out


# --------------------------------------------------------------------------- per-hit damage taken
def _dr_for(inp: dict, kind: str) -> float:
    """Flat damage reduction applying to ``kind`` ("physical" or "all"): the "All" entry plus, for physical hits, the "Physical" one and the
    sheet's ``-`` one (DR/-, which the sheet keys by the effect Item).  Typed DR (Slash, Adamantine, Magic, ...) is dropped on purpose: it needs the
    monster's damage type, which the monster model does not carry.  Flat DR never reduces energy damage ("all" reads only an explicit "All" key)."""
    d = inp["dr_flat"]
    return d.get("All", 0.0) + (d.get("Physical", 0.0) + d.get("-", 0.0) if kind == "physical" else 0.0)


def _p_avoid(inp: dict, s: int, p: dict) -> dict:
    """Dodge (permanent + uptime x temporary, hard cap 95), Concealment and Incorporeality after the Reaper bypass."""
    p_dodge = min(0.95, inp["dodge_perm"] / 100 + p["temp_dodge_uptime"] * inp["dodge_temp"] / 100)
    p_conc = max(0.0, inp["conc"] - reaper.conc_bypass(s)) / 100
    p_inc = max(0.0, inp["inc"] - reaper.inc_bypass(s)) / 100
    p_conc_total = 1 - (1 - p_conc) * (1 - p_inc)
    return {"dodge": p_dodge, "conceal": p_conc_total, "avoid": 1 - (1 - p_dodge) * (1 - p_conc_total)}


def taken_phys(inp: dict, d_s: float, s: int, p: dict, *, ac_model: str | None = None, neg_form: str | None = None,
               mon: dict | None = None) -> dict:
    """Expected damage taken per monster swing, physical, at base hit ``d_s`` (already Reaper-scaled).

    ``taken = max(0, D_s - DR_flat) * f_prr * crit_factor * (1 - dr_pct/100)``; expected per swing = p_hit x (1 - p_avoid) x max(min_tick, taken)."""
    mon = mon or monster_model(None, None, p)
    p_hit = p_hit_model(inp.get("ac"), mon["attack_bonus"], ac_model or p["ac_mob_model"], p["hit_bounds"])
    pa = _p_avoid(inp, s, p)
    f_prr = prr_factor(inp["prr"], neg_form or p["neg_prr_form"])
    crit = crit_factor_r7(inp["fort"], dict(p, fort_bypass_mob=mon["fort_bypass"]))
    # Barbarian Damage Reduction x %: "shrugging off x% of non bane damage from each physical attack" [M] feat text, 2026-12-16: a multiplier on physical hits only, applied after PRR and crit
    f_pct = 1.0 - min(100.0, max(0.0, _num(inp.get("dr_pct")))) / 100.0
    per_hit = max(p["min_tick"], max(0.0, d_s - _dr_for(inp, "physical")) * f_prr * crit * f_pct)
    return {"per_hit": per_hit, "p_hit": p_hit, "avoid": pa, "f_prr": f_prr, "crit": crit,
            "per_swing": p_hit * (1 - pa["avoid"]) * per_hit}


def taken_mag(inp: dict, d_s: float, p: dict, *, mrr_scale: float = 1.0) -> float:
    """Magical damage taken per hit without an element: MRR only (``mrr_scale`` 2 for large / tower shields vs Reflex effects)."""
    return max(p["min_tick"], d_s * 100.0 / (100.0 + max(inp["mrr"], 0.0) * mrr_scale))


def taken_elem(inp: dict, d_s: float, element: str, p: dict, *, order: str | None = None) -> float:
    """Damage taken per hit of one element.

    ``before_mrr``: ((D - res) x (1 - abs/100)) x 100/(100+MRR): resistance, then absorption, then MRR (wiki, formules-defense.md: MRR after
    elemental resistance).  ``after_mrr``: absorption applied to the raw hit BEFORE the flat resistance, then MRR; this is the one reading that
    is not algebraically identical to the default (percent absorption and MRR are both multipliers, so only its position relative to the flat
    subtraction matters).  Temp HP is the innermost layer and is added to the pool, not here."""
    order = order or p["absorb_order"]
    if order not in ABSORB_ORDERS:
        raise _fix(f"unknown absorb_order {order!r}", f"use one of {list(ABSORB_ORDERS)}")
    el = element.title()
    res, ab = inp["energy_res"].get(el, 0.0), min(100.0, inp["energy_abs"].get(el, 0.0))
    dr = _dr_for(inp, "all")
    if order == "before_mrr":
        x = max(0.0, d_s - dr - res) * (1 - ab / 100)
    else:
        x = max(0.0, d_s * (1 - ab / 100) - dr - res)
    return max(p["min_tick"], x * 100.0 / (100.0 + max(inp["mrr"], 0.0)))


# --------------------------------------------------------------------------- saves and evasion (E4)
def _nn1_for(inp: dict, name: str) -> bool:
    by = inp.get("no_nat1_fail_by_save")
    if isinstance(by, dict):
        return bool(by.get(name))
    return bool(inp.get("no_nat1_fail")) and name == "ref"


def p_save_pass(save: float, dc: float, *, no_nat1_fail: bool = False) -> float:
    """clamp((21 + save - DC)/20, 0.05, ceil): natural 20 always passes (floor 0.05); natural 1 always fails (ceil 0.95), unless the sheet
    cancels it (``no_nat1_fail``: ceil 1.0) [E, wiki WK-SAVE / WK-EVA]."""
    return min(1.0 if no_nat1_fail else 0.95, max(0.05, (21.0 + save - dc) / 20.0))


def save_exposure(inp: dict, dc: float, p: dict) -> dict:
    """Failure probability and expected damage fraction per save.

    Reflex: E[taken] = D (p_fail + p_pass g), g = 0.5 without Evasion and 0 with Evasion; a FAILED save always deals the full damage (Improved
    Evasion does not halve it).  Fortitude and Will: D p_fail.  ``f_save`` is the worst failure probability, ``one_shot_penalty`` flags a
    save-or-die exposure (D), neither is folded into EHP."""
    out = {}
    for name in ("fort", "ref", "will"):
        sv = inp.get(f"save_{name}")
        if not isinstance(sv, (int, float)):
            continue
        pp = p_save_pass(float(sv), dc, no_nat1_fail=_nn1_for(inp, name))
        g = (0.0 if inp["evasion"] else 0.5) if name == "ref" else 0.0
        out[name] = {"p_pass": pp, "p_fail": 1 - pp, "expected_fraction": (1 - pp) + pp * g}
    out["f_save"] = max((x["p_fail"] for x in out.values()), default=0.0)
    out["one_shot_penalty"] = out["f_save"] > p["one_shot_p"]
    out["dc"] = dc
    return out


def reflex_mag_taken(inp: dict, d_s: float, dc: float, p: dict) -> float:
    """Expected magical Reflex-effect damage: save exposure times the MRR-reduced hit; large and tower shields count PRR and MRR twice."""
    sv = inp.get("save_ref")
    if not isinstance(sv, (int, float)):
        return taken_mag(inp, d_s, p)
    scale = 2.0 if inp.get("shield_type") in ("large", "tower") else 1.0
    exp = save_exposure(inp, dc, p)["ref"]["expected_fraction"]
    return exp * taken_mag(inp, d_s, p, mrr_scale=scale)


# --------------------------------------------------------------------------- sustain bridge (E5)
_PROFILE_TIME_KEYS = ("ttl_s", "ehp_time", "net_in_dps", "heal_in_dps")      # keys of sustain.profile(incoming_dps=...) renamed profile_<key> in the report block


def _sustain_profile(sheet: dict, scenario: dict | None, incoming_dps: float | None, skull: int | None = None, dps_out: float | None = None) -> dict:
    """``sustain.profile`` (WP7) at ``skull`` (default: the scenario's) with the build's ``dps_out`` (lifesteal base; None = scenario key, then the profile's own fallback); a sheet without the S14 keys gives the zero profile (flag ``sustain_keys_absent``)."""
    return dict(sustain.profile(sheet, scenario, incoming_dps=incoming_dps, skull=skull, dps_out=dps_out))


_REGEN_TICK_S = 1.0     # [D] regeneration tick period, same as sustain PARAMS tick_s, 2026-12-16


def heal_in_dps(prof: dict, inp: dict, s: int, p: dict) -> dict:
    """Healing received per second at skull s from the sustain profile (E5).

    ``heal = (self_heal x (1 + HAMP/100) + regen + lifesteal x (1 + LSAMP/100) + potions x (1 + HAMP/100)) x self_heal_combat(s) + ally x heal_other(s)``:
    the Reaper factor multiplies the base heal and the amplification multiplies that heal (stated once, here).  Temp HP is outside HAMP and
    the Reaper factor.  A positive source heals at least ``min_tick`` per second (U40); regen and per-hit lifesteal take their U40 minimum per tick / per hit after the factor (``sustain``).  Ally heals gain the receiver's incoming amplification."""
    fc, ho = reaper.self_heal_combat(s), reaper.heal_other(s)

    def floor(x):
        return max(p["min_tick"], x) if x > 0 else 0.0

    self_part = floor(prof["self_heal_hps"] * fc * (1 + inp["hamp"] / 100))
    rg = prof["regen_hps"]
    if rg > 0:                                                              # U40 minimum per real tick period, after the Reaper factor: a slow regen is not 1 hp/s
        period = max(_REGEN_TICK_S, 1.0 / rg)
        regen = max(p["min_tick"], rg * period * fc) / period
    else:
        regen = 0.0
    hits = _num(prof.get("lifesteal_hits_per_s"))
    life = floor(prof["lifesteal_hps"] * fc * (1 + inp["lsamp"] / 100))
    if hits > 0 and prof["lifesteal_hps"] > 0:                              # U40 minimum per hit, after factor and amplification
        life = floor(max(p["min_tick"], prof["lifesteal_hps"] * fc * (1 + inp["lsamp"] / 100) / hits) * hits)      # the per-second source floor (pending owner decision) stays
    potion = floor(prof["potion_floor_hps"] * fc * (1 + inp["hamp"] / 100))      # potions are cures received: HAMP applies, as in sustain.profile (hamp_on_potions)
    ally = floor(prof["ally_heal_hps"] * ho * (1 + inp["incoming_hamp"] / 100))
    return {"self": self_part, "regen": regen, "lifesteal": life, "potion": potion, "ally": ally,
            "total": self_part + regen + life + potion + ally}


# --------------------------------------------------------------------------- core table at one skull
def _div_or_inf(num: float, den: float) -> float:
    """num / den, +inf when den is 0 (a build that cannot be hit: 100 % avoid after the Reaper bypass)."""
    return num / den if den > 0 else math.inf


def _core(inp: dict, s: int, p: dict, mon: dict, *, ac_model: str | None = None, neg_form: str | None = None,
          order: str | None = None, phi: float | None = None) -> dict:
    """Per-hit tables at skull s: physical / magical / per-element EHP, expected incoming damage per second (mix of phi physical)."""
    phi = _BASE_PARAMS["phi"] if phi is None else phi
    d_s = mon["dmg_per_hit"] * reaper.dmg_taken(s)
    pool = inp["hp"] + inp["temp_hp"] + inp["unconscious_range"]
    ph = taken_phys(inp, d_s, s, p, ac_model=ac_model, neg_form=neg_form, mon=mon)
    mag = taken_mag(inp, d_s, p)
    elem_taken = {el: taken_elem(inp, d_s, el, p, order=order) for el in ELEMENTS}
    mix_swing = phi * ph["per_swing"] + (1 - phi) * mag
    return {"d_s": d_s, "pool": pool, "phys": ph, "ehp_phys": _div_or_inf(pool * d_s, ph["per_swing"]), "ehp_mag": pool * d_s / mag,
            "ehp_elem": {el: _div_or_inf(pool * d_s, t) for el, t in elem_taken.items()}, "mix_swing": mix_swing,
            "incoming_dps": mon["swings_per_s"] * mix_swing}


def _ttl(pool: float, incoming: float, heal: float, cap: float) -> float:
    net = incoming - heal
    return cap if net <= _EPS else min(cap, pool / net)


def _point(inp: dict, prof: dict, s: int, p: dict, mon: dict, **form) -> dict:
    """EHP, healing, TTL and EHP_time at skull s for one choice of the model forms.

    ``ehp_time = TTL x raw_dps``: the unmitigated monster damage poured out before the build dies, healing and mitigation included (so it
    equals the plain EHP-in-damage when nothing heals, and grows without bound, capped by ``ttl_cap_s``, when healing beats incoming damage)."""
    c = _core(inp, s, p, mon, **form)
    temp = max(inp["temp_hp"], _num(prof.get("temp_hp")))
    pool = inp["hp"] + temp + inp["unconscious_range"]       # death is at -(unconscious range) HP (E8)
    heal = heal_in_dps(prof, inp, s, p)
    ttl = _ttl(pool, c["incoming_dps"], heal["total"], p["ttl_cap_s"])
    raw_dps = mon["swings_per_s"] * c["d_s"]        # unmitigated damage per second the monster pours out
    return dict(c, pool=pool, heal=heal, ttl=ttl, raw_dps=raw_dps, ehp_time=ttl * raw_dps)


def kill_time_s(dps: float, s: int, mon: dict, content: str = "quests") -> float:
    """Seconds to kill the target at skull s: boss hp / (DPS x Reaper damage-dealt multiplier) [design E6, absolute kill time]."""
    return mon.get("kill_hp", mon["hp"]) / max(dps * reaper.dmg_dealt(s, content), _EPS)


def ratio_table(inp: dict, prof: dict, p: dict, mon: dict, dps: float, content: str = "quests", **form) -> dict:
    """{skull: TTL(s) / T_kill(s)}: > 1 means the build outlives the kill.  The skull held is the largest s whose ratio reaches theta_abs."""
    return {s: _point(inp, prof, s, p, mon, **form)["ttl"] / kill_time_s(dps, s, mon, content) for s in SKULLS}


# --------------------------------------------------------------------------- absolute-kill-time calibration (E6)
def _abs_anchor_dps(a: dict):
    d = a.get("dps_abs")
    return float(d) if isinstance(d, (int, float)) and d > 0 else None


def abs_anchors(path=None) -> list[dict]:
    """Benchmarks usable by the absolute model: declared stats, at least one claim context, and a ``dps_abs`` field."""
    builds = json.loads(Path(path or BENCH).read_text(encoding="utf-8"))["builds"]
    out = []
    for b in builds:
        st = b.get("stats") or {}
        if (_abs_anchor_dps(b) and isinstance(st.get("hp"), (int, float)) and isinstance(st.get("prr"), (int, float))
                and any(c in CONTEXTS and isinstance(s, int) for c, s in (b.get("claims") or {}).items())):
            out.append(b)
    return out


def _anchor_unit(a: dict) -> str:
    """Independent unit of an anchor: the author (two builds of one author are one unit, rule 1.4)."""
    return str(a.get("unit") or a.get("author") or a.get("id")).split(" (")[0].strip().lower()


def _anchor_table(a: dict, p: dict) -> dict:
    inp = read_inputs_r7({"values": a["stats"]}, None, p)
    mon = monster_model(None, None, p)
    return ratio_table(inp, {"temp_hp": 0.0, "self_heal_hps": 0.0, "regen_hps": 0.0, "lifesteal_hps": 0.0, "ally_heal_hps": 0.0,
                             "potion_floor_hps": 0.0}, p, mon, _abs_anchor_dps(a))


def calibrate_abs(anchors: list[dict] | None = None, params: dict | None = None) -> dict:
    """theta_abs per claim context: {ctx: {"mid", "min", "max", "units"}} from the ratio table of every anchor at its declared skull
    (geometric mean; min / max = the neighbouring skulls, +-1 tolerance of claims).  ATK_m is never a fitted quantity.
    ``units`` is the number of independent authors: with fewer than 3 the theta stays a hypothesis (rule 1.4, ``hypothesis`` True)."""
    p = r7_params(params)
    anchors = abs_anchors() if anchors is None else anchors
    pts = {ctx: [] for ctx in CONTEXTS}
    units = {ctx: set() for ctx in CONTEXTS}
    for a in anchors:
        m = _anchor_table(a, p)
        for ctx, s in (a.get("claims") or {}).items():
            if ctx in CONTEXTS and isinstance(s, int) and 1 <= s <= 10:
                pts[ctx].append((m[s], _neighbour_margin(m, s, True, _tol_steps(p)), _neighbour_margin(m, s, False, _tol_steps(p))))
                units[ctx].add(_anchor_unit(a))
    out = {}
    for ctx, pp in pts.items():
        if pp:
            out[ctx] = dict(_combine(pp), units=len(units[ctx]), hypothesis=len(units[ctx]) < 3)
    return out


try:
    THETA_ABS = calibrate_abs()
except Exception:      # noqa: BLE001  # pragma: no cover - benchmarks without dps_abs fields: the absolute skull is then unavailable
    THETA_ABS = {}


def held_skull_abs(inp: dict, prof: dict, p: dict, mon: dict, dps: float, ctx: str = "solo_current", content: str = "quests",
                   theta: dict | None = None, which: str = "mid", **form) -> int | None:
    th = (theta or THETA_ABS).get(ctx)
    if th is None:
        return None
    return max_skull(ratio_table(inp, prof, p, mon, dps, content, **form), th[which])


def skull_interval_abs(inp: dict, prof: dict, p: dict, mon: dict, dps: float, ctx: str = "solo_current", content: str = "quests",
                       theta: dict | None = None):
    """(lo, mid, hi) of the skull held: the claim tolerance (theta min / max) crossed with the parameter-range sweeps of the hit model, the
    negative-PRR form and phi (PARAM_RANGES / PARAM_CHOICES), so the width is an uncertainty, not a fixed +-1."""
    th = (theta or THETA_ABS).get(ctx)
    if th is None:
        return None
    mid = max_skull(ratio_table(inp, prof, p, mon, dps, content), th["mid"])
    lo, hi = [mid], [mid]
    for model in HIT_MODELS:
        for neg in NEG_PRR_FORMS:
            for phi in (0.5, 0.6, 0.8):
                t = ratio_table(inp, prof, p, mon, dps, content, ac_model=model, neg_form=neg, phi=phi)
                lo.append(max_skull(t, th["max"]))
                hi.append(max_skull(t, th["min"]))
    return (min(lo), mid, max(hi))


# --------------------------------------------------------------------------- the report (E9)
def _span(vals) -> list:
    return [float(min(vals)), float(max(vals))]


def _ehp_assumptions(sheet, sc, inp, prof, p, mon):
    """Assumption lines of an EHP report (before the skull ones): ``(assumed, flags, rp_assumed, rp_missing)``."""
    assumed = list(inp["assumed"])
    assumed += [f"ac_mob_model {p['ac_mob_model']} (point), both forms in interval; monster attack bonus {mon['attack_bonus']:g} "
                f"[{mon['evidence'].get('attack_bonus', 'D')}]",
                f"neg_prr_form {p['neg_prr_form']}, absorb_order {p['absorb_order']} [D], both reported",
                f"monster hit {mon['dmg_per_hit']:g} x {mon['swings_per_s']:g}/s at CR {mon['cr']:g} [{mon['evidence'].get('dmg_per_hit', 'D')}]"]
    flags = list(prof.get("flags") or [])
    values = sheet.get("values", sheet)
    given = values.get("assumed") or []
    rp_assumed = "reaper_points_assumed" in given or bool(sc.get("reaper_points"))
    rp_missing = not rp_assumed and not any(k in values for k in ("reaper_points", "reaper_hp"))
    if rp_assumed:
        assumed.append("reaper_points assumed by role [D]")
    elif rp_missing:
        assumed.append("the sheet carries no Reaper points: hp excludes the Reaper tree [D] (no Reaper HP penalty exists)")
    if inp["unconscious_range"]:
        assumed.append(f"death threshold: unconscious range {inp['unconscious_range']:g} added to the HP pool [D]")
    if "sustain_keys_absent" in flags:
        assumed.append("sustain keys absent from the sheet: no self healing modelled [D]")
    return assumed, flags, rp_assumed, rp_missing


def _mean_elem_ehp(inp: dict, ehp_elem: dict) -> float:
    """Mean elemental EHP over the elements that are not immune (absorption below 100 %); the full mean when every element is immune.
    An immune element sits on the min_tick floor and would dominate the mean by orders of magnitude."""
    ab = inp["energy_abs"]
    vals = [v for el, v in ehp_elem.items() if ab.get(el.title(), 0.0) < 100.0 and math.isfinite(v)] or list(ehp_elem.values())
    return sum(vals) / len(vals)


def _ehp_skull_interval(sheet, sc, inp, prof, p, mon, d_out, assumed):
    """``[lo, hi]`` skull of an EHP report: absolute kill time when possible, else the legacy place x dps_rel model."""
    skull_int = None
    if p["abs_kill_time"] and d_out and THETA_ABS:
        content = sc.get("content", "quests") if sc.get("content", "quests") in CONTENTS else "quests"
        res = skull_interval_abs(inp, prof, p, mon, float(d_out), "solo_current", content)
        skull_int = [res[0], res[2]] if res else None
        if res:
            assumed.append(f"skull from absolute kill time, dps_out {float(d_out):g}, theta_abs on {sum(1 for _ in abs_anchors())} anchors [D]")
    if skull_int is None:
        idx = sc.get("dps_idx")
        if not isinstance(idx, (int, float)):
            idx = DEFAULT_DPS_IDX[CALIBRATION_ANCHOR]
            assumed.append(f"dps_idx absent: legacy default {idx:g} used for the skull [D]")
        leg = sheet
        if _num((sheet.get("values", sheet)).get("dodge_temp_available", (sheet.get("values", sheet)).get("dodge_temp"))):     # legacy read_inputs adds the temporary dodge at full uptime: weight it like read_inputs_r7
            lv = dict(sheet.get("values", sheet))
            lv["dodge_temp"] = _num(lv.get("dodge_temp_available", lv.get("dodge_temp"))) * p["temp_dodge_uptime"]
            leg = dict(sheet, values=lv) if "values" in sheet else lv
        sk = solo_skull(leg, {"content": sc.get("content", "quests"), **({"fight_s": sc["fight_s"]} if sc.get("fight_s") is not None else {})},
                        float(idx), {"role": sc.get("role")})
        skull_int = [sk[0], sk[2]] if sk else [0, 0]
    return skull_int


def ehp_report(sheet: dict, scenario: dict | None = None, *, skull: int | None = None, monster: dict | None = None,
               params: dict | None = None, dps_out: float | None = None) -> dict:
    """Round 7 survival report of a sheet (design 2.6 E9, contract 5.3.1).

    Returns ``ehp_phys``, ``ehp_mag``, ``ehp_elem`` {element: EHP}, ``ttl`` (s), ``ehp_time``, ``p_hit_m``, ``sustain`` (profile plus the
    healing actually received at the skull), ``skull_interval`` [lo, hi], ``interval`` ({ac_mob_model, absorb_order, neg_prr_form}: [lo, hi]
    of ehp_phys, ehp_phys and the mean elemental EHP when the form is flipped), ``assumptions``, ``evidence`` and ``reaper_points_assumed``.
    Extra keys (additive): ``skull``, ``saves``, ``ehp_phys_interval``, ``monster``, ``reaper_points_missing``, ``flags``.

    The skull of the call is ``skull``, else ``scenario['skull']`` (0 = Reaper off), else PARAMS['raid_skull'].  EHP is in damage dealt by the
    monster AT that skull.  Without a ``dps_out`` (argument or scenario key) the held skull falls back to the legacy place x dps_rel model."""
    sc = scenario or {}
    p = r7_params(params, sc)
    inp = read_inputs_r7(sheet, sc, p)
    mon = monster_model(sc, monster, p)
    if skull is None:
        sk = sc.get("skull")
        integral = isinstance(sk, (int, float)) and not isinstance(sk, bool) and sk == sk and abs(sk) != float("inf") and sk == int(sk)
        skull = int(sk) if integral else p["raid_skull"]
    s = reaper.check_skull(skull)
    base0 = _core(inp, s, p, mon)
    d_out = dps_out if dps_out is not None else sc.get("dps_out")
    prof = _sustain_profile(sheet, sc, base0["incoming_dps"], skull=s, dps_out=d_out)
    pt = _point(inp, prof, s, p, mon)
    models = [_point(inp, prof, s, p, mon, ac_model=m)["ehp_phys"] for m in HIT_MODELS]
    negs = [_point(inp, prof, s, p, mon, neg_form=n)["ehp_phys"] for n in NEG_PRR_FORMS]
    orders = [_mean_elem_ehp(inp, x["ehp_elem"]) for x in (_point(inp, prof, s, p, mon, order=o) for o in ABSORB_ORDERS)]
    assumed, flags, rp_assumed, rp_missing = _ehp_assumptions(sheet, sc, inp, prof, p, mon)
    skull_int = _ehp_skull_interval(sheet, sc, inp, prof, p, mon, d_out, assumed)
    dc = mon["dc"]
    ev_letters = {"ehp_phys": "D", "ehp_mag": "D", "ehp_elem": "D", "ttl": "D", "ehp_time": "D", "p_hit_m": "D", "skull_interval": "D"}
    if not isinstance(inp.get("ac"), (int, float)):
        ev_letters["p_hit_m"] = "D"
    sus = dict(prof)
    for k in _PROFILE_TIME_KEYS:      # the profile's own time figures use another definition (pool hp + temp, mitigated dps, no per-source floor): never a second EHP_time next to the report's
        if k in sus:      # the zero profile (sustain_keys_absent) carries no time keys
            sus["profile_" + k] = sus.pop(k)
    sus["received_hps"] = pt["heal"]["total"]
    sus["received_parts"] = {k: v for k, v in pt["heal"].items() if k != "total"}
    return {"ehp_phys": pt["ehp_phys"], "ehp_mag": pt["ehp_mag"], "ehp_elem": pt["ehp_elem"], "ttl": pt["ttl"],
            "ehp_time": pt["ehp_time"], "p_hit_m": pt["phys"]["p_hit"], "sustain": sus, "skull_interval": [int(skull_int[0]), int(skull_int[1])],
            "interval": {"ac_mob_model": _span(models), "absorb_order": _span(orders), "neg_prr_form": _span(negs)},
            "assumptions": assumed, "evidence": ev_letters, "reaper_points_assumed": bool(rp_assumed),
            "reaper_points_missing": bool(rp_missing), "skull": s, "saves": save_exposure(inp, dc, p), "flags": flags,
            "monster": {k: v for k, v in mon.items() if k != "evidence"}, "incoming_dps": pt["incoming_dps"], "heal_in_dps": pt["heal"]["total"],
            "ehp_phys_interval": _span(models + negs)}


# --------------------------------------------------------------------------- tank verdict (E7)
def tank_threshold(p: dict | None = None, skull: int | None = None, anchors: list[dict] | None = None,
                   monster: dict | None = None, scenario: dict | None = None) -> dict:
    """EHP_time a tank must reach: the weakest EHP_time among the anchored tanks (benchmarks with engine "tank" or a tank role: anchor-04 and anchor-05) at ``skull`` on their DECLARED stats, under the same model and the same defaults as the evaluated sheet [D, 2 anchors].

    ``scenario`` lends its monster (``monster_level``, ``target``) to the anchors, as ``ehp_report`` reads it for the evaluated sheet."""
    p = p or r7_params()
    sc_mon = {k: scenario[k] for k in ("monster_level", "target") if scenario and scenario.get(k) is not None}
    s = p["raid_skull"] if skull is None else skull
    anchors = anchors if anchors is not None else [b for b in json.loads(BENCH.read_text(encoding="utf-8"))["builds"]
                                                    if b["id"] in TANK_ANCHORS]
    vals, ttls = [], []
    for a in anchors:
        rep = ehp_report({"values": a["stats"]}, dict(sc_mon, skull=s), monster=monster, params=p)
        vals.append(rep["ehp_time"])
        ttls.append(rep["ttl"])
    if not vals:
        raise _fix("no tank anchor in data/anchors.json", "restore the TANK_ANCHORS entries")
    return {"ehp_time": min(vals), "ttl": min(ttls), "anchors": [a["id"] for a in anchors], "n": len(vals), "level": "D"}


def tank_verdict(sheet: dict, scenario: dict | None = None, *, skull: int | None = None, params: dict | None = None,
                 monster: dict | None = None) -> dict:
    """Verdict of a tank by what a tank does: ``EHP_time(s_raid) >= weakest anchored tank x (1 - tank_tolerance)`` and ``TTL >= t_pull`` (PARAMS['t_pull_s'], else the weakest anchored tank's TTL x (1 - tolerance)).

    The static ranges (hp 7000, prr 400, mrr_eff 260, fort 420) become ``guard_warnings`` (``guard_misses``), not a verdict.  Returns
    {"verdict": "viable" | "fragile", "scored": True, "ehp_time", "ttl", "threshold", "t_pull", "guard_warnings", "report"}."""
    p = r7_params(params, scenario)
    s = p["raid_skull"] if skull is None else skull
    rep = ehp_report(sheet, scenario, skull=s, monster=monster, params=params)
    thr = tank_threshold(p, s, monster=monster, scenario=scenario)
    need = thr["ehp_time"] * (1 - p["tank_tolerance"])
    t_pull = p["t_pull_s"] if isinstance(p["t_pull_s"], (int, float)) else thr["ttl"] * (1 - p["tank_tolerance"])
    ok = rep["ehp_time"] >= need and rep["ttl"] >= t_pull
    return {"verdict": "viable" if ok else "fragile", "scored": True, "ehp_time": rep["ehp_time"], "ttl": rep["ttl"],
            "threshold": need, "threshold_anchor": thr, "t_pull": t_pull, "skull": s,
            "guard_warnings": guard_misses(sheet, "tank"), "report": rep}


# --------------------------------------------------------------------------- anchor report (E6)
def skull_report(path=None, params: dict | None = None) -> dict:
    """Skull prediction error on every benchmark claim, legacy place model and absolute model, with leave-one-unit-out for the absolute theta.

    Legacy: ``evaluate`` on the declared stats with dps_idx = place of the engine (damage.ENGINES) when damage.py is importable, else the calibration anchor
    index.  Absolute: ``ratio_table`` with the anchor's ``dps_abs``.  ``within1`` counts claims whose mid is within one skull.  Claims of the
    same author are one unit; the absolute rows of a unit are predicted with theta fitted WITHOUT that unit."""
    p = r7_params(params)
    builds = json.loads(Path(path or BENCH).read_text(encoding="utf-8"))["builds"]
    try:
        from . import damage
        place = {e: spec["place"]["mid"] for e, spec in damage.ENGINES.items()}
    except Exception:  # noqa: BLE001 - optional model table: any failure means no place prior
        place = {}
    rows = []
    anchors = abs_anchors(path)
    for b in builds:
        st = b.get("stats") or {}
        if not all(isinstance(st.get(k), (int, float)) for k in ("hp", "prr", "mrr")):
            continue
        idx = place.get(b.get("engine"), DEFAULT_DPS_IDX[CALIBRATION_ANCHOR])
        ev = evaluate({"values": st}, {"content": "quests"}, float(idx), {"role": "tank" if b.get("engine") == "tank" else None})
        th_loo = calibrate_abs([a for a in anchors if _anchor_unit(a) != _anchor_unit(b)], p) if _abs_anchor_dps(b) else {}
        for ctx, claim in (b.get("claims") or {}).items():
            if ctx not in CONTEXTS or not isinstance(claim, int):
                continue
            leg = ev["skull"].get(ctx)
            row = {"id": b["id"], "unit": _anchor_unit(b), "ctx": ctx, "claim": claim, "legacy": list(leg) if leg else None,
                   "legacy_error": (leg[1] - claim) if leg else None, "abs": None, "abs_error": None}
            if _abs_anchor_dps(b) and th_loo.get(ctx):
                inp = read_inputs_r7({"values": st}, None, p)
                mon = monster_model(None, None, p)
                zero = {"temp_hp": 0.0, "self_heal_hps": 0.0, "regen_hps": 0.0, "lifesteal_hps": 0.0, "ally_heal_hps": 0.0, "potion_floor_hps": 0.0}
                res = skull_interval_abs(inp, zero, p, mon, _abs_anchor_dps(b), ctx, "quests", th_loo)
                row["abs"], row["abs_error"] = list(res), res[1] - claim
            rows.append(row)

    def summary(key):
        errs = [r[key] for r in rows if r[key] is not None]
        return {"n": len(errs), "within1": sum(1 for e in errs if abs(e) <= 1), "mean_abs": (sum(abs(e) for e in errs) / len(errs)) if errs else None}
    return {"rows": rows, "legacy": summary("legacy_error"), "abs": summary("abs_error"), "theta_abs": THETA_ABS}


def refresh_dps_abs(write: bool = False, path=None, builds_dir=None) -> dict:
    """Recompute the ``dps_abs`` field of the private data/benchmarks.json from the current engine (run it after DPS packages merge).

    An entry with ``kb_build`` takes that build's ``damage.evaluate`` dps_total (scenario P_boss); the others take the median of the engine over
    the KB builds.  Needs the game data cache (a few minutes).  Returns {id: dps}; ``write=True`` rewrites the file (anchor fields only) and re-derives data/anchors.json from it."""
    import statistics
    from . import buildmodel, damage, scenario, stats
    bpath = Path(path or BENCH_SOURCE)
    doc = json.loads(bpath.read_text(encoding="utf-8"))
    folder = Path(builds_dir or ROOT / "data" / "builds")
    sc = scenario.get("P_boss")
    by_engine, by_id = {}, {}
    for f in sorted(folder.glob("*.json")):
        build = buildmodel.load(str(f))
        sheet = stats.compute(build, scenario.get("P_reaper"))
        engine, _ = damage.detect_engine(build, sheet)
        dps = damage.evaluate(sheet, engine, sc, build=build)["dps_total"]
        by_engine.setdefault(engine, []).append(dps)
        by_id[f.name[:8]] = dps
    out = {}
    for b in doc["builds"]:
        if b.get("kb_build") in by_id:
            out[b["id"]] = by_id[b["kb_build"]]
        elif b.get("engine") in by_engine:
            out[b["id"]] = statistics.median(by_engine[b["engine"]])
        else:
            continue
        if write:
            b["dps_abs"] = round(out[b["id"]], 1)
    if write:
        bpath.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        if path is None:
            write_anchors()
    return out


def _source_id(entry: dict) -> str:
    """Registry id of the public source of a benchmark entry, from its URL (ddobuildhub build, forum post or thread)."""
    url = str(entry.get("url") or "")
    m = re.search(r"ddobuildhub\.com/build/([0-9a-f]{8})", url)
    if m:
        return f"ddobuildhub-{m.group(1)}"
    m = re.search(r"forums\.ddo\.com/index\.php\?(posts|threads)/(?:[^/]*\.)?(\d+)", url)
    if m:
        return f"forum-{'post' if m.group(1) == 'posts' else 'thread'}-{m.group(2)}"
    raise _fix(f"no source id for benchmark {entry.get('id')!r}", "give the entry a ddobuildhub or forums.ddo.com url")


def anchors_from_benchmarks(doc: dict) -> tuple[dict, list[str]]:
    """The public anchors document of a benchmarks document, and the source ids it uses.

    Policy (02-repo.md 5.7): only the fields the engine reads, a ``source_id`` instead of handle and URL, ``credit`` null until the private
    consent list says yes, and one opaque ``unit`` per author (same grouping as :func:`_anchor_unit` on the private ``author``)."""
    units: dict = {}
    out, ids = [], []
    for b in doc["builds"]:
        key = str(b.get("author") or b.get("id")).split(" (")[0].strip().lower()
        e = {k: b[k] for k in ANCHOR_FIELDS if k in b}
        e["id"] = b.get("anchor_id") or f"anchor-{len(out) + 1:02d}"
        e["unit"] = units.setdefault(key, f"u{len(units) + 1}")
        e["source_id"] = _source_id(b)
        e["credit"] = None
        ids.append(e["source_id"])
        out.append(e)
    return {"_doc": "Public anchors: published builds with the stats and skull claims their authors state (declared values, usual buffs included). "
                    "Claim keys: solo_current, solo_old, solo, group. Sources are ids of data/sources.json; credit stays null until the consent "
                    "of the author is recorded. Derived from the private benchmarks file by ddoengine.survival.write_anchors.",
            "builds": out}, ids


def write_anchors(src: Path | str | None = None, dst: Path | str | None = None) -> list[str]:
    """Derive data/anchors.json from the private data/benchmarks.json and register any new source id in data/sources.json."""
    doc = json.loads(Path(src or BENCH_SOURCE).read_text(encoding="utf-8"))
    anchors, ids = anchors_from_benchmarks(doc)
    Path(dst or BENCH).write_text(json.dumps(anchors, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    reg_path = Path(SOURCES_PATH)
    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    known = {e["id"] for e in reg["sources"]}
    for i in ids:
        if i not in known:
            reg["sources"].append({"id": i, "kind": "ddobuildhub" if i.startswith("ddobuildhub-") else "forum", "url": None, "credit": None})
            known.add(i)
    reg["sources"].sort(key=lambda e: e["id"])
    reg_path.write_text(json.dumps(reg, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return ids




def main(argv=None) -> int:
    """CLI: ``python3 -m ddoengine.survival --anchors`` prints the skull errors on the anchored benchmarks; ``--params`` lists PARAMS."""
    import argparse
    ap = argparse.ArgumentParser(prog="ddoengine.survival", description="Round 7 survival model: anchors and parameters.")
    ap.add_argument("--anchors", action="store_true", help="skull prediction error on data/anchors.json claims (legacy and absolute)")
    ap.add_argument("--params", action="store_true", help="print PARAMS with evidence letter, source and range")
    ap.add_argument("--refresh-dps-abs", action="store_true", help="recompute the dps_abs anchor fields from the current engine and rewrite benchmarks.json and anchors.json")
    ap.add_argument("--build-anchors", action="store_true", help="derive data/anchors.json from the private data/benchmarks.json")
    ap.add_argument("--json", action="store_true", help="JSON output")
    a = ap.parse_args(argv)
    if a.build_anchors:
        print("\n".join(write_anchors()))
        return 0
    if a.refresh_dps_abs:
        print(json.dumps(refresh_dps_abs(write=True), indent=1))
        return 0
    if a.params:
        rows = [{"name": k, "value": v, "level": PARAMS_META[k][0], "source": PARAMS_META[k][1],
                 "range": PARAM_RANGES.get(k) or PARAM_CHOICES.get(k)} for k, v in PARAMS.items()]
        print(json.dumps(rows, indent=1, default=list) if a.json else "\n".join(
            f"[{r['level']}] {r['name']} = {r['value']!r}  range {r['range']}  {r['source'][:110]}" for r in rows))
        return 0
    if a.anchors:
        rep = skull_report()
        if a.json:
            print(json.dumps(rep, indent=1, default=list))
            return 0
        for r in rep["rows"]:
            print(f"{r['id']:<22} {r['ctx']:<13} claim {r['claim']:>2}  legacy {r['legacy']}  err {r['legacy_error']}  abs {r['abs']}  err {r['abs_error']}")
        print("legacy:", rep["legacy"], "\nabsolute (leave-one-unit-out):", rep["abs"])
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":      # pragma: no cover
    raise SystemExit(main())
