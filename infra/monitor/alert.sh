#!/usr/bin/env bash
# The one alert command: send a short text message to the owner. Called by check_uptime.py with the message as the only argument.
#
#   HEARTHGAUGE_ALERT_WEBHOOK=<https url> bash infra/monitor/alert.sh "message"
#
# The channel is the owner's choice (decision O-4). This script supports an HTTPS webhook that accepts a JSON body with a "content" field
# (a Discord webhook does) or a "text" field (Slack-style); both fields are sent. For another channel, set HEARTHGAUGE_ALERT_CMD to your own
# command; it receives the same single argument. The webhook URL is a secret: keep it in ~/.config/hearthgauge/alert.env (mode 0600), never in
# this repository, and it is read only from the environment. It is handed to curl as a config on stdin, so it never appears in `ps`.
set -euo pipefail
msg="${1:-}"
[ -n "$msg" ] || { echo "error: no message" >&2; echo "Fix: pass the message as the first argument." >&2; exit 2; }
[ -r "$HOME/.config/hearthgauge/alert.env" ] && { set -a; . "$HOME/.config/hearthgauge/alert.env"; set +a; }
if [ -z "${HEARTHGAUGE_ALERT_WEBHOOK:-}" ]; then
  echo "error: no alert channel is configured" >&2
  echo "Fix: put HEARTHGAUGE_ALERT_WEBHOOK=<https url> in ~/.config/hearthgauge/alert.env (mode 0600), or set HEARTHGAUGE_ALERT_CMD." >&2
  exit 3
fi
case "$HEARTHGAUGE_ALERT_WEBHOOK" in https://*) ;; *) echo "error: the webhook must be an https URL" >&2; echo "Fix: use an https:// URL." >&2; exit 2 ;; esac
body="$(python3 -I -c 'import json,sys; m=sys.argv[1][:1800]; print(json.dumps({"content": m, "text": m}))' "$msg")"
case "$HEARTHGAUGE_ALERT_WEBHOOK" in *\"*|*\\*) echo "error: bad characters in the webhook URL" >&2; echo "Fix: use a plain https URL." >&2; exit 2 ;; esac
printf 'url = "%s"\n' "$HEARTHGAUGE_ALERT_WEBHOOK" | curl -fsS --max-time 20 -K - -H 'Content-Type: application/json' -d "$body" >/dev/null
