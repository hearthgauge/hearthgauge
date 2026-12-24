#!/usr/bin/env bash
# Deploy the static site (web/) to Cloudflare Pages (FRONTEND-22).
#
#   CLOUDFLARE_API_TOKEN_FILE=/path/to/token bash web/scripts/deploy_pages.sh \
#       --project <pages-project> --branch staging|production [--dry-run] [--dir web] [--site site-values.json]
#
# --branch staging     deploys as the preview branch "staging" (PAGES_STAGING_BRANCH, default staging); placeholders are allowed.
# --branch production  deploys to the project's production branch (PAGES_PRODUCTION_BRANCH, default main); refuses any
#                      unfilled {{PLACEHOLDER}} in the pages, _headers, _redirects or config/site.json, and a turnstileSiteKey that is empty,
#                      "off", or not a real key (real keys start with 0x; Cloudflare's public test keys 1x, 2x and 3x always pass or fail
#                      and protect nothing). The script says which Pages branch it uses: a deploy to any other branch of the project is a
#                      preview, not the live site; the project's production branch is in the dashboard (Workers & Pages > project > Settings >
#                      Builds > Production branch) or `production_branch` in GET /accounts/<id>/pages/projects/<project>.
# --dry-run            prints the steps and runs nothing but the read-only checks of the arguments, the token file, wrangler (only `--version`),
#                      the site key and the placeholders. Nothing is deployed.
# --dir DIR            the folder to assemble the site from (default web/ of this repository).
# --site FILE          the values of the deployed site (apiBase, repoUrl, turnstileSiteKey: web/scripts/build_pages.py --site), written into the
#                      assembled copy only. The repository keeps them empty; without them the deployed page has no service to call.
#
# What is sent is not DIR itself but an assembled copy of its public files in a private temporary folder (removed on exit): everything
# of DIR except scripts/ (the build and deploy scripts), the *.md files (README, PRODUCT, DESIGN) and any dotfile or dot folder.
# --dry-run assembles it too and lists what would be sent and what was left out.
#
# wrangler: the WRANGLER variable if set (a command, e.g. WRANGLER='npx --no-install wrangler'), else `wrangler` when it is in PATH, else
# `npx --no-install wrangler` (a wrangler installed in node_modules; nothing is downloaded). It is checked in step 1, also in --dry-run.
#
# The token is read from the file named by CLOUDFLARE_API_TOKEN_FILE (mode 600 or stricter) and handed to wrangler through its
# environment only: never on a command line, never printed. CLOUDFLARE_ACCOUNT_ID is passed through when set.
# (src/*.js and config/policy.json hold {{NAME}}-style placeholders on purpose: the browser fills them from config/site.json.)
# Steps: 1 arguments and token file, 2 assemble the public files and refuse placeholders (production), 3 build_pages.py --check, 4 catalogue check,
# 5 node tests, 6 wrangler pages deploy of the assembled folder. Exit 0 done, 1 a check failed, 2 bad usage. Every failure ends with a "Fix:" line.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PROJECT="" BRANCH="" DRY=0 DIR="$ROOT/web" SITE=""

die() { printf '%s\nFix: %s\n' "$1" "$2" >&2; exit "${3:-1}"; }
step() { printf 'step %s: %s\n' "$1" "$2"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --project) [ $# -ge 2 ] || die "--project needs a value" "pass the Pages project name" 2; PROJECT="$2"; shift 2 ;;
    --branch)  [ $# -ge 2 ] || die "--branch needs a value" "pass staging or production" 2; BRANCH="$2"; shift 2 ;;
    --dir)     [ $# -ge 2 ] || die "--dir needs a value" "pass the folder to deploy" 2; DIR="$2"; shift 2 ;;
    --site)    [ $# -ge 2 ] || die "--site needs a value" "pass the JSON file with the values of the deployed site" 2; SITE="$2"; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    -h|--help) sed -n '2,38p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) die "unknown argument: $1" "see --help" 2 ;;
  esac
done

[ -n "$PROJECT" ] || die "no project" "pass --project <pages-project>" 2
printf '%s' "$PROJECT" | grep -Eq '^[a-z0-9][a-z0-9-]{0,57}$' || die "bad project name: $PROJECT" "lower case letters, digits and dashes only" 2
case "$BRANCH" in
  staging)    TARGET_BRANCH="${PAGES_STAGING_BRANCH:-staging}" ;;
  production) TARGET_BRANCH="${PAGES_PRODUCTION_BRANCH:-main}" ;;
  *) die "branch must be staging or production, got: ${BRANCH:-nothing}" "pass --branch staging or --branch production" 2 ;;
esac
printf '%s' "$TARGET_BRANCH" | grep -Eq '^[A-Za-z0-9._/-]{1,60}$' || die "bad branch name: $TARGET_BRANCH" "letters, digits and . _ / - only" 2
[ -d "$DIR" ] || die "no such folder: $DIR" "pass --dir with the folder to deploy" 2

# ---- 1 token file
step 1 "arguments and token file (project=$PROJECT, $BRANCH -> pages branch $TARGET_BRANCH, folder=$DIR)"
TOKEN_FILE="${CLOUDFLARE_API_TOKEN_FILE:-}"
[ -n "$TOKEN_FILE" ] || die "CLOUDFLARE_API_TOKEN_FILE is not set" "export CLOUDFLARE_API_TOKEN_FILE=<path of a file that holds the Pages token>"
[ -f "$TOKEN_FILE" ] || die "token file not found: $TOKEN_FILE" "create it (mode 600) with the Pages-scoped token on one line"
mode="$(stat -c '%a' "$TOKEN_FILE")"
[ $(( 8#$mode & 8#077 )) -eq 0 ] || die "token file is readable by others (mode $mode)" "chmod 600 $TOKEN_FILE"
[ -s "$TOKEN_FILE" ] || die "token file is empty: $TOKEN_FILE" "put the token in it"
if [ -n "${WRANGLER:-}" ]; then WR_CMD="$WRANGLER"
elif command -v wrangler >/dev/null 2>&1; then WR_CMD="wrangler"
else WR_CMD="npx --no-install wrangler"; fi
read -r -a WR <<<"$WR_CMD"
command -v "${WR[0]}" >/dev/null 2>&1 || die "wrangler is not available: ${WR[0]} not found (command: $WR_CMD)" "install wrangler (npm install wrangler in this repository, then WRANGLER='npx --no-install wrangler'), or set WRANGLER to a working command"
"${WR[@]}" --version >/dev/null 2>&1 </dev/null || die "wrangler does not run: $WR_CMD --version failed" "install it (npm install wrangler, or npm install -g wrangler) or set WRANGLER to a working command"
echo "  wrangler: $WR_CMD"
if [ "$BRANCH" = production ]; then
  echo "  Pages branch: $TARGET_BRANCH (production maps to PAGES_PRODUCTION_BRANCH, default main). It must be the PRODUCTION branch of project $PROJECT, else this is only a preview:"
  echo "  check Workers & Pages > $PROJECT > Settings > Builds > Production branch (API: production_branch). A different name: PAGES_PRODUCTION_BRANCH=<name>"
fi

# ---- 2 the public files, then placeholders (read-only on DIR, so it also runs in a dry run)
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
step 2 "assemble the public files of $DIR (no scripts/, no *.md, no dotfiles)"
( cd "$DIR" && find . -type f ! -path './scripts/*' ! -name '*.md' ! -path '*/.*' -print0 | sort -z | tar --null -T - -cf - ) | tar -C "$STAGE" -xf -
SENT="$(cd "$STAGE" && find . -type f | wc -l)"
LEFT="$( (cd "$DIR" && find . -type f \( -path './scripts/*' -o -name '*.md' -o -path '*/.*' \) | sort) | tr '\n' ' ')"
echo "  $SENT files assembled; left out: ${LEFT:-nothing}"
[ -f "$STAGE/index.html" ] || die "no index.html in $DIR" "pass --dir with the built site (python3 web/scripts/build_pages.py)"
if [ -n "$SITE" ]; then
  [ -f "$SITE" ] || die "no such file: $SITE" "pass --site with the JSON file of the deployed site"
  python3 "$ROOT/web/scripts/build_pages.py" --site "$SITE" --out "$STAGE" || die "the site values were refused" "read the line above and correct $SITE"
elif [ "$BRANCH" = production ] && [ "$DIR" = "$ROOT/web" ]; then
  die "production needs --site" "web/config/site.json keeps apiBase and turnstileSiteKey empty: pass --site <file> with the values of the live site"
fi
if [ "$BRANCH" = production ]; then
  echo "  check the Turnstile site key of the assembled site (production)"
  key="$(python3 -I -c 'import json,sys; v=json.load(open(sys.argv[1], encoding="utf-8")).get("turnstileSiteKey"); print(v if isinstance(v, str) else "")' "$STAGE/config/site.json" 2>/dev/null || true)"
  case "$key" in
    "")  die "turnstileSiteKey is empty" "put the real Turnstile site key (starts with 0x) in the --site file: the page cannot pass the challenge without it" ;;
    off) die "turnstileSiteKey is off" "production needs the real Turnstile site key (starts with 0x); off is for staging only" ;;
    [123]x*) die "turnstileSiteKey is a Cloudflare test key (${key:0:3}...)" "use the key of a real widget for the production hostname (starts with 0x); test keys protect nothing" ;;
  esac
  printf '%s' "$key" | grep -Eq '^0x[A-Za-z0-9_-]{16,}$' || die "turnstileSiteKey does not look like a Turnstile site key" "a real key starts with 0x followed by 16 or more letters and digits; copy it from the widget in the Cloudflare dashboard"
  echo "  site key looks real (0x...)"
  echo "  refuse unfilled placeholders in the assembled folder (production)"
  hits="$(cd "$STAGE" && { find . -type f \( -name '*.html' -o -name '_headers' -o -name '_redirects' \) ; [ -f config/site.json ] && echo ./config/site.json; } \
          | sort | xargs -r grep -noE '\{\{[A-Z_]+\}\}' || true)"
  if [ -n "$hits" ]; then
    printf '%s\n' "$hits" | head -20 >&2
    die "unfilled placeholders found" "set the real values in web/config/site.json, run python3 web/scripts/build_pages.py, and retry"
  fi
  echo "  none found"
else
  echo "  placeholders are allowed for staging (skipped)"
fi

# ---- 3 to 6
steps=(
  "3|build check|python3 web/scripts/build_pages.py --check"
  "4|catalogue check|python3 (read-only comparison of data/i18n/catalogue.en.json with web/src/i18n/catalogue.en.json, same rule as sync_catalogue.py)"
  "5|node tests|node --test tests/web/*.test.mjs"
  "6|deploy|wrangler pages deploy <the assembled folder> --project-name $PROJECT --branch $TARGET_BRANCH   (token from \$CLOUDFLARE_API_TOKEN_FILE, passed by environment; wrangler = $WR_CMD)"
)
if [ "$DRY" = 1 ]; then
  for s in "${steps[@]}"; do IFS='|' read -r n what cmd <<<"$s"; step "$n" "$what: $cmd"; done
  echo "dry run: nothing was run or deployed."
  exit 0
fi

cd "$ROOT"
step 3 "build check"
python3 web/scripts/build_pages.py --check || die "the generated pages are out of date" "run python3 web/scripts/build_pages.py and commit the result"

step 4 "catalogue check"
python3 - <<'PY' || die "web/src/i18n/catalogue.en.json is out of date" "run python3 web/scripts/sync_catalogue.py and commit the result"
import json, sys
eng = json.load(open("data/i18n/catalogue.en.json", encoding="utf-8"))
web = json.load(open("web/src/i18n/catalogue.en.json", encoding="utf-8"))
only = {k: v for k, v in web["messages"].items() if k not in eng["messages"]}
ok = web["messages"] == {**eng["messages"], **only} and web["schema"] == eng["schema"]
sys.exit(0 if ok else 1)
PY

step 5 "node tests"
# Only the tests whose imports exist: the public export drops the maintainers' notes folder and the French prototype folder, which three tests import (see tools/public/denylist.txt).
web_tests=()
for t in tests/web/*.test.mjs; do
  ok=1
  for need in $(grep -oE "\.\./\.\./(research|app)/[A-Za-z0-9_./-]+" "$t" | sed 's#^\.\./\.\./##' | sort -u); do
    [ -e "$need" ] || { ok=0; echo "  skipped $t (needs $need, not in this tree)"; break; }
  done
  [ "$ok" = 1 ] && web_tests+=("$t")
done
[ "${#web_tests[@]}" -gt 0 ] || die "no web test found in tests/web" "restore tests/web/*.test.mjs"
node --test "${web_tests[@]}" || die "the web tests failed" "fix the failing test before deploying"

step 6 "deploy"
CLOUDFLARE_API_TOKEN="$(tr -d '\r\n' < "$TOKEN_FILE")" "${WR[@]}" pages deploy "$STAGE" --project-name "$PROJECT" --branch "$TARGET_BRANCH" \
  || die "wrangler failed" "read its message above; nothing is half-deployed, run again or roll back in the Pages dashboard"
echo "deployed $PROJECT ($BRANCH, Pages branch $TARGET_BRANCH). Check the page, then see MAINTAINING.md for rollback."
[ "$BRANCH" != production ] || echo "It is the live site only if $TARGET_BRANCH is the production branch of $PROJECT: check Settings > Builds > Production branch, and that the deployment is listed under Production."
