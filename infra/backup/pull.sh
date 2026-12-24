#!/usr/bin/env bash
# Pull the shares-store backups to the operator machine and keep the newest 14 (run by the user timer hearthgauge-backup-pull.timer).
#
#   HEARTHGAUGE_BACKUP_HOST=ddobackup@<host> bash infra/backup/pull.sh
#
# The VPS side is limited by a forced command (infra/backup/install-backup-user.sh): this key can only run a READ-ONLY rsync of
# /var/lib/hearthgauge/backup. Only store-*.db, answers-*.db (player answers, tags removed) and counters-*.json are fetched. Every new store file is verified with verify_backup.py
# (integrity, tables, cache and handles empty); a file that fails is deleted and the run fails.
#
# First run: trust the host key once (ssh-keyscan -t ed25519 <host> >> ~/.ssh/known_hosts, check the fingerprint in the provider console);
# StrictHostKeyChecking=yes and the forced command mean a plain ssh cannot record it.
# Env: HEARTHGAUGE_BACKUP_HOST (required), HEARTHGAUGE_BACKUP_KEY (default ~/.ssh/hearthgauge-backup), HEARTHGAUGE_BACKUP_DEST (default ~/hearthgauge-backups),
#      HEARTHGAUGE_BACKUP_KEEP (default 14), HEARTHGAUGE_BACKUP_SRC (test hook: a local directory used instead of the host).
# Keep the destination out of any other backup, or cap its retention there at 14 days: a deleted share must leave every copy.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="${HEARTHGAUGE_BACKUP_DEST:-$HOME/hearthgauge-backups}"
KEEP="${HEARTHGAUGE_BACKUP_KEEP:-14}"
KEY="${HEARTHGAUGE_BACKUP_KEY:-$HOME/.ssh/hearthgauge-backup}"
PY="${HEARTHGAUGE_PYTHON:-python3}"
die() { echo "error: $1" >&2; echo "Fix: $2" >&2; exit 1; }

if [ -n "${HEARTHGAUGE_BACKUP_SRC:-}" ]; then src="${HEARTHGAUGE_BACKUP_SRC%/}/"; ssh_opts=(); else
  [ -n "${HEARTHGAUGE_BACKUP_HOST:-}" ] || die "HEARTHGAUGE_BACKUP_HOST is not set" "export HEARTHGAUGE_BACKUP_HOST=ddobackup@<host>"
  [ -r "$KEY" ] || die "ssh key $KEY not readable" "create it with: ssh-keygen -t ed25519 -f $KEY -N '' and install the public key on the host (infra/backup/install-backup-user.sh)"
  src="$HEARTHGAUGE_BACKUP_HOST:./"
  ssh_opts=(-e "ssh -i $KEY -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes")
fi
[[ "$KEEP" =~ ^[0-9]+$ ]] && [ "$KEEP" -ge 1 ] || die "bad HEARTHGAUGE_BACKUP_KEEP $KEEP" "use a number of 1 or more"

mkdir -p "$DEST"; chmod 700 "$DEST"
before="$(ls -1 "$DEST" 2>/dev/null | sort || true)"
rsync -rt --ignore-existing --chmod=F600 "${ssh_opts[@]}" --include='store-*.db' --include='answers-*.db' --include='counters-*.json' --exclude='*' "$src" "$DEST/" \
  || die "rsync failed" "check the key, the host name and that the host side was set up with install-backup-user.sh"
chmod 700 "$DEST"

bad=0
for f in "$DEST"/store-*.db; do
  [ -e "$f" ] || continue
  if ! printf '%s\n' "$before" | grep -qxF "$(basename "$f")"; then
    if ! "$PY" -I "$here/verify_backup.py" "$f" >/dev/null; then rm -f "$f"; bad=1; fi
  fi
done

# Retention: newest KEEP by file name (the date is in the name), for each kind.
for pat in 'store-*.db' 'answers-*.db' 'counters-*.json'; do
  # shellcheck disable=SC2012
  ls -1 "$DEST"/$pat 2>/dev/null | sort -r | tail -n +"$((KEEP + 1))" | while IFS= read -r old; do rm -f "$old"; echo "pull: removed $(basename "$old")"; done || true
done

newest="$(ls -1 "$DEST"/store-*.db 2>/dev/null | sort | tail -1 || true)"
[ -n "$newest" ] || die "no backup file in $DEST" "check that hearthgauge-backup.timer ran on the host (systemctl list-timers)"
echo "pull: newest $(basename "$newest"), $(ls -1 "$DEST"/store-*.db | wc -l) kept"
[ "$bad" = 0 ] || die "a pulled backup failed verification and was deleted" "run gateway/backup.py on the host again and re-run the pull"
