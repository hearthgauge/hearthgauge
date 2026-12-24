"""Foundation of the agent tools: ``ToolError`` and the result envelopes, untrusted-text wrapping, the mini JSON Schema validator, ``ToolContext`` /
``ToolSpec``, the subprocess environment and a few file helpers.

Depends only on ``constants``. ``pkg()`` returns the ``ddoagent.tools`` package module: read through it every name that tests or callers rebind
there (``CACHE_ROOTS``, ``AGENT_RUNS_ROOT``, ``EXTENSION_MODULES``, ``_versions_key``, ``_gate_module``).
"""
from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping

from .constants import (MAX_BUILD_HEADER_LINES, MAX_COLD_RUNS_DEFAULT, MAX_UNTRUSTED_CHARS, PROFILE_READONLY, ROOT, UNTRUSTED_CLOSE,
                        UNTRUSTED_OPEN, _ENV_REFUSED_PROVIDERS, _ENV_WHITELIST)


def pkg():
    """The ``ddoagent.tools`` package module: the one namespace where tests and callers rebind patchable names."""
    return sys.modules[__package__]


# --------------------------------------------------------------------------------------------------------------------------
# 2.3 ToolError and envelopes
# --------------------------------------------------------------------------------------------------------------------------

class ToolError(Exception):
    """A tool failure the agent can read: ``code`` (snake_case), ``message`` (ends with ``Fix: <sentence>``), ``retryable``."""

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


def _fix(code: str, what: str, fix: str, retryable: bool = False) -> ToolError:
    return ToolError(code, f"{what} Fix: {fix}", retryable)


def _ok(tool: str, data: dict, *, truncated: bool = False, notes: list | None = None) -> dict:
    return {"ok": True, "tool": tool, "data": data, "truncated": truncated, "notes": list(notes or [])}


def _err(tool: str, exc: ToolError) -> dict:
    return {"ok": False, "tool": tool, "error": {"code": exc.code, "message": exc.message, "retryable": bool(exc.retryable)}}


def _compact(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=False)


# --------------------------------------------------------------------------------------------------------------------------
# 3.2 Untrusted text
# --------------------------------------------------------------------------------------------------------------------------

_SRC_RE = re.compile(r"^(?:kb:[0-9a-f]{8}|paste:check_build|(?:build|parse):[a-z0-9]+(?:-[a-z0-9]+)*-s[0-9]{1,6}-[0-9a-f]{8}/[0-9]{2}-[a-z]+)$")


def _clean_chars(text: str) -> str:
    """Remove control and format characters (zero-width, bidi overrides, ...) but keep newlines; tabs become spaces."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    return "".join(ch for ch in text if ch == "\n" or unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn"))


def untrusted(text: str, src: str, limit: int = MAX_UNTRUSTED_CHARS) -> dict:
    """Wrap text that originates outside the engine code: ``{"untrusted_text": "<<<UNTRUSTED_DATA source=..>>>...<<<END_UNTRUSTED_DATA>>>"}``.

    Control and format characters removed, runs of ``<<<`` / ``>>>`` shortened to ``<<`` / ``>>`` (the content can never contain a marker),
    newlines normalised to ``\\n`` (at most 40 lines), length capped at ``limit``. ``src`` comes from a fixed vocabulary
    (``kb:<id>``, ``build:<run_id>/<proposal_id>``, ``parse:<run_id>/<proposal_id>``), anything else is a programming error."""
    if not _SRC_RE.fullmatch(src or ""):
        raise ValueError(f"bad untrusted source tag {src!r}")
    text = _clean_chars("" if text is None else str(text))
    text = re.sub(r"<{3,}", "<<", text)
    text = re.sub(r">{3,}", ">>", text)
    lines = text.split("\n")
    cut = len(lines) > MAX_BUILD_HEADER_LINES
    text = "\n".join(lines[:MAX_BUILD_HEADER_LINES])
    if len(text) > limit:
        text, cut = text[:limit], True
    if cut:
        text = text.rstrip() + " [truncated]"
    return {"untrusted_text": UNTRUSTED_OPEN.format(src=src) + "\n" + text + "\n" + UNTRUSTED_CLOSE}


def _plain(value, limit: int = 80) -> str | None:
    """Structural string from an external source (race, split, update label): kept only when it is a short plain label."""
    if value is None:
        return None
    s = _clean_chars(str(value)).strip()
    if not s or len(s) > limit or not re.fullmatch(r"[\w .,'\-:/()+&]+", s):
        return None
    return s


# --------------------------------------------------------------------------------------------------------------------------
# Mini JSON Schema validator (draft 2020-12 subset: type, enum, pattern, min/max, items, required, additionalProperties=false)
# --------------------------------------------------------------------------------------------------------------------------

def _type_ok(value, t: str) -> bool:
    if t == "object":
        return isinstance(value, dict)
    if t == "array":
        return isinstance(value, list)
    if t == "string":
        return isinstance(value, str)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "null":
        return value is None
    return True


def _string_errors(value, schema: dict, path: str) -> list:
    errs: list = []
    if isinstance(value, str):
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errs.append(f"{path}: {len(value)} characters, at most {schema['maxLength']}. Fix: shorten it.")
        if "minLength" in schema and len(value) < schema["minLength"]:
            errs.append(f"{path}: too short, at least {schema['minLength']} characters. Fix: give a longer value.")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            errs.append(f"{path}: {value[:60]!r} does not match the required format. Fix: use an id returned by a previous tool call.")
    return errs


def _number_errors(value, schema: dict, path: str) -> list:
    errs: list = []
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        errs.append(f"{path}: not a finite number. Fix: send a plain number.")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: {value} is below {schema['minimum']}. Fix: use a value >= {schema['minimum']}.")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: {value} is above {schema['maximum']}. Fix: use a value <= {schema['maximum']}.")
    return errs


def _list_errors(value, schema: dict, path: str) -> list:
    errs: list = []
    if isinstance(value, list):
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errs.append(f"{path}: {len(value)} items, at most {schema['maxItems']}. Fix: send fewer items.")
        if "minItems" in schema and len(value) < schema["minItems"]:
            errs.append(f"{path}: {len(value)} items, at least {schema['minItems']}. Fix: send more items.")
        if "items" in schema:
            for i, item in enumerate(value):
                errs.extend(validate_schema(item, schema["items"], f"{path}[{i}]"))
    return errs


def _object_errors(value, schema: dict, path: str) -> list:
    errs: list = []
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for req in schema.get("required", []):
            if req not in value:
                errs.append(f"{path}: missing required field '{req}'. Fix: add '{req}'.")
        if schema.get("additionalProperties") is False:
            for k in value:
                if k not in props:
                    errs.append(f"{path}: unknown field '{k}'. Fix: remove it (allowed: {', '.join(sorted(props)) or 'none'}).")
        for k, v in value.items():
            if k in props:
                errs.extend(validate_schema(v, props[k], f"{path}.{k}"))
    return errs


def validate_schema(value, schema: dict, path: str = "args") -> list:
    """Errors of ``value`` against ``schema`` (empty list = valid). Each error names the path and ends with a ``Fix:``."""
    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if not any(_type_ok(value, x) for x in types):
            return [f"{path}: expected {'/'.join(types)}, got {type(value).__name__}. Fix: send a {'/'.join(types)}."]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{path}: {value!r} is not allowed. Fix: use one of {', '.join(repr(x) for x in schema['enum'])}."]
    return (_string_errors(value, schema, path) + _number_errors(value, schema, path) + _list_errors(value, schema, path)
            + _object_errors(value, schema, path))


# --------------------------------------------------------------------------------------------------------------------------
# 2.4 Tool context and registry
# --------------------------------------------------------------------------------------------------------------------------

@dataclass
class ToolContext:
    answer_dir: Path
    cold_budget: int = MAX_COLD_RUNS_DEFAULT
    cold_used: int = 0
    calls: int = 0
    generator: Callable | None = None
    kb: Callable | None = None
    session_runs: dict = field(default_factory=dict)
    kb_seen: set = field(default_factory=set)
    kb_numbers: set = field(default_factory=set)
    repairs_left: int = 1
    submitted: dict | None = None
    # additions (optional, not part of the frozen shape)
    run_calls: int = 0
    closed: bool = False                                   # no further submit_answer after an accepted or final submission
    gate_attempts: int = 0
    gate: object | None = None                             # injected in tests: module-like with check_answer(answer, ctx)
    kb_origin_cache: dict = field(default_factory=dict)
    cold_runs: list = field(default_factory=list)          # run ids written by cold runs this session
    log_calls: bool = True                                 # append tools.jsonl in answer_dir
    dry_runs: int = 0                                      # check_answer calls (round 6); never counted as gate attempts
    kb_dir: Path | None = None                             # read-only profile: directory of the public KB export (default HEARTHGAUGE_KB_DIR, else web/kb)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict
    handler: Callable
    on_invalid: Callable | None = None                     # submit_answer: schema errors enter the repair protocol instead of a plain error


# --------------------------------------------------------------------------------------------------------------------------
# Environment preflight (shared with ddoagent.runner)
# --------------------------------------------------------------------------------------------------------------------------

def preflight_env(env: Mapping | None = None, profile: str | None = None) -> list:
    """Refusal messages for an environment the dev implementation must not run in (empty list = ok).

    ``APP_ENV=prod``; ``ANTHROPIC_API_KEY`` present, even empty (it would switch Claude Code to API billing); ``ANTHROPIC_AUTH_TOKEN`` and the
    Bedrock / Vertex / Foundry switches (any provider other than the subscription); an ``ANTHROPIC_BASE_URL`` other than the public API.
    ``profile="readonly"`` (the public server: no LLM, runs in production) allows ``APP_ENV=prod`` and refuses everything else as before."""
    env = os.environ if env is None else env
    out = []
    if profile != PROFILE_READONLY and str(env.get("APP_ENV", "")).strip().lower() == "prod":
        out.append("dev implementation refuses APP_ENV=prod. Fix: unset APP_ENV or use the prod implementation (M6).")
    if "ANTHROPIC_API_KEY" in env:
        out.append("ANTHROPIC_API_KEY is set; it would switch Claude Code to API billing. Fix: unset ANTHROPIC_API_KEY.")
    if "ANTHROPIC_AUTH_TOKEN" in env:
        out.append("ANTHROPIC_AUTH_TOKEN is set; the dev implementation runs on the Claude subscription only. Fix: unset ANTHROPIC_AUTH_TOKEN.")
    for name in _ENV_REFUSED_PROVIDERS:
        if name in env and str(env[name]).strip().lower() not in ("", "0", "false"):
            out.append(f"{name} is set; only the Claude subscription is allowed. Fix: unset {name}.")
    base = env.get("ANTHROPIC_BASE_URL")
    if base is not None and str(base).strip().rstrip("/") != "https://api.anthropic.com":
        out.append("ANTHROPIC_BASE_URL points somewhere other than https://api.anthropic.com. Fix: unset ANTHROPIC_BASE_URL.")
    return out


def child_env() -> dict:
    """Environment of every subprocess the tools spawn: a whitelist, never ``ANTHROPIC_*``."""
    env = {k: os.environ[k] for k in _ENV_WHITELIST if k in os.environ}
    env.update({k: v for k, v in os.environ.items() if k.startswith("XDG_")})
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(ROOT)
    return env


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _msg_dict(m) -> dict:
    if isinstance(m, dict):
        return {"code": m.get("code"), "message": m.get("message"), "where": m.get("where", "")}
    return {"code": getattr(m, "code", None), "message": getattr(m, "message", str(m)), "where": getattr(m, "where", "")}
