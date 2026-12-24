"""Lint of infra/systemd/*: sandbox, names, credentials, ordering and entry-script paths (03-api 3.1 and 5.8). Offline."""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.infra.helpers import INFRA, REPO, UNITS, parse_unit, repo_path_for, unit

SANDBOXED = ["hearthgauge-worker@.service", "hearthgauge-api.service", "hearthgauge-selfcheck@.service", "hearthgauge-purge.service", "hearthgauge-backup.service",
             "cloudflared.service"]
COMMON = {"NoNewPrivileges": "yes", "ProtectSystem": "strict", "ProtectHome": "yes", "PrivateTmp": "yes", "PrivateDevices": "yes",
          "ProtectKernelTunables": "yes", "ProtectKernelModules": "yes", "ProtectControlGroups": "yes", "RestrictSUIDSGID": "yes",
          "LockPersonality": "yes", "RestrictNamespaces": "yes", "SystemCallArchitectures": "native"}
TMPFILES = INFRA / "tmpfiles" / "hearthgauge.conf"


def first(u, section, key):
    vals = u.get(section, {}).get(key)
    return vals[-1] if vals else None


class EveryUnit(unittest.TestCase):
    def test_units_exist_and_parse(self):
        names = {p.name for p in UNITS}
        for want in SANDBOXED + ["hearthgauge-purge.timer", "hearthgauge-backup.timer"]:
            self.assertIn(want, names)
        for p in UNITS:
            parse_unit(p)

    def test_no_secret_value_and_no_credential_on_command_line(self):
        for p in UNITS:
            text = p.read_text()
            self.assertNotRegex(text, r"(?i)(token|secret|key)=[A-Za-z0-9+/]{16,}", p.name)
            for exe in parse_unit(p).get("Service", {}).get("ExecStart", []):
                self.assertNotIn("/etc/hearthgauge/secrets", exe, p.name)

    def test_sandbox_directives(self):
        for name in SANDBOXED:
            s = unit(name)["Service"]
            for k, v in COMMON.items():
                self.assertEqual(s.get(k, [None])[-1], v, f"{name}: {k}={v}")
            self.assertEqual(s.get("CapabilityBoundingSet"), [""], name)
            self.assertIn("MemoryMax", s, name)
            self.assertIn("RestrictAddressFamilies", s, name)

    def test_python_bin_is_a_variable_with_an_override_file(self):
        for name in SANDBOXED:
            if name == "cloudflared.service":
                continue
            s = unit(name)["Service"]
            self.assertEqual(s["Environment"][0], "PYTHON_BIN=/usr/bin/python3.11", name)
            self.assertIn("-/etc/hearthgauge/python.env", s["EnvironmentFile"], name)
            for exe in s["ExecStart"]:
                self.assertTrue(exe.startswith("/usr/bin/env ${PYTHON_BIN} -I /srv/hearthgauge/"), f"{name}: {exe}")

    def test_no_exec_line_starts_with_a_variable(self):
        """systemd 255 refuses a variable as the program ('Command ${PYTHON_BIN} is not executable', status 203/EXEC)."""
        for p in UNITS:
            for key, vals in parse_unit(p).get("Service", {}).items():
                if key.startswith("Exec"):
                    for v in vals:
                        prog = v.lstrip("@-:+!")
                        self.assertFalse(prog.startswith("$"), f"{p.name}: {key}={v}")

    def test_entry_scripts_exist_in_the_checkout(self):
        for p in UNITS:
            for exe in parse_unit(p).get("Service", {}).get("ExecStart", []) + parse_unit(p).get("Service", {}).get("ExecStartPre", []):
                m = re.search(r"-I (/srv/hearthgauge/\S+\.py)", exe)
                if not m:
                    continue
                local = repo_path_for(m.group(1))
                rel = local.relative_to(REPO).as_posix()
                self.assertTrue(local.is_file(), f"{p.name} runs {m.group(1)} but {rel} does not exist")


class Worker(unittest.TestCase):
    def setUp(self):
        self.u = unit("hearthgauge-worker@.service")
        self.s = self.u["Service"]

    def test_no_network_no_credentials(self):
        self.assertEqual(self.s["PrivateNetwork"], ["yes"])
        self.assertNotIn("LoadCredential", self.s)
        self.assertIn("/etc/hearthgauge/secrets", self.s["InaccessiblePaths"][0])

    def test_only_the_spool_is_writable_and_the_release_is_read_only(self):
        self.assertEqual(self.s["ReadWritePaths"], ["-/run/hearthgauge/spool"])
        self.assertEqual(self.s["ReadOnlyPaths"], ["/srv/hearthgauge"])
        self.assertEqual(self.s["SupplementaryGroups"], ["ddospool"])

    def test_long_lived_with_selfcheck_and_instance_id(self):
        self.assertEqual(self.s["Restart"], ["always"])
        self.assertTrue(self.s["ExecStartPre"][0].endswith("--selfcheck-only"))
        self.assertIn("--spool /run/hearthgauge/spool --id %i", self.s["ExecStart"][0])
        self.assertNotIn("--once-per-job", self.s["ExecStart"][0])
        self.assertEqual(self.s["RuntimeMaxSec"], ["6h"])
        self.assertEqual(self.s["MemoryMax"], ["1G"])
        self.assertEqual(self.s["WorkingDirectory"], ["/srv/hearthgauge/current"])
        self.assertEqual(self.s["Environment"][1], "PYTHONDONTWRITEBYTECODE=1")

    def test_wants_after_api_never_requires(self):
        self.assertIn("hearthgauge-api.service", self.u["Unit"]["Wants"][0])
        self.assertIn("hearthgauge-api.service", self.u["Unit"]["After"][0])
        for name in SANDBOXED:
            self.assertNotIn("Requires", unit(name).get("Unit", {}), name)
            self.assertNotIn("BindsTo", unit(name).get("Unit", {}), name)

    def test_memory_deny_write_execute_and_syscall_filter(self):
        self.assertEqual(self.s["MemoryDenyWriteExecute"], ["yes"])
        self.assertIn("~@privileged @resources", self.s["SystemCallFilter"])


class Gateway(unittest.TestCase):
    def setUp(self):
        self.s = unit("hearthgauge-api.service")["Service"]

    def test_credentials_are_exactly_the_four_named(self):
        got = {v.split(":")[0]: v.split(":")[1] for v in self.s["LoadCredential"]}
        self.assertEqual(got, {"pass_key": "/etc/hearthgauge/secrets/pass_key", "turnstile_secret": "/etc/hearthgauge/secrets/turnstile_secret",
                               "staging_token": "/etc/hearthgauge/secrets/staging_token", "answers_key": "/etc/hearthgauge/secrets/answers_key"})

    def test_spool_comes_from_tmpfiles_not_from_runtime_directory(self):
        """systemd re-applies User:Group to RuntimeDirectory= on every Exec, which put the spool back to group ddoapi (live finding)."""
        for k in ("RuntimeDirectory", "RuntimeDirectoryMode", "RuntimeDirectoryPreserve", "ExecStartPre"):
            self.assertNotIn(k, self.s, k)
        self.assertEqual(self.s["SupplementaryGroups"], ["ddospool"])
        self.assertEqual(self.s["Group"], ["ddoapi"], "the state directory must not be group ddospool")
        rows = {l.split()[1]: l.split() for l in TMPFILES.read_text().splitlines() if l.strip() and not l.startswith("#")}
        for path in ("/run/hearthgauge", "/run/hearthgauge/spool"):
            t, _, mode, user, group = rows[path][:5]
            self.assertEqual((t, mode, user, group), ("d", "2770", "ddoapi", "ddospool"), path)

    def test_network_allowed_but_no_new_address_families(self):
        self.assertNotIn("PrivateNetwork", self.s)
        self.assertEqual(self.s["RestrictAddressFamilies"], ["AF_INET AF_INET6 AF_UNIX"])

    def test_reads_config_and_writes_only_state_and_spool(self):
        self.assertEqual(self.s["EnvironmentFile"][0], "/etc/hearthgauge/gateway.env")
        self.assertEqual(self.s["ReadWritePaths"], ["/var/lib/hearthgauge /run/hearthgauge/spool"])
        self.assertEqual(self.s["MemoryMax"], ["512M"])
        self.assertEqual(self.s["ExecReload"], ["/bin/kill -HUP $MAINPID"])
        self.assertEqual(self.s["ExecStart"], ["/usr/bin/env ${PYTHON_BIN} -I /srv/hearthgauge/current/gateway/main.py"])


class Maintenance(unittest.TestCase):
    def test_selfcheck_is_a_oneshot_on_the_instance_release(self):
        s = unit("hearthgauge-selfcheck@.service")["Service"]
        self.assertEqual(s["Type"], ["oneshot"])
        self.assertEqual(s["ReadOnlyPaths"], ["/srv/hearthgauge/releases/%i"])
        self.assertIn("/srv/hearthgauge/releases/%i/worker/worker_main.py --selfcheck-only", s["ExecStart"][0])
        self.assertEqual(s["PrivateNetwork"], ["yes"])
        self.assertNotIn("RuntimeMaxSec", s)

    def test_purge_and_backup_have_no_network_and_write_only_state(self):
        for name in ("hearthgauge-purge.service", "hearthgauge-backup.service"):
            s = unit(name)["Service"]
            self.assertEqual(s["Type"], ["oneshot"], name)
            self.assertEqual(s["PrivateNetwork"], ["yes"], name)
            self.assertEqual(s["ReadWritePaths"], ["/var/lib/hearthgauge"], name)
            self.assertEqual(s["User"], ["ddoapi"], name)

    def test_backup_writes_into_the_backup_dir_and_keeps_three_days(self):
        s = unit("hearthgauge-backup.service")["Service"]
        self.assertTrue(s["ExecStart"][0].endswith("gateway/backup.py /var/lib/hearthgauge/backup"))
        self.assertIn("-mtime +3 -delete", s["ExecStartPost"][0])
        self.assertTrue(any("-name '.store-tmp-*' -delete" in c for c in s["ExecStartPost"]))      # a killed run's copy holds uploads

    def test_timers_point_at_their_service_and_catch_up(self):
        for kind, at in (("purge", "02:45"), ("backup", "03:15")):
            t = unit(f"hearthgauge-{kind}.timer")
            self.assertEqual(t["Timer"]["Unit"], [f"hearthgauge-{kind}.service"])
            self.assertEqual(t["Timer"]["OnCalendar"], [f"*-*-* {at}:00 UTC"])
            self.assertEqual(t["Timer"]["Persistent"], ["true"])
            self.assertEqual(t["Install"]["WantedBy"], ["timers.target"])
            self.assertTrue((INFRA / "systemd" / f"hearthgauge-{kind}.service").is_file())

    def test_counter_export_is_deferred_not_shipped(self):
        self.assertFalse((INFRA / "systemd" / "hearthgauge-counter-export.service").exists())


class Tunnel(unittest.TestCase):
    def test_cloudflared_is_conditional_and_uses_a_systemd_credential(self):
        u = unit("cloudflared.service")
        self.assertIn("/etc/hearthgauge/secrets/tunnel-credentials.json", u["Unit"]["ConditionPathExists"][0])
        self.assertEqual(u["Service"]["LoadCredential"], ["tunnel-credentials.json:/etc/hearthgauge/secrets/tunnel-credentials.json"])
        self.assertEqual(u["Service"]["User"], ["cloudflared"])
        self.assertNotIn("PrivateNetwork", u["Service"])

    def test_ingress_template_routes_only_the_gateway(self):
        text = (INFRA / "cloudflared" / "config.yml.tmpl").read_text()
        self.assertIn("service: http://127.0.0.1:8080", text)
        self.assertNotIn("8081", text.replace("127.0.0.1:8081) is deliberately NOT listed", ""))
        self.assertEqual(text.count("service:"), 2)
        self.assertIn("service: http_status:404", text)
        for ph in ("{{TUNNEL_ID}}", "{{API_HOSTNAME}}"):
            self.assertIn(ph, text)
        self.assertIn("/run/credentials/cloudflared.service/tunnel-credentials.json", text)
        self.assertNotRegex(text, r"(?m)^\s*(AccountTag|TunnelSecret)")


@unittest.skipUnless(shutil.which("systemd-analyze"), "systemd-analyze not available")
class SystemdAnalyze(unittest.TestCase):
    """Uses the host's systemd-analyze purely as a parser (offline, no unit is started or installed)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="units-"))
        for p in UNITS:
            shutil.copy2(p, cls.tmp / p.name)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_verify_reports_nothing_but_missing_executables(self):
        r = subprocess.run(["systemd-analyze", "verify"] + [str(p) for p in sorted(self.tmp.iterdir())], capture_output=True, text=True, timeout=60)
        bad = [l for l in (r.stdout + r.stderr).splitlines() if l.strip() and "is not executable" not in l]
        self.assertEqual(bad, [])

    def test_worker_exposure_is_at_most_2_5(self):
        r = subprocess.run(["systemd-analyze", "security", "--offline=yes", "--no-pager", str(self.tmp / "hearthgauge-worker@.service")],
                           capture_output=True, text=True, timeout=60)
        m = re.search(r"exposure level for \S+: ([0-9.]+)", r.stdout)
        if not m:
            self.skipTest("this systemd-analyze has no --offline security mode")
        self.assertLessEqual(float(m.group(1)), 2.5, "recorded 0.6 on systemd 255 (2026-11-21)")


if __name__ == "__main__":
    unittest.main()


class ReadWritePathsExist(unittest.TestCase):
    """A ReadWritePaths= entry that does not exist when the namespace is built fails the unit with 226/NAMESPACE."""

    def test_every_read_write_path_is_created_by_the_unit_or_optional(self):
        for p in UNITS:
            s = parse_unit(p).get("Service", {})
            made = set()
            if p.name == "hearthgauge-api.service":      # created at boot by the tmpfiles.d drop-in
                made.update(l.split()[1] for l in TMPFILES.read_text().splitlines() if l.strip() and not l.startswith("#"))
            for d in s.get("RuntimeDirectory", []):
                made.update("/run/" + x for x in d.split())
            for d in s.get("StateDirectory", []):
                made.update("/var/lib/" + x for x in d.split())
            for line in s.get("ReadWritePaths", []):
                for path in line.split():
                    if path.startswith("-"):
                        continue
                    self.assertIn(path, made, f"{p.name}: ReadWritePaths={path} is neither created by the unit, nor by tmpfiles.d, nor '-'-prefixed")


class Expert(unittest.TestCase):
    """The read-only MCP unit (Release 0, contracts/mcp-profile.md section 6) and the owner's compute slice."""

    def setUp(self):
        self.u = unit("hearthgauge-expert.service")
        self.s = self.u["Service"]

    def test_sandbox_directives_equal_the_other_units(self):
        for k, v in COMMON.items():
            self.assertEqual(first(self.u, "Service", k), v, k)
        self.assertEqual(self.s["CapabilityBoundingSet"], [""])
        self.assertEqual(self.s["MemoryDenyWriteExecute"], ["yes"])
        self.assertIn("~@privileged @resources", self.s["SystemCallFilter"])

    def test_bounded_and_loopback_only(self):
        self.assertEqual(self.s["MemoryMax"], ["512M"])
        self.assertEqual(self.s["CPUQuota"], ["50%"])
        self.assertEqual(self.s["IPAddressDeny"], ["any"])
        self.assertEqual(self.s["IPAddressAllow"], ["127.0.0.1"])
        self.assertNotIn("AF_INET6", self.s["RestrictAddressFamilies"][0])

    def test_no_secret_no_credential_no_write(self):
        self.assertNotIn("LoadCredential", self.s)
        self.assertNotIn("EnvironmentFile", self.s)
        self.assertNotIn("ReadWritePaths", self.s)
        self.assertNotIn("StateDirectory", self.s)
        self.assertEqual(self.s["ReadOnlyPaths"], ["/srv/hearthgauge-expert"])
        for path in ("/etc/hearthgauge", "/var/lib/hearthgauge", "/srv/hearthgauge"):
            self.assertIn(path, self.s["InaccessiblePaths"][0].split(), path)
        self.assertEqual(self.s["User"], ["ddoexpert"])

    def test_command_line_follows_the_contract(self):
        cmd = self.s["ExecStart"][0]
        self.assertTrue(cmd.startswith("/usr/bin/python3 "), cmd)           # systemd 255 refuses a variable as the program
        self.assertIn("-m ddoagent.mcp_http", cmd)
        self.assertIn("--listen 127.0.0.1:18085", cmd)
        self.assertIn("--kb-dir /srv/hearthgauge-expert/current/web/kb", cmd)
        self.assertNotIn(" -I ", cmd)                                         # -I would hide the working directory from -m: the module is not found
        self.assertEqual(self.s["WorkingDirectory"], ["/srv/hearthgauge-expert/current"])
        self.assertIn("APP_ENV=prod", self.s["Environment"])
        self.assertNotRegex(" ".join(self.s["Environment"]), r"ANTHROPIC")

    def test_never_requires_or_binds_the_main_units(self):
        self.assertNotIn("Requires", self.u["Unit"])
        self.assertNotIn("BindsTo", self.u["Unit"])
        self.assertNotIn("hearthgauge-api", json.dumps(self.u["Unit"]))

    def test_the_port_is_the_contract_one_and_is_not_8081_or_8082(self):
        self.assertNotRegex(self.s["ExecStart"][0], r":808[12]\b")

    def test_compute_slice_gives_the_owner_low_priority_and_a_ceiling(self):
        sl = parse_unit(INFRA / "systemd" / "compute.slice")["Slice"]
        self.assertLess(int(sl["CPUWeight"][0]), 100)
        self.assertRegex(sl["CPUQuota"][0], r"^[123]00%$")                    # at most 3 of the 4 cores
        self.assertIn("MemoryMax", sl)
        self.assertIn("MemoryHigh", sl)

    def test_compute_slice_is_never_installed_by_a_script(self):
        for name in ("provision.sh", "deploy.sh", "check-node.sh"):
            text = "\n".join(l for l in (INFRA / name).read_text().splitlines() if not l.lstrip().startswith("#"))
            self.assertNotIn("compute.slice", text.replace("compute.slice is never", ""), name)
