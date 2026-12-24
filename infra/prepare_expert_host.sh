#!/usr/bin/env bash
# Prepare the VM for the expert unit and nothing else: user ddoexpert, /srv/hearthgauge-expert/releases, the unit file (installed, NOT enabled).
# Why not `provision.sh --with-expert`: that script also re-renders the tunnel config and (re)enables cloudflared when TUNNEL_ID is set, and reinstalls the
# other units. This one touches neither the gateway, the workers nor cloudflared. Run on the host with sudo. Default is a dry run.
#   sudo bash infra/prepare_expert_host.sh            # prints what it would do
#   sudo bash infra/prepare_expert_host.sh --apply
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
apply=0; [ "${1:-}" = "--apply" ] && apply=1
run() { if [ "$apply" = 1 ]; then echo "+ $*"; "$@"; else echo "would run: $*"; fi; }
[ "$(id -u)" = 0 ] || { echo "not root"; echo "Fix: run with sudo"; exit 1; }
if ss -ltn 2>/dev/null | awk '{print $4}' | grep -q ':18085$'; then echo "port 18085 is already in use"; echo "Fix: find the owner with sudo ss -ltnp | grep 18085 and pick another port in the unit"; exit 1; fi
echo "port 18085 is free"
getent group ddoexpert >/dev/null || run groupadd --system ddoexpert
getent passwd ddoexpert >/dev/null || run useradd --system --no-create-home --shell /usr/sbin/nologin -g ddoexpert ddoexpert
run install -d -o root -g root -m 0755 /srv/hearthgauge-expert /srv/hearthgauge-expert/releases
run install -m 0644 "$here/systemd/hearthgauge-expert.service" /etc/systemd/system/hearthgauge-expert.service
run systemctl daemon-reload
echo "unit installed, not enabled. Next: deploy the artifact (infra/deploy.sh <target> <tar.gz> --profile expert), then sudo systemctl enable --now hearthgauge-expert"
