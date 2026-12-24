"""Backup (03-api.md 5.6): an analysed-but-not-shared build never reaches a backup file, a shared one does. Marker test, fake worker."""
import os
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

from gateway.backup import make_backup
from tests.api.helpers import REPO, FakeWorker, Gateway, fixture_bytes, tmpdir
from tests.api.test_shares import JSON, OCT, fake_report

PRIVATE, SHARED = "PrivateMarkerQ7", "SharedMarkerZ3"


class BackupPrivacy(unittest.TestCase):
    def setUp(self):
        self.gw = Gateway()
        self.addCleanup(self.gw.close)
        self.gw.worker = FakeWorker(self.gw.app.spool, report_factory=fake_report)
        self.gw.worker.start()
        import json
        ids = {}
        for name in (PRIVATE, SHARED):
            s, _h, b = self.gw.json("POST", "/v1/report", fixture_bytes() + f"<!--NAME:{name}-->".encode(), OCT)
            self.assertEqual(s, 200)
            ids[name] = b["id"]
        s, _h, sh = self.gw.json("POST", "/v1/share", json.dumps({"id": ids[SHARED]}).encode(), JSON)
        self.assertEqual(s, 200)
        self.share_id = sh["share_id"]
        self.gw.app.store.incr("report_total")
        self.gw.app.store.purge("rel-test")      # also truncates the WAL, so the live file is the thing we compare against

    def test_live_store_holds_both_markers(self):
        raw = b"".join(Path(p).read_bytes() for p in (self.gw.app.cfg.db, self.gw.app.cfg.db + "-wal") if os.path.exists(p))
        self.assertIn(PRIVATE.encode(), raw)

    def test_backup_has_the_share_and_not_the_private_upload(self):
        dest = tmpdir("apitest-backup-")
        path = make_backup(self.gw.app.cfg.db, str(dest), now=1_800_000_000)
        self.assertEqual(os.path.basename(path), "store-20270115.db")
        data = Path(path).read_bytes()
        self.assertIn(SHARED.encode(), data)
        self.assertNotIn(PRIVATE.encode(), data)
        db = sqlite3.connect(path)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM cache").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM handles").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM results").fetchone()[0], 1)
        self.assertGreaterEqual(db.execute("SELECT COUNT(*) FROM counters").fetchone()[0], 1)
        self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        db.close()
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
        self.assertEqual([f for f in os.listdir(dest) if f.startswith(".")], [])       # no temp file left

    def test_cache_is_deleted_in_the_copy_even_with_deleted_pages_in_the_source(self):
        """The marker must not survive in free pages of the copy (VACUUM)."""
        self.gw.app.store.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        path = make_backup(self.gw.app.cfg.db, str(tmpdir("apitest-backup-")))
        self.assertNotIn(PRIVATE.encode(), Path(path).read_bytes())

    def test_entry_script_under_python_dash_i(self):
        dest = tmpdir("apitest-backup-")
        env = dict(os.environ, HEARTHGAUGE_DB=self.gw.app.cfg.db)
        out = subprocess.run([sys.executable, "-I", str(REPO / "gateway" / "backup.py"), str(dest)], env=env, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(os.path.exists(out.stdout.strip()))
        self.assertNotIn(PRIVATE.encode(), Path(out.stdout.strip()).read_bytes())

    def test_usage_and_missing_db_errors_have_a_fix_line(self):
        for args, env in (([], {}), (["a", "b"], {}), ([str(tmpdir())], {"HEARTHGAUGE_DB": "/nonexistent/x.db"})):
            out = subprocess.run([sys.executable, "-I", str(REPO / "gateway" / "backup.py"), *args], env=dict(os.environ, **env), capture_output=True, text=True)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("Fix:", out.stderr)

    def test_a_second_run_the_same_day_replaces_the_file_atomically(self):
        dest = str(tmpdir("apitest-backup-"))
        a = make_backup(self.gw.app.cfg.db, dest, now=1_800_000_000)
        b = make_backup(self.gw.app.cfg.db, dest, now=1_800_000_100)
        self.assertEqual(a, b)
        self.assertEqual(os.listdir(dest), ["store-20270115.db"])


if __name__ == "__main__":
    unittest.main()
