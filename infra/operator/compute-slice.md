# Keeping heavy computations away from the public services

The production host has 4 cores and 24 GB and serves the gateway, the workers, the read-only MCP unit and the tunnel. The operator may also run heavy jobs on it
(ranking, regeneration of generator runs). This procedure puts those jobs in a slice that cannot starve the public services.
Nothing here is applied by a script of this repository. Every step that changes the host needs the operator's explicit agreement first.

## 1. What the slice does

`infra/systemd/compute.slice`:

| Setting | Value | Why |
|---|---|---|
| `CPUWeight` | 20 (default 100) | under contention the services get five times the share of the jobs |
| `CPUQuota` | 300% | one of the four cores is never taken by a job |
| `MemoryHigh` / `MemoryMax` | 12G / 14G | the services use under 4 GB in all (api 512M, workers 1G each, expert 512M, cloudflared); the rest stays for the kernel cache |
| `TasksMax` | 512 | a runaway fork loop stops here |
| `IOWeight` | 20 | disk reads of a job do not delay the SQLite store |

Keep `nice -n 15` on the job command: nice orders threads inside the slice, the weight orders the slice against the services.

## 2. Install (operator's agreement needed: it adds a unit file to the host)

```
sudo install -m 0644 infra/systemd/compute.slice /etc/systemd/system/compute.slice
sudo systemctl daemon-reload
systemd-analyze verify /etc/systemd/system/compute.slice
```

A slice that no unit uses costs nothing. Undo with `sudo rm /etc/systemd/system/compute.slice && sudo systemctl daemon-reload`.

## 3. Launch a job inside it

Instead of the bare command:

```
sudo systemd-run --uid="$USER" --slice=compute.slice --collect --property=Nice=15 --working-directory="$PWD" -- <command>
```

`--uid` keeps the job under the operator's account (no job runs as root). A job started from an ssh session stays in the user's own cgroup:
start the long jobs with the line above, not bare.

## 4. Check

```
systemctl status compute.slice          # CPU and memory used by the jobs
systemd-cgtop -n 1 | head               # services against the slice
cat /sys/fs/cgroup/compute.slice/cpu.max
uptime                                  # the load of the host; the goal of Release 0 is a load under 4 while a job runs
```

## 5. Limits

- A job above 14 GB is killed by the kernel inside the slice, not the services. That is the intent.
- The slice does not shrink the public services: `hearthgauge-api` keeps its own `MemoryMax=512M` and `CPUQuota=50%`.
- Never stop or restart `hearthgauge-api`, `cloudflared` or the other services to free room for a job.
- Measure the response time of the public API twice: once while such a job runs in the slice (the case that matters), once on an idle host.
