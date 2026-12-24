#!/usr/bin/env python3
"""STAGING: a private copy of the real stack on this machine, under one temporary root. Stdlib only.

    python3 tools/dataops/staging.py up [--root DIR]        create the root (default: a new folder in the system temp dir), print it
    python3 tools/dataops/staging.py deploy ART [--root R]  run the REAL infra/deploy.sh in its 'local' form on ART (a private artifact)
    python3 tools/dataops/staging.py rollback [--root R]    the real deploy.sh --rollback
    python3 tools/dataops/staging.py status [--root R]      releases, processes, health
    python3 tools/dataops/staging.py down [--root R]        stop every process of the root and delete the root

What it is: the real ``infra/deploy.sh`` with its test hooks (HEARTHGAUGE_ROOT, HEARTHGAUGE_SYSTEMCTL, HEARTHGAUGE_HEALTH_URL, ...) pointed at a
folder tree under one temporary root, plus a FAKE ``systemctl`` (this file, subcommand ``systemctl``) that really starts and stops the gateway and
one worker from the release folder, on a free port of 127.0.0.1. Nothing is installed, nothing outside the root is written, no real unit is touched.

What it does not emulate: the systemd sandbox (users, namespaces, resource limits) and ``Restart=`` (a process that dies stays dead, which is
stricter than the real unit). The spool, the store, the credentials and the gateway are the real ones.

Layout of a root: ``.hg-staging`` (marker), ``srv/`` (HEARTHGAUGE_ROOT: releases, current, previous), ``run/spool``, ``state/store.db``,
``creds/`` (a random staging token and pass key, 0600), ``etc/gateway.env`` (access mode only), ``pids/``, ``logs/``, ``staging.json``.
Ports 4400, 4480, 4481 are never used. Every refusal ends with a ``Fix:`` line.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
MARKER = ".hg-staging"
PREFIX = "hg-staging-"
TAKEN_PORTS = {4400, 4480, 4481}
WORKER_IDS = ("1",)             # one worker is enough for a private copy


class StagingError(Exception):
    """The message ends with a 'Fix:' sentence."""


def free_port() -> int:
    """A free TCP port of 127.0.0.1 that is not one of the taken ones."""
    for _ in range(50):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port not in TAKEN_PORTS:
            return port
    raise StagingError("no free port found. Fix: free some ports of 127.0.0.1 and retry.")


def _is_root(path: Path) -> bool:
    return path.is_dir() and (path / MARKER).is_file() and path.name.startswith(PREFIX)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:        # a zombie of ours counts as dead
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        return state != "Z"
    except OSError:
        return True


def _cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return ""


class Staging:
    """One staging root. Cheap to construct: it only reads ``staging.json``."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        if not _is_root(self.root):
            raise StagingError(f"{self.root} is not a staging root. Fix: create one with 'staging.py up' and pass its path to --root.")
        self.cfg = json.loads((self.root / "staging.json").read_text(encoding="utf-8"))
        self.srv, self.pids, self.logs = self.root / "srv", self.root / "pids", self.root / "logs"
        self.port = int(self.cfg["port"])
        self.url = f"http://127.0.0.1:{self.port}"

    # ------------------------------------------------------------------ creation
    @classmethod
    def up(cls, root: Path | None = None, repo: Path = REPO, python: str | None = None, health_tries: int = 25, health_sleep: float = 1.0) -> "Staging":
        if root is None:
            root = Path(tempfile.mkdtemp(prefix=PREFIX))
        else:
            root = Path(root)
            if root.exists() and any(root.iterdir()):
                raise StagingError(f"{root} exists and is not empty. Fix: pass a new folder, or none.")
            if not root.name.startswith(PREFIX):
                raise StagingError(f"the root folder name must start with {PREFIX!r}. Fix: use --root /some/path/{PREFIX}name.")
            root.mkdir(parents=True, exist_ok=True)
        root = root.resolve()
        for d in ("srv", "run", "state", "creds", "etc", "etc/flags", "pids", "logs", "bin"):
            (root / d).mkdir(parents=True, exist_ok=True)
        (root / MARKER).write_text("private staging root; 'staging.py down' removes it\n")
        for name in ("staging_token", "pass_key"):
            p = root / "creds" / name
            p.write_text(secrets.token_hex(24))
            p.chmod(0o600)
        (root / "etc" / "gateway.env").write_text("HEARTHGAUGE_ACCESS_MODE=staging\n")
        py = python or sys.executable or "python3"
        shim = root / "bin" / "systemctl"
        shim.write_text(f'#!/usr/bin/env bash\nexec "{py}" "{Path(__file__).resolve()}" systemctl --root "{root}" -- "$@"\n')
        shim.chmod(0o755)
        cfg = {"port": free_port(), "web_port": free_port(), "python": py, "repo": str(repo),
               "health_tries": health_tries, "health_sleep": health_sleep}
        (root / "staging.json").write_text(json.dumps(cfg, indent=1))
        return cls(root)

    @staticmethod
    def discard_unfinished(root: Path) -> None:
        """Remove a root that a crash left without staging.json (nothing was deployed on it, no process runs from it)."""
        root = Path(root).resolve()
        if _is_root(root) and not (root / "staging.json").exists():
            unlock_and_remove(root)

    # ------------------------------------------------------------------ real deploy.sh
    def env(self) -> dict:
        e = dict(os.environ)
        e.update({"HEARTHGAUGE_ROOT": str(self.srv), "HEARTHGAUGE_ALLOW_NONROOT": "1", "HEARTHGAUGE_SYSTEMCTL": str(self.root / "bin" / "systemctl"),
                  "HEARTHGAUGE_HEALTH_URL": self.url, "HEARTHGAUGE_GATEWAY_ENV": str(self.root / "etc" / "gateway.env"),
                  "HEARTHGAUGE_STAGING_TOKEN_FILE": str(self.root / "creds" / "staging_token"), "HEARTHGAUGE_WORKERS": " ".join(WORKER_IDS),
                  "HEARTHGAUGE_HEALTH_TRIES": str(self.cfg["health_tries"]), "HEARTHGAUGE_HEALTH_SLEEP": str(self.cfg["health_sleep"]),
                  "HEARTHGAUGE_PYTHON": self.cfg["python"], "STAGING_ROOT": str(self.root)})
        for k in ("HEARTHGAUGE_CURL", "HEARTHGAUGE_SSH", "HEARTHGAUGE_SCP"):
            e.pop(k, None)
        return e

    def _deploy_sh(self, *args: str, timeout: int = 900) -> subprocess.CompletedProcess:
        script = Path(self.cfg["repo"]) / "infra" / "deploy.sh"
        return subprocess.run(["bash", str(script), "local", *args], env=self.env(), capture_output=True, text=True, timeout=timeout)

    def deploy(self, artifact: Path) -> subprocess.CompletedProcess:
        """The real ``deploy.sh local <artifact>``; the artifact must sit outside every git work tree (deploy.sh refuses otherwise)."""
        return self._deploy_sh(str(artifact))

    def rollback(self) -> subprocess.CompletedProcess:
        return self._deploy_sh("--rollback")

    def current(self) -> str | None:
        p = self.srv / "current"
        return os.path.basename(os.readlink(p)) if p.is_symlink() else None

    def previous(self) -> str | None:
        p = self.srv / "previous"
        return os.path.basename(os.readlink(p)) if p.is_symlink() else None

    # ------------------------------------------------------------------ processes
    def _pidfile(self, name: str) -> Path:
        return self.pids / f"{name}.pid"

    def pid_of(self, name: str) -> int | None:
        try:
            pid = int(self._pidfile(name).read_text())
        except (OSError, ValueError):
            return None
        # the pid must still be one of ours: the root path is in every command line we start
        if _alive(pid) and str(self.root) in _cmdline(pid) + _env_of(pid):
            return pid
        return None

    def stop_proc(self, name: str, wait: float = 10.0) -> None:
        pid = self.pid_of(name)
        if pid is not None:
            os.kill(pid, signal.SIGTERM)
            t0 = time.monotonic()
            while _alive(pid) and time.monotonic() - t0 < wait:
                time.sleep(0.1)
            if _alive(pid):
                os.kill(pid, signal.SIGKILL)
                time.sleep(0.2)
        self._pidfile(name).unlink(missing_ok=True)

    def _spawn(self, name: str, argv: list, env: dict) -> int:
        self.stop_proc(name)
        env = dict(env)
        env["STAGING_ROOT"] = str(self.root)
        log = open(self.logs / f"{name}.log", "ab")
        p = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True, close_fds=True)
        self._pidfile(name).write_text(str(p.pid))
        return p.pid

    def start_gateway(self) -> int:
        cur = self.srv / "current"
        if not cur.exists():
            raise StagingError("no current release. Fix: deploy one first.")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HEARTHGAUGE_")}
        env.update({"HEARTHGAUGE_LISTEN": f"127.0.0.1:{self.port}", "HEARTHGAUGE_RELEASE_DIR": str(cur), "HEARTHGAUGE_SPOOL": str(self.root / "run" / "spool"),
                    "HEARTHGAUGE_DB": str(self.root / "state" / "store.db"), "HEARTHGAUGE_ACCESS_MODE": "staging", "HEARTHGAUGE_TURNSTILE": "off",
                    "HEARTHGAUGE_ADMIN_PORT": "off", "HEARTHGAUGE_WORKERS": str(len(WORKER_IDS)), "HEARTHGAUGE_FLAGS_DIR": str(self.root / "etc" / "flags"),
                    "CREDENTIALS_DIRECTORY": str(self.root / "creds"), "PYTHONDONTWRITEBYTECODE": "1"})
        return self._spawn("gateway", [self.cfg["python"], "-I", str(cur / "gateway" / "main.py")], env)

    def start_worker(self, wid: str) -> int:
        cur = self.srv / "current"
        env = {k: v for k, v in os.environ.items() if not k.startswith("HEARTHGAUGE_")}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return self._spawn(f"worker-{wid}", [self.cfg["python"], "-I", str(cur / "worker" / "worker_main.py"), "--spool", str(self.root / "run" / "spool"),
                                              "--id", wid], env)

    def start_web(self, directory: Path) -> str:
        """Serve a folder (the site of the new tree) read-only on a free port; returns its URL."""
        self.stop_proc("web")
        self._spawn("web", [self.cfg["python"], "-m", "http.server", str(self.cfg["web_port"]), "--bind", "127.0.0.1", "--directory", str(directory)], dict(os.environ))
        return f"http://127.0.0.1:{self.cfg['web_port']}"

    def stop_all(self) -> None:
        for name in sorted(p.stem for p in self.pids.glob("*.pid")):
            self.stop_proc(name)

    # ------------------------------------------------------------------ http
    def token(self) -> str:
        return (self.root / "creds" / "staging_token").read_text().strip()

    def pass_key(self) -> str:
        return (self.root / "creds" / "pass_key").read_text().strip()

    def get_json(self, path: str, timeout: float = 5.0):
        req = urllib.request.Request(self.url + path, headers={"X-Staging-Token": self.token()})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            return e.code, None
        except (OSError, ValueError):
            return None, None

    def status(self) -> dict:
        procs = {p.stem: self.pid_of(p.stem) for p in sorted(self.pids.glob("*.pid"))}
        code, health = self.get_json("/healthz", timeout=3)
        return {"root": str(self.root), "url": self.url, "current": self.current(), "previous": self.previous(),
                "releases": sorted(p.name for p in (self.srv / "releases").glob("*") if not p.name.startswith(".")) if (self.srv / "releases").is_dir() else [],
                "processes": procs, "healthz_status": code, "healthz": health}

    # ------------------------------------------------------------------ removal
    def down(self) -> None:
        self.stop_all()
        unlock_and_remove(self.root)


def _env_of(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/environ").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return ""


def unlock_and_remove(root: Path) -> None:
    """deploy.sh makes releases read-only: give the owner write access, then delete. Only a folder with the marker and the prefix is removed."""
    root = Path(root).resolve()
    if not _is_root(root):
        raise StagingError(f"{root} is not a staging root, nothing removed. Fix: check the path.")
    for dirpath, dirnames, filenames in os.walk(root):
        for n in dirnames + filenames:
            p = Path(dirpath) / n
            if not p.is_symlink():
                try:
                    p.chmod(p.stat().st_mode | stat.S_IWUSR | stat.S_IXUSR)
                except OSError:
                    pass
    shutil.rmtree(root, ignore_errors=True)


def unlock_and_remove_path(path: Path) -> None:
    """Remove a read-only release folder (or a leftover .incoming.* folder) that lies inside a staging root."""
    path = Path(path)
    if path.is_symlink() or not path.exists():
        return
    path = path.resolve()
    if not any(_is_root(p) for p in path.parents):
        raise StagingError(f"{path} is not inside a staging root, nothing removed. Fix: check the path.")
    for dirpath, dirnames, filenames in os.walk(path):
        for n in [os.path.basename(dirpath)] if dirpath == str(path) else []:
            pass
        for n in dirnames + filenames:
            q = Path(dirpath) / n
            if not q.is_symlink():
                with contextlib.suppress(OSError):
                    q.chmod(q.stat().st_mode | stat.S_IWUSR | stat.S_IXUSR)
    with contextlib.suppress(OSError):
        path.chmod(path.stat().st_mode | stat.S_IWUSR | stat.S_IXUSR)
    shutil.rmtree(path, ignore_errors=True)


# ---------------------------------------------------------------------- the fake systemctl
def fake_systemctl(root: Path, argv: list) -> int:
    """The subset deploy.sh uses: start selfcheck@, restart|reload|start|stop api, restart|start|stop worker@N, is-active, show."""
    st = Staging(root)
    verb = argv[0] if argv else ""
    unit = argv[1] if len(argv) > 1 else ""
    if verb == "start" and unit.startswith("hearthgauge-selfcheck@"):
        rid = unit[len("hearthgauge-selfcheck@"):-len(".service")]
        tree = st.srv / "releases" / rid
        r = subprocess.run([st.cfg["python"], "-I", str(tree / "worker" / "worker_main.py"), "--selfcheck-only"], capture_output=True, text=True, timeout=300)
        sys.stderr.write(r.stdout[-300:])
        return r.returncode
    if unit == "hearthgauge-api":
        if verb in ("restart", "start"):
            st.start_gateway()
        elif verb == "stop":
            st.stop_proc("gateway")
        elif verb == "reload":
            pid = st.pid_of("gateway")
            if pid is None:
                return 1
            os.kill(pid, signal.SIGHUP)
        elif verb == "is-active":
            print("active" if st.pid_of("gateway") else "inactive")
        elif verb == "show":
            print(time.strftime("%a %Y-%m-%d %H:%M:%S UTC", time.gmtime()))
        return 0
    if unit.startswith("hearthgauge-worker@"):
        wid = unit.split("@", 1)[1]
        if verb in ("restart", "start"):
            st.start_worker(wid)
        elif verb == "stop":
            st.stop_proc(f"worker-{wid}")
        elif verb == "is-active":
            print("active" if st.pid_of(f"worker-{wid}") else "inactive")
        return 0
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("up", "deploy", "rollback", "status", "down", "systemctl"):
        p = sub.add_parser(name)
        p.add_argument("--root")
        if name == "deploy":
            p.add_argument("artifact")
        if name == "systemctl":
            p.add_argument("args", nargs="*")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "up":
            print(Staging.up(Path(a.root) if a.root else None).root)
            return 0
        if not a.root:
            raise StagingError("no --root. Fix: pass the folder printed by 'staging.py up'.")
        if a.cmd == "systemctl":
            return fake_systemctl(Path(a.root), [x for x in a.args if x != "--"])
        st = Staging(Path(a.root))
        if a.cmd == "status":
            print(json.dumps(st.status(), indent=1))
        elif a.cmd == "down":
            st.down()
            print("removed")
        else:
            r = st.deploy(Path(a.artifact)) if a.cmd == "deploy" else st.rollback()
            sys.stdout.write(r.stdout)
            sys.stderr.write(r.stderr)
            return r.returncode
        return 0
    except StagingError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
