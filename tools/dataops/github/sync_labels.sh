#!/usr/bin/env bash
# Create or update the repository labels listed in labels.yml (needs the gh CLI, signed in with write access).
# Usage: sync_labels.sh [--dry-run] [owner/repo]
set -euo pipefail
dry=0
if [ "${1:-}" = "--dry-run" ]; then dry=1; shift; fi
repo="${1:-}"
here="$(cd "$(dirname "$0")" && pwd)"
name="" color="" desc=""
flush() {
  [ -z "$name" ] && return 0
  if [ "$dry" = 1 ]; then echo "label: $name #$color  $desc"; return 0; fi
  gh label create "$name" --color "$color" --description "$desc" ${repo:+--repo "$repo"} --force
}
while IFS= read -r line; do
  case "$line" in
    "- name: "*) flush; name="${line#- name: }"; color=""; desc="" ;;
    "  color: "*) color="$(echo "${line#  color: }" | tr -d '"')" ;;
    "  description: "*) desc="${line#  description: }" ;;
  esac
done < "$here/labels.yml"
flush
