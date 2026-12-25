#!/usr/bin/env bash
# Restore the shares store from a backup file, or rehearse the restore on a scratch copy.
#
#   sudo bash infra/backup/restore.sh <store-YYYYMMDD.db>           on the host: stop the API, swap the database, start the API
#   bash infra/backup/restore.sh --drill <store-YYYYMMDD.db>        anywhere: restore into a temp directory, print the row counts, touch nothing
#
# The backup holds shares, short links, tombstones and counters only (cache and handles are empty by design). After a real restore the API starts
# with no cached reports: that is expected, they are recomputed on demand. The database that was replaced is kept next to the new one as
# store.db.before-restore-<UTC time>. It may hold uploads that were never shared: delete it once the service is confirmed healthy,
# and in any case within 24 hours.
#
# Test hooks (env): HEARTHGAUGE_DB (default /var/lib/hearthgauge/store.db), HEARTHGAUGE_SYSTEMCTL, HEARTHGAUGE_ALLOW_NONROOT=1, HEARTHGAUGE_PYTHON,
# HEARTHGAUGE_DRILL_MAX_S (default 600).
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DB="${HEARTHGAUGE_DB:-/var/lib/hearthgauge/store.db}"
SYSTEMCTL="${HEARTHGAUGE_SYSTEMCTL:-systemctl}"
PY="${HEARTHGAUGE_PYTHON:-python3}"
die() { echo "error: $1" >&2; echo "Fix: $2" >&2; exit 1; }

drill=0; file=""
while [ $# -gt 0 ]; do
  case "$1" in
    --drill) drill=1; shift ;;
    -h|--help) sed -n 2,13p "$0"; exit 0 ;;
    -*) die "unknown option $1" "use <file> or --drill <file>" ;;
    *) [ -z "$file" ] || die "two files given" "pass one backup file"; file="$1"; shift ;;
  esac
done
[ -n "$file" ] || die "no backup file given" "usage: restore.sh [--drill] <store-YYYYMMDD.db>"
[ -f "$file" ] || die "backup file $file not found" "list the backups with: ls ~/hearthgauge-backups"

start="$(date +%s)"
counts="$("$PY" -I "$here/verify_backup.py" "$file")" || exit 1

if [ "$drill" = 1 ]; then
  scratch="$(mktemp -d "${TMPDIR:-/tmp}/hearthgauge-restore-drill.XXXXXX")"
  trap 'rm -rf "$scratch"' EXIT
  cp "$file" "$scratch/store.db"
  "$PY" -I "$here/verify_backup.py" "$scratch/store.db" >/dev/null || exit 1
  elapsed=$(( $(date +%s) - start ))
  echo "drill: ok rows=$counts seconds=$elapsed"
  [ "$elapsed" -le "${HEARTHGAUGE_DRILL_MAX_S:-600}" ] || die "the drill took ${elapsed}s, more than the 600 s target" "check the disk and the size of the backup"
  exit 0
fi

if [ "$(id -u)" != 0 ] && [ "${HEARTHGAUGE_ALLOW_NONROOT:-}" != 1 ]; then die "restore needs root" "run: sudo bash infra/backup/restore.sh $file"; fi
dir="$(dirname "$DB")"
[ -d "$dir" ] || die "$dir does not exist" "run this on the host, or set HEARTHGAUGE_DB"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
new="$DB.restore.$$"
trap 'rm -f "$new"' EXIT

echo "restore: stopping hearthgauge-api"
$SYSTEMCTL stop hearthgauge-api
cp "$file" "$new"
chmod 0600 "$new"
if [ "${HEARTHGAUGE_ALLOW_NONROOT:-}" != 1 ]; then chown ddoapi:ddoapi "$new"; fi
if [ -e "$DB" ]; then mv "$DB" "$DB.before-restore-$stamp"; fi
rm -f "$DB-wal" "$DB-shm"
mv "$new" "$DB"
echo "restore: starting hearthgauge-api"
if ! $SYSTEMCTL start hearthgauge-api; then
  die "hearthgauge-api did not start after the restore" "journalctl -u hearthgauge-api -n 100; the previous database is $DB.before-restore-$stamp"
fi
echo "restore: ok rows=$counts previous=$DB.before-restore-$stamp"
echo "restore: now run: bash infra/deploy.sh local --status  and delete the previous database file once healthy"
