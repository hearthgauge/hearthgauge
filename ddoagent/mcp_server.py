"""Stdlib MCP stdio server for the build agent (M5, owner: tools). Contract: ``ddoagent/AGENT-DESIGN.md`` section 3.3.

JSON-RPC 2.0, one JSON message per line (MCP stdio transport). ``python -m ddoagent.mcp_server --answer-dir data/agent/<id> [--cold-budget N]``.
Nothing but protocol messages is ever written to stdout; diagnostics go to stderr. The server never listens on a network port.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path

from . import tools
from .tools import ToolContext

DEFAULT_PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": tools.MCP_SERVER_NAME, "version": "1"}

# JSON-RPC error codes
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603


def _error(req_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _result(req_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def handle_message(ctx: ToolContext, msg, profile: str | None = None) -> dict | None:
    """One decoded JSON-RPC message -> the response object, or None for a notification (no reply).

    ``profile`` is the tool profile (``None``: stdio and dev; ``"readonly"``: the HTTP server of ``ddoagent.mcp_http``, see ``tools.READONLY_TOOLS``)."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") not in ("2.0", None):
        return _error(msg.get("id") if isinstance(msg, dict) else None, INVALID_REQUEST, "invalid request: expected a JSON-RPC 2.0 object")
    method = msg.get("method")
    has_id = "id" in msg
    req_id = msg.get("id")
    if not isinstance(method, str):
        # a response or garbage sent to a server: nothing to answer
        return _error(req_id, INVALID_REQUEST, "invalid request: missing method") if has_id else None
    params = msg.get("params")
    if method.startswith("notifications/") or not has_id:
        return None
    if params is not None and not isinstance(params, dict):
        return _error(req_id, INVALID_PARAMS, "params must be an object")
    params = params or {}
    if method == "initialize":
        version = params.get("protocolVersion")
        if not isinstance(version, str) or not version:
            version = DEFAULT_PROTOCOL_VERSION
        return _result(req_id, {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO})
    if method == "ping":
        return _result(req_id, {})
    if method == "tools/list":
        return _result(req_id, {"tools": tools.tool_definitions(profile)})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or (profile is None and name not in tools.TOOLS):
            return _error(req_id, INVALID_PARAMS, f"unknown tool {name!r}")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return _error(req_id, INVALID_PARAMS, "arguments must be an object")
        env = tools.call_tool(ctx, name, arguments, profile) if profile is not None else tools.call_tool(ctx, name, arguments)
        return _result(req_id, {"content": [{"type": "text", "text": tools._compact(env)}], "isError": not env.get("ok", False)})
    return _error(req_id, METHOD_NOT_FOUND, f"method not found: {method}")


def serve(stdin=sys.stdin, stdout=sys.stdout, ctx: ToolContext | None = None) -> int:
    """Read newline-delimited JSON-RPC from ``stdin`` until EOF, answer on ``stdout`` (ASCII-escaped JSON, flushed per message). One request at a time."""
    if ctx is None:
        ctx = ToolContext(answer_dir=tools.ANSWERS_ROOT_DEFAULT / "_unnamed")
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            resp = _error(None, PARSE_ERROR, "parse error: not valid JSON")
        else:
            try:
                resp = handle_message(ctx, msg)
            except Exception as exc:       # noqa: BLE001 - never die on one message
                import traceback
                traceback.print_exc(file=sys.stderr)
                resp = _error(msg.get("id") if isinstance(msg, dict) else None, INTERNAL_ERROR, f"internal error ({type(exc).__name__})")
        if resp is not None:
            stdout.write(json.dumps(resp, ensure_ascii=True, separators=(",", ":")) + "\n")
            stdout.flush()
    return 0


def _refuse(msg: str) -> int:
    print(f"ddo mcp server: {msg}", file=sys.stderr)
    return 2


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    for a in argv:
        if a.split("=", 1)[0] in ("--listen", "--host", "--port", "--bind", "--http", "--sse", "--url"):
            return _refuse(f"{a.split('=', 1)[0]} is not supported: the server only speaks stdio. Fix: remove the option.")
    ap = argparse.ArgumentParser(prog="python -m ddoagent.mcp_server", description="Read-only MCP stdio server of the DDO build agent.")
    ap.add_argument("--answer-dir", required=True, help="data/agent/<answer-id> (the only place the server writes)")
    ap.add_argument("--cold-budget", type=int, default=tools.MAX_COLD_RUNS_DEFAULT, help=f"cold generator runs allowed (0..{tools.MAX_COLD_RUNS_HARD})")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    problems = tools.preflight_env()
    if problems:
        return _refuse("; ".join(problems))
    if not 0 <= args.cold_budget <= tools.MAX_COLD_RUNS_HARD:
        return _refuse(f"--cold-budget must be 0..{tools.MAX_COLD_RUNS_HARD}. Fix: pass a smaller value.")
    answer_dir = Path(args.answer_dir)
    answer_dir = (tools.ROOT / answer_dir) if not answer_dir.is_absolute() else answer_dir
    if not tools._inside(answer_dir, tools.ANSWERS_ROOT_DEFAULT):
        return _refuse(f"--answer-dir must be inside {tools.ANSWERS_ROOT_DEFAULT}. Fix: pass data/agent/<answer-id>.")
    answer_dir.mkdir(parents=True, exist_ok=True)
    import os
    for k in [k for k in os.environ if k.startswith("ANTHROPIC_")]:        # the server ignores (and never forwards) provider variables
        del os.environ[k]
    with contextlib.suppress(AttributeError, ValueError):
        sys.stdin.reconfigure(encoding="utf-8")                            # type: ignore[union-attr]
    real_out = sys.stdout
    sys.stdout = sys.stderr                                                # a stray print can never corrupt the protocol stream
    ctx = ToolContext(answer_dir=answer_dir.resolve(), cold_budget=args.cold_budget)
    return serve(sys.stdin, real_out, ctx)


if __name__ == "__main__":
    raise SystemExit(main())
