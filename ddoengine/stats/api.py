"""Entry points on a build: ``truncate_build`` (the build as it stands at a character level) and ``compute`` (the stat sheet).
Depends on ``engine`` (the calculation), ``helpers`` and ``consts``."""
from __future__ import annotations

import dataclasses
from collections import Counter

from .consts import _param
from .engine import _Engine


def _cut_class_levels(build, cbl: list, heroic: int, notes: list) -> dict:
    """``class_levels`` of the build cut to its first ``heroic`` levels: counted from the class order ``cbl``, or, when the build has no class
    order, cut in dict order (and ``class_order_missing`` is appended to ``notes``)."""
    if cbl:
        return dict(Counter(cbl))
    class_levels, left = {}, heroic             # no class order: cut the totals in dict order
    for cls, n in (build.class_levels or {}).items():
        take = min(int(n), left)
        if take:
            class_levels[cls] = take
        left -= take
    notes.append("class_order_missing")
    return class_levels


def _truncate_class_enhancements(enh: list, trees: dict, budget: int) -> list:
    """Enhancement entries kept in their listed order: non-class trees untouched, class-tree entries cut to the ``budget`` of AP."""
    def kind(entry):
        return (trees.get(entry.get("tree")) or {}).get("kind")

    spent, kept = 0, []
    for e in enh:
        if kind(e) != "class":
            kept.append(e)
            continue
        ap, ranks = int(e.get("ap") or e.get("ranks") or 1), max(1, int(e.get("ranks") or 1))
        per = max(1.0, ap / ranks)
        room = budget - spent
        take = min(ranks, int(room // per)) if room > 0 else 0
        if take <= 0:
            continue
        e2 = dict(e, ranks=take, ap=int(round(per * take))) if take < ranks else e
        spent += int(e2.get("ap") or 0)
        kept.append(e2)
    return kept


def _destiny_level_gate(trees: dict, tree: str, item: str) -> int:
    """Character level an element of a destiny tree requires (its ``Level`` requirement in the tree XML), 0 if none [E]."""
    for it in (trees.get(tree) or {}).get("items") or ():
        if it.get("name") == item:
            return max((int(r.get("value") or 0) for r in ((it.get("requirements") or {}).get("all") or ()) if r.get("type") == "Level"), default=0)
    return 0


def _truncate_destinies(dest: list, level: int, trees: dict | None = None) -> list:
    """Destiny entries kept as a prefix of the listed (purchase) order while their cumulative AP fit in ``4 x (level - 20)`` (all of them
    at level 36). The cut stops at the first entry that does not fit, and an entry whose tree element requires a character level above
    ``level`` is not kept but still counts in the cumulative AP, so the budget spent before any entry does not depend on the level: the
    cut is monotone in the level (a tree never vanishes when the level rises) [D, 2026-12-16]."""
    left, kept = 4 * (level - 20), []
    for e in dest:
        ap = int(e.get("ap") or e.get("ranks") or 1)
        if ap > left and level < 36:
            break
        left -= ap
        if trees and _destiny_level_gate(trees, e.get("tree"), e.get("item")) > level:
            continue
        kept.append(e)
    return kept


def truncate_build(build, level: int, data=None, *, params: dict | None = None):
    """The build as it stands at character level ``level`` (design S2): returns ``(build_at_level, notes)``.

    One place for every level cut: the class order is cut to the first ``min(level, 20)`` heroic levels (``class_levels`` rebuilt from
    it), feats and ability raises with a ``level`` above ``level`` are dropped, the skill grid keeps its first ``min(level, 20)`` entries
    (``SKILL_LEVEL_CAP``), tomes are capped by ``tome_cap(level)`` and the Epic / Legendary levels by ``level`` inside the engine,
    destinies need level 20 and the fate / destiny points they cost are bounded by ``4 x (level - 20)``, Reaper trees need
    ``PARAMS["reaper_min_level"]``. Enhancement entries carry no level: they are kept in their listed order while the heroic class-tree
    AP stay within ``4 x min(level, 20)`` [D, ``PARAMS["truncate_enhancements"]``]; racial and universal trees are not level-gated here.
    ``build.level >= level`` returns the build unchanged (a leveling snapshot already is the build at its level), so the two paths agree
    exactly. ``notes`` lists what was cut, for ``values["assumed"]``.
    """
    level = int(level)
    if not 1 <= level <= 36:
        raise ValueError(f"level {level} outside 1..36. Fix: pass a level between 1 and 36.")
    notes: list = []
    if level >= int(getattr(build, "level", 36) or 36):
        return (build if level == build.level else dataclasses.replace(build, level=level)), notes
    heroic = min(level, 20)
    cbl = list(build.classes_by_level or [])[:heroic]
    class_levels = _cut_class_levels(build, cbl, heroic, notes)
    feats = [f for f in (build.feats or []) if (f.get("level") or 0) <= level]
    ups = {k: v for k, v in (build.ability_level_ups or {}).items() if int(k) <= level}
    raw = dict(build.raw or {})
    grid = raw.get("skills_grid")
    if isinstance(grid, dict):
        raw["skills_grid"] = {k: list(v or ())[:heroic] for k, v in grid.items()}
    trees = getattr(data, "trees", None) or {}
    enh, dest, reaper = list(build.enhancements or []), list(build.destinies or []), list(build.reaper or [])
    if _param("truncate_enhancements", params):
        kept = _truncate_class_enhancements(enh, trees, 4 * heroic)
        if len(kept) != len(enh) or any(a is not b for a, b in zip(kept, enh)):
            notes.append("enhancements_truncated_by_budget_D")
        enh = kept
    if level < 20:
        dest = []
    else:
        kept = _truncate_destinies(dest, level, trees)
        if len(kept) != len(dest):
            notes.append("destinies_truncated_by_budget_D")
        dest = kept
    if level < int(_param("reaper_min_level", params)):
        if reaper:
            notes.append("reaper_dropped_below_min_level")
        reaper = []
    notes.append(f"truncated_to_level_{level}")
    return dataclasses.replace(build, level=level, classes_by_level=cbl, class_levels=class_levels, feats=feats,
                               ability_level_ups=ups, enhancements=enh, destinies=dest, reaper=reaper, raw=raw), notes


def compute(build, scenario: dict | None = None, gear=None, *, level: int | None = None, params: dict | None = None) -> dict:
    """Feuille de stats d'un `Build` dans un `scenario` (défaut P0) ; `gear` = `GearResult` déjà résolu (facultatif).

    ``level`` (round 7, S2): evaluate the build at that character level (see :func:`truncate_build`); ``None`` = the build's own level,
    the old behaviour. ``params`` overrides entries of :data:`PARAMS` for this call (sweeps, tests)."""
    from .. import cache, scenario as scenario_mod
    sc = scenario if scenario is not None else scenario_mod.get("P0")
    data = cache.load()
    notes: list = []
    if level is not None:
        build, notes = truncate_build(build, level, data, params=params)
    engine = _Engine(build, data, sc, gear, params)
    for n in notes:
        engine.flag(n)
    engine.run()
    return engine.sheet()
