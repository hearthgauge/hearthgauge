# Secrets inventory

Names, places, readers, rotation and blast radius. **Never values.** No secret goes in git, cloud-init or any user-data, unit files, command lines, logs or chat.
`infra/scan_secrets.py` enforces the repository side (run it before every commit that touches `infra/`).

| Secret | Created by | Lives | Readers | Rotation | Blast radius |
|---|---|---|---|---|---|
| Cloudflare API token (scoped: Tunnel, DNS, Pages, Turnstile, Access, Account Rulesets) | owner | admin machine `~/.config/hearthgauge/cf-token`, 0600; never on the VPS | one agent command at a time, through an environment variable | mint a new token, replace the file, revoke the old one | edits to the zone and tunnel config |
| Tunnel credentials JSON | Cloudflare tunnel creation | VPS `/etc/hearthgauge/secrets/tunnel-credentials.json`, 0600 root:root | `cloudflared.service` only, as the systemd credential `tunnel-credentials.json` | recreate the tunnel, replace the file, `systemctl restart cloudflared` | someone could run a tunnel for the hostname |
| `turnstile_secret` | owner (Cloudflare dashboard) | VPS `/etc/hearthgauge/secrets/turnstile_secret`, 0600 | gateway only, `LoadCredential=` | rotate in the dashboard, replace the file, `systemctl restart hearthgauge-api` | bot protection bypass until rotated |
| `pass_key` (HMAC key of pass tokens) | `provision.sh` (32 random bytes) | VPS `/etc/hearthgauge/secrets/pass_key`, 0600 | gateway only, `LoadCredential=` | replace the file, restart the gateway; every pass becomes invalid and users solve Turnstile again. Delete tokens are random per share and only their hash is stored, so rotation does not break deletion | forged passes (rate-limit bypass) |
| `answers_key` (HMAC key of the visitor tag of player answers) | `provision.sh` (32 random bytes) | VPS `/etc/hearthgauge/secrets/answers_key`, 0600 | gateway only, `LoadCredential=` | replace the file, restart the gateway; tags made with the old key no longer match, so a visitor may answer a question a second time (nothing is lost or exposed). Without the file the answers route is closed | linking answers of one connection if it leaks together with a copy of `answers.db` (tags are erased after 90 days) |
| `staging_token` | `provision.sh` (32 random bytes) | VPS `/etc/hearthgauge/secrets/staging_token`, 0600; the owner's browser holds a copy as a Pages secret | gateway only, `LoadCredential=` | replace the file, restart the gateway, update the Pages secret and redeploy | access to the private preview |
| Deploy and backup SSH keys | generated on the admin machine | admin machine `~/.ssh/` | the admin-machine user; the backup key is restricted to a read-only forced command | generate a new pair, replace `authorized_keys`, delete the old key | read access to backups, or deploy access |
| Provider account credentials | owner | the owner's password manager | owner only | provider console | the whole server |

## Credential names

The gateway reads exactly `pass_key`, `turnstile_secret`, `staging_token` and `answers_key` from `$CREDENTIALS_DIRECTORY`; the tunnel reads `tunnel-credentials.json`. The engine worker has no credential and cannot read `/etc/hearthgauge/secrets` (mode 0700 root:root, also `InaccessiblePaths=` in its unit); `check-node.sh` tests this as the worker user.

`provision.sh` creates `turnstile_secret` as an empty 0600 root:root placeholder when it is missing (`LoadCredential=` needs the file to exist; the gateway treats an empty file as no secret). Fill it before `HEARTHGAUGE_TURNSTILE=on` or access mode `public`; `check-node.sh` FAILs on an empty file only when turnstile is on.

In access mode `staging`, `infra/deploy.sh` (local form, root) reads `staging_token` and sends it as `X-Staging-Token` on its health calls through a 0600 header file in a private temp directory (`curl -H @file`), so the value is never in argv, in the output or in a trace.

## How a secret is installed (value never typed on a command line)

```bash
sudo install -m 0600 -o root -g root /dev/stdin /etc/hearthgauge/secrets/turnstile_secret   # paste, then Ctrl+D
sudo systemctl restart hearthgauge-api
```

## Rules

- A secret that appeared anywhere it should not (a log, a chat, a commit) is rotated, not "cleaned".
- Backups hold shared results only, never secrets; secrets live in the password manager plus this procedure.
- Cloud user-data (Oracle, and any other provider) is stored in plain text: `cloud-init.yaml` carries a public SSH key and nothing else.
