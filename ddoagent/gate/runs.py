"""Run folders and the session environment: cache roots, ``locate_run``, ``_Loaded``, the declared intent against the run intent, the deep
engine re-verification of a proposal (``_verify``, ``_ddodata_errors``) and ``_Env`` (``_env_of``).  Depends on ``base``.
``cache_roots`` and ``_versions_key`` live here but are patched on the package (tests), so readers look them up through ``_gate_pkg()``.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .base import _gate_pkg, EXTRA_CACHE_ROOTS, _FALLBACK_CACHE_ROOTS, ID_RUN, _msg, _read_json, ROOT


def _tools():
    try:
        from ddoagent import tools
        return tools
    except Exception:       # noqa: BLE001 - a sibling module that is missing or half written must not break the gate
        return None


def cache_roots() -> list:
    t = _tools()
    base = tuple(getattr(t, "CACHE_ROOTS", ()) or ()) if t else ()
    return [Path(p) for p in (base or _FALLBACK_CACHE_ROOTS)] + [Path(p) for p in EXTRA_CACHE_ROOTS]


def _resolve_root_hint(hint) -> Path | None:
    if not hint:
        return None
    p = Path(str(hint))
    p = (ROOT / p) if not p.is_absolute() else p
    try:
        rp = p.resolve()
    except OSError:
        return None
    for root in _gate_pkg().cache_roots():
        try:
            if rp == root.resolve():
                return rp
        except OSError:
            continue
    return None


def locate_run(run_id: str, hint_root=None) -> Path | None:
    """The run folder of ``run_id`` under a cache root (never a user-supplied path); symlinks that leave the root are refused."""
    if not isinstance(run_id, str) or not ID_RUN.match(run_id):
        return None
    roots = []
    h = _resolve_root_hint(hint_root)
    if h is not None:
        roots.append(h)
    roots += [r for r in _gate_pkg().cache_roots() if r not in roots]
    for root in roots:
        cand = root / run_id
        try:
            if cand.is_dir() and (cand / "run.json").is_file():
                rc = cand.resolve()
                if rc.parent == root.resolve():
                    return rc
        except OSError:
            continue
    return None


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _versions_key() -> str | None:
    try:
        from ddoengine import objectives
        return objectives.versions_key()
    except Exception:       # noqa: BLE001 - the engine may be absent or half installed: no versions key then
        return None


@dataclass
class _Loaded:
    run_id: str
    proposal_id: str
    run_dir: Path
    run: dict
    pjson: dict
    build_path: Path
    build_bytes: bytes
    n_delivered: int


_AGENT_INTENT_KEYS = {"engine", "role", "races", "must_classes", "ban_classes", "content", "past_lives", "tomes", "n_proposals", "leveling",
                      "first_life", "past_lives_spec", "point_buy", "skull", "min_skull", "alignment", "packs"}


def _intent_of_declared(d) -> "object":
    """``objectives.Intent`` the declared AgentIntent dict maps to (tools.parse_agent_intent when present, else the same mapping)."""
    t = _tools()
    if t is not None and hasattr(t, "parse_agent_intent"):
        return t.parse_agent_intent(d).to_intent()
    from ddoengine import objectives
    if not isinstance(d, dict):
        raise ValueError("intent must be an object. Fix: pass the intent object run_generator returned.")
    bad = sorted(set(d) - _AGENT_INTENT_KEYS)
    if bad:
        raise ValueError(f"unknown intent field(s) {bad}. Fix: use only {sorted(_AGENT_INTENT_KEYS)}.")
    if "engine" not in d:
        raise ValueError("intent has no engine. Fix: pass the intent object run_generator returned.")
    eng = d["engine"]
    tup = lambda x: tuple(x) if x else ()            # noqa: E731
    return objectives.Intent(engine=eng, role=d.get("role") or ("dps" if eng not in ("tank", "healer") else eng),
                             races=tuple(d["races"]) if d.get("races") else None, must_classes=tup(d.get("must_classes")),
                             ban_classes=tup(d.get("ban_classes")), content=d.get("content", "vip"), past_lives=d.get("past_lives", "keep-seed"),
                             tomes=d.get("tomes", "endgame"), n_proposals=d.get("n_proposals", 4), budget=500 if eng == "caster" else 800,
                             rng_seed=1, workers=None, **({"leveling": d["leveling"]} if d.get("leveling") else {}))


def _intent_diff(declared, run_intent: dict) -> list:
    a = dataclasses.replace(declared, workers=None).to_dict()
    b = dict(run_intent)
    b["workers"] = None
    a["workers"] = None
    return [f"{k}: declared {a.get(k)!r}, run {b.get(k)!r}" for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]


_VERIFY_CACHE: dict = {}


def _rel_diff(a, b) -> float:
    worst = 0.0
    for x, y in zip(a or [], b or []):
        if x is None or y is None:
            if x is not y:
                return float("inf")
            continue
        worst = max(worst, abs(x - y) / max(abs(x), 1e-12))
    if len(a or []) != len(b or []):
        return float("inf")
    return worst


def _ddodata_errors(build_path: Path):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=str(ROOT))
    try:
        cp = subprocess.run([sys.executable, str(ROOT / "ddodata.py"), "check", str(build_path)], cwd=str(ROOT), env=env, capture_output=True,
                            text=True, encoding="utf-8", timeout=60)
    except subprocess.TimeoutExpired:
        return None, "ddodata.py check timed out after 60 s"
    out = cp.stdout or ""
    m = re.search(r"^## Erreurs \((\d+)\)", out, re.M)
    if cp.returncode != 0 or m is None:
        return None, f"ddodata.py check exited {cp.returncode}: {(cp.stderr or out).strip()[:200]}"
    n = int(m.group(1))
    lines = []
    if n:
        block = out.split(m.group(0), 1)[1].split("##", 1)[0]
        lines = [x.strip() for x in block.splitlines() if x.strip()][:3]
    return n, "; ".join(lines)


def _verify(ld: _Loaded, tier2: bool) -> dict:
    """Re-check one proposal with the engine: legal strict, ddodata, re-evaluation. Cached on the content hashes of the files."""
    key = (_sha256(ld.build_bytes), _sha256(json.dumps(ld.pjson, sort_keys=True).encode()), _sha256(json.dumps(ld.run.get("intent"), sort_keys=True).encode()), tier2)
    if key in _VERIFY_CACHE:
        return _VERIFY_CACHE[key]
    res = {"legal_ok": None, "legal_errors": [], "ddodata_errors": None, "ddodata_note": "", "fingerprint_equal": None, "vector_equal": None,
           "max_rel_diff": None, "tier2_equal": None, "crash": None}
    try:
        from ddoengine import cache, export, legal, objectives
        data = cache.load()
        acc_d = dict(ld.pjson.get("access") or {})
        acc_d["mode"] = "strict"
        access = legal.Access(**acc_d)
        intent = objectives.Intent.from_dict(ld.run["intent"])
        build = export.load_exported(ld.build_bytes.decode("utf-8"))
        lg = legal.check(build, data, access, detail="full")
        res["legal_ok"] = bool(lg.get("ok")) and not lg.get("errors")
        res["legal_errors"] = [str(e if isinstance(e, str) else (e.get("message") or e) if isinstance(e, dict) else e)[:240] for e in (lg.get("errors") or [])[:3]]
        res["fingerprint_equal"] = objectives.fingerprint(build) == ld.pjson.get("fingerprint")
        again = objectives.evaluate(build, intent, access=access, memo=objectives.Memo(persist=False))
        d1 = _rel_diff(ld.pjson.get("vector_tier1"), again.get("vector"))
        res["max_rel_diff"] = d1
        res["vector_equal"] = d1 <= 1e-9
        if tier2:
            full = objectives.evaluate(build, intent, "full", access=access, memo=objectives.Memo(persist=False))
            d2 = max(_rel_diff(ld.pjson.get("vector_tier2"), full.get("vector_full")), _rel_diff(ld.pjson.get("vector_tier2_lo"), full.get("vector_full_lo")))
            res["tier2_equal"] = d2 <= 1e-9
    except Exception as exc:      # noqa: BLE001 - reported as a gate error, never a crash of the gate
        res["crash"] = f"{type(exc).__name__}: {exc}"[:300]
    n, note = _ddodata_errors(ld.build_path)
    res["ddodata_errors"], res["ddodata_note"] = n, note
    _VERIFY_CACHE[key] = res
    return res


def _shallow_verify(ld: _Loaded) -> dict:
    ec = ld.pjson.get("export_checks") or {}
    lg = ld.pjson.get("legal") or {}
    return {"legal_ok": bool(lg.get("ok")) and not lg.get("errors") and bool(ec.get("legal_reloaded_ok")), "legal_errors": list(lg.get("errors") or [])[:3],
            "ddodata_errors": len(ec.get("ddodata_errors") or []) if ec.get("ddodata_errors") is not None else 0, "ddodata_note": "",
            "fingerprint_equal": bool(ec.get("fingerprint_equal")), "vector_equal": bool(ec.get("vector_equal_1e-9")), "max_rel_diff": ec.get("vector_max_rel_diff"),
            "tier2_equal": None, "crash": None}


def _verify_messages(ld: _Loaded, v: dict, where: str, deep: bool) -> list:
    out, tag = [], f"{ld.run_id}/{ld.proposal_id}"
    if v.get("crash"):
        out.append(_msg("proposal.vector", f"{tag} could not be re-checked by the engine ({v['crash']}). Fix: reference a proposal of an intact run folder returned by run_generator.", where))
        return out
    if not v["legal_ok"]:
        first = v["legal_errors"][0] if v["legal_errors"] else "legal.check refused it"
        out.append(_msg("proposal.legal", f"{tag} fails legal.check in strict mode ({first}). Fix: do not submit it; pick another proposal of the run.", where))
    if v["ddodata_errors"] is None:
        out.append(_msg("proposal.ddodata", f"{tag}: the ddodata check could not run ({v['ddodata_note']}). Fix: pick a proposal whose build file is intact.", where))
    elif v["ddodata_errors"]:
        out.append(_msg("proposal.ddodata", f"{tag}: ddodata.py check reports {v['ddodata_errors']} error(s) ({v['ddodata_note'][:160]}). Fix: do not submit it; pick another proposal of the run.", where))
    if not v["fingerprint_equal"]:
        out.append(_msg("proposal.vector", f"{tag}: the build file no longer has the fingerprint the generator recorded (the file was changed). Fix: reference only proposals as the generator wrote them.", where))
    if not v["vector_equal"]:
        out.append(_msg("proposal.vector", f"{tag}: re-evaluating the build gives a different objective vector than the stored one (max relative difference {v['max_rel_diff']}). Fix: reference only proposals as the generator wrote them.", where))
    if v.get("tier2_equal") is False:
        out.append(_msg("proposal.vector", f"{tag}: the tier-2 re-evaluation differs from the stored tier-2 vector. Fix: reference only proposals as the generator wrote them.", where))
    return out


@dataclass
class _Env:
    runs: dict
    kb_seen: set
    kb_numbers: set
    request: str | None = None
    answer_dir: Path | None = None
    answer_id: str | None = None
    access: str | None = None
    cold_used: int | None = None
    cold_budget: int | None = None
    tools_log: list | None = None


def _norm_kb(x: str) -> str:
    return str(x).strip().lower()[:8]


def _dec_set(nums) -> set:
    out = set()
    for n in nums or ():
        try:
            out.add(Decimal(str(n)))
        except Exception:       # noqa: BLE001 - ctx values come from tool results of any shape: a malformed number is skipped
            continue
    return out


def _read_tools_log(answer_dir) -> list | None:
    if not answer_dir:
        return None
    p = Path(answer_dir) / "tools.jsonl"
    if not p.is_file():
        return None
    out = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _env_of(ctx) -> _Env:
    live = False
    if isinstance(ctx, dict):
        g = ctx.get
        ad = g("answer_dir")
        env = _Env(runs=dict(g("runs") or {}), kb_seen={_norm_kb(x) for x in (g("kb_seen") or ())}, kb_numbers=_dec_set(g("kb_numbers")),
                   request=g("request"), answer_dir=Path(ad) if ad else None, answer_id=g("answer_id"), access=g("access"),
                   cold_used=g("cold_used"), cold_budget=g("cold_budget"))
    else:
        ad = getattr(ctx, "answer_dir", None)
        env = _Env(runs=dict(getattr(ctx, "session_runs", None) or {}), kb_seen={_norm_kb(x) for x in (getattr(ctx, "kb_seen", None) or ())},
                   kb_numbers=_dec_set(getattr(ctx, "kb_numbers", None)), answer_dir=Path(ad) if ad else None,
                   cold_used=getattr(ctx, "cold_used", None), cold_budget=getattr(ctx, "cold_budget", None))
        live = True
    if env.answer_dir is not None:
        env.answer_id = env.answer_id or env.answer_dir.name
        rq = env.answer_dir / "request.json"
        if env.request is None and rq.is_file():
            try:
                d = _read_json(rq)
                env.request = d.get("request")
                env.access = env.access or d.get("access")
            except (ValueError, OSError):
                pass
        env.tools_log = _read_tools_log(env.answer_dir)
        if env.tools_log is None and live:
            env.tools_log = []      # live session: no tools.jsonl yet means no tool was called yet (R17 refused a level without reading the schema)
    return env
