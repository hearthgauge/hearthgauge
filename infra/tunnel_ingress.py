#!/usr/bin/env python3
"""Add a hostname -> service rule to an existing cloudflared config, never replacing the file. Stdlib only.

    python3 infra/tunnel_ingress.py --config /etc/cloudflared/config.yml --hostname api.example.org --check     # exit 0 routed, 1 not routed, writes nothing
    python3 infra/tunnel_ingress.py --config /etc/cloudflared/config.yml --hostname api.example.org --dry-run   # prints the diff, writes nothing
    sudo python3 infra/tunnel_ingress.py --config /etc/cloudflared/config.yml --hostname api.example.org        # backup, write, validate

The rule (default service http://127.0.0.1:8080, the gateway) goes before the final catch-all (`- service: http_status:NNN`); the other hostnames
of the tunnel are not touched, and a hostname already routed to the same service is left alone (run it twice, nothing changes). It never restarts
cloudflared: that stays one explicit command of the owner (cloudflared reads its ingress only at start, so the restart drops every hostname of the
tunnel for a few seconds). It prints the validate and restart commands. Exit 0 done or nothing to do, 1 refused or not routed (--check), 2 bad usage.
Every refusal ends with a "Fix:" line. For the MCP hostname use infra/expert_ingress.py (its own service and Host header).
"""
import argparse
import difflib
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")
SERVICE_RE = re.compile(r"^http://127\.0\.0\.1:\d{2,5}$")
DEFAULT_SERVICE = "http://127.0.0.1:8080"


def die(msg, fix, code=1):
    print(f"{msg}\nFix: {fix}", file=sys.stderr)
    sys.exit(code)


def unquote(token):
    """A YAML scalar without its matching quotes: hand-edited configs often quote the hostname."""
    return token[1:-1] if len(token) > 1 and token[0] == token[-1] and token[0] in "\"'" else token


def routed_service(config_text, hostname):
    """The service of the rule for this hostname, or None when no rule names it."""
    lines = config_text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)-\s*hostname:\s*(\S+)\s*$", line)
        if m and unquote(m.group(2)) == hostname:
            for nxt in lines[i + 1:i + 6]:
                s = re.match(r"^\s*service:\s*(\S+)\s*$", nxt)
                if s:
                    return unquote(s.group(1))
                if re.match(r"^\s*-\s", nxt):
                    break
            return ""
    return None


def render(config_text, hostname, service=DEFAULT_SERVICE):
    """Return the new config text, or None when the hostname is already routed to this service. Raises ValueError on a shape it does not understand or a
    hostname routed elsewhere."""
    have = routed_service(config_text, hostname)
    if have == service:
        return None
    if have is not None:
        raise ValueError(f"{hostname} is already routed to {have or 'an unreadable service'}, not to {service}")
    lines = config_text.splitlines(keepends=True)
    idx = [i for i, l in enumerate(lines) if re.match(r"^\s*-\s*service:\s*http_status:\d+\s*$", l)]
    if not idx or not any(re.match(r"^ingress:\s*$", l) for l in lines):
        raise ValueError("no `ingress:` list ending in a `- service: http_status:NNN` catch-all")
    at = idx[-1]
    pad = re.match(r"^(\s*)", lines[at]).group(1)
    frag = (f"{pad}- hostname: {hostname}\n{pad}  service: {service}\n"
            f"{pad}  originRequest:\n{pad}    connectTimeout: 5s\n{pad}    noTLSVerify: false\n")
    if lines[at - 1] and not lines[at - 1].endswith("\n"):
        lines[at - 1] += "\n"
    return "".join(lines[:at]) + frag + "".join(lines[at:])


def next_steps(cfg, hostname, bak=None):
    out = [f"Validate: sudo cloudflared tunnel --config {cfg} ingress validate && sudo cloudflared tunnel --config {cfg} ingress rule https://{hostname}/healthz",
           "Restart (every hostname of the tunnel drops a few seconds; do it once): sudo systemctl restart cloudflared && systemctl is-active cloudflared"]
    if bak:
        out.append(f"Undo: sudo cp -a {bak} {cfg} && sudo systemctl restart cloudflared")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--hostname", required=True)
    ap.add_argument("--service", default=DEFAULT_SERVICE, help=f"default {DEFAULT_SERVICE} (loopback only)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="exit 0 when the hostname is routed to the service, 1 when not; writes nothing")
    mode.add_argument("--dry-run", action="store_true", help="print the diff, write nothing")
    a = ap.parse_args(argv)
    if not HOST_RE.match(a.hostname):
        die(f"bad hostname: {a.hostname}", "a lower-case DNS name such as api.example.org", 2)
    if not SERVICE_RE.match(a.service):
        die(f"bad service: {a.service}", "a loopback address such as http://127.0.0.1:8080", 2)
    cfg = Path(a.config)
    if not cfg.is_file():
        die(f"no such file: {cfg}", "pass the path of the cloudflared config (default /etc/cloudflared/config.yml)", 2)
    old = cfg.read_text()
    if a.check:
        have = routed_service(old, a.hostname)
        if have == a.service:
            print(f"{a.hostname} is routed to {a.service} in {cfg}")
            return 0
        print(f"{a.hostname} is {'routed to ' + (have or 'an unreadable service') if have is not None else 'not routed'} in {cfg}")
        print(f"Fix: python3 infra/tunnel_ingress.py --config {cfg} --hostname {a.hostname} --dry-run, then without --dry-run", file=sys.stderr)
        return 1
    try:
        new = render(old, a.hostname, a.service)
    except ValueError as e:
        die(f"cannot add the rule: {e}", "edit the file by hand, keeping the other hostnames and the final http_status catch-all")
    if new is None:
        print(f"{a.hostname} is already routed to {a.service} in {cfg}: nothing to do")
        print(next_steps(cfg, a.hostname))
        return 0
    sys.stdout.writelines(difflib.unified_diff(old.splitlines(True), new.splitlines(True), str(cfg), str(cfg) + " (new)"))
    if a.dry_run:
        print("\ndry run: nothing written.")
        print(next_steps(cfg, a.hostname))
        return 0
    bak = cfg.with_name(cfg.name + time.strftime(".bak-%Y%m%d%H%M%S"))
    shutil.copy2(cfg, bak)
    try:
        cfg.write_text(new)
    except OSError as e:
        die(f"cannot write {cfg}: {e}", "run it with sudo")
    if shutil.which("cloudflared"):
        r = subprocess.run(["cloudflared", "tunnel", "--config", str(cfg), "ingress", "validate"], capture_output=True, text=True)
        if r.returncode != 0:
            shutil.copy2(bak, cfg)
            die("cloudflared rejects the new ingress, the old file is back:\n" + (r.stderr or r.stdout), "fix the hostname or edit by hand")
        print("cloudflared ingress validate: ok")
    else:
        print("note: cloudflared is not in PATH here, ingress not validated")
    print(f"written. Backup: {bak}")
    print(next_steps(cfg, a.hostname, bak))
    return 0


if __name__ == "__main__":
    sys.exit(main())
