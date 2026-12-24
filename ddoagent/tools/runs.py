"""Run folders and proposal readers: cache-root lookup (``find_run``), the per-session run check, the engine metric table (through the gate when it
exists), proposal summaries and the envelope size fitting.

Depends on ``constants``, ``core`` and ``intent``. ``_gate_module`` and ``_versions_key`` are rebound by the tests on the package, so they are called
through ``core.pkg()``.
"""
from __future__ import annotations

import re
from pathlib import Path

from .constants import ID_PROPOSAL, ID_RUN, MAX_TOOL_RESULT_CHARS, _METRIC_DECIMALS
from .core import ToolContext, _compact, _fix, _inside, _read_json, pkg, untrusted, _plain
from .intent import _generate


# --------------------------------------------------------------------------------------------------------------------------
# 3.4 Cache roots and run lookup
# --------------------------------------------------------------------------------------------------------------------------

def run_root_of(path: Path) -> Path:
    """The cache root that contains ``path`` (both resolved, so a symlink that leaves the roots is refused). Raises ``ToolError``."""
    for root in pkg().CACHE_ROOTS:
        if _inside(Path(path), root):
            return Path(root).resolve()
    raise _fix("run_outside_cache", "that folder is not under a generator cache root.", "use a run id returned by run_generator.")


def proposal_ids(folder: Path) -> list:
    """Sorted proposal ids (``NN-<tag>``) of a run folder: the ``proposals/NN-<tag>.json`` files."""
    d = Path(folder) / "proposals"
    if not d.is_dir():
        return []
    ids = []
    for p in d.iterdir():
        if p.suffix == ".json" and ID_PROPOSAL.fullmatch(p.stem):
            ids.append(p.stem)
    return sorted(ids)


def _intent_cmp(d: dict | None) -> dict:
    return {k: v for k, v in (d or {}).items() if k != "workers"}


def _reusable(folder: Path, intent=None) -> bool:
    rj = _read_json(folder / "run.json")
    if not isinstance(rj, dict):
        return False
    if rj.get("versions_key") != pkg()._versions_key():
        return False
    if intent is not None:
        if _intent_cmp(rj.get("intent")) != _intent_cmp(_generate().jsonable(intent)):
            return False
    return bool(proposal_ids(folder)) or bool(rj.get("short"))


def find_run(run_id: str, intent=None) -> Path | None:
    """First reusable run folder of ``run_id`` in ``CACHE_ROOTS`` order (never a caller-supplied path), or None.

    Reusable: ``run.json`` parses, ``versions_key`` equals the current one, the folder really lives under the root (no symlink escape), it has at
    least one proposal JSON or is a ``short`` run, and (when ``intent`` is given) ``run.json["intent"]`` equals it except for ``workers``."""
    if not isinstance(run_id, str) or not ID_RUN.fullmatch(run_id):
        return None
    for root in pkg().CACHE_ROOTS:
        folder = Path(root) / run_id
        if folder.is_dir() and _inside(folder, root) and _reusable(folder, intent):
            return folder
    return None


def _dig(d, *keys):
    for k in keys:
        if isinstance(k, int):
            if not isinstance(d, (list, tuple)) or k >= len(d):
                return None
            d = d[k]
        else:
            if not isinstance(d, dict) or k not in d:
                return None
            d = d[k]
    return d


def _num(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf") else None


def _fallback_engine_values(run_dir: Path, proposal_id: str) -> dict:
    """Metric table of 5.3 read from the proposal JSON (used only while ``ddoagent.gate`` is not importable)."""
    p = _read_json(Path(run_dir) / "proposals" / f"{proposal_id}.json") or {}
    vals = {
        "dps_ratio_lo": _dig(p, "vector_tier2_lo", 0), "dps_ratio": _dig(p, "vector_tier2", 0), "dps_sheet": _dig(p, "vector_tier1", 0),
        "ehp_ratio": _dig(p, "vector_tier2", 1), "ehp_value": _dig(p, "eval_tier2", "ehp", "value"), "skull": _dig(p, "eval_tier2", "ehp", "skull"),
        "gear_kit_ratio": _dig(p, "vector_tier2", 2), "gear_independence": _dig(p, "eval_tier2", "gear", "independence"),
        "rwp": _dig(p, "audit", "rwp"), "d_share": _dig(p, "gain_over_seed", "d_share_of_gain")}
    if vals["d_share"] is not None:
        vals["d_share"] = vals["d_share"] * 100
    return {k: _num(v) for k, v in vals.items()}


def _gate_module(ctx: ToolContext | None = None):
    if ctx is not None and ctx.gate is not None:
        return ctx.gate
    try:
        from .. import gate
        return gate
    except ImportError:
        return None


def engine_values(run_dir: Path, proposal_id: str, ctx: ToolContext | None = None) -> dict:
    """The metric table of one proposal: ``gate.engine_values`` when the gate exists (one implementation for both sides), else a local copy."""
    g = pkg()._gate_module(ctx)
    if g is not None and hasattr(g, "engine_values"):
        raw = g.engine_values(Path(run_dir), proposal_id)
        return {k: _num(v) for k, v in dict(raw).items()}
    return _fallback_engine_values(run_dir, proposal_id)


def format_value(metric: str, value) -> str | None:
    """The string the renderer prints for a metric: the gate's own formatter when it exists (one implementation for both sides), else the
    ``decimals`` of the table (5.3), rounded half-even like the gate."""
    if value is None:
        return None
    g = pkg()._gate_module()
    fn = getattr(g, "_display", None) if g is not None else None
    if callable(fn) and metric in getattr(g, "METRICS", {}):
        return str(fn(metric, value))
    from decimal import ROUND_HALF_EVEN, Decimal
    dec = _METRIC_DECIMALS.get(metric, 2)
    return str(Decimal(repr(float(value))).quantize(Decimal(1).scaleb(-dec), ROUND_HALF_EVEN))


# --------------------------------------------------------------------------------------------------------------------------
# Proposal readers
# --------------------------------------------------------------------------------------------------------------------------

def _build_text(folder: Path, pid: str) -> str:
    try:
        return (Path(folder) / "proposals" / f"{pid}.build.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _header_fields(text: str) -> dict:
    out = {"name": None, "race": None, "classes": None, "seed_id": None, "seed_name": None}
    for line in text.splitlines():
        if line.startswith("Name:") and out["name"] is None:
            out["name"] = line[5:].strip()
        elif line.startswith("Race:") and out["race"] is None:
            out["race"] = line[5:].strip()
        elif line.startswith("Classes:") and out["classes"] is None:
            out["classes"] = line[8:].strip()
        else:
            m = re.match(r"^- Seed: ([0-9a-f]{8}) \((.*)\)\s*$", line)
            if m and out["seed_id"] is None:
                out["seed_id"], out["seed_name"] = m.group(1), m.group(2)
    return out


def _load_proposal(folder: Path, pid: str) -> dict:
    p = _read_json(Path(folder) / "proposals" / f"{pid}.json")
    if not isinstance(p, dict):
        raise _fix("unknown_proposal", f"proposal {pid} could not be read.", "call run_generator first and use a proposal id it returned.")
    return p


def _values_block(ctx: ToolContext, folder: Path, pid: str) -> tuple:
    vals = engine_values(folder, pid, ctx)
    rounded = {k: (None if v is None else int(v) if _METRIC_DECIMALS.get(k) == 0 and float(v).is_integer() else round(v, 4)) for k, v in vals.items()}
    display = {k: format_value(k, v) for k, v in vals.items() if v is not None}
    return rounded, display


def _summary(ctx: ToolContext, run_id: str, folder: Path, pid: str, pj: dict | None = None) -> dict:
    pj = pj or _load_proposal(folder, pid)
    hf = _header_fields(_build_text(folder, pid))
    src = f"build:{run_id}/{pid}"
    values, _ = _values_block(ctx, folder, pid)
    keep = {k: values.get(k) for k in ("dps_ratio_lo", "dps_ratio", "ehp_ratio", "gear_kit_ratio", "rwp")}
    seed_id = pj.get("seed_id") or hf["seed_id"]
    s = {"proposal_id": pid, "role": pj.get("role"), "role_note": pj.get("role_note"),
         "name": untrusted(hf["name"] or "", src, 200), "race": _plain(hf["race"]), "classes": _plain(hf["classes"], 120),
         "seed_id": seed_id, "seed_name": untrusted(hf["seed_name"] or "", f"kb:{seed_id}", 200) if seed_id and re.fullmatch(r"[0-9a-f]{8}", str(seed_id)) else None,
         "values": keep, "verdict": _dig(pj, "verdict", "verdict"), "flags": list(pj.get("flags") or []), "review": bool(pj.get("review"))}
    if pj.get("is_seed_copy"):
        s["is_seed_copy"] = True
    if (folder / "proposals" / f"{pid}.leveling.json").is_file():
        s["has_leveling_plan"] = True
    return s


def _fit(env: dict, droppers: list, limit: int = MAX_TOOL_RESULT_CHARS) -> dict:
    """Keep the serialised envelope within ``MAX_TOOL_RESULT_CHARS``: apply the droppers (lowest priority first) until it fits."""
    def size():
        return len(_compact(env))
    dropped = []
    for name, fn in droppers:
        if size() <= limit:
            break
        if fn(env["data"]):
            dropped.append(name)
    if dropped:
        env["truncated"] = True
        env["notes"].append("result shortened to fit the size cap; dropped: " + ", ".join(dropped) + ".")
    return env


def _shorten_why(data) -> bool:
    if len(data.get("why_short") or []) > 2:
        data["why_short"] = data["why_short"][:2]
        return True
    return False


def _drop_key(key):
    """Dropper of ``key``; a dotted ``"report.spikes"`` drops the nested key."""
    *parents, leaf = key.split(".")

    def fn(data):
        for p in parents:
            data = data.get(p) if isinstance(data, dict) else None
        return isinstance(data, dict) and data.pop(leaf, None) is not None
    return fn


def _in_session(ctx: ToolContext, run_id: str, proposal_id: str | None = None) -> Path:
    rec = ctx.session_runs.get(run_id)
    if not rec:
        raise _fix("unknown_proposal", f"run {run_id!r} was not produced in this session.", "call run_generator first and use the run_id and proposal ids it returned.")
    folder = Path(rec["root"]) / run_id
    if not _inside(folder, Path(rec["root"])) or not any(_inside(folder, r) for r in pkg().CACHE_ROOTS):
        raise _fix("unknown_proposal", f"run {run_id!r} is not under a cache root.", "use a run id returned by run_generator.")
    if proposal_id is not None and proposal_id not in proposal_ids(folder):
        raise _fix("unknown_proposal", f"proposal {proposal_id!r} is not in run {run_id!r}.", "use a proposal id listed by run_generator for that run.")
    return folder


def _real_gate():
    try:
        from .. import gate
        return gate
    except ImportError:
        return None
