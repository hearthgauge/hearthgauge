#!/usr/bin/env bash
# Read-only audit of a node. Run on the server:  sudo bash check-node.sh [--role prod|staging] [--public]
# --public adds the prerequisites of the public opening as PASS/FAIL lines (access mode public, one exact https origin, turnstile on, turnstile_secret and
# answers_key filled, both loaded by the installed API unit). Without it a staging host passes; run it after infra/go_public.sh (RUNBOOK, Go public).
# Prints PASS/FAIL/SKIP per check and exits non-zero if any check fails. Changes nothing.
# SKIP is only printed for release checks while no release has been deployed yet (/srv/hearthgauge/current absent).
# Staging (the admin machine) skips the host-level checks that provision.sh does not manage there (firewall, ssh, fail2ban, tunnel);
# for the listening-socket check it only looks at the gateway and admin ports (8080, 8081), since the admin machine runs other services.
# shellcheck disable=SC2317  # the check functions are called indirectly through report()
set -u
role=""; want_public=0
while [ $# -gt 0 ]; do case "$1" in --role) role="${2:-}"; shift 2 ;; --public) want_public=1; shift ;; *) echo "Fix: usage: check-node.sh [--role prod|staging] [--public]" >&2; exit 2 ;; esac; done
[ -z "$role" ] && [ -r /etc/hearthgauge/role ] && role="$(cat /etc/hearthgauge/role)"
[ -z "$role" ] && role=prod
case "$role" in prod|staging) ;; *) echo "Fix: --role must be prod or staging" >&2; exit 2 ;; esac
fail=0
report() { if "$2"; then echo "PASS  $1"; else echo "FAIL  $1"; fail=1; fi; }
skip() { echo "SKIP  $1 ($2)"; }
cur=/srv/hearthgauge/current
have_release() { [ -e "$cur" ]; }
as_worker() { runuser -u ddoworker -- "$@"; }
if [ -r /etc/hearthgauge/python.env ]; then PYTHON_BIN="$(sed -n 's/^PYTHON_BIN=//p' /etc/hearthgauge/python.env)"; fi
PYTHON_BIN="${PYTHON_BIN:-/usr/bin/python3.11}"

root_login_off()   { sshd -T 2>/dev/null | grep -qx 'permitrootlogin no'; }
password_off()     { sshd -T 2>/dev/null | grep -qx 'passwordauthentication no'; }
provider=""; [ -r /etc/hearthgauge/provider ] && provider="$(cat /etc/hearthgauge/provider)"
# PROVIDER=oracle: the image's iptables rules are the host firewall (tcp 22 accepted, last INPUT rule rejects), no second firewall.
ipt_closed()       { iptables -S INPUT 2>/dev/null | tail -1 | grep -Eq -- '-j (REJECT|DROP)|^-P INPUT (DROP|REJECT)'; }
ipt_only_ssh()     { ! iptables -S INPUT 2>/dev/null | grep -- '-j ACCEPT' | grep -- '--dport' | grep -vq -- '--dport 22 '; }
firewall_on()      { if [ "$provider" = oracle ]; then ipt_closed; return; fi; ufw status verbose | grep -q 'Status: active' && ufw status verbose | grep -q 'deny (incoming)'; }
persist_ok()       { dpkg-query -W -f='${db:Status-Status}' netfilter-persistent 2>/dev/null | grep -qx installed && systemctl is-enabled --quiet netfilter-persistent; }
only_ssh_open()    { if [ "$provider" = oracle ]; then ipt_only_ssh; return; fi; [ "$(ufw status | grep -cE 'ALLOW|LIMIT')" -le 2 ] && ! ufw status | grep -E 'ALLOW|LIMIT' | grep -vq '^22/tcp'; }
auto_updates()     { grep -q 'Unattended-Upgrade "1"' /etc/apt/apt.conf.d/20auto-upgrades; }
fail2ban_up()      { systemctl is-active --quiet fail2ban; }
cloudflared_ok()   { command -v cloudflared >/dev/null; }
cloudflared_run()  { systemctl is-active --quiet cloudflared; }
users_ok()         { id ddoapi >/dev/null 2>&1 && id ddoworker >/dev/null 2>&1 && id -nG ddoapi | grep -qw ddospool && id -nG ddoworker | grep -qw ddospool; }
secrets_dir_ok()   { [ "$(stat -c '%a %U:%G' /etc/hearthgauge/secrets)" = "700 root:root" ]; }
secrets_files_ok() { for f in pass_key turnstile_secret staging_token answers_key; do [ "$(stat -c '%a' "/etc/hearthgauge/secrets/$f" 2>/dev/null)" = 600 ] || return 1; done; }
spool_group_ok()   { [ ! -d /run/hearthgauge/spool ] || [ "$(stat -c '%a %G' /run/hearthgauge/spool)" = "2770 ddospool" ]; }
# an empty turnstile_secret is the placeholder provision.sh creates (LoadCredential= needs the file); it only matters once turnstile is on
# the gateway defaults to on when the variable is absent and accepts only on or off, so turnstile is on unless the line says off (quotes are stripped by systemd)
turnstile_on()     { ! grep -Eqs '^HEARTHGAUGE_TURNSTILE=["'"'"']?off["'"'"']?[[:space:]]*$' /etc/hearthgauge/gateway.env; }
turnstile_ok()     { [ -s /etc/hearthgauge/secrets/turnstile_secret ] || ! turnstile_on; }
worker_no_secrets(){ as_worker test ! -r /etc/hearthgauge/secrets/pass_key && as_worker test ! -r /var/lib/hearthgauge/store.db; }
no_key_in_env()    { ! grep -qs ANTHROPIC_API_KEY /etc/environment /etc/profile /etc/profile.d/*; }
no_public_listen() { ! ss -ltnH | awk '{print $4}' | grep -vE '(:22$|^127\.|^\[::1\])' | grep -q .; }
no_public_gateway(){ ! ss -ltnH | awk '{print $4}' | grep -E ':(8080|8081)$' | grep -vE '^(127\.|\[::1\])' | grep -q .; }
no_reboot_needed() { [ ! -f /var/run/reboot-required ]; }
python_ok()        { "$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info[:2] in ((3,11),(3,12)) else 1)'; }
python_prod_311()  { "$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info[:2]==(3,11) else 1)'; }
current_ok()       { [ -f "$(readlink -f "$cur")/RELEASE.json" ]; }
no_builder_data()  { [ ! -e "$cur/data/ddobuilder" ]; }
cache_ro_worker()  { as_worker test ! -w "$cur/data/cache"; }
selfcheck_ok()     { as_worker "$PYTHON_BIN" -I "$cur/worker/worker_main.py" --selfcheck-only >/dev/null 2>&1; }
gateway_imports()  { "$PYTHON_BIN" -I -c "import sys; sys.path.insert(0,'$cur'); import gateway.config" >/dev/null 2>&1; }
worker_private_net(){ [ "$(systemctl show hearthgauge-worker@1 -p PrivateNetwork --value)" = yes ]; }
store_mode_ok()    { [ ! -e /var/lib/hearthgauge/store.db ] || case "$(stat -c %a /var/lib/hearthgauge/store.db)" in 600|640) true ;; *) false ;; esac; }
journald_ok()      { [ -f /etc/systemd/journald.conf.d/hearthgauge.conf ]; }
timers_ok()        { systemctl is-active --quiet hearthgauge-backup.timer && systemctl is-active --quiet hearthgauge-purge.timer; }
backup_fresh()     { [ -n "$(find /var/lib/hearthgauge/backup -maxdepth 1 -name 'store-*' -mmin -1800 2>/dev/null | head -1)" ]; }
no_stale_spool()   { [ -z "$(find /run/hearthgauge/spool -name '*.in' -mmin +10 2>/dev/null | head -1)" ]; }

if [ "$role" = prod ]; then
  report "root login over SSH disabled"         root_login_off
  report "SSH password login disabled"          password_off
  report "firewall active, inbound denied"      firewall_on
  report "only SSH open inbound"                only_ssh_open
  if [ "$provider" = oracle ]; then report "netfilter-persistent installed and enabled (rules survive a reboot)" persist_ok; fi
  report "fail2ban running"                     fail2ban_up
  report "cloudflared running"                  cloudflared_run
  if [ "$provider" = oracle ]; then
    report "Python is 3.11 or 3.12 (production, PROVIDER=oracle)" python_ok
    "$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info[:2]==(3,12) else 1)' && echo "WARN  PY312-PROD: production runs Python 3.12 (PROVIDER=oracle); run the tests under 3.12 before every release"
  else
    report "Python is 3.11 (production)"          python_prod_311
  fi
else
  report "Python is 3.11 or 3.12 (staging)"     python_ok
  "$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info[:2]==(3,12) else 1)' && echo "WARN  PY312-STAGING: staging runs Python 3.12, production runs 3.11"
fi
report "automatic security updates on"        auto_updates
report "cloudflared installed"                cloudflared_ok
report "service users and ddospool group"     users_ok
report "secrets dir is 700 root:root"         secrets_dir_ok
report "secret files are present, mode 600"  secrets_files_ok
report "turnstile secret filled (or turnstile off)" turnstile_ok
if [ ! -s /etc/hearthgauge/secrets/turnstile_secret ] && ! turnstile_on; then echo "NOTE  turnstile_secret is empty: fine while HEARTHGAUGE_TURNSTILE is off, fill it before turning turnstile on or going public"; fi
report "spool is 2770 group ddospool"         spool_group_ok
report "worker cannot read secrets or store"  worker_no_secrets
report "no Anthropic key in global env files" no_key_in_env
if [ "$role" = prod ]; then report "nothing listening publicly but SSH"   no_public_listen; else report "gateway/admin ports (8080, 8081) not public" no_public_gateway; fi
report "worker unit has PrivateNetwork=yes"   worker_private_net
report "store.db mode is 600 or 640"          store_mode_ok
report "journald retention drop-in present"   journald_ok
report "backup and purge timers active"       timers_ok
report "no stale *.in in the spool"           no_stale_spool
report "no reboot pending"                    no_reboot_needed
# Expert host (read-only MCP), only when it was provisioned with --with-expert (the user exists) and a release is deployed.
expert_cur=/srv/hearthgauge-expert/current
expert_loopback()  { ! ss -ltnH | awk '{print $4}' | grep -E ':18085$' | grep -vE '^(127\.|\[::1\])' | grep -q .; }
expert_release()   { [ -f "$(readlink -f "$expert_cur")/RELEASE.json" ] && grep -q '"profile": "expert"' "$(readlink -f "$expert_cur")/RELEASE.json"; }
expert_clean()     { local f; for f in data/ddobuilder data/cache/generate data/builds data/forum data/gdocs data/wiki data/annotations research/round7/inbox; do [ ! -e "$expert_cur/$f" ] || return 1; done; }
expert_unit_ok()   { [ "$(systemctl show hearthgauge-expert -p IPAddressDeny --value 2>/dev/null)" != "" ] && [ -n "$(systemctl show hearthgauge-expert -p MemoryMax --value 2>/dev/null)" ]; }
if id ddoexpert >/dev/null 2>&1 && [ -e "$expert_cur" ]; then
  report "expert release is a profile-expert artifact"            expert_release
  report "expert release holds none of the raw corpora"           expert_clean
  report "expert port 18085 is not reachable beyond loopback"     expert_loopback
  report "expert unit has an address filter and a memory bound"   expert_unit_ok
fi
if have_release; then
  report "current resolves to a release with RELEASE.json" current_ok
  report "data/ddobuilder absent from the release"         no_builder_data
  report "data/cache not writable by ddoworker"            cache_ro_worker
  report "worker self-check passes under -I"               selfcheck_ok
  report "gateway config imports under -I"                 gateway_imports
  report "newest local backup is under 30 h old"           backup_fresh
else
  for c in "current release" "data/ddobuilder absent" "data/cache read-only" "worker self-check" "gateway import" "backup age"; do skip "$c" "no release deployed yet"; done
fi
# Public opening prerequisites (only with --public): read from gateway.env, the secrets directory and the installed API unit
# (test hooks: HEARTHGAUGE_GATEWAY_ENV, HEARTHGAUGE_SECRETS_DIR, HEARTHGAUGE_UNIT_DIR).
GATEWAY_ENV="${HEARTHGAUGE_GATEWAY_ENV:-/etc/hearthgauge/gateway.env}"; SECRETS_DIR="${HEARTHGAUGE_SECRETS_DIR:-/etc/hearthgauge/secrets}"; UNIT_DIR="${HEARTHGAUGE_UNIT_DIR:-/etc/systemd/system}"
envval()           { sed -n "s/^$1=[\"']\{0,1\}\([^\"']*\)[\"']\{0,1\}[[:space:]]*\$/\1/p" "$GATEWAY_ENV" 2>/dev/null | tail -1; }
mode_public()      { [ "$(envval HEARTHGAUGE_ACCESS_MODE)" = public ]; }
origin_exact()     { local o; o="$(envval HEARTHGAUGE_ALLOWED_ORIGIN)"; [ -n "$o" ] || return 1; ! printf '%s' "$o" | tr ',' '\n' | grep -Eqv '^https://[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]{1,5})?$'; }
turnstile_forced() { [ "$(envval HEARTHGAUGE_TURNSTILE)" != off ]; }
units_load_both() { unit_loads turnstile_secret && unit_loads answers_key; }
turnstile_filled() { [ -s "$SECRETS_DIR/turnstile_secret" ]; }
answers_filled()   { [ -s "$SECRETS_DIR/answers_key" ]; }
unit_loads()       { grep -q "^LoadCredential=$1:" "$UNIT_DIR/hearthgauge-api.service" 2>/dev/null; }
if [ "$want_public" = 1 ]; then
  report "public: HEARTHGAUGE_ACCESS_MODE=public"                      mode_public
  report "public: HEARTHGAUGE_ALLOWED_ORIGIN is exact https origin(s)" origin_exact
  report "public: Turnstile is on"                                     turnstile_forced
  report "public: turnstile_secret is filled"                          turnstile_filled
  report "public: answers_key is filled"                               answers_filled
  report "public: the API unit loads turnstile_secret and answers_key" units_load_both
fi
exit $fail
