#!/usr/bin/env python3
"""Add (or show) the MCP ingress rule in a cloudflared config. Stdlib only.

    python3 infra/expert_ingress.py --config /etc/cloudflared/config.yml --hostname mcp.example.org            # prints the diff, changes nothing
    sudo python3 infra/expert_ingress.py --config /etc/cloudflared/config.yml --hostname mcp.example.org --apply   # backup, write, validate

It never restarts or reloads cloudflared: that stays one explicit command of the owner (cloudflared reads its ingress only at start, so the restart
drops the tunnel for a few seconds, the API with it; do it when nobody is checking a build). Exit 0 done or nothing to do, 1 refused, 2 bad usage.
Every refusal ends with a "Fix:" line. The rule goes before the final catch-all (`- service: http_status:404`); a hostname already present is left alone.
"""
import argparse
import difflib
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

FRAG = Path(__file__).resolve().parent / "cloudflared" / "expert-ingress.yml.frag"
HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")


def die(msg, fix, code=1):
    print(f"{msg}\nFix: {fix}", file=sys.stderr)
    sys.exit(code)


def render(config_text, hostname):
    """Return the new config text, or None when the hostname is already routed. Raises ValueError on a shape it does not understand."""
    if re.search(r"^\s*-\s*hostname:\s*%s\s*$" % re.escape(hostname), config_text, re.M):
        return None
    lines = config_text.splitlines(keepends=True)
    idx = [i for i, l in enumerate(lines) if re.match(r"^\s*-\s*service:\s*http_status:\d+\s*$", l)]
    if not idx or not any(re.match(r"^ingress:\s*$", l) for l in lines):
        raise ValueError("no `ingress:` list ending in a `- service: http_status:NNN` catch-all")
    frag = FRAG.read_text().replace("{{MCP_HOSTNAME}}", hostname)
    at = idx[-1]
    return "".join(lines[:at]) + frag + "".join(lines[at:])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--hostname", required=True)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    if not HOST_RE.match(a.hostname):
        die(f"bad hostname: {a.hostname}", "a lower-case DNS name such as mcp.example.org", 2)
    cfg = Path(a.config)
    if not cfg.is_file():
        die(f"no such file: {cfg}", "pass the path of the cloudflared config (default /etc/cloudflared/config.yml)", 2)
    old = cfg.read_text()
    try:
        new = render(old, a.hostname)
    except ValueError as e:
        die(f"unexpected config shape: {e}", "edit the file by hand with the fragment in infra/cloudflared/expert-ingress.yml.frag")
    if new is None:
        print(f"{a.hostname} is already routed in {cfg}: nothing to do")
        return
    sys.stdout.writelines(difflib.unified_diff(old.splitlines(True), new.splitlines(True), str(cfg), str(cfg) + " (new)"))
    if not a.apply:
        print("\ndry run: nothing written. Add --apply to write it (a backup is kept), then restart cloudflared yourself.")
        return
    bak = cfg.with_name(cfg.name + time.strftime(".bak-%Y%m%d%H%M%S"))
    shutil.copy2(cfg, bak)
    cfg.write_text(new)
    if shutil.which("cloudflared"):
        r = subprocess.run(["cloudflared", "tunnel", "--config", str(cfg), "ingress", "validate"], capture_output=True, text=True)
        if r.returncode != 0:
            shutil.copy2(bak, cfg)
            die("cloudflared rejects the new ingress, the old file is back:\n" + (r.stderr or r.stdout), "fix the hostname or edit by hand")
        print("cloudflared ingress validate: ok")
    else:
        print("note: cloudflared is not in PATH here, ingress not validated")
    print(f"written. Backup: {bak}\nNext (owner): sudo systemctl restart cloudflared   (tunnel drops a few seconds). Undo: cp {bak} {cfg} && sudo systemctl restart cloudflared")


if __name__ == "__main__":
    main()
