"""Public entry points: ``check_answer``, ``write_answer`` and ``audit_answer_dir``.  Depends on ``core``, ``render``, ``runs``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .base import GateResult, _msg, _read_json, ROOT
from .runs import _env_of, _read_tools_log
from .core import _check_core
from .render import render_markdown


def check_answer(answer: dict, ctx_or_runs, *, deep: bool = True, tier2: bool | None = None) -> GateResult:
    """Gate one answer against the session's run folders (``ToolContext`` or ``{"runs", "kb_seen", "kb_numbers", ...}``).

    ``deep=True`` re-checks every proposal with the engine (legal strict, ddodata, re-evaluation of the sheet vector as the generator does at
    export); ``tier2=True`` (or env ``DDO_GATE_TIER2=1``) also re-evaluates tier 2 (about 5 s per proposal). Deterministic: same input, same verdict."""
    if tier2 is None:
        tier2 = os.environ.get("DDO_GATE_TIER2") == "1"
    return _check_core(answer, _env_of(ctx_or_runs), deep=deep, tier2=bool(tier2))


def write_answer(result: GateResult, answer_dir) -> dict:
    """Write ``answer.json``, ``answer.md`` and byte-identical ``builds/NN-tag.build.txt`` copies of a passing result into ``answer_dir``."""
    if not result.ok or result.record is None:
        raise ValueError("only a passing GateResult can be written. Fix: check result.ok first.")
    d = Path(answer_dir)
    d.mkdir(parents=True, exist_ok=True)
    rec = result.record
    for p in rec.get("proposals") or []:
        src = ROOT / p["build_file"]
        if src.is_file():
            (d / "builds").mkdir(exist_ok=True)
            data = src.read_bytes()
            (d / "builds" / f"{p['proposal_id']}.build.txt").write_bytes(data)
    (d / "answer.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (d / "answer.md").write_text(result.markdown or "", encoding="utf-8", newline="\n")
    return {"answer_json": str(d / "answer.json"), "answer_md": str(d / "answer.md")}


def audit_answer_dir(answer_dir, *, deep: bool = True, tier2: bool | None = None) -> GateResult:
    """Independent re-gate of a delivered folder from ``answer.json`` alone (recorded run ids, roots, kb ids, numbers, raw texts)."""
    d = Path(answer_dir)
    p = d / "answer.json"
    if not p.is_file():
        return GateResult(False, [_msg("audit.missing", f"{p} does not exist. Fix: audit a folder the runner delivered.", "")])
    try:
        rec = _read_json(p)
    except (ValueError, OSError) as exc:
        return GateResult(False, [_msg("audit.missing", f"answer.json cannot be read ({type(exc).__name__}). Fix: audit an intact answer folder.", "")])
    if rec.get("status") not in ("answered", "short", "refused"):
        return GateResult(False, [_msg("gate_refused", f"the record has status {rec.get('status')!r}: it was never delivered. Fix: nothing to audit.", "status")], record=rec)
    tm = rec.get("templates") or {}
    answer = {"status": rec["status"], "language": rec.get("language"), "summary": tm.get("summary", rec.get("summary"))}
    if rec.get("intent") is not None:
        answer["intent"] = rec["intent"]
    if rec["status"] == "refused":
        answer["refusal"] = rec.get("refusal")
    else:
        answer["proposals"] = [{"run_id": q["run_id"], "proposal_id": q["proposal_id"], **{k: v for k, v in (tm.get("proposals") or [{}] * 9)[i].items() if v is not None},
                                **({"citations": q["citations"]} if q.get("citations") else {})} for i, q in enumerate(rec.get("proposals") or [])]
        if rec.get("short_reason"):
            answer["short_reason"] = rec["short_reason"]
    ctx = {"runs": {rid: {"root": v.get("root")} for rid, v in (rec.get("runs") or {}).items()}, "kb_seen": rec.get("kb_seen") or [], "kb_numbers": rec.get("kb_numbers") or [],
           "request": rec.get("request"), "answer_dir": None, "answer_id": rec.get("answer_id"), "access": rec.get("access"),
           "cold_used": rec.get("cold_used"), "cold_budget": rec.get("cold_budget")}
    env = _env_of(ctx)
    env.tools_log = _read_tools_log(d)
    if tier2 is None:
        tier2 = os.environ.get("DDO_GATE_TIER2") == "1"
    res = _check_core(answer, env, deep=deep, tier2=bool(tier2))
    if not res.ok:
        return res
    errs = []
    for q, new in zip(rec.get("proposals") or [], res.record["proposals"]):
        if q.get("build_sha256") != new["build_sha256"]:
            errs.append(_msg("run.modified", f"the build file of {q['run_id']}/{q['proposal_id']} changed after delivery. Fix: regenerate the answer.", "proposals"))
        for k in ("fingerprint", "values", "display", "explanation", "title", "flags"):
            if q.get(k) != new.get(k):
                errs.append(_msg("audit.mismatch", f"{k} of {q['run_id']}/{q['proposal_id']} differs from the engine output now. Fix: regenerate the answer.", "proposals"))
    for k in ("summary", "status", "language"):
        if rec.get(k) != res.record.get(k):
            errs.append(_msg("audit.mismatch", f"{k} differs from the re-rendered record. Fix: regenerate the answer.", k))
    md = d / "answer.md"
    if md.is_file() and md.read_text(encoding="utf-8") != render_markdown(rec):
        errs.append(_msg("audit.mismatch", "answer.md is not the deterministic rendering of answer.json. Fix: regenerate it with render_markdown.", "answer.md"))
    if errs:
        return GateResult(False, errs, res.warnings, res.record, res.markdown)
    return res
