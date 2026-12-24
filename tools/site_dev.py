#!/usr/bin/env python3
"""The whole site on this machine: the pages of ``web/``, a real gateway and one real worker, behind one address. For development and for tests.

    python tools/site_dev.py [--port 4480]

Serves ``web/`` the way Cloudflare Pages does (clean addresses, ``_redirects``, ``_headers``, ``404.html`` with status 404), sends ``/v1/*`` and
``/healthz`` to a gateway bound to 127.0.0.1, and answers ``/config/site.json`` with this server as ``apiBase`` and the visitor check off. Nothing
here is used in production, nothing listens outside 127.0.0.1, and nothing is kept: the store, the spool and the answers file (``answers.db``, with a throwaway key) live in a temporary folder, so ``/improve`` works for real.
Stop it with Ctrl-C. Standard library only (the worker needs the project's data, see ``tools/player_setup.py``).
"""
from __future__ import annotations

import argparse
import http.client
import http.server
import json
import mimetypes
import os
import re
import secrets
import shutil
import signal
import socketserver
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
sys.path.insert(0, str(ROOT))
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("font/woff2", ".woff2")
DEV_TOKEN = "local-development-only-token-0001"      # the gateway refuses "no visitor check" in public mode: this server uses its staging mode
PRIVATE = ("scripts", "README.md", "DESIGN.md", "PRODUCT.md")
#: headers that name the caller or the host in front of the gateway: the gateway trusts them (CF-Connecting-IP is the visitor's address), so a page or a script
#: that reaches this server must not be able to choose them. Never forwarded.
NOT_FORWARDED = frozenset({"host", "connection", "cf-connecting-ip", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip",
                           "true-client-ip", "forwarded"})


def host_ok(host: str | None, port: int) -> bool:
    """Only ``127.0.0.1:<port>`` and ``localhost:<port>`` (any case): a name that merely resolves to this machine (DNS rebinding) is refused."""
    return (host or "").strip().lower() in (f"127.0.0.1:{port}", f"localhost:{port}")


def redirects(text: str) -> list[tuple[str, str, int]]:
    """Rows of a Cloudflare Pages ``_redirects`` file: ``(pattern, target, status)``."""
    rows = []
    for line in text.splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) >= 2:
            rows.append((parts[0], parts[1], int(parts[2]) if len(parts) > 2 else 302))
    return rows


def match(pattern: str, path: str) -> bool:
    """Cloudflare pattern (``*`` splat, ``:name`` segment) against a path."""
    rx = "".join(".*" if p == "*" else "[^/]+" if p.startswith(":") else re.escape(p) for p in re.split(r"(\*|:[A-Za-z]\w*)", pattern))
    return re.fullmatch(rx, path) is not None


def headers_for(text: str, path: str) -> list[tuple[str, str]]:
    """The headers a ``_headers`` file sets for ``path``; a later block wins."""
    out: dict[str, str] = {}
    active = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            active = match(line.strip(), path)
        elif active and ":" in line:
            k, v = line.strip().split(":", 1)
            out[k.strip()] = v.strip()
    return list(out.items())


def resolve(path: str, web: Path = WEB) -> tuple[Path, int]:
    """File and status for a path, as Cloudflare Pages resolves it: rewrites (200) of ``_redirects``, then clean addresses, then ``404.html``."""
    for pattern, target, status in redirects((web / "_redirects").read_text(encoding="utf-8")) if (web / "_redirects").is_file() else ():
        if status == 200 and match(pattern, path):
            path = target
            break
    rel = urllib.parse.unquote(path).lstrip("/") or "index.html"
    base = web.resolve()
    for cand in (rel, rel.rstrip("/") + ".html", rel.rstrip("/") + "/index.html"):
        f = (base / cand).resolve()
        if base in f.parents and f.is_file() and f.relative_to(base).parts[0] not in PRIVATE and not f.name.startswith("_"):
            return f, 200
    return base / "404.html", 404


def html_redirect(path: str, web: Path = WEB) -> str | None:
    """The clean address Cloudflare Pages sends the visitor to (308) when a path, or the target of a 200 rule, names an .html file. It does so before it
    serves anything: a rule "/kb /kb.html 200" loops for ever on the live site, so it must loop here too."""
    for pattern, target, status in redirects((web / "_redirects").read_text(encoding="utf-8")) if (web / "_redirects").is_file() else ():
        if status == 200 and match(pattern, path):
            path = target
            break
    return (re.sub(r"(^|/)index\.html$", r"\1", path) if path.endswith("/index.html") else path[:-5]) if path.endswith(".html") else None


def make_handler(gateway_port: int, port: int):
    """Request handler bound to one gateway."""
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _proxy(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else None
            conn = http.client.HTTPConnection("127.0.0.1", gateway_port, timeout=90)
            headers = {k: v for k, v in self.headers.items() if k.lower() not in NOT_FORWARDED}
            headers["X-Staging-Token"] = DEV_TOKEN        # the gateway is in staging mode: a page that does not send the token itself (/improve) still works
            conn.request(self.command, self.path, body=body, headers=headers)
            r = conn.getresponse()
            data = r.read()
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() not in ("connection", "content-length", "transfer-encoding"):
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _static(self):
            path = urllib.parse.urlsplit(self.path).path
            for pattern, target, status in redirects((WEB / "_redirects").read_text(encoding="utf-8")):
                if status in (301, 302) and match(pattern, path):
                    self.send_response(status)
                    self.send_header("Location", target)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            clean = html_redirect(path)
            if clean is not None:
                self.send_response(308)
                self.send_header("Location", clean)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path == "/config/site.json":
                site = json.loads((WEB / "config" / "site.json").read_text(encoding="utf-8"))
                site.update(apiBase=f"http://127.0.0.1:{port}", turnstileSiteKey="off", stagingToken=DEV_TOKEN)
                data, status, ctype = json.dumps(site).encode(), 200, "application/json"
            else:
                f, status = resolve(path)
                data, ctype = f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            self.send_response(status)
            for k, v in headers_for((WEB / "_headers").read_text(encoding="utf-8"), path):
                if k.lower() != "strict-transport-security":
                    self.send_header(k, v)
            self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") or ctype.endswith("json") else ""))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _any(self):
            if not host_ok(self.headers.get("Host"), port):
                self.send_error(421, "Misdirected Request: this server answers only on 127.0.0.1:%d or localhost:%d" % (port, port))
                return
            if self.path.startswith("/v1/") or self.path == "/healthz":
                self._proxy()
            elif self.command in ("GET", "HEAD"):
                self._static()
            else:
                self.send_error(405)

        do_GET = do_HEAD = do_POST = do_DELETE = do_OPTIONS = _any
    return Handler


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="site_dev.py", description="Run the site, its API and one worker on this machine.")
    ap.add_argument("--port", type=int, default=4480)
    a = ap.parse_args(argv)
    signal.signal(signal.SIGTERM, signal.default_int_handler)      # `kill` stops the worker too, like Ctrl-C: a worker left alone never ends
    from tests.api.helpers import Gateway, WorkerProc, release_tree
    root = release_tree()
    for rel in ("web/src/samples", "data/bench-builds", "data/item-sources.json"):        # what the workbench opens: in the real release, not in the test tree
        src, dst = ROOT / rel, root / rel
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        elif src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    questions = root / "web" / "config" / "questions.json"      # the answers route reads the public question file of its release tree
    questions.parent.mkdir(parents=True, exist_ok=True)
    questions.write_bytes((WEB / "config" / "questions.json").read_bytes())
    # answers.db is the gateway's own temporary file (a folder of the test helper, removed with the process folder); the key is thrown away with it
    prefix = "HEARTHGAUGE_LIMIT_"                          # the same variables as the real gateway: lets a maintainer see each refusal on the page
    limits = {"report_per_hour": 2000, "pass_per_hour": 2000, "share_per_hour": 500, "compare_per_hour": 2000}
    limits.update({k[len(prefix):].lower(): int(v) for k, v in os.environ.items() if k.startswith(prefix)})
    gw = Gateway(release_dir=root, turnstile="off", access_mode="staging", staging_token=DEV_TOKEN, answers_key=secrets.token_urlsafe(32),
                 origins=(f"http://127.0.0.1:{a.port}",), limits=limits)
    worker = WorkerProc(root, spool=gw.app.spool)
    try:
        if not worker.wait_ready():
            print("the worker did not start:\n" + worker.log_text()[-1500:] + "\nFix: run python tools/player_setup.py first.", file=sys.stderr)
            return 1
        srv = Server(("127.0.0.1", a.port), make_handler(gw.port, a.port))
        print(f"site on http://127.0.0.1:{a.port}/ (gateway on {gw.port}); Ctrl-C stops it", flush=True)
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        worker.close()
        gw.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
