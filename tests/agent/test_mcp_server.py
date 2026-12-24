"""Tests of ddoagent.mcp_server (owner: tools): JSON-RPC conversations through serve() on in-memory streams and through a real
``python -m ddoagent.mcp_server`` subprocess. No network, no claude CLI."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from ddoagent import mcp_server, tools
from ddoagent.tools import ToolContext

ROOT = tools.ROOT
REAL_RUN = ROOT / "data" / "generated" / "m4-r4" / "melee-twf-s1-032a511b"


def rpc(i, method, params=None):
    m = {"jsonrpc": "2.0", "id": i, "method": method}
    if params is not None:
        m["params"] = params
    return json.dumps(m)


def run_serve(lines, ctx=None):
    out = io.StringIO()
    rc = mcp_server.serve(io.StringIO("\n".join(lines) + "\n"), out, ctx or ToolContext(answer_dir=Path(tempfile.gettempdir()) / "ddo-mcp-test", log_calls=False))
    assert rc == 0
    return [json.loads(x) for x in out.getvalue().splitlines()], out.getvalue()


class TestServe(unittest.TestCase):
    def test_initialize_echoes_protocol_version(self):
        for v in ("2024-11-05", "2025-06-18", "2025-11-25", "2099-01-01"):
            (resp,), _ = run_serve([rpc(1, "initialize", {"protocolVersion": v, "capabilities": {}, "clientInfo": {"name": "claude-code", "version": "2"}})])
            self.assertEqual(resp["id"], 1)
            self.assertEqual(resp["result"]["protocolVersion"], v)
            self.assertEqual(resp["result"]["capabilities"], {"tools": {}})
            self.assertEqual(resp["result"]["serverInfo"], {"name": "ddo", "version": "1"})
        (resp,), _ = run_serve([rpc(7, "initialize", {})])
        self.assertEqual(resp["result"]["protocolVersion"], mcp_server.DEFAULT_PROTOCOL_VERSION)

    def test_notifications_get_no_reply_and_ping(self):
        resps, raw = run_serve([json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}), json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {}}),
                                rpc(2, "ping")])
        self.assertEqual(resps, [{"jsonrpc": "2.0", "id": 2, "result": {}}])

    def test_tools_list_has_all_tools(self):
        (resp,), _ = run_serve([rpc(1, "tools/list")])
        names = [t["name"] for t in resp["result"]["tools"]]
        self.assertEqual(names, list(tools.TOOL_NAMES))
        self.assertEqual(len(names), len(tools.TOOL_NAMES))
        for t in resp["result"]["tools"]:
            self.assertEqual(set(t), {"name", "description", "inputSchema"})
            self.assertEqual(t["inputSchema"]["type"], "object")
            json.dumps(t["inputSchema"])

    def test_tools_call_ok_and_error(self):
        resps, _ = run_serve([
            rpc(1, "tools/call", {"name": "get_proposal", "arguments": {"run_id": "melee-twf-s1-032a511b", "proposal_id": "01-peak"}}),
            rpc(2, "tools/call", {"name": "get_proposal", "arguments": {"run_id": "../etc", "proposal_id": "03-peak"}}),
            rpc(3, "tools/call", {"name": "show_kb_build", "arguments": {}})])
        for r in resps:
            res = r["result"]
            self.assertEqual(len(res["content"]), 1)
            self.assertEqual(res["content"][0]["type"], "text")
            env = json.loads(res["content"][0]["text"])
            self.assertEqual(res["isError"], not env["ok"])
            self.assertLessEqual(len(res["content"][0]["text"]), tools.MAX_TOOL_RESULT_CHARS)
        envs = [json.loads(r["result"]["content"][0]["text"]) for r in resps]
        self.assertEqual(envs[0]["error"]["code"], "unknown_proposal")
        self.assertEqual(envs[1]["error"]["code"], "bad_arguments")
        self.assertTrue(all(not e["ok"] for e in envs))
        self.assertTrue(all(r["result"]["isError"] for r in resps))

    def test_tools_call_success_is_not_an_error(self):
        spec = tools.TOOLS["describe_intent_schema"]
        ok = tools.ToolSpec(spec.name, spec.description, spec.input_schema, lambda c, a: tools._ok("describe_intent_schema", {"hello": "wörld"}))
        with mock.patch.dict(tools.TOOLS, {"describe_intent_schema": ok}):
            (resp,), raw = run_serve([rpc(1, "tools/call", {"name": "describe_intent_schema", "arguments": {}})])
        self.assertFalse(resp["result"]["isError"])
        self.assertEqual(json.loads(resp["result"]["content"][0]["text"])["data"], {"hello": "wörld"})
        self.assertTrue(raw.isascii())                                               # protocol stream is ASCII-escaped: no encoding surprises

    def test_arguments_may_be_omitted(self):
        (resp,), _ = run_serve([rpc(1, "tools/call", {"name": "get_proposal"})])
        self.assertTrue(resp["result"]["isError"])
        env = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(env["error"]["code"], "bad_arguments")

    def test_protocol_errors(self):
        resps, _ = run_serve([
            "{not json",
            rpc(1, "resources/list"),
            rpc(2, "tools/call", {"name": "bash", "arguments": {"command": "ls"}}),
            rpc(3, "tools/call", {"name": "get_parse", "arguments": ["x"]}),
            rpc(4, "tools/call", "nope"),
            json.dumps([1, 2]),
            json.dumps({"jsonrpc": "2.0", "id": 5}),
            "",
            "   ",
            rpc(6, "ping")])
        by = {r["id"]: r for r in resps}
        self.assertEqual(resps[0]["error"]["code"], -32700)
        self.assertIsNone(resps[0]["id"])
        self.assertEqual(by[1]["error"]["code"], -32601)
        self.assertEqual(by[2]["error"]["code"], -32602)
        self.assertEqual(by[3]["error"]["code"], -32602)
        self.assertEqual(by[4]["error"]["code"], -32602)
        self.assertEqual(by[5]["error"]["code"], -32600)
        self.assertEqual(by[6]["result"], {})
        self.assertIn(-32600, [r["error"]["code"] for r in resps if "error" in r and r.get("id") is None])      # the JSON array
        self.assertEqual(len(resps), 8)                                                                       # blank lines produce nothing

    def test_one_bad_message_does_not_stop_the_server(self):
        with mock.patch.object(tools, "tool_definitions", side_effect=RuntimeError("boom")), mock.patch("traceback.print_exc"):
            resps, _ = run_serve([rpc(1, "tools/list"), rpc(2, "ping")])
        self.assertEqual(resps[0]["error"]["code"], -32603)
        self.assertEqual(resps[1]["result"], {})

    def test_state_is_shared_across_calls(self):
        """The tool-call counter lives in the context: the 31st call is refused."""
        ctx = ToolContext(answer_dir=Path(tempfile.gettempdir()) / "ddo-mcp-test", log_calls=False)
        resps, _ = run_serve([rpc(i, "tools/call", {"name": "get_parse", "arguments": {"run_id": "melee-twf-s1-032a511b", "proposal_id": "01-peak"}})
                              for i in range(1, tools.MAX_TOOL_CALLS + 2)], ctx)
        codes = [json.loads(r["result"]["content"][0]["text"])["error"]["code"] for r in resps]
        self.assertEqual(codes[:tools.MAX_TOOL_CALLS], ["unknown_proposal"] * tools.MAX_TOOL_CALLS)
        self.assertEqual(codes[-1], "tool_call_limit")


class TestSubprocess(unittest.TestCase):
    """The real server process, driven by piping JSON-RPC lines (what the claude CLI does)."""

    def setUp(self):
        self.dir = tools.ANSWERS_ROOT_DEFAULT / f"_test-mcp-{uuid.uuid4().hex[:8]}"
        self.addCleanup(shutil.rmtree, self.dir, True)

    def env(self, **extra):
        e = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_") and k != "APP_ENV"}
        e.update({"PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"})
        e.update(extra)
        return e

    def spawn(self, args, stdin_lines, env=None, timeout=120):
        return subprocess.run([sys.executable, "-m", "ddoagent.mcp_server", *args], input="\n".join(stdin_lines) + "\n", capture_output=True, text=True, encoding="utf-8",
                              cwd=str(ROOT), env=env or self.env(), timeout=timeout)

    def test_end_to_end_conversation(self):
        lines = [rpc(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}),
                 json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                 rpc(2, "tools/list"),
                 rpc(3, "tools/call", {"name": "get_proposal", "arguments": {"run_id": "melee-twf-s1-032a511b", "proposal_id": "01-peak"}}),
                 rpc(4, "tools/call", {"name": "search_kb", "arguments": {"text": "--limit 99"}}),
                 rpc(5, "tools/call", {"name": "describe_intent_schema", "arguments": {}}),
                 rpc(6, "bogus/method")]
        p = self.spawn(["--answer-dir", str(self.dir.relative_to(ROOT)), "--cold-budget", "0"], lines)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = p.stdout.splitlines()
        resps = [json.loads(x) for x in out]                                        # EVERY stdout line is a JSON-RPC message
        self.assertTrue(all(r["jsonrpc"] == "2.0" for r in resps))
        self.assertEqual([r["id"] for r in resps], [1, 2, 3, 4, 5, 6])
        self.assertEqual(resps[0]["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(len(resps[1]["result"]["tools"]), len(tools.TOOL_NAMES))
        self.assertEqual(json.loads(resps[2]["result"]["content"][0]["text"])["error"]["code"], "unknown_proposal")
        self.assertEqual(json.loads(resps[3]["result"]["content"][0]["text"])["error"]["code"], "bad_arguments")
        schema = json.loads(resps[4]["result"]["content"][0]["text"])
        self.assertTrue(schema["ok"], schema)
        self.assertEqual(schema["data"]["level"], 36)
        self.assertEqual(len(schema["data"]["engines"]), 16)
        self.assertEqual(resps[5]["error"]["code"], -32601)
        log = [json.loads(x) for x in (self.dir / "tools.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([x["name"] for x in log], ["get_proposal", "search_kb", "describe_intent_schema"])
        self.assertTrue(all("path" not in json.loads(x["args"]) for x in log))

    @unittest.skipUnless(REAL_RUN.is_dir(), "round-4 run folders not present")
    @unittest.skipIf(not os.environ.get("DDO_TEST_NO_PIN") and tools._versions_key() != tools._objectives().versions_key(),
                     "round-4 caches carry an older engine versions_key (pinned in-process by tests/agent/__init__.py; a subprocess cannot be pinned)")
    def test_warm_run_through_the_process(self):
        lines = [rpc(1, "initialize", {"protocolVersion": "2025-06-18"}),
                 rpc(2, "tools/call", {"name": "run_generator", "arguments": {"engine": "melee-twf"}}),
                 rpc(3, "tools/call", {"name": "get_proposal", "arguments": {"run_id": "melee-twf-s1-032a511b", "proposal_id": "01-peak"}}),
                 rpc(4, "tools/call", {"name": "run_generator", "arguments": {"engine": "melee-twf", "races": ["Shifter"], "must_classes": ["Artificer"], "past_lives": "none", "tomes": "none"}})]
        p = self.spawn(["--answer-dir", str(self.dir), "--cold-budget", "0"], lines)
        self.assertEqual(p.returncode, 0, p.stderr)
        envs = [json.loads(json.loads(x)["result"]["content"][0]["text"]) for x in p.stdout.splitlines()[1:]]
        self.assertEqual((envs[0]["data"]["source"], envs[0]["data"]["n_delivered"]), ("cache", 4))
        self.assertTrue(envs[1]["ok"])
        stored = json.loads((REAL_RUN / "proposals" / "01-peak.json").read_text(encoding="utf-8"))
        self.assertEqual(envs[1]["data"]["values"]["display"]["dps_ratio_lo"], f"{stored['vector_tier2_lo'][0]:.2f}")   # derived from the stored run, not pinned
        self.assertEqual(envs[2]["error"]["code"], "cold_budget_exhausted")           # budget 0: nothing is spawned

    def test_refuses_dangerous_environments(self):
        for extra in ({"ANTHROPIC_API_KEY": "sk-x"}, {"ANTHROPIC_API_KEY": ""}, {"APP_ENV": "prod"}, {"ANTHROPIC_BASE_URL": "https://evil.example"}):
            p = self.spawn(["--answer-dir", str(self.dir)], [rpc(1, "ping")], env=self.env(**extra), timeout=60)
            self.assertEqual(p.returncode, 2, (extra, p.stdout, p.stderr))
            self.assertEqual(p.stdout, "")                                              # never a protocol message
            self.assertIn("Fix:", p.stderr)
            self.assertNotIn("sk-x", p.stderr)

    def test_refuses_network_options_and_paths_outside_data_agent(self):
        for args in (["--answer-dir", str(self.dir), "--listen", "0.0.0.0:80"], ["--answer-dir", str(self.dir), "--host=0.0.0.0"], ["--answer-dir", str(self.dir), "--port", "8080"],
                     ["--answer-dir", "/tmp/elsewhere"], ["--answer-dir", str(ROOT / "data" / "generated" / "x")], ["--answer-dir", str(tools.ANSWERS_ROOT_DEFAULT / ".." / "x")],
                     ["--answer-dir", str(self.dir), "--cold-budget", "3"], []):
            p = self.spawn(args, [rpc(1, "ping")], timeout=60)
            self.assertEqual(p.returncode, 2, (args, p.stderr))
            self.assertEqual(p.stdout, "")


class TestReadonlyProfileMessages(unittest.TestCase):
    """Release 0 lot E: ``handle_message(..., profile="readonly")`` is what the HTTP transport calls; the default (stdio) behaviour stays as above."""

    def ctx(self):
        return ToolContext(answer_dir=Path(tempfile.gettempdir()) / "ddo-mcp-test-ro", log_calls=False, kb_dir=ROOT / "tests" / "web" / "fixtures" / "kb")

    def test_tools_list_depends_on_the_profile(self):
        ro = mcp_server.handle_message(self.ctx(), json.loads(rpc(1, "tools/list")), "readonly")
        self.assertEqual([t["name"] for t in ro["result"]["tools"]], list(tools.READONLY_TOOLS))
        full = mcp_server.handle_message(self.ctx(), json.loads(rpc(1, "tools/list")))
        self.assertEqual([t["name"] for t in full["result"]["tools"]], list(tools.TOOL_NAMES))

    def test_write_tool_call_is_an_error_result_in_the_readonly_profile(self):
        msg = json.loads(rpc(2, "tools/call", {"name": "run_generator", "arguments": {"engine": "caster"}}))
        resp = mcp_server.handle_message(self.ctx(), msg, "readonly")
        self.assertTrue(resp["result"]["isError"])
        self.assertEqual(json.loads(resp["result"]["content"][0]["text"])["error"]["code"], "tool_not_available")
        resp = mcp_server.handle_message(self.ctx(), json.loads(rpc(3, "tools/call", {"name": "not_a_tool", "arguments": {}})), "readonly")
        self.assertEqual(json.loads(resp["result"]["content"][0]["text"])["error"]["code"], "tool_not_available")

    def test_default_profile_still_rejects_an_unknown_tool_as_invalid_params(self):
        resp = mcp_server.handle_message(self.ctx(), json.loads(rpc(4, "tools/call", {"name": "check_build", "arguments": {}})))
        self.assertEqual(resp["error"]["code"], mcp_server.INVALID_PARAMS)


class TestMainInProcess(unittest.TestCase):
    def test_main_refuses_without_starting(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(mcp_server.main(["--answer-dir", str(tools.ANSWERS_ROOT_DEFAULT / "_never")]), 2)
        self.assertIn("ANTHROPIC_API_KEY", err.getvalue())
        self.assertFalse((tools.ANSWERS_ROOT_DEFAULT / "_never").exists())


if __name__ == "__main__":
    unittest.main()
