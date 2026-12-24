"""provision.sh, check-node.sh, cloud-init.yaml and the config templates, linted offline.

provision.sh is only ever run with --dry-run here (no root, nothing installed, nothing written); the OS and Python probes are
overridden through HEARTHGAUGE_OS_RELEASE and HEARTHGAUGE_PYTHON_VERSION.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.infra.helpers import INFRA, REPO

PROVISION = INFRA / "provision.sh"
CHECK = INFRA / "check-node.sh"


def os_release(tmp: Path, os_id: str, version: str) -> Path:
    p = tmp / f"os-release-{os_id}-{version}"
    p.write_text(f'ID={os_id}\nVERSION_ID="{version}"\n')
    return p


def code_only(text: str) -> str:
    """Shell text without full-line comments (comments may legitimately mention the forbidden words)."""
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))


def fake_dpkg(tmp: Path, installed=()) -> Path:
    """A dpkg-query stand-in reporting only ``installed`` packages, so the dry run does not depend on the host's packages."""
    d = Path(tempfile.gettempdir()) / f"hg-fakebin-{os.getuid()}-{'-'.join(installed) or 'none'}"
    d.mkdir(exist_ok=True)
    f = d / "dpkg-query"
    f.write_text('#!/bin/sh\nfor a; do p="$a"; done\ncase " %s " in *" $p "*) printf installed ;; *) exit 1 ;; esac\n' % " ".join(installed))
    f.chmod(0o755)
    return d


def provision(tmp: Path, *args, os_id="debian", version="12", py="3.11.2", provider=None, installed=()):
    env = {"PATH": f"{fake_dpkg(tmp, installed)}:{os.environ['PATH']}", "HEARTHGAUGE_OS_RELEASE": str(os_release(tmp, os_id, version)), "HEARTHGAUGE_PYTHON_VERSION": py, "HOME": str(tmp)}
    if provider:
        env["PROVIDER"] = provider
    return subprocess.run(["bash", str(PROVISION), *args], capture_output=True, text=True, env=env, timeout=60)


class ProvisionDryRun(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="prov-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def tunnel_run(self, existing):
        cfg = self.tmp / "cf-config.yml"
        if existing:
            cfg.write_text("ingress:\n  - hostname: other.example.org\n    service: http://127.0.0.1:9000\n  - service: http_status:404\n")
        env = {"PATH": f"{fake_dpkg(self.tmp)}:{os.environ['PATH']}", "HEARTHGAUGE_OS_RELEASE": str(os_release(self.tmp, "debian", "12")),
               "HEARTHGAUGE_PYTHON_VERSION": "3.11.2", "HOME": str(self.tmp), "HEARTHGAUGE_CLOUDFLARED_CONFIG": str(cfg),
               "TUNNEL_ID": "abc", "API_HOSTNAME": "api.example.org"}
        return subprocess.run(["bash", str(PROVISION), "--role", "prod", "--dry-run"], capture_output=True, text=True, env=env, timeout=60), cfg

    def test_an_existing_tunnel_config_is_kept_and_the_operator_is_told_what_to_do(self):
        r, cfg = self.tunnel_run(True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("render cloudflared/config.yml.tmpl", r.stdout)
        self.assertIn("left unchanged", r.stdout)
        self.assertIn("tunnel_ingress.py", r.stderr)
        self.assertIn("Fix:", r.stderr)
        self.assertIn("other.example.org", cfg.read_text())

    def test_a_missing_tunnel_config_is_rendered(self):
        r, _ = self.tunnel_run(False)
        self.assertIn("render cloudflared/config.yml.tmpl", r.stdout)

    def test_prod_on_debian12_python311_passes_and_uses_python311(self):
        r = provision(self.tmp, "--role", "prod", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("PY312-STAGING", r.stdout)
        self.assertIn("PYTHON_BIN=/usr/bin/python3.11", r.stdout)

    def test_staging_accepts_ubuntu_2404_with_the_py312_warning(self):
        r = provision(self.tmp, "--role", "staging", "--dry-run", os_id="ubuntu", version="24.04", py="3.12.3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("PY312-STAGING", r.stdout)
        self.assertIn("PYTHON_BIN=/usr/bin/python3", r.stdout)

    def test_prod_on_a_non_debian12_host_exits_1_with_a_fix_line(self):
        copy = self.tmp / "infra"  # without a developer's local targets.env, which may set PROVIDER
        shutil.copytree(INFRA, copy, ignore=shutil.ignore_patterns("targets.env"))
        for os_id, ver, py in (("ubuntu", "24.04", "3.12.3"), ("debian", "11", "3.9.2"), ("debian", "12", "3.12.1")):
            env = {"PATH": f"{fake_dpkg(self.tmp, ())}:{os.environ['PATH']}", "HEARTHGAUGE_OS_RELEASE": str(os_release(self.tmp, os_id, ver)),
                   "HEARTHGAUGE_PYTHON_VERSION": py, "HOME": str(self.tmp)}
            r = subprocess.run(["bash", str(copy / "provision.sh"), "--role", "prod", "--dry-run"], capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(r.returncode, 1, (os_id, ver, py))
            self.assertRegex(r.stderr, r"(?m)^Fix: ")

    def test_prod_accepts_ubuntu_2404_python312_only_for_oracle(self):
        r = provision(self.tmp, "--role", "prod", "--dry-run", os_id="ubuntu", version="24.04", py="3.12.3", provider="oracle")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("PY312-PROD", r.stdout)
        self.assertIn("PYTHON_BIN=/usr/bin/python3", r.stdout)
        self.assertIn("PROVIDER=oracle", r.stdout)
        self.assertNotRegex(r.stdout, r"\bufw\b")

    def test_oracle_dry_run_ensures_persistent_firewall_and_masks_rpcbind(self):
        r = provision(self.tmp, "--role", "prod", "--dry-run", os_id="ubuntu", version="24.04", py="3.12.3", provider="oracle")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"\+ env DEBIAN_FRONTEND=noninteractive apt-get install -y -o Dpkg::Options::=--force-confold iptables-persistent netfilter-persistent")
        self.assertIn("netfilter-persistent reload, only if INPUT has no final REJECT or DROP", r.stdout)
        self.assertIn("mask rpcbind.socket rpcbind.service", r.stdout)
        self.assertNotIn("ufw", r.stdout + r.stderr)
        self.assertNotRegex(r.stdout, r"iptables -[FXPAID]|--flush")

    def test_oracle_dry_run_purges_ufw_when_installed_and_says_so(self):
        r = provision(self.tmp, "--role", "prod", "--dry-run", os_id="ubuntu", version="24.04", py="3.12.3", provider="oracle", installed=("ufw",))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("apt-get purge -y ufw", r.stdout)
        self.assertIn("ufw is installed on this Oracle host", r.stderr)
        self.assertLess(r.stdout.index("apt-get purge -y ufw"), r.stdout.index("iptables-persistent"))

    def test_the_default_debian_path_has_no_firewall_package_or_rpcbind_action(self):
        copy = self.tmp / "infra"  # without a developer's local targets.env, which may set PROVIDER
        shutil.copytree(INFRA, copy, ignore=shutil.ignore_patterns("targets.env"))
        env = {"PATH": f"{fake_dpkg(self.tmp, ('ufw',))}:{os.environ['PATH']}", "HEARTHGAUGE_OS_RELEASE": str(os_release(self.tmp, "debian", "12")),
               "HEARTHGAUGE_PYTHON_VERSION": "3.11.2", "HOME": str(self.tmp)}
        r = subprocess.run(["bash", str(copy / "provision.sh"), "--role", "prod", "--dry-run"], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotRegex(r.stdout + r.stderr, r"iptables-persistent|netfilter-persistent|rpcbind|apt-get purge")

    def test_oracle_does_not_weaken_the_other_prod_checks(self):
        for os_id, ver, py in (("debian", "12", "3.12.1"), ("ubuntu", "22.04", "3.10.12"), ("ubuntu", "24.04", "3.11.2"), ("fedora", "40", "3.12.0")):
            r = provision(self.tmp, "--role", "prod", "--dry-run", os_id=os_id, version=ver, py=py, provider="oracle")
            self.assertEqual(r.returncode, 1, (os_id, ver, py))
            self.assertRegex(r.stderr, r"(?m)^Fix: ")

    def test_unknown_provider_is_refused_and_debian_prod_still_works_with_oracle_set(self):
        r = provision(self.tmp, "--role", "prod", "--dry-run", provider="acme")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Fix:", r.stderr)
        r = provision(self.tmp, "--role", "prod", "--dry-run", provider="oracle")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("PY312-PROD", r.stdout)

    def test_staging_refuses_other_systems_too(self):
        r = provision(self.tmp, "--role", "staging", "--dry-run", os_id="fedora", version="40", py="3.12.0")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Fix:", r.stderr)

    def test_arguments_are_validated_with_fix_lines(self):
        for args in ([], ["--role", "bogus"], ["--role", "prod", "--access-mode", "open"], ["--role", "prod", "--nope"]):
            r = provision(self.tmp, *args, "--dry-run")
            self.assertEqual(r.returncode, 1, args)
            self.assertIn("Fix:", r.stderr)

    def test_without_root_a_real_run_refuses_but_dry_run_does_not(self):
        if os.geteuid() == 0:
            self.skipTest("running as root")
        r = provision(self.tmp, "--role", "prod")
        self.assertEqual(r.returncode, 1)
        self.assertIn("must run as root", r.stderr)

    def test_dry_run_prints_the_whole_plan_and_changes_nothing(self):
        r = provision(self.tmp, "--role", "prod", "--dry-run")
        out = r.stdout
        for want in ("groupadd --system ddospool", "install -d -o root -g root -m 0700 /etc/hearthgauge/secrets",
                     "install -d -o ddoapi -g ddoapi -m 0750 /var/lib/hearthgauge", "install -d -o root -g ddoapi -m 0750 /etc/hearthgauge",
                     "generate secret pass_key", "generate secret staging_token", "generate secret answers_key", "systemctl daemon-reload",
                     "enable --now hearthgauge-purge.timer hearthgauge-backup.timer", "/etc/systemd/journald.conf.d/hearthgauge.conf"):
            self.assertIn(want, out)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if not p.name.startswith("os-release")), [])

    def test_every_role_gets_an_empty_turnstile_placeholder_and_a_warning(self):
        """LoadCredential= fails the API unit (243/CREDENTIALS) on a missing file; an empty file reads as no secret."""
        for role in ("prod", "staging"):
            r = provision(self.tmp, "--role", role, "--dry-run", os_id="ubuntu", version="24.04", py="3.12.3", provider="oracle")
            self.assertIn("write empty placeholder turnstile_secret (0600 root:root)", r.stdout, role)
            self.assertIn("must be filled before HEARTHGAUGE_TURNSTILE=on", r.stderr, role)
            self.assertIn("Fix:", r.stderr, role)
        text = code_only(PROVISION.read_text())
        self.assertIn(": > /etc/hearthgauge/secrets/turnstile_secret", text)
        self.assertNotIn("UNSET-staging-placeholder", text)

    def test_staging_turns_turnstile_off(self):
        r = provision(self.tmp, "--role", "staging", "--dry-run", os_id="ubuntu", version="24.04", py="3.12.3")
        self.assertIn("turnstile off", r.stdout)

    def test_spool_directories_come_from_a_tmpfiles_drop_in_applied_after_the_users_exist(self):
        r = provision(self.tmp, "--role", "prod", "--dry-run")
        out = r.stdout
        self.assertIn("/tmpfiles/hearthgauge.conf /etc/tmpfiles.d/hearthgauge.conf", out)
        self.assertIn("systemd-tmpfiles --create /etc/tmpfiles.d/hearthgauge.conf", out)
        self.assertLess(out.index("useradd --system --no-create-home --shell /usr/sbin/nologin -g ddoworker"), out.index("systemd-tmpfiles --create"))

    def test_provider_read_from_targets_env_and_env_wins(self):
        copy = self.tmp / "infra"
        shutil.copytree(INFRA, copy, ignore=shutil.ignore_patterns("targets.env"))
        (copy / "targets.env").write_text("PROVIDER=oracle\nprod=ssh:ops@192.0.2.1\n")
        env = {"PATH": os.environ["PATH"], "HEARTHGAUGE_OS_RELEASE": str(os_release(self.tmp, "ubuntu", "24.04")),
               "HEARTHGAUGE_PYTHON_VERSION": "3.12.3", "HOME": str(self.tmp)}
        r = subprocess.run(["bash", str(copy / "provision.sh"), "--role", "prod", "--dry-run"], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("PY312-PROD", r.stdout)
        r = subprocess.run(["bash", str(copy / "provision.sh"), "--role", "prod", "--dry-run"], capture_output=True, text=True, env={**env, "PROVIDER": "bogus"}, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unknown PROVIDER", r.stdout + r.stderr)

    def test_the_dry_run_never_touches_ufw_or_sshd(self):
        text = code_only(PROVISION.read_text())
        self.assertNotRegex(text, r"\bufw (allow|deny|limit|enable|default|--force)|\b(sshd|systemctl restart ssh)\b")
        self.assertNotRegex(text, r"\bapt-get install[^\n]*\bufw\b")  # ufw is only ever purged, and only in the Oracle branch
        self.assertEqual([l for l in text.splitlines() if "ufw" in l and "purge" not in l and "pkg_installed ufw" not in l and "echo" not in l], [])


class ProvisionStatic(unittest.TestCase):
    text = PROVISION.read_text()

    def test_provider_falls_back_to_targets_env_then_the_host_marker(self):
        self.assertIn("targets.env", self.text)
        self.assertIn('[ -r /etc/hearthgauge/provider ]', self.text)
        self.assertNotIn("rm -f /etc/hearthgauge/provider", self.text)
        self.assertLess(self.text.index('echo "$provider" > /etc/hearthgauge/provider'), self.text.index('. "$here/versions.env"'))

    def test_modes_match_the_layout_table(self):
        for frag in ("-m 0755 /srv/hearthgauge /srv/hearthgauge/releases", "-o ddoapi -g ddoapi -m 0750 /var/lib/hearthgauge /var/lib/hearthgauge/backup",
                     "-o root -g ddoapi -m 0750 /etc/hearthgauge /etc/hearthgauge/flags", "-o root -g root -m 0700 /etc/hearthgauge/secrets"):
            self.assertIn(frag, self.text)

    def test_secret_generation_is_private_and_silent(self):
        self.assertIn("head -c 32 /dev/urandom | base64", self.text)
        self.assertIn("umask 077", self.text)
        self.assertNotRegex(code_only(self.text), r"echo[^\n]*\$\(cat[^\n]*secrets")
        self.assertNotRegex(code_only(self.text), r"cat /etc/hearthgauge/secrets")

    def test_no_curl_pipe_to_a_shell_and_cloudflared_is_pinnable(self):
        self.assertNotRegex(code_only(self.text), r"curl[^\n]*\|\s*(ba)?sh")
        self.assertIn("CLOUDFLARED_VERSION", self.text)
        v = (INFRA / "versions.env").read_text()
        self.assertIn("CLOUDFLARED_VERSION=", v)
        self.assertIn("https://pkg.cloudflare.com/", v)

    def test_python_selection_follows_the_spec(self):
        self.assertIn("PY312-STAGING", self.text)
        self.assertIn("PY312-PROD", self.text)
        self.assertIn("/etc/hearthgauge/python.env", self.text)

    def test_oracle_firewall_step_keeps_the_image_rules_and_never_flushes(self):
        code = "\n".join(l for l in code_only(self.text).splitlines() if "echo" not in l)  # advice printed to the owner is not an action
        self.assertIn("/etc/iptables/rules.v4", code)
        self.assertNotRegex(code, r"iptables (-[AIDFPX]\b|-I |--flush)|netfilter-persistent (save|flush)|iptables-restore|ip6tables")
        self.assertNotRegex(code, r"-t (nat|mangle)|InstanceServices|-F\b")
        self.assertIn("--dport 22", code)

    def test_oracle_step_installs_persistence_purges_ufw_and_masks_rpcbind(self):
        code = code_only(self.text)
        self.assertIn("pkg_installed ufw", code)
        self.assertIn("apt-get purge -y ufw", code)
        self.assertIn("DEBIAN_FRONTEND=noninteractive", code)
        self.assertIn("--force-confold iptables-persistent netfilter-persistent", code)
        self.assertRegex(code, r"netfilter-persistent reload")
        self.assertRegex(code, r"-j \(REJECT\|DROP\)")  # reload only when INPUT is not already closed
        self.assertIn("systemctl enable netfilter-persistent", code)
        self.assertRegex(code, r"rpcbind\.socket rpcbind\.service")
        self.assertIn("systemctl mask", code)
        self.assertIn("disable --now", code)
        # all of it sits inside the oracle branch, after the helper definition
        branch = code[code.index('if [ "$provider" = oracle ]; then\n  rules='):code.index("for g in ddospool")]
        for needle in ("iptables-persistent", "rpcbind", "apt-get purge"):
            self.assertIn(needle, branch)
            self.assertNotIn(needle, code.replace(branch, ""))

    def test_nothing_is_architecture_specific(self):
        for name in ("provision.sh", "versions.env", "cloud-init.yaml", "check-node.sh", "build_artifact.py"):
            self.assertNotRegex((INFRA / name).read_text().lower(), r"amd64|x86_64|x86-64", name)

    def test_every_installed_unit_comes_from_infra_systemd(self):
        self.assertIn('"$here"/systemd/*.service "$here"/systemd/*.timer', self.text)

    def test_cloudflared_only_enabled_when_credentials_exist(self):
        self.assertRegex(self.text, r'tunnel-credentials\.json \] && \[ -e "\$cf_cfg" \]')

    def test_substitutions_cover_every_placeholder_of_the_templates(self):
        for tmpl in ("gateway.env.tmpl", "cloudflared/config.yml.tmpl"):
            for ph in set(re.findall(r"\{\{([A-Z_]+)\}\}", (INFRA / tmpl).read_text())):
                self.assertIn("{{%s}}" % ph, self.text, f"{tmpl}: {ph} is never substituted")

    def test_shell_syntax_and_shellcheck(self):
        for f in (PROVISION, CHECK):
            self.assertEqual(subprocess.run(["bash", "-n", str(f)], capture_output=True).returncode, 0, f.name)
        if shutil.which("shellcheck"):
            r = subprocess.run(["shellcheck", "-S", "warning", str(PROVISION), str(CHECK)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout)

    def test_scripts_are_executable_and_strict(self):
        for f in (PROVISION, CHECK):
            self.assertTrue(os.access(f, os.X_OK), f.name)
        self.assertIn("set -euo pipefail", self.text)


class CheckNode(unittest.TestCase):
    text = CHECK.read_text()

    def test_has_every_check_of_the_spec(self):
        for frag in ("python_prod_311", "RELEASE.json", "data/ddobuilder", "test ! -w", "PrivateNetwork", "test ! -r /etc/hearthgauge/secrets/pass_key",
                     "700 root:root", "store.db", "journald.conf.d/hearthgauge.conf", "hearthgauge-backup.timer", "hearthgauge-purge.timer", "-mmin -1800",
                     "cloudflared_run", "*.in", "reboot-required", "no_public_listen", "--selfcheck-only", "import gateway.config"):
            self.assertIn(frag, self.text)

    def test_pass_fail_format_and_exit_code(self):
        self.assertIn('echo "PASS  $1"', self.text)
        self.assertIn('echo "FAIL  $1"', self.text)
        self.assertIn("exit $fail", self.text)

    def test_oracle_judges_the_image_firewall_not_ufw(self):
        self.assertIn("/etc/hearthgauge/provider", self.text)
        self.assertIn("ipt_closed", self.text)
        self.assertIn("ipt_only_ssh", self.text)

    def test_oracle_requires_netfilter_persistent_installed_and_enabled(self):
        self.assertRegex(self.text, r"persist_ok\(\)\s+\{[^\n]*netfilter-persistent[^\n]*systemctl is-enabled")
        self.assertRegex(self.text, r'if \[ "\$provider" = oracle \]; then report "netfilter-persistent installed and enabled[^"]*" persist_ok')

    def test_oracle_prod_accepts_python_312_with_a_warning(self):
        self.assertIn("PY312-PROD", self.text)
        self.assertRegex(self.text, r'if \[ "\$provider" = oracle \]; then\n\s+report "Python is 3\.11 or 3\.12 \(production')
        self.assertIn("python_prod_311", self.text)

    def test_it_changes_nothing(self):
        self.assertNotRegex(code_only(self.text), r"\b(rm|chmod|chown|mv|apt-get|systemctl (start|stop|restart|enable)|ufw (allow|deny|enable))\b")

    def test_staging_role_skips_host_checks_and_warns(self):
        self.assertIn("PY312-STAGING", self.text)
        self.assertRegex(self.text, r'if \[ "\$role" = prod \]; then')

    def _turnstile_verdict(self, content, env_line):
        """Runs the real turnstile_ok()/turnstile_on() definitions against a temp copy of /etc/hearthgauge."""
        tmp = Path(tempfile.mkdtemp(prefix="chk-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / "secrets").mkdir()
        (tmp / "secrets" / "turnstile_secret").write_text(content)
        (tmp / "gateway.env").write_text(env_line + "\n")
        funcs = [l for l in self.text.splitlines() if l.startswith(("turnstile_on()", "turnstile_ok()"))]
        self.assertEqual(len(funcs), 2)
        script = "\n".join(funcs).replace("/etc/hearthgauge", str(tmp)) + "\nturnstile_ok\n"
        return subprocess.run(["bash", "-c", script]).returncode == 0

    def test_empty_turnstile_secret_fails_only_when_turnstile_is_on(self):
        self.assertTrue(self._turnstile_verdict("", "HEARTHGAUGE_TURNSTILE=off"))
        self.assertFalse(self._turnstile_verdict("", "HEARTHGAUGE_TURNSTILE=on"))
        self.assertTrue(self._turnstile_verdict("abc", "HEARTHGAUGE_TURNSTILE=on"))
        self.assertIn('report "turnstile secret filled (or turnstile off)" turnstile_ok', self.text)
        self.assertIn("NOTE  turnstile_secret is empty", self.text)
        self.assertIn('report "secret files are present, mode 600"', self.text)

    def test_unknown_role_is_refused(self):
        r = subprocess.run(["bash", str(CHECK), "--role", "bogus"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("Fix:", r.stderr)


class CheckNodePublic(unittest.TestCase):
    """check-node.sh --public: only the "public:" lines are looked at (the host checks around them depend on the machine)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="chkpub-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "secrets").mkdir()
        (self.tmp / "units").mkdir()
        (self.tmp / "secrets" / "turnstile_secret").write_text("x")
        (self.tmp / "secrets" / "answers_key").write_text("y")
        (self.tmp / "units" / "hearthgauge-api.service").write_text("LoadCredential=turnstile_secret:/a\nLoadCredential=answers_key:/b\n")
        self.env_file = self.tmp / "gateway.env"

    def lines(self, gateway_env, *args):
        self.env_file.write_text(gateway_env)
        env = {**os.environ, "HEARTHGAUGE_GATEWAY_ENV": str(self.env_file), "HEARTHGAUGE_SECRETS_DIR": str(self.tmp / "secrets"), "HEARTHGAUGE_UNIT_DIR": str(self.tmp / "units")}
        r = subprocess.run(["bash", str(CHECK), "--role", "staging", *args], capture_output=True, text=True, env=env, timeout=120)
        return [ln for ln in r.stdout.splitlines() if "public:" in ln]

    def test_without_the_flag_there_are_no_public_lines(self):
        self.assertEqual(self.lines("HEARTHGAUGE_ACCESS_MODE=staging\n"), [])

    def test_a_ready_host_passes_every_public_line(self):
        out = self.lines("HEARTHGAUGE_ACCESS_MODE=public\nHEARTHGAUGE_ALLOWED_ORIGIN=https://site.example.org\nHEARTHGAUGE_TURNSTILE=on\n", "--public")
        self.assertEqual(len(out), 6)
        self.assertTrue(all(ln.startswith("PASS") for ln in out), out)

    def test_a_staging_host_fails_the_mode_origin_and_turnstile_lines(self):
        out = self.lines("HEARTHGAUGE_ACCESS_MODE=staging\nHEARTHGAUGE_ALLOWED_ORIGIN=\nHEARTHGAUGE_TURNSTILE=off\n", "--public")
        self.assertEqual([ln[:4] for ln in out], ["FAIL", "FAIL", "FAIL", "PASS", "PASS", "PASS"])

    def test_a_wildcard_or_http_origin_fails_and_an_empty_secret_fails(self):
        (self.tmp / "secrets" / "turnstile_secret").write_text("")
        out = self.lines("HEARTHGAUGE_ACCESS_MODE=public\nHEARTHGAUGE_ALLOWED_ORIGIN=https://a.example.org,http://b.example.org\n", "--public")
        self.assertEqual([ln[:4] for ln in out], ["PASS", "FAIL", "PASS", "FAIL", "PASS", "PASS"])


class CloudInit(unittest.TestCase):
    text = (INFRA / "cloud-init.yaml").read_text()

    def test_parses_and_keeps_the_hardening(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed")
        d = yaml.safe_load(self.text)
        self.assertEqual([u["name"] for u in d["users"]], ["ops"])
        self.assertNotIn("restic", d["packages"])
        self.assertNotIn("python3-venv", d["packages"])
        paths = {f["path"] for f in d["write_files"]}
        self.assertIn("/etc/ssh/sshd_config.d/10-hardening.conf", paths)
        self.assertIn("/etc/systemd/journald.conf.d/hearthgauge.conf", paths)
        cmds = "\n".join(d["runcmd"])
        self.assertIn("ufw limit 22/tcp", cmds)
        self.assertNotRegex(cmds, r"ufw allow")
        self.assertNotIn("ufw", d["packages"])  # it Conflicts with iptables-persistent on Ubuntu (Oracle)
        branch = [c for c in d["runcmd"] if "/etc/iptables/rules.v4" in c][0]
        then_part, else_part = branch.split("; else ", 1)
        self.assertNotIn("ufw", then_part.replace("ufw not installed", ""))
        self.assertIn("install -y ufw", else_part)
        self.assertIn("/etc/iptables/rules.v4", cmds)  # Oracle: the image firewall is kept, ufw is not stacked on top

    def test_ufw_is_installed_only_in_the_branch_without_the_provider_firewall(self):
        code = "\n".join(l for l in self.text.splitlines() if not l.lstrip().startswith("#"))
        self.assertEqual(len(re.findall(r"install -y ufw", code)), 1)
        self.assertNotRegex(code, r"(?m)^\s+- ufw\s*$")

    def test_placeholder_key_only_and_no_secret(self):
        self.assertIn("AAAA_REPLACE_WITH_YOUR_PUBLIC_KEY", self.text)
        self.assertNotRegex(self.text, r"ssh-ed25519 AAAAC3")
        self.assertIn("PasswordAuthentication no", self.text)
        self.assertIn("PermitRootLogin no", self.text)

    def test_journald_content_matches_the_shipped_drop_in(self):
        conf = (INFRA / "journald-hearthgauge.conf").read_text()
        for line in ("Storage=persistent", "SystemMaxUse=200M", "MaxRetentionSec=7day"):
            self.assertIn(line, conf)
            self.assertIn(line, self.text)

    def test_journald_retention_matches_policy_log_days(self):
        import json
        days = json.loads((REPO / "policy" / "policy.json").read_text())["retention"]["log_days"]
        for text in ((INFRA / "journald-hearthgauge.conf").read_text(), self.text):
            self.assertIn(f"MaxRetentionSec={days}day", text)
        runbook = (INFRA / "RUNBOOK.md").read_text()
        self.assertIn(f"Logs ({days} days", runbook)

    def test_debian_12(self):
        self.assertIn("Debian 12", self.text)
        self.assertNotIn("Ubuntu 24.04", self.text)


class GatewayEnvTemplate(unittest.TestCase):
    def render(self, mode, turnstile, origin):
        t = (INFRA / "gateway.env.tmpl").read_text()
        return t.replace("{{ACCESS_MODE}}", mode).replace("{{ALLOWED_ORIGIN}}", origin).replace("{{TURNSTILE}}", turnstile)

    def parse(self, text):
        return dict(l.split("=", 1) for l in text.splitlines() if l and not l.startswith("#"))

    def test_every_key_is_a_variable_the_gateway_reads(self):
        cfg = (REPO / "gateway" / "config.py").read_text()
        for k in self.parse(self.render("staging", "off", "")):
            self.assertIn(k, cfg, k)

    def test_no_secret_names_or_values_in_the_template(self):
        t = code_only((INFRA / "gateway.env.tmpl").read_text()).upper().replace("HEARTHGAUGE_TURNSTILE", "")
        for word in ("PASS_KEY", "SECRET", "TOKEN", "PASSWORD", "KEY="):
            self.assertNotIn(word, t)

    def test_rendered_files_load_in_the_real_config_class(self):
        from gateway.config import Config
        tmp = Path(tempfile.mkdtemp(prefix="cred-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for name in ("pass_key", "turnstile_secret", "staging_token"):
            (tmp / name).write_text("x" * 16)
        for mode, ts in (("staging", "off"), ("staging", "on"), ("public", "on")):
            env = self.parse(self.render(mode, ts, "https://pages.example"))
            cfg = Config.from_env(env, credentials_dir=str(tmp))
            self.assertEqual((cfg.listen_host, cfg.listen_port, cfg.access_mode), ("127.0.0.1", 8080, mode))
            self.assertEqual(cfg.release_dir, "/srv/hearthgauge/current")
            self.assertEqual(cfg.spool, "/run/hearthgauge/spool")
            self.assertEqual(cfg.db, "/var/lib/hearthgauge/store.db")

    def test_public_with_turnstile_off_is_refused_by_the_gateway(self):
        from gateway.config import Config, ConfigError
        with self.assertRaises(ConfigError):
            Config.from_env(self.parse(self.render("public", "off", "https://pages.example")), credentials_dir="")

    def test_paths_match_the_units(self):
        env = self.parse(self.render("staging", "off", ""))
        self.assertEqual(env["HEARTHGAUGE_SPOOL"], "/run/hearthgauge/spool")
        self.assertTrue(env["HEARTHGAUGE_DB"].startswith("/var/lib/hearthgauge/"))
        self.assertTrue(env["HEARTHGAUGE_LISTEN"].startswith("127.0.0.1:"))


if __name__ == "__main__":
    unittest.main()


class OracleDoc(unittest.TestCase):
    text = (INFRA / "providers" / "oracle.md").read_text()

    def test_documents_the_live_findings(self):
        for needle in ("iptables-persistent", "Conflicts", "rpcbind", "Ephemeral public IP", "internet gateway", "ip6tables", "InstanceServices"):
            self.assertIn(needle, self.text)

    def test_no_longer_claims_the_kit_installs_ufw_on_oracle(self):
        self.assertIn("Do not install `ufw`", self.text)
        self.assertNotIn("only checks that tcp 22 stays accepted", self.text)


class ExpertProfile(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="provtest-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_default_dry_run_does_not_install_the_expert_unit_or_user(self):
        out = provision(self.tmp, "--role", "prod", "--dry-run").stdout
        self.assertNotIn("hearthgauge-expert", out)
        self.assertNotIn("ddoexpert", out)
        self.assertNotIn("compute.slice", out)
        self.assertIn("/etc/systemd/system/hearthgauge-api.service", out)

    def test_with_expert_creates_user_directories_and_installs_the_unit_without_enabling_it(self):
        r = provision(self.tmp, "--role", "prod", "--with-expert", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        for want in ("groupadd --system ddoexpert", "useradd --system --no-create-home --shell /usr/sbin/nologin -g ddoexpert ddoexpert",
                     "/srv/hearthgauge-expert/releases", "/etc/systemd/system/hearthgauge-expert.service"):
            self.assertIn(want, out)
        self.assertNotRegex(out, r"(?m)^\+ .*enable[^\n]*hearthgauge-expert")
        self.assertNotRegex(out, r"(?m)^\+ .*start[^\n]*hearthgauge-expert")
        self.assertNotIn("compute.slice", out)
        self.assertLess(out.index("useradd --system --no-create-home --shell /usr/sbin/nologin -g ddoexpert"), out.index("systemctl daemon-reload"))

    def test_expert_user_is_in_no_shared_group(self):
        text = PROVISION.read_text()
        self.assertNotRegex(text, r"usermod -aG \S+ ddoexpert")
        self.assertNotRegex(text, r"useradd[^\n]*-G[^\n]*ddoexpert")

    def test_check_node_has_the_expert_checks_only_when_the_host_has_it(self):
        text = CHECK.read_text()
        for frag in ("expert_loopback", "expert_clean", "expert_release", "id ddoexpert"):
            self.assertIn(frag, text)
        self.assertIn("data/builds", text)
