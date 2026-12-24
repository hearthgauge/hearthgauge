#!/usr/bin/env bash
# Switch the gateway of this host from staging to public. Run on the server:
#   sudo bash infra/go_public.sh --allowed-origin https://hearthgauge.app [--turnstile on] [--dry-run]
#   sudo bash infra/go_public.sh --undo [--dry-run]
#
# Checks first (nothing is changed when one fails): the current release answers /healthz, secrets turnstile_secret and answers_key exist and are not
# empty, the installed hearthgauge-api unit loads both. Then: backs up gateway.env to gateway.env.pre-public, sets HEARTHGAUGE_ACCESS_MODE=public,
# HEARTHGAUGE_ALLOWED_ORIGIN=<origin> and HEARTHGAUGE_TURNSTILE=on, restarts hearthgauge-api (a restart, never a reload: SIGHUP does not re-read
# gateway.env) and verifies on 127.0.0.1:8080 that /healthz answers without a token and that a foreign Origin gets no CORS header (the allowed one does).
# When a check fails the old file is put back and the API restarted. --undo puts the backup back and restarts. --dry-run runs the checks and prints
# the plan, changes nothing. A secret is never printed. Exit 0 done, 1 refused or failed, 2 bad usage; every failure ends with a "Fix:" line.
# It does not touch DNS, the tunnel, Pages or Cloudflare Access: see infra/RUNBOOK.md, "Go public". Undoing the mode also means rolling back Pages.
#
# Test hooks (env): HEARTHGAUGE_GATEWAY_ENV, HEARTHGAUGE_SECRETS_DIR, HEARTHGAUGE_UNIT_DIR, HEARTHGAUGE_SYSTEMCTL, HEARTHGAUGE_CURL, HEARTHGAUGE_HEALTH_URL
# (default http://127.0.0.1:8080), HEARTHGAUGE_HEALTH_TRIES (30), HEARTHGAUGE_HEALTH_SLEEP (2), HEARTHGAUGE_ALLOW_NONROOT=1.
set -euo pipefail

ENVF="${HEARTHGAUGE_GATEWAY_ENV:-/etc/hearthgauge/gateway.env}"
SECRETS="${HEARTHGAUGE_SECRETS_DIR:-/etc/hearthgauge/secrets}"
UNIT_DIR="${HEARTHGAUGE_UNIT_DIR:-/etc/systemd/system}"
SYSTEMCTL="${HEARTHGAUGE_SYSTEMCTL:-systemctl}"
CURL="${HEARTHGAUGE_CURL:-curl}"
URL="${HEARTHGAUGE_HEALTH_URL:-http://127.0.0.1:8080}"
TRIES="${HEARTHGAUGE_HEALTH_TRIES:-30}"
SLEEP="${HEARTHGAUGE_HEALTH_SLEEP:-2}"
BAK="$ENVF.pre-public"
origin="" turnstile=on undo=0 dry=0
TMPD=""

die() { echo "error: $1" >&2; echo "Fix: $2" >&2; exit "${3:-1}"; }
say() { echo "go_public: $*"; }
plan() { if [ "$dry" = 1 ]; then echo "+ $*"; fi; }
cleanup() { [ -z "$TMPD" ] || rm -rf "$TMPD"; }
trap cleanup EXIT

while [ $# -gt 0 ]; do
  case "$1" in
    --allowed-origin) [ $# -ge 2 ] || die "--allowed-origin needs a value" "pass the exact origin of the site, e.g. https://hearthgauge.app" 2; origin="$2"; shift 2 ;;
    --turnstile) [ $# -ge 2 ] || die "--turnstile needs a value" "pass on" 2; turnstile="$2"; shift 2 ;;
    --undo) undo=1; shift ;;
    --dry-run) dry=1; shift ;;
    -h|--help) sed -n 2,16p "$0"; exit 0 ;;
    *) die "unknown argument: $1" "see --help" 2 ;;
  esac
done
[ "$turnstile" = on ] || die "--turnstile $turnstile is refused" "public mode needs Turnstile on (the gateway refuses off in public mode); use --turnstile on or leave it out" 2
if [ "$undo" = 0 ]; then
  [ -n "$origin" ] || die "--allowed-origin is required" "pass the exact origin of the site, e.g. --allowed-origin https://hearthgauge.app" 2
  printf '%s' "$origin" | grep -Eq '^https://[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]{1,5})?$' \
    || die "bad origin: $origin" "scheme://host only, https, lower case, no path, no slash at the end, no wildcard, one origin" 2
fi
if [ "$dry" = 0 ] && [ "$(id -u)" != 0 ] && [ "${HEARTHGAUGE_ALLOW_NONROOT:-}" != 1 ]; then die "needs root" "sudo bash infra/go_public.sh ..." ; fi
[ -f "$ENVF" ] || die "$ENVF not found" "run this on the server, after infra/provision.sh"

env_get() { sed -n "s/^$1=[\"']\{0,1\}\([^\"']*\)[\"']\{0,1\}[[:space:]]*\$/\1/p" "$ENVF" | tail -1; }
is_public() { [ "$(env_get HEARTHGAUGE_ACCESS_MODE)" = public ]; }
env_set() {            # <name> <value>: replace the line, or append it when absent (values are validated above: no |, no newline)
  if grep -q "^$1=" "$ENVF"; then sed -i "s|^$1=.*|$1=$2|" "$ENVF"; else printf '%s=%s\n' "$1" "$2" >> "$ENVF"; fi
}

# Calls to the gateway on loopback. In staging the staging token is sent from a 0600 header file (never in argv, never printed).
gw_curl() {            # curl options... url
  local url="${*: -1}" auth=()
  set -- "${@:1:$#-1}"
  if ! is_public && [ -r "$SECRETS/staging_token" ]; then
    [ -n "$TMPD" ] || TMPD="$(umask 077 && mktemp -d)"
    ( umask 077; printf 'X-Staging-Token: %s\n' "$(tr -d '\r\n' < "$SECRETS/staging_token")" > "$TMPD/hdr" )
    auth=(-H "@$TMPD/hdr")
  fi
  "$CURL" "$@" ${auth[@]+"${auth[@]}"} "$url"
}
health_json_ok() { printf '%s' "$1" | python3 -I -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("ok") is True and d.get("release_id") else 1)'; }
wait_health() {        # /healthz ok within TRIES * SLEEP seconds (with the token while the file says staging)
  local i out
  for ((i = 1; i <= TRIES; i++)); do
    if out="$(gw_curl -fsS --max-time 15 "$URL/healthz" 2>/dev/null)" && health_json_ok "$out" 2>/dev/null; then return 0; fi
    sleep "$SLEEP"
  done
  return 1
}
restart_api() { $SYSTEMCTL restart hearthgauge-api; }
put_back() {           # restore the backup and restart; says what happened
  cp -a "$BAK" "$ENVF" && restart_api
  if wait_health; then say "the old gateway.env is back and the API is healthy"; else
    echo "error: the old gateway.env is back but the API is not healthy" >&2
    echo "Fix: journalctl -u hearthgauge-api -n 50; sudo bash infra/deploy.sh local --status" >&2
  fi
}

# ---- undo
if [ "$undo" = 1 ]; then
  [ -f "$BAK" ] || die "no backup: $BAK" "nothing to undo from here; set HEARTHGAUGE_ACCESS_MODE=staging by hand in $ENVF and restart hearthgauge-api"
  if [ "$dry" = 1 ]; then plan "cp -a $BAK $ENVF"; plan "systemctl restart hearthgauge-api"; plan "wait for /healthz"; exit 0; fi
  put_back
  echo "Next: the front is still public. Roll back the Pages deployment or put the Access password back (RUNBOOK, Go public, undo). The staging token needs a rotation."
  exit 0
fi

# ---- checks (read-only)
say "checks"
[ "$($SYSTEMCTL is-active hearthgauge-api 2>/dev/null || true)" = active ] || die "hearthgauge-api is not active" "sudo systemctl status hearthgauge-api; deploy a healthy release first (infra/deploy.sh <host> --status)"
wait_health || die "the current release does not answer /healthz on $URL" "bash infra/deploy.sh local --status; journalctl -u hearthgauge-api -n 50"
for s in turnstile_secret answers_key; do
  [ -s "$SECRETS/$s" ] || die "secret $s is missing or empty" "sudo install -m 0600 -o root -g root /dev/stdin $SECRETS/$s   (paste the value, then Ctrl+D); answers_key is made by infra/provision.sh"
  if [ ! -f "$UNIT_DIR/hearthgauge-api.service" ] || ! grep -q "^LoadCredential=$s:" "$UNIT_DIR/hearthgauge-api.service"; then
    die "the installed hearthgauge-api unit does not load $s" "sudo bash infra/provision.sh --role prod (no TUNNEL_ID), then deploy again"
  fi
done
echo "  ok: API healthy, turnstile_secret and answers_key present and loaded by the unit"

# ---- plan
say "plan: access mode public, allowed origin $origin, turnstile $turnstile; backup $BAK"
if [ "$dry" = 1 ]; then
  plan "cp -a $ENVF $BAK (kept as is when it already holds a public file)"
  plan "set HEARTHGAUGE_ACCESS_MODE=public, HEARTHGAUGE_ALLOWED_ORIGIN=$origin, HEARTHGAUGE_TURNSTILE=$turnstile in $ENVF"
  plan "systemctl restart hearthgauge-api"
  plan "check $URL/healthz answers without a token; Origin $origin gets Access-Control-Allow-Origin; a foreign Origin gets none"
  plan "on a failed check: cp -a $BAK $ENVF and restart"
  echo "dry run: nothing was changed."
  exit 0
fi

# ---- apply
if [ ! -f "$BAK" ] || ! is_public; then cp -a "$ENVF" "$BAK"; say "backup written: $BAK"
else say "backup kept: $BAK (this file is already public)"; fi
env_set HEARTHGAUGE_ACCESS_MODE public
env_set HEARTHGAUGE_ALLOWED_ORIGIN "$origin"
env_set HEARTHGAUGE_TURNSTILE "$turnstile"
restart_api

fail() { echo "error: $1" >&2; put_back; echo "Fix: $2" >&2; exit 1; }
wait_health || fail "the API is not healthy after the restart in public mode" "journalctl -u hearthgauge-api -n 50 (ConfigError or 243/CREDENTIALS); the old gateway.env was put back"
code="$("$CURL" -s -o /dev/null -w '%{http_code}' --max-time 15 "$URL/healthz" || true)"
[ "$code" = 200 ] || fail "/healthz answered $code without a token" "the gateway is not in public mode; check $ENVF; the old gateway.env was put back"
hdr_of() {             # <origin>: the Access-Control-Allow-Origin value of a call with that Origin (empty when absent)
  "$CURL" -s -D - -o /dev/null --max-time 15 -H "Origin: $1" "$URL/healthz" | tr -d '\r' | sed -n 's/^[Aa]ccess-[Cc]ontrol-[Aa]llow-[Oo]rigin:[[:space:]]*//p' | head -1
}
[ -z "$(hdr_of https://foreign.invalid)" ] || fail "a foreign Origin got a CORS header" "HEARTHGAUGE_ALLOWED_ORIGIN must be one exact origin; the old gateway.env was put back"
[ "$(hdr_of "$origin")" = "$origin" ] || fail "the allowed origin $origin got no CORS header" "check HEARTHGAUGE_ALLOWED_ORIGIN in $ENVF; the old gateway.env was put back"
say "public: /healthz answers without a token, $origin is allowed, a foreign origin is not"
echo "Next: sudo bash infra/check-node.sh --public; then the Pages deployment and the domain (RUNBOOK, Go public). Undo: sudo bash infra/go_public.sh --undo"
