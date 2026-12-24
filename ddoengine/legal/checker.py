"""``check``, the entry point: builds the ``_Model``, runs every rule of ``check_build`` / ``check_trees`` / ``engine_rules`` and returns the report
dict; ``budgets_at`` and ``budgets`` read its budgets block. Depends on every rule module."""
from __future__ import annotations

import pickle

from .. import cache
from .rules import HEROIC_AP
from .legal_index import _Report, index
from .access import Access
from .model import _Model, skeleton_key
from .check_build import _check_alignment, _check_classes, _check_feats, _check_race, _check_skill_grid, _check_stats, _skill_budget
from .check_trees import _check_trees
from .engine_rules import alignment_half_feats, class_threshold_issues, style_mismatch


# --------------------------------------------------------------------------- check

def _check_style(m: "_Model", rep: _Report) -> None:
    """Warning ``feat.style_mismatch`` for each fighting-style chain the gear never uses (B7). Needs the gear text of the build;
    the gear resolve is memoised by gear text, so it is paid once per distinct gear and only in ``detail="full"``."""
    try:
        rows = style_mismatch(m.b, m.D)
    except Exception as exc:  # noqa: BLE001 - a gear the loader cannot read (any error) must not break the legality check
        rep.add("feat.style_mismatch", "feat", "gear", f"fighting style not judged: {exc}", severity="warning")
        return
    for r in rows:
        rep.add("feat.style_mismatch", "feat", r["chain"],
                f"{', '.join(r['feats'])}: the {r['chain']} line works only in stance {' / '.join(r['needs'])}, "
                f"the weapons put the build in {', '.join(r['active']) or 'none of them'}"
                f" (the combat-style hit-point bonus still counts, at most 4 feats)",
                severity="warning", detail=r, fix="drop_feat")


def budgets_at(build, level: int, access=None, data=None) -> dict:
    """Heroic / racial / universal AP and destiny points available at ``level`` (round 6 W-F; the pools are those of ``leveling_snapshot``)."""
    from .. import leveling_snapshot as _ls
    acc = access if access is not None else Access.audit()
    return _ls.budgets_at(int(level), build, acc, data=data)


CHECK_MEMO_MAX = 2048       # [D] entries of LegalIndex.check_memo before it is cleared (a fast report is a few KB: violations, budgets), engine loop 51, 2026-12-15


def check(build, data=None, access=None, *, detail: str = "full", at_level: int | None = None) -> dict:
    """Verify ``build`` against the rules. Returns ``{"ok", "errors", "warnings", "violations", "budgets", ...}``.

    ``access`` (default :meth:`Access.from_build`, lenient) sets the strictness and the tomes / past-life envelope. ``detail``
    is ``"fast"`` (no schedule / derived blocks) or ``"full"``. Never raises on an illegal build; raises ``ValueError`` on
    malformed arguments (unknown mode or detail). ``at_level`` (default None = the build is judged as at level 36, as before) judges the
    heroic AP budget (4 per level, 20 levels) and the destiny points at that level and drops the ``meta.level`` warning.

    Engine loop 51: a ``detail="fast"`` report is kept on the legal index, keyed on every build field but the gear text (only ``detail="full"`` reads it),
    the access and ``at_level``. The gear fitter and the generator judge hundreds of builds that differ only in their gear; a hit unpickles the stored
    report, so no object is shared with the memo or with another report.
    """
    if detail != "fast":
        return _check(build, data, access, detail=detail, at_level=at_level)
    D = data if data is not None else cache.load()
    acc = access if access is not None else Access.from_build(build)
    key = skeleton_key(build, acc, at_level) if isinstance(acc, Access) else None
    if key is None:
        return _check(build, D, acc, detail=detail, at_level=at_level)
    memo = index(D).check_memo
    blob = memo.get(key)
    if blob is not None:
        return pickle.loads(blob)
    out = _check(build, D, acc, detail=detail, at_level=at_level)
    try:
        blob = pickle.dumps(out, 4)
    except Exception:                                   # noqa: BLE001 - an unpicklable finding: not stored
        return out
    if len(memo) >= CHECK_MEMO_MAX:
        memo.clear()
    memo[key] = blob
    return out


def _check(build, data=None, access=None, *, detail: str = "full", at_level: int | None = None) -> dict:
    """One check of ``build`` (see :func:`check`)."""
    if detail not in ("fast", "full"):
        raise ValueError(f"unknown detail {detail!r}. Fix: use 'fast' or 'full'.")
    D = data if data is not None else cache.load()
    acc = access if access is not None else Access.from_build(build)
    if not isinstance(acc, Access):
        raise ValueError("access must be a legal.Access. Fix: build one with Access.endgame(), Access.audit() or Access.from_build().")
    rep = _Report(acc.mode)
    m = _Model(build, D, acc, rep)
    m.at_level = None if at_level is None else int(at_level)
    if int(build.level or 36) != 36 and at_level is None:
        rep.add("meta.level", "class", "level", f"build level is {build.level}: evaluated at that level, budgets as at level 36",
                severity="warning")
    _check_classes(m, rep)
    _check_race(m, rep)
    _check_alignment(m, rep)
    stats = _check_stats(m, rep)
    fe = _check_feats(m, rep)
    if detail == "full" and (build.gear_text or "").strip():
        _check_style(m, rep)
    tr = _check_trees(m, rep, fe["owned"])
    for row in class_threshold_issues(build):
        rep.add("feat.class_threshold", "feat", row["feat"],
                f"{row['feat']} needs {row['needed']} {row['class']} levels (half of the heroic levels), the split has {row['levels']}",
                severity="warning", detail=row, fix="drop_feat")
    for row in alignment_half_feats(build, D):
        rep.add("feat.alignment_half", "feat", row["feat"],
                f"{row['feat']}: part of its effect needs {'/'.join(row['needs'])}, the alignment is {row['alignment'] or 'undeclared'}",
                severity="warning", detail=row)
    sk = _skill_budget(m, rep)
    sk["grid"] = _check_skill_grid(m, rep)
    inp = m.inp
    heroic_avail = HEROIC_AP if at_level is None else 4 * min(int(at_level), 20)       # [M] same pool as ap.budget in check_trees, 2026-12-16
    budgets = {
        "ap": {"heroic": {"avail": heroic_avail, "spent": tr["ap_used"]},
               "racial": {"avail": inp.racial_total, "spent": tr["spent"].get("racial", 0)},
               "universal": {"avail": inp.universal, "spent": tr["spent"].get("universal", 0)},
               "free": heroic_avail - tr["ap_used"]},
        "dp": {"avail": tr["dp_avail"], "spent": tr["spent"].get("destiny", 0)},
        "reaper": {"avail": acc.reaper_points, "spent": tr["spent"].get("reaper", 0)},
        "point_buy": {"pool": stats["pool"], "spent": stats["spent"]},
        "feat_slots": {"supply": fe["supply"], "used": fe["used"], "empty": fe["empty"], "unfillable": fe["unfillable"]},
        "trees": {**tr["counts"], "tier5_heroic": tr["tier5_heroic"], "tier5_destiny": tr["tier5_destiny"]},
        "skills": sk,
    }
    out = {"ok": not any(v["severity"] == "error" for v in rep.items), "errors": rep.errors(), "warnings": rep.warnings(),
           "violations": rep.items, "budgets": budgets, "mode": acc.mode}
    if detail == "full":
        out["schedule"] = {"feats": fe["schedule"], "unplaced": fe["unplaced"]}
        out["derived"] = {"alignments": m.alignments, "granted": dict(tr["final_feats"]),
                          "assumed": list(inp.assumed)}
    return out


def budgets(build, access=None, data=None) -> dict:
    """The budgets block of :func:`check` (AP, DP, point buy, feat slots, trees, skills)."""
    return check(build, data, access, detail="fast")["budgets"]
