#!/usr/bin/env python3
"""Rank agreement of the Reaper skull band with player claims (pre-registered test M1), run-once enforcement included.

Stdlib only, deterministic, no network. The test and its rules are pre-registered in validation/rank/constants.json; the
manifest of units (anonymised) is validation/rank/manifest.json. Nothing here changes an engine value.

    python3 tools/validation/rank_agreement.py manifest-check            schema, inclusion rules, no handle, no URL, no model output
    python3 tools/validation/rank_agreement.py chance                    exact chance-pass table for the current manifest
    python3 tools/validation/rank_agreement.py freeze --note "<text>" --approval-ref <ref>
                                                                         write the freeze record; refuses on a dirty tree
    python3 tools/validation/rank_agreement.py run --freeze-id F1        THE run: writes results/F1.json once, read-only
    python3 tools/validation/rank_agreement.py monitor                   non-gating regression run: writes monitor.json
    python3 tools/validation/rank_agreement.py verify [--skip-fingerprint]
                                                                         CI: hashes, fingerprint, result files, claims state

Exit codes: 0 ok, 1 a check failed (verify, manifest-check), 2 usage or integrity error (refused run, bad file).
Every message that refuses ends with 'Fix:'.

Metric. C = concordance over all unordered unit pairs whose claim values differ by at least gap_min: a pair is concordant (1)
when the predictor orders the two units like the claims, 0.5 when the predictor ties, 0 when discordant. p = share of claim
permutations over the units (identity included) whose C is at least the observed C, with the qualifying pair set recomputed for
each permutation (exact enumeration up to 9 units, else a fixed-seed sample).

Hazard note: the predictor and the behaviour fingerprint need the engine; they are loaded lazily and only by freeze, run, monitor
and verify. They refuse to run when the data cache is stale, because loading it would rebuild it silently
(ddoengine/cache.py). Tests replace both with stubs through PREDICTOR and ENGINE_INFO.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import itertools
import json
import os
import random
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RANK_DIR = ROOT / "validation" / "rank"
CLAIMS_PATH = ROOT / "validation" / "claims.json"
STATUSES = ("pass", "fail_weak", "fail_bad", "underpowered")
STATE_OF_STATUS = {"pass": "S1", "underpowered": "S2", "fail_weak": "S3", "fail_bad": "S3"}
# Keys that would mean a model output sits in a pre-registered file.
OUTPUT_KEYS = re.compile(r"(^|_)(pred|predicted|prediction|band|skull_held|engine_output|score|dps_rel|index)(_|$)", re.I)
IDENTITY_PATTERNS = [
    (re.compile(r"https?://", re.I), "a URL"),
    (re.compile(r"(?<![A-Za-z0-9])@[A-Za-z0-9_]{2,}"), "an @handle"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "an email address"),
]
IDENTITY_KEYS = {"author", "author_handle", "handle", "source_url", "url", "name", "forum_user"}
UNIT_REQUIRED = ("unit_id", "consent", "claim", "era", "engine_family", "path", "sheet", "in_calibration",
                 "added_before_freeze_blind", "exclusion")
CLAIM_REQUIRED = ("kind", "value", "bound", "demonstrated", "demonstration", "context")
SHEET_NUMERIC_ONLY = True


class RankError(Exception):
    """User-facing failure; the message ends with a 'Fix:' sentence."""


# --------------------------------------------------------------------------- files and hashes
def canonical(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(path: Path) -> str:
    """Hash of the canonical JSON of a file, so that reformatting never changes a frozen hash but any value change does."""
    return sha256_bytes(canonical(load_json(path)))


def load_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise RankError(f"{path} is missing. Fix: create it (see the module docstring).") from None
    except ValueError as e:
        raise RankError(f"{path} is not valid JSON ({e}). Fix: repair the file.") from None


def write_json(path: Path, obj, readonly: bool = False, sort_keys: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        os.chmod(path, 0o644)
    path.write_text(json.dumps(obj, indent=1, sort_keys=sort_keys, ensure_ascii=False) + "\n", encoding="utf-8")
    if readonly:
        os.chmod(path, 0o444)


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- the metric (pure)
def _pair_score(c1, c2, p1, p2, gap_min):
    """(qualifies, score x2). score x2 is 2 for concordant, 1 for a predictor tie, 0 for discordant."""
    d = c1 - c2
    if abs(d) < gap_min:
        return False, 0
    if p1 == p2:
        return True, 1
    return True, 2 if (d > 0) == (p1 > p2) else 0


def concordance(claims: list, preds: list, gap_min: float = 1) -> tuple:
    """(score2, pairs): score2 = twice the concordance sum (concordant 2, tie 1), pairs = qualifying pair count."""
    s = n = 0
    for i, j in itertools.combinations(range(len(claims)), 2):
        q, sc = _pair_score(claims[i], claims[j], preds[i], preds[j], gap_min)
        if q:
            n += 1
            s += sc
    return s, n


def c_value(score2: int, pairs: int):
    return None if pairs == 0 else score2 / (2 * pairs)


def _ge(score2, pairs, obs2, obs_pairs) -> bool:
    """C(perm) >= C(observed) by integer cross-multiplication; zero pairs never count."""
    if pairs == 0 or obs_pairs == 0:
        return False
    return score2 * obs_pairs >= obs2 * pairs


def permutation_p(claims: list, preds: list, gap_min: float = 1, limit_exact: int = 9, samples: int = 200000, seed: int = 20261121) -> dict:
    """Share of claim permutations (identity included) with C >= the observed C. Exact for <= limit_exact units."""
    n = len(claims)
    obs2, obs_pairs = concordance(claims, preds, gap_min)
    if obs_pairs == 0:
        return {"p": None, "method": "none", "permutations": 0}
    hits = total = 0
    if n <= limit_exact:
        for perm in itertools.permutations(claims):
            s2, np_ = concordance(perm, preds, gap_min)
            total += 1
            hits += _ge(s2, np_, obs2, obs_pairs)
        return {"p": hits / total, "method": "exact", "permutations": total}
    rng = random.Random(seed)
    idx = list(range(n))
    hits = 1  # identity
    for _ in range(samples):
        rng.shuffle(idx)
        s2, np_ = concordance([claims[k] for k in idx], preds, gap_min)
        hits += _ge(s2, np_, obs2, obs_pairs)
    return {"p": hits / (samples + 1), "method": f"sampled({samples}, seed {seed})", "permutations": samples + 1}


def chance_pass(claims: list, gap_min: float, c_min: float, limit_exact: int = 9, samples: int = 200000, seed: int = 20261121) -> dict:
    """Probability that a predictor with no information (distinct values) reaches C >= c_min on these claim values.

    The predictor order is fixed (unit order); the claim values are permuted. Zero qualifying pairs never pass."""
    n = len(claims)
    preds = list(range(n))
    thr2 = c_min * 2

    def ok(perm):
        s2, np_ = concordance(perm, preds, gap_min)
        return np_ > 0 and s2 >= thr2 * np_ - 1e-9

    if n <= limit_exact:
        hit = total = 0
        for perm in itertools.permutations(claims):
            total += 1
            hit += ok(perm)
        return {"chance": hit / total if total else None, "method": "exact", "permutations": total}
    rng = random.Random(seed)
    idx = list(range(n))
    hit = 0
    for _ in range(samples):
        rng.shuffle(idx)
        hit += ok([claims[k] for k in idx])
    return {"chance": hit / samples, "method": f"sampled({samples}, seed {seed})", "permutations": samples}


# --------------------------------------------------------------------------- manifest
def clean_exclusion(unit: dict, constants: dict) -> str | None:
    """Reason a unit is not in the primary population, or None. Derived from the manifest alone (no model output)."""
    if unit.get("exclusion"):
        return str(unit["exclusion"])
    if not unit["claim"].get("demonstrated"):
        return "claim not demonstrated"
    if unit.get("in_calibration"):
        return "in calibration"
    if constants.get("require_blind") and not unit.get("added_before_freeze_blind"):
        return "not selected blind"
    return None


def primary_units(manifest: dict, constants: dict) -> list:
    return [u for u in manifest["units"] if clean_exclusion(u, constants) is None]


def _scan_identity(value, where: str, problems: list) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if str(k).lower() in IDENTITY_KEYS:
                problems.append(f"{where}.{k}: identity field in the public manifest")
            if OUTPUT_KEYS.search(str(k)):
                problems.append(f"{where}.{k}: looks like a model output field")
            _scan_identity(v, f"{where}.{k}", problems)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _scan_identity(v, f"{where}[{i}]", problems)
    elif isinstance(value, str):
        for rx, what in IDENTITY_PATTERNS:
            if rx.search(value):
                problems.append(f"{where}: contains {what}")


def _check_unit(u: dict, seen: set, consent_ids: set, problems: list) -> None:
    """Schema, claim, sheet, consent and identity checks of one manifest unit."""
    uid = u.get("unit_id", "?")
    for k in UNIT_REQUIRED:
        if k not in u:
            problems.append(f"{uid}: missing field {k}")
    if uid in seen:
        problems.append(f"{uid}: duplicate unit id")
    seen.add(uid)
    claim = u.get("claim") or {}
    for k in CLAIM_REQUIRED:
        if k not in claim:
            problems.append(f"{uid}: claim lacks {k}")
    if claim.get("bound") not in ("lower", "exact", "upper"):
        problems.append(f"{uid}: claim.bound must be lower, exact or upper")
    if not isinstance(claim.get("value"), int) or not 1 <= claim.get("value", 0) <= 10:
        problems.append(f"{uid}: claim.value must be an integer skull 1..10")
    if not isinstance(claim.get("demonstrated"), bool):
        problems.append(f"{uid}: claim.demonstrated must be true or false")
    sheet = u.get("sheet")
    if not isinstance(sheet, dict) or not sheet:
        problems.append(f"{uid}: sheet missing")
    elif SHEET_NUMERIC_ONLY and any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in sheet.values()):
        problems.append(f"{uid}: sheet must hold numbers only")
    if u.get("consent") and uid not in consent_ids:
        problems.append(f"{uid}: consent is true but the unit has no consent.json entry")
    _scan_identity({k: v for k, v in u.items() if k != "consent"}, uid, problems)


def manifest_check(manifest: dict, constants: dict, consent: dict | None = None) -> dict:
    """Schema, inclusion rules, anonymisation. Returns {problems, counts, shortfall}; never raises on a bad manifest."""
    problems: list = []
    units = manifest.get("units")
    if not isinstance(units, list):
        return {"problems": ["manifest has no units list"], "counts": {}, "shortfall": None}
    consent_ids = set((consent or {}).get("units", {}) if isinstance(consent, dict) else [])
    seen = set()
    for u in units:
        _check_unit(u, seen, consent_ids, problems)
    _scan_identity({k: v for k, v in manifest.items() if k != "units"}, "manifest", problems)
    clean = primary_units(manifest, constants)
    pairs = sum(1 for a, b in itertools.combinations(clean, 2)
                if abs(a["claim"]["value"] - b["claim"]["value"]) >= constants.get("gap_min", 1))
    short = {"clean_units": max(0, constants.get("min_clean_units", 8) - len(clean)),
             "pairs": max(0, constants.get("min_pairs", 20) - pairs)}
    return {"problems": problems,
            "counts": {"units": len(units), "primary_units": len(clean), "qualifying_pairs": pairs,
                       "in_calibration": sum(1 for u in units if u.get("in_calibration")),
                       "not_demonstrated": sum(1 for u in units if u.get("claim", {}).get("demonstrated") is False)},
            "shortfall": short if (short["clean_units"] or short["pairs"]) else None}


def load_inputs(rank_dir: Path = RANK_DIR) -> tuple:
    constants = load_json(rank_dir / "constants.json")
    manifest = load_json(rank_dir / "manifest.json")
    cp = rank_dir / "consent.json"
    consent = load_json(cp) if cp.exists() else {"units": {}}
    return constants, manifest, consent


# --------------------------------------------------------------------------- engine access (lazy, stubbed in tests)
def _ensure_fresh_cache() -> None:
    sys.path.insert(0, str(ROOT))
    try:
        from ddoengine import cache
    except Exception as e:  # pragma: no cover  # noqa: BLE001 - the engine import can fail in many ways; all are reported as one RankError
        raise RankError(f"the engine cannot be imported ({e}). Fix: run from a full checkout.") from None
    if not cache.cache_is_fresh():
        raise RankError("the data cache is stale or missing, and loading it would rebuild it silently. "
                        "Fix: stop; rebuild the cache deliberately (python3 -m ddoengine.cache --force) and rerun.")


def _default_predictor(unit: dict, constants: dict):
    """Band midpoint of skull_held for the unit's claim context, from the declared-sheet path (survival.evaluate)."""
    sys.path.insert(0, str(ROOT))
    from ddoengine import survival
    try:
        from ddoengine import damage
        place = {e: spec["place"]["mid"] for e, spec in damage.ENGINES.items()}
    except Exception:  # noqa: BLE001 - optional engine table: without it the placement map is empty
        place = {}
    ctx_map = constants.get("predictor_context_map", {"solo_current": "solo_current", "solo": "solo_current", "solo_old": "solo_old"})
    ctx = ctx_map.get(unit["claim"]["context"], "solo_current")
    idx = place.get(unit.get("engine"), survival.DEFAULT_DPS_IDX[survival.CALIBRATION_ANCHOR])
    ev = survival.evaluate({"values": dict(unit["sheet"])}, {"content": "quests"}, float(idx),
                           {"role": "tank" if unit.get("engine") == "tank" else None})
    band = ev["skull"].get(ctx)
    return None if band is None else float(band[1])


def _default_engine_info() -> dict:
    """engine_version, data_version and behaviour fingerprint, computed on the current checkout."""
    _ensure_fresh_cache()
    sys.path.insert(0, str(ROOT))
    from tools.validation import fingerprint as fp  # noqa: E402  (tools/validation is a package for this import)
    return fp.engine_info()


PREDICTOR = _default_predictor
ENGINE_INFO = _default_engine_info


def predictions(units: list, constants: dict) -> dict:
    """{unit_id: predicted skull (float) or None}. The default predictor refuses on a stale cache first."""
    if PREDICTOR is _default_predictor:
        _ensure_fresh_cache()
    out = {}
    for u in units:
        try:
            out[u["unit_id"]] = PREDICTOR(u, constants)
        except ValueError:      # a sheet the model cannot read (no HP, PRR or MRR): no prediction, the unit drops out
            out[u["unit_id"]] = None
    return out


# --------------------------------------------------------------------------- the computation (pure given predictions)
def classify(c, p, n_units: int, n_pairs: int, constants: dict) -> str:
    if n_units < constants["min_clean_units"] or n_pairs < constants["min_pairs"] or c is None:
        return "underpowered"
    if c >= constants["pass_C_min"] and p is not None and p <= constants["pass_p_max"]:
        return "pass"
    return "fail_weak" if c >= constants["downgrade_C_below"] else "fail_bad"


def _eval_set(units: list, preds: dict, constants: dict, gap_min=None) -> dict:
    gm = constants["gap_min"] if gap_min is None else gap_min
    rows = [u for u in units if preds.get(u["unit_id"]) is not None]
    claims = [u["claim"]["value"] for u in rows]
    pr = [preds[u["unit_id"]] for u in rows]
    s2, n_pairs = concordance(claims, pr, gm)
    c = c_value(s2, n_pairs)
    perm = permutation_p(claims, pr, gm, samples=constants.get("sample_permutations", 200000), seed=constants.get("seed", 20261121))
    pair_list = []
    for i, j in itertools.combinations(range(len(rows)), 2):
        q, sc = _pair_score(claims[i], claims[j], pr[i], pr[j], gm)
        if q:
            pair_list.append({"a": rows[i]["unit_id"], "b": rows[j]["unit_id"],
                              "outcome": {2: "concordant", 1: "tie", 0: "discordant"}[sc]})
    return {"n_units": len(rows), "n_pairs": n_pairs, "C": c, "p": perm["p"], "p_method": perm["method"],
            "pairs": pair_list, "concordant_equiv": s2 / 2}


def compute(manifest: dict, constants: dict, preds: dict) -> dict:
    """Deterministic core of a run (no timestamps): primary result plus the secondary tables."""
    prim = primary_units(manifest, constants)
    excluded = [{"unit_id": u["unit_id"], "reason": clean_exclusion(u, constants)} for u in manifest["units"]
                if clean_exclusion(u, constants)]
    no_pred = [u["unit_id"] for u in prim if preds.get(u["unit_id"]) is None]
    prim_ok = [u for u in prim if preds.get(u["unit_id"]) is not None]
    main = _eval_set(prim_ok, preds, constants)
    status = classify(main["C"], main["p"], main["n_units"], main["n_pairs"], constants)
    sec = {}
    allu = [u for u in manifest["units"] if u["claim"]["demonstrated"]]
    sec["all_units_incl_calibration"] = _eval_set(allu, preds, constants)
    sec["gap_min_2"] = _eval_set(prim_ok, preds, constants, gap_min=2)
    sec["melee_only"] = _eval_set([u for u in prim_ok if u["engine_family"] == "melee"], preds, constants)
    sec["blind_only"] = _eval_set([u for u in prim_ok if u.get("added_before_freeze_blind")], preds, constants)
    sec["by_era"] = {era: _eval_set([u for u in prim_ok if u["era"] == era], preds, constants)
                     for era in sorted({u["era"] for u in prim_ok})}
    sec["m1b_pipeline_units"] = _eval_set([u for u in prim_ok if u.get("pipeline_build")], preds, constants)
    units_out = [{"unit_id": u["unit_id"], "claim": u["claim"]["value"], "predicted": preds.get(u["unit_id"])} for u in prim]
    return {"status": status, "C": main["C"], "p": main["p"], "p_method": main["p_method"], "n_units": main["n_units"],
            "n_pairs": main["n_pairs"], "concordant_pairs_equiv": main["concordant_equiv"], "pairs": main["pairs"],
            "units": units_out, "excluded": excluded, "no_prediction": no_pred, "secondary": sec,
            "chance_pass_at_freeze": chance_table(prim_ok, constants)}


def chance_table(units: list, constants: dict) -> dict:
    claims = [u["claim"]["value"] for u in units]
    out = {}
    for gap in (1, 2):
        for thr in (0.75, constants["pass_C_min"]):
            r = chance_pass(claims, gap, thr, samples=constants.get("sample_permutations", 200000), seed=constants.get("seed", 20261121))
            out[f"gap>={gap},C>={thr:g}"] = r["chance"]
    out["n_units"] = len(units)
    out["method"] = "exact" if len(units) <= 9 else "sampled"
    return out


# --------------------------------------------------------------------------- git
def _git(*args, cwd: Path = ROOT) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RankError(f"git {' '.join(args)} failed ({r.stderr.strip()}). Fix: run inside the repository.")
    return r.stdout.strip()


def tree_is_dirty(cwd: Path = ROOT) -> bool:
    return bool(_git("status", "--porcelain", "--untracked-files=no", cwd=cwd))


# --------------------------------------------------------------------------- freeze, run, monitor
def freeze_records(rank_dir: Path) -> dict:
    p = rank_dir / "FREEZE.json"
    return load_json(p) if p.exists() else {"freezes": {}}


def do_freeze(rank_dir: Path, note: str, approval_ref: str, freeze_id: str | None = None, allow_dirty: bool = False) -> dict:
    constants, manifest, consent = load_inputs(rank_dir)
    chk = manifest_check(manifest, constants, consent)
    if chk["problems"]:
        raise RankError("manifest-check fails: " + "; ".join(chk["problems"][:5]) + ". Fix: repair the manifest, then freeze.")
    if not allow_dirty and tree_is_dirty():
        raise RankError("the git worktree has uncommitted changes. Fix: commit them, then freeze.")
    if not approval_ref:
        raise RankError("no owner approval reference. Fix: pass --approval-ref <commit of the decisions log>.")
    rec = freeze_records(rank_dir)
    fid = freeze_id or f"F{len(rec['freezes']) + 1}"
    if fid in rec["freezes"]:
        raise RankError(f"freeze {fid} exists. Fix: a new freeze needs a new id and a written reason.")
    if rec["freezes"] and not note.strip():
        raise RankError("a second freeze needs a written reason. Fix: pass --note \"<why>\".")
    info = ENGINE_INFO()
    rec["freezes"][fid] = {"freeze_id": fid, "constants_sha256": sha256_file(rank_dir / "constants.json"),
                           "manifest_sha256": sha256_file(rank_dir / "manifest.json"), "git_commit": _git("rev-parse", "HEAD"),
                           "engine_version": info.get("engine_version"), "data_version": info.get("data_version"),
                           "behavior_fingerprint": info.get("behavior_fingerprint"), "utc": utc_now(),
                           "approval_ref": approval_ref, "note": note}
    write_json(rank_dir / "FREEZE.json", rec)
    return rec["freezes"][fid]


def do_run(rank_dir: Path, freeze_id: str, allow_dirty: bool = False) -> dict:
    constants, manifest, consent = load_inputs(rank_dir)
    rec = freeze_records(rank_dir)["freezes"].get(freeze_id)
    if not rec:
        raise RankError(f"no freeze {freeze_id}. Fix: run freeze first.")
    res_path = rank_dir / "results" / f"{freeze_id}.json"
    if res_path.exists():
        raise RankError(f"{res_path.name} exists: the test ran once for this freeze. Fix: a re-run needs a new freeze id with a documented reason.")
    if sha256_file(rank_dir / "constants.json") != rec["constants_sha256"] or sha256_file(rank_dir / "manifest.json") != rec["manifest_sha256"]:
        raise RankError("constants or manifest differ from the freeze record. Fix: restore them or freeze again with a reason.")
    if not allow_dirty and tree_is_dirty():
        raise RankError("the git worktree has uncommitted changes. Fix: commit them, then run.")
    info = ENGINE_INFO()
    if info.get("behavior_fingerprint") != rec["behavior_fingerprint"]:
        raise RankError("the behaviour fingerprint moved since the freeze (the engine changed). Fix: freeze again with the reason.")
    preds = predictions(manifest["units"], constants)
    out = compute(manifest, constants, preds)
    out.update({"freeze_id": freeze_id, "code_sha": _git("rev-parse", "HEAD"), "utc": utc_now(),
                "constants_sha256": rec["constants_sha256"], "manifest_sha256": rec["manifest_sha256"],
                "behavior_fingerprint": rec["behavior_fingerprint"]})
    write_json(res_path, out, readonly=True)
    return out


def do_monitor(rank_dir: Path) -> dict:
    constants, manifest, _ = load_inputs(rank_dir)
    preds = predictions(manifest["units"], constants)
    out = compute(manifest, constants, preds)
    mon = {"label": "regression monitor (not a second test)", "C": out["C"], "n_units": out["n_units"], "n_pairs": out["n_pairs"],
           "alert_C": constants["monitor_alert_C"], "alert": out["C"] is not None and out["C"] < constants["monitor_alert_C"],
           "utc": utc_now()}
    write_json(rank_dir / "monitor.json", mon)
    return mon


# --------------------------------------------------------------------------- registry state and verify
def _freeze_order(fid: str) -> int:
    m = re.match(r"F(\d+)$", fid)
    return int(m.group(1)) if m else 0


def derive_state(rank_dir: Path, current_fingerprint: str | None = None, fingerprint_checked: bool = True) -> dict:
    """State of the registry from the files: {state, reason, latest_freeze, status, ...}. S0 when nothing proves otherwise."""
    rec = freeze_records(rank_dir)["freezes"]
    resdir = rank_dir / "results"
    results = {p.stem: load_json(p) for p in sorted(resdir.glob("F*.json"))} if resdir.exists() else {}
    if not results:
        return {"state": "S0", "reason": "no result file", "latest_freeze": None, "status": None}
    fid = max(results, key=_freeze_order)
    res = results[fid]
    status = res.get("status")
    state = STATE_OF_STATUS.get(status, "S0")
    reason = f"latest result {fid} has status {status}"
    if rec and max(rec, key=_freeze_order) != fid and _freeze_order(max(rec, key=_freeze_order)) > _freeze_order(fid):
        return {"state": "S0", "reason": "newer freeze has no result", "latest_freeze": fid, "status": status}
    if state == "S1":
        frozen = rec.get(fid, {}).get("behavior_fingerprint")
        if fingerprint_checked and current_fingerprint != frozen:
            state, reason = "S0", f"revert rule: behaviour fingerprint changed after the {fid} pass"
        else:
            mp = rank_dir / "monitor.json"
            if mp.exists():
                mon = load_json(mp)
                if mon.get("alert"):
                    state, reason = "S0", "revert rule: regression monitor below its alert level"
    return {"state": state, "reason": reason, "latest_freeze": fid, "status": status}


def verify(rank_dir: Path = RANK_DIR, claims_path: Path = CLAIMS_PATH, skip_fingerprint: bool = False) -> dict:
    """Integrity checks for CI and the release check. Returns {ok, problems, notes, derived}."""
    problems: list = []
    notes: list = []
    constants, manifest, consent = load_inputs(rank_dir)
    chk = manifest_check(manifest, constants, consent)
    problems += [f"manifest: {p}" for p in chk["problems"]]
    rec = freeze_records(rank_dir)["freezes"]
    resdir = rank_dir / "results"
    results = sorted(p.stem for p in resdir.glob("F*.json")) if resdir.exists() else []
    for fid in results:
        if fid not in rec:
            problems.append(f"result {fid} has no freeze record")
    for fid, r in rec.items():
        if fid not in results:
            notes.append(f"freeze {fid} has no result yet (the run is still to be made)")
        if sha256_file(rank_dir / "constants.json") != r["constants_sha256"] and fid == max(rec, key=_freeze_order):
            problems.append(f"constants.json changed after freeze {fid} (a constant moves only with a new freeze id)")
        if sha256_file(rank_dir / "manifest.json") != r["manifest_sha256"] and fid == max(rec, key=_freeze_order):
            problems.append(f"manifest.json changed after freeze {fid}")
    for fid in results:
        mode = (resdir / f"{fid}.json").stat().st_mode & 0o222
        if mode:
            problems.append(f"results/{fid}.json is writable; results are written once and kept read-only")
    fingerprint_now, checked = None, False
    if rec and not skip_fingerprint:
        try:
            fingerprint_now, checked = ENGINE_INFO().get("behavior_fingerprint"), True
        except RankError as e:
            problems.append(f"fingerprint not computed: {e}")
    elif rec:
        notes.append("fingerprint not checked (--skip-fingerprint)")
    derived = derive_state(rank_dir, fingerprint_now, checked)
    claims = load_json(claims_path)
    if claims.get("state") != derived["state"]:
        problems.append(f"claims.json state is {claims.get('state')} but the files derive {derived['state']} ({derived['reason']})")
    if claims.get("m1b") not in claims.get("m1b_values", []):
        problems.append("claims.json m1b is not one of its allowed values")
    for cid, c in claims.get("claims", {}).items():
        if cid != "C-BAND-RANK" and c.get("allowed") and not c.get("baseline") and not c.get("approved_ref"):
            problems.append(f"claim {cid} is allowed without baseline or an owner approved_ref")
    band = claims.get("claims", {}).get("C-BAND-RANK", {})
    if band.get("allowed") and derived["state"] != "S1":
        problems.append("C-BAND-RANK is allowed but the state is not S1")
    if derived["state"] == "S1" and not band.get("allowed"):
        notes.append("state is S1 but C-BAND-RANK is not yet allowed: run `apply` to set it")
    return {"ok": not problems, "problems": problems, "notes": notes, "derived": derived}


def apply_state(rank_dir: Path = RANK_DIR, claims_path: Path = CLAIMS_PATH, skip_fingerprint: bool = False) -> dict:
    """Write the derived state (and C-BAND-RANK.allowed) into claims.json. The only sanctioned writer of those two fields."""
    claims = load_json(claims_path)
    fingerprint_now, checked = None, False
    if freeze_records(rank_dir)["freezes"] and not skip_fingerprint:
        fingerprint_now, checked = ENGINE_INFO().get("behavior_fingerprint"), True
    d = derive_state(rank_dir, fingerprint_now, checked)
    claims["state"] = d["state"]
    claims["claims"]["C-BAND-RANK"]["allowed"] = d["state"] == "S1"
    write_json(claims_path, claims, sort_keys=False)
    return d


# --------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("manifest-check", "chance", "monitor", "verify", "apply"):
        s = sub.add_parser(name)
        if name in ("verify", "apply"):
            s.add_argument("--skip-fingerprint", action="store_true")
    f = sub.add_parser("freeze")
    f.add_argument("--note", default="")
    f.add_argument("--approval-ref", default="")
    f.add_argument("--freeze-id")
    r = sub.add_parser("run")
    r.add_argument("--freeze-id", required=True)
    ap.add_argument("--rank-dir", default=str(RANK_DIR), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    rd = Path(a.rank_dir)
    try:
        if a.cmd == "manifest-check":
            c, m, cs = load_inputs(rd)
            res = manifest_check(m, c, cs)
            print(json.dumps(res["counts"]))
            for p in res["problems"]:
                print(f"PROBLEM {p}")
            if res["shortfall"]:
                print(f"SHORTFALL {json.dumps(res['shortfall'])}: the test would be underpowered; add blind demonstrated units before the freeze")
            return 1 if res["problems"] else 0
        if a.cmd == "chance":
            c, m, _ = load_inputs(rd)
            print(json.dumps({"primary": chance_table(primary_units(m, c), c),
                              "all_demonstrated": chance_table([u for u in m["units"] if u["claim"]["demonstrated"]], c)}, indent=1, sort_keys=True))
            return 0
        if a.cmd == "freeze":
            print(json.dumps(do_freeze(rd, a.note, a.approval_ref, a.freeze_id), indent=1))
            return 0
        if a.cmd == "run":
            out = do_run(rd, a.freeze_id)
            print(json.dumps({k: out[k] for k in ("freeze_id", "status", "C", "p", "n_units", "n_pairs")}, indent=1))
            return 0
        if a.cmd == "monitor":
            print(json.dumps(do_monitor(rd), indent=1))
            return 0
        if a.cmd == "apply":
            print(json.dumps(apply_state(rd, skip_fingerprint=a.skip_fingerprint), indent=1))
            return 0
        res = verify(rd, skip_fingerprint=a.skip_fingerprint)
        for p in res["problems"]:
            print(f"PROBLEM {p}")
        for n in res["notes"]:
            print(f"NOTE {n}")
        print(f"derived state {res['derived']['state']}: {res['derived']['reason']}")
        return 0 if res["ok"] else 1
    except RankError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
