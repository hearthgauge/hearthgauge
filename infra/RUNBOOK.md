# Runbook

One page for the owner and the co-maintainer. The product is Hearthgauge (slug `hearthgauge`). Placeholders stay as they are until the owner fills them: `{{PUBLISHER}}`, `{{TAKEDOWN_CONTACT}}` (where removal requests arrive: a Discord direct message to Kmilo06 for now).
Server paths: releases in `/srv/hearthgauge/releases/<id>`, live one is `/srv/hearthgauge/current`, store in `/var/lib/hearthgauge/store.db`, backups in `/var/lib/hearthgauge/backup`, flags in `/etc/hearthgauge/flags/`. Run server commands as the `ops` login with `sudo`. `deploy.sh` and the backup scripts run from a checkout of this repository (`<host>` below is the `ssh:ops@<host>` target or a name in `infra/targets.env`).

## First look

| What | Command |
|---|---|
| State of the service | `bash infra/deploy.sh <host> --status` (current and previous release, API state, health, queue depth, last job age) |
| Units | `systemctl status hearthgauge-api hearthgauge-worker@1 hearthgauge-worker@2 cloudflared` |
| Logs (7 days, no personal data) | `journalctl -u hearthgauge-api -u 'hearthgauge-worker@*' -n 100` |
| Whole node audit | `sudo bash infra/check-node.sh` (every line PASS) |

## Deploy

1. Build the private artifact on your machine, outside any git folder, from a clean checkout at the commit you ship: `python3 infra/build_artifact.py --cache-from data/cache` (default output `~/hearthgauge-releases/`, never upload it anywhere public). The build refuses a tree with uncommitted or untracked files (the tarball packs the working tree, the release id names HEAD only); `--allow-dirty` builds anyway and writes `"dirty": true` in `RELEASE.json`. `data/cache` is derived and gitignored, so a fresh checkout has none: take it from a checkout where the engine ran (`--cache-from <that checkout>/data/cache`), or build it from the DDO Builder XML at the commit pinned in `tools/ddobuilder.sha` with `--ddobuilder-dir <XML checkout>` (the cache is built in a scratch copy; add `--fetch` to clone the pinned XML).
2. `bash infra/deploy.sh <host> ~/hearthgauge-releases/hearthgauge-<release-id>.tar.gz`. It checks the sha256 and the tree, runs the worker self-check, flips the `current` symlink atomically, restarts the API first and then each worker (the API is sent SIGHUP instead of a restart only when `gateway/` and `service/` are unchanged AND neither its unit file nor `gateway.env` is newer than the running process: SIGHUP re-reads `RELEASE.json` only), and checks `/healthz` and `/v1/meta` report the new id. Expect a few seconds of 502 or 503, and about 20 s more after each worker restart: a worker computes the public sample builds before its first job (`worker_warm` in its log, `HEARTHGAUGE_WARMUP_S`, 0 turns it off); the other worker serves meanwhile, and the health check of the deploy (30 tries, 2 s apart) waits for it.
3. If the health check fails the script flips back by itself, restarts, and exits 1: the site is back on the old release. Read the `Fix:` line, then `journalctl`.
4. The last three releases stay on disk.
5. First deploy over a release older than 2026-12-24: run `sudo bash infra/provision.sh --role prod` before the deploy (with the same variables as the first time). It adds the `answers_key` secret and the current units (answers backup, worker warm-up); `deploy.sh` alone never installs units and warns when the key is missing. Rolling back to such a release leaves queued `.lvl.job` files that its workers do not read: they are gone at the next reboot.

## Roll back

`bash infra/deploy.sh <host> --rollback` flips to `previous` and restarts. It also checks health, and returns to where it was if the old release is unhealthy too. Use it for a bad release or wrong numbers; if a wrong number was already shared, also set read-only (below).

## Read-only and kill switch

Flags are empty files; the gateway checks them on every request.

| Goal | Command (on the host) | Effect |
|---|---|---|
| Pause calculations | `sudo touch /etc/hearthgauge/flags/read_only` | POST routes answer 503 `read_only`; saved reports and shared links still work |
| Close new short links only | `sudo touch /etc/hearthgauge/flags/links_closed` | `POST /v1/links` answers 503 `busy`; links already made still open and can be deleted |
| Cache hits only (spike) | `sudo touch /etc/hearthgauge/flags/cache_only` | misses answer 503 `busy` |
| Back to normal | `sudo rm -f /etc/hearthgauge/flags/read_only /etc/hearthgauge/flags/cache_only` | |
| Kill switch | `sudo touch /etc/hearthgauge/flags/kill && sudo systemctl stop hearthgauge-worker@1 hearthgauge-worker@2` | every route but `/healthz` answers 503 `stopped` |
| Kill switch off | `sudo rm -f /etc/hearthgauge/flags/kill && sudo systemctl start hearthgauge-worker@1 hearthgauge-worker@2` | |
| Full stop and wipe | kill switch, then `sudo systemctl stop hearthgauge-api cloudflared`, then wipe the store: `sudo -u ddoapi python3 -I -c "import sqlite3; c=sqlite3.connect('/var/lib/hearthgauge/store.db'); c.executescript('PRAGMA secure_delete=ON; DELETE FROM results; DELETE FROM links; DELETE FROM cache; DELETE FROM handles; VACUUM;')"`, delete the backups on the host (`sudo rm -f /var/lib/hearthgauge/backup/store-* /var/lib/hearthgauge/backup/.store-tmp-*`) and on your machine (`rm -f ~/hearthgauge-backups/store-*`), then remove the DNS record and publish a maintenance page |

Never disable Turnstile to help a spike. The daily CPU budget breaker trips by itself and resets at 00:00 UTC.

## Takedown request: remove within 24 hours

A request arrives as a direct message to `{{TAKEDOWN_CONTACT}}` (a share link, a page, or the whole tool). Act first, discuss afterwards.

1. Acknowledge within a few hours. Note the request time and the link or ids; the share id is the part after `/r/` in a shared link, a short link id the part after `/bench?l=` (remove it with `--link <id>` in the command of step 2; check `/v1/links/<id>` answers 404).
2. Remove a share at once: `sudo -u ddoapi bash -c 'set -a; [ -r /etc/hearthgauge/python.env ] && . /etc/hearthgauge/python.env; HEARTHGAUGE_DB=/var/lib/hearthgauge/store.db exec "${PYTHON_BIN:-/usr/bin/python3.11}" -I /srv/hearthgauge/current/gateway/purge.py --share <share-id>'` (`PYTHON_BIN` comes from `/etc/hearthgauge/python.env` as in the units; several `--share` allowed; add `--with-source` to also remove the source report and its cache rows; `--handle <id>` for a result that was not shared). It prints one JSON line and exits 1 if an id was not found. To pause first, run the `read_only` flag command above as root; the purge login cannot write the flags directory. The link answers 404 afterwards, at most 5 minutes later because of the edge cache.
3. Check: `curl -s -o /dev/null -w '%{http_code}\n' https://<api hostname>/v1/results/<share-id>` returns 404.
4. Remove it from backups: `sudo rm -f /var/lib/hearthgauge/backup/store-* /var/lib/hearthgauge/backup/.store-tmp-*` (a killed backup leaves a `.store-tmp-<pid>.db` that still holds uploads; the next run and the unit's `ExecStartPost` delete it too), `sudo systemctl start hearthgauge-backup`, and on your machine `rm -f ~/hearthgauge-backups/store-*` then `bash infra/backup/pull.sh`. Do the same for any other copy you made.
5. If the request is about the whole tool, a page or a data file rather than a share: `touch /etc/hearthgauge/flags/read_only` now, then decide; the kill switch and the full wipe above are available. Removing a file from the site means a new deploy (step "Deploy") or a Pages deploy.
6. Answer the requester, write three lines in a private incident note (date, what was removed, follow-up). Keep no personal data in it.

## Player answers

Players answer short questions on the site (`POST /v1/answers`, `DELETE /v1/answers/<id>`). The answers live in `/var/lib/hearthgauge/answers.db`, a file of its own
(never the shares store). The route is open only when all three hold: no flag file `answers_closed`, the `answers_key` secret exists, and the release carries
`web/config/questions.json`. `GET /v1/meta` says `"answers": "open"` or `"closed"`.

| Goal | Command (on the host) |
|---|---|
| Close the route (it alone; shares and the rest keep working, a player can still delete an answer) | `sudo touch /etc/hearthgauge/flags/answers_closed` |
| Open it again | `sudo rm -f /etc/hearthgauge/flags/answers_closed` |
| Read the new answers (the review tool runs this over SSH; JSON lines, nothing else) | `ssh <host> "sudo -u ddoapi /usr/bin/python3 -I /srv/hearthgauge/current/gateway/answers_export.py --since 2026-12-01"` (`--db PATH` for a restored copy; exit 78 when no answer was ever stored) |
| Remove answers by id (the row and the older answers it replaced are erased) | `sudo -u ddoapi bash -c 'set -a; [ -r /etc/hearthgauge/python.env ] && . /etc/hearthgauge/python.env; exec "${PYTHON_BIN:-/usr/bin/python3.11}" -I /srv/hearthgauge/current/gateway/purge.py --answer <a_id>'` |
| Remove every answer and report of a nickname (any case, replaced ones too) | the same command with `--nick <name>` |
| Counters | `curl -s http://127.0.0.1:8081/metrics.json` on the host: `answers` has `state`, `rows` and the daily counters (numbers only) |

Facts to know:

* Limits (override with `HEARTHGAUGE_LIMIT_<NAME>` in `gateway.env`): `ANSWERS_PER_HOUR` 30 per visitor (`ANSWERS_PER_HOUR_DEGRADED` 6 on a degraded pass), `ANSWERS_PER_DAY` 5000 for the whole
  service, `ANSWERS_DELETE_PER_HOUR` 30, `ANSWERS_ROWS` 100000, `ANSWERS_DB_BYTES` 256 MiB. Over the daily total or a cap the route answers 503 `busy`; the file never grows past its size cap.
* The visitor tag is a keyed hash (secret `answers_key`) kept with the answer for 90 days, then erased by the daily purge (`hearthgauge-purge`). Rotating `answers_key` only means that a visitor may
  answer a question a second time. Backups (`answers-YYYYMMDD.db`, same schedule and retention as the store) are written with the tags and delete code hashes already blanked.
* A fault in `answers.db` (disk full, locked, unreadable) makes `POST /v1/answers` answer 500 or 503 and is logged as `answers_db_error` with the exception class only; shares, reports and `/healthz` do not
  depend on that file. To empty it completely: close the route, stop `hearthgauge-api`, delete `answers.db*` and the `answers-*` backups on the host and on your machine, start the API.
* First deploy on a host provisioned before this feature: run `sudo bash infra/provision.sh --role prod` once (it only adds the missing `answers_key` secret), because the API unit loads it.

## Restore from backup

Backups hold shares, short links, tombstones and counters only, written nightly at 03:15 UTC; the host keeps 3, your machine keeps 14 in `~/hearthgauge-backups`.

- Rehearse (anywhere, touches nothing, run it every three months): `bash infra/backup/restore.sh --drill ~/hearthgauge-backups/store-<date>.db` prints `drill: ok rows=...` with `cache` and `handles` at 0.
- Real restore: copy the chosen file to the host, then `sudo bash infra/backup/restore.sh /path/store-<date>.db`. It checks the file, stops the API, swaps the database, starts the API. The replaced database stays as `store.db.before-restore-<time>`: delete it once healthy, and within 24 hours (it may hold uploads that were never shared). Then `deploy.sh <host> --status`.
- New server: `infra/provision.sh`, then a deploy, then the restore, then point the tunnel (reuse the same credentials).
- One-time pull setup: `ssh-keygen -t ed25519 -f ~/.ssh/hearthgauge-backup -N ''`, then on the host `sudo bash infra/backup/install-backup-user.sh <that .pub file>` (it also allows the login in sshd with a drop-in, `AllowUsers ddobackup`, checks `sshd -t` and reloads ssh), then trust the host key once: `ssh-keyscan -t ed25519 <host> >> ~/.ssh/known_hosts` and compare `ssh-keygen -lf` of that line with the fingerprint in the provider console, then set `HEARTHGAUGE_BACKUP_HOST=ddobackup@<host>` in `~/.config/hearthgauge/backup.env` and enable the user units in `infra/operator/`.

## Alerts

`infra/monitor/check_uptime.py` runs every 10 minutes from your machine (not the server): the public `/healthz` must answer ok, and the newest backup must be under 30 hours old. It sends one alert at the second failure in a row and one message when it recovers; the channel is `infra/monitor/alert.sh` (webhook in `~/.config/hearthgauge/alert.env`, mode 0600). When an alert arrives: `--status`, then `journalctl`, then roll back if a deploy happened in the last hour.

## Data refresh

By hand: follow `tools/dataops/RUNBOOK-refresh.md` on a branch; review the report it writes. By itself: the data cycle below.

1. After the merge, build the artifact (step 1 of Deploy) from the merged commit and deploy it. A data release uses the same path and the same rollback.
2. `/v1/meta` shows the new `data_version`; the site banner for stale data clears by itself.

## Data cycle (unattended, `tools/dataops/cycle.py`)

What it does by itself, on a timer on a machine of yours: look for a new DDO Builder commit (`git ls-remote` against the pin of `data/DATA-VERSION.json`) and for new,
removed or changed ddobuildhub builds; if something moved, run the refresh in a fresh git worktree with its own copy of the data, regenerate the library figures,
the library export and the pages, run the tests, commit on `data/<date>-<sha7>`, build the artifact, deploy it to a private STAGING copy of this stack
(`tools/dataops/staging.py`: the real `infra/deploy.sh local` with a fake systemctl that starts the real gateway and worker on 127.0.0.1) and probe it.
It never merges, never pushes, never deploys to production unless `promote` is `"auto"`, and never touches the VM except through `crun`. Heavy steps (refresh, digests, figures, public suite) go through `crun` with `host: "auto"`, on a private copy of the data that the job proves it reads (`cycle_data.py`), and what comes back is checked by checksum. A data release (the digest golden is behind the data) continues and says so; an engine defect (the engine moves on the old data) stops and alerts. Details: `tools/dataops/RUNBOOK-refresh.md`.

What you do once:

1. Write `~/.config/hearthgauge/cycle.json` (every key is optional, `cycle.py` lists them in `DEFAULTS`). Paths and switches only, no secret. Start with `{"promote": "ask"}`.
2. Put the alert webhook in `~/.config/hearthgauge/alert.env` (mode 0600), as for the uptime check. Without it the alert line is printed and logged, nothing is sent.
3. For production, set `production.target` (`ssh:user@host` or a name of `infra/targets.env`), `production.url` (the public gateway `/healthz` host, for the probe after the deployment) and `production.pages_project`, and keep `CLOUDFLARE_API_TOKEN_FILE` in the environment of whoever runs `promote`.
4. `python3 tools/dataops/cycle.py install-timer --print`, read it, save the two blocks under `~/.config/systemd/user/`, `systemctl --user enable --now hearthgauge-cycle.timer`, `loginctl enable-linger $USER`.

What happens by itself: one alert line on success (what changed, branch, release) or on failure (step and its `Fix:`). A failed upstream change is tried 3 times (10 min, then 1 h apart),
alerted at the first failure and at the give-up, then left alone until the upstream moves; `cycle.py run --force` tries again. A second cycle never runs next to the first (flock; a lock left by a dead process is
recognised and said). Gear sets and rankings are only flagged as due in the alert and the commit message: they take hours.

What you do on each alert OK: read the branch (`git log data/...`), the refresh report in the run folder, then merge the branch by hand and run `python3 tools/dataops/cycle.py promote`
(or let `promote = "auto"` do the production deployment, health check, probe and rollback itself). The cycle never merges.

Roll back: staging and production both use `infra/deploy.sh <target> --rollback`. A release that fails the probe on staging is rolled back by the cycle and the old release is probed again (`rollback_proof` in `cycle.py status`).
`python3 tools/dataops/cycle.py status` shows the last run, its steps with durations and logs, the lock, the failure memory and the staging release. Files live under `work_dir` (default `~/.local/state/hearthgauge-cycle`): `state/`, `worktrees/`, `artifacts/`, `staging/`.
Remove an old staging with `python3 tools/dataops/staging.py down --root <path>` (it refuses any folder that is not a staging root).

## Go public

The only step that opens the site is "Open the site" (8). Everything before it changes nothing a visitor can see. Hostnames below are the production ones; `OP` is your machine (checkout at the commit to ship, `wrangler`, token file, ssh), `VM` is the host. Never run `provision.sh` with `TUNNEL_ID` or `API_HOSTNAME` on this host: the tunnel config may serve other hostnames, `provision.sh` now keeps an existing `/etc/cloudflared/config.yml` and says so, and `tunnel_ingress.py` (step 4) does the addition.

Once, on OP: `export HOST=ssh:ops@<vm ip>` (or a name of `infra/targets.env`), `export CLOUDFLARE_API_TOKEN_FILE=~/.config/hearthgauge/cf-token` (mode 600, Pages scope), `export CLOUDFLARE_ACCOUNT_ID=<id>`, `export WRANGLER='npx --no-install wrangler'` (after `npm install wrangler` in the checkout; the machine has no global wrangler), and write `~/golive/site-values.json`: `{"siteUrl":"https://hearthgauge.app","apiBase":"https://api.hearthgauge.app","turnstileSiteKey":"0x..."}` (no slash at the end; only `siteUrl`, `apiBase`, `repoUrl`, `turnstileSiteKey`, `contactEmail` are accepted).

| # | Step | Command or action | Undo |
|---|---|---|---|
| 1 | Turnstile widget | Cloudflare dashboard, Turnstile: a widget for hostname `hearthgauge.app` (add `hearthgauge.pages.dev` only to test there). The public site key goes in `site-values.json` (it must start with `0x`; the 1x/2x/3x test keys are refused). The secret goes to the host in step 3 and nowhere else. | delete the widget |
| 2 | DNS record of the tunnel | Dashboard, DNS: CNAME `api` to `<tunnel id>.cfargotunnel.com`, proxied (or on VM `sudo cloudflared tunnel route dns <tunnel id> api.hearthgauge.app` when `cert.pem` exists). `dig +short api.hearthgauge.app` answers Cloudflare addresses. | delete the record |
| 3 | Release on the host, still staging | OP: tree clean at the merged commit, `python3 tools/preflight.py --release` exits 0, build (Deploy, step 1; `data/cache` comes from a checkout where the engine ran). VM: `sudo PROVIDER=oracle bash infra/provision.sh --role prod` (no `TUNNEL_ID`: it adds `answers_key`, the current units and keeps `gateway.env` and the tunnel config), then fill the Turnstile secret: `sudo install -m 0600 -o root -g root /dev/stdin /etc/hearthgauge/secrets/turnstile_secret` (paste, Ctrl+D). OP: `bash infra/deploy.sh $HOST <artifact>`, then `bash infra/deploy.sh $HOST --status`: healthy, `mode=staging`. If the deploy reloaded the API and `provision.sh` changed the units, `go_public.sh` restarts it anyway. | `bash infra/deploy.sh $HOST --rollback` (automatic when the health check fails) |
| 4 | Ingress on the existing tunnel | VM: `python3 infra/tunnel_ingress.py --config /etc/cloudflared/config.yml --hostname api.hearthgauge.app --dry-run`, read the diff (the other hostnames stay), then without `--dry-run` as root (it writes a `.bak-<time>` copy and validates). Then the two commands it prints: `cloudflared tunnel --config ... ingress validate` and `sudo systemctl restart cloudflared` (every hostname of the tunnel drops a few seconds; once only). Check the other hostname still answers. `--check` tells whether the rule is there. | `sudo cp -a /etc/cloudflared/config.yml.bak-<time> /etc/cloudflared/config.yml && sudo systemctl restart cloudflared` |
| 5 | Prove the path, still invisible | OP: `curl -s -o /dev/null -w '%{http_code}\n' https://api.hearthgauge.app/healthz` is 404 (the staging gate: the path works and nothing is public). With the staging token in a header file (never in the command line): 200 and the new `release_id`. 1033 or 530 means DNS or the tunnel is wrong: fix before going on. | none needed |
| 6 | Gateway to public | VM: `sudo bash infra/go_public.sh --allowed-origin https://hearthgauge.app --turnstile on --dry-run`, then without `--dry-run`. It checks the release health, the two secrets and the unit, backs up `gateway.env` to `gateway.env.pre-public`, edits the three variables, restarts the API (2 to 5 s of 502 on the API only) and verifies `/healthz` without a token and the CORS headers; a failed check puts the old file back. Then `sudo bash infra/check-node.sh --public` (all PASS). From now on the API answers anyone who knows the address: keep steps 7 and 8 close. Do not run `cycle.py promote` before this step (it refuses on a staging gateway and says so). | `sudo bash infra/go_public.sh --undo`; the site then has no API: also roll back Pages (8) |
| 7 | Domain on the Pages project | Dashboard: Pages project, Custom domains, add `hearthgauge.app`, wait for Active: it shows the password prompt of the present deployment. The password is not a Cloudflare Access rule: it is a Pages Function inside the deployment of 2026-11-23 (`curl -sI https://hearthgauge.pages.dev/` answers 401 with `Basic realm`), so it lasts exactly as long as that deployment. `www`: add `www.hearthgauge.app` with a redirect rule to the apex, or leave it without a record. | remove the custom domain |
| 8 | Open the site | **This is the public moment.** OP: `bash web/scripts/deploy_pages.sh --project hearthgauge --branch production --site ~/golive/site-values.json --dry-run`, then without `--dry-run`: the new deployment carries no password function, so the site is open as soon as it is live, on `hearthgauge.app` and on `hearthgauge.pages.dev` (the gateway answers only the first; a Bulk Redirect rule can send the second to it). The script refuses an empty, `off`, test or malformed Turnstile key, checks wrangler, and prints the Pages branch it uses (`main`, the project's production branch, checked 2026-12-24). | dashboard, Deployments, the deployment of 2026-11-23, Rollback: the password is back in seconds. `sudo touch /etc/hearthgauge/flags/read_only` pauses calculations and keeps the pages |
| 9 | Checks | OP, no cookies: `curl -sI https://hearthgauge.app/` is 200 (not a 401); `/kb/meta.json` 200; `/kb`, `/improve` and `/build/x` 200 with no redirect (a rule of `web/_redirects` that targets an `.html` file loops on Pages; a new deployment takes up to a minute to reach every address); `/r/x` 200 with `X-Robots-Tag: noindex`; the `Content-Security-Policy` header names `api.hearthgauge.app`. `curl -s https://api.hearthgauge.app/v1/meta` says `"answers":"open"`. An OPTIONS request with `Origin: https://hearthgauge.app` gets `Access-Control-Allow-Origin` and no `X-Staging-Token` in `Allow-Headers`; with `Origin: https://hearthgauge.pages.dev` it gets none. In an isolated browser: the sample build loads, the Turnstile challenge resolves, `/v1/pass` 200, `/v1/report` 202, no CSP or CORS error. | |

Undoing the mode (`go_public.sh --undo`) is not enough once the public front is live: the front carries no token, so it would call a gateway that answers 404. Roll Pages back first (the old deployment brings the password back), then undo the mode.

After opening:

1. Uptime check: in the copy of `infra/operator/hearthgauge-uptime.service` under `~/.config/systemd/user/`, replace `API-HOSTNAME-HERE` by `api.hearthgauge.app` in `--url https://.../healthz`, then `systemctl --user daemon-reload && systemctl --user restart hearthgauge-uptime.timer`.
2. Degraded passes: when Cloudflare's check cannot be reached the gateway lets visitors in with smaller limits. The count is on the admin listener, which only the host can read: `ssh ops@<vm> python3 -I - --url http://127.0.0.1:8080/healthz --metrics-url http://127.0.0.1:8081/metrics.json < infra/monitor/check_uptime.py` alerts from 5 in 15 minutes. Run it the first days, and when the uptime alert fires.
3. Rotate the staging token (the players of the test hold the old one): `sudo sh -c 'head -c 32 /dev/urandom | base64 -w0 > /etc/hearthgauge/secrets/staging_token'`, `sudo systemctl restart hearthgauge-api`.
4. Data cycle: in `~/.config/hearthgauge/cycle.json` set all four of `production.target`, `production.url` (`https://api.hearthgauge.app`), `production.pages_project` (`hearthgauge`) and `production.site_values` (the path of `site-values.json`). `cycle.py` refuses a `pages_project` without `site_values`, checks the file (exists, parses, real Turnstile key) before it deploys anything, and stops with a clear message when production still answers 404 (a staging gateway) instead of deploying and rolling back.

## Staging for the 5-player test (Release 0)

The test uses the gateway in **access mode staging**: every request without the header `X-Staging-Token` answers 404, so the site is invisible to anyone who
does not hold the token. Nothing public is deployed before the owner decides (decision D7).

1. The host runs with `HEARTHGAUGE_ACCESS_MODE=staging` (the default of `gateway.env.tmpl`). Turnstile may be switched off **in staging only**:
   `HEARTHGAUGE_TURNSTILE=off` in `/etc/hearthgauge/gateway.env`, then `sudo systemctl restart hearthgauge-api`. The gateway refuses `off` in public mode
   (`gateway/config.py`, startup error with a `Fix:` line), so the switch cannot leak into production by mistake.
2. The staging token is `/etc/hearthgauge/secrets/staging_token` (generated by `provision.sh`, 0600 root:root). Hand it to the five players through a private
   channel, one by one. It is never put in a URL, in this repository, in a chat log or in `infra/targets.env`. To rotate it:
   `sudo sh -c 'head -c 32 /dev/urandom | base64 -w0 > /etc/hearthgauge/secrets/staging_token'` then `sudo systemctl restart hearthgauge-api`.
3. The front for the test is built with `apiBase` set to the staging API hostname and the token entered by each player (`infra/targets.env.example` explains where the
   two values live). `web/config/site.json` in the repository keeps empty values.
4. Before the test: `bash infra/deploy.sh <host> --status` is healthy, `sudo bash infra/check-node.sh` is all PASS, and the response time has been measured
   (`tools/measure_latency.py`, results kept in the maintainers' private measurement notes) with a computation running in the compute slice and once without.
5. After the test: stop the share of the token (rotate it), turn Turnstile back on if the host is going public, and read the counters in `/healthz`.

## Expert host (read-only MCP, Release 0)

One extra unit, `hearthgauge-expert`, serves the MCP over HTTP on 127.0.0.1:18085. It reads a release of its own in `/srv/hearthgauge-expert`, holds no secret
and cannot write or reach the network (`infra/systemd/hearthgauge-expert.service`). It is **not installed by default** and nothing in this repository starts it.
Each step below changes the production VM: the owner agrees to it first.

| Step | Command |
|---|---|
| Check the port is free | `sudo ss -ltnp \| grep 18085` prints nothing |
| Prepare the host | `sudo PROVIDER=oracle bash infra/provision.sh --role prod --with-expert` (adds user `ddoexpert`, `/srv/hearthgauge-expert`, the unit file; does not enable it) |
| Build the artifact (in a checkout that has `web/kb/`) | `python3 infra/build_artifact.py --profile expert --cache-from data/cache` (`--dry-run` lists the content first) |
| Deploy | `bash infra/deploy.sh <host> ~/hearthgauge-releases/hearthgauge-expert-<id>.tar.gz --profile expert` |
| Enable once | `sudo systemctl enable --now hearthgauge-expert` |
| Check | `bash infra/deploy.sh <host> --status --profile expert`; `curl -s 127.0.0.1:18085/healthz` on the host answers `{"ok":true,"profile":"readonly"}` |
| Roll back | `bash infra/deploy.sh <host> --rollback --profile expert` |
| Stop it | `sudo systemctl stop hearthgauge-expert` (the gateway and the workers are not affected) |

Public access goes through the existing `cloudflared` tunnel (an ingress rule for the MCP hostname to `http://127.0.0.1:18085`); that rule is the owner's to add.
Heavy computations of the owner run in `compute.slice`: `infra/operator/compute-slice.md`.

## Outage table

| Symptom | Do |
|---|---|
| `/healthz` fails, host reachable | `--status`, restart the failed unit, roll back if a deploy was recent |
| Host unreachable | provider console, reboot; if lost, provision a new one, deploy, restore |
| Tunnel down only | `sudo systemctl restart cloudflared`; the site shows its offline banner meanwhile |
| Worker crash loop or out of memory | `read_only`, roll back, open an issue with the input hash only (never the input) |
| Disk above 80% | `sudo systemctl start hearthgauge-purge`, `sudo journalctl --vacuum-size=100M` |
| Database corrupt | restore (above) |

All changes go through `infra/deploy.sh`; no manual edits on the host except the commands in this page. A stale runbook is a defect: fix it when you find it.
