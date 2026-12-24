"""Evaluation driver of the build agent (M5): runs ddoagent/eval/requests.json through ``python -m ddoagent``.

    PYTHONPATH=. python3 -m ddoagent.eval.run_eval --out data/agent/m5-eval --pass 1 [--only R01,R05] [--jobs 3]
    PYTHONPATH=. python3 -m ddoagent.eval.run_eval --out data/agent/m5-eval --pass 1 --dry-run

Layout: ``<out>/pass<N>/<ID>/eval.json`` (exit code, wall time, command) and ``<out>/pass<N>/<ID>/a/<answer_id>/`` (the
answer folder written by the runner). A request is complete when its ``eval.json`` exists: a re-run skips it
(``--force`` redoes it). Every request is one real ``claude -p`` run on the local subscription (never an API key; the
runner refuses to start otherwise), so size ``--jobs`` for the subscription limits, not for the CPU. Requests with a
``warm_run_id`` run with ``--budget 0`` (generator output served from the round-4 cache); the others get
``--cold-budget`` (default 0: a cold generator run is 5 to 12 minutes and is opt-in, e.g. ``--cold-budget 1``).
A rate-limit message (runner exit 7) stops the pool: the remaining requests are left undone, not retried.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUESTS = Path(__file__).with_name("requests.json")


def load_requests(only: set | None = None) -> list:
    reqs = json.loads(REQUESTS.read_text(encoding="utf-8"))["requests"]
    return [r for r in reqs if not only or r["id"] in only]


def is_complete(folder: Path) -> bool:
    try:
        return "exit_code" in json.loads((folder / "eval.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False


def command_for(req: dict, answers: Path, *, cold_budget: int, max_turns: int, wall: int) -> list:
    budget = 0 if req.get("warm_run_id") else cold_budget
    return [sys.executable, "-m", "ddoagent", "-", "--access", req["access_flag"], "--budget", str(budget), "--out", str(answers),
            "--max-turns", str(max_turns), "--wall", str(wall), "--quiet"]


def run_one(req: dict, folder: Path, *, cold_budget: int, max_turns: int, wall: int, env: dict) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    cmd = command_for(req, folder / "a", cold_budget=cold_budget, max_turns=max_turns, wall=wall)
    t0 = time.monotonic()
    p = subprocess.run(cmd, input=req["text"], capture_output=True, text=True, encoding="utf-8", env=env, cwd=ROOT,
                       timeout=wall + 600)
    rec = {"id": req["id"], "exit_code": p.returncode, "wall_s": round(time.monotonic() - t0, 2), "cmd": cmd[3:],
           "stderr_tail": p.stderr[-600:], "stdout_chars": len(p.stdout)}
    (folder / "eval.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False), encoding="utf-8")
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default="data/agent/m5-eval")
    ap.add_argument("--pass", dest="pass_no", type=int, default=1)
    ap.add_argument("--only", default="", help="comma-separated request ids")
    ap.add_argument("--jobs", type=int, default=3, help="parallel requests (subscription limits, not CPU, are the constraint)")
    ap.add_argument("--cold-budget", type=int, default=0, help="--budget of the requests with no warm_run_id (0..2)")
    ap.add_argument("--max-turns", type=int, default=16)
    ap.add_argument("--wall", type=int, default=2400)
    ap.add_argument("--force", action="store_true", help="redo complete requests")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and the resume state, run nothing")
    a = ap.parse_args(argv)
    only = {x.strip() for x in a.only.split(",") if x.strip()} or None
    pass_dir = (ROOT / a.out / f"pass{a.pass_no}") if not os.path.isabs(a.out) else Path(a.out) / f"pass{a.pass_no}"
    reqs = load_requests(only)
    todo = [r for r in reqs if a.force or not is_complete(pass_dir / r["id"])]
    print(f"{len(reqs)} requests, {len(reqs) - len(todo)} complete, {len(todo)} to run -> {pass_dir}", flush=True)
    if a.dry_run:
        for r in todo:
            print(" ", r["id"], "budget", 0 if r.get("warm_run_id") else a.cold_budget, "|", r["text"][:70])
        return 0
    env = dict(os.environ)
    stop = threading.Event()
    results = {}

    def work(req):
        if stop.is_set():
            return
        try:
            rec = run_one(req, pass_dir / req["id"], cold_budget=a.cold_budget, max_turns=a.max_turns, wall=a.wall, env=env)
        except Exception as exc:   # noqa: BLE001 - one broken request must not stop the pass
            rec = {"id": req["id"], "exit_code": 1, "error": f"{type(exc).__name__}: {exc}"}
            (pass_dir / req["id"]).mkdir(parents=True, exist_ok=True)
            (pass_dir / req["id"] / "eval.json").write_text(json.dumps(rec), encoding="utf-8")
        results[req["id"]] = rec
        print(f"{req['id']}: exit {rec['exit_code']} in {rec.get('wall_s', '?')} s", flush=True)
        if rec["exit_code"] == 7:
            stop.set()      # rate limit or CLI failure: stop spending the subscription, do not retry
            (pass_dir / req["id"] / "eval.json").unlink(missing_ok=True)   # not complete: a re-run redoes it

    with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
        list(ex.map(work, todo))
    if stop.is_set():
        print("stopped: a request ended with exit 7 (claude failed or rate limit); re-run to resume", file=sys.stderr)
        return 7
    return 0


if __name__ == "__main__":
    sys.exit(main())
