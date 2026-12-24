# Oracle Cloud Always Free (production host)

Owner decision 2026-11-22: the API runs on an Oracle Cloud Always Free Ampere A1 VM instead of a paid VPS. The scripts are the same on any Debian or Ubuntu host; only the host differs. A paid x86 VPS is the fallback if Oracle reclaims the VM or A1 capacity disappears (the maintainers' v1 infra plan, decision D2).

## What the host is

| Item | Value |
|---|---|
| Shape | `VM.Standard.A1.Flex`, aarch64 (ARM) |
| Size | 4 cores (4 OCPU), 24 GB RAM. This is the whole Always Free A1 allowance of this tenancy (the quota is fully used by this one VM, so no second A1 instance can be created). An earlier version of this page said 2 OCPU and 12 GB; the host was resized to 4 cores and 24 GB on 2026-11-30. Check the figure on Oracle's Always Free page before resizing anything, it has changed before |
| Image | Canonical Ubuntu 24.04 (Python 3.12). Debian 12 is not offered by Oracle |
| Boot volume | 50 GB is enough; the free allowance is about 200 GB of block storage in total, boot volumes included |
| Public IP | one ephemeral or reserved public IPv4 on the instance |

Software impact: `provision.sh` accepts `--role prod` on Ubuntu 24.04 with Python 3.12 only when `PROVIDER=oracle` is set (environment variable on every run, or a `PROVIDER=oracle` line in an `infra/targets.env` that exists in the checkout `provision.sh` runs from, see `targets.env.example`; after the first run the host remembers it in `/etc/hearthgauge/provider`, so later runs without it still work). It prints `PY312-PROD`: production then runs 3.12, so run the tests under 3.12 before each release. Without `PROVIDER=oracle` the default stays Debian 12 with Python 3.11. Nothing in the kit is x86-only: the code is Python, `cloudflared` comes from Cloudflare's signed apt repository (which publishes arm64 packages), and no binary or checksum is downloaded by the scripts. `check-node.sh` reads `/etc/hearthgauge/provider` and judges the Oracle host firewall instead of `ufw`.

## Firewall

Oracle's Ubuntu image ships `/etc/iptables/rules.v4`: INPUT accepts established traffic, icmp, loopback and tcp 22, then a final REJECT; OUTPUT has an `InstanceServices` chain for the 169.254.x Oracle services (metadata, boot volume), which must stay. These rules are loaded at every boot by the packages `iptables-persistent` and `netfilter-persistent`. That is already the policy we want, because the tunnel is outbound-only and only SSH is needed inbound.

**Do not install `ufw` on this image.** On Ubuntu the `ufw` package Conflicts with `iptables-persistent`: installing it removes `iptables-persistent` and `netfilter-persistent`, and after the next reboot INPUT is policy ACCEPT with no rules, so the host firewall is silently off and the OCI security list is the only filter (seen on a real A1 VM, Ubuntu 24.04 build 2026.11.05-0, eu-marseille-1). So on Oracle:

- `cloud-init.yaml` does not list `ufw` under `packages:`; it installs and enables `ufw` only on hosts without `/etc/iptables/rules.v4` (the plain Debian default path, unchanged).
- `provision.sh` (with `PROVIDER=oracle`) purges `ufw` if it is installed (and says so), makes sure `iptables-persistent` and `netfilter-persistent` are installed (non-interactive, `--force-confold` so the image's `rules.v4` is kept), enables `netfilter-persistent`, runs `netfilter-persistent reload` only when INPUT is not yet closed (no final REJECT or DROP; the reload replaces the live tables, so it then restarts fail2ban if active), and warns if tcp 22 is not accepted. It never flushes OUTPUT or the `InstanceServices` chain and never rewrites the rules. `--dry-run` prints these steps and changes nothing.
- `check-node.sh` reports FAIL when `netfilter-persistent` is not installed and enabled, since the rules would not survive a reboot.
- **Closing port 22** (after moving SSH behind the tunnel): remove the tcp 22 ACCEPT line from `/etc/iptables/rules.v4`, then `sudo netfilter-persistent reload` and `sudo netfilter-persistent save`. Never use `ufw` here.
- The OCI security list (VCN, subnet) is the outer layer: keep ingress to tcp 22 only, ideally from your own IP, and no other port. Do not open 80, 443, 8080 or 8081.
- **rpcbind.** The image enables `rpcbind.socket` and `rpcbind.service`, which listen on `0.0.0.0:111` and `[::]:111` (tcp and udp). Nothing here uses NFS, so `provision.sh` runs `systemctl disable --now` and `systemctl mask` on both; `check-node.sh` ("nothing listening publicly but SSH") fails while they run.
- **IPv6.** `ip6tables` INPUT is ACCEPT with no rules (the image's `rules.v6` is minimal). The VCN has no IPv6 by default, so the host is not reachable over IPv6, but if you ever enable IPv6 on the VCN or subnet, add an ip6tables policy first. The kit does not manage ip6tables.

## Owner steps (you do them; agents never sign up or pay)

1. **Create the Oracle Cloud account.** Card verification is required even for the free tier; you do it. Choose the **home region** with care: it cannot be changed later, and Always Free A1 capacity differs a lot between regions. Pick a region in the EU with A1 capacity if one is available, and note it in your private notes.
2. **Create the network first, then the instance.** The first boot needs a route to the internet, otherwise cloud-init's package installation fails (if that happened, re-run the base packages step by hand: `sudo apt-get update && sudo apt-get install -y python3 unattended-upgrades fail2ban git curl ca-certificates`). Either create a VCN beforehand with a public subnet, an internet gateway and a route rule `0.0.0.0/0` to it, or use the wizard's "Create new VCN". The wizard may leave the public IPv4 switch disabled and assign none: after creation, open the instance, Attached VNICs, the primary VNIC, IPv4 addresses, edit the primary private IP and choose an **Ephemeral public IP**.
   Then Compute, Create instance: shape `VM.Standard.A1.Flex` (Ampere), 4 OCPU, 24 GB, image Canonical Ubuntu 24.04 (aarch64), a public IPv4 address, and paste your SSH **public** key. Optionally paste `infra/cloud-init.yaml` (with your key in place of the placeholder) under Advanced options, Management; it creates the `ops` user and hardens SSH. Without it you must do the base hardening by hand before `provision.sh`, or `check-node.sh` reports FAIL: log in as `ubuntu`, create `ops`, then `sudo apt-get install -y unattended-upgrades fail2ban`, enable automatic updates (`sudo dpkg-reconfigure -plow unattended-upgrades`, which writes `/etc/apt/apt.conf.d/20auto-upgrades`), and set `PermitRootLogin no` and `PasswordAuthentication no` in a drop-in under `/etc/ssh/sshd_config.d/` (as `infra/cloud-init.yaml` does), then reload sshd. Using `cloud-init.yaml` is simpler.
3. **Network.** In the VCN security list, keep ingress to tcp 22 only.
4. **Give the agent the public IP** (and the login name). Agents never receive your Oracle credentials. Put `prod=ssh:ops@<ip>` in your local `infra/targets.env`. A `PROVIDER=oracle` line there is only for your local tooling: `provision.sh` on the VM does not see your local file, so pass `PROVIDER=oracle` on the VM as in step 5.
5. The agent then runs the usual flow: `sudo PROVIDER=oracle bash infra/provision.sh --role prod`, the Cloudflare tunnel steps and `infra/deploy.sh`, as in `infra/README.md`. Repeat `PROVIDER=oracle` on every `provision.sh` run; the first successful run also stores it in `/etc/hearthgauge/provider`. The tunnel is not set up by re-running `provision.sh` with `TUNNEL_ID` on a host that already has `/etc/cloudflared/config.yml` (it keeps that file, which may serve other hostnames): add the API hostname with `infra/tunnel_ingress.py`, as in README step 6 and the RUNBOOK, "Go public".

## Other services on the same host (Release 0)

The production VM is shared. Port facts, so nothing collides:

| Service | Listens on | Owner of the unit |
|---|---|---|
| gateway (`hearthgauge-api`) | 127.0.0.1:8080 | this kit |
| read-only MCP (`hearthgauge-expert`) | 127.0.0.1:18085 (contract: the maintainers' MCP profile, not in this tree) | this kit, installed only with `provision.sh --with-expert` |
| two unidentified services | 8081 and 8082 | not this kit: never touch them; the MCP port was chosen away from them |

Before installing the expert unit, check that 18085 is free: `sudo ss -ltnp | grep 18085` must print nothing (it needs sudo: ask the owner first).
The owner's heavy computations run in `compute.slice` so they cannot starve these services: `infra/operator/compute-slice.md`. Never stop or restart
the production services to make room, and never resize the VM without the owner's agreement.

## Risks

- **Out of host capacity.** Creating an A1 instance often fails with "Out of host capacity", especially in popular regions. Retry later, try another availability domain, or start with a smaller shape (1 OCPU, 6 GB) and resize. This is why the home region choice matters. If no capacity appears, use a paid VPS with the same scripts.
- **Idle reclaim.** Oracle's published rule (verify it on Oracle's Always Free page, it has changed before): an Always Free instance is a reclaim candidate when, over 7 days, the 95th-percentile CPU use, network use and (on A1) memory use are all under 20 percent. A mostly idle API VM is at risk during a quiet preview phase. Mitigations: keep real, useful recurring work on the host (the nightly backup job, the `monitor/check_uptime.py` health check, routine updates and test runs), and watch the VM's CPU and memory charts in the OCI console. Treat the email Oracle sends before reclaiming as the trigger for the rebuild path: the backup is pulled to the operator machine (`infra/backup/pull.sh`, 14 daily copies kept), the whole host is rebuilt by `provision.sh` plus `deploy.sh` plus `infra/backup/restore.sh` (the provider rehearsal in the plan, section 7, proves that path), and the tunnel credentials stay reusable so no DNS change is needed. Upgrading to Pay As You Go removes the idle-reclaim risk, with the budget alert described below. Do not run fake load to dodge the rule.
- **Billing.** A tenancy that upgrades to pay-as-you-go may be charged for usage above the Always Free allowance, and a Pay As You Go account can keep free resources only inside the limits. Stay on the free tier account unless you choose otherwise, never create resources outside the Always Free list, and set a budget alert (Billing, Budgets) at a small amount such as 1 USD so any charge is seen at once.
- **Idle accounts.** Oracle can also close accounts that never log in; sign in to the console now and then.
- **ARM.** If a dependency ever needs a binary that has no aarch64 build, the fallback is an x86 host from the same scripts.

## Staying inside the free limits

- One A1 instance at 4 OCPU and 24 GB (the whole allowance), no second A1 VM, no extra A1 OCPU or RAM.
- Boot plus block volumes under 200 GB in total; this host needs far less.
- Outbound traffic well under the free monthly allowance (about 10 TB); the API is small JSON.
- One public IPv4 only; release unused reserved IPs.
- No paid add-ons (load balancer beyond the free one, paid databases, extra regions). Do not click Upgrade.
- Check Billing, Cost analysis once a month; the expected amount is zero.
