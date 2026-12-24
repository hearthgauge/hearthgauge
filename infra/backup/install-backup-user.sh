#!/usr/bin/env bash
# Host side of the backup pull: a dedicated login `ddobackup` whose only power is a READ-ONLY rsync of /var/lib/hearthgauge/backup.
#
#   sudo bash infra/backup/install-backup-user.sh <public-key-file> [--dry-run]
#
# Creates the user, a sudoers drop-in that allows exactly `rrsync -ro /var/lib/hearthgauge/backup`, and an authorized_keys line with
# `restrict` and a forced command, so the key cannot open a shell, forward ports or read anything else. It also adds an sshd drop-in
# (/etc/ssh/sshd_config.d/20-ddobackup.conf: `AllowUsers ddobackup`, which adds to the `AllowUsers ops` of cloud-init), checks it with
# `sshd -t` and reloads ssh; without it sshd refuses the login before the forced command runs. The private key stays on the
# operator machine; only the public key goes in the file you pass. Re-running replaces the key. Needs the rsync package (rrsync).
set -euo pipefail

die() { echo "error: $1" >&2; echo "Fix: $2" >&2; exit 1; }
pub=""; dry=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry=1; shift ;;
    -h|--help) sed -n 2,9p "$0"; exit 0 ;;
    -*) die "unknown option $1" "use <public-key-file> [--dry-run]" ;;
    *) pub="$1"; shift ;;
  esac
done
[ -r "$pub" ] || die "public key file ${pub:-<none>} not readable" "pass the .pub file of the backup key (ssh-keygen -t ed25519 -f ~/.ssh/hearthgauge-backup)"
key="$(head -1 "$pub")"
[[ "$key" =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+(\ .*)?$ ]] || die "$pub is not a single ssh-ed25519 public key" "generate an ed25519 key and pass its .pub file"
rrsync=/usr/bin/rrsync
forced="sudo -n $rrsync -ro /var/lib/hearthgauge/backup"
line="restrict,command=\"$forced\" $key"
sudoers="Defaults:ddobackup env_keep += \"SSH_ORIGINAL_COMMAND\"
ddobackup ALL=(root) NOPASSWD: $rrsync -ro /var/lib/hearthgauge/backup"
sshd_conf="AllowUsers ddobackup"

if [ "$dry" = 1 ]; then
  echo "+ useradd --create-home --shell /bin/sh ddobackup"
  echo "+ /etc/sudoers.d/hearthgauge-backup:"; echo "$sudoers"
  echo "+ /etc/ssh/sshd_config.d/20-ddobackup.conf:"; echo "$sshd_conf"
  echo "+ sshd -t, then reload ssh"
  echo "+ <home of ddobackup>/.ssh/authorized_keys:"
  echo "$line"
  exit 0
fi
[ "$(id -u)" = 0 ] || die "must run as root" "sudo bash infra/backup/install-backup-user.sh $pub"
[ -x "$rrsync" ] || die "$rrsync not found" "apt-get install rsync"
getent passwd ddobackup >/dev/null 2>&1 || useradd --create-home --shell /bin/sh ddobackup
home="$(getent passwd ddobackup | cut -d: -f6)"
install -d -o ddobackup -g ddobackup -m 0700 "$home/.ssh"
printf '%s\n' "$line" > "$home/.ssh/authorized_keys"
chown ddobackup:ddobackup "$home/.ssh/authorized_keys"; chmod 0600 "$home/.ssh/authorized_keys"
tmp="$(mktemp)"; printf '%s\n' "$sudoers" > "$tmp"
visudo -cf "$tmp" >/dev/null || { rm -f "$tmp"; die "the sudoers drop-in is invalid" "report this: it is generated, not typed"; }
install -m 0440 -o root -g root "$tmp" /etc/sudoers.d/hearthgauge-backup; rm -f "$tmp"
conf=/etc/ssh/sshd_config.d/20-ddobackup.conf
if [ -d /etc/ssh/sshd_config.d ]; then
  prev=""; [ ! -f "$conf" ] || prev="$(cat "$conf")"
  printf '%s\n' "$sshd_conf" > "$conf"; chmod 0644 "$conf"
  if ! sshd -t; then
    if [ -n "$prev" ]; then printf '%s\n' "$prev" > "$conf"; else rm -f "$conf"; fi
    die "sshd rejects the drop-in $conf" "check /etc/ssh/sshd_config.d and that sshd_config has an Include line for it"
  fi
  systemctl reload ssh 2>/dev/null || systemctl reload sshd || die "could not reload ssh" "run: sudo systemctl reload ssh"
else
  die "/etc/ssh/sshd_config.d does not exist" "add AllowUsers ddobackup to sshd_config by hand, run sshd -t and reload ssh"
fi
echo "ok: ddobackup can only run a read-only rsync of /var/lib/hearthgauge/backup"
echo "test from the operator machine: HEARTHGAUGE_BACKUP_HOST=ddobackup@<host> bash infra/backup/pull.sh"
