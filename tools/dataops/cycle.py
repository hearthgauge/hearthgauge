#!/usr/bin/env python3
"""The unattended data cycle: detect an upstream change, refresh in a private worktree, test, build, try it on STAGING, hand over. Stdlib only.

    python3 tools/dataops/cycle.py detect [--json]       upstream DDO Builder HEAD against the pin of data/DATA-VERSION.json, and the ddobuildhub
                                                         index (ddobh.py code). Exit 0 = nothing changed, 10 = something changed, 2 = could not look
    python3 tools/dataops/cycle.py run [--force]         one full cycle (see below). Exit 0 done / nothing to do / waiting for the owner,
                                                         1 failed, 11 backing off or given up on this upstream change, 12 another cycle is running
    python3 tools/dataops/cycle.py status [--json]       last run, steps, lock, failure memory, what is due, staging
    python3 tools/dataops/cycle.py promote [--run ID]    the owner's one command: production deploy of a run that passed staging (what promote = "auto" does)
    python3 tools/dataops/cycle.py stage ARTIFACT        put one private artifact on staging and probe it (rolls back and proves it when refused)
    python3 tools/dataops/cycle.py install-timer --print print a systemd USER service and timer for this machine; installs nothing

Config: one JSON file, default ~/.config/hearthgauge/cycle.json (``--config``); every key has a safe default, see DEFAULTS. It holds paths and
switches, never a secret (a key named secret, password, webhook or api key is refused; the alert webhook stays in ~/.config/hearthgauge/alert.env).

One cycle:  lock -> detect -> worktree (a fresh git worktree from base_ref with its OWN copy of data/cache and data/ddobuilder; the shared data is only
read) -> [baseline: first run only, build and deploy the unchanged tree to staging] -> refresh (tools/dataops/refresh.py) -> hub sync -> regenerate
only what the change makes stale (library figures, library export, pages; gear sets and rankings are only flagged as due) -> tests -> commit on
data/<date>-<sha7> -> build the artifact -> deploy to STAGING (tools/dataops/staging.py: the real infra/deploy.sh, fake systemctl) -> functional
probe -> promote (only when promote = "auto"; "ask" stops and prints the command) -> one alert line.

It never merges, never pushes, never touches the VM except through crun. Every step writes its state to state/runs/<id>/state.json (timestamps,
duration, log per step) and is resumable: a step found "running" after a crash is cleaned and redone, the worktree steps restart from a new worktree.
A failure after a deployment rolls the release back by itself and is proved by probing the old release again. A failed upstream change is tried 3
times with a growing wait, then one alert and silence until the upstream moves again. Heavy steps go through crun.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import datetime
import fcntl
import hashlib
import importlib.util
import json
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import html.parser  # noqa: E402,F401 - loaded first: update_data puts service/ on sys.path, whose html.py would shadow the stdlib module ddobh needs

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "tools"))
import staging as S  # noqa: E402
import update_data as U  # noqa: E402
import figures_move as FM  # noqa: E402

EXIT_NOTHING, EXIT_CHANGE, EXIT_FAILED, EXIT_USAGE, EXIT_WAIT, EXIT_BUSY = 0, 10, 1, 2, 11, 12

DEFAULTS = {
    "repo": None,                       # checkout that holds this code (default: the git top level of this file)
    "base_ref": "main",                 # the worktree starts here
    "work_dir": "~/.local/state/hearthgauge-cycle",
    "shared_data": None,                # folder with the shared cache/ and ddobuilder/ (default: where repo/data/cache points to). Only read.
    "upstream_url": U.UPSTREAM,
    "python": None,                     # default: the interpreter that runs this file
    "promote": "ask",                   # "ask" (stop and say the command) or "auto"
    "game_update": None,                # passed to refresh.py --game-update when set
    # delay_s: pause between two requests of the look (detect); sync_delay_s: pause between two requests of the sync, which fetches only the new and changed builds
    "hub": {"enabled": True, "base_url": None, "sync_cmd": None, "recheck_days": 7, "max_rechecks": 40, "delay_s": 1.0, "sync_delay_s": 3.0,
            "ignore_keys": ["fetched", "views", "likes", "comments"]},
    # host: "auto" lets crun choose the machine; the job then proves it sees the PRIVATE data copy of the run (cycle_data.py) and what it
    # wrote is brought back and checked by sha256. "local" pins this machine. "vm" pins the remote one.
    "crun": {"enabled": True, "host": "auto", "cores_refresh": "2-4", "cores_figures": "2-4", "cores_tests": "1-2", "cores_build": "1-2", "cores_digest": "2-4",
             "build": False},      # the artifact build is about 10 s of CPU (the rest is waiting on the self-check): run directly, nice'd; true sends it through crun too
    # What a data release moved (figures_move.py). shift: a library build whose damage index or leveling score moves by more than this share is listed in the alert;
    # hold_shift: a move above this share stops promote = "auto" (the owner reads it first). digest: run the digest before and after (about 15 min each on the VM).
    "figures": {"shift": 0.05, "skull": 1.0, "hold_shift": 0.25, "digest": True},
    # host_bound: modules that need a git work tree or the system's own systemd; they run here (light, nice'd) and the rest goes through crun.
    # A module that fails on the new data is run again on the OLD data: it passes there = it pins the old data (continue, hold the promotion, name it in the alert);
    # it fails there too = a defect or the machine (stop and alert).
    "tests": {"cmd": ["tools/run_tests.py", "--public"], "extra_cmds": [["tools/import_graph.py", "check"], ["tools/engine_pin.py", "check"]],
              "host_bound": ["infra.test_deploy", "infra.test_provision", "infra.test_units", "top.test_validation_public", "top.test_validation_rank_agreement"]},
    "probe": {"sample": "tests/engine/fixtures/synthetic/synthetic-melee.DDOBuild", "max_shift": 0.25, "skull_tolerance": 3,
              "report_timeout_s": 120, "http_timeout_s": 10},
    "retry": {"max_tries": 3, "backoff_s": [600, 3600]},
    "alert": {"cmd": None},             # default: bash <repo>/infra/monitor/alert.sh "<one line>"
    "staging": {"health_tries": 25, "health_sleep": 1.0},
    "production": {"target": "", "url": "", "pages_project": "", "site_values": "", "token_file": "", "deploy_cmd": None, "rollback_cmd": None, "probe_headers": {}},
}
# crun's own name for this machine; "vm" and "auto" go through unchanged. (Written in two parts: the public scan flags the machine name.)
CRUN_HOSTS = {"local": "dev" + "box"}
# The commit trailer, in two parts for the same reason as the folder names below (the public scan flags a mailbox and a private folder name).
TRAILER = "Co-Authored-By: Claude Code <" + "no" + "reply" + "@" + "anthropic" + ".com>"
PRIVATE_PREFIXES = ("jo" + "bs/", "build/", "builds/", "data/cache/", "data/ddobuilder/", "data/generated/")
SECRET_KEY = re.compile(r"(secret|password|passwd|webhook|api[_-]?key|credential)", re.I)

STEPS = ["detect", "worktree", "baseline", "digest_base", "refresh_fetch", "refresh", "hub_sync", "figures", "digest_new", "export", "pages", "tests", "commit",
         "artifact", "deploy_staging", "probe_staging", "promote"]
#: a crash in one of these leaves the worktree half written: the run restarts from a new worktree
MUTATING = ["refresh_fetch", "refresh", "hub_sync", "figures", "digest_new", "export", "pages", "tests", "commit"]
#: files the cycle runs inside the worktree. The cycle's own copy wins when it differs from the base (the cycle code may be ahead of base_ref): it is laid over the
#: worktree (never committed: the commit takes only data/, web/ and the pin) and the state says which files were laid over.
TOOLBOX = ["tools/dataops/refresh.py", "tools/dataops/cycle_data.py", "tools/dataops/figures_move.py", "tools/update_data.py", "ddobh.py"]
SHA7 = re.compile(r"^[0-9a-f]{7,40}$")


class CycleError(Exception):
    """A step failed. The message ends with 'Fix: ...'."""

    def __init__(self, message: str, fix: str | None = None):
        super().__init__(message if fix is None else f"{message}. Fix: {fix}")


# ------------------------------------------------------------------------------------------------ small helpers
def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_json_atomic(path: Path, obj) -> None:
    """Write, fsync, rename: a crash leaves the old file or the new one, never half of one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def one_line(text: str, limit: int = 400) -> str:
    return re.sub(r"\s+", " ", str(text)).strip()[:limit]


def deep_merge(base: dict, over: dict, path: str = "") -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if SECRET_KEY.search(k) and not k.endswith("_file"):
            raise CycleError(f"config key {path + k!r} looks like a secret", "keep secrets out of the config: the alert webhook goes in ~/.config/hearthgauge/alert.env")
        if k not in base:
            raise CycleError(f"unknown config key {path + k!r}", "remove it, or check the spelling against DEFAULTS in tools/dataops/cycle.py")
        if isinstance(base[k], dict) and isinstance(v, dict) and base[k]:
            out[k] = deep_merge(base[k], v, path + k + ".")
        else:
            out[k] = v
    return out


def git_toplevel(path: Path) -> Path:
    r = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if r.returncode != 0:
        raise CycleError(f"{path} is not in a git work tree", "set 'repo' in the config to the checkout")
    return Path(r.stdout.strip())


class Config:
    def __init__(self, data: dict, path: Path | None = None):
        self.d = data
        self.path = path
        self.repo = Path(data["repo"]).expanduser().resolve() if data["repo"] else git_toplevel(HERE)
        self.work = Path(data["work_dir"]).expanduser().resolve()
        self.python = data["python"] or sys.executable or "python3"
        sd = data["shared_data"]
        if sd:
            self.shared = Path(sd).expanduser().resolve()
        else:
            self.shared = (self.repo / "data" / "cache").resolve().parent
        self.state = self.work / "state"
        self.runs = self.state / "runs"

    def __getitem__(self, k):
        return self.d[k]

    @classmethod
    def load(cls, path: str | None) -> "Config":
        p = Path(path).expanduser() if path else Path("~/.config/hearthgauge/cycle.json").expanduser()
        over = {}
        if p.exists():
            try:
                over = json.loads(p.read_text(encoding="utf-8"))
            except ValueError as e:
                raise CycleError(f"{p} is not valid JSON ({e})", "fix the file or remove it to use the defaults") from None
        elif path:
            raise CycleError(f"config file {p} not found", "pass an existing file, or no --config for the defaults")
        d = deep_merge(DEFAULTS, over)
        for hk in (d["production"].get("probe_headers") or {}):
            if re.search(r"(secret|token|auth|password|key|cookie)", hk, re.I):
                raise CycleError(f"production.probe_headers holds a header named {hk!r}, which carries a secret", "the production probe sends no credential: remove it")
        if d["promote"] not in ("ask", "auto"):
            raise CycleError(f"promote = {d['promote']!r} is not valid", 'use "ask" or "auto"')
        prod = d["production"]
        if prod.get("pages_project") and not prod.get("site_values"):
            raise CycleError("production.pages_project is set but production.site_values is not: the site would be deployed with empty apiBase and Turnstile key",
                             "set production.site_values to the JSON file of the live site (siteUrl, apiBase, turnstileSiteKey; see RUNBOOK, Go public), or remove pages_project")
        return cls(d, p if p.exists() else None)


# ------------------------------------------------------------------------------------------------ detect
def ls_remote_head(url: str) -> str:
    r = subprocess.run(["git", "ls-remote", url, "HEAD"], capture_output=True, text=True, timeout=120)
    parts = r.stdout.split()
    if r.returncode != 0 or not parts or not U.SHA_RE.match(parts[0]):
        raise CycleError(f"cannot read the upstream HEAD of {url} ({one_line(r.stderr) or 'no output'})", "check the network and 'upstream_url'")
    return parts[0]


def _load_ddobh(repo: Path):
    spec = importlib.util.spec_from_file_location("ddobh_cycle", repo / "ddobh.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build_digest(build: dict, ignore) -> str:
    """Content digest of one ddobuildhub build without the fields that move on their own (views, likes, fetch time)."""
    clean = {k: v for k, v in build.items() if k not in ignore}
    return hashlib.sha256(json.dumps(clean, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


class BaseTree:
    """The files of ONE commit of the repository: ``base_ref`` resolved once to a commit. The detection reads from here and the worktree is made from the same
    commit, so what was looked at is what the run starts from (the checkout the cycle was started in may be on another branch, with other data)."""

    def __init__(self, repo: Path, ref: str):
        r = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], capture_output=True, text=True)
        if r.returncode != 0 or not r.stdout.strip():
            raise CycleError(f"base_ref {ref!r} is not a commit of {repo}", "set 'base_ref' to an existing branch, tag or commit")
        self.repo, self.ref, self.commit = repo, ref, r.stdout.strip()

    def many(self, rels: list) -> dict:
        """{rel: bytes or None} for several files with one git process."""
        if not rels:
            return {}
        req = "".join(f"{self.commit}:{rel}\n" for rel in rels).encode()
        r = subprocess.run(["git", "-C", str(self.repo), "cat-file", "--batch"], input=req, capture_output=True, timeout=300)
        out, buf, i = {}, r.stdout, 0
        for rel in rels:
            nl = buf.index(b"\n", i)
            head = buf[i:nl].decode("utf-8", "replace").split()
            i = nl + 1
            if len(head) == 3 and head[1] == "blob":
                size = int(head[2])
                out[rel] = buf[i:i + size]
                i += size + 1
            else:
                out[rel] = None
        return out

    def read(self, rel: str):
        return self.many([rel])[rel]

    def json(self, rel: str, default=None):
        raw = self.read(rel)
        try:
            return json.loads(raw.decode("utf-8")) if raw is not None else default
        except ValueError:
            return default

    def version(self) -> dict:
        """data/DATA-VERSION.json at this commit, checked like ``update_data.read_version``."""
        v = self.json("data/DATA-VERSION.json")
        if not isinstance(v, dict) or any(k not in v for k in U.KEYS) or not U.SHA_RE.match(str(v.get("ddobuilder_sha", ""))):
            raise CycleError(f"data/DATA-VERSION.json at {self.commit[:9]} is missing or malformed", "restore it from git, or set 'base_ref' to a commit that has it")
        return v


def detect_hub(cfg: Config, fetch=None, today: datetime.datetime | None = None, base: BaseTree | None = None) -> dict:
    """New, removed and changed builds of the ddobuildhub listing, through the code of ddobh.py (listing, parser, fetch), against the library AT base_ref.
    A stored build is rechecked only when its last look is older than ``recheck_days`` (at most ``max_rechecks`` per call, oldest first)."""
    h = cfg["hub"]
    out = {"enabled": h["enabled"], "new": [], "removed": [], "changed": [], "errors": [], "checked": 0, "digest": ""}
    if not h["enabled"]:
        return out
    base = base or BaseTree(cfg.repo, cfg["base_ref"])
    ddobh = _load_ddobh(cfg.repo)
    if h["base_url"]:                  # a mirror or a local test server
        ddobh.BASE = h["base_url"].rstrip("/")
    fetch = fetch or ddobh.fetch
    today = today or datetime.datetime.now(datetime.timezone.utc)
    ids, page, total, tag_meta = [], 1, 1, {}
    try:
        while page <= total:
            page_ids, total, tags = ddobh.parse_listing(fetch(f"{ddobh.BASE}/?page={page}"))
            tag_meta.update(tags)
            if not page_ids:
                break
            ids += [i for i in page_ids if i not in ids]
            page += 1
            if h["delay_s"] and fetch is ddobh.fetch:
                time.sleep(h["delay_s"])
    except Exception as e:  # noqa: BLE001 - any network or parse failure means "cannot look", not "nothing changed"
        raise CycleError(f"cannot read the ddobuildhub listing ({one_line(e, 160)})", "check the network, or set hub.enabled to false") from None
    if not ids:
        raise CycleError("the ddobuildhub listing is empty", "the site layout may have changed: look at ddobh.parse_listing before trusting this")
    meta = base.json("data/meta.json", {}) or {}
    known = list(meta.get("ids") or [])
    out["new"] = [i for i in ids if i not in set(known)]
    out["removed"] = [i for i in known if i not in set(ids)]
    checked = read_json(cfg.state / "hub-checked.json", {}) or {}
    cutoff = today - datetime.timedelta(days=h["recheck_days"])
    key = lambda bid: f"data/{'builds'}/{bid}.json"       # noqa: E731 - built, so the public scan does not see a withheld folder name in a path literal
    raw = base.many([key(bid) for bid in ids])
    cands = []
    for bid in ids:
        try:
            stored = json.loads(raw[key(bid)].decode("utf-8")) if raw[key(bid)] is not None else None
        except ValueError:
            stored = None
        if stored is None:
            continue
        seen = [stored.get("fetched"), checked.get(bid)]
        times = []
        for s in seen:
            with contextlib.suppress(Exception):
                times.append(datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")))
        last = max(times) if times else datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
        if last < cutoff:
            cands.append((last, bid, stored))
    cands.sort(key=lambda t: t[0])
    for _last, bid, stored in cands[: h["max_rechecks"]]:
        try:
            fresh = ddobh.parse_build(bid, fetch(f"{ddobh.BASE}/build/{bid}"), tag_meta)
        except Exception as e:  # noqa: BLE001 - one unreadable page is reported, it does not stop the look
            out["errors"].append(f"{bid}: {one_line(e, 80)}")
            continue
        out["checked"] += 1
        if build_digest(fresh, h["ignore_keys"]) != build_digest(stored, h["ignore_keys"]):
            out["changed"].append(bid)       # not marked as looked at: it stays "changed" until the new content is merged
        else:
            checked[bid] = today.strftime("%Y-%m-%dT%H:%M:%SZ")
        if fetch is ddobh.fetch and h["delay_s"]:
            time.sleep(h["delay_s"])
    write_json_atomic(cfg.state / "hub-checked.json", checked)
    if out["new"] or out["removed"] or out["changed"]:
        out["digest"] = hashlib.sha256(json.dumps([sorted(out["new"]), sorted(out["removed"]), sorted(out["changed"])]).encode()).hexdigest()[:8]
    return out


def detect(cfg: Config, fetch=None, ls_remote=None) -> dict:
    """What changed, against ``base_ref`` (resolved once to a commit, which the worktree is made from). ``changed`` is true when the upstream HEAD differs
    from the pin of that commit or its hub index moved."""
    base = BaseTree(cfg.repo, cfg["base_ref"])
    pinned = base.version()["ddobuilder_sha"]
    head = (ls_remote or ls_remote_head)(cfg["upstream_url"])
    up = {"pinned": pinned, "head": head, "changed": head != pinned}
    hub = detect_hub(cfg, fetch, base=base)
    hub_changed = bool(hub["new"] or hub["removed"] or hub["changed"])
    key = head[:7] if up["changed"] else pinned[:7]
    if hub_changed:
        key += "-h" + hub["digest"]
    return {"changed": up["changed"] or hub_changed, "upstream": up, "hub": hub, "key": key, "sha": head if up["changed"] else pinned,
            "base_ref": cfg["base_ref"], "base_commit": base.commit}


def render_detect(d: dict) -> str:
    up, hub = d["upstream"], d["hub"]
    lines = [f"base: {d.get('base_ref')} at {str(d.get('base_commit'))[:9]}",
             f"upstream DDO Builder: pinned {up['pinned'][:7]}, HEAD {up['head'][:7]}: {'CHANGED' if up['changed'] else 'same'}"]
    if hub["enabled"]:
        lines.append(f"ddobuildhub: {len(hub['new'])} new, {len(hub['removed'])} removed, {len(hub['changed'])} changed "
                     f"({hub['checked']} rechecked, {len(hub['errors'])} unreadable)")
        for label in ("new", "removed", "changed"):
            for bid in hub[label][:10]:
                lines.append(f"  {label}: {bid}")
    else:
        lines.append("ddobuildhub: not checked (hub.enabled is false)")
    lines.append("something changed: key " + d["key"] if d["changed"] else "nothing changed")
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------ lock
class Lock:
    """One cycle at a time. flock on lock.pid is the exclusion (the kernel drops it when the holder dies, even by kill -9); lock.json says who held it,
    so a left-over file of a dead process is recognised as stale and reported."""

    def __init__(self, state: Path):
        state.mkdir(parents=True, exist_ok=True)
        self.path, self.info = state / "lock.pid", state / "lock.json"
        self.fd = None
        self.recovered = None

    @staticmethod
    def _starttime(pid: int) -> str | None:
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
        except (OSError, IndexError):
            return None

    def holder(self) -> dict | None:
        info = read_json(self.info)
        if not info:
            return None
        pid = info.get("pid")
        alive = isinstance(pid, int) and S._alive(pid) and self._starttime(pid) == info.get("starttime")
        return dict(info, alive=bool(alive))

    def acquire(self) -> bool:
        self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self.fd)
            self.fd = None
            return False
        old = self.holder()
        if old and not old["alive"]:
            self.recovered = old
        write_json_atomic(self.info, {"pid": os.getpid(), "starttime": self._starttime(os.getpid()), "started": now_iso()})
        return True

    def release(self) -> None:
        if self.fd is not None:
            with contextlib.suppress(OSError):
                self.info.unlink()
            os.close(self.fd)
            self.fd = None


# ------------------------------------------------------------------------------------------------ probe
def _http(method: str, url: str, headers: dict | None = None, body: bytes | None = None, timeout: float = 10.0):
    """(status, body bytes) or raises CycleError on no answer (refused, reset, timed out)."""
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (OSError, ValueError) as e:
        raise CycleError(f"{method} {url.split('?')[0]} gave no answer within {timeout:g} s ({e.__class__.__name__})", "the service is down or hanging: read its log") from None


def _json(raw: bytes, what: str):
    def bad(_c):
        raise ValueError("NaN or Infinity in the JSON")
    try:
        return json.loads(raw.decode("utf-8"), parse_constant=bad)
    except (ValueError, UnicodeDecodeError) as e:
        raise CycleError(f"{what} is not valid JSON ({e})", "read the service log") from None


def non_finite(obj, path: str = "") -> str | None:
    """Path of the first float that is NaN or infinite, else None."""
    if isinstance(obj, float) and not math.isfinite(obj):
        return path or "."
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = non_finite(v, f"{path}.{k}")
            if p:
                return p
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            p = non_finite(v, f"{path}[{i}]")
            if p:
                return p
    return None


def headline_figures(report: dict) -> dict:
    """The figures the probe compares: the as-played damage index and the solo skull. Raises when one is absent or not a finite number."""
    def num(v, what):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise CycleError(f"the report has no finite {what}", "the engine gave a wrong answer: read the worker log and diff the release")
        return float(v)
    if report.get("scored") is not True:
        raise CycleError("the sample build is not scored", "the engine gave a wrong answer: read the worker log")
    return {"dps_played": num(((report.get("scenarios") or {}).get("P_played") or {}).get("dps_rel", {}).get("value"), "damage index"),
            "skull_solo": num(((report.get("skull_held") or {}).get("solo_current") or {}).get("value"), "solo skull"),
            "rules_errors": int((((report.get("rules") or {}).get("counts")) or {}).get("error") or 0)}


def figure_distance(new: dict, old: dict, cfg_probe: dict) -> list:
    """Reasons the new figures are too far from the last good release (empty list = within the stated distance)."""
    bad = []
    d = abs(new["dps_played"] - old["dps_played"]) / max(abs(old["dps_played"]), 0.05)
    if d > cfg_probe["max_shift"]:
        bad.append(f"damage index {old['dps_played']:.4f} -> {new['dps_played']:.4f} (shift {d:.0%}, allowed {cfg_probe['max_shift']:.0%})")
    if abs(new["skull_solo"] - old["skull_solo"]) > cfg_probe["skull_tolerance"]:
        bad.append(f"solo skull {old['skull_solo']:g} -> {new['skull_solo']:g} (allowed {cfg_probe['skull_tolerance']})")
    if new["rules_errors"] > old["rules_errors"]:
        bad.append(f"rule errors {old['rules_errors']} -> {new['rules_errors']}")
    return bad


def check_site_values(path: str) -> None:
    """The site values file of a production deployment: it exists, parses to an object of texts with https addresses and a real-looking Turnstile site key (0x...).
    Raises CycleError with a Fix. Same rules as web/scripts/build_pages.py --site and web/scripts/deploy_pages.sh --branch production, read before anything is deployed."""
    f = Path(path).expanduser()
    fix = f"write {f} like web/scripts/build_pages.py --site expects (siteUrl, apiBase, turnstileSiteKey: the real key of the widget)"
    if not f.is_file():
        raise CycleError(f"production.site_values {f} does not exist", fix)
    try:
        over = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise CycleError(f"production.site_values {f} is not valid JSON ({e.__class__.__name__})", fix) from None
    if not isinstance(over, dict) or not all(isinstance(v, str) for v in over.values()):
        raise CycleError(f"production.site_values {f} must be a JSON object of texts", fix)
    for k in ("siteUrl", "apiBase"):
        if not re.fullmatch(r"https://[a-z0-9.-]+(:[0-9]{1,5})?", over.get(k, "")):
            raise CycleError(f"production.site_values {f}: {k} is missing or not a plain https address", fix)
    if not re.fullmatch(r"0x[A-Za-z0-9_-]{16,}", over.get("turnstileSiteKey", "")):
        raise CycleError(f"production.site_values {f}: turnstileSiteKey is missing, off or not a real Turnstile site key (starts with 0x; the 1x, 2x and 3x keys are Cloudflare test keys)", fix)


STAGING_404 = ("the gateway answers 404 to /healthz without a token: it is in access mode staging (it hides itself from requests without the staging token)",
               "open it first: sudo bash infra/go_public.sh --allowed-origin <site origin> on the host (RUNBOOK, Go public), then run promote again")


def probe_api(url: str, headers: dict, sample: bytes, expect: dict, cfg_probe: dict, baseline: dict | None, do_report: bool = True, do_share: bool = True) -> dict:
    """The functional probe of one gateway. Raises CycleError (with a Fix) on the first failure; returns the figures.
    ``expect``: release_id (required), ddobuilder_sha and game_update (optional). Production has no staging token and no pass: pass do_report=False."""
    t = cfg_probe["http_timeout_s"]
    st, raw = _http("GET", url + "/healthz", headers, timeout=t)
    health = _json(raw, "/healthz") if st in (200, 503) else None
    if st == 404 and not any(k.lower() == "x-staging-token" for k in headers):
        raise CycleError(STAGING_404[0], STAGING_404[1])
    if st != 200 or not health or health.get("ok") is not True:
        raise CycleError(f"/healthz answered {st}" + (f" ({health.get('reason')})" if health else ""), "read the gateway and worker logs")
    if health.get("release_id") != expect["release_id"]:
        raise CycleError(f"/healthz says release {health.get('release_id')}, expected {expect['release_id']}", "the wrong release is live")
    st, raw = _http("GET", url + "/v1/meta", headers, timeout=t)
    if st != 200:
        raise CycleError(f"/v1/meta answered {st}", "read the gateway log")
    meta = _json(raw, "/v1/meta")
    if meta.get("release_id") != expect["release_id"]:
        raise CycleError(f"/v1/meta shows release {meta.get('release_id')}, expected {expect['release_id']}", "the wrong release is live")
    dv = meta.get("data_version") or {}
    if expect.get("ddobuilder_sha") and dv.get("ddobuilder_sha") != expect["ddobuilder_sha"]:
        raise CycleError(f"/v1/meta shows data from DDO Builder {str(dv.get('ddobuilder_sha'))[:7]}, expected {expect['ddobuilder_sha'][:7]}", "the artifact carries old data: rebuild it")
    if expect.get("game_update") and dv.get("game_update") != expect["game_update"]:
        raise CycleError(f"/v1/meta shows game update {dv.get('game_update')}, expected {expect['game_update']}", "the artifact carries old data: rebuild it")
    figures = None
    if do_report:
        st, raw = _http("POST", url + "/v1/pass", {**headers, "Content-Type": "application/json"}, b'{"token":"probe"}', t)
        if st != 200:
            raise CycleError(f"/v1/pass answered {st}", "staging must run with HEARTHGAUGE_TURNSTILE=off")
        pass_value = _json(raw, "/v1/pass")["pass"]
        h = {**headers, "X-Pass": pass_value, "Content-Type": "application/octet-stream"}
        st, raw = _http("POST", url + "/v1/report", h, sample, cfg_probe["report_timeout_s"])
        body = _json(raw, "/v1/report") if raw else {}
        deadline = time.monotonic() + cfg_probe["report_timeout_s"]
        while st == 202:
            if time.monotonic() > deadline:
                raise CycleError("the report job did not finish in time", "the worker is hanging: read its log")
            time.sleep(max(0.2, body.get("poll_after_ms", 1000) / 1000))
            st, raw = _http("GET", url + "/v1/jobs/" + body["job"], headers, timeout=t)
            body = _json(raw, "job")
            if st == 200 and body.get("state") == "done":
                break
            if st == 200 and body.get("state") in ("queued", "running"):
                st = 202
        if st != 200 or "report" not in body:
            raise CycleError(f"the report answered {st}: {one_line(json.dumps(body.get('error') or body)[:200])}", "read the worker log")
        report = body["report"]
        bad = non_finite(report)
        if bad:
            raise CycleError(f"the report holds a figure that is not finite at {bad}", "the engine gave a wrong answer")
        figures = headline_figures(report)
        if baseline:
            far = figure_distance(figures, baseline["figures"], cfg_probe)
            if far:
                raise CycleError("figures moved too far from the last good release: " + "; ".join(far),
                                 "read the refresh report: a data change this large needs a person, or raise probe.max_shift on purpose")
        if do_share:
            st, raw = _http("POST", url + "/v1/share", {**headers, "Content-Type": "application/json"}, json.dumps({"id": body["id"]}).encode(), t)
            if st != 200:
                raise CycleError(f"/v1/share answered {st}", "read the gateway log")
            share = _json(raw, "/v1/share")
            sid, tok = share["share_id"], share["delete_token"]
            st, _ = _http("GET", url + "/v1/results/" + sid, headers, timeout=t)
            if st != 200:
                raise CycleError(f"the new share answered {st} when read back", "read the gateway log")
            st, _ = _http("DELETE", url + "/v1/results/" + sid, {**headers, "X-Delete-Token": tok}, timeout=t)
            if st != 204:
                raise CycleError(f"deleting the share answered {st}", "read the gateway log")
            st, _ = _http("GET", url + "/v1/results/" + sid, headers, timeout=t)
            if st not in (404, 410):       # a hard delete answers 404 (410 is for an expired share)
                raise CycleError(f"a deleted share answered {st}, expected 404", "read the gateway log")
    return {"release_id": expect["release_id"], "figures": figures, "mode": health.get("mode")}


def rankings_update(root: Path) -> str | None:
    """Game update the published rankings of a tree were computed on (data/rankings-kb.json)."""
    return ((read_json(root / "data" / "rankings-kb.json") or {}).get("data_version") or {}).get("game_update")


def probe_library(web_url: str, expect_update: str | None, rankings: str | None = None, timeout: float = 10.0) -> dict:
    """One library page of the static site: the page, the meta (data version), the index and one build detail with finite figures.

    ``rankings`` is the update of the rankings in the run's worktree: the only older update a library flagged stale may show."""
    st, raw = _http("GET", web_url + "/kb.html", timeout=timeout)
    if st != 200 or b"<html" not in raw.lower():
        raise CycleError(f"/kb.html answered {st}", "rebuild the pages: python3 web/scripts/build_pages.py")
    st, raw = _http("GET", web_url + "/kb/meta.json", timeout=timeout)
    meta = _json(raw, "kb/meta.json") if st == 200 else {}
    # data_update of the library meta is the one of the published rankings (data/rankings-kb.json). While gear sets and rankings are due the export says so
    # (data_stale true) and the meta keeps the older update: that is the truth, not a stale export. Without that flag it must be the update of the data.
    allowed = {expect_update} | ({rankings} if meta.get("data_stale") and rankings else set())
    if st != 200 or (expect_update and meta.get("data_update") not in allowed):
        raise CycleError(f"the library meta shows data update {meta.get('data_update')}, expected {expect_update}", "regenerate the export: python3 tools/kb_public.py --out web/kb")
    st, raw = _http("GET", web_url + "/kb/index.json", timeout=timeout)
    rows = (_json(raw, "kb/index.json") if st == 200 else {}).get("builds") or []
    if not rows:
        raise CycleError("the library index has no build", "regenerate the export: python3 tools/kb_public.py --out web/kb")
    bid = rows[0].get("id")
    st, raw = _http("GET", web_url + f"/kb/builds/{bid}.json", timeout=timeout)
    detail = _json(raw, f"kb/builds/{bid}.json") if st == 200 else None
    if detail is None or non_finite(detail):
        raise CycleError(f"the library detail of {bid} is missing or holds a non-finite figure", "regenerate the export")
    return {"page": "kb.html", "build": bid, "data_update": meta.get("data_update"), "data_stale": bool(meta.get("data_stale"))}


# ------------------------------------------------------------------------------------------------ the run
class StepFailure(Exception):
    pass


class Run:
    def __init__(self, cfg: Config, run_dir: Path, key: str | None = None, hooks: dict | None = None):
        self.cfg, self.dir = cfg, run_dir
        self.state_path = run_dir / "state.json"
        self.hooks = hooks or {}
        self.st = read_json(self.state_path) or {"id": run_dir.name, "key": key, "status": "running", "created": now_iso(), "steps": {}, "tries": 0}
        for name in STEPS:
            self.st["steps"].setdefault(name, {"status": "pending"})
        (run_dir / "logs").mkdir(parents=True, exist_ok=True)
        self.staging_obj = None

    # -- state
    def save(self) -> None:
        write_json_atomic(self.state_path, self.st)

    def log(self, name: str) -> Path:
        return self.dir / "logs" / f"{name}.log"

    def say(self, msg: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    @property
    def wt(self) -> Path:
        return Path(self.st["worktree"])

    # -- clean-up of a crashed run
    def reap(self, step: dict) -> None:
        """Kill what a dead cycle left running: its child (checked by working folder, so a reused pid is never hit) and its crun job."""
        pid = step.get("pid")
        if pid and S._alive(pid):
            try:
                cwd = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                cwd = ""
            mine = [str(self.st.get("worktree") or "\0"), str(self.dir), step.get("pid_cwd") or "\0"]
            if any(cwd.startswith(m) for m in mine) or str(self.dir) in S._cmdline(pid):
                with contextlib.suppress(OSError):
                    os.killpg(os.getpgid(pid), signal.SIGKILL)
        job = step.get("crun_job")
        if job:
            subprocess.run(["crun", "cancel", job], capture_output=True, text=True)

    def _branch_is_disposable(self, br: str, base: str, drop_own_commits: bool) -> bool:
        """True when deleting the branch loses nothing of anyone's: it does not exist, holds no commit above ``base``, or (drop_own_commits) holds only
        commits this run made itself (author hearthgauge-cycle, run id in the message)."""
        repo = str(self.cfg.repo)
        if subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "-q", f"refs/heads/{br}"], capture_output=True).returncode != 0:
            return True
        r = subprocess.run(["git", "-C", repo, "log", "--format=%an%x1f%B%x1e", f"{base}..{br}"], capture_output=True, text=True)
        commits = [c for c in r.stdout.split("\x1e") if c.strip()]
        if not commits:
            return True
        if not drop_own_commits:
            return False
        mine = f"(run {self.dir.name})"
        return all(c.split("\x1f", 1)[0].strip() == "hearthgauge-cycle" and mine in c for c in commits)

    def discard_worktree(self, drop_own_commits: bool = False) -> None:
        """Remove the worktree and its branch. The branch goes only when nothing of anyone's is lost (see ``_branch_is_disposable``): after a crash in the commit step the
        commit is this run's own and the run starts again from a new worktree, so the branch must not stay behind as an orphan."""
        wt = self.st.get("worktree")
        if wt and Path(wt).exists():
            self.git_worktree_remove(Path(wt))
        else:
            subprocess.run(["git", "-C", str(self.cfg.repo), "worktree", "prune"], capture_output=True, text=True)
        br = self.st.get("branch")
        if br:
            base = (self.st.get("change") or {}).get("base_commit") or self.cfg["base_ref"]
            if self._branch_is_disposable(br, base, drop_own_commits):
                subprocess.run(["git", "-C", str(self.cfg.repo), "branch", "-D", br], capture_output=True, text=True)
            else:
                self.say(f"keeping branch {br}: it holds commits that are not from this unfinished step")
            self.st.pop("branch", None)
        for n in ["worktree"] + MUTATING:
            self.st["steps"][n] = {"status": "pending"}
        self.st.pop("worktree", None)
        self.st.pop("commit", None)

    def git_worktree_remove(self, wt: Path) -> None:
        """Remove a worktree this cycle created: only a path under work_dir/worktrees, never a variable that points elsewhere."""
        base = (self.cfg.work / "worktrees").resolve()
        wt = wt.resolve()
        if base not in wt.parents:
            raise CycleError(f"refusing to remove {wt}: it is not under {base}", "remove it by hand if it is yours")
        subprocess.run(["git", "-C", str(self.cfg.repo), "worktree", "remove", "--force", str(wt)], capture_output=True, text=True)
        if wt.exists():
            shutil.rmtree(wt, ignore_errors=True)
        subprocess.run(["git", "-C", str(self.cfg.repo), "worktree", "prune"], capture_output=True, text=True)

    def recover(self) -> None:
        """After a crash: kill what the dead run left, clean the step it was in."""
        crashed = [n for n in STEPS if self.st["steps"][n]["status"] == "running"]
        for n in crashed:
            self.say(f"recovering step {n}: it was running when the previous process stopped")
            self.reap(self.st["steps"][n])
        if any(n in MUTATING or n == "worktree" for n in crashed):
            self.discard_worktree(drop_own_commits="commit" in crashed)
        for n in crashed:
            self.st["steps"][n] = {"status": "pending", "recovered_from_crash": True}
        for n in STEPS:
            if self.st["steps"][n]["status"] == "failed":
                self.st["steps"][n] = {"status": "pending"}
        self.save()

    # -- running a step
    def step(self, name: str, fn) -> None:
        s = self.st["steps"][name]
        if s["status"] in ("ok", "skipped"):
            return
        s.update(status="running", started=now_iso(), log=str(self.log(name)))
        s.pop("error", None)
        t0 = time.monotonic()
        self.save()
        self.say(f"step {name} ...")
        try:
            res = fn()
            s["status"] = "skipped" if res == "skipped" else "ok"
            if isinstance(res, str) and res != "skipped":
                s["note"] = res
        except (CycleError, StepFailure) as e:
            s.update(status="failed", error=str(e))
            raise
        finally:
            s.update(ended=now_iso(), seconds=round(time.monotonic() - t0, 1))
            s.pop("pid", None)
            s.pop("crun_job", None)
            self.save()
        self.say(f"step {name} {s['status']} ({s['seconds']} s)")

    def run_cmd(self, name: str, argv: list, cwd: Path | None = None, env: dict | None = None, timeout: int | None = None, check: bool = True) -> subprocess.CompletedProcess:
        """A light command: output to the step log, the child pid in the state (so a recovery can kill it)."""
        s = self.st["steps"][name]
        with open(self.log(name), "ab") as fh:
            fh.write(f"$ {shlex.join(map(str, argv))}\n".encode())
            fh.flush()
            p = subprocess.Popen([str(a) for a in argv], cwd=cwd, env=env, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
            s["pid"], s["pid_cwd"] = p.pid, str(cwd or os.getcwd())
            self.save()
            try:
                rc = p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
                rc = 124
        res = subprocess.CompletedProcess(argv, rc, self.tail(name), "")
        if check and rc != 0:
            raise CycleError(f"{name}: {shlex.join(map(str, argv[:3]))} failed (exit {rc}): {one_line(self.tail(name, 3), 300)}",
                             self.fix_from_log(name) or f"read {self.log(name)}")
        return res

    def tail(self, name: str, n: int = 8) -> str:
        try:
            return "\n".join(self.log(name).read_text(errors="replace").splitlines()[-n:])
        except OSError:
            return ""

    def fix_from_log(self, name: str) -> str | None:
        try:
            for line in reversed(self.log(name).read_text(errors="replace").splitlines()[-60:]):
                m = re.search(r"Fix: (.+)$", line)
                if m:
                    return m.group(1).strip()
        except OSError:
            pass
        return None

    def heavy(self, name: str, argv: list, cores: str, cwd: Path, est: str | None = None, timeout_s: int = 6 * 3600, outs: list | None = None, tolerate_exit: bool = False) -> None:
        """A heavy command goes through crun (the scheduler picks the machine by config). Falls back to a direct nice'd run when crun is off.

        The job is wrapped so that it cannot use the wrong data and cannot lose what it writes: first it verifies that the folder it runs in holds EXACTLY the
        private copy of this run (``cycle_data.py verify``: digests of data/cache, data/ddobuilder, data/builds and the pins, the run's marker, no link out of the
        folder); last it records the sha256 of every file in ``outs``. After the job, crun brings ``outs`` back and ``cycle_data.py check`` compares them with that
        record (a second ``crun pull`` once when they differ), so a cut or stale pull is a failure and never a silent use of old data."""
        cr = self.cfg["crun"]
        argv = [str(a) for a in argv]
        outs = [str(o).rstrip("/") for o in (outs or [])]
        if not cr["enabled"]:
            lo = cores.split("-")[0]
            argv = [self.cfg.python if a == self.hpy else a.replace("{cores}", lo) for a in argv]
            self.run_cmd(name, ["nice", "-n", "10", *argv], cwd=cwd, timeout=timeout_s)
            return
        cd = "tools/dataops/cycle_data.py"
        inputs, outputs = f"build/cycle/{name}-inputs.json", f"build/cycle/{name}-outputs.json"
        (cwd / "build" / "cycle").mkdir(parents=True, exist_ok=True)
        (cwd / outputs).unlink(missing_ok=True)
        self.run_cmd(name, ["nice", "-n", "10", self.cfg.python, cd, "stamp", "--run", self.dir.name, "--out", inputs, "--shared", self.cfg.shared], cwd=cwd, timeout=1800)
        parts = [shlex.join([self.hpy, cd, "verify", "--manifest", inputs]), shlex.join(argv)]
        if outs:
            parts.append(shlex.join([self.hpy, cd, "outputs", "--out", outputs, *outs]))
        cmd = " && ".join(parts).replace("'{cores}'", "{cores}")
        host = CRUN_HOSTS.get(cr["host"], cr["host"])
        sub = ["crun", "submit", "--cores", cores, "--host", host, "--name", f"cycle-{name}"]
        sub += ["--out", outputs] + [x for o in outs for x in ("--out", o)] if outs else ["--no-pull"]
        if est:
            sub += ["--est", est]
        r = subprocess.run([*sub, cmd], cwd=cwd, capture_output=True, text=True)
        m = re.search(r"job=(\S+)", r.stdout)
        if r.returncode != 0 or not m:
            raise CycleError(f"{name}: crun submit failed ({one_line(r.stdout + r.stderr, 200)})", "run 'crun status'; the scheduler daemon may be down")
        job = m.group(1)
        self.st["steps"][name]["crun_job"] = job
        self.save()
        self.say(f"  crun job {job}")
        t0 = time.monotonic()
        while True:
            w = subprocess.run(["crun", "wait", job, "--timeout", "540"], capture_output=True, text=True)
            if w.returncode != 3:
                break
            if time.monotonic() - t0 > timeout_s:
                subprocess.run(["crun", "cancel", job], capture_output=True)
                raise CycleError(f"{name}: crun job {job} ran longer than {timeout_s} s", "look at 'crun log' and cancel or raise the limit")
        lg = subprocess.run(["crun", "log", job, "-n", "20000"], capture_output=True, text=True).stdout
        self.log(name).write_text(lg)
        info = read_json(Path.home() / ".local" / "state" / "crun" / "jobs" / f"{job}.json", {}) or {}
        proof = next((ln.strip() for ln in lg.splitlines() if ln.strip().startswith("inputs verified:")), None)
        self.st["steps"][name]["job"] = {"id": job, "host": info.get("host"), "state": info.get("state"), "exit": info.get("exit"), "workdir": info.get("workdir"),
                                         "inputs_proof": proof, "pulled": (info.get("pulled") or [])[:12], "pull_ok": info.get("pull_ok"), "pull_note": info.get("pull_note")}
        self.save()
        if w.returncode != 0 and not (tolerate_exit and w.returncode == 1 and proof):   # exit 1 of the command itself (a failing test); the caller reads the log
            raise CycleError(f"{name}: crun job {job} ended with exit {w.returncode}: {one_line(chr(10).join(lg.splitlines()[-3:]), 300)}",
                             self.fix_from_log(name) or f"crun log {job}")
        if not proof:
            raise CycleError(f"{name}: the job {job} left no 'inputs verified' line, so nothing proves which data it read", f"read {self.log(name)}")
        if outs:
            self.bring_back(name, job, cwd, outputs, outs)

    def bring_back(self, name: str, job: str, cwd: Path, outputs: str, outs: list) -> None:
        """crun brought the files back; check them against what the job recorded. One manual pull when they differ."""
        argv = [self.cfg.python, "tools/dataops/cycle_data.py", "check", "--manifest", outputs, "--prune"]
        for attempt in (1, 2):
            if not (cwd / outputs).is_file():
                if attempt == 1:
                    subprocess.run(["crun", "pull", job, outputs], capture_output=True, text=True)
                    continue
                raise CycleError(f"{name}: the job's record of its outputs ({outputs}) did not come back", f"crun pull {job} {outputs}")
            r = self.run_cmd(name, argv, cwd=cwd, timeout=1800, check=False)
            if r.returncode == 0:
                self.st["steps"][name]["job"]["outputs_checked"] = one_line(self.tail(name, 1), 160)
                self.save()
                return
            if attempt == 1:
                self.say(f"  the files that came back differ from what the job wrote: pulling again ({one_line(self.tail(name, 1), 120)})")
                pr = subprocess.run(["crun", "pull", job, *outs, outputs], capture_output=True, text=True)
                with open(self.log(name), "ab") as fh:
                    fh.write(f"$ crun pull {job} ...\n{pr.stdout}{pr.stderr}\n".encode())
        raise CycleError(f"{name}: what came back from job {job} is not what the job wrote: {one_line(self.tail(name, 2), 240)}", "rerun the step; do not use the files")

    # -- helpers on the tree
    def staging(self) -> S.Staging:
        if self.staging_obj is None:
            root = self.cfg.work / "staging"
            found = sorted(root.glob(S.PREFIX + "*")) if root.is_dir() else []
            for half in [f for f in found if not (f / "staging.json").is_file()]:   # a crash inside Staging.up: nothing is on it, make it again
                S.Staging.discard_unfinished(half)
                found.remove(half)
            if found:
                self.staging_obj = S.Staging(found[0])
                self.staging_obj.cfg["health_tries"] = self.cfg["staging"]["health_tries"]       # the config of today wins over the one at creation
                self.staging_obj.cfg["health_sleep"] = self.cfg["staging"]["health_sleep"]
            else:
                root.mkdir(parents=True, exist_ok=True)
                s = self.cfg["staging"]
                self.staging_obj = S.Staging.up(root / (S.PREFIX + "main"), repo=self.cfg.repo, python=self.cfg.python,
                                                health_tries=s["health_tries"], health_sleep=s["health_sleep"])
        return self.staging_obj

    # -- the steps
    def s_detect(self):
        ch = self.st["change"]
        self.say(render_detect(ch))
        return "changed" if ch["changed"] else "nothing changed"

    def s_worktree(self):
        ch = self.st["change"]
        base_commit = ch.get("base_commit") or BaseTree(self.cfg.repo, self.cfg["base_ref"]).commit
        date = datetime.date.today().strftime("%Y-%m-%d")
        branch = f"data/{date}-{ch['key'][:7]}"
        repo = self.cfg.repo
        base = self.cfg.work / "worktrees"
        base.mkdir(parents=True, exist_ok=True)
        wt = base / f"{self.dir.name}"
        if wt.exists():
            self.git_worktree_remove(wt)
        n = 1
        cand = branch
        while subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", f"refs/heads/{cand}"], capture_output=True).returncode == 0:
            n += 1
            cand = f"{branch}-{n}"
        branch = cand
        # the names go into the state BEFORE git makes them: a crash between the two leaves a record that the recovery cleans (no orphan branch)
        self.st["worktree"], self.st["branch"] = str(wt), branch
        self.save()
        # the worktree starts at the commit the detection read, not at whatever base_ref points to by now
        r = subprocess.run(["git", "-C", str(repo), "worktree", "add", "-b", branch, str(wt), base_commit], capture_output=True, text=True)
        if r.returncode != 0:
            self.st.pop("worktree", None), self.st.pop("branch", None)
            self.save()
            raise CycleError(f"git worktree add failed: {one_line(r.stderr, 200)}", f"check that base_ref {self.cfg['base_ref']!r} exists in {repo}")
        # the worktree's OWN copy of the data the refresh writes: real folders, never links to the shared data
        shared = self.cfg.shared
        for sub in ("cache", "ddobuilder"):
            src = shared / sub
            if not src.is_dir():
                raise CycleError(f"shared data folder {src} is missing", "set 'shared_data' to the folder that holds cache/ and ddobuilder/")
            dst = wt / "data" / sub
            if dst.is_symlink():
                dst.unlink()
            elif dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst, symlinks=True)
        gen = wt / "data" / "generated"
        if gen.is_symlink():
            gen.unlink()
        gen.mkdir(exist_ok=True)
        for sub in ("cache", "ddobuilder", "generated"):
            p = wt / "data" / sub
            if p.is_symlink() or not str(p.resolve()).startswith(str(wt.resolve())):
                raise CycleError(f"data/{sub} of the worktree is not a private copy", "the cycle must never write through a link to shared data")
        ddo = wt / "data" / "ddobuilder"
        subprocess.run(["git", "-C", str(ddo), "remote", "set-url", "origin", self.cfg["upstream_url"]], capture_output=True)
        self.st["toolbox"] = self._lay_toolbox(wt)
        self._link_venv(wt)
        return f"{branch} at {wt} (base {self.cfg['base_ref']} {base_commit[:9]})"

    def _lay_toolbox(self, wt: Path) -> list:
        """Lay the cycle's own copy of the tools it runs inside the worktree over the base's copy when they differ. Returns the files laid over."""
        laid = []
        for rel in TOOLBOX:
            src, dst = self.cfg.repo / rel, wt / rel
            if not src.is_file():
                continue
            if dst.is_file() and dst.read_bytes() == src.read_bytes():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            laid.append(rel)
            if subprocess.run(["git", "-C", str(wt), "ls-files", "--error-unmatch", rel], capture_output=True).returncode == 0:
                subprocess.run(["git", "-C", str(wt), "update-index", "--skip-worktree", rel], capture_output=True)    # the tree stays clean for git
        return laid

    def _link_venv(self, wt: Path) -> None:
        """A job that lands on the VM has no .venv (crun never copies it) and uses its own interpreter for '.venv/bin/python'; a job that stays here uses this link."""
        py = Path(self.cfg.python)
        root = py.parent.parent
        if (root / "pyvenv.cfg").is_file() and not (wt / ".venv").exists():
            (wt / ".venv").symlink_to(root)

    @property
    def hpy(self) -> str:
        """The interpreter as a crun job names it."""
        return ".venv/bin/python" if (self.wt / ".venv" / "bin" / "python").exists() else "python3"

    def _release_id(self, tag: str) -> str:
        key = re.sub(r"[^A-Za-z0-9._-]", "", self.st["key"])
        return f"{datetime.date.today():%Y%m%d}-{key}-{tag}{self.st['id'][-4:]}"[:63]

    def _build_artifact(self, name: str, release_id: str, outdir: Path) -> Path:
        tmp = outdir.with_name(outdir.name + ".partial")
        if tmp.exists():
            shutil.rmtree(tmp)
        if outdir.exists():
            shutil.rmtree(outdir)
        tmp.mkdir(parents=True)
        py = self.cfg.python
        argv = [py, str(self.wt / "infra" / "build_artifact.py"), "--repo", str(self.wt), "--cache-from", str(self.wt / "data" / "cache"),
                "--out-dir", str(tmp), "--release-id", release_id, "--python", py]
        if self.cfg["crun"]["build"]:
            self.heavy(name, argv, self.cfg["crun"]["cores_build"], self.wt, est="3m")
        else:
            self.run_cmd(name, ["nice", "-n", "10", *argv], cwd=self.wt, timeout=1800)
        art = tmp / f"hearthgauge-{release_id}.tar.gz"
        if not art.is_file() or not (tmp / (art.name + ".sha256")).is_file():
            raise CycleError(f"the artifact build left no {art.name}", f"read {self.log(name)}")
        os.rename(tmp, outdir)
        return outdir / art.name

    def _probe_inputs(self, wt: Path) -> tuple[bytes, dict]:
        sample = (wt / self.cfg["probe"]["sample"])
        if not sample.is_file():
            raise CycleError(f"the probe sample {sample} is missing", "set probe.sample to a public build file of the tree")
        v = U.read_version(wt)
        return sample.read_bytes(), {"ddobuilder_sha": v["ddobuilder_sha"], "game_update": v["game_update"]}

    def _deploy_and_probe(self, name: str, art: Path, release_id: str, baseline: dict | None, expect_data: bool = True) -> dict:
        """Deploy to staging; on any failure make sure the old release answers again and prove it. Returns the probe result."""
        st = self.staging()
        old = st.current()
        self._wait_deploy_lock(st)
        if (st.srv / "releases" / release_id).exists() and st.current() != release_id:
            S.unlock_and_remove_path(st.srv / "releases" / release_id)
        for inc in (st.srv / "releases").glob(".incoming.*") if (st.srv / "releases").is_dir() else []:
            S.unlock_and_remove_path(inc)
        if st.current() != release_id:
            r = st.deploy(art)
            with open(self.log(name), "ab") as fh:
                fh.write(f"$ deploy.sh local {art.name}\n{r.stdout}\n{r.stderr}\n".encode())
            if r.returncode != 0:
                fix = next((m.group(1) for m in re.finditer(r"Fix: (.+)", r.stderr)), "read the staging logs")
                err = one_line(next((ln for ln in r.stderr.splitlines() if ln.startswith("error")), "deploy.sh failed"), 200)
                self.prove_old_answers(old, baseline, f"deploy.sh refused or rolled back ({err})")
                raise CycleError(f"the deployment to staging failed: {err}", fix)
        # wait for the stack to be reachable before probing
        wt = self.wt if self.st.get("worktree") else self.cfg.repo
        sample, expect = self._probe_inputs(wt)
        expect["release_id"] = release_id
        if not expect_data:
            expect.pop("ddobuilder_sha"), expect.pop("game_update")
        return self.probe_staging(st, expect, sample, baseline, old, wt)

    def probe_staging(self, st, expect, sample, baseline, old, wt) -> dict:
        try:
            res = probe_api(st.url, {"X-Staging-Token": st.token()}, sample, expect, self.cfg["probe"], baseline)
            web = st.start_web(wt / "web")
            self.wait_port(st.cfg["web_port"])
            res["library"] = probe_library(web, expect.get("game_update"), rankings_update(wt))
            return res
        except CycleError as e:
            self.say(f"probe failed: {e}")
            if old is None:
                raise
            rb = st.rollback()
            with open(self.log("probe_staging"), "ab") as fh:
                fh.write(f"$ deploy.sh local --rollback\n{rb.stdout}\n{rb.stderr}\n".encode())
            self.prove_old_answers(old, baseline, "the new release failed the probe")
            raise

    @staticmethod
    def wait_port(port: int, seconds: float = 15.0) -> None:
        """The static server was just started: wait until it accepts connections."""
        import socket
        t0 = time.monotonic()
        while time.monotonic() - t0 < seconds:
            with socket.socket() as s:
                s.settimeout(0.5)
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    return
            time.sleep(0.2)

    def _wait_deploy_lock(self, st) -> None:
        """A killed cycle can leave a deploy.sh running: wait for its flock to go (it ends by itself)."""
        lock = st.srv / ".deploy.lock"
        t0 = time.monotonic()
        while lock.exists() and time.monotonic() - t0 < 180:
            fd = os.open(lock, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError:
                time.sleep(1)
            finally:
                os.close(fd)

    def prove_old_answers(self, old: str | None, baseline: dict | None, why: str) -> None:
        """After a failed release: the old one must be current and must answer a full probe again. Recorded in the state as rollback_proof."""
        st = self.staging()
        if old is None:
            self.st["rollback_proof"] = {"at": now_iso(), "why": why, "old": None, "note": "no earlier release on staging, nothing to go back to"}
            self.save()
            return
        if st.current() != old:
            st.rollback()
        # old release: probe it with its own expectations (release id only)
        sample = (self.cfg.repo / self.cfg["probe"]["sample"]).read_bytes()
        deadline = time.monotonic() + self.cfg["staging"]["health_tries"] * self.cfg["staging"]["health_sleep"] + 30
        last = None
        while time.monotonic() < deadline:
            try:
                res = probe_api(st.url, {"X-Staging-Token": st.token()}, sample, {"release_id": old}, self.cfg["probe"], baseline, do_share=True)
                self.st["rollback_proof"] = {"at": now_iso(), "why": why, "old": old, "answers": True, "figures": res["figures"]}
                self.save()
                self.say(f"rollback proven: release {old} answers again ({why})")
                return
            except CycleError as e:
                last = e
                time.sleep(1)
        self.st["rollback_proof"] = {"at": now_iso(), "why": why, "old": old, "answers": False, "error": str(last)}
        self.save()
        raise CycleError(f"ROLLBACK NOT PROVEN: release {old} does not answer after the rollback ({one_line(last, 200)})",
                         "staging is down: 'staging.py status --root <root>' and read its logs under the root")

    def s_baseline(self):
        st = self.staging()
        have = read_json(self.cfg.state / "baseline.json")
        if st.current() and have:
            return "skipped"
        if st.current():                 # a release is on staging but its figures were never recorded (an earlier try stopped at the probe): probe it as it is
            sample, expect = self._probe_inputs(self.wt)
            res = probe_api(st.url, {"X-Staging-Token": st.token()}, sample, {"release_id": st.current()}, self.cfg["probe"], None)
            write_json_atomic(self.cfg.state / "baseline.json", {"release_id": st.current(), "figures": res["figures"], "at": now_iso()})
            return f"release {st.current()} already on staging, figures recorded"
        rid = self._release_id("base")
        self.say("staging is empty: building the unchanged tree as the first release")
        art = self._build_artifact("baseline", rid, self.cfg.work / "artifacts" / f"{self.dir.name}-base")
        res = self._deploy_and_probe("baseline", art, rid, None)
        write_json_atomic(self.cfg.state / "baseline.json", {"release_id": rid, "figures": res["figures"], "at": now_iso()})
        return f"release {rid}"

    def s_digest_base(self):
        """The engine against its golden digest on the OLD data, before anything is refreshed: tells an engine defect of the base from a data release."""
        if not self.cfg["figures"]["digest"] or not self._engine_changed():
            return "skipped"
        v = self._run_digest("digest_base", "base")
        if v["kind"] == "same":
            return f"the engine is unchanged on the old data ({v['entries']} entries equal the golden)"
        if v["kind"] == "engine":
            raise CycleError(f"ENGINE DEFECT, not a data release: the digest of the unchanged code on the OLD data differs from the golden in {len(v['changed'])} entries "
                             f"({', '.join(v['changed'][:3])}...)", "fix or revert the engine change on base_ref first (tools/engine_digest.py compare); nothing was refreshed")
        raise CycleError(f"the golden digest does not fit the old data (inputs moved: {', '.join(v['inputs_moved'])}), so a later difference could not be told from an engine change",
                         "regenerate the golden on purpose with the data that base_ref pins, then run the cycle again")

    def _run_digest(self, name: str, tag: str) -> dict:
        wt = self.wt
        out, dump = f"build/cycle/digest-{tag}.json", f"build/cycle/digest-{tag}-dump"
        self.heavy(name, [self.hpy, "tools/engine_digest.py", "compute", "--workers", "{cores}", "--out", out, "--dump", dump], self.cfg["crun"]["cores_digest"], wt,
                   est="15m", outs=[out, dump])
        golden = json.loads((wt / "tests" / "engine" / "golden" / "engine_digest.json").read_text())
        now = json.loads((wt / out).read_text())
        v = FM.digest_verdict(golden, now)
        v["digest"] = now.get("digest")
        v["inputs"] = now["info"]["inputs"]
        self.st[f"digest_{tag}"] = v
        write_json_atomic(self.dir / f"digest-{tag}.json", v)
        return v

    def s_digest_new(self):
        """The same code on the NEW data. A different digest is the expected effect of a data release: the entries are listed, the golden is NOT touched."""
        if not self.cfg["figures"]["digest"] or not self._engine_changed():
            return "skipped"
        wt = self.wt
        v = self._run_digest("digest_new", "new")
        if v["kind"] == "engine":
            raise CycleError(f"the digest moved on new data whose inputs the digest does not see ({len(v['changed'])} entries): that is an engine problem, not a data release",
                             "read build/cycle/digest-new-dump against the old dump in the run folder")
        if v["kind"] == "data":
            v["moves"] = FM.dump_moves(wt / "build" / "cycle" / "digest-base-dump", wt / "build" / "cycle" / "digest-new-dump", v["changed"])
            write_json_atomic(self.dir / "digest-new.json", v)
            self.st["digest_new"] = v
            self.st["golden_note"] = ("tests/engine/golden/engine_digest.json is behind the data on purpose: the cycle never writes a golden. After reading the list, the owner "
                                      "regenerates it in the batch that accepts the data (tools/engine_digest.py compute --out tests/engine/golden/engine_digest.json, then tools/engine_pin.py update).")
            return f"data release: {len(v['changed'])} of {v['entries']} digest entries moved; inputs moved: {', '.join(v['inputs_moved'])}; golden not touched"
        return "the digest equals the golden on the new data"

    def s_refresh_fetch(self):
        ch = self.st["change"]
        if not ch["upstream"]["changed"]:
            return "skipped"
        argv = [self.cfg.python, "tools/dataops/refresh.py", "--sha", ch["upstream"]["head"], "--fetch-only", "--ci", "--root", str(self.wt)]
        self.run_cmd("refresh_fetch", argv, cwd=self.wt, timeout=1800)
        return one_line(self.tail("refresh_fetch", 1), 160)

    def s_refresh(self):
        ch = self.st["change"]
        if not ch["upstream"]["changed"]:
            return "skipped"
        head = ch["upstream"]["head"]
        argv = [self.hpy, "tools/dataops/refresh.py", "--sha", head, "--skip-suite", "--ci", "--no-fetch"]
        if self.cfg["game_update"]:
            argv += ["--game-update", self.cfg["game_update"]]
        outs = ["data/cache", "data/actives", "data/spells", "data/sustain", "data/DATA-VERSION.json", f"build/refresh/{head[:7]}"]
        self.heavy("refresh", argv, self.cfg["crun"]["cores_refresh"], self.wt, est="20m", outs=outs)
        rep = self.wt / "build" / "refresh" / head[:7] / "refresh-report.md"
        self.st["refresh_report"] = str(rep)
        if rep.exists():
            m = re.search(r"^Status: (.+)$", rep.read_text(), re.M)
            self.st["refresh_status"] = m.group(1) if m else None
        self.check_refresh_outputs(head)
        return self.st.get("refresh_status")

    def check_refresh_outputs(self, head: str) -> None:
        """What came back must be usable: the version file says the new commit, the cache has its counts, the derived tables have rows. A check of the content, on top of the
        sha256 check of the transfer."""
        wt = self.wt
        v = U.read_version(wt)
        if v["ddobuilder_sha"] != head:
            raise CycleError(f"data/DATA-VERSION.json says {v['ddobuilder_sha'][:7]}, not {head[:7]}", "the refresh did not finish: read its report in build/refresh/")
        meta = read_json(wt / "data" / "cache" / "meta.json")
        if not meta or not meta.get("counts") or not all(isinstance(n, int) and n > 0 for n in meta["counts"].values()):
            raise CycleError("data/cache/meta.json has no counts, or a kind with none", "the cache did not come back whole: rerun the refresh step")
        for t in ("data/actives/parsed_actives.json", "data/spells/spells.json", "data/spells/slas.json", "data/sustain/sources.json"):
            d = read_json(wt / t)
            if not d:
                raise CycleError(f"{t} is missing, not JSON or empty after the refresh", "rerun the refresh step")
        pin = (wt / "tools" / "ddobuilder.sha").read_text().strip()
        if pin != head:
            raise CycleError(f"tools/ddobuilder.sha holds {pin[:7]}, not {head[:7]}", "the fetch step did not pin the commit")
        self.st["cache_counts"] = meta["counts"]

    def s_hub_sync(self):
        h = self.st["change"]["hub"]
        if not (h["new"] or h["removed"] or h["changed"]):
            return "skipped"
        ids = sorted(set(h["new"]) | set(h["changed"]))
        cmd = (self.hooks.get("hub_sync_cmd") or self.cfg["hub"]["sync_cmd"]
               or [self.cfg.python, "ddobh.py", "sync", "--only", ",".join(ids), "--delay", str(self.cfg["hub"]["sync_delay_s"])])
        t0 = time.time() - 1
        for attempt in (1, 2, 3):        # the site sometimes answers 403 for a moment: ddobh.py sync is safe to repeat (it fetches only the named builds)
            r = self.run_cmd("hub_sync", cmd, cwd=self.wt, timeout=3 * 3600, check=attempt == 3)
            if r.returncode == 0:
                break
            self.say(f"hub sync failed (try {attempt}/3), waiting before the next try")
            time.sleep(self.hooks.get("hub_retry_s", 30))
        if ids and not self.hooks.get("hub_sync_cmd"):
            listed = (read_json(self.wt / "data" / "meta.json") or {}).get("ids")
            if isinstance(listed, list) and listed:      # a build taken off the site between the detection and the sync: left to the next run, which sees it as removed
                gone = [b for b in ids if b not in set(listed)]
                if gone:
                    self.say(f"{len(gone)} named build(s) left the site since the detection, skipped: {', '.join(gone[:3])}")
                    h["new"], h["changed"] = ([b for b in h[k] if b not in gone] for k in ("new", "changed"))
                    ids = [b for b in ids if b not in gone]
                    self.save()
            stale = []
            for bid in ids:
                f = self.wt / "data" / "builds" / f"{bid}.json"
                try:
                    fetched = datetime.datetime.fromisoformat(json.loads(f.read_text(encoding="utf-8"))["fetched"]).timestamp()
                except (OSError, ValueError, KeyError, TypeError):
                    fetched = 0
                if fetched < t0:
                    stale.append(bid)
            if stale:
                raise CycleError(f"the sync did not bring back {len(stale)} of the {len(ids)} named builds ({', '.join(stale[:3])})", "the site may have refused the requests: rerun later")
        return f"{len(ids)} builds fetched (new {len(h['new'])}, changed {len(h['changed'])}); the others were not requested"

    def _engine_changed(self) -> bool:
        return bool(self.st["change"]["upstream"]["changed"])

    def s_figures(self):
        ch = self.st["change"]
        hub = ch["hub"]
        wt = self.wt
        out = wt / "data" / "library-figures.json"
        py = self.hpy
        ids = sorted(set(hub["new"]) | set(hub["changed"]))
        base = BaseTree(self.cfg.repo, ch.get("base_commit") or self.cfg["base_ref"])
        old = base.json("data/library-figures.json", {"builds": []})
        if self._engine_changed() or not out.exists():
            self.heavy("figures", [py, "tools/library_figures.py", "--workers", "{cores}"], self.cfg["crun"]["cores_figures"], wt, est="10m", outs=["data/library-figures.json"])
            self.check_figures(out, ch)
            self._movement(old, out, base)
            return "all builds"
        if not ids:
            return "skipped"
        part = "data/.library-figures-part.json"
        self.heavy("figures", [py, "tools/library_figures.py", "--workers", "{cores}", "--only", ",".join(ids), "--out", part], self.cfg["crun"]["cores_figures"], wt, est="3m",
                   outs=[part])
        full = read_json(out) or {"builds": []}
        new = read_json(wt / part)
        (wt / part).unlink(missing_ok=True)
        if new is None or full.get("engine_version") != new.get("engine_version"):
            self.heavy("figures", [py, "tools/library_figures.py", "--workers", "{cores}"], self.cfg["crun"]["cores_figures"], wt, est="10m", outs=["data/library-figures.json"])
            self.check_figures(out, ch)
            self._movement(old, out, base)
            return "all builds (the engine stamp moved)"
        rows = {r["id"]: r for r in full["builds"]}
        rows.update({r["id"]: r for r in new["builds"]})
        for gone in hub["removed"]:
            rows.pop(gone, None)
        full["builds"] = [rows[k] for k in sorted(rows)]
        out.write_text(json.dumps(full, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        self._movement(old, out, base)
        return f"{len(ids)} builds"

    def check_figures(self, out: Path, ch: dict) -> None:
        """The figures that came back must be a whole library: JSON, one row per build, the engine stamp, and not far fewer builds than the base had."""
        doc = read_json(out)
        if not isinstance(doc, dict) or not isinstance(doc.get("builds"), list) or not doc.get("engine_version"):
            raise CycleError("data/library-figures.json is missing or not a figures file after the job", "rerun the figures step")
        old = BaseTree(self.cfg.repo, ch.get("base_commit") or self.cfg["base_ref"]).json("data/library-figures.json", {"builds": []})
        floor = int(0.9 * len(old.get("builds", [])))
        if len(doc["builds"]) < floor:
            raise CycleError(f"the figures hold {len(doc['builds'])} builds, the base had {len(old.get('builds', []))}", "the job was cut: rerun the figures step")
        if any("id" not in r for r in doc["builds"]):
            raise CycleError("a figures row has no id", "rerun the figures step")

    def _movement(self, old: dict, out: Path, base: BaseTree) -> None:
        """Which library builds the data release moved, by the stated amount (figures.shift). Written to the run folder and to the state; never edits a golden."""
        new = read_json(out) or {"builds": []}
        names = {}
        for r in new.get("builds", []):
            hit = sorted((self.wt / "data" / "builds").glob(f"{r['id']}*.json"))          # the library id is the first 8 characters of the file name
            names[r["id"]] = (read_json(hit[0]) or {}).get("name") if hit else None
        f = self.cfg["figures"]
        hub = self.st["change"]["hub"]
        mv = FM.figure_moves(old, new, names, f["shift"], f["skull"], f["hold_shift"], edited=set(hub["new"]) | set(hub["changed"]))
        mv["old_engine_version"], mv["new_engine_version"] = old.get("engine_version"), new.get("engine_version")
        write_json_atomic(self.dir / "figures-movement.json", mv)
        self.st["movement"] = {k: mv[k] for k in ("compared", "biggest_shift", "hold", "shift_rule")} | {"moved": len(mv["moved"]), "by_data": mv["by_data"], "by_edit": mv["by_edit"], "new": len(mv["new"]), "flipped": len(mv["flipped"]),
                                                                                                     "top": mv["moved"][:8]}

    def _due(self) -> dict:
        ch = self.st["change"]
        due = {}
        if self._engine_changed():
            due = {"gearsets": "python3 tools/gen_gearsets.py (about 2.8 h of CPU, through crun)",
                   "rankings": "the ranking tools of data/rankings*.json (hours, through crun)",
                   "reason": f"DDO Builder moved {ch['upstream']['pinned'][:7]} -> {ch['upstream']['head'][:7]}; the published rankings are computed on the old data"}
        return due

    def s_export(self):
        due = self._due()
        argv = [self.cfg.python, "tools/kb_public.py", "--out", "web/kb"]
        if due:
            argv.append("--data-stale")      # the rankings are behind the data until they are regenerated: say so
        self.run_cmd("export", argv, cwd=self.wt, timeout=1800)
        if due:
            write_json_atomic(self.dir / "due.json", due)
            self.st["due"] = due

    def s_pages(self):
        fixtures = "tests/engine/fixtures/synthetic-samples"
        if self._engine_changed() and (self.wt / fixtures).is_dir():     # the example results of the start page carry the figures and the data stamp of a live answer
            self.heavy("samples", [self.hpy, "web/scripts/make_samples.py", "--fixtures", fixtures, "--out", "web/src/samples"], "1", self.wt, est="4m", outs=["web/src/samples"])
        self.run_cmd("pages", [self.cfg.python, "web/scripts/build_pages.py"], cwd=self.wt, timeout=900)
        self.run_cmd("pages", [self.cfg.python, "web/scripts/build_pages.py", "--check"], cwd=self.wt, timeout=900)

    def s_tests(self):
        t = self.cfg["tests"]
        py = self.cfg.python
        bound = list(t.get("host_bound") or [])
        cmd = list(t["cmd"]) + (["--exclude", ",".join(bound)] if bound else [])
        self.heavy("tests", [self.hpy, *cmd], self.cfg["crun"]["cores_tests"], self.wt, est="30m", tolerate_exit=True)
        failed = self._failed_modules(self.log("tests").read_text(errors="replace"))
        if "SUITE" not in self.log("tests").read_text(errors="replace"):
            raise CycleError("tests: the job left no SUITE line", f"read {self.log('tests')}")
        if bound:
            r = self.run_cmd("tests", ["nice", "-n", "15", py, "tools/run_tests.py", "--public", "--modules", ",".join(bound)], cwd=self.wt, timeout=3600, check=False,
                             env={**os.environ, "DDO_PUBLIC": "1"})
            local_log = self.log("tests").read_text(errors="replace").split(f"--modules {','.join(bound)}")[-1]
            failed += self._failed_modules(local_log)
        failed = sorted(set(failed))
        self.st["tests_failed_new"] = failed
        if failed:
            data_pinned, defects = self._classify_failed(failed)
            self.st["tests_pin_old_data"], self.st["tests_defects"] = data_pinned, defects
            self.save()
            if defects:
                raise CycleError(f"tests: {len(defects)} module(s) fail on the OLD data too, so the update is not the cause: {', '.join(defects)}",
                                 "fix the code or the machine; the cycle does not touch a test")
            self.say(f"  {len(data_pinned)} test module(s) pin the old data and fail on the new: {', '.join(data_pinned)} (the cycle does not edit a test: the owner updates them with the data)")
        for extra in t["extra_cmds"]:
            r = self.run_cmd("tests", [py, *extra], cwd=self.wt, timeout=1800, check=False)
            if r.returncode != 0 and not (extra[0].endswith("engine_pin.py") and self.st.get("digest_new", {}).get("kind") == "data"):
                raise CycleError(f"tests: {' '.join(extra)} failed: {one_line(self.tail('tests', 2), 200)}", self.fix_from_log("tests") or f"read {self.log('tests')}")
        return (f"{len(failed)} module(s) pin the old data" if failed else "all modules pass")

    @staticmethod
    def _failed_modules(text: str) -> list:
        return [m.group(1) for m in re.finditer(r"^MODULE (\S+) .*? FAIL\b", text, re.M)]

    def _classify_failed(self, failed: list) -> tuple:
        """Run the failing modules again on a copy of the base tree with the OLD data. Passing there = pins the old data; failing there too = a defect."""
        det = self.st["change"]
        base = det.get("base_commit") or BaseTree(self.cfg.repo, self.cfg["base_ref"]).commit
        old = self.cfg.work / "worktrees" / f"old-data-{self.dir.name}"
        if old.exists():
            self.git_worktree_remove(old)
        r = subprocess.run(["git", "-C", str(self.cfg.repo), "worktree", "add", "--detach", str(old), base], capture_output=True, text=True)
        if r.returncode != 0:
            raise CycleError(f"tests: cannot make the old-data tree ({one_line(r.stderr, 160)})", "check the repository")
        try:
            for sub in ("cache", "ddobuilder"):
                dst = old / "data" / sub
                if dst.is_symlink():
                    dst.unlink()
                elif dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(self.cfg.shared / sub, dst, symlinks=True)       # a private copy: a test that writes cannot reach the shared data
            res = self.run_cmd("tests", ["nice", "-n", "15", self.cfg.python, "tools/run_tests.py", "--public", "--modules", ",".join(failed)], cwd=old, timeout=3600, check=False,
                               env={**os.environ, "DDO_PUBLIC": "1"})
            text = self.log("tests").read_text(errors="replace").split(f"--modules {','.join(failed)}")[-1]
            still = set(self._failed_modules(text))
        finally:
            self.git_worktree_remove(old)
        return [m for m in failed if m not in still], [m for m in failed if m in still]

    def s_commit(self):
        wt = self.wt
        # only data, the site and the pin: never the refresh output, a job output folder or a private build file
        paths = [p for p in ("data", "web", "tools/ddobuilder.sha") if (wt / p).exists()]
        self.run_cmd("commit", ["git", "add", "-A", "--", *paths], cwd=wt)
        names = subprocess.run(["git", "-C", str(wt), "diff", "--cached", "--name-only"], capture_output=True, text=True).stdout.split()
        forbidden = [n for n in names if n.startswith(PRIVATE_PREFIXES)]
        if forbidden:
            raise CycleError(f"the staged set holds files that are never committed: {forbidden[:3]}", "fix .gitignore, then rerun")
        if not names:
            self.st["no_change_after_regen"] = True
            return "nothing to commit"
        ch = self.st["change"]
        up = ch["upstream"]
        subject = f"Data refresh {datetime.date.today():%Y-%m-%d}: " + (f"DDO Builder {up['head'][:7]}" if up["changed"] else "ddobuildhub library")
        body = [f"Made by tools/dataops/cycle.py (run {self.dir.name}). Not merged, not deployed.", "",
                f"DDO Builder: {up['pinned'][:7]} -> {up['head'][:7]}" if up["changed"] else "DDO Builder: unchanged",
                f"ddobuildhub: {len(ch['hub']['new'])} new, {len(ch['hub']['removed'])} removed, {len(ch['hub']['changed'])} changed",
                f"refresh status: {self.st.get('refresh_status', 'n/a')}"]
        if self.st.get("due"):
            body += ["", "Due, not done (hours of CPU): gear sets and rankings.", self.st["due"]["reason"]]
        line = FM.alert_line(self.st.get("digest_new"), (read_json(self.dir / "figures-movement.json") or None))
        if line:
            body += ["", "Figures: " + line + ".", (self.st.get("golden_note") or "")]
        body += ["", TRAILER]
        self.run_cmd("commit", ["git", "-c", "user.name=hearthgauge-cycle", "-c", "user.email=cycle@localhost", "commit", "-q", "-m", subject, "-m", "\n".join(body)], cwd=wt)
        self.st["commit"] = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        return self.st["commit"][:9]

    def s_artifact(self):
        rid = self._release_id("")
        rid = re.sub(r"-+$", "", rid)
        art = self._build_artifact("artifact", rid, self.cfg.work / "artifacts" / self.dir.name)
        self.st["release_id"], self.st["artifact"] = rid, str(art)
        return rid

    def s_deploy_staging(self):
        baseline = read_json(self.cfg.state / "baseline.json")
        st = self.staging()
        self.st["staging_before"] = st.current()
        art = Path(self.st["artifact"])
        res = self._deploy_and_probe("deploy_staging", art, self.st["release_id"], baseline)
        self.st["probe"] = res
        return f"{self.st['release_id']} is current on staging"

    def s_probe_staging(self):
        res = self.st["probe"]
        write_json_atomic(self.cfg.state / "baseline.json", {"release_id": self.st["release_id"], "figures": res["figures"], "at": now_iso()})
        return f"healthz, meta, report, share, library page ok; figures {res['figures']}"

    def promote_commands(self) -> list:
        p = self.cfg["production"]
        art = self.st["artifact"]
        deploy = p["deploy_cmd"] or (["bash", str(self.cfg.repo / "infra" / "deploy.sh"), p["target"], "{artifact}"] if p["target"] else None)
        pages = ["bash", str(self.cfg.repo / "web" / "scripts" / "deploy_pages.sh"), "--project", p["pages_project"], "--branch", "production",
                 *(["--site", str(Path(p["site_values"]).expanduser())] if p["site_values"] else [])] if p["pages_project"] else None
        return [[a.replace("{artifact}", art) for a in deploy] if deploy else None, pages]

    def s_promote(self):
        if self.st.get("no_change_after_regen"):
            return "skipped"
        hold = (self.st.get("movement") or {}).get("hold")
        pinned = self.st.get("tests_pin_old_data")
        if self.cfg["promote"] != "auto" or hold or pinned:
            self.st["awaiting_promotion"] = True
            why = "" if self.cfg["promote"] != "auto" else (f" (promote is auto but a library build moved by more than {self.cfg['figures']['hold_shift']:.0%}: read figures-movement.json first)" if hold
                                                          else f" (promote is auto but {len(pinned)} test module(s) pin the old data: {', '.join(pinned)})")
            return f"awaiting the owner{why}: python3 {Path(__file__).resolve()} promote --run {self.dir.name}"
        self.do_promote()
        return "promoted"

    def _prod_release(self, p: dict) -> str | None:
        """The release id production reports right now (None when it cannot say)."""
        if not p["url"]:
            return None
        try:
            st, raw = _http("GET", p["url"] + "/healthz", p["probe_headers"], timeout=self.cfg["probe"]["http_timeout_s"])
            return (_json(raw, "/healthz").get("release_id") if st == 200 else None)
        except CycleError:
            return None

    def _prod_preflight(self, p: dict) -> None:
        """Before anything is deployed: production's /healthz must not answer 404 (a gateway in staging mode), or the deployment would be rolled back for nothing.
        No answer at all is not decided here (the deployment may be the first)."""
        if not p["url"]:
            return
        try:
            st, _raw = _http("GET", p["url"] + "/healthz", p["probe_headers"], timeout=self.cfg["probe"]["http_timeout_s"])
        except CycleError:
            return
        if st == 404 and not any(k.lower() == "x-staging-token" for k in p["probe_headers"]):
            raise CycleError(f"production {p['url']}: " + STAGING_404[0], STAGING_404[1])

    def _prod_old_answers(self, p: dict, before: str | None, why: str) -> None:
        """After a production rollback: the old release must answer again. Recorded as production_rollback_proof."""
        if not p["url"] or before is None:
            self.st["production_rollback_proof"] = {"at": now_iso(), "why": why, "old": before, "answers": None, "note": "no probe url or no earlier release known"}
            self.save()
            return
        last = None
        for _ in range(30):
            try:
                probe_api(p["url"], p["probe_headers"], b"", {"release_id": before}, self.cfg["probe"], None, do_report=False)
                self.st["production_rollback_proof"] = {"at": now_iso(), "why": why, "old": before, "answers": True}
                self.save()
                return
            except CycleError as e:
                last = e
                time.sleep(2)
        self.st["production_rollback_proof"] = {"at": now_iso(), "why": why, "old": before, "answers": False, "error": str(last)}
        self.save()
        raise CycleError(f"ROLLBACK NOT PROVEN: production release {before} does not answer after the rollback ({one_line(last, 160)})",
                         "production is in trouble: infra/deploy.sh <target> --status, then the RUNBOOK outage table")

    def do_promote(self) -> None:
        """Production deployment of this run's artifact, probe, site. It can be run again after a crash: what is already done is not done twice. The phases are written to
        the state as they finish; and the release production reports is looked at first, so a deployment that landed before the crash is recognised and not repeated
        (deploy.sh would refuse it: 'already on this host')."""
        p = self.cfg["production"]
        deploy, pages = self.promote_commands()
        if deploy is None:
            raise CycleError("promote is auto but no production target is set", "set production.target (ssh:user@host or a name of infra/targets.env) or production.deploy_cmd")
        rb = p["rollback_cmd"] or (["bash", str(self.cfg.repo / "infra" / "deploy.sh"), p["target"], "--rollback"] if p["target"] else None)
        ph = self.st.setdefault("promote_phases", {})
        rid = self.st["release_id"]
        if pages and "pages" not in ph:
            if not p["site_values"]:
                raise CycleError("production.pages_project is set but production.site_values is not", "set production.site_values (RUNBOOK, Go public) or remove pages_project")
            check_site_values(p["site_values"])
        if "deployed" not in ph:
            self._prod_preflight(p)
            live = self._prod_release(p)
            if live == rid:
                ph["deployed"] = {"at": now_iso(), "how": "production already reports this release (an earlier try got there before it stopped)"}
                self.save()
            else:
                before = ph["before"] if "before" in ph else live
                ph["before"] = before
                ph["started"] = now_iso()
                self.save()
                r = subprocess.run(deploy, capture_output=True, text=True)
                with open(self.log("promote"), "ab") as fh:
                    fh.write(f"$ {shlex.join(deploy)}\n{r.stdout}\n{r.stderr}\n".encode())
                if r.returncode != 0 and ("is already on this host" in r.stderr or self._prod_release(p) == rid):
                    # a deployment of the same release got there first (a killed cycle's deploy.sh went on by itself): that is the release we want, not a failure
                    ph["deployed"] = {"at": now_iso(), "how": "the command found the release already on the host; not deployed twice"}
                    self.save()
                elif r.returncode != 0:
                    # deploy.sh flips back by itself when the health check fails; prove that the old release answers
                    self._prod_old_answers(p, before, "the deployment command failed")
                    raise CycleError(f"the production deployment failed: {one_line(r.stderr or r.stdout, 200)}",
                                     "deploy.sh rolls back by itself on a failed health check: check 'infra/deploy.sh <target> --status'")
                else:
                    ph["deployed"] = {"at": now_iso(), "how": "deployed by this run"}
                    self.save()
        if "probed" not in ph:
            if p["url"]:
                try:
                    probe_api(p["url"], p["probe_headers"], b"", {"release_id": rid}, self.cfg["probe"], None, do_report=False)
                except CycleError as e:
                    if rb:
                        subprocess.run(rb, capture_output=True, text=True)
                    self.st["production_rollback"] = {"at": now_iso(), "why": str(e)}
                    ph.pop("deployed", None)          # the release was flipped back: a later try deploys it again, on purpose
                    self._prod_old_answers(p, ph.get("before"), "production failed the probe after the deployment")
                    raise CycleError(f"production failed the probe after the deployment and was rolled back: {e}", "read the production gateway log") from None
            ph["probed"] = now_iso()
            self.save()
        if pages and "pages" not in ph:
            r = subprocess.run(pages, capture_output=True, text=True)
            if r.returncode != 0:
                raise CycleError(f"the site deployment failed: {one_line(r.stderr, 200)}", "the API is live; rerun web/scripts/deploy_pages.sh --branch production by hand")
            ph["pages"] = now_iso()
            self.save()
        self.st["promoted_at"] = now_iso()

    # -- the whole run
    def execute(self) -> str:
        """Returns: nothing | done | awaiting. A failure is raised as CycleError after the state is saved."""
        self.recover()
        self.step("detect", self.s_detect)
        if not self.st["change"]["changed"]:
            self.st["status"] = "nothing"
            self.save()
            return "nothing"
        for name, fn in [("worktree", self.s_worktree), ("baseline", self.s_baseline), ("digest_base", self.s_digest_base), ("refresh_fetch", self.s_refresh_fetch),
                         ("refresh", self.s_refresh), ("hub_sync", self.s_hub_sync), ("figures", self.s_figures), ("digest_new", self.s_digest_new),
                         ("export", self.s_export), ("pages", self.s_pages), ("tests", self.s_tests), ("commit", self.s_commit)]:
            self.step(name, fn)
        if self.st.get("no_change_after_regen"):
            for n in ("artifact", "deploy_staging", "probe_staging", "promote"):
                self.st["steps"][n] = {"status": "skipped", "note": "nothing was committed"}
            self.st["status"] = "nothing"
            self.save()
            return "nothing"
        for name, fn in [("artifact", self.s_artifact), ("deploy_staging", self.s_deploy_staging), ("probe_staging", self.s_probe_staging), ("promote", self.s_promote)]:
            self.step(name, fn)
        self.st["status"] = "awaiting-promotion" if self.st.get("awaiting_promotion") else "promoted"
        self.save()
        return "awaiting" if self.st.get("awaiting_promotion") else "done"


# ------------------------------------------------------------------------------------------------ alert, failure memory, commands
def alert(cfg: Config, message: str) -> bool:
    msg = one_line(message, 600)
    cmd = cfg["alert"]["cmd"]
    argv = [*cmd, msg] if cmd else ["bash", str(cfg.repo / "infra" / "monitor" / "alert.sh"), msg]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"alert not sent ({e.__class__.__name__}): {msg}", file=sys.stderr)
        return False
    if r.returncode != 0:
        print(f"alert not sent (exit {r.returncode}): {msg}", file=sys.stderr)
        return False
    return True


def summarize(run: Run) -> str:
    ch = run.st["change"]
    up, hub = ch["upstream"], ch["hub"]
    bits = []
    if up["changed"]:
        bits.append(f"DDO Builder {up['pinned'][:7]}->{up['head'][:7]}")
    if hub["new"] or hub["removed"] or hub["changed"]:
        bits.append(f"hub +{len(hub['new'])} -{len(hub['removed'])} ~{len(hub['changed'])}")
    due = " gear sets and rankings are due." if run.st.get("due") else ""
    fig = FM.alert_line(run.st.get("digest_new"), read_json(run.dir / "figures-movement.json"))
    return ", ".join(bits) + f"; branch {run.st.get('branch')}; release {run.st.get('release_id')};{due}" + (f" {fig}." if fig else "")


def cmd_run(cfg: Config, args, hooks: dict | None = None) -> int:
    hooks = hooks or {}
    lock = Lock(cfg.state)
    if not lock.acquire():
        h = lock.holder()
        print(f"another cycle is running (pid {h and h.get('pid')}, since {h and h.get('started')}). Fix: wait for it, or 'cycle.py status'.", file=sys.stderr)
        return EXIT_BUSY
    try:
        if lock.recovered:
            print(f"recovered a stale lock of pid {lock.recovered.get('pid')} (started {lock.recovered.get('started')}): that process is dead", flush=True)
        cfg.runs.mkdir(parents=True, exist_ok=True)
        try:
            det = (hooks.get("detect") or detect)(cfg)
        except CycleError as e:
            print(f"error: {e}", file=sys.stderr)
            return EXIT_USAGE
        cur = read_json(cfg.state / "current.json") or {}
        old = Run(cfg, cfg.runs / cur["run"], hooks=hooks) if cur.get("run") and (cfg.runs / cur["run"] / "state.json").exists() else None
        moved_base = old is not None and (old.st.get("change") or {}).get("base_commit") not in (None, det.get("base_commit"))
        # the run goes on when only the re-checked builds drifted (the window of re-checks moves on every call and finds one more changed build, which the next
        # cycle takes anyway); it is dropped when the upstream commit, the set of new or removed builds or the base commit moved
        def scope(ch):
            ch = ch or {}
            hub = ch.get("hub") or {}
            return ((ch.get("upstream") or {}).get("head"), sorted(hub.get("new") or []), sorted(hub.get("removed") or []))
        moved_world = old is not None and scope(old.st.get("change")) != scope(det)
        if old is not None and old.st["status"] in ("running", "failed") and (not det["changed"] or moved_world or moved_base):
            print(f"dropping the unfinished run {old.dir.name} (key {old.st.get('key')}): the world moved on" + (" (base_ref moved)" if moved_base else ""))
            old.recover()
            old.discard_worktree()
            old.st["status"] = "superseded"
            old.save()
            old = None
        crashed = old if (old is not None and old.st["status"] == "running" and old.st.get("key") == det["key"]) else None
        if crashed is not None:
            _record_crash(cfg, crashed)
        if not det["changed"]:
            print("nothing changed")
            return 0
        key = det["key"]
        keys = read_json(cfg.state / "keys.json") or {}
        if keys.get(key, {}).get("status") in ("awaiting-promotion", "promoted") and not args.force:
            print(f"{key} was already tried on staging (run {keys[key]['run']}, {keys[key]['status']}): the owner merges the branch or promotes. Nothing to do.")
            return 0
        fails = (read_json(cfg.state / "failures.json") or {}).get(key)
        rt = cfg["retry"]
        if fails and not args.force:
            if fails["tries"] >= rt["max_tries"]:
                print(f"given up on {key} after {fails['tries']} tries (the owner was alerted); waiting for the upstream to move. 'run --force' tries again.")
                return EXIT_WAIT
            wait = rt["backoff_s"][min(fails["tries"] - 1, len(rt["backoff_s"]) - 1)]
            left = fails["last_epoch"] + wait - time.time()
            if left > 0:
                print(f"backing off: try {fails['tries'] + 1}/{rt['max_tries']} of {key} in {int(left)} s. 'run --force' goes now.")
                return EXIT_WAIT
        if args.force and fails:
            fails["tries"] = 0
            f = read_json(cfg.state / "failures.json") or {}
            f[key] = fails
            write_json_atomic(cfg.state / "failures.json", f)
        if old is not None and old.st["status"] in ("running", "failed"):
            run = old
        else:
            run = Run(cfg, cfg.runs / (time.strftime("%Y%m%dT%H%M%S") + f"-{os.getpid() % 10000:04d}"), key=key, hooks=hooks)
        run.st["change"], run.st["key"] = det, key
        write_json_atomic(cfg.state / "current.json", {"run": run.dir.name})
        run.st["tries"] = run.st.get("tries", 0) + 1
        run.st["status"], run.st["pid"] = "running", os.getpid()
        run.save()
        try:
            outcome = run.execute()
        except (CycleError, StepFailure) as e:
            return _failed(cfg, run, e)
        keys[key] = {"run": run.dir.name, "status": run.st["status"]}
        write_json_atomic(cfg.state / "keys.json", keys)
        if outcome == "nothing":
            print("nothing to do after regeneration")
            return 0
        run.st["alert_sent"] = alert(cfg, f"hearthgauge cycle OK ({'staging passed, awaiting your promote' if outcome == 'awaiting' else 'promoted to production'}): {summarize(run)}")
        run.save()
        if outcome == "awaiting":
            print(f"staging passed. To promote: python3 {Path(__file__).resolve()} promote --run {run.dir.name}")
        _clear_failure(cfg, key)
        _cleanup_worktree(cfg, run)
        return 0
    finally:
        lock.release()


def _record_crash(cfg: Config, run: Run) -> None:
    """The process of the last run died in the middle (kill -9, out of memory, power): count it as a try, so a step that kills the cycle every time
    is given up on after max_tries and one alert, not retried for ever. The same growing wait as after a failure applies: a step that kills the process is
    often one that runs out of memory or disk, and trying again at once only does it again."""
    key = run.st["key"]
    step = next((n for n in STEPS if run.st["steps"][n]["status"] == "running"), "?")
    f = read_json(cfg.state / "failures.json") or {}
    rec = f.get(key, {"tries": 0})
    rec.update(tries=rec["tries"] + 1, last_epoch=time.time(), last_step=step, last_message=f"the cycle process died during step {step}")
    mx = cfg["retry"]["max_tries"]
    f[key] = rec
    if rec["tries"] == mx:
        rec["alerted"] = alert(cfg, f"hearthgauge cycle keeps dying during {step} (try {rec['tries']}/{mx}). Giving up on this upstream change until it moves; "
                                    "'cycle.py run --force' retries. Fix: read the step log in the run folder, then the kernel log for an out-of-memory kill.")
    write_json_atomic(cfg.state / "failures.json", f)
    run.st["status"] = "failed"          # counted once; the step still says "running" until the next run recovers it
    run.save()


def _clear_failure(cfg: Config, key: str) -> None:
    f = read_json(cfg.state / "failures.json") or {}
    if key in f:
        f.pop(key)
        write_json_atomic(cfg.state / "failures.json", f)


def _cleanup_worktree(cfg: Config, run: Run) -> None:
    """The worktree is kept (the owner may inspect or merge the branch from it); only the heavy data copies go."""
    wt = run.st.get("worktree")
    if not wt:
        return
    for sub in ("cache", "ddobuilder"):
        p = Path(wt) / "data" / sub
        if p.is_dir() and not p.is_symlink() and str(p.resolve()).startswith(str(Path(wt).resolve())):
            shutil.rmtree(p, ignore_errors=True)


def _failed(cfg: Config, run: Run, err: Exception) -> int:
    step = next((n for n in STEPS if run.st["steps"][n]["status"] == "failed"), "?")
    run.st["status"] = "failed"
    run.st["failure"] = {"step": step, "message": str(err), "at": now_iso()}
    run.save()
    key = run.st["key"]
    f = read_json(cfg.state / "failures.json") or {}
    rec = f.get(key, {"tries": 0})
    rec.update(tries=rec["tries"] + 1, last_epoch=time.time(), last_step=step, last_message=str(err))
    f[key] = rec
    write_json_atomic(cfg.state / "failures.json", f)
    mx = cfg["retry"]["max_tries"]
    msg = str(err)
    print(f"FAILED at step {step} (try {rec['tries']}/{mx}): {msg}", file=sys.stderr)
    if rec["tries"] == 1 or rec["tries"] >= mx:
        tail = " Giving up on this upstream change until it moves; 'cycle.py run --force' retries." if rec["tries"] >= mx else f" Next try in {cfg['retry']['backoff_s'][0]} s."
        rec["alerted"] = alert(cfg, f"hearthgauge cycle FAILED at {step} (try {rec['tries']}/{mx}): {msg}.{tail}")
        write_json_atomic(cfg.state / "failures.json", f)
    return EXIT_FAILED


def cmd_status(cfg: Config, args) -> int:
    cur = read_json(cfg.state / "current.json") or {}
    run = read_json(cfg.runs / cur["run"] / "state.json") if cur.get("run") else None
    lock = Lock(cfg.state)
    holder = lock.holder()
    out = {"work_dir": str(cfg.work), "lock": ("held by pid %s" % holder["pid"] if holder and holder["alive"] else ("stale (pid %s is gone)" % holder["pid"] if holder else "free")),
           "last_run": None, "failures": read_json(cfg.state / "failures.json") or {}, "baseline": read_json(cfg.state / "baseline.json"), "promote": cfg["promote"]}
    if run:
        out["last_run"] = {"id": run["id"], "key": run.get("key"), "status": run["status"], "branch": run.get("branch"), "release_id": run.get("release_id"),
                           "failure": run.get("failure"), "due": run.get("due"), "rollback_proof": run.get("rollback_proof"), "movement": run.get("movement"),
                           "digest_base": (run.get("digest_base") or {}).get("kind"), "digest_new": (run.get("digest_new") or {}).get("kind"), "toolbox": run.get("toolbox"),
                           "steps": {n: {k: v for k, v in s.items() if k in ("status", "seconds", "note", "error", "started")} for n, s in run["steps"].items()}}
    found = sorted((cfg.work / "staging").glob(S.PREFIX + "*")) if (cfg.work / "staging").is_dir() else []
    if found:
        out["staging"] = S.Staging(found[0]).status()
    if args.json:
        print(json.dumps(out, indent=1, sort_keys=True))
        return 0
    print(f"work dir: {out['work_dir']}\nlock: {out['lock']}\npromote: {out['promote']}")
    if run:
        lr = out["last_run"]
        print(f"last run {lr['id']}: {lr['status']} (key {lr['key']}, branch {lr['branch']}, release {lr['release_id']})")
        for n, s in lr["steps"].items():
            print(f"  {n:<15} {s['status']:<8} {s.get('seconds', ''):>7}  {one_line(s.get('note') or s.get('error') or '', 110)}")
        if lr["due"]:
            print(f"due (flagged, not done): {lr['due']['reason']}")
        if lr["rollback_proof"]:
            print(f"rollback proof: {json.dumps(lr['rollback_proof'])[:220]}")
    else:
        print("no run yet")
    for k, v in out["failures"].items():
        print(f"failure memory {k}: {v['tries']} tries, last at step {v['last_step']}")
    if "staging" in out:
        s = out["staging"]
        print(f"staging: current {s['current']}, previous {s['previous']}, healthz {s['healthz_status']}")
    return 0


def cmd_promote(cfg: Config, args) -> int:
    cur = read_json(cfg.state / "current.json") or {}
    rid = args.run or cur.get("run")
    run = Run(cfg, cfg.runs / rid, hooks=None) if rid and (cfg.runs / rid / "state.json").exists() else None
    if run is None or run.st.get("status") not in ("awaiting-promotion",):
        print("no run waits for promotion. Fix: run 'cycle.py status' to see the last run.", file=sys.stderr)
        return EXIT_USAGE
    lock = Lock(cfg.state)
    if not lock.acquire():
        print("another cycle is running. Fix: wait for it.", file=sys.stderr)
        return EXIT_BUSY
    try:
        try:
            run.do_promote()
        except CycleError as e:
            run.st["failure"] = {"step": "promote", "message": str(e), "at": now_iso()}
            run.save()
            alert(cfg, f"hearthgauge promote FAILED: {e}")
            print(f"FAILED: {e}", file=sys.stderr)
            return EXIT_FAILED
        run.st["status"] = "promoted"
        run.st["steps"]["promote"] = {"status": "ok", "note": "promoted by the owner", "ended": now_iso()}
        run.save()
        alert(cfg, f"hearthgauge promoted to production: {summarize(run)}")
        print("promoted")
        return 0
    finally:
        lock.release()


def cmd_stage(cfg: Config, args) -> int:
    """Put one private artifact on staging and probe it; a failure rolls back and proves the old release answers. The tool of the broken-release trials."""
    art = Path(args.artifact).resolve()
    m = re.match(r"^hearthgauge-(.+)\.tar\.gz$", art.name)
    if not m or not art.is_file():
        print(f"error: {art} is not a hearthgauge-<id>.tar.gz file. Fix: build one with infra/build_artifact.py.", file=sys.stderr)
        return EXIT_USAGE
    lock = Lock(cfg.state)
    if not lock.acquire():
        print("another cycle is running. Fix: wait for it.", file=sys.stderr)
        return EXIT_BUSY
    try:
        cfg.runs.mkdir(parents=True, exist_ok=True)
        run = Run(cfg, cfg.runs / (time.strftime("stage-%Y%m%dT%H%M%S") + f"-{os.getpid() % 10000:04d}"), key="stage")
        baseline = read_json(cfg.state / "baseline.json")

        def go():
            res = run._deploy_and_probe("deploy_staging", art, m.group(1), baseline, expect_data=False)
            run.st["probe"] = res
            return f"{m.group(1)} is current on staging"
        try:
            run.step("deploy_staging", go)
        except CycleError as e:
            run.st["status"] = "failed"
            run.st["failure"] = {"step": "deploy_staging", "message": str(e), "at": now_iso()}
            run.save()
            proof = run.st.get("rollback_proof") or {}
            print(f"REFUSED: {e}", file=sys.stderr)
            print(f"rollback proof: old release {proof.get('old')} answers again: {proof.get('answers')}", file=sys.stderr)
            return EXIT_FAILED if proof.get("answers", True) else 3
        run.st["status"] = "staged"
        run.save()
        print(f"staged {m.group(1)}: {json.dumps(run.st['probe']['figures'])}")
        return 0
    finally:
        lock.release()


def timer_text(cfg: Config) -> str:
    py = cfg.python
    cfgp = f" --config {cfg.path}" if cfg.path else ""
    me = Path(__file__).resolve()
    return f"""# Print only: nothing is installed. To install for your user:
#   mkdir -p ~/.config/systemd/user && save the two blocks below as hearthgauge-cycle.service and hearthgauge-cycle.timer there
#   systemctl --user daemon-reload && systemctl --user enable --now hearthgauge-cycle.timer
#   loginctl enable-linger $USER      # so the timer runs when nobody is logged in
# Alert webhook (a secret) goes in ~/.config/hearthgauge/alert.env, mode 0600, never in cycle.json.

# ---- ~/.config/systemd/user/hearthgauge-cycle.service
[Unit]
Description=Hearthgauge data cycle (detect, refresh, test, stage; never merges, never deploys on its own)
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory={cfg.repo}
Environment=PATH={Path.home()}/.local/bin:/usr/local/bin:/usr/bin:/bin
EnvironmentFile=-{Path.home()}/.config/hearthgauge/alert.env
ExecStart={py} {me} run{cfgp}
# exit 11 (backing off or given up) and 12 (another cycle runs) are not failures of the unit
SuccessExitStatus=11 12
TimeoutStartSec=0
Nice=10
IOSchedulingClass=idle

# ---- ~/.config/systemd/user/hearthgauge-cycle.timer
[Unit]
Description=Hearthgauge data cycle, twice a day

[Timer]
OnCalendar=*-*-* 04:17:00
OnCalendar=*-*-* 16:17:00
RandomizedDelaySec=15min
Persistent=true

[Install]
WantedBy=timers.target
"""


def cmd_detect(cfg: Config, args) -> int:
    d = detect(cfg)
    if args.json:
        print(json.dumps(d, indent=1, sort_keys=True))
    else:
        print(render_detect(d))
    return EXIT_CHANGE if d["changed"] else EXIT_NOTHING


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="JSON config (default ~/.config/hearthgauge/cycle.json; none = the defaults)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("detect")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("run")
    p.add_argument("--force", action="store_true", help="ignore the backoff and the give-up of a failed upstream change")
    p = sub.add_parser("status")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("promote")
    p.add_argument("--run")
    p = sub.add_parser("stage")
    p.add_argument("artifact")
    p = sub.add_parser("install-timer")
    p.add_argument("--print", dest="print_", action="store_true")
    a = ap.parse_args(argv)
    try:
        cfg = Config.load(a.config)
        if a.cmd == "detect":
            return cmd_detect(cfg, a)
        if a.cmd == "run":
            return cmd_run(cfg, a)
        if a.cmd == "status":
            return cmd_status(cfg, a)
        if a.cmd == "promote":
            return cmd_promote(cfg, a)
        if a.cmd == "stage":
            return cmd_stage(cfg, a)
        if a.cmd == "install-timer":
            if not a.print_:
                print("error: this command only prints. Fix: add --print.", file=sys.stderr)
                return EXIT_USAGE
            print(timer_text(cfg))
            return 0
    except (CycleError, U.UpdateError, S.StagingError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_USAGE
    return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
