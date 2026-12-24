# Maintaining Hearthgauge

A short hand-over for whoever keeps this running. Server details live in `infra/RUNBOOK.md`; read it before touching the host.

## Who to ask

- Owner and publisher: Kmilo06. Takedown and privacy requests arrive as a Discord direct message to Kmilo06 on Discord (no project email yet; when one exists, set `contact` in `web/config/site.json` to kind `email`, update `policy/policy.json` and the README, and rebuild).
- Code and data questions: open an issue in https://github.com/hearthgauge/hearthgauge (wrong number, bug or out-of-date data forms). Questions go to Discussions.
- Vulnerabilities: private reporting, see `SECURITY.md`.

## Refresh on a game update

1. Check the official release notes. Add the update to `data/game-updates.json` by hand (the ledger).
2. On a branch `refresh/builder-<sha7>` with a clean tree: `python3 tools/dataops/refresh.py --dry-run`, then `--latest` (or `--sha <40 hex>`). It stops at the first failing step with a `Fix:` line.
3. Read the report in `build/refresh/<sha7>/`. A refresh changes data only: it never refits the model, merges or deploys. If the numbers moved, the claim state falls back until a new check passes.
4. Open the pull request, let CI pass, merge. Full procedure: `tools/dataops/RUNBOOK-refresh.md`.

## Release

1. Merge to `main` with CI green (`python3 tools/run_tests.py --public --quick`, `python3 tools/public_scan.py tree .`).
2. Build the private server artifact and deploy it: `infra/RUNBOOK.md`, section Deploy.
3. Deploy the site (below). Check `/healthz`, `/v1/meta` and the home page.

## Deploy the site

The site is https://hearthgauge.app (Cloudflare Pages); it calls the API at https://api.hearthgauge.app. The addresses of the deployed copy come from the
`--site` file (`apiBase`, `repoUrl`, `turnstileSiteKey`), never from the repository.

```
export CLOUDFLARE_API_TOKEN_FILE=$HOME/.config/pages-token     # a file, mode 600, one line
bash web/scripts/deploy_pages.sh --project <pages-project> --branch staging --dry-run
bash web/scripts/deploy_pages.sh --project <pages-project> --branch staging
bash web/scripts/deploy_pages.sh --project <pages-project> --branch production --site <site-values.json>
```

It runs the build check, the catalogue check and the web tests first. Production refuses any unfilled `{{PLACEHOLDER}}`. Deploy to staging, look, then production.

## Roll back

- Server: `bash infra/deploy.sh <host> --rollback`. If a wrong number was already shared, also set read-only (`infra/RUNBOOK.md`).
- Site: in the Pages dashboard, open the project's deployments and roll back to the previous production deployment, or redeploy the previous commit with the script.
- Data: `tools/dataops/RUNBOOK-refresh.md`, section Roll back.

## Takedown or privacy request

Act first, discuss afterwards. Acknowledge within a few hours, remove the share or page at once (`infra/RUNBOOK.md`, section Takedown request), remove it from backups, answer the requester, and keep a three-line private note with no personal data. Requests never go through public issues: the issue chooser points to the direct message contact, Kmilo06 on Discord.

## Rules that stay

- Do not claim more than `validation/claims.json` allows for the current state.
- Keep the credit and link to DDO Builder on every report page and in the README.
- Never attach a real player's build file to an issue, a test or a commit.
