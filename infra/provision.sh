#!/usr/bin/env bash
# Idempotent host setup, run as root after first boot (cloud-init does the base hardening; this does the application layer).
#   sudo bash infra/provision.sh --role prod|staging [--access-mode staging|public] [--with-expert] [--dry-run]
# --role prod     Debian 12 with Python 3.11 only; also Ubuntu 24.04 with Python 3.12 when PROVIDER=oracle (env or infra/targets.env).
# --role staging  also accepts Ubuntu 24.04 with Python 3.12 (prints PY312-STAGING) and never touches ufw or sshd.
# --with-expert   also prepares the read-only MCP host: user ddoexpert, /srv/hearthgauge-expert, and the unit file hearthgauge-expert.service installed
#                 but NOT enabled (the owner enables it after the first expert deploy, infra/RUNBOOK.md). Without the flag the unit is not installed.
# --dry-run       prints every action, changes nothing, needs no root (used by the offline tests).
# Secrets: generated here (pass_key, staging_token) or supplied by the owner (turnstile_secret, tunnel credentials); never printed.
# Test hooks (env): HEARTHGAUGE_OS_RELEASE (path of an os-release file), HEARTHGAUGE_PYTHON_VERSION (e.g. 3.11.2).
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
role=""; access_mode="staging"; dry=0; with_expert=0
fix() { echo "error: $1" >&2; echo "Fix: $2" >&2; exit 1; }
while [ $# -gt 0 ]; do
  case "$1" in
    --role) role="${2:-}"; shift 2 ;;
    --access-mode) access_mode="${2:-}"; shift 2 ;;
    --with-expert) with_expert=1; shift ;;
    --dry-run) dry=1; shift ;;
    -h|--help) sed -n 2,14p "$0"; exit 0 ;;
    *) fix "unknown argument $1" "use --role prod|staging [--access-mode staging|public] [--with-expert] [--dry-run]" ;;
  esac
done
case "$role" in prod|staging) ;; *) fix "--role is required" "pass --role prod or --role staging" ;; esac
case "$access_mode" in staging|public) ;; *) fix "bad --access-mode $access_mode" "use staging or public" ;; esac

run() { if [ "$dry" = 1 ]; then echo "+ $*"; else "$@"; fi; }
note() { echo "provision: $*"; }

# 1. OS and Python
provider="${PROVIDER:-}"
if [ -z "$provider" ] && [ -r "$here/targets.env" ]; then provider="$(sed -n 's/^PROVIDER=//p' "$here/targets.env" | head -1)"; fi
if [ -z "$provider" ] && [ -r /etc/hearthgauge/provider ]; then provider="$(cat /etc/hearthgauge/provider)"; fi
case "$provider" in ""|oracle) ;; *) fix "unknown PROVIDER $provider" "use PROVIDER=oracle or leave it unset (infra/targets.env.example)" ;; esac
osrel="${HEARTHGAUGE_OS_RELEASE:-/etc/os-release}"
[ -r "$osrel" ] || fix "cannot read $osrel" "run on a Debian 12 or Ubuntu 24.04 host"
# shellcheck disable=SC1090
os_id="$(. "$osrel"; echo "${ID:-}")"
# shellcheck disable=SC1090
os_ver="$(. "$osrel"; echo "${VERSION_ID:-}")"
if [ -n "${HEARTHGAUGE_PYTHON_VERSION:-}" ]; then pyver="$HEARTHGAUGE_PYTHON_VERSION"
else pyver="$(python3 -c 'import platform; print(platform.python_version())' 2>/dev/null || echo none)"; fi
pybin=/usr/bin/python3.11
if [ "$os_id" = debian ] && [ "$os_ver" = 12 ] && [[ "$pyver" == 3.11.* ]]; then
  :
elif [ "$role" = staging ] && [ "$os_id" = ubuntu ] && [ "$os_ver" = 24.04 ] && [[ "$pyver" == 3.12.* ]]; then
  pybin=/usr/bin/python3
  echo "PY312-STAGING: staging runs Python 3.12 on Ubuntu 24.04; production is Debian 12 with Python 3.11, so a 3.12-only behaviour change would not show here."
elif [ "$role" = prod ] && [ "$provider" = oracle ] && [ "$os_id" = ubuntu ] && [ "$os_ver" = 24.04 ] && [[ "$pyver" == 3.12.* ]]; then
  pybin=/usr/bin/python3
  echo "PY312-PROD: production runs Python 3.12 on Ubuntu 24.04 (PROVIDER=oracle); the 3.11 target of the default path does not apply here, so run the tests under 3.12 before every release."
else
  fix "unsupported host: $os_id $os_ver with Python $pyver (role $role)" \
      "use Debian 12 with Python 3.11 for prod (prod accepts Ubuntu 24.04 with Python 3.12 only with PROVIDER=oracle; staging also accepts Ubuntu 24.04 with Python 3.12)"
fi
if [ "$dry" = 0 ] && [ "$(id -u)" != 0 ]; then fix "must run as root" "sudo bash infra/provision.sh --role $role"; fi
# Persist the provider as soon as it is validated, so a later re-run without PROVIDER (README step 6) still knows it.
if [ "$dry" = 0 ] && [ -n "$provider" ]; then mkdir -p /etc/hearthgauge && echo "$provider" > /etc/hearthgauge/provider; fi
# shellcheck disable=SC1091
. "$here/versions.env"

# Oracle Cloud images ship their own host firewall (/etc/iptables/rules.v4: accept established, loopback and tcp 22, then REJECT, plus an
# OUTPUT InstanceServices chain for the 169.254.x Oracle services), loaded at boot by iptables-persistent + netfilter-persistent.
# Inbound needs nothing else (the tunnel is outbound-only), so the rules are kept as shipped and never rewritten, OUTPUT and the
# InstanceServices chain are never flushed by this script. The ufw package Conflicts with iptables-persistent: installing it removes the
# boot-time loader and leaves INPUT at ACCEPT after the next reboot, so on Oracle ufw is purged and the persistent packages are ensured.
# rpcbind (enabled on the image, listens on 0.0.0.0:111) is disabled and masked. ip6tables is not managed here (see providers/oracle.md).
pkg_installed() { dpkg-query -W -f='${db:Status-Status}' "$1" 2>/dev/null | grep -qx installed; }
if [ "$provider" = oracle ]; then
  rules=/etc/iptables/rules.v4
  if pkg_installed ufw; then
    echo "WARN  ufw is installed on this Oracle host: it conflicts with iptables-persistent (the image firewall loader), so it is purged." >&2
    run env DEBIAN_FRONTEND=noninteractive apt-get purge -y ufw
  fi
  if [ "$dry" = 1 ] || ! pkg_installed iptables-persistent || ! pkg_installed netfilter-persistent; then
    run env DEBIAN_FRONTEND=noninteractive apt-get install -y -o Dpkg::Options::=--force-confold iptables-persistent netfilter-persistent
  fi
  run systemctl enable netfilter-persistent
  if [ "$dry" = 1 ]; then
    echo "+ netfilter-persistent reload, only if INPUT has no final REJECT or DROP, then restart fail2ban if active (rules from $rules; OUTPUT and InstanceServices untouched)"
    echo "+ check $rules keeps tcp 22 open (PROVIDER=oracle)"
  else
    if ! iptables -S INPUT 2>/dev/null | tail -1 | grep -Eq -- '-j (REJECT|DROP)|^-P INPUT (DROP|REJECT)'; then
      note "PROVIDER=oracle: INPUT is not closed, loading $rules with netfilter-persistent"
      netfilter-persistent reload
      # the reload replaces the live tables: fail2ban's chain and INPUT jump are lost until it restarts
      if systemctl is-active --quiet fail2ban; then systemctl restart fail2ban; fi
    fi
    if [ -r "$rules" ] && ! grep -Eq -- '--dport 22 .*-j ACCEPT' "$rules"; then
      echo "WARN  $rules has no ACCEPT rule for tcp 22: do not reboot before fixing it or SSH is lost." >&2
      echo "Fix: sudo iptables -I INPUT 1 -p tcp --dport 22 -j ACCEPT && sudo netfilter-persistent save" >&2
    else note "PROVIDER=oracle: host firewall is the image's ($rules, tcp 22 in, outbound only for the tunnel), loaded at boot by netfilter-persistent"; fi
  fi
  if [ "$dry" = 1 ]; then echo "+ disable --now and mask rpcbind.socket rpcbind.service when present (listens on port 111)"
  else
    for u in rpcbind.socket rpcbind.service; do
      if systemctl list-unit-files "$u" 2>/dev/null | grep -q "^$u"; then systemctl disable --now "$u" || true; systemctl mask "$u"; fi
    done
  fi
fi

# 2. users and groups (system, no login)
for g in ddospool ddoapi ddoworker cloudflared; do getent group "$g" >/dev/null 2>&1 || run groupadd --system "$g"; done
getent passwd ddoapi >/dev/null 2>&1 || run useradd --system --no-create-home --shell /usr/sbin/nologin -g ddoapi -G ddospool ddoapi
getent passwd ddoworker >/dev/null 2>&1 || run useradd --system --no-create-home --shell /usr/sbin/nologin -g ddoworker -G ddospool ddoworker
getent passwd cloudflared >/dev/null 2>&1 || run useradd --system --no-create-home --shell /usr/sbin/nologin -g cloudflared cloudflared
run usermod -aG ddospool ddoapi
run usermod -aG ddospool ddoworker

# 3. directories (/run/hearthgauge and /run/hearthgauge/spool come from the tmpfiles.d drop-in below: ddoapi:ddospool 2770, present from boot)
run install -m 0644 "$here/tmpfiles/hearthgauge.conf" /etc/tmpfiles.d/hearthgauge.conf
run systemd-tmpfiles --create /etc/tmpfiles.d/hearthgauge.conf
run install -d -o root -g root -m 0755 /srv/hearthgauge /srv/hearthgauge/releases
run install -d -o ddoapi -g ddoapi -m 0750 /var/lib/hearthgauge /var/lib/hearthgauge/backup
run install -d -o root -g ddoapi -m 0750 /etc/hearthgauge /etc/hearthgauge/flags
run install -d -o root -g root -m 0700 /etc/hearthgauge/secrets
run install -d -o root -g cloudflared -m 0750 /etc/cloudflared
run install -d -m 0755 /etc/systemd/journald.conf.d
run install -m 0644 "$here/journald-hearthgauge.conf" /etc/systemd/journald.conf.d/hearthgauge.conf
run systemctl restart systemd-journald

# 4. python selection, gateway config, secrets
if [ "$dry" = 1 ]; then echo "+ write /etc/hearthgauge/python.env (PYTHON_BIN=$pybin)"; else
  umask 022; printf '# written by provision.sh; non-secret\nPYTHON_BIN=%s\n' "$pybin" > /etc/hearthgauge/python.env; fi
if [ ! -e /etc/hearthgauge/gateway.env ]; then
  turnstile=on; [ "$role" = staging ] && turnstile=off
  origin="${HEARTHGAUGE_ALLOWED_ORIGIN:-}"
  if [ "$dry" = 1 ]; then echo "+ render gateway.env.tmpl to /etc/hearthgauge/gateway.env (access $access_mode, turnstile $turnstile)"; else
    sed -e "s|{{ACCESS_MODE}}|$access_mode|" -e "s|{{ALLOWED_ORIGIN}}|$origin|" -e "s|{{TURNSTILE}}|$turnstile|" \
      "$here/gateway.env.tmpl" > /etc/hearthgauge/gateway.env
    chown root:ddoapi /etc/hearthgauge/gateway.env; chmod 0640 /etc/hearthgauge/gateway.env
  fi
else note "/etc/hearthgauge/gateway.env exists, left unchanged"; fi
gen_secret() {   # name: 32 random bytes, base64, mode 0600 root:root, only when absent; the value is never printed
  local f="/etc/hearthgauge/secrets/$1"
  if [ -e "$f" ]; then note "secret $1 exists, left unchanged"; return; fi
  if [ "$dry" = 1 ]; then echo "+ generate secret $1 (32 random bytes, 0600)"; else
    ( umask 077; head -c 32 /dev/urandom | base64 -w0 > "$f" ); chown root:root "$f"; fi
}
gen_secret pass_key
gen_secret staging_token
# answers_key: HMAC key of the visitor tag of player answers; without it the answers route stays closed
gen_secret answers_key
# turnstile_secret: LoadCredential= fails the API unit (243/CREDENTIALS) when the file is missing, so an EMPTY 0600 root:root placeholder is created.
# The gateway treats an empty file as "no secret" (gateway/config.py); it must be filled before HEARTHGAUGE_TURNSTILE=on or access mode public.
if [ ! -e /etc/hearthgauge/secrets/turnstile_secret ]; then
  if [ "$dry" = 1 ]; then echo "+ write empty placeholder turnstile_secret (0600 root:root)"; else
    ( umask 077; : > /etc/hearthgauge/secrets/turnstile_secret ); chown root:root /etc/hearthgauge/secrets/turnstile_secret; fi
  echo "WARN  turnstile_secret is an empty placeholder: it must be filled before HEARTHGAUGE_TURNSTILE=on or access mode public." >&2
  echo "Fix: sudo install -m 0600 -o root -g root /dev/stdin /etc/hearthgauge/secrets/turnstile_secret   (paste the secret, then Ctrl+D)" >&2
fi

# 5. units
for u in "$here"/systemd/*.service "$here"/systemd/*.timer; do
  [ "$(basename "$u")" = hearthgauge-expert.service ] && continue      # only with --with-expert, below; compute.slice is never installed here (infra/operator/compute-slice.md)
  run install -m 0644 "$u" "/etc/systemd/system/$(basename "$u")"
done
if [ "$with_expert" = 1 ]; then
  getent group ddoexpert >/dev/null 2>&1 || run groupadd --system ddoexpert
  getent passwd ddoexpert >/dev/null 2>&1 || run useradd --system --no-create-home --shell /usr/sbin/nologin -g ddoexpert ddoexpert
  run install -d -o root -g root -m 0755 /srv/hearthgauge-expert /srv/hearthgauge-expert/releases
  run install -m 0644 "$here/systemd/hearthgauge-expert.service" /etc/systemd/system/hearthgauge-expert.service
  note "expert unit installed, not enabled: deploy an expert artifact first (infra/deploy.sh <target> <artifact> --profile expert), then systemctl enable --now hearthgauge-expert"
fi
run systemctl daemon-reload
run systemctl enable --now hearthgauge-purge.timer hearthgauge-backup.timer
# cloudflared: Cloudflare's signed apt repository, version pinned in versions.env (never curl | sh)
if ! command -v cloudflared >/dev/null 2>&1; then
  run install -d -m 0755 /usr/share/keyrings
  run curl -fsSL "$CLOUDFLARE_APT_KEY_URL" -o /usr/share/keyrings/cloudflare-main.gpg
  if [ "$dry" = 1 ]; then echo "+ add apt source $CLOUDFLARE_APT_REPO"; else
    echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] $CLOUDFLARE_APT_REPO any main" > /etc/apt/sources.list.d/cloudflared.list; fi
  run apt-get update
  if [ -n "$CLOUDFLARED_VERSION" ]; then run apt-get install -y "cloudflared=$CLOUDFLARED_VERSION"
  else note "CLOUDFLARED_VERSION is empty in versions.env: installing the latest; pin it afterwards"; run apt-get install -y cloudflared; fi
fi
# The tunnel config is rendered once, when TUNNEL_ID and API_HOSTNAME are given, and only when no config exists. An existing file may serve other
# hostnames of the same tunnel: it is never replaced (HEARTHGAUGE_CLOUDFLARED_CONFIG is a test hook, default /etc/cloudflared/config.yml).
cf_cfg="${HEARTHGAUGE_CLOUDFLARED_CONFIG:-/etc/cloudflared/config.yml}"
if [ -n "${TUNNEL_ID:-}" ] && [ -n "${API_HOSTNAME:-}" ]; then
  if [ -e "$cf_cfg" ]; then
    note "$cf_cfg exists, left unchanged (it may serve other hostnames)"
    echo "Fix: add the API hostname with python3 $here/tunnel_ingress.py --config $cf_cfg --hostname $API_HOSTNAME --dry-run, then without --dry-run, validate, restart cloudflared (RUNBOOK, Go public)" >&2
  elif [ "$dry" = 1 ]; then echo "+ render cloudflared/config.yml.tmpl to $cf_cfg"; else
    sed -e "s|{{TUNNEL_ID}}|$TUNNEL_ID|" -e "s|{{API_HOSTNAME}}|$API_HOSTNAME|" "$here/cloudflared/config.yml.tmpl" > "$cf_cfg"
    chown root:cloudflared "$cf_cfg"; chmod 0640 "$cf_cfg"; fi
fi
if [ -e /etc/hearthgauge/secrets/tunnel-credentials.json ] && [ -e "$cf_cfg" ]; then run systemctl enable --now cloudflared.service
else note "cloudflared not enabled: needs /etc/hearthgauge/secrets/tunnel-credentials.json and $cf_cfg (README step 6)"; fi

# role marker and final audit
if [ "$dry" = 1 ]; then echo "+ write /etc/hearthgauge/role ($role) and provider marker, then run check-node.sh"; exit 0; fi
echo "$role" > /etc/hearthgauge/role
if [ -n "$provider" ]; then echo "$provider" > /etc/hearthgauge/provider; fi
bash "$here/check-node.sh" --role "$role"
