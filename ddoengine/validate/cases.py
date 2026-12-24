"""Validation cases and engine glue: constants and tolerance tables, case loading, value comparison, scenario building and per-case evaluation.

Root of the package: depends on no other validate submodule (engine modules are imported lazily).
"""
from __future__ import annotations

import importlib
import json
import math
import warnings
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
VALIDATION_DIR = ROOT / "data" / "validation"

TIERS = ("or", "or_reserve", "argent", "bronze")
TARGET_PASS_RATE = 0.90                       # [E] synthese §5.7 : cible or >= 90 %
APPROX_TOL = 0.10                             # [E] synthese §3.4 : valeurs « ~ » a +-10 %
DEFAULT_UPPER_TOL = 0.15                      # [D] plafond de plausibilite d'un plancher « 160+ » (+15 %)
TRUST_WEIGHT = {"A": 1.0, "B": 0.7, "C": 0.4, "D": 0.15, "E": 0.0}   # [E] synthese §3.4
DEFAULT_LN_TOL = math.log(1.3)                # [E] synthese §5.7 : tolerance de DPS ln(1,3)
EPS = 1e-9

# Tolerances par statistique (relatif, absolu en unites de la stat) : synthese §3.4. max(rel*|v|, abs) fait foi.
DEFAULT_TOL = {
    "hp": (0.05, 0), "prr": (0.05, 5), "mrr": (0.05, 5), "mrr_eff": (0.05, 5), "mrr_cap": (0.05, 5),
    "dodge": (0, 2), "dodge_eff": (0, 2), "dodge_cap": (0, 2),
    "concealment": (0, 2), "incorporeality": (0, 2),                      # [D] meme barre que l'esquive
    "melee_power": (0.05, 0), "ranged_power": (0.05, 0),
    "doublestrike": (0, 3), "doubleshot": (0, 3), "offhand_doublestrike": (0, 3),
    "ac": (0.05, 0), "fortification": (0.05, 0), "fort_bypass": (0.05, 0),
    "spell_power": (0, 3), "universal_spell_power": (0, 3), "spell_dc": (0, 3),
    "spell_crit": (0, 3), "spell_crit_damage": (0, 3),                      # [D] meme barre que les DC
    "str": (0, 0), "dex": (0, 0), "con": (0, 0), "int": (0, 0), "wis": (0, 0), "cha": (0, 0), "bab": (0, 0),
}
FALLBACK_TOL = (0.05, 0)                      # [D] stat sans entree dans la table
INTEGER_STATS = {"str", "dex", "con", "int", "wis", "cha", "bab"}
# Stats que le Builder peut exprimer en fraction (0..1) : on corrige l'echelle si la valeur declaree est en points.
FRACTION_STATS = {"dodge", "dodge_eff", "dodge_cap", "doublestrike", "doubleshot", "offhand_doublestrike",
                  "concealment", "incorporeality", "spell_crit"}


class EngineUnavailable(RuntimeError):
    """Le moteur (buildmodel / stats) n'est pas encore disponible."""


# --------------------------------------------------------------------------- chargement des cas

def load_cases(tier=None, ids=None, include_excluded=True, directory=None) -> list[dict]:
    """Charge les cas de validation/*.json, filtres par palier(s) et identifiant(s) (prefixe accepte)."""
    tiers = {tier} if isinstance(tier, str) else (set(tier) if tier else None)
    wanted = [ids] if isinstance(ids, str) else (list(ids) if ids else None)
    cases = []
    for path in sorted(Path(directory or VALIDATION_DIR).glob("*.json")):
        if path.name.startswith(("leveling-", "r7_")):
            continue      # leveling pins and results are not validation cases (round 6 final: the old glob made 3 test errors)
        case = json.loads(path.read_text(encoding="utf-8"))
        case.setdefault("id", path.stem)
        case["_file"] = path.name
        if tiers is not None and case.get("tier") not in tiers:
            continue
        if wanted is not None and not any(_id_matches(case["id"], w) for w in wanted):
            continue
        if case.get("excluded") and not include_excluded:
            continue
        cases.append(case)
    return cases


def _id_matches(case_id: str, wanted: str) -> bool:
    """Vrai si `wanted` est l'id, un prefixe de l'id ou un id plus long qui commence par l'id (uuid complet)."""
    return case_id == wanted or case_id.startswith(wanted) or wanted.startswith(case_id)


def case_weight(case: dict) -> float:
    """Poids d'un cas : champ `weight`, sinon selon la confiance (A=1, B=0,7, C=0,4, D=0,15, E=0)."""
    if case.get("weight") is not None:
        return float(case["weight"])
    return TRUST_WEIGHT.get(case.get("trust"), TRUST_WEIGHT["D"])


# --------------------------------------------------------------------------- comparaison d'une valeur

def _num(x):
    """`x` converti en float s'il est numerique et fini, sinon None."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    return float(x) if math.isfinite(x) else None


def resolve_key(values: dict, key):
    """Cherche `key` (chemin pointe, ou liste de repli) dans `values` ; renvoie (cle_utilisee, valeur) ou (None, None)."""
    for k in ([key] if isinstance(key, str) else list(key or [])):
        found, val = _dig(values, k)
        if found and val is not None:
            return k, val
    return None, None


def _dig(values, path: str):
    """Descend dans les dict selon un chemin pointe, sans tenir compte de la casse des cles."""
    cur = values
    for part in path.split("."):
        if not isinstance(cur, dict):
            return False, None
        if part in cur:
            cur = cur[part]
            continue
        low = {str(k).lower(): k for k in cur}
        if part.lower() not in low:
            return False, None
        cur = cur[low[part.lower()]]
    return True, cur


def tolerance_for(name: str, entry: dict, key=None) -> tuple[float, float]:
    """Tolerance (relative, absolute) of a declared value: the explicit entry, else the table of synthese section 3.4."""
    base = (key if isinstance(key, str) else (key[0] if key else None)) or name
    base = base.split(".")[0]
    rel, ab = DEFAULT_TOL.get(name) or DEFAULT_TOL.get(base) or FALLBACK_TOL
    if entry.get("integer") or base in INTEGER_STATS:
        rel, ab = 0.0, 0.0
    if "tol" in entry or "tol_abs" in entry:
        rel, ab = float(entry.get("tol", 0) or 0), float(entry.get("tol_abs", 0) or 0)
    if entry.get("approx"):
        rel = max(rel, APPROX_TOL)
    return rel, ab


def _reference(v):
    """Valeur de reference d'une declaration (milieu d'une fourchette)."""
    if isinstance(v, (list, tuple)) and len(v) == 2:
        return (float(v[0]) + float(v[1])) / 2.0
    return _num(v)


def compare(entry: dict, model: float, name: str = "", key=None) -> dict:
    """Compare `model` with a declaration; returns {passed, allowed, abs_err, rel_err, ref}.

    ``rel_err`` = (model - declared) / declared (sign: > 0 = the model overestimates). Range [lo, hi]: the tolerance is
    applied on both sides. ``bound: "min"`` ("160+"): the model must be >= v - tol and <= v*(1+upper_tol).
    """
    v = entry["v"]
    ref = _reference(v)
    rel, ab = tolerance_for(name, entry, key)
    allowed = max(rel * abs(ref), ab)
    if isinstance(v, (list, tuple)):
        lo, hi = float(v[0]), float(v[1])
        passed = lo - allowed - EPS <= model <= hi + allowed + EPS
    elif entry.get("bound") == "min":
        upper = ref * (1 + float(entry.get("upper_tol", DEFAULT_UPPER_TOL)))
        passed = ref - allowed - EPS <= model <= upper + EPS
    elif entry.get("bound") == "max":
        passed = model <= ref + allowed + EPS
    else:
        passed = abs(model - ref) <= allowed + EPS
    diff = model - ref
    return {"passed": passed, "allowed": allowed, "abs_err": diff, "ref": ref,
            "rel_err": (diff / ref) if ref else None}


def _adjust_unit(name: str, key, model: float, declared: float):
    """Corrige une stat en fraction (0..1) quand la valeur declaree est en points de pourcentage."""
    base = ((key if isinstance(key, str) else None) or name).split(".")[0]
    if base in FRACTION_STATS and abs(model) <= 1.0 and abs(declared) >= 5:
        return model * 100.0, True
    return model, False


def evaluate_entry(name: str, entry: dict, values: dict) -> dict:
    """Ligne de resultat pour une valeur declaree : statut pass / fail / missing / info."""
    key = entry["key"] if "key" in entry else name
    scored = entry.get("scored", True) is not False
    row = {"stat": name, "key": key if isinstance(key, str) or key is None else key[0], "declared": entry.get("v"),
           "model": None, "rel_err": None, "abs_err": None, "allowed": None, "scored": scored,
           "bound": entry.get("bound"), "integer": bool(entry.get("integer")) or name in INTEGER_STATS,
           "approx": bool(entry.get("approx")), "projection": bool(entry.get("projection")),
           "source": entry.get("source", ""), "condition": entry.get("condition"), "note": entry.get("note") or entry.get("reason"),
           "unit_adjusted": False}
    used, raw = resolve_key(values, key) if key else (None, None)
    model = _num(raw)
    ref = _reference(entry.get("v"))
    if model is not None and ref is not None:
        model, row["unit_adjusted"] = _adjust_unit(name, used, model, ref)
        row["model"] = model
        row["key"] = used
    if not scored:
        row["status"] = "info"
        return row
    if model is None or ref is None:
        row["status"] = "missing"
        return row
    res = compare(entry, model, name, key)
    row.update(rel_err=res["rel_err"], abs_err=res["abs_err"], allowed=res["allowed"])
    row["status"] = "pass" if res["passed"] else "fail"
    return row


# --------------------------------------------------------------------------- scenario et moteur

def resolve_build_ref(ref: str) -> str:
    """Absolute path of a ``build_ref`` (relative paths are taken from the project root); .json KB builds and .DDOBuild files."""
    return ref if Path(ref).is_absolute() else str(ROOT / ref)


def load_build_ref(ref: str):
    """Load a build from a ``build_ref``: a data/builds .json file (buildmodel) or a .DDOBuild file (simparse.load_build, which
    goes through ddobuild_import). A missing file raises FileNotFoundError naming the resolved path."""
    path = resolve_build_ref(ref)
    if not Path(path).exists():
        raise FileNotFoundError(f"build_ref not found: {path}")
    return importlib.import_module("ddoengine.simparse").load_build(path)


def compute_build_sheet(build, scenario: dict) -> dict:
    """StatSheet of a build: ``score.compute_sheet`` (ddobuild_import.compute for builds carrying embedded items, else stats.compute)."""
    return importlib.import_module("ddoengine.score").compute_sheet(build, scenario)


def _engine():
    """Renvoie (loader, compute) ; leve EngineUnavailable si un module manque. Both accept .json and .DDOBuild build_refs."""
    try:
        importlib.import_module("ddoengine.buildmodel")
        importlib.import_module("ddoengine.stats")
        return load_build_ref, compute_build_sheet
    except Exception as exc:  # noqa: BLE001 - module absent, ou casse pendant son ecriture (any import-time failure)
        raise EngineUnavailable(
            "Le harnais de validation a besoin de ddoengine.buildmodel.load et ddoengine.stats.compute "
            f"(modules ecrits en parallele) : import impossible ({type(exc).__name__}: {exc}). "
            "Termine ces modules, ou passe load= et compute= a run()."
        ) from exc


def build_scenario(conditions: dict, label: str | None = None) -> dict:
    """Scenario ddoengine.scenario.get(profil, **surcharges) ; repli sur un dict minimal si le module manque."""
    cond = dict(conditions or {})
    name = cond.pop("scenario", "P0")
    if "stances" in cond:
        cond["stances"] = set(cond["stances"] or ())
    scen = None
    try:
        scen = importlib.import_module("ddoengine.scenario")
        sc = scen.get(name, **cond)
    except Exception as exc:  # noqa: BLE001 - scenario absent ou surcharge refusee : repli documente (src#maint-notes-validate), mais jamais en silence
        bad = []
        if scen is not None:
            for k, v in cond.items():           # the key(s) that make scenario.get raise (design 5.3.2)
                try:
                    scen.get(name, **{k: v})
                except Exception:  # noqa: BLE001 - any refusal marks the key as at fault
                    bad.append(k)
        msg = (f"build_scenario: scenario.get({name!r}) refused the conditions ({type(exc).__name__}: {exc}); key(s) at fault: "
               f"{', '.join(bad) or 'unknown'}. Every override is dropped (minimal scenario). Fix: correct or remove the key in the case conditions")
        warnings.warn(msg, RuntimeWarning, stacklevel=2)
        sc = {"name": name, "stances": set(), "buffs": [], "skull": 0, "content": "quests", "target": {},
              "fight_s": 30, "builder_fidelity": True, "notes": "scenario de repli du harnais", "fallback_warning": msg,
              "fallback_keys": bad}
        sc.update(cond)
        sc["stances"] = set(sc.get("stances") or ())
    sc["variant"] = label
    return sc


def _units(case: dict):
    """Unites d'evaluation d'un cas : (libelle, conditions, stats, circular) pour le cas de base puis chaque variante."""
    yield None, case.get("conditions") or {}, case.get("stats") or {}, case.get("circular")
    for var in case.get("variants") or []:
        cond = {**(case.get("conditions") or {}), **(var.get("conditions") or {})}
        yield var["label"], cond, var.get("stats") or {}, var.get("circular", case.get("circular"))


def _level_counts(sheet: dict) -> dict:
    """Nombre de grandeurs par niveau de preuve (E / M / C / D) d'une feuille."""
    return dict(Counter((sheet.get("levels") or {}).values()))


def evaluate_case(case: dict, load, compute) -> dict:
    """Evalue un cas : charge le build, calcule une feuille par unite, compare chaque valeur declaree."""
    out = {"id": case["id"], "tier": case.get("tier"), "name": case.get("name"), "trust": case.get("trust"),
           "weight": case_weight(case), "circular": case.get("circular"), "status": "ok", "error": None,
           "rows": [], "levels": {}, "build_warnings": 0, "sheet_warnings": []}
    if not case.get("build_ref") or not case.get("stats"):
        out["status"] = "no_build" if not case.get("build_ref") else "no_stats"
        return out
    try:
        build = load(resolve_build_ref(case["build_ref"]))
        out["build_warnings"] = len(getattr(build, "warnings", []) or [])
        out["_build"] = build
        for label, cond, stats, circ in _units(case):
            _evaluate_unit(out, case, label, cond, stats, circ, build, compute)
    except Exception as exc:  # noqa: BLE001 - one broken case must not stop the run: it is reported with status "error"
        out["status"] = "error"
        out["error"] = f"{type(exc).__name__}: {exc}"
        out["rows"] = [_missing_row(n, e, label) for label, _, st, _ in _units(case) for n, e in st.items()]
    return out


def _evaluate_unit(out, case, label, cond, stats, circ, build, compute):
    """Calcule la feuille d'une unite (cas de base ou variante) et ajoute ses lignes de comparaison."""
    scenario = build_scenario(cond, label)
    sheet = compute(build, scenario)
    values = sheet.get("values", sheet) if isinstance(sheet, dict) else {}
    for lvl, n in _level_counts(sheet).items():
        out["levels"][lvl] = out["levels"].get(lvl, 0) + n
    out["sheet_warnings"].extend(sheet.get("warnings", []) if isinstance(sheet, dict) else [])
    out.setdefault("_sheets", []).append((label, scenario, sheet))
    for name, entry in stats.items():
        row = evaluate_entry(name, entry, values)
        row["variant"], row["circular"] = label, circ
        out["rows"].append(row)


def _missing_row(name, entry, label):
    """Ligne « missing » (ou « info ») pour un cas dont le calcul a echoue."""
    scored = entry.get("scored", True) is not False
    return {"stat": name, "key": None, "declared": entry.get("v"), "model": None, "rel_err": None, "abs_err": None,
            "allowed": None, "scored": scored, "status": "missing" if scored else "info", "variant": label,
            "integer": bool(entry.get("integer")), "projection": bool(entry.get("projection")), "circular": None,
            "source": entry.get("source", ""), "note": None, "bound": entry.get("bound"), "approx": bool(entry.get("approx")),
            "condition": entry.get("condition"), "unit_adjusted": False}


def _default(o):
    """JSON serialisation of non-standard types (sets, tuples)."""
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    return str(o)
