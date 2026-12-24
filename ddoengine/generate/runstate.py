"""State of one run: JSON helpers, run id, budget, and the ``_Run`` object (entries, counters, checkpoint write and resume, logging).
Depends on ``params`` and ``selection``."""
from __future__ import annotations

import contextlib
import dataclasses
import json
import math
import hashlib
import os
import pickle
import re
import time
from pathlib import Path

from .. import moves, objectives
from . import params
from .params import BUDGET_PROFILES, CHECKPOINT_RETRIES, CHECKPOINT_SECONDS, CREDIT_EVERY, DEFAULT_OPTIONS, DIAG_MOVE_KINDS, GENERATE_VERSION, OUT_DIR, _Halt
from .selection import _vec, fscore


def jsonable(x, _depth=0):
    """JSON-safe copy: tuples and sets become lists (sets sorted), dataclasses and objects with ``to_dict`` become dicts."""
    if _depth > 40:
        return str(x)
    if x is None or isinstance(x, (bool, int, str)):
        return x
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {str(k): jsonable(v, _depth + 1) for k, v in x.items()}
    if isinstance(x, (set, frozenset)):
        return [jsonable(v, _depth + 1) for v in sorted(x, key=str)]
    if isinstance(x, (list, tuple)):
        return [jsonable(v, _depth + 1) for v in x]
    if hasattr(x, "to_dict"):
        return jsonable(x.to_dict(), _depth + 1)
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return jsonable(dataclasses.asdict(x), _depth + 1)
    return str(x)


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(jsonable(obj), fh, indent=1, sort_keys=True)
        fh.write("\n")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text if text.endswith("\n") else text + "\n")


def resolve_budget(intent) -> int:
    """Tier-1 evaluation budget of an intent: a profile name or a positive integer."""
    b = intent.budget
    return int(BUDGET_PROFILES[b]) if isinstance(b, str) else int(b)


def non_default_options(options: dict | None) -> dict:
    """The options of a run that differ from ``DEFAULT_OPTIONS`` (``memo_path`` only changes speed and is ignored)."""
    out = {}
    for k, v in sorted((options or {}).items()):
        if k == "memo_path" or v is None and DEFAULT_OPTIONS.get(k) is None:
            continue
        if DEFAULT_OPTIONS.get(k) != v:
            out[k] = v
    return out


def run_id(intent, options: dict | None = None) -> str:
    """``<engine>-s<rng_seed>-<8 hex>``: deterministic, no timestamp, ``workers`` and ``memo_path`` do not change it.

    The hex digest covers ``intent.key()`` (without workers) AND every option that differs from ``DEFAULT_OPTIONS`` (audit gate,
    audit worlds, sweeps, seed count, ...): two runs that can deliver different results never share a folder or a checkpoint
    (finding F03). With default options the digest is the plain ``intent.key()`` prefix, as before."""
    key = dataclasses.replace(intent, workers=None).key()
    extra = non_default_options(options)
    if extra:
        key = hashlib.sha1((key + "|" + json.dumps(jsonable(extra), sort_keys=True)).encode()).hexdigest()
    return f"{intent.engine}-s{intent.rng_seed}-{key[:8]}"


# --------------------------------------------------------------------------- the run object
class _Run:
    """State and services shared by the phases (evaluation with budget accounting, checkpoints, logging)."""

    def __init__(self, intent, out_dir=None, *, log=None, options=None, resume=False, halt_after=None):
        self.intent = intent
        self.opt = dict(DEFAULT_OPTIONS, **(options or {}))
        self.log_fn = log
        self.rid = run_id(intent, self.opt)
        self.out_root = Path(out_dir) if out_dir else OUT_DIR
        self.dir = self.out_root / self.rid
        self.state_dir = params.STATE_DIR / self.rid
        self.last_checkpoint = 0.0
        self.workers = intent.workers or objectives.default_workers()
        self.budget = resolve_budget(intent)
        self.halt_after = halt_after
        self.checkpoints = 0
        self.t0 = time.perf_counter()
        self.resume = resume
        # state that survives a checkpoint
        self.st = {"version": GENERATE_VERSION, "phase": "seed", "evals": 0, "evaluated": {}, "seed_ids": [], "ls": None, "ns": None,
                   "polish": None, "credits": {}, "children_since_credit": 0, "trace": [], "ops": {}, "weights": None,
                   "draws": None, "mstats": None, "seed_ctx": None, "phase_time": {}, "counters": {}, "seed_info": [], "cold_start": False, "diag": {}}

    # -- diagnostics (round 4): where the candidates of each phase go; written to run.json "diagnostics", never read by a decision
    def dg(self, phase: str, key: str, n: int = 1) -> None:
        d = self.st.setdefault("diag", {}).setdefault(phase, {})
        d[key] = d.get(key, 0) + n

    def dg_moves(self, phase: str, before: dict) -> None:
        """Add to ``diagnostics[phase]`` what the move operators did since ``before`` (a copy of ``ctx.stats``), summed per outcome kind."""
        for k, v in self.ctx.stats.items():
            delta = v - before.get(k, 0)
            kind = k.split(":", 1)[0]
            if delta and kind in DIAG_MOVE_KINDS:
                self.dg(phase, "moves:" + kind, delta)

    # -- logging / checkpoints
    def log(self, msg: str) -> None:
        if self.log_fn:
            self.log_fn(f"[{time.perf_counter() - self.t0:7.1f}s] {msg}")

    def checkpoint(self, force: bool = False) -> None:
        """Write ``state.pkl`` (and the readable ``state.json``) at most every ``CHECKPOINT_SECONDS`` unless ``force`` (phase ends) or a
        halt is requested (tests). The pickle holds every evaluated entry and is rewritten whole: at the standard budget it reaches tens
        of megabytes, so writing it after every round was quadratic I/O in a synced folder (finding F17). The temporary file name carries
        the process id and ``os.replace`` is retried (finding F04: two runs of one intent, or a sync client, hit ``PermissionError``);
        a checkpoint that still cannot be written is skipped with a log line, the run goes on."""
        st = self.st
        self.checkpoints += 1
        now = time.perf_counter()
        due = force or self.halt_after is not None or now - self.last_checkpoint >= CHECKPOINT_SECONDS
        if due:
            st["weights"], st["draws"], st["mstats"] = dict(self.ctx.weights), dict(self.ctx.draws), dict(self.ctx.stats)
            st["seed_ctx"] = {"fill_gain": dict(self.ctx.fill_gain), "feat_mem": {t: dict(m) for t, m in self.ctx._feat_mem.items()},
                              "gear_tolerated": sorted([c, s] for c, s in self.ctx.gear_tolerated)}   # filled by the seed phase, read by every later fill and gear gate
            try:
                self._write_state()
                self.last_checkpoint = now
            except OSError as exc:
                self.log(f"checkpoint skipped ({type(exc).__name__}: {exc})")
        if self.halt_after is not None and self.checkpoints >= self.halt_after:
            raise _Halt()

    def _write_state(self) -> None:
        st = self.st
        self.state_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.state_dir / f"state.pkl.{os.getpid()}.tmp"
        with open(tmp, "wb") as fh:
            pickle.dump(st, fh, protocol=4)
        for attempt in range(CHECKPOINT_RETRIES):
            try:
                os.replace(tmp, self.state_dir / "state.pkl")
                break
            except PermissionError:
                if attempt == CHECKPOINT_RETRIES - 1:
                    with contextlib.suppress(OSError):
                        tmp.unlink()
                    raise
                time.sleep(0.1 * (attempt + 1))
        _write_json(self.state_dir / "state.json", {
            "run_id": self.rid, "phase": st["phase"], "evals": st["evals"], "budget": self.budget, "n_evaluated": len(st["evaluated"]),
            "trace_tail": st["trace"][-10:], "ls": {k: v for k, v in (st["ls"] or {}).items() if k != "chains"},
            "ns": {k: v for k, v in (st["ns"] or {}).items() if k not in ("pop",)}, "generate_version": GENERATE_VERSION})

    def load_state(self) -> bool:
        p = self.state_dir / "state.pkl"
        if not (self.resume and p.is_file()):
            return False
        with open(p, "rb") as fh:
            st = pickle.load(fh)
        if st.get("version") != GENERATE_VERSION:
            return False
        self.st = st
        return True

    def restore_ctx(self) -> None:
        st = self.st
        if st.get("weights"):
            self.ctx.weights.update(st["weights"])
        if st.get("draws"):
            self.ctx.draws.update(st["draws"])
        if st.get("mstats"):
            self.ctx.stats.update(st["mstats"])
        sc = st.get("seed_ctx")                         # a resumed run skips the seed phase, so the state it filled is restored, not rebuilt
        if sc:
            self.ctx.fill_gain.update(sc["fill_gain"])
            for t, m in sc["feat_mem"].items():
                self.ctx._feat_mem.setdefault(t, {}).update(m)
            self.ctx.gear_tolerated |= {(c, s) for c, s in sc["gear_tolerated"]}

    # -- evaluation with budget accounting
    @property
    def evals(self) -> int:
        return self.st["evals"]

    @property
    def evaluated(self) -> dict:
        return self.st["evaluated"]

    def evaluate(self, items: list, phase: str, gen: int = 0) -> list:
        """Tier-1 evaluate ``items`` = [{"cand", "parent", "ops", "root"}]; returns the entries in input order. Each distinct new
        fingerprint costs one unit of budget."""
        new, seen = [], set()
        for it in items:
            fp = it["cand"].fp
            if fp not in self.evaluated and fp not in seen:
                seen.add(fp)
                new.append(it)
        if new:
            results = objectives.evaluate_many([it["cand"].build for it in new], self.intent, "screen", access=self.access,
                                               workers=self.workers, memo=self.memo)
            for it, res in zip(new, results):
                self.evaluated[it["cand"].fp] = {"cand": it["cand"], "res": res, "fs": fscore(res), "phase": phase, "gen": gen,
                                                 "parent": it.get("parent"), "ops": list(it.get("ops") or ()), "root": it.get("root")}
                self.st["evals"] += 1
                self._diagnose_child(phase, self.evaluated[it["cand"].fp])
        return [self.evaluated[it["cand"].fp] for it in items]

    def _diagnose_child(self, phase: str, e: dict) -> None:
        """Counts for one freshly evaluated entry: infeasible (and why), same structure as its parent, equal to or worse than its parent on
        every objective (a child that cannot enter a front the parent is in)."""
        self.dg(phase, "evaluated")
        res = e["res"]
        if not res["feasible"]:
            self.dg(phase, "infeasible")
            why = (res.get("violations") or ["?"])[0]
            self.dg(phase, "infeasible:" + re.split(r"[:(\d]", str(why), 1)[0].strip()[:40])
            return
        par = self.evaluated.get(e.get("parent")) if e.get("parent") else None
        if par is None or not par["res"]["feasible"]:
            return
        if moves.structural_distance(e["cand"], par["cand"]) == 0.0:
            self.dg(phase, "same_structure_as_parent")
        vc, vp = _vec(res, "lo"), _vec(par["res"], "lo")
        if all(abs(a - b) <= 1e-9 * max(1.0, abs(b)) for a, b in zip(vc, vp)):
            self.dg(phase, "same_vector_as_parent")
        elif all(a <= b + 1e-12 for a, b in zip(vc, vp)):
            self.dg(phase, "dominated_by_parent")

    def best_feasible(self):
        best = None
        for e in self.evaluated.values():
            if e["res"]["feasible"] and (best is None or e["fs"] > best["fs"]):
                best = e
        return best

    def trace(self) -> None:
        b = self.best_feasible()
        self.st["trace"].append((self.evals, b["fs"] if b else None))

    def credit(self, ops: list, improved: bool) -> None:
        cr = self.st["credits"]
        for op in ops:
            a, b = cr.get(op, (0, 0))
            cr[op] = (a + 1, b + int(improved))
            o = self.st["ops"].setdefault(op, [0, 0, 0])
            o[0] += 1
            o[1] += int(improved)
        self.st["children_since_credit"] += 1
        if self.st["children_since_credit"] >= CREDIT_EVERY:
            moves.update_weights(self.ctx, self.st["credits"])
            self.st["credits"], self.st["children_since_credit"] = {}, 0

    def phase_clock(self, name: str, t_start: float) -> None:
        self.st["phase_time"][name] = self.st["phase_time"].get(name, 0.0) + (time.perf_counter() - t_start)


def _clear_dir(path: Path) -> None:
    """Remove a folder of outputs (files first, so a sync client holding the folder does not stop the files from going)."""
    if not path.exists():
        return
    for f in sorted(path.rglob("*"), key=lambda x: -len(x.parts)):
        with contextlib.suppress(OSError):
            f.unlink() if f.is_file() else f.rmdir()
    with contextlib.suppress(OSError):
        path.rmdir()
