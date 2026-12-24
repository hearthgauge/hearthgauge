"""Tests of ddoagent.mcp_http (Release 0, lot E): the read-only MCP server over HTTP, on 127.0.0.1 with an ephemeral port only.

Real sockets on the loopback interface, a fake clock for the rate window and the session expiry. No network beyond loopback, no ``claude`` CLI."""
from __future__ import annotations

import http.client
import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ddoagent import mcp_http, tools

ROOT = tools.ROOT
FIXTURE_KB = ROOT / "tests" / "web" / "fixtures" / "kb"
SYNTH = ROOT / "tests" / "engine" / "fixtures" / "synthetic"
SID = mcp_http.SESSION_HEADER


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def rpc(i, method, params=None):
    m = {"jsonrpc": "2.0", "id": i, "method": method}
    if params is not None:
        m["params"] = params
    return m


class HttpCase(unittest.TestCase):
    allow_origins: tuple = ()
    isolate_envelope = True

    def setUp(self):
        quiet = mock.patch("sys.stderr", io.StringIO())      # the server logs one line per refusal (no IP, no body): keep the test output clean
        quiet.start()
        self.addCleanup(quiet.stop)
        self.clock = FakeClock()
        self.scratch = Path(tempfile.mkdtemp(prefix="mcp-http-test-"))
        self.addCleanup(shutil.rmtree, self.scratch, ignore_errors=True)
        # loop 25: describe_intent_schema asks the KB envelope, which builds and SAVES it when the shared one lacks the scenario. Inside the server
        # thread that build read 0 rows, so a run of this module could overwrite data/cache/generate/kb_envelope.json (shared by every worktree)
        # with an empty envelope and fail test_generate's published-run check in every other shard. The envelope of these tests lives in the scratch.
        # TestSharedEnvelopeUntouched sets isolate_envelope = False to run the real path against the shared file (the patch must not hide a write).
        if self.isolate_envelope:
            from ddoengine.objectives import envelope
            env_patch = mock.patch.multiple(envelope, ENVELOPE_PATH=self.scratch / "env" / "kb_envelope.json", CACHE_DIR=self.scratch / "env")
            env_patch.start()
            self.addCleanup(env_patch.stop)
        from ddoengine.objectives import envelope as _env
        mem = dict(_env._ENV_MEM)                             # the in-process copy too: the read-only tool view builds a pool of 0 rows,
        _env._ENV_MEM.update(doc=None, key=None)              # which must not outlive this test (it broke test_objectives later in the shard)
        self.addCleanup(_env._ENV_MEM.update, mem)
        self.server = mcp_http.make_server("127.0.0.1", 0, FIXTURE_KB, self.allow_origins, self.scratch, self.clock)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)

    def request(self, method="POST", path="/mcp", body=None, headers=None, raw=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": host or f"127.0.0.1:{self.port}"}
        if body is not None or raw is not None:
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        payload = raw if raw is not None else (json.dumps(body) if body is not None else None)
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for k, v in h.items():
            conn.putheader(k, v)
        if payload is not None and "Content-Length" not in h:
            conn.putheader("Content-Length", str(len(payload.encode() if isinstance(payload, str) else payload)))
        conn.endheaders(payload.encode() if isinstance(payload, str) else payload)
        resp = conn.getresponse()
        data = resp.read()
        out = (resp.status, {k.lower(): v for k, v in resp.getheaders()}, data)
        conn.close()
        return out

    def rpc(self, body, sid=None, **kw):
        status, headers, data = self.request(body=body, headers=({SID: sid} if sid else None), **kw)
        return status, headers, (json.loads(data) if data else None)

    def open_session(self):
        status, headers, body = self.rpc(rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}))
        self.assertEqual(status, 200, body)
        sid = headers[SID.lower()]
        self.assertRegex(sid, r"^[0-9a-f]{32}$")
        return sid

    def call_tool(self, sid, name, arguments, i=9):
        status, _h, body = self.rpc(rpc(i, "tools/call", {"name": name, "arguments": arguments}), sid)
        self.assertEqual(status, 200, body)
        result = body["result"]
        return result["isError"], json.loads(result["content"][0]["text"])


class TestProtocol(HttpCase):
    def test_initialize_ping_and_tools_list(self):
        sid = self.open_session()
        status, _h, body = self.rpc(rpc(2, "ping"), sid)
        self.assertEqual((status, body), (200, {"jsonrpc": "2.0", "id": 2, "result": {}}))
        status, _h, body = self.rpc(rpc(3, "tools/list"), sid)
        names = [t["name"] for t in body["result"]["tools"]]
        self.assertEqual(names, list(tools.READONLY_TOOLS))
        self.assertNotIn("run_generator", names)
        self.assertNotIn("submit_answer", names)

    def test_session_is_optional_for_a_stateless_client(self):
        status, _h, body = self.rpc(rpc(1, "tools/list"))
        self.assertEqual(status, 200)
        self.assertEqual([t["name"] for t in body["result"]["tools"]], list(tools.READONLY_TOOLS))
        is_error, env = self.call_tool(None, "search_kb", {"level": "A"})
        self.assertFalse(is_error)
        self.assertEqual([b["kb_id"] for b in env["data"]["builds"]], ["55555555"])

    def test_write_tools_answer_with_a_catalogue_error(self):
        sid = self.open_session()
        for name in ("run_generator", "submit_answer", "get_proposal"):
            is_error, env = self.call_tool(sid, name, {"engine": "caster"})
            self.assertTrue(is_error)
            self.assertEqual(env["error"]["code"], "tool_not_available", name)

    def test_search_over_http_carries_the_provenance_fields(self):
        sid = self.open_session()
        is_error, env = self.call_tool(sid, "search_kb", {"cls": "Barbarian"})
        self.assertFalse(is_error)
        for row in env["data"]["builds"]:
            for field in ("source", "date", "confiance", "cite_as"):
                self.assertTrue(row[field], field)

    def test_check_build_over_http_matches_service_report(self):
        import service
        from datetime import datetime, timezone
        raw = (SYNTH / "synthetic-melee.DDOBuild").read_bytes()
        want = service.report(raw, today=datetime.now(timezone.utc).date())["rules"]["status"]
        sid = self.open_session()
        is_error, env = self.call_tool(sid, "check_build", {"build_text": raw.decode("utf-8")})
        self.assertFalse(is_error, env)
        self.assertEqual(env["data"]["status"], want)
        self.assertEqual(env["data"]["provenance"], "11111111")

    def test_notification_gets_202_and_no_body(self):
        sid = self.open_session()
        status, _h, data = self.request(body={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers={SID: sid})
        self.assertEqual((status, data), (202, b""))

    def test_unknown_method_is_a_jsonrpc_error(self):
        status, _h, body = self.rpc(rpc(5, "resources/list"))
        self.assertEqual(status, 200)
        self.assertEqual(body["error"]["code"], -32601)

    def test_bad_json_and_batches(self):
        status, _h, data = self.request(raw="{not json")
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(data)["error"]["code"], -32700)
        status, _h, data = self.request(raw=json.dumps([rpc(1, "ping"), rpc(2, "ping")]))
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(data)["error"]["code"], -32600)
        status, _h, data = self.request(raw=b"\xff\xfe{}")
        self.assertEqual(status, 400)

    def test_healthz_and_other_paths(self):
        status, _h, data = self.request("GET", "/healthz")
        self.assertEqual((status, json.loads(data)), (200, {"ok": True, "profile": "readonly"}))
        self.assertEqual(self.request("GET", "/mcp")[0], 405)
        self.assertEqual(self.request("GET", "/")[0], 404)
        self.assertEqual(self.request("POST", "/other", body=rpc(1, "ping"))[0], 404)
        self.assertEqual(self.request("PUT", "/mcp", body=rpc(1, "ping"))[0], 405)

    def test_delete_ends_a_session(self):
        sid = self.open_session()
        self.assertEqual(self.request("DELETE", "/mcp", headers={SID: sid})[0], 204)
        status, _h, body = self.rpc(rpc(2, "ping"), sid)
        self.assertEqual((status, body["error"]["code"]), (404, -32001))
        self.assertEqual(self.request("DELETE", "/mcp", headers={SID: sid})[0], 404)


class TestGuards(HttpCase):
    def test_a_browser_origin_is_refused(self):
        status, _h, data = self.request(body=rpc(1, "ping"), headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(data)["error"]["code"], "origin_not_allowed")
        for origin in ("null", f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"):
            self.assertEqual(self.request(body=rpc(1, "ping"), headers={"Origin": origin})[0], 403, "the default list is empty: even the server's own origin")
        self.assertEqual(self.request("GET", "/healthz", headers={"Origin": "https://evil.example"})[0], 403)

    def test_no_origin_is_allowed(self):
        self.assertEqual(self.request(body=rpc(1, "ping"))[0], 200)

    def test_dns_rebinding_host_is_refused(self):
        for host in ("evil.example", "evil.example:80", f"evil.example:{self.port}", "127.0.0.1", f"127.0.0.2:{self.port}"):
            status, _h, data = self.request(body=rpc(1, "ping"), host=host)
            self.assertEqual(status, 403, host)
            self.assertEqual(json.loads(data)["error"]["code"], "host_not_allowed")
        self.assertEqual(self.request(body=rpc(1, "ping"), host=f"localhost:{self.port}")[0], 200)

    def test_body_too_large_is_refused_with_413(self):
        big = json.dumps(rpc(1, "tools/call", {"name": "check_build", "arguments": {"build_text": "<" + "a" * (mcp_http.MAX_BODY_BYTES)}}))
        self.assertGreater(len(big), mcp_http.MAX_BODY_BYTES)
        status, _h, data = self.request(raw=big)
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(data)["error"]["code"], "payload_too_large")

    def test_the_server_does_not_read_a_huge_declared_body(self):
        status, _h, data = self.request(raw="{}", headers={"Content-Length": str(50 * 1024 * 1024)})
        self.assertEqual(status, 413)

    def test_the_limit_itself_is_accepted(self):
        pad = "x" * (mcp_http.MAX_BODY_BYTES - len(json.dumps(rpc(1, "ping", {"pad": ""}))))
        body = json.dumps(rpc(1, "ping", {"pad": pad}))
        self.assertEqual(len(body), mcp_http.MAX_BODY_BYTES)
        self.assertEqual(self.request(raw=body)[0], 200)

    def test_only_json_and_a_length(self):
        status, _h, data = self.request(raw=json.dumps(rpc(1, "ping")), headers={"Content-Type": "text/plain"})
        self.assertEqual((status, json.loads(data)["error"]["code"]), (415, "unsupported_media_type"))
        self.assertEqual(self.request(raw=json.dumps(rpc(1, "ping")), headers={"Content-Type": "application/json; charset=utf-8"})[0], 200)
        self.assertEqual(self.request(raw="{}", headers={"Transfer-Encoding": "chunked", "Content-Length": "2"})[0], 411)
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        s.sendall(f"POST /mcp HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\nContent-Type: application/json\r\n\r\n".encode())
        self.assertIn(b" 411 ", s.recv(4096).split(b"\r\n")[0])
        s.close()

    def test_unknown_malformed_and_expired_sessions(self):
        for sid in ("0" * 32, "nothex", "A" * 32, "../../etc"):
            status, _h, body = self.rpc(rpc(1, "ping"), sid)
            self.assertEqual((status, body["error"]["code"]), (404, -32001), sid)
        sid = self.open_session()
        self.clock.now += mcp_http.SESSION_IDLE_S - 1
        self.assertEqual(self.rpc(rpc(2, "ping"), sid)[0], 200, "a request renews the session")
        self.clock.now += mcp_http.SESSION_IDLE_S + 1
        status, _h, body = self.rpc(rpc(3, "ping"), sid)
        self.assertEqual((status, body["error"]["code"]), (404, -32001))

    def test_session_cap(self):
        self.server.sessions.max_sessions = 2
        self.open_session()
        self.open_session()
        self.clock.now += 61                       # the anonymous bucket (initialize) slides
        status, _h, body = self.rpc(rpc(1, "initialize", {}))
        self.assertEqual(status, 503)
        self.assertNotIn(SID.lower(), _h)
        self.clock.now += mcp_http.SESSION_IDLE_S + 1
        self.open_session()


class TestRateLimit(HttpCase):
    def test_the_61st_call_of_the_minute_is_refused(self):
        sid = self.open_session()
        for i in range(mcp_http.RATE_LIMIT):
            self.assertEqual(self.rpc(rpc(i, "ping"), sid)[0], 200, i)
        status, headers, body = self.rpc(rpc(99, "ping"), sid)
        self.assertEqual(status, 429)
        self.assertEqual(body["error"]["code"], -32029)
        self.assertEqual(body["error"]["message"], "Rate limit: 60 requests per minute")
        self.assertGreaterEqual(int(headers["retry-after"]), 1)
        self.assertEqual(body["error"]["data"]["retry_after"], int(headers["retry-after"]))

    def test_the_window_slides(self):
        sid = self.open_session()
        for i in range(mcp_http.RATE_LIMIT):
            self.rpc(rpc(i, "ping"), sid)
        self.assertEqual(self.rpc(rpc(0, "ping"), sid)[0], 429)
        self.clock.now += 61
        self.assertEqual(self.rpc(rpc(0, "ping"), sid)[0], 200)

    def test_the_bucket_is_per_session(self):
        a = self.open_session()
        self.clock.now += 61
        b = self.open_session()
        for i in range(mcp_http.RATE_LIMIT):
            self.rpc(rpc(i, "ping"), a)
        self.assertEqual(self.rpc(rpc(0, "ping"), a)[0], 429)
        self.assertEqual(self.rpc(rpc(0, "ping"), b)[0], 200)

    def test_requests_without_a_session_share_one_bucket(self):
        for i in range(mcp_http.RATE_LIMIT):
            self.assertEqual(self.rpc(rpc(i, "ping"))[0], 200, i)
        status, _h, body = self.rpc(rpc(0, "ping"))
        self.assertEqual((status, body["error"]["code"]), (429, -32029))

    def test_refused_calls_still_count_but_cost_nothing_to_serve(self):
        sid = self.open_session()
        for i in range(mcp_http.RATE_LIMIT):
            self.call_tool(sid, "run_generator", {"engine": "caster"}, i)
        self.assertEqual(self.rpc(rpc(0, "tools/list"), sid)[0], 429)

    def test_no_ip_and_no_body_in_the_logs(self):
        # the handler's own log line (client address) is silenced and the server counts only
        self.request(body=rpc(1, "ping"))
        self.assertTrue(all(isinstance(v, int) for v in self.server.counts.values()))
        self.assertIsNone(mcp_http.McpRequestHandler.log_message(None, "%s", "203.0.113.9"), "the stock handler would print the client address")


class TestAllowedOrigin(HttpCase):
    allow_origins = ("https://mcp.example.org/",)

    def test_a_listed_origin_and_its_host_pass(self):
        status, _h, _d = self.request(body=rpc(1, "ping"), headers={"Origin": "https://mcp.example.org"})
        self.assertEqual(status, 200)
        status, _h, _d = self.request(body=rpc(1, "ping"), headers={"Origin": "https://MCP.example.org/"})
        self.assertEqual(status, 200)
        status, _h, _d = self.request(body=rpc(1, "ping"), host="mcp.example.org")
        self.assertEqual(status, 200)
        self.assertEqual(self.request(body=rpc(1, "ping"), headers={"Origin": "https://other.example.org"})[0], 403)


class WriteWatch:
    """Records, through one process-wide audit hook, every file write this process makes to a path under ``roots`` while ``active``.

    Loop 25: the old test snapshotted the whole working tree and the shared ``data/cache`` before and after the session, so a parallel shard (a log
    file in the tree, a cache rebuilt by another module) made it fail. A hook sees only this process's own writes, so it cannot be fooled by a
    neighbour and it names the offending call. ``subprocess`` spawns are recorded too: a child's writes would escape the hook."""
    _WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
    _PATH_EVENTS = {"os.rename": (0, 1), "os.replace": (0, 1), "os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "os.truncate": (0,),
                    "os.utime": (0,), "os.chmod": (0,), "os.chown": (0,), "os.symlink": (0, 1), "os.link": (0, 1), "shutil.copyfile": (1,),
                    "shutil.copymode": (1,), "shutil.copystat": (1,), "shutil.rmtree": (0,), "shutil.move": (0, 1), "sqlite3.connect": (0,)}
    _IGNORED_PARTS = {".git", "__pycache__", ".venv", "node_modules", ".claude", ".pytest_cache"}   # as the snapshot of loop 24 skipped them: the interpreter writes .pyc on a first import
    _hook_installed = False
    _watches: list = []

    def __init__(self, roots):
        self.roots = [os.path.realpath(r) + os.sep for r in roots]
        self.writes: list = []
        self.spawns: list = []
        self.active = False

    @classmethod
    def _audit(cls, event, args):
        if not cls._watches:
            return
        if event == "open":
            path, _mode, flags = args
            if not isinstance(flags, int) or not flags & cls._WRITE_FLAGS:
                return
            paths = (path,)
        elif event in cls._PATH_EVENTS:
            paths = tuple(args[i] for i in cls._PATH_EVENTS[event] if i < len(args))
        elif event in ("subprocess.Popen", "os.system", "os.posix_spawn", "os.exec", "os.fork"):
            for w in list(cls._watches):
                w.spawns.append(event)
            return
        else:
            return
        for p in paths:
            if isinstance(p, int) or p is None:
                continue
            try:
                full = os.path.realpath(os.fsdecode(p))
            except (TypeError, ValueError):
                continue
            for w in list(cls._watches):
                for r in w.roots:
                    if (full + os.sep).startswith(r) and not cls._IGNORED_PARTS & set(full[len(r):].split(os.sep)):
                        w.writes.append((event, full))
                        break

    def __enter__(self):
        if not WriteWatch._hook_installed:
            sys.addaudithook(WriteWatch._audit)          # an audit hook cannot be removed: it does nothing while no watch is active
            WriteWatch._hook_installed = True
        WriteWatch._watches.append(self)
        return self

    def __exit__(self, *exc):
        WriteWatch._watches.remove(self)
        return False


class TestSharedEnvelopeUntouched(HttpCase):
    """The envelope patch of HttpCase keeps the other tests off the shared cache, so it also hides a write there. This class runs the real
    ``describe_intent_schema`` path against the shared ``data/cache/generate/kb_envelope.json`` and proves the session leaves it alone."""
    isolate_envelope = False

    def test_describe_intent_schema_leaves_the_shared_kb_envelope_untouched(self):
        shared = ROOT / "data" / "cache" / "generate" / "kb_envelope.json"
        if not shared.exists():
            self.skipTest("no shared envelope yet: the first call builds and saves it by design, nothing to guard")
        from ddoengine.objectives import envelope
        doc = json.loads(shared.read_text(encoding="utf-8"))
        if doc.get("key") != envelope._envelope_key():
            self.skipTest("the shared envelope is keyed to other engine versions: the first call rebuilds and saves it by design")
        scenario = (doc.get("scenarios") or {}).get("P_reaper")
        if scenario is None:
            self.skipTest("the shared envelope lacks P_reaper: the first call adds it by design, nothing to guard")
        self.assertGreater(scenario.get("n_rows", 0), 0, f"{shared} holds an EMPTY envelope (n_rows 0): a build that read no KB row saved it and every later "
                           "run reuses it. Fix: delete the file so the next call rebuilds it, and make objectives.envelope._save_env refuse n_rows == 0.")
        before = (shared.read_bytes(), shared.stat().st_mtime_ns)
        with WriteWatch([os.path.realpath(shared.parent)]) as watch:
            sid = self.open_session()
            self.call_tool(sid, "describe_intent_schema", {})
        self.assertEqual(watch.writes, [], "the session wrote into data/cache/generate")
        self.assertEqual((shared.read_bytes(), shared.stat().st_mtime_ns), before, "the shared KB envelope was rewritten by a read-only session")


class TestNoWritesOutsideScratch(HttpCase):
    def test_a_whole_session_creates_nothing_in_the_working_tree(self):
        roots = [str(ROOT)] + [os.path.realpath(ROOT / "data" / d) for d in ("cache", "ddobuilder") if (ROOT / "data" / d).is_symlink()]
        with WriteWatch(roots) as watch:
            sid = self.open_session()
            self.call_tool(sid, "describe_intent_schema", {})
            self.call_tool(sid, "search_kb", {"text": "synthetic"})
            self.call_tool(sid, "show_kb_build", {"kb_id": "11111111"})
            self.call_tool(sid, "check_build", {"build_text": (SYNTH / "synthetic-melee.DDOBuild").read_text(encoding="utf-8")})
            self.call_tool(sid, "check_build", {"build_text": "https://example.org/x"})
            self.call_tool(sid, "check_answer", {"answer": {"status": "short", "language": "en", "summary": "x"}})
            self.call_tool(sid, "run_generator", {"engine": "caster"})
            self.call_tool(sid, "submit_answer", {"answer": {}})
        self.assertEqual(watch.writes, [], "files written, renamed, removed or created in the working tree or the shared data")
        self.assertEqual(watch.spawns, [], "a child process would write outside the hook's view")
        self.assertFalse(any(self.scratch.glob("session-*/*")), "not even the disposable directory is written by these calls")

    def test_the_write_watch_sees_every_kind_of_write_and_ignores_reads_and_other_dirs(self):
        base = Path(tempfile.mkdtemp(prefix="watch-root-"))
        other = Path(tempfile.mkdtemp(prefix="watch-other-"))
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        (base / "old.txt").write_text("x", encoding="utf-8")
        with WriteWatch([str(base)]) as watch:
            (base / "old.txt").read_text(encoding="utf-8")
            (other / "elsewhere.txt").write_text("y", encoding="utf-8")                    # outside the watched root: not a violation
            self.assertEqual(watch.writes, [])
            (base / "__pycache__").mkdir()                                                 # bytecode of a first import: not a write of the session
            (base / "__pycache__" / "m.cpython-312.pyc").write_bytes(b"x")
            self.assertEqual(watch.writes, [])
            (base / "new.txt").write_text("z", encoding="utf-8")                           # create
            with open(base / "old.txt", "a", encoding="utf-8") as fh:                      # append
                fh.write("q")
            os.rename(base / "old.txt", base / "moved.txt")                                # rename
            os.mkdir(base / "d")                                                           # mkdir
            os.remove(base / "new.txt")                                                    # remove
        kinds = {e for e, _p in watch.writes}
        self.assertTrue({"open", "os.rename", "os.mkdir", "os.remove"} <= kinds, watch.writes)
        self.assertEqual(sum(1 for e, _p in watch.writes if e == "open"), 2)
        with WriteWatch([str(base)]) as late:                                              # a finished watch no longer records
            pass
        (base / "after.txt").write_text("1", encoding="utf-8")
        self.assertEqual(late.writes, [])

    def test_a_tool_that_writes_into_the_tree_would_fail_the_session_check(self):
        probe = Path(tempfile.mkdtemp(prefix="watch-probe-"))
        self.addCleanup(shutil.rmtree, probe, ignore_errors=True)
        with WriteWatch([str(probe)]) as watch:
            sid = self.open_session()
            real_read = Path.read_text
            # a tool that writes while it reads; the read itself stays real: a fake "{}" here fed every engine cache filled during the call
            # (KB rows, labels, scenarios) and gave the 0-row KB envelope that later modules of the same process reused (loop 25)
            leak = lambda self_, *a, **k: ((probe / "leak.txt").write_text("x"), real_read(self_, *a, **k))[1]
            with mock.patch.object(Path, "read_text", autospec=True, side_effect=leak):
                self.rpc(rpc(9, "tools/call", {"name": "describe_intent_schema", "arguments": {}}), sid)
        self.assertTrue(any(p.endswith("leak.txt") for _e, p in watch.writes), watch.writes)


class TestCli(unittest.TestCase):
    def start(self, *extra, env=None):
        e = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_")}
        e.update(env or {})
        return subprocess.Popen([sys.executable, "-E", "-s", "-m", "ddoagent.mcp_http", "--listen", "127.0.0.1:0", "--kb-dir", str(FIXTURE_KB), *extra],
                                cwd=str(ROOT), env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def wait_port(self, proc):
        deadline = time.time() + 30
        while time.time() < deadline:
            line = proc.stderr.readline()
            if not line:
                break
            m = re.search(r"listening on 127\.0\.0\.1:(\d+)", line)
            if m:
                return int(m.group(1))
        proc.kill()
        self.fail("server did not start: " + (proc.stderr.read() or ""))

    def test_server_lists_no_write_tool_and_stops_on_sigterm(self):
        proc = self.start(env={"APP_ENV": "prod"})                 # allowed in this profile
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        port = self.wait_port(proc)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        conn.request("POST", "/mcp", json.dumps(rpc(1, "tools/list")), {"Content-Type": "application/json"})
        resp = conn.getresponse()
        body = json.loads(resp.read())
        self.assertEqual(resp.status, 200)
        names = [t["name"] for t in body["result"]["tools"]]
        self.assertEqual(names, list(tools.READONLY_TOOLS))
        self.assertNotIn("run_generator", names)
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=20), 0)
        proc.stdout.close()
        proc.stderr.close()

    def test_non_loopback_and_bad_listen_are_refused(self):
        for listen in ("0.0.0.0:18085", "192.168.1.5:18085", ":18085", "127.0.0.1", "127.0.0.1:99999", "127.0.0.1:abc"):
            r = subprocess.run([sys.executable, "-E", "-s", "-m", "ddoagent.mcp_http", "--listen", listen], cwd=str(ROOT), capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 2, listen)
            self.assertIn("Fix:", r.stderr)
        with self.assertRaises(ValueError):
            mcp_http.make_server("0.0.0.0", 0, FIXTURE_KB)

    def test_provider_variables_are_refused(self):
        r = subprocess.run([sys.executable, "-E", "-s", "-m", "ddoagent.mcp_http", "--listen", "127.0.0.1:0"], cwd=str(ROOT), capture_output=True, text=True, timeout=30,
                           env={**os.environ, "ANTHROPIC_API_KEY": "x"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("ANTHROPIC_API_KEY", r.stderr)

    def test_stdio_entry_still_refuses_listen(self):
        r = subprocess.run([sys.executable, "-m", "ddoagent.mcp_server", "--listen", "127.0.0.1:1"], cwd=str(ROOT), capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertIn("only speaks stdio", r.stderr)


if __name__ == "__main__":
    unittest.main()
