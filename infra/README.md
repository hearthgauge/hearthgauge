# Compute node: provisioning kit

One VPS runs the gateway (HTTP API), two engine workers and a Cloudflare Tunnel. It opens **no inbound port except SSH**: Cloudflare reaches the gateway through an outbound-only tunnel. Names below use the product slug `hearthgauge` (paths, units, users); the public product name is Hearthgauge (`infra/naming.json`). Takedown and removal requests go to `{{TAKEDOWN_CONTACT}}` as a direct message; the removal procedure is in the runbook.

## Files

| File | Role |
|---|---|
| `cloud-init.yaml` | First boot: admin user, key-only SSH, firewall (22 only), automatic updates, fail2ban, journald caps |
| `provision.sh` | Idempotent application layer: users and groups, directories and modes, units, secrets generation, cloudflared, final audit. `--role prod` (Debian 12, Python 3.11) or `--role staging` (also Ubuntu 24.04 with Python 3.12, prints `PY312-STAGING`); `--dry-run` changes nothing |
| `check-node.sh` | Read-only audit, PASS/FAIL/SKIP per check, non-zero exit on any FAIL; `--public` adds the prerequisites of the public opening |
| `systemd/hearthgauge-api.service` | Gateway on 127.0.0.1:8080, three credentials, owns the spool directory |
| `systemd/hearthgauge-worker@.service` | Sandboxed engine worker (no network, read-only release, writes only to the spool) |
| `systemd/hearthgauge-selfcheck@.service` | One-shot self-check of a release under the worker sandbox |
| `systemd/hearthgauge-purge.*`, `systemd/hearthgauge-backup.*` | Daily purge and nightly shares-only backup (timers) |
| `systemd/cloudflared.service` | Tunnel, enabled only when its credentials exist |
| `systemd/hearthgauge-expert.service`, `systemd/compute.slice` | Read-only MCP host (Release 0) and the slice for the owner's computations; neither is enabled or installed by default |
| `cloudflared/config.yml.tmpl`, `gateway.env.tmpl`, `journald-hearthgauge.conf`, `versions.env` | Templates and pins rendered by `provision.sh` (placeholders only) |
| `build_artifact.py` | Builds the private release tarball (see "Release artifact"); `--profile expert` adds `ddoagent/` and `web/kb/` |
| `tunnel_ingress.py`, `expert_ingress.py` | Add a hostname rule before the catch-all of an existing `cloudflared` config (gateway, or MCP with its own fragment): additive, idempotent, backup, `--check`, `--dry-run`; never restarts |
| `go_public.sh` | Switches the gateway from staging to public with checks, backup, restart, verification and automatic way back; `--undo`, `--dry-run` (RUNBOOK, "Go public") |
| `deploy.sh`, `targets.env.example` | Deploy, rollback and status of a release on a host (see "Deploy") |
| `backup/` | `verify_backup.py`, `restore.sh` (with `--drill`), `pull.sh` for the operator machine, `install-backup-user.sh` for the forced-command login |
| `monitor/` | `check_uptime.py` (external uptime and backup-age check) and `alert.sh` (the one alert command) |
| `operator/` | User units for the operator machine: uptime check and backup pull timers; `compute-slice.md` (running heavy jobs without starving the services) |
| `RUNBOOK.md` | One-page runbook: deploy, rollback, read-only, kill switch, takedown within 24 h, restore, data refresh |
| `scan_secrets.py`, `secrets.md` | Secret scan and the secret inventory (names and procedures, never values) |

Oracle Cloud Always Free as the production host (4 cores, 24 GB, Ubuntu 24.04, Python 3.12, aarch64): see `providers/oracle.md`.

Release 0 adds the **expert profile**: `systemd/hearthgauge-expert.service` (read-only MCP on 127.0.0.1:18085, loopback only, 512 MB, 50 % CPU, no secret), `systemd/compute.slice` and `operator/compute-slice.md` (the owner's heavy jobs in a low-priority slice), `build_artifact.py --profile expert [--dry-run]`, `deploy.sh --profile expert`, `provision.sh --with-expert`. The unit is installed but never enabled by a script, and nothing is applied to the VM without the owner's agreement; see the runbook, section "Expert host".

## Layout on the host

`/srv/hearthgauge/releases/<release-id>/` (read-only release) with `/srv/hearthgauge/current` as a symlink (the expert profile has the same layout under `/srv/hearthgauge-expert`); `/run/hearthgauge/` and `/run/hearthgauge/spool/` (ddoapi:ddospool 2770, created at boot by `infra/tmpfiles/hearthgauge.conf`, installed to `/etc/tmpfiles.d/` by `provision.sh`; on a host deployed before this drop-in, stop the workers and the API, `sudo rm -rf /run/hearthgauge`, run `sudo systemd-tmpfiles --create`, start them again); `/var/lib/hearthgauge/` (store and backups, 0750); `/etc/hearthgauge/` (`gateway.env`, `flags/`), `/etc/hearthgauge/secrets/` (0700 root:root).

## You do (accounts and payment stay yours)

1. **VPS account, payment, SSH key.** Create the provider account, then `ssh-keygen -t ed25519` if you have no key. Put the **public** key in `cloud-init.yaml` in place of `AAAA_REPLACE...`.
2. **Create the server.** Production is the Oracle Cloud Always Free VM (4 cores, 24 GB, Ubuntu 24.04): follow `providers/oracle.md`. On any other Debian 12 host: a 2 vCPU / 4 GB plan, EU location, your SSH key, the whole `cloud-init.yaml` as user data.
3. **Cloudflare.** Zone, scoped API token on the admin machine, tunnel, Access allow-list for staging; see `secrets.md` for where each secret lives.
4. **Provision.** `ssh ops@<ip>`, clone the repository, then `sudo bash infra/provision.sh --role prod` (on Oracle: `sudo PROVIDER=oracle bash infra/provision.sh --role prod`, see `providers/oracle.md`). It ends with `check-node.sh`; every line must be PASS (release checks print SKIP until a release is deployed).
5. **Turnstile secret.** `provision.sh` already created an EMPTY 0600 `turnstile_secret` (systemd refuses to start the API with 243/CREDENTIALS when a `LoadCredential=` file is missing, and the gateway reads an empty file as no secret). It is enough while `HEARTHGAUGE_TURNSTILE=off` (staging); `check-node.sh` prints a NOTE then, and FAILs only if turnstile is on with an empty file. Fill it before turning turnstile on or going public: `sudo install -m 0600 -o root -g root /dev/stdin /etc/hearthgauge/secrets/turnstile_secret`, paste, Ctrl+D, then `sudo systemctl restart hearthgauge-api`.
6. **Tunnel.** Place the tunnel credentials at `/etc/hearthgauge/secrets/tunnel-credentials.json` (0600 root:root). On a host with no `/etc/cloudflared/config.yml` yet: `sudo TUNNEL_ID=<id> API_HOSTNAME=<api hostname> bash infra/provision.sh --role prod` renders it and enables `cloudflared` (on Oracle add `PROVIDER=oracle`, though the host remembers it). When the file already exists (the tunnel serves other hostnames) `provision.sh` keeps it and prints what to do: never re-run it to change the ingress. Add the API hostname with `python3 infra/tunnel_ingress.py --config /etc/cloudflared/config.yml --hostname <api hostname> --dry-run`, then without `--dry-run`, validate and restart `cloudflared` (RUNBOOK, "Go public", step 4). The credentials never go in this repository or in chat.

## Release artifact

`python3 infra/build_artifact.py --help`. The artifact (`hearthgauge-<release-id>.tar.gz`) is **private**: the default output is `~/hearthgauge-releases/`, the script never uploads anything and refuses an output path inside a git work tree or a directory a public workflow uploads. It contains the code, the 18 `data/cache` files and the data files listed in `artifact-manifest.json`, never `data/ddobuilder` or `data/cache/generate`. It writes `RELEASE.json` and a `.sha256` next to the tarball. The synthetic health build comes from `infra/health/fixture.DDOBuild` in the checkout, so `--fixture` is not needed (it only overrides that file).

## Hardening options

1. **Close port 22**: route SSH through Cloudflare Access, then `sudo ufw delete limit 22/tcp`. On Oracle (`PROVIDER=oracle`) ufw is not installed and must not be (it removes iptables-persistent): remove the tcp 22 ACCEPT line from `/etc/iptables/rules.v4`, then run `sudo netfilter-persistent reload` and `sudo netfilter-persistent save`.
2. **Sudo with a password** instead of `NOPASSWD`: `sudo passwd ops`, then edit `/etc/sudoers.d/90-cloud-init-users`.
3. **Provider cloud firewall** in front of the VM (SSH from your IP only), as a second layer.

## Deploy

`bash infra/deploy.sh <target> <artifact.tar.gz>`, `... <target> --rollback`, `... <target> --status`. The target is `local` (on the host, with `sudo`), `ssh:ops@<host>`, or a name from `infra/targets.env` (copy `targets.env.example`, host names only). A deploy refuses a URL, a bad checksum, an artifact inside a git folder and one that holds `data/ddobuilder` or `data/cache/generate`; it runs the worker self-check before touching `current`, restarts the API first and the workers one by one, checks `/healthz` and `/v1/meta`, and flips back by itself if the health check fails. `tests/infra/test_deploy.py` runs it against a fake directory and a fake `systemctl`, never a real host.

The expert profile: `bash infra/deploy.sh <target> <hearthgauge-expert-id.tar.gz> --profile expert` (also `--rollback` and `--status` with `--profile expert`). It never accepts a release archive and the release profile never accepts an expert one. It runs the worker self-check directly on the extracted tree, restarts only `hearthgauge-expert`, and requires `/healthz` to answer `ok` with `profile: readonly`.

## Backups, alerts, runbook

The nightly backup is `hearthgauge-backup.timer` (shares only; the host keeps 3 copies). `backup/pull.sh` fetches them to the operator machine over a key limited to a read-only rsync and keeps 14. `backup/restore.sh --drill <file>` rehearses a restore in a temp directory. `monitor/check_uptime.py` is the external check. Setup steps are in `RUNBOOK.md`.

## Not in this kit yet (later tasks)

`hearthgaugectl` (flags are changed by hand, see the runbook), the counter export and the DNS/Pages applier.

## Bug fixes, engine loop 111

- `build_artifact.workflow_upload_paths` stripped `path:` values with `lstrip("./")`, which turned `/abs/up` into `abs/up` under the repo, dropped the dot of `.hidden/x`, and made `../up` and `.` unreliable, so `check_output_dir` missed them. Now a `Path` is built: absolute paths are kept, relative ones are joined to the repo and resolved (`.` is the repo). Before: `/abs/up` -> `<repo>/abs/up`, `.hidden/x` -> `<repo>/hidden/x`. After: `/abs/up`, `<repo>/.hidden/x`. Test: `tests/infra/test_artifact.py`. No engine output moves.
