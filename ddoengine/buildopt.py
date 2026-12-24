"""Build optimiser: feats, enhancements and epic destinies of an EXISTING build, for the role objective of the gear optimiser.

Owner request 2026-11-26: "the optimiser must be able to optimise the enhancements, feats and destinies of existing builds", with the
DCs counted when they are the build's goal. The race, the class split, the ability scores, the past lives, the tomes and the gear stay
as they are (``--stats`` also lets the level-up and point-buy points move); only these genes move, through the generator's legal move
operators (``moves/``: every child passes ``legal.check`` and ``legal.check_gear``):

    feat_swap feat_fill feat_chain feat_reorder        feats
    ap_shift item_swap selection_swap tree_swap         enhancements (class, racial and universal trees)
    destiny_swap destiny_shift                          epic destinies

Objective: the same penalised score as ``gearopt`` for the same role and content (``gearopt.Problem``: J = dps^a * ehp^b * heal^c *
threat^d * dc^e from the engine, minus FLOOR_PENALTY x the relative floor shortfall), on the build with its own gear, so that one
objective drives both searches (``optimise_build(..., gear=True)`` alternates build and gear).

Search: steepest-ascent hill climbing in rounds. Each round draws ``batch`` legal children of the current best (1 to 3 operators each),
evaluates them with the engine in forked workers, and moves to the best child when it raises the score; a round with no better child
counts towards ``patience``. Every accepted step is kept with the operators, the change (feats, enhancements, destinies) and the engine
figures before and after, so each change of the final build is justified by a reproducible engine number. Not an exhaustive search:
the result is the best build found within the budget, and the report says so.

    optimise_build(build, *, role=None, content="solo_r4_r7", scenario=None, dc_school=None, objective=None, budget=400, batch=16,
                   patience=4, workers=None, rng=1, stats=False, gear=False, progress=None) -> dict
    render_md(result) -> str
    python -m ddoengine.buildopt <build ref> [--role R] [--content C] [--budget N] [--stats] [--gear] [--md out.md] [--json]

Opt-in owner rules (with none given the search is unchanged): ``--rules FILE|JSON``, ``--ban-feat``, ``--ban-enh``,
``--keep-feat``, ``--keep-enh``, ``--keep-shroud STANCE``, ``--keep-stances``, ``--ban-flat-hp [pure|mixed]``, ``--ban-flat-sp [pure|mixed]``, ``--strict-rules``; and
``--protect-elements`` (unpriced enhancements and destinies stay), ``--require-rotation``. They filter the children AFTER the random draw.
The library result with none of them is the one of earlier versions; the advisory warnings (no rotation, no ``Stances:`` line) are
added by ``advise=True``, which the command line passes.
"""
from __future__ import annotations

import collections
import dataclasses
import json
import multiprocessing
import os
import random
import re
import sys
import time
from pathlib import Path

from . import cache, criteria, gearopt
from ._gc import relaxed_gc

BUILD_OPS = ("feat_swap", "feat_fill", "feat_chain", "feat_reorder", "ap_shift", "item_swap", "selection_swap", "tree_swap",
             "destiny_swap", "destiny_shift")
STAT_OPS = ("stat_shift",)
EPS = 1e-6                                     # a child must beat the current best by this much (log J) to be adopted


class RuleError(ValueError):
    """A bad owner rule or a rules / ``require_rotation`` precondition that fails (the command line reports it and exits 2)."""


class Scorer:
    """Score of a build with its own gear for a fixed role, content, scenario and DC school.

    ``dps_model="build"`` (default) prices the DPS with the build-aware model (``damage.evaluate(..., build=build)``: the caster spell
    rotation, procs and activated attacks, level D), because enhancements and destinies give spells and actives that the sheet-only model
    of gearopt cannot see; ``"sheet"`` uses the gearopt figure. ``floors=False`` (default) scores log J alone and only reports the floors:
    with the penalty a floor the build cannot reach (a player's file without tomes and past lives misses the HP floor by thousands) made the
    search trade the build's damage for a little HP; ``floors=True`` subtracts FLOOR_PENALTY x the relative shortfall as gearopt does."""

    def __init__(self, build, *, role=None, content="solo_r4_r7", scenario=None, dc_school=None, objective=None, data=None,
                 dps_model="build", floors=False, rotation=None):
        self.rotation = _rotation_list(rotation)
        self.P = gearopt.Problem(build, role=role, level=36, content=content, scenario_name=scenario, dc_school=dc_school,
                                 objective=objective, data=data)
        if dps_model not in ("build", "sheet"):
            raise ValueError(f"unknown dps model {dps_model!r}. Fix: use 'build' or 'sheet'.")
        self.dps_model, self.floors = dps_model, bool(floors)
        self.last_spells: list = []

    def __call__(self, build) -> dict:
        from . import damage
        # the child build is read only while it is scored: the automatic stance trials of damage._auto_toggles repeat across the nested
        # damage evaluations of one score (actives buffs, alternatives) and are memoised for this call only (same values, see stance_memo)
        with damage.stance_memo():
            return self._score(build)

    def _damage_params(self, damage) -> dict | None:
        """``params`` of the build-aware ``damage.evaluate`` call. A caster engine also asks the spell rotation for no sensitivity interval
        (``damage.spell_models.NO_INTERVAL_KEY``, engine loop 34): the score reads ``dps_total`` and the spell rows only, which a variant run
        (``interval=False, _fast=True``) returns unchanged, and the interval re-solves are most of the rotation time of a scored caster (about 76 % in the loop 34 profile).
        ``damage`` is the module, passed by the caller so that no late import is added."""
        caster = (damage.ENGINES.get(self.P.engine) or {}).get("kind") == "caster"
        if not caster:
            return {"spells_params": {"rotation": list(self.rotation)}} if self.rotation else None
        # a given rotation replaces the scenario's spells_params as before (``resolve_params`` is a shallow update); without one they stay
        sp = {"rotation": list(self.rotation)} if self.rotation else dict(((self.P.sc or {}).get("damage_params") or {}).get("spells_params") or {})
        sp[damage.spell_models.NO_INTERVAL_KEY] = True
        return {"spells_params": sp}

    def _score(self, build) -> dict:
        from . import damage, stats
        sheet = stats.compute(build, self.P.sc)
        own_dps = self.dps_model == "build" and bool(self.P.exps["dps"])
        # with the build-aware model the sheet-model DPS of ``figures`` would be overwritten below: it is computed only when the build model fails
        parts = self.P.figures(sheet, with_dps=not own_dps)
        if own_dps:
            dps = None
            fallback = False
            try:
                params = self._damage_params(damage)
                dmg = damage.evaluate(sheet, self.P.engine, self.P.sc, params=params, build=build)
                dps = float(dmg["dps_total"] or 0.0)
                self.last_spells = [(x.get("spell"), round(float(x.get("dps") or 0))) for x in ((dmg.get("details") or {}).get("spells") or [])]
            except Exception:                         # noqa: BLE001 - the build-aware model cannot read this build: keep the sheet figure
                if dps is None:
                    dps = self.P.dps_figure(sheet)
                    fallback = True                   # a different DPS scale than the build model: the result is marked, see ``_best_child_index``
            parts = {"dps": dps, **parts}             # "dps" first, as ``figures`` puts it: ``logj`` sums in this order
        flat = gearopt._flat(sheet["values"])
        lj = self.P.logj(parts)
        if own_dps and fallback:
            parts = {**parts, "dps_fallback": True}   # after ``logj`` (which sums the figures): a flag, not a figure
        gaps = self.P.floor_gaps(flat)
        pen = gearopt.FLOOR_PENALTY * sum(gaps.values()) if self.floors else 0.0
        return {"score": lj - pen, "logJ": lj, "parts": parts, "floor_gaps": gaps, "flat": flat}


_S: Scorer | None = None


_UNSET = object()


def _score_noted(build):
    """``(_S(build), spells)``: the score and the ``last_spells`` it set (None when it set none: the build-aware model is off or failed, and
    ``last_spells`` stays as it was). An error of the score propagates with ``last_spells`` as it was when the score had not set it."""
    prev = _S.last_spells
    _S.last_spells = _UNSET
    try:
        r = _S(build)
    except BaseException:
        if _S.last_spells is _UNSET:
            _S.last_spells = prev
        raise
    spells = _S.last_spells
    if spells is _UNSET:
        _S.last_spells = prev
        return r, None
    return r, spells


def _score_task(build):
    """Score of one child. The result keeps ``flat`` and carries ``_spells`` (what :func:`_score_noted` returns): the search adopts the best child
    from this result instead of scoring it a second time (engine loop 31), and then needs both."""
    try:
        r, spells = _score_noted(build)
    except Exception as e:                         # noqa: BLE001 - a child the engine cannot read is skipped, and counted
        return {"error": f"{type(e).__name__}: {e}"}
    r["_spells"] = spells
    return r


def _adopt(ev: dict):
    """``(result, spells)`` of an already scored child (``ev`` from :func:`_score_task`), with the ``last_spells`` the score set applied here, as
    the second score of the adopted child did. The result is the one ``_S(build)`` returns (``flat`` included)."""
    ev = dict(ev)
    spells = ev.pop("_spells", None)
    if spells is not None:
        _S.last_spells = list(spells)
    return ev, spells


def _score_many(builds: list, workers: int) -> list:
    if workers <= 1 or len(builds) < 4 or "fork" not in multiprocessing.get_all_start_methods():
        return [_score_task(b) for b in builds]
    with multiprocessing.get_context("fork").Pool(min(workers, len(builds))) as pool:
        return pool.map(_score_task, builds)


# ---------------------------------------------------------------------------------------------------------------------
# owner rules (opt-in): bans, keeps, kept stances, derived flat HP / SP preset. A rule filters the children AFTER the random draw, so the
# random stream of a run is the same with or without rules (a rejected child is simply not scored).
#     Rules(...)  rules_from_spec(spec, data)  rules_from_options(...)  rules_merge(a, b)  rule_violations(build, rules, data)
#     flat_patches(data, mode)  owned_stances(build, data)
# Names: an enhancement is ``<item>`` or ``<item> [<selection>]`` as the report writes it (``Pale Master: Pale Shroud [Pale Master: Shroud
# of the Wraith]``). ``ban_enh`` entries are SUBSTRINGS of that text; ``keep_enh`` entries are the item (or item and selection) of a bought element.
# ---------------------------------------------------------------------------------------------------------------------
FLAT_KINDS = {"hp": ("Hitpoints",), "sp": ("SpellPoints",)}     # effect types of a flat HP / SP bonus (``HitpointsPercent`` is another type)
FLAT_TYPES = FLAT_KINDS["hp"]
FLAT_MODES = ("pure", "mixed")
_LEADS = {"hp": re.compile(r"\b(hit ?points?|hp)\b", re.I), "sp": re.compile(r"\b(spell ?points?|spellpoints)\b", re.I)}
_LEAD_WITHIN = 130                      # [D] heuristic, 2026-12-07: the HP / SP term comes in the first 130 characters (a later one is a side effect)
# a first sentence about a cost, a metamagic, an activation or a summon is not a flat bonus to the character [D]
_NOT_LEAD = re.compile(r"\b(consumes?|costs?|metamagic|while|activate|when|if|summon\w*|pets|minions)\b", re.I)
# "... Passive: Gain +[20/40/60] to Maximum Hit Points" closing a text that starts with an effect the engine does not model [D]
_PASSIVE_HP = re.compile(r"\bpassive:\s*(?:you\s+)?(?:gain\s+)?\+?\s*\[?[\d/.]+\]?\s*(?:to\s+)?(?:maximum\s+)?(?:hit\s?points?|hp)\b", re.I)
_NOT_PASSIVE = re.compile(r"\b(companions?|summon\w*|pets?|minions?)\b", re.I)
# mixed mode: other effect types an element may carry and still be a flat patch, with the largest amount tolerated [D]. A real second effect
# (spell power, spell lore or crit, MRR, Deathblock, fortification, energy absorbance, scaling stats) makes it a choice, not a patch: the
# owner rule is "no flat-bonus patches, scaling choices are fine".
_TRIVIAL = {"hp": {"PRR": 5.0}, "sp": {"SpellLore": 1.0}}
_CORE_SHARED = {"MeleePower": 5.0, "RangedPower": 5.0}    # the per-core bonus every core of a destiny tree grants (not the element's own effect)
_CORE_FEATS = {"Diehard"}                                  # a core that grants Diehard (Fury of the Wild: +25 HP) is a flat HP purchase


@dataclasses.dataclass(frozen=True)
class Rules:
    """Constraints on the children of a ``buildopt`` search (all empty: no rule)."""
    ban_feats: tuple = ()                   # exact feat names that no child may hold
    ban_enh: tuple = ()                     # substrings of "<item> [<selection>]" of a bought element
    ban_enh_exact: tuple = ()               # derived bans: "<item>" (any selection) or "<item> [<selection>]"
    keep_feats: tuple = ()                  # feat names a child must hold
    keep_enh: tuple = ()                    # "<item>" or "<item> [<selection>]" a child must have bought
    keep_stances: tuple = ()                # stances an owned element must still grant
    keep_declared_stances: bool = False     # also keep every stance of the build's ``Stances:`` line that the start build owns
    applied: tuple = ()                     # audit lines: where each derived rule came from (``rules_applied`` of the result)

    def is_empty(self) -> bool:
        """True when no rule is set (the filter is then skipped)."""
        return not (self.ban_feats or self.ban_enh or self.ban_enh_exact or self.keep_feats or self.keep_enh or self.keep_stances
                    or self.keep_declared_stances)

    def to_dict(self) -> dict:
        """JSON form for the result of a run."""
        return {k: (list(v) if isinstance(v, tuple) else v) for k, v in dataclasses.asdict(self).items()}


def enh_name(e: dict) -> str:
    """``<item>`` or ``<item> [<selection>]`` of a build entry."""
    return f"{e.get('item')}" + (f" [{e.get('selection')}]" if e.get("selection") else "")


def _owned_names(build) -> list:
    return [enh_name(e) for e in list(build.enhancements or []) + list(build.destinies or []) if int(e.get("ranks") or 0) > 0]


def _kept(name: str, key: str) -> bool:
    return name == key or name.startswith(key + " [")


def _banned_exact(name: str, key: str) -> bool:
    return name == key or name.startswith(key + " [")


def _rotation_list(rotation):
    """``rotation`` as a clean list of spell names (a comma string is split like ``gearopt.Problem`` does), ``None`` when empty."""
    if isinstance(rotation, str):
        rotation = rotation.split(",")
    out = [x.strip() for x in rotation or () if x and x.strip()]
    return out or None


def owned_stances(build, data) -> set:
    """Names of the stances granted by the owned feats (chosen and granted by race, class, past lives and enhancements, counted by the engine)
    and by the bought enhancement items and their selected selection (as the engine's ``owned_stances`` does, without the effect-named heuristic)."""
    out: set = set()
    names = {f.get("name") for f in build.feats or []}
    try:
        names |= set(((gearopt.stats.compute(build).get("context") or {}).get("feat_names")) or {})
    except Exception:                                       # a build the engine cannot score: chosen feats only (the former behaviour)
        pass
    for f in names:
        out |= {s["name"] for s in (data.feats.get(f) or {}).get("stances") or ()}
    for e in list(build.enhancements or []) + list(build.destinies or []):
        if int(e.get("ranks") or 0) <= 0:
            continue
        it = next((i for i in (data.trees.get(e.get("tree")) or {}).get("items") or () if i.get("name") == e.get("item")), None)
        if it is None:
            continue
        sel = e.get("selection")
        for blk in [it] + ([s for s in it.get("selections") or () if s.get("name") == sel] if sel else []):
            out |= {s["name"] for s in blk.get("stances") or ()}
    return out


def rule_violation_counts(build, rules: Rules, data) -> collections.Counter:
    """``rule_violations`` with a size: ``{line: n}``, n = the copies of a banned feat or the ranks of a banned enhancement (1 for a
    missing feat, enhancement or stance). A child may not exceed the start build's n of a tolerated line (engine loop 139)."""
    out = collections.Counter({line: 1 for line in rule_violations(build, rules, data)})
    sized = collections.Counter(f"feat {f.get('name')}" for f in build.feats or [] if f"feat {f.get('name')}" in out)
    for e in list(build.enhancements or []) + list(build.destinies or []):
        if int(e.get("ranks") or 0) > 0 and f"enh {enh_name(e)}" in out:
            sized[f"enh {enh_name(e)}"] += int(e["ranks"])
    out.update({k: v - 1 for k, v in sized.items()})        # the line itself counted 1
    return out


def rule_violations(build, rules: Rules, data) -> list:
    """Lines describing what ``build`` breaks (empty when it respects ``rules``)."""
    out = []
    feats = {f.get("name") for f in build.feats or []}
    out += [f"feat {n}" for n in sorted(feats & set(rules.ban_feats))]
    out += [f"missing feat {k}" for k in rules.keep_feats if k not in feats]
    if rules.ban_enh or rules.ban_enh_exact or rules.keep_enh:
        names = _owned_names(build)
        out += [f"enh {n}" for n in names if any(x in n for x in rules.ban_enh) or any(_banned_exact(n, x) for x in rules.ban_enh_exact)]
        out += [f"missing enh {k}" for k in rules.keep_enh if not any(_kept(n, k) for n in names)]
    if rules.keep_stances:
        have = owned_stances(build, data)
        out += [f"stance {s} no longer granted" for s in rules.keep_stances if s not in have]
    return out


def _all_enh_names(data) -> set:
    names = set()
    for t in data.trees.values():
        for it in t.get("items") or ():
            names.add(it["name"])
            names |= {f"{it['name']} [{s['name']}]" for s in it.get("selections") or ()}
    return names


def _check_rule_names(rules: Rules, data) -> None:
    """Raises RuleError (ending with a Fix line) for a name the data does not know: a stale list is silent otherwise."""
    bad = [f"feat {n!r}" for n in (*rules.ban_feats, *rules.keep_feats) if n not in data.feats]
    names = _all_enh_names(data)
    bad += [f"enhancement text {n!r}" for n in rules.ban_enh if not any(n in x for x in names)]
    bad += [f"enhancement {n!r}" for n in rules.keep_enh if n not in names]
    bad += [f"stance {n!r}" for n in rules.keep_stances if n not in data.stances]
    if bad:
        raise RuleError("unknown names in the build rules: " + ", ".join(bad) + ". Fix: use the names of data.feats, of the tree items "
                         "('<item>' or '<item> [<selection>]') and of data.stances; ban_enh entries only need to be part of one name.")


def _lead(desc: str, kind: str = "hp") -> bool:
    """True when the first sentence of a description is about hit points (or spell points): the bonus is the point of the element. For hit
    points a text closed by ``Passive: +N Maximum Hit Points`` also counts, unless the element has a companion or a summon."""
    text = " ".join((desc or "").split())
    first = text.split(". ")[0]
    m = _LEADS[kind].search(first)
    if m and m.start() < _LEAD_WITHIN and not _NOT_LEAD.search(first):
        return True
    return kind == "hp" and bool(_PASSIVE_HP.search(text)) and not _NOT_PASSIVE.search(text)


def _amount(e: dict) -> float:
    return max((abs(float(x)) for x in e.get("amount") or ()), default=float("inf"))


def _grants_diehard(e: dict) -> bool:
    return "GrantFeat" in (e.get("types") or ()) and bool(e.get("items")) and set(e["items"]) <= _CORE_FEATS


def _is_flat(effs, mode: str, kind: str = "hp", core: bool = False) -> bool:
    """True when ``effs`` hold a non-percent HP (``kind="sp"``: SP) bonus and nothing else of weight. ``pure``: nothing else at all;
    ``mixed``: every other effect is trivial (``_TRIVIAL``; on a core also the tree's shared per-core power bonus and a Diehard grant)."""
    own = set(FLAT_KINDS[kind])
    effs = list(effs or ())
    if not any(set(e.get("types") or ()) & own and not e.get("percent") for e in effs):
        return False
    for e in effs:
        types = set(e.get("types") or ())
        if types <= own and not e.get("percent"):
            continue
        if mode == "pure" or e.get("percent"):
            return False
        if core and _grants_diehard(e):
            continue
        limits = {t: (_CORE_SHARED.get(t) if core and t in _CORE_SHARED else _TRIVIAL[kind].get(t)) for t in types - own}
        if any(v is None or _amount(e) > v for v in limits.values()):
            return False
    return True


def flat_patches(data, mode: str = "mixed", kind: str = "hp") -> tuple:
    """``(feats, enhancements)`` that only patch flat hit points (``kind="hp"``) or spell points (``kind="sp"``), derived from the data.

    The owner rule is "no flat-bonus patches, scaling choices are fine": an element whose other effects include spell power, spell lore or
    critical, MRR, PRR above 5, Deathblock, fortification, energy absorbance or any other scaling stat is a choice, not a patch. A feat
    qualifies when it is trainable (not a Past Life, favour, automatic or granted feat), has a non-percent ``Hitpoints`` effect and its
    description leads with that bonus (see ``_lead``). An enhancement element (item or selection, core items included: a core costs an AP)
    qualifies on the same two tests; on a core the tree's shared per-core power bonus is not the element's own effect, and a core that
    grants Diehard (Fury of the Wild: Die Hard, +25 HP) counts as a flat HP purchase. ``mode="pure"``: every modelled effect is flat HP
    (Toughness, Epic and Legendary Toughness, tree Toughness items, Deathless Vigor); ``mode="mixed"``: a trivial second effect is
    tolerated (Deathly Tough: +5 PRR). ``kind="sp"`` is the same for ``SpellPoints`` (Mental Toughness and its Improved and Epic forms,
    which carry +1 spell lore; Energy of the Scholar). Enhancements come back as ``<item>`` or ``<item> [<selection>]``."""
    if mode not in FLAT_MODES:
        raise RuleError(f"unknown flat mode {mode!r}. Fix: use one of {', '.join(FLAT_MODES)}.")
    if kind not in FLAT_KINDS:
        raise RuleError(f"unknown flat kind {kind!r}. Fix: use one of {', '.join(FLAT_KINDS)}.")
    feats = sorted(n for n, f in data.feats.items() if f.get("acquire") == "Train" and not n.startswith("Past Life:")
                   and _is_flat(f.get("effects"), mode, kind) and _lead(f.get("description"), kind))
    enh = set()
    for t in data.trees.values():
        for it in t.get("items") or ():
            core = "Core" in str(it.get("internal"))
            diehard = core and any(_grants_diehard(e) for e in it.get("effects") or ())
            if _is_flat(it.get("effects"), mode, kind, core) and (_lead(it.get("description"), kind) or (diehard and kind == "hp")):
                enh.add(it["name"])
            for s in it.get("selections") or ():
                if _is_flat(s.get("effects"), mode, kind) and _lead(s.get("description"), kind):
                    enh.add(f"{it['name']} [{s['name']}]")
    return feats, sorted(enh)


def rules_from_spec(spec, data) -> Rules:
    """Rules from a dict, a JSON text (starts with ``{``) or a JSON file path; keys: ``ban_feats ban_enh keep_feats keep_enh keep_shroud
    keep_declared_stances ban_flat_hp ban_flat_sp`` (``"pure"``, ``"mixed"`` or true for mixed). Names are validated against ``data``."""
    if isinstance(spec, Rules):
        return spec
    if isinstance(spec, (str, Path)):
        text = str(spec).strip()
        try:
            spec = json.loads(text) if text.startswith("{") else json.loads(Path(text).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise RuleError(f"cannot read the rules ({e}). Fix: pass a JSON file or a JSON object text.") from e
    unknown = set(spec) - {"ban_feats", "ban_enh", "keep_feats", "keep_enh", "keep_shroud", "keep_declared_stances", "ban_flat_hp",
                           "ban_flat_sp"}
    if unknown:
        raise RuleError(f"unknown rule keys {sorted(unknown)}. Fix: use ban_feats, ban_enh, keep_feats, keep_enh, keep_shroud, "
                        "keep_declared_stances, ban_flat_hp, ban_flat_sp.")
    return rules_from_options(ban_feats=spec.get("ban_feats"), ban_enh=spec.get("ban_enh"), keep_feats=spec.get("keep_feats"),
                        keep_enh=spec.get("keep_enh"), keep_shroud=spec.get("keep_shroud"),
                        keep_declared_stances=bool(spec.get("keep_declared_stances")), ban_flat_hp=spec.get("ban_flat_hp"),
                        ban_flat_sp=spec.get("ban_flat_sp"), data=data)


def rules_from_options(*, ban_feats=None, ban_enh=None, keep_feats=None, keep_enh=None, keep_shroud=None, keep_declared_stances=False,
                 ban_flat_hp=None, ban_flat_sp=None, data) -> Rules:
    """Rules from the CLI options (lists of names); ``ban_flat_hp`` / ``ban_flat_sp`` are None, ``True`` / ``"mixed"`` or ``"pure"``."""
    bf, be = list(ban_feats or ()), list(ban_enh or ())
    applied, exact = [], []
    for flag, kind in ((ban_flat_hp, "hp"), (ban_flat_sp, "sp")):
        if not flag:
            continue
        mode = "mixed" if flag is True else str(flag)
        feats, enh = flat_patches(data, mode, kind)
        bf += [f for f in feats if f not in bf]
        exact += [e for e in enh if e not in exact]
        applied.append(f"ban_flat_{kind}={mode}: {len(feats)} feat(s): {', '.join(feats)}")
        applied.append(f"ban_flat_{kind}={mode}: {len(enh)} enhancement element(s): {'; '.join(enh)}")
    rules = Rules(ban_feats=tuple(dict.fromkeys(bf)), ban_enh=tuple(dict.fromkeys(be)), ban_enh_exact=tuple(exact),
                  keep_feats=tuple(dict.fromkeys(keep_feats or ())), keep_enh=tuple(dict.fromkeys(keep_enh or ())),
                  keep_stances=tuple(dict.fromkeys(keep_shroud or ())), keep_declared_stances=bool(keep_declared_stances),
                  applied=tuple(applied))
    _check_rule_names(rules, data)
    return rules


def rules_merge(a: Rules | None, b: Rules | None) -> Rules | None:
    """Union of two rule sets (a ``--rules`` file plus command-line flags)."""
    if a is None or b is None:
        return a or b
    cat = lambda f: tuple(dict.fromkeys((*getattr(a, f), *getattr(b, f))))      # noqa: E731
    return Rules(**{f: cat(f) for f in ("ban_feats", "ban_enh", "ban_enh_exact", "keep_feats", "keep_enh", "keep_stances", "applied")},
                 keep_declared_stances=a.keep_declared_stances or b.keep_declared_stances)


# ---------------------------------------------------------------------------------------------------------------------
# what changed between two builds
# ---------------------------------------------------------------------------------------------------------------------
def _feats(b) -> collections.Counter:
    """Feat names with their count (a player's build.txt often has no slot names, so feats are compared by name)."""
    return collections.Counter(f.get("name") for f in (b.feats or []))


def _feat_levels(b) -> dict:
    out = collections.defaultdict(list)
    for f in b.feats or []:
        out[f.get("name")].append((int(f.get("level") or 0), f.get("slot")))
    return out


def _where(rows) -> str:
    return ", ".join(f"level {lv}" + (f" {sl}" if sl else "") for lv, sl in sorted(rows, key=lambda x: (x[0], str(x[1]))))


def _ranks(entries) -> dict:
    out = {}
    for e in entries or []:
        k = (e.get("tree"), e.get("item"), e.get("selection"))
        out[k] = out.get(k, 0) + int(e.get("ranks") or 0)
    return out


def _tree_ap(entries) -> dict:
    out = collections.Counter()
    for e in entries or []:
        out[e.get("tree")] += int(e.get("ap") or 0)
    return dict(out)


def _rank_lines(old: dict, new: dict) -> list[str]:
    lines = []
    for k in sorted(set(old) | set(new), key=lambda x: tuple(str(v) for v in x)):
        a, b = old.get(k, 0), new.get(k, 0)
        if a != b:
            tree, item, sel = k
            name = f"{item}" + (f" [{sel}]" if sel else "")
            lines.append(f"{'+' if b > a else '-'} {name} ({a} -> {b} ranks)")
    return lines


def diff(old, new) -> dict:
    """Feats added and removed (with their slot and level), feats moved to another level, enhancement and destiny ranks that changed,
    AP per tree and ability changes."""
    fo, fn = _feats(old), _feats(new)
    lo, ln = _feat_levels(old), _feat_levels(new)
    added = [f"{n} ({_where(ln[n])})" for n in sorted(fn - fo, key=str)]
    removed = [f"{n} ({_where(lo[n])})" for n in sorted(fo - fn, key=str)]
    moved = [f"{n}: {_where(lo[n])} -> {_where(ln[n])}" for n in sorted(set(lo) & set(ln), key=str)
             if fo[n] == fn[n] and sorted(x[0] for x in lo[n]) != sorted(x[0] for x in ln[n])]
    ta, tb = _tree_ap(old.enhancements), _tree_ap(new.enhancements)
    da, db = _tree_ap(old.destinies), _tree_ap(new.destinies)
    out = {"feats_added": added, "feats_removed": removed, "feats_moved": moved,
           "enhancements": _rank_lines(_ranks(old.enhancements), _ranks(new.enhancements)),
           "enhancement_ap": {t: (ta.get(t, 0), tb.get(t, 0)) for t in sorted(set(ta) | set(tb), key=str) if ta.get(t, 0) != tb.get(t, 0)},
           "destinies": _rank_lines(_ranks(old.destinies), _ranks(new.destinies)),
           "destiny_ap": {t: (da.get(t, 0), db.get(t, 0)) for t in sorted(set(da) | set(db), key=str) if da.get(t, 0) != db.get(t, 0)}}
    if old.base_stats != new.base_stats or old.ability_level_ups != new.ability_level_ups:
        out["abilities"] = {"base_stats": (old.base_stats, new.base_stats), "level_ups": (old.ability_level_ups, new.ability_level_ups)}
    return out


def _diff_size(d: dict) -> int:
    return sum(len(v) for k, v in d.items() if isinstance(v, list)) + (1 if d.get("abilities") else 0)


# ---------------------------------------------------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------------------------------------------------
_PL_NEED = re.compile(r"\[feat\.prereq\] Past Life: .*?Feat Past Life: ([^|)]+?)\s*(?:\||\)|$)")
_PL_ALT = re.compile(r"Feat Past Life: ([^|)]+?)\s*(?:\||\)|$)")


def _declare_needed_past_lives(build, say):
    """A player's file often takes a ``Past Life:`` feat (Arcane Initiate...) without declaring the past life it needs. Declare the one
    heroic class life each such feat needs (count 1) on the search copy, and say so; anything else is left to the legality check."""
    from . import cache, legal
    D = cache.load()
    rep = legal.check(build, D, legal.Access.from_build(build), detail="full")
    classes = getattr(D, "classes", None) or {}
    need = set()
    for e in rep.get("errors") or []:
        msg = str(e.get("message") if isinstance(e, dict) else e)
        if _PL_NEED.search(msg):                    # a one-of message lists several alternatives: the first heroic class one is declared
            alts = [a for a in _PL_ALT.findall(msg) if a in classes]
            if alts:
                need.add(alts[0])
    need = sorted(need)
    if not need:
        return build, []
    pl = {k: dict(v) for k, v in (build.past_lives or {}).items()}
    pl.setdefault("class", {})
    for n in need:
        pl["class"][n] = max(1, int(pl["class"].get(n) or 0))
    say(f"the build takes Past Life feats without declaring the lives: declared {', '.join(n + ' x1' for n in need)} for the search")
    return dataclasses.replace(build, past_lives=pl), [f"past life {n} x1" for n in need]


def _context(build, engine: str, stats_moves: bool, say):
    """Move context of the generator for one existing build: strict access from the build itself (its past lives, tomes, point buy), lenient
    when the published build does not pass strict legality (then undeclared inputs are warnings, every rule of a move is still checked)."""
    from . import export, legal, moves, objectives
    build, added = _declare_needed_past_lives(build, say)
    plan = export.GearPlan.from_text(build.gear_text or "")
    intent = objectives.Intent(engine=engine, past_lives="keep-seed", tomes="seed", point_buy=int(build.point_buy or 36), content="premium")
    access, mode = legal.access_from_intent(intent, seed=build), "strict"
    seed = {"id": "user", "build": build, "gear": plan, "source": "user"}
    ctx = moves.make_context(intent, access, [seed])
    cand = moves.make_candidate(build, plan)
    if not ctx.check(cand.build, detail="full")["ok"]:
        access, mode = legal.Access.from_build(build), "lenient"
        ctx = moves.make_context(intent, access, [seed])
        cand = moves.make_candidate(build, plan)
        rep = ctx.check(cand.build, detail="full")
        if rep["ok"]:
            say("the published build fails strict legality: lenient access (undeclared tomes and past lives are warnings)")
        else:
            lenient_errors = [str(e.get("message") if isinstance(e, dict) else e)[:160] for e in (rep.get("errors") or [])[:4]]
            access, mode = legal.Access.audit(), "audit"
            ctx = moves.make_context(intent, access, [seed])
            cand = moves.make_candidate(build, plan)
            rep = ctx.check(cand.build, detail="full")
            if not rep["ok"]:
                errs = "; ".join(str(e.get("message") if isinstance(e, dict) else e)[:160] for e in (rep.get("errors") or [])[:4])
                raise ValueError(f"the build is not legal even in audit mode ({errs}). Fix: correct the build first (legal.check lists every error).")
            say("the build needs inputs it does not declare (" + "; ".join(lenient_errors) + "): audit access, undeclared past lives and "
                "tomes assume the endgame envelope, so a move may use a past life or tome the player does not have; check the steps")
            mode = "audit (" + "; ".join(lenient_errors) + ")"
    if added:
        mode += " + declared " + ", ".join(added)
    allowed = set(BUILD_OPS) | (set(STAT_OPS) if stats_moves else set())
    ctx.weights = {n: (w if n in allowed else 0.0) for n, w in ctx.weights.items()}
    for n in allowed:
        ctx.weights.setdefault(n, 1.0)
        if ctx.weights[n] <= 0:
            ctx.weights[n] = 1.0
    return ctx, cand, mode


UNPRICED_EPS = 1e-7                             # |score change| below this when a choice is removed: the engine gives it no value


def unpriced(build, base_score: float, workers: int) -> dict:
    """The choices of ``build`` the engine gives no value: each feat name, enhancement element and destiny element is removed in turn (the
    sheet is computed on that build, legal or not) and kept in the answer when the score does not move. Piercing feats, Spell Penetration,
    activated abilities and utility choices land here: the search must not drop them for nothing (``protect``) and the report flags the
    ones it removed anyway."""
    variants, keys = [], []
    for n in sorted({f.get("name") for f in build.feats or []}, key=str):
        variants.append(dataclasses.replace(build, feats=[f for f in build.feats if f.get("name") != n]))
        keys.append(("feat", n))
    for field in ("enhancements", "destinies"):
        for k in sorted(_ranks(getattr(build, field)), key=lambda x: tuple(str(v) for v in x)):
            rows = [e for e in getattr(build, field) if (e.get("tree"), e.get("item"), e.get("selection")) != k]
            variants.append(dataclasses.replace(build, **{field: rows}))
            keys.append((field, k))
    evs = _score_many(variants, workers)
    out = {"feat": set(), "enhancements": set(), "destinies": set()}
    for key, ev in zip(keys, evs):
        if "error" not in ev and abs(ev["score"] - base_score) < UNPRICED_EPS:
            out[key[0]].add(key[1])
    return out


def _new_violation(build, rules, rules0, data) -> bool:
    """True when ``build`` breaks a rule more than the start build did: a new line, or more copies / ranks of a tolerated one. A plain
    set ``rules0`` (names only) tolerates a listed line at any size."""
    now = rule_violation_counts(build, rules, data)
    return any(n > (rules0.get(k, 0) if isinstance(rules0, dict) else (n if k in rules0 else 0)) for k, n in now.items())


def _spawn_children(moves, cur, cand, ctx, keep_feats, gear_ok0, seen, rng, rounds, batch, budget, evals, rules=None, rules0=frozenset(),
                    data=None, keep_elems=None, keep_stats=False):
    """One round of children: ``(kids, n_illegal, n_gear_moved, n_protected_dropped, n_rules_rejected)``; ``seen`` (fingerprints) is
    updated in place. ``rules`` (``Rules``) rejects a child that breaks a rule the start build respected (``rules0``: the
    violations of the start build, tolerated); the check runs after the draw, so the random stream is the one of a run without rules.
    ``keep_elems`` ``{(tree, item, selection): ranks}``: unpriced enhancement or destiny elements a child must keep at those ranks.
    ``keep_stats``: the ability scores stay the parent's (the final fill of a move spends unspent point-buy points on them)."""
    illegal = gear_moved = protected_dropped = rules_rejected = 0
    kids = []
    for i in range(batch * 3):
        if len(kids) >= batch or evals + len(kids) >= budget:
            break
        r = random.Random(f"{rng}:{rounds}:{i}")
        child, ops = moves.mutate_ex(cur, r, ctx)
        if child is None:
            illegal += 1
            continue
        if rules is not None and _new_violation(child.build, rules, rules0, data):
            rules_rejected += 1                             # breaks an owner rule: dropped before the gear repair and before scoring
            continue
        if child.build.gear_text != cand.build.gear_text:      # a repair re-fitted the gear: the gear is kept, so put it back or drop the child
            child = child.with_gear(cand.gear)
            if not ctx.check(child.build, detail="full")["ok"] or (gear_ok0 and not moves._gear_ok(child.gear, child.build, ctx)):
                gear_moved += 1
                continue
        if keep_stats and (child.build.base_stats != cur.build.base_stats or child.build.ability_level_ups != cur.build.ability_level_ups):
            child = child.with_stats(cur.build.base_stats, cur.build.ability_level_ups)   # without --stats the fill must not spend points
            if not ctx.check(child.build, detail="full")["ok"]:
                illegal += 1
                continue
        if child.fp in seen:
            continue
        seen.add(child.fp)
        if keep_feats and any(_feats(child.build)[n] < c for n, c in keep_feats.items()):
            protected_dropped += 1                          # drops a feat the engine cannot price: never for nothing
            continue
        if keep_elems:
            for f, rows in (("enhancements", child.build.enhancements), ("destinies", child.build.destinies)):
                have = _ranks(rows)
                if any(have.get(k, 0) < n for k, n in keep_elems[f].items()):
                    protected_dropped += 1                  # drops an enhancement or destiny element the engine cannot price
                    break
            else:
                kids.append((child, ops))
            continue
        kids.append((child, ops))
    return kids, illegal, gear_moved, protected_dropped, rules_rejected


def _best_child_index(evs: list, cur_score: float):
    """Index of the best scored child above ``cur_score + EPS`` (None when none) and the number of errored evaluations (a child scored on the
    sheet-model DPS fallback, ``parts["dps_fallback"]``, is skipped and counted with them)."""
    errors = 0
    best_i, best_s = None, cur_score + EPS
    for i, ev in enumerate(evs):
        if "error" in ev or (ev.get("parts") or {}).get("dps_fallback"):    # a sheet-model DPS is not comparable with the build-model scores
            errors += 1
            continue
        if ev["score"] > best_s:
            best_i, best_s = i, ev["score"]
    return best_i, errors


def _gear_phase(res, cur, P, say, content, scenario, objective, progress, workers, gear_kw, batch, budget, patience, rng, stats, data,
                protect, dps_model, floors, rotation, rules=None, protect_elements=False, strict_rules=False, require_rotation=False,
                advise=False) -> None:
    """``gear=True``: re-optimise the gear of the new build (gearopt) and climb once more on it; fills ``res`` in place."""
    say("gear: re-optimising the gear of the new build (gearopt)")
    kw = dict(role=P.role, content=content, scenario=scenario, dc_school=P.dc_school, objective=objective, progress=progress,
              workers=workers)
    if rotation and dps_model == "build":
        # gearopt prices the gear on the same rotation as the climb (without it, the sheet model credits elements the build never casts)
        kw["rotation"] = _rotation_list(rotation)
    kw.update(gear_kw or {})
    g = gearopt.optimise(cur.build, **kw)
    res["gear"] = {k: v for k, v in g.items() if not k.startswith("_")}
    gtext = g.get("gear_text")
    if gtext:
        nb = dataclasses.replace(cur.build, gear_text=gtext)
        sub = optimise_build(nb, role=P.role, content=content, scenario=scenario, dc_school=P.dc_school, objective=objective,
                             budget=max(batch, budget // 2), batch=batch, patience=patience, workers=workers, rng=rng + 1, stats=stats,
                             gear=False, progress=progress, data=data, protect=protect, dps_model=dps_model, floors=floors,
                             rotation=rotation, rules=rules, protect_elements=protect_elements, strict_rules=strict_rules,
                             require_rotation=require_rotation, advise=advise)
        res["after_gear"] = sub
    else:
        res["warnings"].append("gearopt returned no gear text: the second climb on the new gear was skipped")


_ROTATION_WARNING = ("no --rotation: DPS is priced on spells the engine picked ({spells}); gear and moves will favour those elements. "
                     "Fix: pass --rotation with the build's real spells.")
_SHROUD_GROUPS = ("Major Form", "Mantle")        # stance groups of the Pale Master shrouds and the destiny mantles (data.stances[...]["group"])


def _elem_label(k: tuple) -> str:
    return f"{k[1]}" + (f" [{k[2]}]" if k[2] else "")


def _resolve_rules(rules, build, data, strict: bool):
    """``(rules or None, tolerated start violations as a Counter of sizes, notes)``: parses ``rules``, adds the declared stances the start build owns when
    ``keep_declared_stances`` is set, and reports what the start build already breaks (an error with ``strict``)."""
    if rules is None:
        return None, collections.Counter(), []
    rules = rules_from_spec(rules, data)
    if rules.is_empty():
        return None, collections.Counter(), []
    notes = []
    if rules.keep_declared_stances:
        owned = owned_stances(build, data)
        declared = list(build.stances or ())
        lost = [s for s in declared if s not in owned]
        if lost:
            notes.append(f"Stances: line names {', '.join(lost)} but no owned feat or enhancement grants it: not guarded.")
        rules = dataclasses.replace(rules, keep_stances=tuple(dict.fromkeys((*rules.keep_stances, *[s for s in declared if s in owned]))),
                                    keep_declared_stances=False)
    v0 = rule_violations(build, rules, data)
    if v0:
        if strict:
            raise RuleError("the start build breaks the rules: " + "; ".join(v0) + ". Fix: change the build or the rules, or drop --strict-rules.")
        notes.append("the start build breaks the rules (tolerated, children only have to add no new violation): " + "; ".join(v0))
    return rules, rule_violation_counts(build, rules, data), notes


def _stance_notes(build, data) -> list:
    """Warning when the build owns shroud or mantle stances (Major Form, Mantle) but its ``Stances:`` line is empty: the engine never
    switches those on by itself."""
    owned = sorted(n for n in owned_stances(build, data) if (data.stances.get(n) or {}).get("group") in _SHROUD_GROUPS)
    if owned and not (build.stances or ()):
        return [f"build owns {', '.join(owned)} but declares no Stances: line; the engine never turns them on. "
                f"Fix: add 'Stances: <name>' to the build.txt for the ones you use."]
    return []


def optimise_build(build, *, role=None, content="solo_r4_r7", scenario=None, dc_school=None, objective=None, budget=400, batch=16,
                   patience=4, workers=None, rng=1, stats=False, gear=False, gear_kw=None, progress=None, data=None,
                   protect=True, dps_model="build", floors=False, rotation=None, rules=None, protect_elements=False, strict_rules=False,
                   require_rotation=False, advise=False) -> dict:
    """Best feats, enhancements and destinies found for ``build`` (race, classes, abilities, past lives, tomes and gear kept). ``budget``:
    children evaluated at most; ``gear=True`` then re-optimises the gear for the new build (``gearopt.optimise``) and climbs once more on
    that gear. ``protect``: feats the engine gives no value (see :func:`unpriced`) are never removed; ``protect_elements=True`` extends that
    to the enhancement and destiny elements it gives no value (``protect=False`` still wins). ``rules``: opt-in owner constraints
    (``Rules``, a dict, a JSON text or a JSON file): a child that breaks one is dropped before scoring; a start build that
    already breaks one is reported in ``warnings`` (``strict_rules=True`` raises instead). ``require_rotation=True`` raises when a
    caster is optimised without ``rotation``. ``advise=True`` adds the advisory warnings (no rotation given, shroud or mantle stance
    without a ``Stances:`` line) to ``warnings``; they are also added when ``rules``, ``protect_elements`` or ``require_rotation`` is given;
    the command line passes ``advise=True``. With none of these options the result is the one of earlier versions, key for key.
    Result schema: see the module docstring and src#maint-notes-buildopt."""
    from . import damage, moves
    global _S
    t0 = time.time()
    say = progress or (lambda m: None)
    rotation = _rotation_list(rotation)                     # a blank entry (``--rotation ','``) is no rotation (engine loop 139)
    if rotation:
        canon = damage.spell_models._spells_pkg().canonical_spell
        bad = [n for n in rotation if not canon(n)]
        if bad:
            raise RuleError(f"unknown spell(s) in the rotation: {', '.join(repr(n) for n in bad)}. "
                             "Fix: use the spell names of the spell book (e.g. 'Lightning Bolt'), comma-separated.")
    workers = workers or max(1, min(8, (os.cpu_count() or 2) - 1))
    _S = Scorer(build, role=role, content=content, scenario=scenario, dc_school=dc_school, objective=objective, data=data,
                dps_model=dps_model, floors=floors, rotation=rotation)
    P = _S.P
    ctx, cand, mode = _context(build, P.engine, stats, say)
    rules_in = rules
    advising = bool(advise or rules is not None or protect_elements or require_rotation)      # advisory warnings: asked for, or a new option is on
    rules, rules0, notes = _resolve_rules(rules, cand.build, P.D, strict_rules)
    for n in notes:
        say(n)
    start, cur_spells = _score_noted(cand.build)
    say(f"start: score {start['score']:.4f} figures {_fmt(start['parts'])}")
    spells_start = list(_S.last_spells)
    if spells_start:
        say("spells the DPS model casts: " + ", ".join(f"{n} {d}" for n, d in spells_start)
            + ("" if rotation else " (no --rotation: the engine picked them; pass the build's real rotation if they are wrong)"))
        if not rotation and require_rotation:
            raise RuleError("a caster build without --rotation: the DPS model would price spells the engine picked. "
                             "Fix: pass --rotation 'Spell A,Spell B' (the spells of the build's real rotation).")
        if not rotation and advising:
            notes.append(_ROTATION_WARNING.format(spells=", ".join(str(n) for n, _ in spells_start)))
    if advising:
        notes += _stance_notes(cand.build, P.D)
    zero = unpriced(cand.build, start["score"], workers)
    keep_feats = _feats(cand.build) if protect else collections.Counter()
    keep_feats = collections.Counter({n: c for n, c in keep_feats.items() if n in zero["feat"]})
    keep_elems = None
    if protect and protect_elements:
        keep_elems = {f: {k: _ranks(getattr(cand.build, f))[k] for k in zero[f] if k in _ranks(getattr(cand.build, f))}
                      for f in ("enhancements", "destinies")}
    say(f"engine gives no value to {len(zero['feat'])} feat(s), {len(zero['enhancements'])} enhancement and {len(zero['destinies'])} destiny "
        f"element(s) of the build" + (f"; protected feats: {', '.join(sorted(keep_feats))}" if keep_feats else ""))
    protected_dropped = rules_rejected = 0
    cur, cur_ev = cand, start
    steps, evals, errors, rounds, dry = [], 0, 0, 0, 0
    illegal = gear_moved = 0
    gear_ok0 = moves._gear_ok(cand.gear, cand.build, ctx)      # a published gear that fails the gear rules stays tolerated, it is the player's
    if not gear_ok0:
        say("the published gear fails a gear rule (legal.check_gear): kept as is, children are only checked for build legality")
    seen = {cand.fp}
    ctx.fill_score = lambda b: _S(b)["score"]
    while evals < budget and dry < patience:
        rounds += 1
        kids, n_illegal, n_gear_moved, n_protected, n_rules = _spawn_children(
            moves, cur, cand, ctx, keep_feats, gear_ok0, seen, rng, rounds, batch, budget, evals, rules, rules0, P.D, keep_elems, not stats)
        rules_rejected += n_rules
        illegal += n_illegal
        gear_moved += n_gear_moved
        protected_dropped += n_protected
        if not kids:
            dry += 1
            continue
        evs = _score_many([k[0].build for k in kids], workers)
        evals += len(kids)
        best_i, n_err = _best_child_index(evs, cur_ev["score"])
        errors += n_err
        if best_i is None:
            dry += 1
            say(f"round {rounds}: {len(kids)} children, none better (score {cur_ev['score']:.4f}); {evals}/{budget} evaluations")
            continue
        dry = 0
        child, ops = kids[best_i]
        ev, cur_spells = _adopt(evs[best_i])                   # the child was scored in this round: no second score (engine loop 31)
        d = diff(cur.build, child.build)
        steps.append({"round": rounds, "ops": ops, "change": d, "score_before": cur_ev["score"], "score_after": ev["score"],
                      "delta_J": _exp(ev["logJ"] - cur_ev["logJ"]) - 1.0, "parts_before": cur_ev["parts"], "parts_after": ev["parts"],
                      "floors_after": ev["floor_gaps"]})
        say(f"round {rounds}: adopted {'+'.join(ops)} ({_diff_size(d)} change(s)), score {cur_ev['score']:.4f} -> {ev['score']:.4f}, "
            f"J {steps[-1]['delta_J'] * 100:+.2f}%")
        cur, cur_ev = child, ev
    if cur_spells is not None:                              # what the former last score of ``cur.build`` left in ``last_spells``
        _S.last_spells = list(cur_spells)
    rot_info = {"given": _rotation_list(rotation), "start": spells_start, "best": list(_S.last_spells)}
    res = _result(build, cand, cur, start, cur_ev, steps, P, mode, zero, {"evaluations": evals, "rounds": rounds, "errors": errors,
                                                                     "no_child": illegal, "gear_changed_dropped": gear_moved,
                                                                     "protected_dropped": protected_dropped, "protected_feats": sorted(keep_feats), "budget": budget, "batch": batch,
                                                                     "patience": patience, "converged": dry >= patience,
                                                                     "operators": sorted(n for n, w in ctx.weights.items() if w > 0)})
    res["warnings"].extend(notes)
    if rules is not None:
        res["search"]["rules_rejected"] = rules_rejected
        res["rules"] = {**rules.to_dict(), "start_violations": sorted(rules0)}
    if keep_elems is not None:
        res["search"]["protected_elements"] = {f: sorted(_elem_label(k) for k in v) for f, v in keep_elems.items()}
    if gear:
        _gear_phase(res, cur, P, say, content, scenario, objective, progress, workers, gear_kw, batch, budget, patience, rng, stats, data,
                    protect, dps_model, floors, rotation, rules_in, protect_elements, strict_rules, require_rotation, advise)
    res["rotation"] = rot_info
    res["seconds"] = round(time.time() - t0, 1)
    return res


def _exp(x: float) -> float:
    import math
    return math.exp(x)


def _fmt(parts: dict) -> str:
    return ", ".join(f"{k} {v:.4g}" for k, v in parts.items())


def _result(orig, cand, best, start, ev, steps, P, mode, zero, search) -> dict:
    from . import export
    total = diff(cand.build, best.build)
    floors = []
    for f in P.floors():
        v = P.stat_value(ev["flat"], f["stat"])
        floors.append({"stat": f["stat"], "min": f["min"], "value": v, "pass": v is not None and v >= f["min"], "source": f.get("source")})
    out = {"build": orig.name, "engine": P.engine, "role": P.role, "content": P.content, "scenario": P.scenario_name,
           "objective": {"exponents": P.exps, "formula": "J = dps^a * ehp^b * heal^c * threat^d * dc^e", "evidence": "D",
                         "dc_school": P.dc_school, "dc_skull": P.dc_skull, "notes": list(P.notes)},
           "access_mode": mode, "dps_model": _S.dps_model, "floor_penalty": _S.floors,
           "start": {"score": start["score"], "parts": start["parts"], "floor_gaps": start["floor_gaps"]},
           "best": {"score": ev["score"], "parts": ev["parts"], "floor_gaps": ev["floor_gaps"]},
           "gain_J": _exp(ev["logJ"] - start["logJ"]) - 1.0, "change": total, "steps": steps, "floors": floors, "search": search,
           "warnings": [], "kept": ["race", "classes and their order", "ability scores" if not search["operators"].count("stat_shift") else "",
                                    "past lives", "tomes", "gear"]}
    out["kept"] = [k for k in out["kept"] if k]
    ro, rn = {f: _ranks(getattr(cand.build, f)) for f in ("enhancements", "destinies")}, {f: _ranks(getattr(best.build, f)) for f in ("enhancements", "destinies")}
    out["unpriced_removed"] = {
        "feats": sorted(n for n in zero["feat"] if _feats(best.build)[n] < _feats(cand.build)[n]),
        **{f: [f"{k[1]}" + (f" [{k[2]}]" if k[2] else "") for k in sorted(zero[f], key=lambda x: tuple(str(v) for v in x))
               if rn[f].get(k, 0) < ro[f].get(k, 0)] for f in ("enhancements", "destinies")}}
    out["unpriced_counts"] = {k: len(v) for k, v in zero.items()}
    if P.dc_school:
        out["dc_value"] = {"start": _dc(P, start), "best": ev["flat"].get(f"spell_dc_total.{P.dc_school}")}
    try:
        out["build_txt"] = export.to_buildtxt(dataclasses.replace(best.build, name=f"{orig.name} [buildopt {P.role}]"))
    except Exception as e:                          # noqa: BLE001
        out["warnings"].append(f"export.to_buildtxt failed ({type(e).__name__}: {e}); the build is in result['_build']")
    out["_build"] = best.build
    return out


def _dc(P, ev) -> float | None:
    return (ev.get("flat") or {}).get(f"spell_dc_total.{P.dc_school}")


def _md_summary(r: dict, L: list) -> None:
    """Header paragraphs of the report: objective, search, J gain, floors shortfall, rotation, DC."""
    o = r["objective"]
    L.append(f"Engine `{r['engine']}`, role `{r['role']}`, content `{r['content']}`, scenario `{r['scenario']}`. Objective {o['formula']} with "
             f"exponents {o['exponents']} (evidence D)" + (f", minus {gearopt.FLOOR_PENALTY} x the relative shortfall of the role floors. " if r.get("floor_penalty") else
             "; the role floors are reported, not searched (`--floors` adds the penalty). ") + f"DPS model: `{r.get('dps_model', 'sheet')}`. "
             f"Kept as published: {', '.join(r['kept'])}. Access: {r['access_mode']}.")
    L.append("")
    s = r["search"]
    L.append(f"Search: hill climbing over the legal moves {', '.join(s['operators'])}; {s['evaluations']} engine evaluations in {s['rounds']} "
             f"round(s), {'converged (no better child in the last ' + str(s['patience']) + ' rounds)' if s['converged'] else 'stopped by the budget'}. "
             "Best found, not proven optimal.")
    L.append("")
    L.append(f"**J {r['gain_J'] * 100:+.2f}%**: figures {_fmt(r['start']['parts'])} -> {_fmt(r['best']['parts'])}.")
    gs, gb = sum(r["start"]["floor_gaps"].values()), sum(r["best"]["floor_gaps"].values())
    if r.get("floor_penalty"):
        L.append(f"Searched score (log J minus the floor penalty): {r['start']['score']:.4f} -> {r['best']['score']:.4f}; total relative floor "
                 f"shortfall {gs:.3f} -> {gb:.3f}." + (" J went down because the search traded it for the role floors (a floor shortfall costs "
                 f"{gearopt.FLOOR_PENALTY} log J per unit): read the floors below." if r["gain_J"] < 0 else ""))
    else:
        L.append(f"Total relative floor shortfall {gs:.3f} -> {gb:.3f} (reported only).")
    rot = r.get("rotation") or {}
    if rot.get("start") or rot.get("best"):
        f = lambda xs: ", ".join(f"{n} ({d} DPS)" for n, d in xs) or "none"      # noqa: E731
        L.append(f"Spells the DPS model casts: {f(rot.get('start') or [])} -> {f(rot.get('best') or [])}"
                 + (f" (rotation given: {', '.join(rot['given'])})." if rot.get("given") else
                    ". No rotation was given (`--rotation`): the engine picked these spells; if they are not the build's real rotation, the "
                    "DPS-driven changes are not reliable."))
    if r.get("rules"):
        ru = r["rules"]
        parts = [f"{k.replace('_', ' ')}: {', '.join(ru[k])}" for k in ("ban_feats", "ban_enh", "keep_feats", "keep_enh", "keep_stances") if ru.get(k)]
        L.append(f"Owner rules (`--rules` and friends): {r['search'].get('rules_rejected', 0)} child(ren) rejected for breaking them. "
                 + "; ".join(parts) + ("." if parts else "") + (" Derived: " + " | ".join(ru["applied"]) + "." if ru.get("applied") else ""))
    if r.get("dc_value"):
        L.append(f"DC {o['dc_school']}: {r['dc_value']['start']} -> {r['dc_value']['best']} (dc = landing chance against a mob of the content).")
    L.append("")


def _md_changes(r: dict, L: list) -> None:
    """Changes of the final build versus the published one."""
    c = r["change"]
    L.append("## Changes (final build vs published)")
    L.append("")
    for title, key in (("Feats added", "feats_added"), ("Feats removed", "feats_removed"), ("Feats moved", "feats_moved"),
                       ("Enhancements", "enhancements"), ("Destinies", "destinies")):
        if c.get(key):
            L.append(f"**{title}**")
            L.extend(f"- {x}" for x in c[key])
            L.append("")
    for title, key in (("AP per tree", "enhancement_ap"), ("Destiny points per tree", "destiny_ap")):
        if c.get(key):
            L.append(f"**{title}**: " + ", ".join(f"{t} {a} -> {b}" for t, (a, b) in c[key].items()))
            L.append("")
    if not any(c.get(k) for k in ("feats_added", "feats_removed", "feats_moved", "enhancements", "destinies")):
        L.append("No change raised the objective: the published choices are the best the search found.")
        L.append("")


def _md_unpriced(r: dict, L: list) -> None:
    """Removed choices the engine gives no value, and the protected feats."""
    u = r.get("unpriced_removed") or {}
    if any(u.values()):
        L.append("## Removed choices the engine gives no value (check them by hand)")
        L.append("")
        L.append("The engine does not price these (utility, activated abilities, resistance piercing...): the search removed them because "
                 "something it does price took their points. Put back the ones you use.")
        L.append("")
        for title, key in (("Feats", "feats"), ("Enhancements", "enhancements"), ("Destinies", "destinies")):
            if u.get(key):
                L.append(f"- **{title}**: " + "; ".join(u[key]))
        L.append("")
    pe = {f: v for f, v in (r["search"].get("protected_elements") or {}).items() if v}
    if pe:
        L.append("Enhancement and destiny elements kept because the engine cannot price them (`--protect-elements`): "
                 + "; ".join(f"{f}: {', '.join(v)}" for f, v in pe.items()) + ".")
        L.append("")
    if r["search"].get("protected_feats"):
        L.append(f"Feats kept because the engine cannot price them (`--free-unpriced` lets the search drop them): "
                 f"{', '.join(r['search']['protected_feats'])}.")
        L.append("")


def _md_steps(r: dict, L: list) -> None:
    """Table of the adopted steps."""
    if r["steps"]:
        L.append("## Steps (each one is a legal build; delta J from the engine, reproducible)")
        L.append("")
        L.append("| # | Moves | Change | delta J | Figures after |")
        L.append("|---|---|---|---|---|")
        for i, st in enumerate(r["steps"], 1):
            ch = st["change"]
            bits = [*(f"+{x}" for x in ch["feats_added"]), *(f"-{x}" for x in ch["feats_removed"]), *ch["feats_moved"], *ch["enhancements"],
                    *ch["destinies"]]
            txt = "; ".join(bits)
            L.append(f"| {i} | {'+'.join(st['ops'])} | {txt[:400] + ('...' if len(txt) > 400 else '')} | {st['delta_J'] * 100:+.2f}% | "
                     f"{_fmt(st['parts_after'])} |")
        L.append("")


def _md_gear(r: dict, L: list) -> None:
    """Gear re-optimised for the new build, and the second climb."""
    if r.get("gear"):
        L.append("## Gear re-optimised for the new build")
        L.append("")
        L.append(gearopt.render_md(r["gear"]))
        if r.get("after_gear"):
            a = r["after_gear"]
            L.append("")
            L.append(f"Second climb on the new gear: J {a['gain_J'] * 100:+.2f}% more ({a['search']['evaluations']} evaluations).")
            L.append(render_md(a).split("\n## Changes", 1)[-1].join(["\n## Changes", ""]) if a["steps"] else "No further change.")


def render_md(r: dict) -> str:
    L = [f"# Build optimisation: {r['build']}", ""]
    _md_summary(r, L)
    _md_changes(r, L)
    _md_unpriced(r, L)
    _md_steps(r, L)
    L.append("## Floors")
    L.append("")
    for f in r["floors"]:
        L.append(f"- {f['stat']} >= {f['min']}: {f['value']} {'pass' if f['pass'] else 'FAIL'}")
    L.append("")
    _md_gear(r, L)
    if r["warnings"]:
        L.append("")
        L.extend(f"- warning: {w}" for w in r["warnings"])
    return "\n".join(L) + "\n"


def _cli_rules(a):
    """The ``Rules`` of the command line (``--rules`` plus the flags), or None when no rule flag is given."""
    if not (a.rules or a.ban_feat or a.ban_enh or a.keep_feat or a.keep_enh or a.keep_shroud or a.keep_stances or a.ban_flat_hp
            or a.ban_flat_sp):
        return None
    data = cache.load()
    base = rules_from_spec(a.rules, data) if a.rules else None
    flags = rules_from_options(ban_feats=a.ban_feat, ban_enh=a.ban_enh, keep_feats=a.keep_feat, keep_enh=a.keep_enh,
                                    keep_shroud=a.keep_shroud, keep_declared_stances=a.keep_stances, ban_flat_hp=a.ban_flat_hp,
                                    ban_flat_sp=a.ban_flat_sp, data=data)
    return rules_merge(base, flags)


def main(argv=None) -> int:
    import argparse
    from . import buildmodel
    ap = argparse.ArgumentParser(prog="python -m ddoengine.buildopt", description="Optimise the feats, enhancements and destinies of a build.")
    ap.add_argument("build", help="ddobuildhub id, JSON path or build.txt")
    ap.add_argument("--role", default=None, choices=criteria.roles())
    ap.add_argument("--content", default="solo_r4_r7", choices=criteria.CONTENTS)
    ap.add_argument("--scenario", default=None)
    ap.add_argument("--dc-school", default=None, choices=gearopt.SPELL_SCHOOLS)
    ap.add_argument("--objective", default=None, help="override exponents, e.g. 'dps=0.5,dc=2'")
    ap.add_argument("--budget", type=int, default=400, help="children evaluated at most")
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--patience", type=int, default=4)
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--rng", type=int, default=1)
    ap.add_argument("--stats", action="store_true", help="also move the level-up and point-buy points")
    ap.add_argument("--gear", action="store_true", help="then re-optimise the gear (gearopt) and climb once more on it")
    ap.add_argument("--free-unpriced", action="store_true", help="let the search drop feats the engine gives no value (default: kept)")
    ap.add_argument("--protect-elements", action="store_true",
                    help="also keep the enhancement and destiny elements the engine gives no value (default: only feats are kept)")
    ap.add_argument("--rules", metavar="FILE|JSON", default=None,
                    help="owner rules as a JSON file or text: ban_feats, ban_enh, keep_feats, keep_enh, keep_shroud, keep_declared_stances, ban_flat_hp")
    ap.add_argument("--ban-feat", action="append", default=[], metavar="NAME", help="no child may hold this feat (repeatable)")
    ap.add_argument("--ban-enh", action="append", default=[], metavar="TEXT",
                    help="no child may buy an element whose '<item> [<selection>]' contains TEXT (repeatable)")
    ap.add_argument("--keep-feat", action="append", default=[], metavar="NAME", help="every child must hold this feat (repeatable)")
    ap.add_argument("--keep-enh", action="append", default=[], metavar="ITEM",
                    help="every child must have bought '<item>' or '<item> [<selection>]' (repeatable)")
    ap.add_argument("--keep-shroud", action="append", default=[], metavar="STANCE",
                    help="every child must still own an element that grants this stance, e.g. 'Shroud of the Wraith' (repeatable)")
    ap.add_argument("--keep-stances", action="store_true", help="keep every stance of the build's Stances: line that the build owns")
    ap.add_argument("--ban-flat-hp", nargs="?", const="mixed", default=None, choices=FLAT_MODES,
                    help="ban the flat hit point feats and enhancements derived from the data (Toughness, Deathless Vigor, The Best Defense...); "
                         "'mixed' (default) also bans those with a trivial second effect (Deathly Tough: +5 PRR, Die Hard), 'pure' only pure ones. "
                         "Elements that also give spell power, MRR, Deathblock... are choices and stay")
    ap.add_argument("--ban-flat-sp", nargs="?", const="mixed", default=None, choices=FLAT_MODES,
                    help="ban the flat spell point feats and enhancements derived from the data (Mental Toughness and its forms, Energy of the Scholar)")
    ap.add_argument("--strict-rules", action="store_true", help="stop when the start build already breaks a rule (default: warn and go on)")
    ap.add_argument("--require-rotation", action="store_true", help="stop when a caster is optimised without --rotation (default: warn)")
    ap.add_argument("--rotation", default=None, help="the build's spells, comma-separated (DDO names), e.g. 'Ice Storm,Cold Breath'")
    ap.add_argument("--floors", action="store_true", help="penalise the role floors as gearopt does (default: report them only)")
    ap.add_argument("--dps-model", default="build", choices=("build", "sheet"), help="build-aware DPS (default) or gearopt's sheet-only DPS")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--md", metavar="OUT", default=None)
    ap.add_argument("--out-build", metavar="OUT", default=None, help="write the optimised build.txt")
    a = ap.parse_args(argv)
    obj = {k.strip(): float(v) for k, v in (x.split("=", 1) for x in a.objective.split(",") if x.strip())} if a.objective else None
    say = lambda m: print(m, file=sys.stderr)        # noqa: E731
    try:
        rules = _cli_rules(a)
    except RuleError as e:
        print(e, file=sys.stderr)
        return 2
    try:
        with relaxed_gc():                  # engine loop 46: the CLI run, not the library function
            r = optimise_build(buildmodel.load(a.build), role=a.role, content=a.content, scenario=a.scenario, dc_school=a.dc_school, objective=obj,
                               budget=a.budget, batch=a.batch, patience=a.patience, workers=a.workers, rng=a.rng, stats=a.stats, gear=a.gear,
                               progress=say, protect=not a.free_unpriced, floors=a.floors, dps_model=a.dps_model,
                               rotation=a.rotation.split(",") if a.rotation else None, rules=rules, protect_elements=a.protect_elements,
                               strict_rules=a.strict_rules, require_rotation=a.require_rotation, advise=True)
    except (gearopt.SolverMissing, RuleError) as e:
        print(e, file=sys.stderr)
        return 2
    md = render_md(r)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(md)
    if a.out_build and r.get("build_txt"):
        with open(a.out_build, "w", encoding="utf-8") as f:
            f.write(r["build_txt"])
    if a.json:
        print(json.dumps({k: v for k, v in r.items() if not k.startswith("_")}, indent=1, default=str))
    else:
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
