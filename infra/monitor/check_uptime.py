#!/usr/bin/env python3
"""One external uptime check with one alert command. Stdlib only. Run it from a machine that is NOT the server.

    python3 infra/monitor/check_uptime.py --url https://<api hostname>/healthz [--backup-dir ~/hearthgauge-backups] [--state FILE]

Checks, each run (a timer runs it every 10 minutes):
  1. GET <url>: HTTP 200 and a JSON body with ``"ok": true`` (the gateway runs a synthetic build through a worker), within --timeout seconds.
  2. With --backup-dir: the newest store-*.db there is younger than --max-backup-hours (default 30).
  3. With --metrics-url (the loopback admin listener, ``http://127.0.0.1:8081/metrics.json``; run it on the server, with its own --state):
     fewer than --max-degraded passes were given without Turnstile in the last 15 minutes (``requests_15m.pass_degraded``). The gateway lets a
     visitor in on a degraded pass when Cloudflare's siteverify cannot be reached; a few are normal, a run of them means Turnstile is down or
     the secret is wrong.

Alerting is deliberately small. A failing check increments a counter kept in the state file; the alert command is called ONCE, on the
run where the counter reaches --after (default 2 consecutive failures; if the alert command fails, it is retried on each later run until
it succeeds, tracked by an ``alerted`` flag), and ONCE more with a "recovered" message when the check passes
again. No digest, no reminders. The message never holds anything but the check name, the status code or reason, and the host name.

The alert command is $HEARTHGAUGE_ALERT_CMD (default: infra/monitor/alert.sh next to this file); it gets the message as its only argument.
Exit codes: 0 all checks pass, 1 a check fails (also when the alert command itself fails), 2 usage.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent


def check_health(url: str, timeout: float) -> str | None:
    """None when healthy, else a short reason."""
    req = urllib.request.Request(url, headers={"User-Agent": "uptime-check/1", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, body = resp.status, resp.read(65536)
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code}"
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return "unreachable: " + type(getattr(exc, "reason", exc)).__name__
    if status != 200:
        return f"HTTP {status}"
    try:
        data = json.loads(body)
    except ValueError:
        return "answer is not JSON"
    if not isinstance(data, dict) or data.get("ok") is not True:
        return "healthz says not ok" + (f" ({data.get('reason')})" if isinstance(data, dict) and data.get("reason") else "")
    return None


def check_degraded(url: str, timeout: float, max_degraded: int) -> str | None:
    """None when fewer than ``max_degraded`` degraded passes were given in the last 15 minutes, else a short reason."""
    req = urllib.request.Request(url, headers={"User-Agent": "uptime-check/1", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(262144))
        n = data["requests_15m"]["pass_degraded"]
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return "metrics unreachable: " + type(getattr(exc, "reason", exc)).__name__
    except (ValueError, KeyError, TypeError):
        return "metrics answer has no requests_15m.pass_degraded"
    if not isinstance(n, int) or isinstance(n, bool):
        return "metrics answer has no requests_15m.pass_degraded"
    return None if n < max_degraded else f"{n} passes without Turnstile in 15 minutes (siteverify unreachable?)"


def check_backup(directory: Path, max_hours: float, now: float) -> str | None:
    files = sorted(directory.glob("store-*.db"))
    if not files:
        return f"no backup file in {directory}"
    age_h = (now - max(f.stat().st_mtime for f in files)) / 3600
    return None if age_h <= max_hours else f"newest backup is {age_h:.0f} h old"


def load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def send_alert(cmd: str, message: str) -> bool:
    try:
        return subprocess.run([cmd, message], timeout=60, stdout=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def run(args, now: float | None = None) -> int:
    now = time.time() if now is None else now
    host = urlsplit(args.url).hostname or "host"
    results = {"health": check_health(args.url, args.timeout)}
    if args.backup_dir:
        results["backup"] = check_backup(Path(args.backup_dir).expanduser(), args.max_backup_hours, now)
    if getattr(args, "metrics_url", None):
        results["turnstile"] = check_degraded(args.metrics_url, args.timeout, args.max_degraded)
    state_path = Path(args.state).expanduser()
    state = load_state(state_path)
    cmd = os.environ.get("HEARTHGAUGE_ALERT_CMD") or str(HERE / "alert.sh")
    alert_failed = False
    for name, problem in results.items():
        entry = state.get(name) if isinstance(state.get(name), dict) else {}
        fails = int(entry.get("fails", 0))
        alerted = bool(entry.get("alerted", False))
        if problem is not None:
            fails += 1
            print(f"FAIL {name}: {problem} ({fails} in a row)")
            if fails >= args.after and not alerted:
                if send_alert(cmd, f"ALERT {host}: {name} check failing: {problem}"):
                    alerted = True
                else:
                    alert_failed = True
        else:
            print(f"PASS {name}")
            if alerted and not send_alert(cmd, f"RECOVERED {host}: {name} check passes again"):
                alert_failed = True
            fails = 0
            alerted = False
        state[name] = {"fails": fails, "alerted": alerted}
    save_state(state_path, state)
    if alert_failed:
        print("error: the alert command failed\nFix: run infra/monitor/alert.sh 'test' by hand and check HEARTHGAUGE_ALERT_WEBHOOK", file=sys.stderr)
    return 1 if alert_failed or any(v is not None for v in results.values()) else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=True, help="the public health URL, for example https://<api hostname>/healthz")
    ap.add_argument("--timeout", type=float, default=10.0, help="seconds before the health call counts as failed (default 10)")
    ap.add_argument("--after", type=int, default=2, help="consecutive failures before the alert (default 2)")
    ap.add_argument("--state", default="~/.local/state/hearthgauge/uptime.json")
    ap.add_argument("--backup-dir", help="also check the age of the newest store-*.db in this directory")
    ap.add_argument("--max-backup-hours", type=float, default=30.0)
    ap.add_argument("--metrics-url", help="also read the admin metrics (http://127.0.0.1:8081/metrics.json) and alert on degraded passes")
    ap.add_argument("--max-degraded", type=int, default=5, help="degraded passes in 15 minutes that raise the alert (default 5)")
    args = ap.parse_args(argv)
    if args.after < 1 or not args.url.startswith(("http://", "https://")):
        ap.error("--after must be 1 or more and --url must start with http:// or https://")
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
