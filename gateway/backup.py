"""The ONE backup implementation (03-api.md 5.6): a copy of the store that holds shares, short links, tombstones and counters only.

    python3 -I /srv/hearthgauge/current/gateway/backup.py /var/lib/hearthgauge/backup   # writes store-YYYYMMDD.db in that directory

``sqlite3.Connection.backup()`` into a temp file, then in the COPY: ``DELETE FROM cache; DELETE FROM handles; VACUUM`` so an upload that was
never shared (7-day cache, 24 h handles) cannot reach a backup, ``PRAGMA integrity_check``, then an atomic rename. Reads ``HEARTHGAUGE_DB``.

When ``HEARTHGAUGE_ANSWERS_DB`` (default ``/var/lib/hearthgauge/answers.db``) exists, ``answers-YYYYMMDD.db`` is written beside it the same way, and in the COPY the
visitor tags and the delete code hashes are removed, so a backup holds no link between an answer and a connection.
"""
import glob
import os
import sys

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)


def make_backup(src_path: str, dest_dir: str, now=None) -> str:
    import sqlite3
    import time

    now = time.time() if now is None else now
    os.makedirs(dest_dir, exist_ok=True)
    final = os.path.join(dest_dir, "store-" + time.strftime("%Y%m%d", time.gmtime(now)) + ".db")
    tmp = os.path.join(dest_dir, f".store-tmp-{os.getpid()}.db")
    for stale in glob.glob(os.path.join(glob.escape(dest_dir), ".store-tmp-*")):   # a killed run (OOM, TimeoutStartSec) leaves its copy, uploads included
        try:
            os.unlink(stale)
        except FileNotFoundError:
            pass
    src = sqlite3.connect(src_path, timeout=30)
    dst = sqlite3.connect(tmp, isolation_level=None)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        dst.execute("PRAGMA secure_delete=ON")
        dst.execute("PRAGMA foreign_keys=OFF")
        dst.execute("DELETE FROM cache")
        dst.execute("DELETE FROM handles")
        dst.execute("VACUUM")
        check = dst.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise RuntimeError("integrity_check failed on the backup copy")
    except BaseException:
        dst.close()
        src.close()
        for p in (tmp, tmp + "-journal"):
            if os.path.exists(p):
                os.unlink(p)
        raise
    dst.close()
    src.close()
    os.chmod(tmp, 0o600)
    os.replace(tmp, final)
    return final


def make_answers_backup(src_path: str, dest_dir: str, now=None) -> str:
    """A copy of ``answers.db`` as ``answers-YYYYMMDD.db``: tags and delete code hashes blanked, vacuumed, integrity checked, atomic rename."""
    import sqlite3
    import time

    now = time.time() if now is None else now
    os.makedirs(dest_dir, exist_ok=True)
    final = os.path.join(dest_dir, "answers-" + time.strftime("%Y%m%d", time.gmtime(now)) + ".db")
    tmp = os.path.join(dest_dir, f".answers-tmp-{os.getpid()}.db")
    for stale in glob.glob(os.path.join(glob.escape(dest_dir), ".answers-tmp-*")):
        try:
            os.unlink(stale)
        except FileNotFoundError:
            pass
    src = sqlite3.connect(src_path, timeout=30)
    dst = sqlite3.connect(tmp, isolation_level=None)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        dst.execute("PRAGMA secure_delete=ON")
        dst.execute("UPDATE answers SET tag=NULL, delete_hash=''")
        dst.execute("VACUUM")
        check = dst.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise RuntimeError("integrity_check failed on the backup copy")
    except BaseException:
        dst.close()
        src.close()
        for p in (tmp, tmp + "-journal"):
            if os.path.exists(p):
                os.unlink(p)
        raise
    dst.close()
    src.close()
    os.chmod(tmp, 0o600)
    os.replace(tmp, final)
    return final


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        sys.stderr.write("error usage: backup.py <destination directory>\nFix: pass the directory, for example /var/lib/hearthgauge/backup.\n")
        return 2
    db = os.environ.get("HEARTHGAUGE_DB", "/var/lib/hearthgauge/store.db")
    if not os.path.exists(db):
        sys.stderr.write("error the store file does not exist\nFix: check HEARTHGAUGE_DB.\n")
        return 78
    answers_db = os.environ.get("HEARTHGAUGE_ANSWERS_DB", "/var/lib/hearthgauge/answers.db")
    try:
        print(make_backup(db, argv[0]))
        if os.path.exists(answers_db):
            print(make_answers_backup(answers_db, argv[0]))
    except Exception as exc:  # noqa: BLE001 - CLI boundary: any failure becomes an exit code, never a traceback
        sys.stderr.write(f"error backup failed ({exc.__class__.__name__})\nFix: check the disk space and the destination permissions.\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
