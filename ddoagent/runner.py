"""Dev runner of the build agent (M5): one `claude -p` process per request.

Transport only (AGENT-DESIGN.md sections 4, 6, 7). Tools, MCP server and gate are
imported lazily: this module loads without them.  The dev implementation uses
the user's Claude subscription through the local `claude` CLI; it never sets or
accepts an API key.  The prod implementation is M6 (`impl="prod"` raises).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping

ROOT = Path(__file__).resolve().parent.parent
PROMPTS = Path(__file__).resolve().parent / "prompts"

# Local mirrors of ddoagent.tools constants (tools.py may not exist yet / must not be a hard import).
MODEL = "claude-sonnet-5-5"
MCP_SERVER_NAME = "ddo"
TOOL_NAMES = ("describe_intent_schema", "search_kb", "show_kb_build", "run_generator",
              "get_proposal", "get_parse", "get_build_detail", "check_answer", "get_leveling_plan",
              "get_leveling_score", "get_ehp_report", "get_timeline", "get_gearsets", "submit_answer")   # round 6: mirrors tools.TOOL_NAMES
MCP_TOOLS = tuple(f"mcp__{MCP_SERVER_NAME}__{t}" for t in TOOL_NAMES)
COLD_RUN_TIMEOUT_S = 1500
ACCESS_TIERS = ("f2p", "vip", "premium")
MAX_REQUEST_CHARS = 4000
MAX_TOOL_USE_KILL = 40          # runner-side hard bound on tool_use blocks
IDLE_S = 300                    # no stream line while no tool call is pending
SUBMIT_GRACE_S = 30             # kill the process this long after an accepted submission
KILL_GRACE_S = 10               # SIGTERM -> SIGKILL

EXIT_OK, EXIT_ERROR, EXIT_PREFLIGHT, EXIT_SHORT, EXIT_REFUSED, EXIT_GATE, EXIT_BOUND, EXIT_CLAUDE = 0, 1, 2, 3, 4, 5, 6, 7

CHILD_ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "CLAUDE_CONFIG_DIR")
FORBIDDEN_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK",
                 "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
FORBIDDEN_FLAGS = ("--bare", "--dangerously-skip-permissions", "--allow-dangerously-skip-permissions", "--api-key")


class AgentError(Exception):
    """Refusal or failure with a process exit code; message ends with 'Fix: ...'."""

    def __init__(self, message: str, exit_code: int = EXIT_PREFLIGHT):
        super().__init__(message)
        self.exit_code = exit_code


class BoundExceeded(Exception):
    """Raised by a stream (or the loop) when turns, tool calls, wall or idle time ran out."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class AgentResult:
    status: str                      # "delivered" | "refused" | "failed"
    exit_code: int
    answer_id: str
    answer_dir: Path
    answer: dict | None = None
    markdown: str | None = None
    turns: int = 0
    wall_s: float = 0.0
    cold_runs: int = 0
    cost_usd: float | None = None
    usage: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)


# ---------------------------------------------------------------- preflight

def _env_refusals(env: Mapping) -> list[str]:
    out: list[str] = []
    if str(env.get("APP_ENV", "")).strip().lower() == "prod":
        out.append("dev implementation refuses APP_ENV=prod. Fix: unset APP_ENV or use the prod implementation (M6).")
    if "ANTHROPIC_API_KEY" in env:
        out.append("ANTHROPIC_API_KEY is set; it would switch Claude Code to API billing. Fix: unset ANTHROPIC_API_KEY.")
    for name in FORBIDDEN_ENV[1:]:
        if name in env:
            out.append(f"{name} is set; the dev implementation only uses the Claude subscription. Fix: unset {name}.")
    base = env.get("ANTHROPIC_BASE_URL")
    if base is not None and str(base).strip().rstrip("/") != "https://api.anthropic.com":
        out.append("ANTHROPIC_BASE_URL points away from https://api.anthropic.com. Fix: unset ANTHROPIC_BASE_URL.")
    return out


def _auth_status(claude: str) -> tuple[int, str]:
    try:
        p = subprocess.run([claude, "auth", "status"], capture_output=True, text=True, timeout=20,
                           env=child_env(os.environ, strict=False))
        return p.returncode, p.stdout
    except (OSError, subprocess.SubprocessError) as e:
        return 127, f"{type(e).__name__}: {e}"


def preflight(*, env: Mapping | None = None, host: str | None = None, claude: str = "claude",
              check_auth: bool = True, auth_runner: Callable[[str], tuple[int, str]] | None = None) -> list[str]:
    """Refusal messages (empty list = ok). Nothing is spawned except `claude auth status` when check_auth."""
    env = os.environ if env is None else env
    out = _env_refusals(env)
    try:   # shared implementation of the tools owner: add anything this one does not already cover
        from ddoagent import tools as _tools
        if not out:
            out.extend(m for m in _tools.preflight_env(dict(env)) if m not in out)
    except Exception:  # noqa: BLE001, S110 - the shared preflight is an optional extra check: any failure leaves the local refusals as they are
        pass
    if host is not None and host != "127.0.0.1":
        out.append(f"dev implementation only listens on 127.0.0.1 (got {host!r}). Fix: use --host 127.0.0.1.")
    if check_auth and not out:      # never spawn claude when the run is already refused
        rc, text = (auth_runner or _auth_status)(claude)
        ok = False
        if rc == 0:
            try:
                d = json.loads(text)
                ok = bool(d.get("loggedIn")) and d.get("authMethod") == "claude.ai"
            except (ValueError, AttributeError):
                ok = False
        if not ok:
            out.append("claude is not logged in with the Claude subscription. Fix: run claude auth login with the Claude subscription.")
    return out


def child_env(parent: Mapping, *, strict: bool = True) -> dict:
    """Whitelisted child environment; no ANTHROPIC_* variable is ever copied."""
    e = {k: parent[k] for k in CHILD_ENV_KEYS if k in parent}
    e.update({k: v for k, v in parent.items() if k.startswith("XDG_")})
    if strict:
        e.update({"PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT), "MCP_TOOL_TIMEOUT": str((COLD_RUN_TIMEOUT_S + 60) * 1000),
                  "MCP_TIMEOUT": "30000", "DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DDO_AGENT": "1"})
        bad = [k for k in e if k.startswith("ANTHROPIC_") or k in FORBIDDEN_ENV]
        assert not bad, f"child env must not contain {bad}"
    return e


# ---------------------------------------------------------------- prompts and command

def load_system_prompt(access: str = "vip") -> str:
    return (PROMPTS / "system.md").read_text(encoding="utf-8").replace("{ACCESS}", access)


def load_user_message(request: str, access: str = "vip") -> str:
    safe = re.sub(r"<\s*(/?)\s*request\b[^>]*>", lambda m: "<\\" + m.group(1) + "request>", request, flags=re.I)
    safe = re.sub(r"<<<\s*(END_)?UNTRUSTED_DATA", lambda m: "<\\<<" + (m.group(1) or "") + "UNTRUSTED_DATA", safe, flags=re.I)
    return (PROMPTS / "user.md").read_text(encoding="utf-8").replace("{ACCESS}", access).replace("{REQUEST}", safe)


def build_command(answer_dir: Path, *, model: str = MODEL, access: str = "vip", claude: str = "claude") -> list[str]:
    """The exact `claude -p` argv of section 4.3 (a list, never a shell string)."""
    cmd = [claude, "-p", "--model", model, "--tools", "",
           "--strict-mcp-config", "--mcp-config", str(Path(answer_dir) / "mcp.json"),
           "--allowedTools", ",".join(MCP_TOOLS),
           "--permission-mode", "dontAsk",
           "--setting-sources", "",
           "--disable-slash-commands", "--no-session-persistence",
           "--output-format", "stream-json", "--verbose",
           "--system-prompt", load_system_prompt(access)]
    assert not any(f in cmd for f in FORBIDDEN_FLAGS)
    return cmd


def write_mcp_config(answer_dir: Path, budget: int) -> Path:
    cfg = {"mcpServers": {MCP_SERVER_NAME: {
        "command": sys.executable,
        "args": ["-m", "ddoagent.mcp_server", "--answer-dir", str(answer_dir), "--cold-budget", str(budget)],
        "env": {"PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}}}}
    p = Path(answer_dir) / "mcp.json"
    p.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return p


# ---------------------------------------------------------------- stream parsing

@dataclass
class StreamState:
    """Incremental parser of the claude stream-json lines (also used for bounds)."""
    max_turns: int = 16
    max_tool_use: int = MAX_TOOL_USE_KILL
    init_tools: list | None = None
    mcp_servers: list = field(default_factory=list)
    session_id: str | None = None
    turns: int = 0
    tool_uses: int = 0
    tool_names: dict = field(default_factory=dict)      # tool_use id -> name
    seen_turn_msgs: set = field(default_factory=set)
    denied_attempts: list = field(default_factory=list)  # tool_use names outside the tool list
    permission_denials: list = field(default_factory=list)
    cold_runs: int = 0
    run_ids: list = field(default_factory=list)
    submitted: bool = False
    submit_final: bool = False
    result: dict | None = None
    malformed: int = 0
    violation: str | None = None                         # isolation violation (exit 7)

    def feed(self, line: str) -> BoundExceeded | None:
        line = line.strip()
        if not line:
            return None
        try:
            ev = json.loads(line)
        except ValueError:
            self.malformed += 1
            return None
        if not isinstance(ev, dict):
            self.malformed += 1
            return None
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            self._on_init(ev)
        elif t == "assistant":
            return self._on_assistant(ev)
        elif t == "user":
            for b in ((ev.get("message") or {}).get("content") or []):
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    self._tool_result(b)
        elif t == "result":
            self._on_result(ev)
        return None

    def _on_init(self, ev: dict) -> None:
        self.session_id = ev.get("session_id") or self.session_id
        self.mcp_servers = ev.get("mcp_servers") or []
        if isinstance(ev.get("tools"), list):
            self.init_tools = [str(x) for x in ev["tools"]]
            extra = [x for x in self.init_tools if x not in MCP_TOOLS]
            if extra:
                self.violation = f"claude exposes tools outside the mcp__ddo__ tool list: {extra}"

    def _on_assistant(self, ev: dict) -> BoundExceeded | None:
        msg = ev.get("message") or {}
        mid = msg.get("id") or ev.get("uuid")
        blocks = [b for b in (msg.get("content") or []) if isinstance(b, dict) and b.get("type") == "tool_use"]
        fresh = [b for b in blocks if b.get("id") not in self.tool_names]
        for b in fresh:
            self.tool_names[b.get("id")] = str(b.get("name"))
            self.tool_uses += 1
            if b.get("name") not in MCP_TOOLS:
                self.denied_attempts.append(str(b.get("name")))
        if fresh and mid not in self.seen_turn_msgs:
            self.seen_turn_msgs.add(mid)
            self.turns += 1
        if self.turns > self.max_turns:
            return BoundExceeded(f"turn bound exceeded ({self.turns} > {self.max_turns})")
        if self.tool_uses > self.max_tool_use:
            return BoundExceeded(f"tool call bound exceeded ({self.tool_uses} > {self.max_tool_use})")
        return None

    def _on_result(self, ev: dict) -> None:
        self.result = ev
        self.session_id = ev.get("session_id") or self.session_id
        pd = ev.get("permission_denials")
        if isinstance(pd, list):
            self.permission_denials = pd

    def _tool_result(self, block: dict) -> None:
        name = self.tool_names.get(block.get("tool_use_id"), "")
        text = block.get("content")
        if isinstance(text, list):
            text = "".join(str(x.get("text", "")) for x in text if isinstance(x, dict))
        try:
            env = json.loads(text) if isinstance(text, str) else None
        except ValueError:
            env = None
        if not isinstance(env, dict):
            return
        data = env.get("data") if isinstance(env.get("data"), dict) else {}
        if name.endswith("run_generator") and env.get("ok"):
            if data.get("source") == "cold":
                self.cold_runs += 1
            if data.get("run_id") and data["run_id"] not in self.run_ids:
                self.run_ids.append(data["run_id"])
        if name.endswith("submit_answer") and env.get("ok"):
            if data.get("accepted") is True:
                self.submitted = True
            if data.get("final") is True:
                self.submit_final = True


# ---------------------------------------------------------------- default process runner

class _ProcessStream:
    """Iterator over the stdout lines of the claude process with wall, idle and post-submit watchdogs."""

    def __init__(self, cmd: list, env: dict, stdin_text: str, answer_dir: Path, deadline: float, clock=time.monotonic):
        self.cmd, self.answer_dir, self.deadline, self.clock = cmd, Path(answer_dir), deadline, clock
        self.returncode: int | None = None
        self.stderr_path = self.answer_dir / "stderr.log"
        self._err = open(self.stderr_path, "ab")  # noqa: SIM115 - kept open for the process lifetime, closed in close()
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._err, env=env,
                                         cwd=str(ROOT), start_new_session=True)
        except OSError as e:
            self._err.close()
            raise AgentError(f"cannot start claude: {e}. Fix: install the Claude Code CLI and log in with the subscription.", EXIT_CLAUDE)
        self.q: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._write, args=(stdin_text,), daemon=True).start()
        self.last_line = clock()
        self.pending: set = set()
        self.submit_seen_at: float | None = None
        self.closed = False

    def _write(self, text: str) -> None:
        try:
            self.proc.stdin.write(text.encode("utf-8"))
            self.proc.stdin.close()
        except OSError:
            pass

    def _read(self) -> None:
        try:
            for raw in self.proc.stdout:
                self.q.put(raw.decode("utf-8", "replace"))
        finally:
            self.q.put(None)

    def _track(self, line: str) -> None:
        try:
            ev = json.loads(line)
        except ValueError:
            return
        if not isinstance(ev, dict):
            return
        for b in ((ev.get("message") or {}).get("content") or []):
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and str(b.get("name", "")).endswith("run_generator"):
                self.pending.add(b.get("id"))
            elif b.get("type") == "tool_result":
                self.pending.discard(b.get("tool_use_id"))

    def kill(self) -> None:
        if self.proc.poll() is not None:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(KILL_GRACE_S)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait(5)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def __iter__(self):
        return self

    def __next__(self) -> str:
        while True:
            now = self.clock()
            if now >= self.deadline:
                self.kill()
                raise BoundExceeded("wall time exceeded")
            if self.submit_seen_at is None and (self.answer_dir / "answer.json").exists():
                self.submit_seen_at = now
            if self.submit_seen_at is not None and now - self.submit_seen_at > SUBMIT_GRACE_S:
                self.kill()
                self.returncode = self.proc.returncode
                raise StopIteration
            idle_limit = (COLD_RUN_TIMEOUT_S + 60) if self.pending else IDLE_S
            if now - self.last_line > idle_limit:
                self.kill()
                raise BoundExceeded(f"idle for more than {idle_limit} s")
            try:
                line = self.q.get(timeout=1.0)
            except queue.Empty:
                continue
            if line is None:
                try:
                    self.proc.wait(30)
                except subprocess.TimeoutExpired:
                    self.kill()
                self.returncode = self.proc.returncode
                raise StopIteration
            self.last_line = self.clock()
            self._track(line)
            return line

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.kill()
            self.returncode = self.proc.returncode if self.returncode is None else self.returncode
            for f in (self._err, self.proc.stdout, self.proc.stdin):
                with contextlib.suppress(OSError, ValueError, AttributeError):
                    f.close()


def _default_runner(cmd, env, stdin_text, answer_dir, deadline):
    return _ProcessStream(cmd, env, stdin_text, answer_dir, deadline)


# ---------------------------------------------------------------- helpers

def make_answer_id(request: str, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"{now:%Y%m%d-%H%M%S}-{hashlib.sha1(request.encode('utf-8')).hexdigest()[:8]}"


def _audit(answer_dir: Path) -> tuple[bool, list[str]]:
    """Independent re-gate of the written answer (gate.audit_answer_dir). ok=True when the gate is unavailable is NOT assumed:
    a missing gate module is reported as a failure, nothing unaudited is delivered."""
    try:
        from ddoagent import gate
    except ImportError as e:
        return False, [f"gate module unavailable ({e}). Fix: the gate owner must deliver ddoagent/gate.py."]
    res = gate.audit_answer_dir(Path(answer_dir), deep=True)
    if res.ok:
        return True, []
    return False, [f"{getattr(m, 'code', '')} {getattr(m, 'where', '')}: {getattr(m, 'message', m)}".strip() for m in res.errors]


def _read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _last_gate_errors(answer_dir: Path) -> list[str]:
    g = _read_json(Path(answer_dir) / "gate.json")
    out: list[str] = []
    if isinstance(g, list) and g:
        for e in (g[-1].get("errors") or []):
            out.append(e if isinstance(e, str) else f"{e.get('code', '')} {e.get('where', '')}: {e.get('message', '')}".strip())
    return out


def _tail(path: Path, n: int = 800) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-n:].strip()
    except OSError:
        return ""


def _versions_key() -> str | None:
    try:
        from ddoengine import objectives
        return objectives.versions_key()
    except Exception:  # noqa: BLE001 - the versions key is informational: any failure means "unknown"
        return None


def _validate_args(request, access, budget, max_turns, wall_s) -> None:
    if not isinstance(request, str) or not request.strip():
        raise AgentError("empty request. Fix: pass the player's request text.")
    if len(request) > MAX_REQUEST_CHARS:
        raise AgentError(f"request longer than {MAX_REQUEST_CHARS} characters. Fix: shorten it.")
    if access not in ACCESS_TIERS:
        raise AgentError(f"access must be one of {'|'.join(ACCESS_TIERS)}. Fix: use --access vip, f2p or premium.")
    if not (isinstance(budget, int) and 0 <= budget <= 2):
        raise AgentError("budget (cold generator runs) must be 0, 1 or 2. Fix: use --budget 0..2.")
    if not (isinstance(max_turns, int) and 1 <= max_turns <= 30):
        raise AgentError("max_turns must be 1..30. Fix: use --max-turns within 1..30.")
    if not wall_s or wall_s <= 0:
        raise AgentError("wall must be positive. Fix: use --wall with a number of seconds.")


# ---------------------------------------------------------------- generate_build

def generate_build(request: str, *, impl: str = "dev", access: str = "vip", out: str | Path = "data/agent", budget: int = 1,
                   max_turns: int = 16, wall_s: int = 2400, model: str = MODEL, runner: Callable | None = None,
                   log: Callable | None = None, host: str | None = None, env: Mapping | None = None,
                   check_auth: bool | None = None, clock: Callable[[], float] | None = None) -> AgentResult:
    """Run one request through `claude -p` and return the gate-approved outcome (see AGENT-DESIGN 4.1)."""
    if impl == "prod":
        raise NotImplementedError("prod implementation is M6 (Anthropic SDK, server key); not part of M5")
    if impl != "dev":
        raise AgentError(f"unknown implementation {impl!r}. Fix: use impl='dev'.")
    log = log or (lambda msg: None)
    clock = clock or time.monotonic
    _validate_args(request, access, budget, max_turns, wall_s)
    problems = preflight(env=env, host=host, check_auth=(runner is None) if check_auth is None else check_auth)
    if problems:
        raise AgentError("; ".join(problems))

    out_dir = Path(out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    started = datetime.now(timezone.utc)
    answer_id = make_answer_id(request, started)
    answer_dir = out_dir / answer_id
    n = 1
    while answer_dir.exists():
        n += 1
        answer_dir = out_dir / f"{answer_id}-{n}"
    answer_dir.mkdir(parents=True)
    answer_id = answer_dir.name

    cmd = build_command(answer_dir, model=model, access=access)
    write_mcp_config(answer_dir, budget)
    (answer_dir / "request.json").write_text(json.dumps(
        {"request": request, "access": access, "language_hint": None, "started_utc": started.isoformat(),
         "argv": [c if c != cmd[cmd.index("--system-prompt") + 1] else "<system.md>" for c in cmd]}, indent=2), encoding="utf-8")
    cenv = child_env(os.environ)
    stdin_text = load_user_message(request, access)

    t0 = clock()
    state = StreamState(max_turns=max_turns)
    bound: str | None = None
    stream = None
    transcript = open(answer_dir / "transcript.jsonl", "w", encoding="utf-8")  # noqa: SIM115 - closed in the outer finally
    try:
        try:
            stream = (runner or _default_runner)(cmd, cenv, stdin_text, answer_dir, t0 + wall_s)
            for line in stream:
                transcript.write(line if line.endswith("\n") else line + "\n")
                transcript.flush()
                exceeded = state.feed(line)
                if state.violation:
                    bound = "isolation"
                    break
                if exceeded:
                    bound = exceeded.reason
                    break
                if clock() - t0 > wall_s:
                    bound = "wall time exceeded"
                    break
                log(f"turn {state.turns}, tool calls {state.tool_uses}")
        except BoundExceeded as e:
            bound = e.reason
        finally:
            close = getattr(stream, "close", None)
            if close:
                close()
    except AgentError as e:
        _write_status(answer_dir, "failed", e.exit_code, state, clock() - t0, None, [str(e)], None, None)
        raise
    finally:
        transcript.close()

    returncode = getattr(stream, "returncode", None)
    wall = clock() - t0
    return _finish(answer_dir, answer_id, state, bound, returncode, wall, log)


def _judge_written_answer(answer_dir: Path, answer: dict) -> tuple:
    """``(status, exit code, delivered, errors, answer, markdown)`` for an answer.json the agent wrote (gate_refused or re-audited)."""
    st = answer["status"]
    if st == "gate_refused":
        errors = _last_gate_errors(answer_dir) or ["the gate refused the answer after the repair turn"]
        errors.append("the agent could not produce a valid answer")
        return "failed", EXIT_GATE, False, errors, None, None
    ok, msgs = _audit(answer_dir)
    if not ok:
        return "failed", EXIT_GATE, False, ["final audit of the written answer failed"] + msgs, None, None
    try:
        markdown = (answer_dir / "answer.md").read_text(encoding="utf-8")
    except OSError:
        markdown = None
    code = {"answered": EXIT_OK, "short": EXIT_SHORT, "refused": EXIT_REFUSED}[st]
    return ("refused" if st == "refused" else "delivered"), code, True, [], answer, markdown


def _claude_failure_message(answer_dir: Path, state: StreamState, res: dict, returncode: int | None) -> str:
    tail = _tail(answer_dir / "stderr.log")
    why = str(res.get("result") or "") if res.get("is_error") else ""
    msg = f"claude failed (exit {returncode}, no result line)" if state.result is None else "claude reported an error"
    if state.malformed:
        msg += f", {state.malformed} malformed stream line(s)"
    return msg + (f": {why}" if why else "") + (f" | stderr: {tail}" if tail else "") + ". Fix: check `claude auth status` and subscription limits."


def _finish(answer_dir: Path, answer_id: str, state: StreamState, bound: str | None, returncode: int | None,
            wall: float, log) -> AgentResult:
    res = state.result or {}
    cost = res.get("total_cost_usd")
    usage = res.get("usage") if isinstance(res.get("usage"), dict) else {}
    answer = _read_json(answer_dir / "answer.json")
    markdown = None
    errors: list[str] = []
    status, code, delivered = "failed", EXIT_ERROR, False

    if isinstance(answer, dict) and answer.get("status") in ("answered", "short", "refused", "gate_refused"):
        status, code, delivered, errors, answer, markdown = _judge_written_answer(answer_dir, answer)
    elif state.violation:
        code, errors = EXIT_CLAUDE, [state.violation + ". Fix: check the claude flags (--tools \"\", --strict-mcp-config)."]
        answer = None
    elif bound:
        code, errors, answer = EXIT_BOUND, [f"{bound} before an accepted submission. Fix: retry, or raise --max-turns / --wall."], None
    elif state.result is not None and not res.get("is_error"):
        code, errors, answer = EXIT_BOUND, ["the agent stopped without an accepted submission. Fix: retry the request."], None
    else:
        code, errors, answer = EXIT_CLAUDE, [_claude_failure_message(answer_dir, state, res, returncode)], None
    if not delivered and code == EXIT_ERROR:
        errors = errors or ["unexpected state"]

    vk = (answer or {}).get("versions_key") or _versions_key()
    _write_status(answer_dir, status, code, state, wall, cost, errors, vk, usage, delivered=delivered, bound=bound)
    for e in errors:
        log(e)
    return AgentResult(status=status, exit_code=code, answer_id=answer_id, answer_dir=answer_dir, answer=answer,
                       markdown=markdown, turns=state.turns, wall_s=round(wall, 2), cold_runs=state.cold_runs,
                       cost_usd=cost, usage=usage, errors=errors)


def _write_status(answer_dir, status, code, state, wall, cost, errors, versions_key, usage, delivered=False, bound=None):
    st = {"status": status, "exit_code": code, "delivered": delivered, "turns": state.turns, "tool_calls": state.tool_uses,
          "wall_s": round(wall, 2), "cold_runs": state.cold_runs, "cost_usd": cost, "usage": usage or {},
          "claude_session_id": state.session_id, "versions_key": versions_key, "run_ids": state.run_ids,
          "denied_attempts": state.denied_attempts, "permission_denials": state.permission_denials,
          "init_tools": state.init_tools, "bound": bound, "errors": errors, "stderr_tail": _tail(Path(answer_dir) / "stderr.log", 500)}
    (Path(answer_dir) / "status.json").write_text(json.dumps(st, indent=2, default=str), encoding="utf-8")


# ---------------------------------------------------------------- CLI

def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m ddoagent", description="DDO build agent (dev: claude -p, subscription, local only)")
    ap.add_argument("request", help='request text, or "-" to read stdin')
    ap.add_argument("--access", default="vip", choices=list(ACCESS_TIERS))
    ap.add_argument("--out", default="data/agent")
    ap.add_argument("--budget", type=int, default=1, help="max cold generator runs (0..2; 0 = cache only)")
    ap.add_argument("--max-turns", type=int, default=12)
    ap.add_argument("--wall", type=int, default=2400)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--json", action="store_true", help="print answer.json plus status fields")
    ap.add_argument("--host", default="127.0.0.1", help="checked only; anything but 127.0.0.1 is refused")
    ap.add_argument("--quiet", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return EXIT_PREFLIGHT if e.code else 0
    request = sys.stdin.read() if a.request == "-" else a.request

    def log(msg: str) -> None:
        if not a.quiet:
            print(msg, file=sys.stderr, flush=True)

    try:
        r = generate_build(request, access=a.access, out=a.out, budget=a.budget, max_turns=a.max_turns, wall_s=a.wall,
                           model=a.model, log=log, host=a.host)
    except AgentError as e:
        print(f"error: {e}", file=sys.stderr)
        return e.exit_code
    except NotImplementedError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_PREFLIGHT
    except Exception as e:   # noqa: BLE001 - CLI boundary: any unexpected internal error becomes exit code 1
        print(f"internal error: {type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_ERROR
    if a.json:
        st = _read_json(r.answer_dir / "status.json") or {}
        print(json.dumps({"answer": r.answer, "status": st}, ensure_ascii=False, indent=2))
    elif r.markdown:
        print(r.markdown)
    for e in r.errors:
        print(f"error: {e}", file=sys.stderr)
    if r.exit_code in (EXIT_OK, EXIT_SHORT, EXIT_REFUSED):
        log(f"answer {r.answer_id}: {r.status}, exit {r.exit_code}, {r.turns} turns, {r.wall_s} s, {r.cold_runs} cold run(s)")
    return r.exit_code
