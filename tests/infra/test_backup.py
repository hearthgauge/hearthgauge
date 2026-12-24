"""INFRA-9: backup unit and timer, retention, pull script, restore and drill. All against temp directories and a fake systemctl."""
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from gateway.backup import make_backup
from gateway.store import Store
from tests.infra.helpers import INFRA, REPO, unit

BK = INFRA / "backup"
MARKER_PRIVATE = "UNSHARED-MARKER-BUILD"
MARKER_SHARED = "SHARED-MARKER-REPORT"


def make_store(path: Path) -> None:
    """A real gateway store: one analysed-but-unshared upload (cache + handle) and one shared result."""
    st = Store(str(path))
    st.cache_put("k-private", "report", "rel-1", {"name": MARKER_PRIVATE})
    st.cache_put("k-shared", "report", "rel-1", {"name": MARKER_SHARED})
    hid = st.handle_mint("k-shared")
    st.share_create(hid, {"name": MARKER_SHARED}, "rel-1", {"engine_version": "e1", "data_version": "d1", "schema_version": "1.3"})
    st.handle_mint("k-private")
    st.incr("report_total")
    st.close()


class StaleTemp(unittest.TestCase):
    def test_make_backup_removes_the_temp_copy_a_killed_run_left(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            make_store(d / "live.db")
            dest = d / "bk"
            dest.mkdir()
            stale = dest / ".store-tmp-424242.db"
            stale.write_bytes(b"SQLite format 3\0 uploads")
            (dest / ".store-tmp-424242.db-wal").write_bytes(b"x")
            make_backup(str(d / "live.db"), str(dest))
            self.assertEqual(sorted(p.name for p in dest.iterdir() if p.name.startswith(".store-tmp-")), [])


class Units(unittest.TestCase):
    def test_timer_runs_nightly_and_catches_up(self):
        t = unit("hearthgauge-backup.timer")
        self.assertEqual(t["Timer"]["OnCalendar"], ["*-*-* 03:15:00 UTC"])
        self.assertEqual(t["Timer"]["Persistent"], ["true"])
        self.assertEqual(t["Timer"]["Unit"], ["hearthgauge-backup.service"])

    def test_service_writes_only_the_backup_directory_and_keeps_three_local_copies(self):
        s = unit("hearthgauge-backup.service")["Service"]
        self.assertEqual(s["ExecStart"], ["/usr/bin/env ${PYTHON_BIN} -I /srv/hearthgauge/current/gateway/backup.py /var/lib/hearthgauge/backup"])
        self.assertTrue(any("-mtime +3 -delete" in x for x in s["ExecStartPost"]))
        self.assertEqual(s["PrivateNetwork"], ["yes"])
        self.assertEqual(s["InaccessiblePaths"], ["/etc/hearthgauge/secrets"])

    def test_operator_units_run_the_pull_and_the_check(self):
        op = INFRA / "operator"
        self.assertIn("backup/pull.sh", (op / "hearthgauge-backup-pull.service").read_text())
        self.assertIn("check_uptime.py", (op / "hearthgauge-uptime.service").read_text())
        for t in ("hearthgauge-backup-pull.timer", "hearthgauge-uptime.timer"):
            self.assertIn("[Timer]", (op / t).read_text())


class Verify(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bk-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        make_store(self.tmp / "store.db")
        self.backup = Path(make_backup(str(self.tmp / "store.db"), str(self.tmp / "bk"), now=1_800_000_000))

    def run_verify(self, path):
        return subprocess.run([sys.executable, "-I", str(BK / "verify_backup.py"), str(path)], capture_output=True, text=True)

    def test_a_real_backup_passes_and_prints_counts(self):
        r = self.run_verify(self.backup)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"results": 1', r.stdout)
        self.assertIn('"cache": 0', r.stdout)
        self.assertIn('"handles": 0', r.stdout)

    def test_the_unshared_upload_is_not_in_the_backup_but_the_share_is(self):
        raw = self.backup.read_bytes()
        self.assertNotIn(MARKER_PRIVATE.encode(), raw)
        self.assertIn(MARKER_SHARED.encode(), raw)

    def test_a_copy_with_cache_rows_is_refused(self):
        bad = self.tmp / "bad.db"
        shutil.copy(self.tmp / "store.db", bad)       # the live store has cache rows
        r = self.run_verify(bad)
        self.assertEqual(r.returncode, 1)
        self.assertIn("never shared", r.stderr)
        self.assertIn("Fix:", r.stderr)

    def test_garbage_and_missing_tables_are_refused(self):
        junk = self.tmp / "junk.db"
        junk.write_bytes(b"not a database" * 100)
        self.assertEqual(self.run_verify(junk).returncode, 1)
        other = self.tmp / "other.db"
        con = sqlite3.connect(other)
        con.execute("CREATE TABLE t(x)")
        con.commit()
        con.close()
        r = self.run_verify(other)
        self.assertEqual(r.returncode, 1)
        self.assertIn("tables missing", r.stderr)


class RestoreScript(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.live = self.tmp / "var" / "store.db"
        self.live.parent.mkdir()
        make_store(self.live)
        self.backup = Path(make_backup(str(self.live), str(self.tmp / "bk"), now=1_800_000_000))
        self.log = self.tmp / "sc.log"
        sc = self.tmp / "systemctl"
        sc.write_text('#!/usr/bin/env bash\necho "$*" >> "$FAKE_LOG"\n')
        sc.chmod(0o755)
        self.env = {**os.environ, "HEARTHGAUGE_DB": str(self.live), "HEARTHGAUGE_SYSTEMCTL": str(sc), "HEARTHGAUGE_ALLOW_NONROOT": "1", "FAKE_LOG": str(self.log)}

    def restore(self, *args, env=None):
        return subprocess.run(["bash", str(BK / "restore.sh"), *map(str, args)], env=env or self.env, capture_output=True, text=True)

    def rows(self, path, table):
        con = sqlite3.connect(path)
        try:
            return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            con.close()

    def test_drill_restores_to_a_scratch_dir_prints_counts_and_touches_nothing(self):
        before = self.live.read_bytes()
        t0 = time.time()
        r = self.restore("--drill", self.backup)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('drill: ok rows={"cache": 0', r.stdout)
        self.assertIn('"results": 1', r.stdout)
        self.assertLess(time.time() - t0, 60)
        self.assertEqual(self.live.read_bytes(), before)
        self.assertFalse(self.log.exists(), "the drill must not touch any service")
        self.assertEqual([p for p in self.tmp.glob("hearthgauge-restore-drill.*")], [])

    def test_drill_refuses_a_bad_file_with_a_fix_line(self):
        r = self.restore("--drill", self.live)       # the live store has cache rows
        self.assertEqual(r.returncode, 1)
        self.assertIn("Fix:", r.stderr)

    def test_restore_swaps_the_database_stops_and_starts_the_api_and_keeps_the_old_one(self):
        r = self.restore(self.backup)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.log.read_text().splitlines(), ["stop hearthgauge-api", "start hearthgauge-api"])
        self.assertEqual((self.rows(self.live, "results"), self.rows(self.live, "cache"), self.rows(self.live, "handles")), (1, 0, 0))
        self.assertEqual(stat.S_IMODE(self.live.stat().st_mode), 0o600)
        old = list(self.live.parent.glob("store.db.before-restore-*"))
        self.assertEqual(len(old), 1)
        self.assertEqual(self.rows(old[0], "cache"), 2)
        self.assertFalse(list(self.live.parent.glob("store.db.restore.*")))

    def test_restore_drops_stale_wal_files(self):
        (self.live.parent / "store.db-wal").write_bytes(b"stale")
        (self.live.parent / "store.db-shm").write_bytes(b"stale")
        self.assertEqual(self.restore(self.backup).returncode, 0)
        self.assertFalse((self.live.parent / "store.db-wal").exists())
        self.assertFalse((self.live.parent / "store.db-shm").exists())

    def test_a_bad_backup_leaves_the_service_and_database_alone(self):
        before = self.live.read_bytes()
        r = self.restore(self.live)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.live.read_bytes(), before)
        self.assertFalse(self.log.exists())

    def test_restore_needs_root_without_the_test_switch(self):
        r = self.restore(self.backup, env={**self.env, "HEARTHGAUGE_ALLOW_NONROOT": ""})
        self.assertEqual(r.returncode, 1)
        self.assertIn("needs root", r.stderr)


class Pull(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pull-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.src, self.dest = self.tmp / "remote", self.tmp / "local"
        self.src.mkdir()
        live = self.tmp / "live.db"
        make_store(live)
        self.make_day = lambda day: make_backup(str(live), str(self.src), now=day)
        self.env = {**os.environ, "HEARTHGAUGE_BACKUP_SRC": str(self.src), "HEARTHGAUGE_BACKUP_DEST": str(self.dest), "HEARTHGAUGE_BACKUP_KEEP": "14"}

    def pull(self, **env):
        return subprocess.run(["bash", str(BK / "pull.sh")], env={**self.env, **env}, capture_output=True, text=True)

    def days(self, n):
        base = 1_800_000_000
        for i in range(n):
            self.make_day(base + i * 86400)

    def test_pull_copies_new_backups_and_keeps_the_newest_14(self):
        self.days(20)
        r = self.pull()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        names = sorted(p.name for p in self.dest.glob("store-*.db"))
        self.assertEqual(len(names), 14)
        self.assertEqual(names, sorted(p.name for p in self.src.glob("store-*.db"))[-14:])
        self.assertEqual(stat.S_IMODE(self.dest.stat().st_mode), 0o700)
        self.assertEqual({stat.S_IMODE(p.stat().st_mode) for p in self.dest.glob("store-*.db")}, {0o600})

    def test_pull_ignores_temp_files_and_other_names(self):
        self.days(1)
        (self.src / ".store-tmp-1.db").write_bytes(b"half written")
        (self.src / "notes.txt").write_text("x")
        self.assertEqual(self.pull().returncode, 0)
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), [p.name for p in sorted(self.src.glob("store-*.db"))])

    def test_a_pulled_file_that_fails_verification_is_deleted_and_the_run_fails(self):
        self.days(1)
        shutil.copy(self.tmp / "live.db", self.src / "store-29991231.db")       # holds cache rows: must never be kept
        r = self.pull()
        self.assertEqual(r.returncode, 1)
        self.assertIn("failed verification", r.stderr)
        self.assertFalse((self.dest / "store-29991231.db").exists())

    def test_pull_with_nothing_on_the_host_fails_with_a_fix_line(self):
        r = self.pull()
        self.assertEqual(r.returncode, 1)
        self.assertIn("Fix:", r.stderr)

    def test_pull_without_a_host_or_key_is_refused(self):
        env = {k: v for k, v in self.env.items() if k != "HEARTHGAUGE_BACKUP_SRC"}
        r = subprocess.run(["bash", str(BK / "pull.sh")], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("HEARTHGAUGE_BACKUP_HOST", r.stderr)
        r = subprocess.run(["bash", str(BK / "pull.sh")], env={**env, "HEARTHGAUGE_BACKUP_HOST": "ddobackup@testhost", "HEARTHGAUGE_BACKUP_KEY": str(self.tmp / "nokey")},
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not readable", r.stderr)


class InstallBackupUser(unittest.TestCase):
    PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEXAMPLEEXAMPLEEXAMPLEEXAMPLEEXAMPLEEXAMPLE0000 backup@operator"

    def run_install(self, pub_text):
        tmp = Path(tempfile.mkdtemp(prefix="ibu-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        f = tmp / "k.pub"
        f.write_text(pub_text)
        return subprocess.run(["bash", str(BK / "install-backup-user.sh"), str(f), "--dry-run"], capture_output=True, text=True)

    def test_forced_command_is_read_only_rsync_with_restrict(self):
        r = self.run_install(self.PUB + "\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('restrict,command="sudo -n /usr/bin/rrsync -ro /var/lib/hearthgauge/backup" ssh-ed25519 ', r.stdout)
        self.assertIn("ddobackup ALL=(root) NOPASSWD: /usr/bin/rrsync -ro /var/lib/hearthgauge/backup", r.stdout)
        self.assertNotIn("ALL=(ALL)", r.stdout)
        self.assertIn("20-ddobackup.conf", r.stdout)
        self.assertIn("AllowUsers ddobackup", r.stdout)

    def test_only_one_ed25519_public_key_is_accepted(self):
        for bad in ("ssh-rsa AAAAB3NzaC1yc2E", "not a key", ""):
            r = self.run_install(bad)
            self.assertEqual(r.returncode, 1, bad)
            self.assertIn("Fix:", r.stderr)

    def test_injected_options_in_the_key_file_are_not_carried_over(self):
        r = self.run_install('command="evil" ' + self.PUB)
        self.assertEqual(r.returncode, 1)


class Static(unittest.TestCase):
    def test_scripts_parse(self):
        for name in ("pull.sh", "restore.sh", "install-backup-user.sh"):
            self.assertEqual(subprocess.run(["bash", "-n", str(BK / name)]).returncode, 0, name)


if __name__ == "__main__":
    unittest.main()
