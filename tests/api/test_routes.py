"""Route inventory and the "no data endpoints" guarantee (03-api.md 5.10); gateway imports no engine and only the stdlib."""
import ast
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

from gateway import server
from tests.api.helpers import FakeWorker, Gateway, REPO

SPEC = REPO / "research" / "release" / "v1-plan" / "03-api.md"
GATEWAY = REPO / "gateway"
STDLIB = set(sys.stdlib_module_names)
ANSWERS_ROUTES = {"POST /v1/answers", "DELETE /v1/answers/<id>"}
BENCH_ROUTES = {"DELETE /v1/jobs/<job>", "POST /v1/bench"}      # the workbench, docs/bench.md; tests/api/test_bench_route.py covers it
LINK_ROUTES = {"POST /v1/links", "GET /v1/links/<link_id>", "DELETE /v1/links/<link_id>"}      # short links, tests/api/test_links_route.py


WORLDS_ROUTES = {"GET /v1/servers"}     # the state of the game worlds, tests/api/test_worlds.py


def spec_routes():
    text = SPEC.read_text(encoding="utf-8")
    start = text.index("### 5.1 Endpoints")
    end = text.index("`versions` object", start)
    routes = set()
    for line in text[start:end].splitlines():
        m = re.match(r"^\| `((?:GET|POST|DELETE|OPTIONS) [^`]+)` \|", line)
        if m:
            routes.add(m.group(1))
    return routes


@unittest.skipUnless(SPEC.exists(), "spec not in this checkout")
class RouteTable(unittest.TestCase):
    def test_route_table_equals_the_spec_table(self):
        spec = spec_routes()
        admin = {r for r in spec if r.startswith("GET http://")}          # the 8081 admin listener has its own table (API-17)
        preflight = {r for r in spec if r.startswith("OPTIONS")}
        self.assertEqual(admin, {"GET http://127.0.0.1:8081/metrics.json"})
        self.assertEqual(preflight, {"OPTIONS *"})
        # the player answers routes were added after the v1 spec (docs/api.md "Player answers"; tests/api/test_answers.py covers them)
        self.assertEqual(set(server.ROUTES) - ANSWERS_ROUTES - BENCH_ROUTES - LINK_ROUTES - WORLDS_ROUTES, spec - admin - preflight)
        self.assertEqual(set(server.ROUTES) & ANSWERS_ROUTES, ANSWERS_ROUTES)

    def test_admin_listener_is_not_in_the_public_table(self):
        self.assertFalse([r for r in server.ROUTES if "metrics" in r or "8081" in r])

    def test_every_route_has_a_handler_slot(self):
        gw = Gateway()
        self.addCleanup(gw.close)
        for template, (slot, kind) in server.ROUTES.items():
            self.assertIn(slot, gw.app.handlers, template)
            self.assertIn(kind, ("raw", "json", "answers", "none"))


class Behaviour(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = Gateway()
        cls.gw.worker = FakeWorker(cls.gw.app.spool)
        cls.gw.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.gw.close()

    def test_no_data_endpoints(self):
        for path in ("/v1/items", "/v1/data/items.json", "/data/cache/items.json", "/items.json", "/v1/questionnaire", "/v1/topgear",
                     "/v1/leveling", "/v1/search", "/v1/catalogue", "/", "/v1", "/v1/", "/robots.txt", "/../etc/passwd", "/v1/jobs", "/v1/results"):
            for method in ("GET", "POST", "DELETE"):
                status, _h, body = self.gw.json(method, path, body=(b"{}" if method == "POST" else None),
                                                headers={"Content-Type": "application/json"} if method == "POST" else {})
                self.assertEqual(status, 404, f"{method} {path}")
                self.assertEqual(body["error"]["code"], "not_found")

    def test_wrong_method_is_405_with_allow(self):
        status, h, body = self.gw.json("GET", "/v1/report")
        self.assertEqual((status, body["error"]["code"]), (405, "method_not_allowed"))
        self.assertEqual(h["Allow"], "POST, OPTIONS")
        status, h, _ = self.gw.json("POST", "/v1/meta", body=b"{}", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 405)
        self.assertIn("GET", h["Allow"])
        status, h, _ = self.gw.json("POST", "/v1/jobs/j_aaaaaaaaaaaaaaaaaaaaaaaaaa", body=b"{}", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 405)

    def test_unknown_http_method_is_405_json(self):
        status, _h, data = self.gw.request("PUT", "/v1/report", body=b"x")
        self.assertEqual(status, 405)
        self.assertEqual(json.loads(data)["error"]["code"], "method_not_allowed")

    def test_head_is_get_without_a_body(self):
        status, h, data = self.gw.request("GET", "/healthz")
        hstatus, hh, hdata = self.gw.request("HEAD", "/healthz")
        self.assertEqual((hstatus, hdata), (200, b""))               # before the fix: 405 with a JSON body
        self.assertEqual(hh["Content-Length"], str(len(data)))
        self.assertEqual(hh["Content-Type"], h["Content-Type"])
        status, hh, hdata = self.gw.request("HEAD", "/v1/report")    # a POST-only route: the 405 of GET, still no body
        self.assertEqual((status, hdata), (405, b""))
        self.assertGreater(int(hh["Content-Length"]), 0)

    def test_meta_and_healthz_exist(self):
        status, h, body = self.gw.json("GET", "/v1/meta")
        self.assertEqual(status, 200)
        self.assertEqual(body["release_id"], "rel-test")
        self.assertEqual(h["Cache-Control"], "public, max-age=60")
        status, _h, body = self.gw.json("GET", "/healthz")
        self.assertEqual((status, body["ok"]), (200, True))
        self.assertEqual(body["release_id"], "rel-test")

    def test_store_routes_reject_empty_requests_with_catalogued_errors(self):
        want = {("POST", "/v1/pass"): 400, ("POST", "/v1/share"): 400, ("POST", "/v1/compare"): 400,
                ("GET", "/v1/results/abcdefgh12"): 404, ("DELETE", "/v1/results/abcdefgh12"): 404}
        for (method, path), expected in want.items():
            status, _h, body = self.gw.json(method, path, body=(b"{}" if method == "POST" else None),
                                            headers={"Content-Type": "application/json"} if method == "POST" else {})
            self.assertEqual(status, expected, path)
            self.assertIn(body["error"]["code"], ("bad_request", "not_found"), path)

    def test_hit_is_204(self):
        status, _h, data = self.gw.request("POST", "/v1/hit", body=b"", headers={"Content-Type": "application/json"})
        self.assertEqual((status, data), (204, b""))


class StagingGate(unittest.TestCase):
    def test_every_route_is_404_without_the_token(self):
        gw = Gateway(access_mode="staging", staging_token="secret-token")
        self.addCleanup(gw.close)
        for method, path in (("GET", "/v1/meta"), ("GET", "/healthz"), ("GET", "/v1/jobs/j_aaaaaaaaaaaaaaaaaaaaaaaaaa"), ("POST", "/v1/report"),
                             ("POST", "/v1/pass"), ("DELETE", "/v1/results/abcdefgh12"), ("GET", "/nothing")):
            for hdr in ({}, {"X-Staging-Token": "wrong"}, {"X-Staging-Token": ""}):
                status, _h, body = gw.json(method, path, body=(b"x" if method == "POST" else None), headers=dict(hdr, **{"Content-Type": "application/octet-stream"}))
                self.assertEqual((status, body["error"]["code"]), (404, "not_found"), f"{method} {path} {hdr}")
        status, _h, body = gw.json("GET", "/v1/meta", headers={"X-Staging-Token": "secret-token"})
        self.assertEqual((status, body["release_id"]), (200, "rel-test"))

    def test_preflight_is_open_and_lists_the_staging_header_only_in_staging(self):
        gw = Gateway(access_mode="staging", staging_token="t")
        self.addCleanup(gw.close)
        status, h, _ = gw.request("OPTIONS", "/v1/report", headers={"Origin": "https://pages.example"})
        self.assertEqual(status, 204)
        self.assertIn("X-Staging-Token", h["Access-Control-Allow-Headers"])
        pub = Gateway(access_mode="public")
        self.addCleanup(pub.close)
        _s, h2, _ = pub.request("OPTIONS", "/v1/report", headers={"Origin": "https://pages.example"})
        self.assertNotIn("X-Staging-Token", h2["Access-Control-Allow-Headers"])


class NoEngine(unittest.TestCase):
    def test_gateway_sources_import_only_stdlib_and_the_service_error_modules(self):
        allowed_service = {"service.errors", "service.importer", "service"}
        for path in sorted(GATEWAY.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [("." * node.level) + (node.module or "")]
                    if node.level == 0 and node.module == "service":
                        names = ["service"] + [f"service.{a.name}" for a in node.names]
                for n in names:
                    if n.startswith("."):
                        continue                                      # a sibling gateway module
                    top = n.split(".")[0]
                    self.assertNotIn(top, ("ddoengine", "ddoagent", "ddodata", "worker"), f"{path.name} imports {n}")
                    if top == "service":
                        self.assertIn(n, allowed_service, f"{path.name} imports {n}")
                    elif top != "gateway":
                        self.assertIn(top, STDLIB, f"{path.name} imports non-stdlib {n}")

    def test_gateway_never_opens_the_release_data_tree(self):
        for path in sorted(GATEWAY.glob("*.py")):
            if path.name == "freshness_meta.py":
                continue            # the one exception: it reads data/DATA-VERSION.json (a few lines) for /v1/meta; see test_freshness
            src = path.read_text(encoding="utf-8")
            self.assertNotRegex(src, r"""open\([^)]*['"/]data[/'"]""", path.name)

    def test_sys_modules_has_no_engine_after_a_full_request_cycle(self):
        code = (
            "import sys, threading; sys.path.insert(0, %r)\n"
            "sys.dont_write_bytecode = True\n"
            "from tests.api.helpers import Gateway, FakeWorker, fixture_bytes\n"
            "gw = Gateway(); gw.worker = FakeWorker(gw.app.spool); gw.worker.start()\n"
            "s, h, b = gw.json('POST', '/v1/report', fixture_bytes(), {'Content-Type': 'application/octet-stream'})\n"
            "assert s == 200, (s, b)\n"
            "gw.json('POST', '/v1/report', b'', {'Content-Type': 'application/octet-stream'})\n"
            "gw.close()\n"
            "bad = sorted(m for m in sys.modules if m.split('.')[0] in ('ddoengine', 'ddoagent', 'ddodata'))\n"
            "print(bad)\n" % str(REPO))
        out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=str(REPO))
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        self.assertEqual(out.stdout.strip().splitlines()[-1], "[]")


if __name__ == "__main__":
    unittest.main()
