"""Tools 8 and 9: ``check_answer`` (dry run of the gate, never uses the repair) and ``submit_answer`` (gate, one repair, answer folder written
atomically).

Depends on ``constants``, ``core``, ``intent`` and ``runs``. ``_gate_module`` is read through ``core.pkg()`` (tests rebind it on the package).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .constants import MAX_CHECK_ANSWER_CALLS, ROOT
from .core import ToolContext, ToolError, _fix, _inside, _msg_dict, _ok, _read_json, _utc_now, _write_atomic, pkg
from .intent import parse_agent_intent


# --------------------------------------------------------------------------------------------------------------------------
# Tool 8: check_answer (dry run of the gate, round 6)
# --------------------------------------------------------------------------------------------------------------------------
def _log_dry_run(ctx: ToolContext, n: int, ok: bool, errors: list, warnings: list) -> None:
    path = Path(ctx.answer_dir) / "dryruns.json"
    log = _read_json(path)
    log = log if isinstance(log, list) else []
    log.append({"dry_run": n, "ok": ok, "errors": errors, "warnings": warnings})
    _write_atomic(path, json.dumps(log, indent=1, ensure_ascii=False))


def _check_result(ctx: ToolContext, errors: list, warnings: list) -> dict:
    n = ctx.dry_runs
    ok = not errors
    _log_dry_run(ctx, n, ok, errors, warnings)
    data = {"would_accept": ok, "dry_run": True, "errors": errors, "warnings": warnings, "checks_left": max(0, MAX_CHECK_ANSWER_CALLS - n),
            "repairs_left": ctx.repairs_left}
    notes = ["Dry run: nothing was submitted and no repair was used. " + ("Call submit_answer with exactly this answer." if ok else
             "Fix every listed error, then call check_answer again or submit_answer.")]
    return _ok("check_answer", data, notes=notes)


def _t_check_answer(ctx: ToolContext, args: dict) -> dict:
    if ctx.closed:
        raise _fix("submission_closed", "an answer was already accepted or finally refused.", "stop; do not call check_answer again.")
    if ctx.dry_runs >= MAX_CHECK_ANSWER_CALLS:
        raise _fix("check_limit", f"check_answer was already called {MAX_CHECK_ANSWER_CALLS} times.", "call submit_answer now with your best answer.")
    ctx.dry_runs += 1
    gate = pkg()._gate_module(ctx)
    if gate is None or not hasattr(gate, "check_answer"):
        raise _fix("gate_unavailable", "the answer gate (ddoagent.gate) is not installed.", "call submit_answer directly.")
    res = gate.check_answer(args["answer"], ctx)
    return _check_result(ctx, [_msg_dict(m) for m in (res.errors or [])], [_msg_dict(m) for m in (res.warnings or [])])


def _check_on_invalid(ctx: ToolContext, args: dict, schema_errors: list) -> dict:
    if ctx.closed:
        raise _fix("submission_closed", "an answer was already accepted or finally refused.", "stop; do not call check_answer again.")
    if ctx.dry_runs >= MAX_CHECK_ANSWER_CALLS:
        raise _fix("check_limit", f"check_answer was already called {MAX_CHECK_ANSWER_CALLS} times.", "call submit_answer now with your best answer.")
    ctx.dry_runs += 1
    return _check_result(ctx, [{"code": "schema", "message": e, "where": "answer"} for e in schema_errors], [])


# --------------------------------------------------------------------------------------------------------------------------
# Tool 9: submit_answer
# --------------------------------------------------------------------------------------------------------------------------
def _append_gate_log(ctx: ToolContext, attempt: int, ok: bool, errors: list, warnings: list) -> None:
    path = Path(ctx.answer_dir) / "gate.json"
    log = _read_json(path)
    log = log if isinstance(log, list) else []
    log.append({"attempt": attempt, "ok": ok, "errors": errors, "warnings": warnings})
    _write_atomic(path, json.dumps(log, indent=1, ensure_ascii=False))


def _request_info(ctx: ToolContext) -> tuple:
    rq = _read_json(Path(ctx.answer_dir) / "request.json")
    if isinstance(rq, dict):
        return rq.get("request"), rq.get("access")
    return None, None


def _copy_builds(ctx: ToolContext, record: dict) -> None:
    """Self-contained answer folder: byte-identical copies of the generator's build files under ``builds/`` and their sha256 on the record."""
    import shutil
    for p in record.get("proposals") or []:
        bf = p.get("build_file")
        if not bf or not isinstance(p, dict):
            continue
        src = Path(bf) if Path(bf).is_absolute() else ROOT / bf
        if not src.is_file() or not any(_inside(src, r) for r in pkg().CACHE_ROOTS):
            continue
        dst = Path(ctx.answer_dir) / "builds" / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        p.setdefault("build_sha256", hashlib.sha256(src.read_bytes()).hexdigest())


def _submit_failure(ctx: ToolContext, answer, errors: list, warnings: list) -> dict:
    ctx.gate_attempts += 1
    _append_gate_log(ctx, ctx.gate_attempts, False, errors, warnings)
    if ctx.repairs_left > 0:
        left = ctx.repairs_left
        ctx.repairs_left -= 1
        return _ok("submit_answer", {"accepted": False, "errors": errors, "repairs_left": left, "final": False},
                   notes=["Fix every listed error and call submit_answer once more; you have one repair."])
    ctx.closed = True
    req, access = _request_info(ctx)
    ans = answer if isinstance(answer, dict) else {}
    intent = None
    try:
        intent = parse_agent_intent(ans.get("intent")).to_dict() if isinstance(ans.get("intent"), dict) else None
    except ToolError:
        intent = None
    record = {"gate_version": getattr(pkg()._gate_module(ctx), "GATE_VERSION", "1"), "versions_key": _safe_versions_key(),
              "answer_id": Path(ctx.answer_dir).name, "created_utc": _utc_now(), "status": "gate_refused",
              "language": ans.get("language") if ans.get("language") in ("fr", "en") else None, "request": req, "access": access, "intent": intent,
              "summary": None, "proposals": [], "short_reason": None, "refusal": None, "runs": {},
              "kb_seen": sorted(ctx.kb_seen), "kb_numbers": sorted(ctx.kb_numbers), "gate_messages": {"errors": errors, "warnings": warnings},
              "gate_attempts": ctx.gate_attempts}
    _write_atomic(Path(ctx.answer_dir) / "answer.json", json.dumps(record, indent=1, ensure_ascii=False, sort_keys=True))
    return _ok("submit_answer", {"accepted": False, "errors": errors, "repairs_left": 0, "final": True},
               notes=["The gate refused the answer twice; no further submit_answer is accepted. Stop."])


def _safe_versions_key():
    try:
        return pkg()._versions_key()
    except Exception:       # noqa: BLE001 - informational on a refusal record
        return None


def _submit_on_invalid(ctx: ToolContext, args: dict, schema_errors: list) -> dict:
    if ctx.closed:
        raise _fix("submission_closed", "an answer was already accepted or finally refused.", "stop; do not call submit_answer again.")
    errors = [{"code": "schema", "message": e, "where": "answer"} for e in schema_errors]
    return _submit_failure(ctx, args.get("answer") if isinstance(args, dict) else None, errors, [])


def _t_submit_answer(ctx: ToolContext, args: dict) -> dict:
    if ctx.closed:
        raise _fix("submission_closed", "an answer was already accepted or finally refused.", "stop; do not call submit_answer again.")
    gate = pkg()._gate_module(ctx)
    if gate is None or not hasattr(gate, "check_answer"):
        raise _fix("gate_unavailable", "the answer gate (ddoagent.gate) is not installed.", "stop and report that the gate is missing.")
    answer = args["answer"]
    res = gate.check_answer(answer, ctx)
    errors = [_msg_dict(m) for m in (res.errors or [])]
    warnings = [_msg_dict(m) for m in (res.warnings or [])]
    if not res.ok or errors:
        return _submit_failure(ctx, answer, errors, warnings)
    ctx.gate_attempts += 1
    record = dict(res.record or {})
    req, access = _request_info(ctx)
    record.setdefault("answer_id", Path(ctx.answer_dir).name)
    record.setdefault("created_utc", _utc_now())
    record.setdefault("request", req)
    record.setdefault("access", access)
    record.setdefault("kb_seen", sorted(ctx.kb_seen))
    record.setdefault("kb_numbers", sorted(ctx.kb_numbers))
    record.setdefault("gate_attempts", ctx.gate_attempts)
    record.setdefault("gate_messages", {"errors": [], "warnings": warnings})
    record["gate_attempts"] = ctx.gate_attempts
    _append_gate_log(ctx, ctx.gate_attempts, True, [], warnings)
    writer = getattr(gate, "write_answer", None)
    if callable(writer) and res.record is not None:
        res.record = record
        writer(res, ctx.answer_dir)
    else:
        _copy_builds(ctx, record)
        _write_atomic(Path(ctx.answer_dir) / "answer.json", json.dumps(record, indent=1, ensure_ascii=False, sort_keys=True))
        if res.markdown is not None:
            _write_atomic(Path(ctx.answer_dir) / "answer.md", res.markdown)
    ctx.submitted = record
    ctx.closed = True
    n = len(record.get("proposals") or [])
    data = {"accepted": True, "answer_id": record["answer_id"], "n_proposals": n}
    if warnings:
        data["warnings"] = warnings[:10]
    return _ok("submit_answer", data, notes=["Accepted. Write one short closing sentence without new numbers and stop."])
