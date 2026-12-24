#!/usr/bin/env bash
# Deploy, roll back and inspect releases of the gateway host (06-infra.md 5.4).
#
#   infra/deploy.sh <target> <artifact.tar.gz> [--sha256 <hex>]   deploy a PRIVATE artifact built by infra/build_artifact.py
#   infra/deploy.sh <target> --rollback                           flip back to the previous release
#   infra/deploy.sh <target> --status                             release ids, unit state, health
#   add --profile expert to any of the three for the read-only MCP host (its own root /srv/hearthgauge-expert, artifact hearthgauge-expert-<id>,
#   unit hearthgauge-expert, health http://127.0.0.1:18085/healthz). The two profiles never accept each other's archive.
#
# <target> is `local` (run on the host itself, as root: `sudo bash infra/deploy.sh local ...`), `ssh:<user@host>`, or a name defined
# in infra/targets.env (`NAME=local` or `NAME=ssh:user@host`; host names only, never secrets). The ssh form copies the artifact and this
# script to /tmp/hearthgauge-incoming on the host and runs the `local` form there with sudo.
#
# Deploy steps. Every failure before the flip leaves `current` untouched and prints a `Fix:` line:
#   1. refuse a URL, a path inside a git work tree, a bad checksum, an unsafe archive;
#   2. extract to releases/<id>, check RELEASE.json (id, tree digest), refuse data/ddobuilder and data/cache/generate, make it read-only;
#   3. run the worker self-check (hearthgauge-selfcheck@<id>) under the worker sandbox;
#   4. flip the `current` symlink atomically (the old target becomes `previous`);
#   5. restart hearthgauge-api first, then hearthgauge-worker@1, wait for /healthz, then the other workers (SIGHUP instead of a restart when
#      gateway/ and service/ are byte-identical to the previous release, since SIGHUP only re-reads RELEASE.json; a restart anyway when the unit file or
#      gateway.env is newer than the running API, or its start time cannot be read);
#   6. check /healthz and /v1/meta report the new release id. On failure: flip back, restart, and exit 1 (automatic rollback);
#   7. keep the last 3 releases plus current and previous.
#
# Expert profile steps (differences): the archive must be hearthgauge-expert-<id> with RELEASE.json profile=expert and must hold ddoagent/ and web/kb/ and none
# of the scraped corpora and the maintainers' inbox (EXPERT_FORBIDDEN below lists them); the worker self-check runs directly on the extracted tree
# (the gateway sandbox is not involved); only hearthgauge-expert is restarted, and /healthz must answer ok with profile readonly.
#
# Test hooks (env): HEARTHGAUGE_ROOT (default /srv/hearthgauge), HEARTHGAUGE_EXPERT_ROOT (default /srv/hearthgauge-expert), HEARTHGAUGE_EXPERT_URL (default http://127.0.0.1:18085), HEARTHGAUGE_SYSTEMCTL, HEARTHGAUGE_CURL, HEARTHGAUGE_HEALTH_URL (default http://127.0.0.1:8080),
# HEARTHGAUGE_GATEWAY_ENV (default /etc/hearthgauge/gateway.env), HEARTHGAUGE_UNIT_DIR (default /etc/systemd/system), HEARTHGAUGE_STAGING_TOKEN_FILE (default /etc/hearthgauge/secrets/staging_token), HEARTHGAUGE_WORKERS (default "1 2"), HEARTHGAUGE_HEALTH_TRIES (default 30), HEARTHGAUGE_HEALTH_SLEEP (default 2), HEARTHGAUGE_ALLOW_NONROOT=1 (skip the
# root check and chown), HEARTHGAUGE_SSH, HEARTHGAUGE_SCP, HEARTHGAUGE_PYTHON.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${HEARTHGAUGE_ROOT:-/srv/hearthgauge}"
SYSTEMCTL="${HEARTHGAUGE_SYSTEMCTL:-systemctl}"
CURL="${HEARTHGAUGE_CURL:-curl}"
URL="${HEARTHGAUGE_HEALTH_URL:-http://127.0.0.1:8080}"
WORKERS="${HEARTHGAUGE_WORKERS:-1 2}"
TRIES="${HEARTHGAUGE_HEALTH_TRIES:-30}"
SLEEP="${HEARTHGAUGE_HEALTH_SLEEP:-2}"
PY="${HEARTHGAUGE_PYTHON:-python3}"
GATEWAY_ENV="${HEARTHGAUGE_GATEWAY_ENV:-/etc/hearthgauge/gateway.env}"
TOKEN_FILE="${HEARTHGAUGE_STAGING_TOKEN_FILE:-/etc/hearthgauge/secrets/staging_token}"
UNIT_DIR="${HEARTHGAUGE_UNIT_DIR:-/etc/systemd/system}"
GW_AUTH=()   # curl arguments that authenticate the local health calls (access mode staging only), see gateway_auth_setup
SSH="${HEARTHGAUGE_SSH:-ssh}"
SCP="${HEARTHGAUGE_SCP:-scp}"
KEEP=3
PROFILE=release
PREFIX=hearthgauge-
UNIT_EXPERT=hearthgauge-expert
EXPERT_FORBIDDEN="data/ddobuilder data/cache/generate data/builds data/forum data/gdocs data/wiki data/annotations research/round7/inbox"
ID_RE='^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'

die() { echo "error: $1" >&2; echo "Fix: $2" >&2; exit 1; }
say() { echo "deploy: $*"; }
usage() { sed -n 2,6p "$0"; exit "${1:-2}"; }

# ---------------------------------------------------------------------------------------------- host side
cur_id()  { if [ -L "$ROOT/current" ]; then basename "$(readlink "$ROOT/current")"; fi; }
prev_id() { if [ -L "$ROOT/previous" ]; then basename "$(readlink "$ROOT/previous")"; fi; }

# Python helpers (stdlib, isolated). Each prints one value or exits non-zero.
py_check_archive() {   # <tarball> <prefix> <other prefix or ->: prints the release id when the archive is safe (one top directory <prefix><id>, regular files only)
  "$PY" -I - "$1" "$2" "$3" <<'EOF'
import re, sys, tarfile
with tarfile.open(sys.argv[1]) as t:
    top = set()
    for m in t.getmembers():
        parts = m.name.split("/")
        if m.name.startswith("/") or ".." in parts or not (m.isfile() or m.isdir()):
            sys.exit("unsafe member " + repr(m.name))
        top.add(parts[0])
if len(top) != 1:
    sys.exit("archive must have exactly one top directory")
name = top.pop()
prefix, other = sys.argv[2], sys.argv[3]
if not name.startswith(prefix) or (other != "-" and name.startswith(other)):
    sys.exit("top directory must be " + prefix + "<release-id>")
print(name[len(prefix):])
EOF
}
py_tree_digest() {     # <dir>: same digest as build_artifact.tree_digest (sorted paths, RELEASE.json skipped)
  "$PY" -I - "$1" <<'EOF'
import hashlib, sys
from pathlib import Path
root = Path(sys.argv[1]); h = hashlib.sha256()
for p in sorted(root.rglob("*")):
    rel = p.relative_to(root).as_posix()
    if p.is_file() and rel != "RELEASE.json":
        h.update(rel.encode() + b"\0" + hashlib.sha256(p.read_bytes()).hexdigest().encode() + b"\n")
print(h.hexdigest())
EOF
}
py_json_field() {      # <file> <key>: the string value, or "" when the key is absent or not a string (a release of the default profile has no "profile" key)
  "$PY" -I -c 'import json,sys; v=json.load(open(sys.argv[1])).get(sys.argv[2]); print(v if isinstance(v,str) else "")' "$1" "$2"
}
py_expert_health_ok() { # <json>: the read-only MCP server answers ok with its profile
  printf '%s' "$1" | "$PY" -I -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("ok") is True and d.get("profile") == "readonly" else 1)'
}
py_health_ok() {       # <json> <release id>: ok is true and the id matches
  printf '%s' "$1" | "$PY" -I -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("ok") is True and d.get("release_id")==sys.argv[1] else 1)' "$2"
}
py_meta_ok() {         # <json> <release id>
  printf '%s' "$1" | "$PY" -I -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("release_id")==sys.argv[1] else 1)' "$2"
}

# In access mode staging the gateway answers 404 to any request without X-Staging-Token, so the health calls must send it. The token goes
# into a 0600 header file in a private temp directory and curl reads it with -H @file: it is never in argv, never echoed, and tracing is off here.
gateway_auth_setup() { # tracing is switched off only for the duration of this function, then restored
  local xt=0
  case $- in *x*) xt=1 ;; esac
  { set +x; } 2>/dev/null
  _gateway_auth_setup
  if [ "$xt" = 1 ]; then set -x; fi
  return 0
}
_gateway_auth_setup() {
  # the gateway defaults to staging when the variable is absent: send the token unless the mode is explicitly public (quotes are stripped by systemd)
  ! grep -Eqs '^HEARTHGAUGE_ACCESS_MODE=["'"'"']?public["'"'"']?[[:space:]]*$' "$GATEWAY_ENV" || return 0
  [ -r "$TOKEN_FILE" ] || { echo "warn: access mode is staging but $TOKEN_FILE is unreadable: health checks will be refused (404)" >&2; return 0; }
  local d tok
  d="$(umask 077 && mktemp -d)" || return 0
  tok="$(tr -d '\r\n' < "$TOKEN_FILE")"
  chmod 700 "$d"
  ( umask 077; : > "$d/hdr"; chmod 600 "$d/hdr"; printf 'X-Staging-Token: %s\n' "$tok" > "$d/hdr" )   # explicit chmod: some filesystems ignore the umask
  GW_AUTH=(-H "@$d/hdr")
  GW_AUTH_DIR="$d"
}
gateway_auth_cleanup() { [ -z "${GW_AUTH_DIR:-}" ] || rm -rf "$GW_AUTH_DIR"; }
gw_curl() {            # curl options... url
  local url="${*: -1}"; set -- "${@:1:$#-1}"
  "$CURL" "$@" ${GW_AUTH[@]+"${GW_AUTH[@]}"} "$url"
}

wait_health() {        # <release id>: /healthz must say ok for that id within TRIES * SLEEP seconds (expert: ok and profile readonly)
  local want="$1" i out
  for ((i = 1; i <= TRIES; i++)); do
    if [ "$PROFILE" = expert ]; then
      if out="$("$CURL" -fsS --max-time 15 "$URL/healthz" 2>/dev/null)" && py_expert_health_ok "$out" 2>/dev/null; then return 0; fi
    elif out="$(gw_curl -fsS --max-time 15 "$URL/healthz" 2>/dev/null)" && py_health_ok "$out" "$want" 2>/dev/null; then return 0; fi
    sleep "$SLEEP"
  done
  return 1
}
check_meta() {         # <release id>
  local out
  out="$(gw_curl -fsS --max-time 15 "$URL/v1/meta" 2>/dev/null)" && py_meta_ok "$out" "$1" 2>/dev/null
}

restart_stack() {      # <release id> <restart|reload>: API first, then worker 1, health, then the others
  local want="$1" how="$2" w first=1
  if [ "$PROFILE" = expert ]; then $SYSTEMCTL restart "$UNIT_EXPERT"; wait_health "$want"; return; fi
  if [ "$how" = reload ]; then $SYSTEMCTL reload hearthgauge-api; else $SYSTEMCTL restart hearthgauge-api; fi
  for w in $WORKERS; do
    $SYSTEMCTL restart "hearthgauge-worker@$w"
    if [ "$first" = 1 ]; then wait_health "$want" || return 1; first=0; fi
  done
  wait_health "$want" && check_meta "$want"
}

flip() {               # <id>: atomic symlink flip; the old current becomes previous
  local new="$1" old
  old="$(cur_id)"
  if [ -n "$old" ] && [ "$old" != "$new" ]; then
    ln -sfn "$ROOT/releases/$old" "$ROOT/previous.new" && mv -T "$ROOT/previous.new" "$ROOT/previous"
  fi
  ln -sfn "$ROOT/releases/$new" "$ROOT/current.new" && mv -T "$ROOT/current.new" "$ROOT/current"
  printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$new" >> "$ROOT/deploys.log"
}

same_gateway() {       # <old> <new>: true when gateway/ and service/ (the gateway imports service/errors.py and service/importer.py) are identical, so a SIGHUP is enough (never for the expert unit: it has no reload)
  [ "$PROFILE" = release ] && [ -n "$1" ] || return 1
  local d
  for d in gateway service; do
    diff -rq "$ROOT/releases/$1/$d" "$ROOT/releases/$2/$d" >/dev/null 2>&1 || return 1
  done
}

# True when the running API predates its unit file or gateway.env (a SIGHUP would keep the old credentials and settings), or when its start time cannot be read.
api_older_than_config() {
  local ts start f
  ts="$($SYSTEMCTL show hearthgauge-api -p ActiveEnterTimestamp --value 2>/dev/null || true)"
  [ -n "$ts" ] && [ "$ts" != n/a ] || return 0          # `date -d ""` answers today at midnight instead of failing
  start="$(date -d "$ts" +%s 2>/dev/null)" || return 0
  for f in "$UNIT_DIR/hearthgauge-api.service" "$GATEWAY_ENV"; do
    [ -f "$f" ] && [ "$(stat -c %Y "$f")" -gt "$start" ] && return 0
  done
  return 1
}

# Flip to <id> and restart. On a failed health check flip back to the old release (restart), and return 1.
switch_to() {
  local new="$1" old how=restart
  old="$(cur_id)"; oldprev="$(prev_id)"
  same_gateway "$old" "$new" && how=reload
  if [ "$how" = reload ] && api_older_than_config; then how=restart; say "the unit file or gateway.env is newer than the running API: restart instead of reload"; fi
  flip "$new"
  if restart_stack "$new" "$how"; then return 0; fi
  echo "error: release $new failed the health check after the flip" >&2
  if [ -n "$old" ] && [ "$old" != "$new" ]; then
    echo "deploy: rolling back to $old" >&2
    flip "$old"
    # flip() made the failed release `previous`: put back what `previous` was before this deploy.
    if [ -n "$oldprev" ]; then ln -sfn "$ROOT/releases/$oldprev" "$ROOT/previous.new" && mv -T "$ROOT/previous.new" "$ROOT/previous"; else rm -f "$ROOT/previous"; fi
    if restart_stack "$old" restart; then echo "deploy: rolled back to $old, service healthy" >&2
    else echo "error: the rollback to $old also failed the health check" >&2; fi
  else
    echo "error: there is no earlier release to go back to: current still points to $new, which failed the health check" >&2
  fi
  return 1
}

prune() {              # keep the last $KEEP deployed ids plus current and previous
  local keep id d
  keep="$(printf '%s\n%s\n' "$(cur_id)" "$(prev_id)"; tac "$ROOT/deploys.log" 2>/dev/null | awk '{print $2}' | awk '!s[$0]++' | head -n "$KEEP")"
  for d in "$ROOT"/releases/*/; do
    [ -d "$d" ] || continue
    id="$(basename "$d")"
    if ! printf '%s\n' "$keep" | grep -qxF "$id"; then
      chmod -R u+w "$d"; rm -rf "$d"; say "removed old release $id"
    fi
  done
}

host_deploy() {        # <artifact> [sha256]
  local art="$1" want_sha="${2:-}" side="" got id tree digest rel_digest d
  case "$art" in
    *://*) die "$art is a URL" "the artifact is private: copy it from your own disk (default ~/hearthgauge-releases/) and pass the file path" ;;
  esac
  [ -f "$art" ] || die "artifact $art not found" "build it with: python3 infra/build_artifact.py --cache-from data/cache"
  d="$(cd "$(dirname "$art")" && pwd)"
  while [ "$d" != / ]; do
    [ -e "$d/.git" ] && die "artifact $art is inside a git work tree" "move it outside every repository (the artifact is private)"
    d="$(dirname "$d")"
  done
  [ -f "$art.sha256" ] && side="$(awk '{print $1}' "$art.sha256")"
  got="$(sha256sum "$art" | awk '{print $1}')"
  [ -n "$want_sha" ] || want_sha="$side"
  [ -n "$want_sha" ] || die "no checksum to verify against" "pass --sha256 <hex> or keep the .sha256 file next to the artifact"
  [ "$got" = "$want_sha" ] || die "sha256 mismatch: the file is $got, expected $want_sha" "rebuild or re-copy the artifact; do not deploy it"
  [ -z "$side" ] || [ "$side" = "$got" ] || die "the .sha256 file does not match the artifact" "rebuild or re-copy the artifact"
  if [ "$PROFILE" = expert ]; then
    id="$(py_check_archive "$art" hearthgauge-expert- -)" || die "unsafe or malformed archive, or not an expert archive" "rebuild it with infra/build_artifact.py --profile expert"
  else
    id="$(py_check_archive "$art" hearthgauge- hearthgauge-expert-)" || die "unsafe or malformed archive, or an expert archive (deploy it with --profile expert)" "rebuild it with infra/build_artifact.py"
  fi
  [[ "$id" =~ $ID_RE ]] || die "bad release id $id" "rebuild the artifact with a release id of letters, digits, dot, dash, underscore"
  [ ! -e "$ROOT/releases/$id" ] || die "release $id is already on this host" "build a new release id, or use --rollback to return to the previous release"

  mkdir -p "$ROOT/releases"
  INC="$(mktemp -d "$ROOT/releases/.incoming.XXXXXX")"
  trap 'chmod -R u+w "$INC" 2>/dev/null; rm -rf "$INC"; gateway_auth_cleanup' EXIT
  tar -xzf "$art" -C "$INC" --no-same-owner --touch
  tree="$INC/$PREFIX$id"
  [ -f "$tree/RELEASE.json" ] || die "RELEASE.json missing in the artifact" "rebuild the artifact"
  [ "$(py_json_field "$tree/RELEASE.json" release_id)" = "$id" ] || die "RELEASE.json release_id differs from the archive name" "rebuild the artifact"
  digest="$(py_json_field "$tree/RELEASE.json" artifact_sha256)"
  rel_digest="$(py_tree_digest "$tree")"
  [ "$digest" = "$rel_digest" ] || die "the tree does not match RELEASE.json artifact_sha256" "the artifact was modified after the build: rebuild it"
  if [ "$PROFILE" = expert ]; then
    [ "$(py_json_field "$tree/RELEASE.json" profile)" = expert ] || die "RELEASE.json does not say profile expert" "rebuild with infra/build_artifact.py --profile expert"
    if [ ! -d "$tree/ddoagent" ] || [ ! -d "$tree/web/kb" ]; then die "the expert artifact lacks ddoagent/ or web/kb/" "rebuild with infra/build_artifact.py --profile expert (after tools/kb_public.py)"; fi
    local f; for f in $EXPERT_FORBIDDEN; do [ ! -e "$tree/$f" ] || die "the expert artifact contains $f" "rebuild with infra/build_artifact.py --profile expert"; done
  elif [ "$(py_json_field "$tree/RELEASE.json" profile)" = expert ]; then
    die "this artifact is an expert artifact" "deploy it with --profile expert"
  fi
  [ ! -e "$tree/data/ddobuilder" ] || die "the artifact contains data/ddobuilder" "rebuild with infra/build_artifact.py (it never packs the upstream XML)"
  [ ! -e "$tree/data/cache/generate" ] || die "the artifact contains data/cache/generate" "rebuild with infra/build_artifact.py"
  [ -d "$tree/data/cache" ] || die "the artifact has no data/cache" "rebuild with a built cache"
  mv -T "$tree" "$ROOT/releases/$id"
  tree="$ROOT/releases/$id"
  if [ "${HEARTHGAUGE_ALLOW_NONROOT:-}" != 1 ]; then chown -R root:root "$tree"; fi
  chmod -R a+rX,a-w "$tree"
  if [ -n "$(find "$tree/data/cache" -perm /222 2>/dev/null | head -1)" ]; then
    chmod -R u+w "$tree"; rm -rf "$tree"
    die "data/cache is writable after the lock-down" "check the host umask and filesystem"
  fi
  say "extracted release $id"

  if [ "$PROFILE" = expert ]; then
    # The artifact's code never runs as root: under root the self-check drops to the service user (tests run non-root and skip this).
    local as=(); if [ "$(id -u)" = 0 ] && [ "${HEARTHGAUGE_ALLOW_NONROOT:-}" != 1 ]; then as=(runuser -u ddoexpert --); fi
    if ! ${as[@]+"${as[@]}"} "$PY" -I "$tree/worker/worker_main.py" --selfcheck-only >/dev/null 2>&1; then
      chmod -R u+w "$ROOT/releases/$id"; rm -rf "$ROOT/releases/$id"
      die "the worker self-check failed on the expert release $id (current is unchanged)" "rebuild the artifact with infra/build_artifact.py --profile expert"
    fi
  elif ! $SYSTEMCTL start "hearthgauge-selfcheck@$id.service"; then
    chmod -R u+w "$ROOT/releases/$id"; rm -rf "$ROOT/releases/$id"
    die "the worker self-check failed for release $id (current is unchanged)" "journalctl -u hearthgauge-selfcheck@$id; fix the release and rebuild"
  fi
  say "self-check passed"
  # A host provisioned before the player answers: its API unit does not load answers_key, so POST /v1/answers would stay closed without a word.
  if [ "$PROFILE" != expert ] && [ -f "$UNIT_DIR/hearthgauge-api.service" ] && ! grep -q '^LoadCredential=answers_key:' "$UNIT_DIR/hearthgauge-api.service"; then
    echo "warning: the installed hearthgauge-api unit does not load answers_key: player answers stay closed on this host" >&2
    echo "Fix: run infra/provision.sh again on the host (it adds the missing secret and the current units), then systemctl restart hearthgauge-api" >&2
  fi
  local old; old="$(cur_id)"
  if switch_to "$id"; then
    say "release $id is live (previous: ${old:-none})"
    prune
    return 0
  fi
  local where="the service was returned to $old"
  [ -n "$old" ] || where="there was no earlier release, so current still points to $id (unhealthy)"
  die "deploy of $id failed the health check" "journalctl -u $([ "$PROFILE" = expert ] && echo "$UNIT_EXPERT" || echo "hearthgauge-api -u 'hearthgauge-worker@*'") -n 100; $where"
}

host_rollback() {
  local prev old; prev="$(prev_id)"; old="$(cur_id)"
  [ -n "$prev" ] || die "there is no previous release" "deploy a release first"
  [ -d "$ROOT/releases/$prev" ] || die "previous release $prev is no longer on disk" "deploy a release artifact again"
  if switch_to "$prev"; then say "rolled back from $old to $prev"; return 0; fi
  if [ "$PROFILE" = expert ]; then die "rollback to $prev failed the health check" "check: journalctl -u $UNIT_EXPERT -n 100 (RUNBOOK.md, expert section)"; fi
  die "rollback to $prev failed the health check" "check: journalctl -u hearthgauge-api -n 100; consider: sudo touch /etc/hearthgauge/flags/read_only (see RUNBOOK.md)"
}

host_status() {
  local out
  echo "current:  $(cur_id || true)"
  echo "previous: $(prev_id || true)"
  echo "releases: $(find "$ROOT/releases" -mindepth 1 -maxdepth 1 -type d -not -name '.*' -printf '%f ' 2>/dev/null)"
  if [ "$PROFILE" = expert ]; then
    echo "expert:   $($SYSTEMCTL is-active "$UNIT_EXPERT" 2>/dev/null || true) since $($SYSTEMCTL show "$UNIT_EXPERT" -p ActiveEnterTimestamp --value 2>/dev/null || true)"
    if out="$("$CURL" -sS --max-time 15 "$URL/healthz" 2>/dev/null)"; then echo "health:   $out"; else echo "health:   unreachable"; fi
    return 0
  fi
  echo "api:      $($SYSTEMCTL is-active hearthgauge-api 2>/dev/null || true) since $($SYSTEMCTL show hearthgauge-api -p ActiveEnterTimestamp --value 2>/dev/null || true)"
  if out="$(gw_curl -sS --max-time 15 "$URL/healthz" 2>/dev/null)"; then
    printf '%s' "$out" | "$PY" -I -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    print("health:   unreadable answer"); sys.exit(0)
print("health:   ok=%s release=%s mode=%s queue_depth=%s workers_alive=%s last_job_age_s=%s" % tuple(d.get(k) for k in ("ok", "release_id", "mode", "queue_depth", "workers_alive", "last_job_age_s")))'
  else
    echo "health:   unreachable"
  fi
}

# ---------------------------------------------------------------------------------------------- entry
target="${1:-}"; [ -n "$target" ] || usage
shift || true
action=""; artifact=""; sha=""
while [ $# -gt 0 ]; do
  case "$1" in
    --rollback) action=rollback; shift ;;
    --status) action=status; shift ;;
    --sha256) sha="${2:-}"; [ -n "$sha" ] || usage; shift 2 ;;
    --profile) PROFILE="${2:-}"; case "$PROFILE" in release|expert) ;; *) die "bad --profile ${PROFILE:-<empty>}" "use --profile release or --profile expert" ;; esac; shift 2 ;;
    -h|--help) usage 0 ;;
    -*) die "unknown option $1" "use --rollback, --status, --profile expert or --sha256 <hex>" ;;
    *) [ -z "$artifact" ] || die "two artifacts given" "pass one artifact"; artifact="$1"; action="${action:-deploy}"; shift ;;
  esac
done
[ -n "$action" ] || usage
if [ "$PROFILE" = expert ]; then
  ROOT="${HEARTHGAUGE_EXPERT_ROOT:-/srv/hearthgauge-expert}"
  URL="${HEARTHGAUGE_EXPERT_URL:-http://127.0.0.1:18085}"
  PREFIX=hearthgauge-expert-
  WORKERS=""
fi
[ "$action" != deploy ] || [ -n "$artifact" ] || usage

if [ -f "$here/targets.env" ] && [[ "$target" != local && "$target" != ssh:* ]]; then
  resolved="$(sed -n "s/^${target}=//p" "$here/targets.env" | head -1)"
  [ -n "$resolved" ] || die "target $target is not in infra/targets.env" "add a line NAME=ssh:user@host (see infra/targets.env.example)"
  target="$resolved"
fi

case "$target" in
  local)
    if [ "$(id -u)" != 0 ] && [ "${HEARTHGAUGE_ALLOW_NONROOT:-}" != 1 ]; then die "the local target needs root" "run: sudo bash infra/deploy.sh local ..."; fi
    mkdir -p "$ROOT"
    [ "$PROFILE" = expert ] || gateway_auth_setup      # the expert host has no gateway and no staging token
    trap gateway_auth_cleanup EXIT
    exec 9> "$ROOT/.deploy.lock"
    flock -n 9 || die "another deploy is running" "wait for it to finish"
    case "$action" in
      deploy) host_deploy "$artifact" "$sha" ;;
      rollback) host_rollback ;;
      status) host_status ;;
    esac
    ;;
  ssh:*)
    host="${target#ssh:}"
    [[ "$host" =~ ^[A-Za-z0-9._@-]+$ ]] || die "bad ssh target $host" "use ssh:user@host"
    remote_dir=/tmp/hearthgauge-incoming
    $SSH "$host" "mkdir -p $remote_dir && chmod 700 $remote_dir"
    $SCP -q "$here/deploy.sh" "$host:$remote_dir/deploy.sh"
    if [ "$action" = deploy ]; then
      case "$artifact" in *://*) die "$artifact is a URL" "the artifact is private: pass a file path on this machine" ;; esac
      [ -f "$artifact" ] || die "artifact $artifact not found" "build it with infra/build_artifact.py"
      [ -n "$sha" ] || { [ -f "$artifact.sha256" ] && sha="$(awk '{print $1}' "$artifact.sha256")"; } || true
      [ -n "$sha" ] || die "no checksum" "pass --sha256 <hex> or keep the .sha256 file next to the artifact"
      base="$(basename "$artifact")"
      [[ "$base" =~ ^[A-Za-z0-9._-]+$ ]] || die "bad artifact file name $base" "rename the file to letters, digits, dot, dash, underscore"
      [[ "$sha" =~ ^[0-9a-f]{64}$ ]] || die "bad sha256 value" "pass 64 lowercase hex characters"
      $SCP -q "$artifact" "$host:$remote_dir/$base"
      $SSH "$host" "sudo bash $remote_dir/deploy.sh local $remote_dir/$base --sha256 $sha --profile $PROFILE; rc=\$?; rm -f $remote_dir/$base; exit \$rc"
    else
      $SSH "$host" "sudo bash $remote_dir/deploy.sh local --$action --profile $PROFILE"
    fi
    ;;
  *) die "unknown target $target" "use local, ssh:user@host, or a name from infra/targets.env" ;;
esac
