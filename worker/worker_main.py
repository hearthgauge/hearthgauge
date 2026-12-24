"""Worker entry script, usable as ``python3 -I /srv/hearthgauge/current/worker/worker_main.py ...`` (03-api.md 5.2, 5.8).

Under ``-I`` the script directory is not on ``sys.path``, so the release root (two levels up, symlinks resolved) is inserted here.
Spec name: ``service/worker_main.py``; it sits in ``worker/`` while ``service/`` belongs to another lane.
"""
import os
import sys

sys.dont_write_bytecode = True                 # read-only tree; the artifact ships __pycache__ prebuilt (compileall)
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))   # release root (resolves the `current` symlink)
sys.path.insert(0, ROOT)
from worker import worker                       # noqa: E402

raise SystemExit(worker.main(sys.argv[1:]))
