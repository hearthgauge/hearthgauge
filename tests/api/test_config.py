"""Configuration (03-api.md 5.11): loopback only, access modes, credentials, RELEASE.json."""
import json
import os
import unittest

from gateway.config import Config, ConfigError, load_release
from tests.api.helpers import make_release_json, tmpdir


def env(**kw):
    base = {"HEARTHGAUGE_ACCESS_MODE": "public", "HEARTHGAUGE_ALLOWED_ORIGIN": "https://pages.example"}
    base.update(kw)
    return base


class Listen(unittest.TestCase):
    def test_default_is_loopback_8080(self):
        c = Config.from_env(env())
        self.assertEqual((c.listen_host, c.listen_port), ("127.0.0.1", 8080))

    def test_anything_but_loopback_is_refused_with_a_fix(self):
        for host in ("0.0.0.0", "192.168.1.5", "::", "example.com", "[2001:db8::1]"):
            with self.assertRaises(ConfigError, msg=host) as cm:
                Config.from_env(env(HEARTHGAUGE_LISTEN=f"{host}:8080"))
            self.assertIn("Fix:", str(cm.exception))

    def test_ipv6_loopback_and_localhost_accepted(self):
        self.assertEqual(Config.from_env(env(HEARTHGAUGE_LISTEN="[::1]:9000")).listen_host, "::1")
        self.assertEqual(Config.from_env(env(HEARTHGAUGE_LISTEN="localhost:9000")).listen_port, 9000)

    def test_malformed_listen(self):
        for v in ("8080", "127.0.0.1", "127.0.0.1:abc", ""):
            with self.assertRaises(ConfigError):
                Config.from_env(env(HEARTHGAUGE_LISTEN=v))


class Modes(unittest.TestCase):
    def test_staging_needs_a_token_credential(self):
        with self.assertRaises(ConfigError) as cm:
            Config.from_env({"HEARTHGAUGE_ACCESS_MODE": "staging"})
        self.assertIn("Fix:", str(cm.exception))
        d = tmpdir()
        (d / "staging_token").write_text("tok\n")
        c = Config.from_env({}, credentials_dir=str(d))
        self.assertEqual((c.access_mode, c.staging_token), ("staging", "tok"))

    def test_default_access_mode_is_staging(self):
        self.assertEqual(Config().access_mode, "staging")

    def test_public_refuses_turnstile_off(self):
        with self.assertRaises(ConfigError):
            Config.from_env(env(HEARTHGAUGE_TURNSTILE="off"))
        d = tmpdir()
        (d / "staging_token").write_text("t")
        Config.from_env({"HEARTHGAUGE_TURNSTILE": "off"}, credentials_dir=str(d))        # allowed in staging

    def test_invalid_values(self):
        for k, v in (("HEARTHGAUGE_ACCESS_MODE", "open"), ("HEARTHGAUGE_TURNSTILE", "maybe"), ("HEARTHGAUGE_WORKERS", "two"), ("HEARTHGAUGE_LIMIT_QUEUE_DEPTH", "x")):
            with self.assertRaises(ConfigError, msg=k):
                Config.from_env(env(**{k: v}))

    def test_origins_are_exact_no_wildcard(self):
        c = Config.from_env(env(HEARTHGAUGE_ALLOWED_ORIGIN="https://a.example, http://localhost:5173"))
        self.assertEqual(c.allowed_origins, ("https://a.example", "http://localhost:5173"))
        for bad in ("*", "a.example", "https://a.example/path", "https://*.example"):
            with self.assertRaises(ConfigError, msg=bad):
                Config.from_env(env(HEARTHGAUGE_ALLOWED_ORIGIN=bad))

    def test_limit_overrides(self):
        c = Config.from_env(env(HEARTHGAUGE_LIMIT_QUEUE_DEPTH="3", HEARTHGAUGE_LIMIT_WAIT_S="1"))
        self.assertEqual((c.limits["queue_depth"], c.limits["wait_s"], c.limits["report_per_hour"]), (3, 1, 20))

    def test_spec_default_limits(self):
        l = Config().limits
        self.assertEqual((l["queue_depth"], l["connections"], l["max_body_report"], l["max_body_json"], l["job_wall_s"], l["worker_alarm_s"]),
                         (32, 64, 4194304, 65536, 40, 30))


class WorkerAlarm(unittest.TestCase):
    def test_job_wall_must_stay_above_the_worker_alarm(self):
        for k, v in (("WORKER_ALARM_S", "45"), ("JOB_WALL_S", "30")):
            with self.assertRaises(ConfigError, msg=k) as cm:
                Config.from_env(env(**{"HEARTHGAUGE_LIMIT_" + k: v}))
            self.assertIn("Fix:", str(cm.exception))
        c = Config.from_env(env(HEARTHGAUGE_LIMIT_WORKER_ALARM_S="45", HEARTHGAUGE_LIMIT_JOB_WALL_S="60"))
        self.assertEqual((c.limits["worker_alarm_s"], c.limits["job_wall_s"]), (45, 60))

    def test_the_worker_reads_the_alarm_limit(self):
        from worker.worker import default_job_timeout
        self.assertEqual(default_job_timeout({}), 30.0)
        self.assertEqual(default_job_timeout({"HEARTHGAUGE_LIMIT_WORKER_ALARM_S": "45"}), 45.0)
        self.assertEqual(default_job_timeout({"HEARTHGAUGE_LIMIT_WORKER_ALARM_S": "junk"}), 30.0)
        self.assertEqual(default_job_timeout({"HEARTHGAUGE_LIMIT_WORKER_ALARM_S": "0"}), 30.0)


class ReleaseJson(unittest.TestCase):
    def test_load_and_meta(self):
        d = make_release_json(tmpdir() / "r", skull_tolerance=2, unknown_key=1)
        r = load_release(str(d))
        meta = r.meta(Config(access_mode="public"), "normal")
        self.assertEqual((meta["release_id"], meta["skull_tolerance"], meta["mode"]), ("rel-test", 2, "normal"))
        self.assertNotIn("unknown_key", meta)
        self.assertEqual(meta["limits"], {"max_body_bytes": 4194304, "pass_ttl_s": 600, "leveling_per_hour": 6, "leveling_per_day": 24})

    def test_missing_or_broken_release_fails_with_fix(self):
        d = tmpdir()
        with self.assertRaises(ConfigError) as cm:
            load_release(str(d))
        self.assertIn("Fix:", str(cm.exception))
        (d / "RELEASE.json").write_text("{not json")
        with self.assertRaises(ConfigError):
            load_release(str(d))
        (d / "RELEASE.json").write_text(json.dumps({"release_id": "x"}))
        with self.assertRaises(ConfigError):
            load_release(str(d))


if __name__ == "__main__":
    unittest.main()
