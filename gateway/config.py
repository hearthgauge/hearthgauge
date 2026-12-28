"""Gateway configuration (03-api.md 5.11): environment variables, systemd credentials, ``RELEASE.json``, limits (5.7).

Errors fail at start with the repository's ``Fix:`` style (``ConfigError``). The gateway listens on loopback only: any other
host is refused. Secrets come from ``$CREDENTIALS_DIRECTORY`` files, never from the environment file. Stdlib only.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Optional

LOOPBACK = ("127.0.0.1", "::1", "localhost")
#: 5.7 limits table (estimates, tuned after API-12). Each is overridable by ``HEARTHGAUGE_LIMIT_<NAME>`` (upper case).
LIMIT_DEFAULTS = {
    # load test of 2026-12-23 (tools/loadtest.py on the Oracle VM): per visitor, leveling per hour and day and any analysis per day (memory only, same visitor tag);
    # the daily CPU budget ``daily_cpu_s`` is split, ``daily_cpu_leveling_s`` of it is the leveling share and the rest the plain share
    "leveling_per_hour": 6, "leveling_per_day": 24, "report_per_day": 100, "daily_cpu_leveling_s": 30000,
    "report_per_hour": 20, "report_per_hour_degraded": 5, "inflight_reports_per_ip": 2, "compare_per_hour": 60,
    "share_per_hour": 10, "pass_per_hour": 30, "queue_depth": 32, "connections": 64, "daily_cpu_s": 60000,
    "job_wall_s": 40, "worker_alarm_s": 30, "max_body_report": 4194304, "max_body_json": 65536, "results_rows": 200000,
    "wait_s": 8,
    # short links (docs/api.md "Short links"): made per visitor and hour and day, and stored in all (at most 24 KB each)
    "links_per_hour": 10, "links_per_day": 30, "links_rows": 20000,
    # player answers (docs/api.md, jobs of release batch 3): per visitor and hour, per hour on a degraded pass, per day for the whole service,
    # deletions per visitor and hour, body cap, row cap and size cap of answers.db
    "answers_per_hour": 30, "answers_per_hour_degraded": 6, "answers_per_day": 5000, "answers_reports_per_day": 1000, "answers_per_network_day": 200, "answers_delete_per_hour": 30,
    # slow and parallel clients (release batch 5): a small body (JSON or answers) has this many seconds in all; one visitor tag holds at most
    # ``concurrent_per_caller`` requests at once; report bodies being read and checked at once, in all and per visitor tag; refused uploads per visitor and hour
    "small_body_s": 3, "concurrent_per_caller": 12, "report_bodies_total": 4, "report_bodies_per_caller": 2, "refused_uploads_per_hour": 60,
    "max_body_answers": 4096, "answers_rows": 100000, "answers_db_bytes": 268435456,
    # the workbench, POST /v1/bench (docs/bench.md): states per visitor and hour and day, state jobs of one visitor at once, ranks, slot scans and downloads per visitor and hour (one budget),
    # ranks queued or running on the server before the next is refused, and apart from them scans (the views the page asks for by itself), the CPU seconds one visitor's workbench jobs may use per hour and day (0 = no cap),
    # and the workbench's own daily CPU share (on top of daily_cpu_s)
    "bench_per_hour": 600, "bench_per_day": 2000, "bench_inflight_per_ip": 1, "rank_per_hour": 90, "character_per_hour": 3000, "download_per_hour": 60, "rank_waiting": 24, "scan_waiting": 16, "bench_cpu_s_per_hour": 600, "bench_cpu_s_per_day": 3000, "bench_bodies_total": 4, "bench_waiting": 8, "daily_cpu_bench_s": 30000,
}


class ConfigError(Exception):
    """Invalid configuration. ``str(e)`` is ``"<message>\\nFix: <fix>"``."""

    def __init__(self, message: str, fix: str):
        super().__init__(f"{message}\nFix: {fix}")
        self.message, self.fix = message, fix


@dataclass
class Config:
    listen_host: str = "127.0.0.1"
    listen_port: int = 8080
    release_dir: str = "/srv/hearthgauge/current"
    spool: str = "/run/hearthgauge/spool"
    db: str = "/var/lib/hearthgauge/store.db"
    answers_db: str = "/var/lib/hearthgauge/answers.db"      # player answers: its own file, never the shares store
    allowed_origins: tuple = ()
    access_mode: str = "staging"              # staging | public
    turnstile: str = "on"                     # on | off
    workers: int = 2
    staging_token: Optional[str] = None
    pass_key: Optional[str] = None            # credential ``pass_key`` (HMAC key of the pass); an owner secret
    turnstile_secret: Optional[str] = None    # credential ``turnstile_secret`` (siteverify); an owner secret
    answers_key: Optional[str] = None         # credential ``answers_key`` (HMAC key of the visitor tag of answers); without it the answers route is closed
    limits: dict = field(default_factory=lambda: dict(LIMIT_DEFAULTS))
    poll_ms: int = 20                         # dispatcher scan interval of out/ (5.3)
    mode: str = "normal"                      # HEARTHGAUGE_MODE: normal | paused | readonly | archived (maintenance, 5.9)
    flags_dir: str = "/etc/hearthgauge/flags"      # runtime flag files: read_only, cache_only, kill (presence = on, 5.9)
    admin_port: Optional[int] = 8081          # loopback admin listener (``metrics.json``); None = off (HEARTHGAUGE_ADMIN_PORT=off)

    @classmethod
    def from_env(cls, env=None, credentials_dir: Optional[str] = None) -> "Config":
        env = os.environ if env is None else env
        host, port = _parse_listen(env.get("HEARTHGAUGE_LISTEN", "127.0.0.1:8080"))
        cfg = cls(listen_host=host, listen_port=port,
                  release_dir=env.get("HEARTHGAUGE_RELEASE_DIR", cls.release_dir), spool=env.get("HEARTHGAUGE_SPOOL", cls.spool),
                  db=env.get("HEARTHGAUGE_DB", cls.db), answers_db=env.get("HEARTHGAUGE_ANSWERS_DB", cls.answers_db) or cls.answers_db,
                  allowed_origins=tuple(o.strip() for o in env.get("HEARTHGAUGE_ALLOWED_ORIGIN", "").split(",") if o.strip()),
                  access_mode=env.get("HEARTHGAUGE_ACCESS_MODE", "staging"), turnstile=env.get("HEARTHGAUGE_TURNSTILE", "on"),
                  workers=_int(env, "HEARTHGAUGE_WORKERS", 2), mode=env.get("HEARTHGAUGE_MODE", "normal") or "normal",
                  flags_dir=env.get("HEARTHGAUGE_FLAGS_DIR", cls.flags_dir) or cls.flags_dir)
        raw_admin = (env.get("HEARTHGAUGE_ADMIN_PORT") or "").strip().lower()
        cfg.admin_port = None if raw_admin == "off" else (_int(env, "HEARTHGAUGE_ADMIN_PORT", 8081) if raw_admin else 8081)
        for k, default in LIMIT_DEFAULTS.items():
            cfg.limits[k] = _int(env, "HEARTHGAUGE_LIMIT_" + k.upper(), default)
        if "HEARTHGAUGE_LIMIT_DAILY_CPU_LEVELING_S" not in env:     # only the total was lowered: the leveling share follows (half), the start does not fail
            cfg.limits["daily_cpu_leveling_s"] = cfg.limits["daily_cpu_s"] // 2
        if "HEARTHGAUGE_LIMIT_DAILY_CPU_BENCH_S" not in env:        # the same rule: a lowered total lowers the workbench share with it
            cfg.limits["daily_cpu_bench_s"] = cfg.limits["daily_cpu_s"] // 2
        cdir = credentials_dir if credentials_dir is not None else env.get("CREDENTIALS_DIRECTORY")
        if cdir:
            cfg.staging_token = _read_credential(cdir, "staging_token")
            cfg.pass_key = _read_credential(cdir, "pass_key")
            cfg.turnstile_secret = _read_credential(cdir, "turnstile_secret")
            cfg.answers_key = _read_credential(cdir, "answers_key")
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if self.listen_host not in LOOPBACK:
            raise ConfigError(f"listening on {self.listen_host!r} is refused: the gateway binds to loopback only",
                              "set HEARTHGAUGE_LISTEN=127.0.0.1:8080 (cloudflared is the only client)")
        if not (0 <= self.listen_port <= 65535):
            raise ConfigError(f"port {self.listen_port} is out of range", "use a port between 1 and 65535 in HEARTHGAUGE_LISTEN")
        if self.access_mode not in ("staging", "public"):
            raise ConfigError(f"HEARTHGAUGE_ACCESS_MODE={self.access_mode!r} is not valid", "use staging or public")
        if self.mode not in ("normal", "paused", "readonly", "archived"):
            raise ConfigError(f"HEARTHGAUGE_MODE={self.mode!r} is not valid", "use normal, paused, readonly or archived")
        if self.admin_port is not None:
            if not (0 < self.admin_port <= 65535):
                raise ConfigError(f"admin port {self.admin_port} is out of range", "use HEARTHGAUGE_ADMIN_PORT between 1 and 65535, or off")
            if self.admin_port == self.listen_port:
                raise ConfigError("the admin port equals the public port", "use a different HEARTHGAUGE_ADMIN_PORT (default 8081); it must never be the public listener")
        if self.turnstile not in ("on", "off"):
            raise ConfigError(f"HEARTHGAUGE_TURNSTILE={self.turnstile!r} is not valid", "use on or off")
        if self.turnstile == "off" and self.access_mode == "public":
            raise ConfigError("HEARTHGAUGE_TURNSTILE=off is refused in public mode", "remove HEARTHGAUGE_TURNSTILE or set HEARTHGAUGE_ACCESS_MODE=staging")
        if self.access_mode == "staging" and not self.staging_token:
            raise ConfigError("staging mode needs the staging_token credential", "add a staging_token file to the systemd credentials (LoadCredential=)")
        if self.access_mode == "public" and not any(o.startswith("https://") for o in self.allowed_origins):
            raise ConfigError("public mode needs at least one https allowed origin", "set HEARTHGAUGE_ALLOWED_ORIGIN=https://<site host> (exact origin, no wildcard)")
        for o in self.allowed_origins:
            if o == "*" or not re.fullmatch(r"https?://[A-Za-z0-9.\-]+(:\d+)?", o):
                raise ConfigError(f"HEARTHGAUGE_ALLOWED_ORIGIN entry {o!r} is not an exact origin", "use scheme://host[:port] entries separated by commas, no wildcard")
        if self.limits["daily_cpu_leveling_s"] > self.limits["daily_cpu_s"]:
            raise ConfigError(f"daily_cpu_leveling_s ({self.limits['daily_cpu_leveling_s']}) is above daily_cpu_s ({self.limits['daily_cpu_s']})",
                              "set HEARTHGAUGE_LIMIT_DAILY_CPU_LEVELING_S to at most HEARTHGAUGE_LIMIT_DAILY_CPU_S (the rest is the plain share)")
        if self.limits["job_wall_s"] and self.limits["worker_alarm_s"] and self.limits["job_wall_s"] <= self.limits["worker_alarm_s"]:
            raise ConfigError(f"job_wall_s ({self.limits['job_wall_s']}) is not above worker_alarm_s ({self.limits['worker_alarm_s']})",
                              "set HEARTHGAUGE_LIMIT_JOB_WALL_S above HEARTHGAUGE_LIMIT_WORKER_ALARM_S so the worker alarm fires before the gateway gives up")
        if self.answers_key is not None and len(self.answers_key) < 16:
            raise ConfigError("the answers_key credential is shorter than 16 characters", "replace /etc/hearthgauge/secrets/answers_key with 32 random bytes (provision.sh makes it)")
        for k, v in self.limits.items():
            if v < 0:
                raise ConfigError(f"limit {k} is negative", f"set HEARTHGAUGE_LIMIT_{k.upper()} to a non-negative integer")


def check_runtime_secrets(cfg: Config) -> None:
    """Start-up check of the gateway entry script (the library and the tests build a ``Config`` without secrets)."""
    if not cfg.pass_key:
        raise ConfigError("the pass_key credential is missing", "add a pass_key file to the systemd credentials (LoadCredential=)")
    if cfg.turnstile == "on" and not cfg.turnstile_secret:
        raise ConfigError("HEARTHGAUGE_TURNSTILE=on needs the turnstile_secret credential",
                          "add a turnstile_secret file to the systemd credentials, or set HEARTHGAUGE_TURNSTILE=off in staging only")


def _parse_listen(value: str):
    m = re.fullmatch(r"(\[[0-9a-fA-F:]+\]|[^:\[\]]+):(\d+)", value.strip())
    if not m:
        raise ConfigError(f"HEARTHGAUGE_LISTEN={value!r} is not host:port", "use HEARTHGAUGE_LISTEN=127.0.0.1:8080")
    return m.group(1).strip("[]"), int(m.group(2))


def _int(env, name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name}={raw!r} is not an integer", f"set {name} to a whole number") from None


def _read_credential(cdir: str, name: str) -> Optional[str]:
    path = os.path.join(cdir, name)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip() or None
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ConfigError(f"credential {name} is unreadable ({exc.__class__.__name__})", "check LoadCredential= and the file permissions") from None


# ------------------------------------------------------------------------------------------- RELEASE.json
@dataclass
class Release:
    """What the gateway reads of ``RELEASE.json`` (unknown keys are ignored; the file is re-read on SIGHUP)."""
    release_id: str
    engine_version: str
    data_version: object
    schema: dict
    scenarios: list
    engines: list
    roles: list
    raw: dict

    @property
    def report_schema(self) -> str:
        return str(self.schema.get("report", ""))

    def meta(self, cfg: Config, mode: str = "normal") -> dict:
        """Body of ``GET /v1/meta`` (API-16 adds the VALIDATION and DATAOPS fields from ``raw`` when present)."""
        out = {"release_id": self.release_id, "engine_version": self.engine_version, "data_version": self.data_version,
               "schema": self.schema, "scenarios": self.scenarios, "engines": self.engines, "roles": self.roles,
               "limits": {"max_body_bytes": cfg.limits["max_body_report"], "pass_ttl_s": 600,
                          "leveling_per_hour": cfg.limits["leveling_per_hour"], "leveling_per_day": cfg.limits["leveling_per_day"]}}
        for k in ("skull_tolerance", "calibrated_on_update", "latest_game_update", "behavior_fingerprint", "freeze_id", "claims_state"):
            if k in self.raw:
                out[k] = self.raw[k]
        out["mode"] = mode
        return out


def load_release(release_dir: str) -> Release:
    path = os.path.join(release_dir, "RELEASE.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        raise ConfigError("RELEASE.json not found in the release directory", "build the release artifact (tools/build_artifact.py) or set HEARTHGAUGE_RELEASE_DIR") from None
    except (OSError, ValueError):
        raise ConfigError("RELEASE.json is unreadable or not JSON", "rebuild the release artifact") from None
    if not isinstance(raw, dict):
        raise ConfigError("RELEASE.json is not a JSON object", "rebuild the release artifact")
    need = ("release_id", "engine_version", "data_version", "schema")
    missing = [k for k in need if k not in raw]
    if missing:
        raise ConfigError(f"RELEASE.json lacks {missing}", "rebuild the release artifact")
    if not isinstance(raw["schema"], dict) or "report" not in raw["schema"]:
        raise ConfigError("RELEASE.json schema must be an object with a report version", "rebuild the release artifact")
    return Release(release_id=str(raw["release_id"]), engine_version=str(raw["engine_version"]), data_version=raw["data_version"],
                   schema=raw["schema"], scenarios=list(raw.get("scenarios") or []), engines=list(raw.get("engines") or []),
                   roles=list(raw.get("roles") or []), raw=raw)
