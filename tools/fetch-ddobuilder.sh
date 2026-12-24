#!/usr/bin/env bash
# Clone the DDO Builder data files (https://github.com/Maetrim/DDOBuilderV2) at the commit pinned in
# tools/ddobuilder.sha into $1 (a partial, sparse clone: only Output/DataFiles and Output/Example Builds).
# The data is never committed to this repository; hosts and CI fetch it from upstream.
# Usage: tools/fetch-ddobuilder.sh <dest-dir>
set -euo pipefail
dest="$1"
here="$(cd "$(dirname "$0")" && pwd)"
sha="$(tr -d ' \r\n' < "$here/ddobuilder.sha")"
if [ -f "$dest/.ddobuilder-sha" ] && [ "$(cat "$dest/.ddobuilder-sha")" = "$sha" ]; then
  exit 0
fi
tmp="$dest.tmp.$$"
rm -rf "$tmp"
git clone -q -c core.autocrlf=false --filter=blob:none --no-checkout https://github.com/Maetrim/DDOBuilderV2.git "$tmp"
# Same patterns as the local clone (git -C data/ddobuilder sparse-checkout list).
git -C "$tmp" sparse-checkout set --no-cone '/Output/DataFiles/*.xml' '/Output/DataFiles/Classes/' \
  '/Output/DataFiles/Races/' '/Output/DataFiles/EnhancementTrees/' '/Output/DataFiles/FiligreeSets/' \
  '/Output/DataFiles/Augments/' '/Output/DataFiles/Items/' '/Output/Example Builds/'
git -C "$tmp" -c advice.detachedHead=false checkout -q "$sha"
echo "$sha" > "$tmp/.ddobuilder-sha"
rm -rf "$dest"
mv "$tmp" "$dest"
echo "ddobuilder data at $sha in $dest"
