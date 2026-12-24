"""Top Gear on candidates (app milestone M5; maintainer design, section 6.1, lots L1, L2, L7).

"Which of the items I own should I wear?" for an imported :class:`~ddoengine.buildmodel.Build`. The evaluator is the exact one of
:mod:`ddoengine.gearsets` (sheet, damage model, survival, leveling criteria): this module adds a candidate layer, not a new model.

* **Candidates**: ``owned`` is a list of ``(item name, augment texts)`` or the text of a gear list (the export format read by
  :func:`ddoengine.gear.parse`, or one item name per line). ``None`` means "every item of every gear set stored in the build".
  The worn items of the chosen set are always candidates. The four filters of the published-set pool are replaced by an explicit
  policy per filter (:data:`ddoengine.gearsets.OWNED_POLICY`).
* **Search**: coordinate ascent from the worn set over the unlocked slots, exact evaluation, memoised, deterministic; a candidate that
  is worn in another slot moves there when it fits (the two ring slots, the weapon pair). Locked slots are never touched.
* **Output**: ranks and directions only. Per slot "item k of n" among the candidates swapped into the proposed set, the build's own
  gear sets ranked against each other and against the proposal. No percentage, no absolute DPS, evidence ``D``, ``validated`` False
  (the maintainers' gear-validation note says what would validate it). Model units appear only under ``measures`` for tests and debugging.
* **Strictness** (audit 03 section 3 and 9 risk 6): inside a search an unknown bonus type raises
  :class:`ddoengine.effects.UnknownBonusType`; an engine outside the 16 gear-set cells raises
  :class:`ddoengine.gearsets.UnsupportedEngine`.
"""
from __future__ import annotations

import math
import time
from typing import Callable

from . import effects, gearsets as gs
from .gearsets import Pick, Pools, Searcher, Session, SLOTS, UnsupportedEngine, _Budget, _minor_artifacts, _with  # noqa: F401

#: Evaluation budgets by profile [D]. One evaluation is about 0.1 s of CPU (audit 03 section 4.2); the ascent of 14 slots with
#: 5 to 10 candidates each needs 150 to 300 (section 6.1).
BUDGET_PROFILES: dict[str, int] = {"quick": 150, "standard": 600, "thorough": 2000}
DEFAULT_BUDGET = "standard"
MAX_PASSES = 4                       # [D] ascent passes over the slots (the published searches use 2 to 3)
TIE = 1e-9                           # relative tolerance under which two objective values are the same rank [D]
EPS_DIR = 1e-6                       # relative tolerance for the direction of a term (dps, ehp) [D]
LEVEL_CAP_BUILD = 34                 # a build imported at this level or above is the endgame build: evaluated at ENDGAME_LEVEL [D]


def _gt(a: tuple, b: tuple) -> bool:
    """``a`` beats ``b``: the objective (criteria score S) first, the tie-break ``dps_model * sqrt(ehp)`` only when S is equal."""
    d = a[0] - b[0]
    if abs(d) > TIE * max(1.0, abs(b[0])):
        return d > 0
    return a[1] > b[1] + EPS_DIR * max(1.0, abs(b[1]))


def _same(a: tuple, b: tuple) -> bool:
    return abs(a[0] - b[0]) <= TIE * max(1.0, abs(a[0])) and abs(a[1] - b[1]) <= EPS_DIR * max(1.0, abs(a[1]), abs(b[1]))


def _round_tol(x: float) -> float:
    """``x`` rounded to the relative tolerance ``TIE`` of ``_gt`` (values closer than that sort as equal)."""
    if not x:
        return 0.0
    step = TIE * 10.0 ** math.floor(math.log10(max(1.0, abs(x))))      # one step per decade: the same grid for nearby values
    return round(x / step) * step


def _assign_ranks(rows: list, tiebreak=lambda r: r["name"] if "name" in r else r.get("item", "")) -> None:
    """Sorts ``rows`` (each with a ``J`` pair) best first and sets ``rank`` (1 = best; rows that are the same share a rank)."""
    # the objective is rounded to the tolerance of ``_gt`` before the sort (a tolerance comparator is not transitive): float-noise S does not
    # outrank a clearly better tie-break
    rows.sort(key=lambda r: (-_round_tol(r["J"][0]), -r["J"][1], tiebreak(r)))
    head = None
    rank = 0
    for k, r in enumerate(rows):
        if head is None or not _same(r["J"], head):
            rank, head = k + 1, r["J"]
        r["rank"] = rank


class OwnedParseError(ValueError):
    """The owned-items text could not be read."""


# --------------------------------------------------------------------------- inputs
def resolve_budget(budget) -> int:
    """``"quick" | "standard" | "thorough"`` or an integer number of evaluations (>= 1) -> the number of evaluations."""
    if budget is None:
        budget = DEFAULT_BUDGET
    if isinstance(budget, bool):
        raise ValueError("budget must be a profile name or a positive integer. Fix: use one of %s or an integer." % sorted(BUDGET_PROFILES))
    if isinstance(budget, int):
        if budget < 1:
            raise ValueError(f"budget {budget} is below 1 evaluation. Fix: pass a positive integer or one of {sorted(BUDGET_PROFILES)}.")
        return budget
    if isinstance(budget, str) and budget in BUDGET_PROFILES:
        return BUDGET_PROFILES[budget]
    raise ValueError(f"unknown budget {budget!r}. Fix: use one of {sorted(BUDGET_PROFILES)} or a positive integer.")


def normalize_locked(locked) -> frozenset:
    """Slot names (case-insensitive; ``Ring`` locks both rings) -> a frozenset of names of :data:`ddoengine.gearsets.SLOTS`."""
    out: set = set()
    low = {s.lower(): s for s in SLOTS}
    for x in locked or ():
        key = str(x).strip().lower()
        if key == "ring":
            out |= {"Ring1", "Ring2"}
        elif key in low:
            out.add(low[key])
        else:
            raise ValueError(f"unknown slot {x!r} to lock. Fix: use {', '.join(SLOTS)} or Ring.")
    return frozenset(out)


def parse_owned(text: str, data=None, level: int = 36) -> tuple[list[tuple[str, tuple]], list[dict]]:
    """Gear-list text -> ``([(item name, augment texts)], unresolved)``.

    Two forms: the export format (``{Item}`` lines, augments indented below, optional ``[Set]`` headers; read by
    :func:`ddoengine.gear.parse`), or one plain item name per line (``#`` starts a comment); a text without any ``{`` is read as the
    second form. An item that cannot be matched, or is ambiguous, is returned in ``unresolved`` with its reason, never dropped silently.
    """
    from . import gear
    D = gs._data(data)
    if not isinstance(text, str):
        raise OwnedParseError(f"owned items must be text, got {type(text).__name__}. Fix: pass the content of the items file.")
    if "{" not in text:
        lines = [ln.strip() for ln in text.splitlines()]
        text = "\n".join("{" + ln + "}" for ln in lines if ln and not ln.startswith("#"))
    entries = gear.parse(text)
    if not entries:
        raise OwnedParseError("no item found in the owned list. Fix: write one item name per line, or the DDO Builder export format.")
    index = gear._index_for(D)
    owned: list = []
    bad: list = []
    for e in entries:
        rec = gear._match_entry(e, index, level)
        if rec["item_name"] is None:
            bad.append({"item": e["item"], "reason": "ambiguous name" if rec["candidates"] else "not in the item data"})
            continue
        if rec["candidates"]:
            bad.append({"item": e["item"], "reason": "ambiguous name, matches " + ", ".join(rec["candidates"][:3])})
            continue
        owned.append((rec["item_name"], tuple(e["augments"])))
    return owned, bad


def _current_sets(build, D, level: int) -> tuple[dict, list]:
    """``({set name: state}, names)`` of the gear sets stored in the build. A state is ``{"slots": {slot: Pick}, "fil": (), "afil": ()}``."""
    from . import gear
    text = getattr(build, "gear_text", None) or ""
    entries = gear.parse(text) if text else []
    if not entries:
        return {}, []
    index = gear._index_for(D)
    names = gear.gear_sets(entries)
    records = [gear._match_entry(e, index, level) for e in entries]
    out: dict = {}
    for n in names:
        mine = [r for r in records if r["entry"]["slot_header"] == n and r["item_name"]]
        placed, _dropped = gear.place_items([r for r in mine if not r["candidates"]])
        fil: list = []
        afil: list = []
        for r in mine:
            fil += [f["name"] for f in r["filigrees"] if f["name"]]
            afil += [f["name"] for f in r["artifact_filigrees"] if f["name"]]
        out[n if n is not None else "(unnamed)"] = {"slots": {sl: Pick(r["item_name"], tuple(r["entry"]["augments"])) for sl, r in placed.items()},
                                                   "fil": tuple(dict.fromkeys(fil)), "afil": tuple(dict.fromkeys(afil))}
    return out, [n if n is not None else "(unnamed)" for n in names]


def pick_level(build, level) -> int:
    """The level the sets are scored at: ``level`` if given, else the endgame level for a build of level >= 34, else its own level."""
    if level is None:
        bl = int(getattr(build, "level", 0) or 0)
        level = gs.ENDGAME_LEVEL if bl >= LEVEL_CAP_BUILD else max(1, bl)
    level = int(level)
    if not 1 <= level <= gs.ENDGAME_LEVEL:
        raise ValueError(f"level {level} outside 1..{gs.ENDGAME_LEVEL}. Fix: pass a level between 1 and {gs.ENDGAME_LEVEL}.")
    return level


def make_context(build, engine: str | None, role: str | None, data=None):
    """:class:`ddoengine.gearsets.Ctx` of an imported build. ``engine`` (the user's choice) must be one of the 16 engines of
    :data:`ddoengine.gearsets.ENGINE_ROLES`; the engine detected on the build must be one of them too, else
    :class:`UnsupportedEngine` (a clear error, never a silent fallback)."""
    if engine is not None and engine not in gs.ENGINE_ROLES:
        raise UnsupportedEngine(f"engine {engine!r} has no gear-set cell. Fix: pass one of {sorted(gs.ENGINE_ROLES)}.")
    ctx = gs.make_ctx(build, role, data=data)
    if engine is not None and engine != ctx.engine:
        ctx.engine = engine
        ctx.role = role or gs.ENGINE_ROLES[engine][0]
        ctx.group = gs._role_group(ctx.role)
        # the weapon family, the implement and the Cannith baseline hands follow the engine the user chose, not the detected one
        ctx.spec = gs.complete_spec({k: ctx.spec.get(k) for k in ("main", "off", "armor")}, engine, ctx.data)
    return ctx


# --------------------------------------------------------------------------- the session (progress reporting)
class _TGSession(Session):
    """A :class:`Session` that reports progress after each exact evaluation."""

    def __init__(self, *a, progress: Callable | None = None, phase: str = "", **kw):
        super().__init__(*a, **kw)
        self.progress, self.phase, self._t0 = progress, phase, time.perf_counter()

    def measure(self, state, level):
        before = self.evals
        m = super().measure(state, level)
        if self.progress and self.evals != before:
            self.progress({"event": "eval", "phase": self.phase, "evals": self.evals, "budget": self.budget,
                           "elapsed_s": round(time.perf_counter() - self._t0, 2)})
        return m


# --------------------------------------------------------------------------- the search
class _Opt:
    """State of one Top Gear run: candidate instances per slot, the search and the rankings."""

    def __init__(self, s: _TGSession, pools: Pools, locked: frozenset, instance_of: dict, level: int):
        self.s, self.pools, self.locked, self.level = s, pools, locked, level
        self.inst = instance_of                                  # (slot, Pick) of the start state -> owned instance index
        self.cands = {sl: self._candidates(sl) for sl in SLOTS}
        self.best = None

    def _candidates(self, slot: str) -> list:
        return [(i, p, f) for i, p, f in self.pools.picks(slot)]

    # ---- evaluation ---------------------------------------------------------------------------------------------
    def J(self, state: dict) -> tuple:
        """``(S, dps_model * sqrt(ehp))`` of a state. The second term only breaks ties of the first: the leveling criteria score S
        saturates on endgame builds (two stored sets with a different model DPS can have the same S), [D]."""
        m = self.s.measure(state, self.level)
        if m.gol:
            return (-1e18, 0.0)
        return (m.J, max(m.dps, 0.0) * max(m.ehp, 0.0) ** 0.5)

    @staticmethod
    def fix_fil(D, state: dict, prev: dict) -> dict:
        """Weapon filigrees follow the main weapon (only a sentient weapon takes them) and artifact filigrees the minor artifact: they
        are dropped only when the change from ``prev`` took that weapon or artifact away."""
        fil, afil = state.get("fil", ()), state.get("afil", ())
        main, pmain = state["slots"].get("Weapon1"), prev["slots"].get("Weapon1")
        if fil and main != pmain and (main is None or main.synth or not (D.items.get(main.item) or {}).get("accepts_sentience")):
            fil = ()
        if afil and not _minor_artifacts(D, state) and _minor_artifacts(D, prev):
            afil = ()
        return {"slots": state["slots"], "fil": fil, "afil": afil}

    def used(self, assign: dict) -> dict:
        return {i: sl for sl, i in assign.items()}

    def variants(self, state: dict, assign: dict, slot: str, cand) -> list[tuple[dict, dict]]:
        """``[(state, assignment)]`` of the legal ways to put candidate instance ``cand = (i, pick, flags)`` into ``slot``."""
        D = self.s.D
        i, pick, _flags = cand
        where = self.used(assign).get(i)
        slots = dict(state["slots"])
        new_assign = dict(assign)
        prev_pick = slots.get(slot)
        prev_i = assign.get(slot)
        if where == slot:
            return []
        if where is not None:                                    # the instance is worn elsewhere: move it, the old item goes there if it fits
            if where in self.locked:
                return []
            if prev_pick is not None and prev_i is not None and any(c[0] == prev_i for c in self.cands[where]):
                slots[where], new_assign[where] = prev_pick, prev_i
            else:
                slots.pop(where, None)
                new_assign.pop(where, None)
        it = D.items.get(pick.item) or {}
        w1 = slots.get("Weapon1") if slot == "Weapon2" else None
        if w1 is not None and gs.is_two_handed(D.items.get(w1.item)):
            return []                                            # a two-hander leaves no off hand
        slots[slot], new_assign[slot] = pick, i
        if slot == "Weapon1" and gs.is_two_handed(it) and "Weapon2" in slots:
            if "Weapon2" in self.locked:
                return []                                        # the locked off hand cannot be emptied
            slots.pop("Weapon2")
            new_assign.pop("Weapon2", None)
        out = [(slots, new_assign)]
        off = self.s.ctx.spec.get("off")
        if slot == "Weapon1" and "Weapon2" not in self.locked and off and off.get("kind") == "weapon" and "Weapon2" in (it.get("slots") or ()):
            twin = next((c for c in self.cands["Weapon2"] if c[1].item == pick.item and c[0] != i and c[0] not in new_assign.values()), None)
            if twin is not None:
                s2, a2 = dict(slots), dict(new_assign)
                s2["Weapon2"], a2["Weapon2"] = twin[1], twin[0]
                out.append((s2, a2))
        res = []
        for sl, asg in out:
            r1, r2 = sl.get("Ring1"), sl.get("Ring2")
            if r1 is not None and r2 is not None and r1.item == r2.item:
                continue                                         # the same ring cannot be worn twice (as in the published-set search)
            st = {"slots": sl, "fil": state.get("fil", ()), "afil": state.get("afil", ())}
            if (it.get("minor_artifact") or any((D.items.get(p.item) or {}).get("minor_artifact") for p in sl.values())) \
                    and _minor_artifacts(D, st) > 1:
                continue                                         # one minor artifact only
            res.append((self.fix_fil(D, st, state), asg))
        return res

    def ascend(self, state: dict, assign: dict, progress) -> tuple[dict, dict, int]:
        J = self.J(state)
        passes = 0
        self.best = (state, assign, passes)          # kept up to date so a budget stop returns the best set found so far
        for p in range(MAX_PASSES):
            passes += 1
            improved = False
            for slot in SLOTS:
                if slot in self.locked:
                    continue
                for cand in self.cands[slot]:
                    for trial, asg in self.variants(state, assign, slot, cand):
                        j = self.J(trial)
                        if _gt(j, J):
                            state, assign, J, improved = trial, asg, j, True
                            self.best = (state, assign, passes)
            if progress:
                progress({"event": "pass", "phase": self.s.phase, "pass": p + 1, "improved": improved, "evals": self.s.evals})
            if not improved:
                break
        return state, assign, passes

    # ---- ranks -------------------------------------------------------------------------------------------------------
    def rank_slot(self, state: dict, assign: dict, slot: str) -> dict | None:
        """Rank of every candidate of ``slot`` swapped into ``state`` (1 = best; equal objective values share a rank)."""
        rows = []
        cur_i = assign.get(slot)
        cur_pick = state["slots"].get(slot)
        seen = set()
        for cand in self.cands[slot]:
            i, pick, flags = cand
            key = (pick.item, pick.augs)
            if key in seen:
                continue                                         # two identical instances rank as one line
            seen.add(key)
            if i == cur_i or (cur_pick is not None and pick == cur_pick):
                st = state
            else:
                vs = self.variants(state, assign, slot, cand)
                if not vs:
                    rows.append({"item": pick.item, "augments": list(pick.augs), "flags": flags, "J": None, "kept": False})
                    continue
                st = vs[0][0]
            rows.append({"item": pick.item, "augments": list(pick.augs), "flags": flags, "J": self.J(st), "kept": st is state})
        scored = [r for r in rows if r["J"] is not None]
        if not scored:
            return None
        _assign_ranks(scored)
        return {"slot": slot, "of": len(scored), "rows": scored, "not_combinable": [r["item"] for r in rows if r["J"] is None]}


def _direction(a: float, b: float) -> str:
    """Direction of b relative to a for a term: ``up`` | ``down`` | ``same``."""
    if abs(b - a) <= EPS_DIR * max(1.0, abs(a), abs(b)):
        return "same"
    return "up" if b > a else "down"


def top_gear(build, owned=None, locked=(), **kw) -> dict:
    """:func:`_top_gear` (same arguments) inside ``damage.stance_memo()``: the automatic stance trials read the build and the scenario, not the gear,
    so the candidates of one run share them (as ``leveling_score.score_levels`` does for the levels of one build)."""
    from . import damage
    with damage.stance_memo():
        return _top_gear(build, owned, locked, **kw)


def _start_set_name(gear_set, sets: dict, set_names: list):
    """Name of the gear set to start from: the first (active) one by default, else an index or a name among ``sets``."""
    if gear_set is None:
        return set_names[0] if set_names else None
    if isinstance(gear_set, int) and not isinstance(gear_set, bool) and 0 <= gear_set < len(set_names):
        return set_names[gear_set]
    if isinstance(gear_set, str) and gear_set in sets:
        return gear_set
    raise ValueError(f"gear set {gear_set!r} not found among {set_names}. Fix: pass one of those names or an index.")


def _owned_instances(owned, sets: dict, start: dict, D, L):
    """The owned instances (explicit list or every set of the build, plus what is worn): ``(instances, inst_of, unresolved)``."""
    unresolved: list = []
    if owned is None:
        explicit = list(dict.fromkeys((p.item, p.augs) for st in sets.values() for sl, p in st["slots"].items() if sl in SLOTS))
    elif isinstance(owned, str):
        explicit, unresolved = parse_owned(owned, D, L)
    else:
        explicit = [(str(n), tuple(a)) for n, a in owned]
    instances = list(explicit)
    inst_of: dict = {}
    for slot, p in start["slots"].items():
        if slot not in SLOTS:
            continue                                             # a slot outside the 14 of the profile (Quiver...) stays as worn
        key = (p.item, p.augs)
        free = [k for k, x in enumerate(instances) if x == key and k not in inst_of.values()]
        if free:
            inst_of[slot] = free[0]
        else:
            instances.append(key)
            inst_of[slot] = len(instances) - 1
    return instances, inst_of, unresolved


def _search_phase(opt, s, pools, start, inst_of, lock, augments, progress, B, D, notes):
    """Ascent (and augment search) under the budget: ``(start_J, state, assign, passes, t_search)``; appends to ``notes``."""
    t0 = time.perf_counter()
    s.cap = B
    try:
        start_J = opt.J(start)
    except _Budget:
        raise ValueError("budget below one evaluation. Fix: pass a larger budget.") from None
    state, assign, passes = start, dict(inst_of), 0
    try:
        state, assign, passes = opt.ascend(start, dict(inst_of), progress)
        if augments == "search":
            s.phase = "augments"
            sr = Searcher(s, pools)
            sr.locked = lock
            sr.cur = state
            try:
                state = opt.fix_fil(D, sr.augment_phase(state), state)
            except _Budget:
                state = opt.fix_fil(D, sr.cur or state, state)
                raise
    except _Budget:
        if augments != "search" or s.phase != "augments":
            state, assign, passes = opt.best         # the ascent was cut: keep what it had found
        notes.append("budget_exhausted: the search stopped at the evaluation budget, the proposal is the best set found so far")
    t_search = time.perf_counter() - t0
    return start_J, state, assign, passes, t_search


def _rank_phase(opt, s, sets, state, assign, lock, start, start_name, L):
    """Ranks (extra evaluations, reported separately): ``(best_J, slot_ranks, set_rows, cur_row, m_start, m_best, t_rank)``."""
    t1 = time.perf_counter()
    s.phase = "ranks"
    s.cap = 10 ** 9
    best_J = opt.J(state)
    slot_ranks = []
    for slot in SLOTS:
        if slot in lock:
            continue
        row = opt.rank_slot(state, assign, slot)
        if row and row["of"] > 1:
            slot_ranks.append(row)
    set_rows = []
    for n, st in sets.items():
        set_rows.append({"name": n, "J": opt.J(st), "kind": "own"})
    set_rows.append({"name": "proposal", "J": best_J, "kind": "proposal"})
    cur_row = next((r for r in set_rows if r["name"] == start_name), None)
    _assign_ranks(set_rows, tiebreak=lambda r: (r["kind"] != "proposal", r["name"]))
    m_start, m_best = s.measure(start, L), s.measure(state, L)
    t_rank = time.perf_counter() - t1
    return best_J, slot_ranks, set_rows, cur_row, m_start, m_best, t_rank


def _changes_and_flags(start: dict, state: dict, opt):
    """Slot changes from ``start`` to ``state`` and the policy flags of each proposed pick."""
    changes = []
    for slot in SLOTS:
        a, b = start["slots"].get(slot), state["slots"].get(slot)
        if a != b:
            changes.append({"slot": slot, "from": a.item if a else None, "from_augments": list(a.augs) if a else [],
                            "to": b.item if b else None, "to_augments": list(b.augs) if b else []})
    flags_of = {}
    for slot, p in state["slots"].items():
        for c in opt.cands.get(slot, ()):
            if c[1] == p:
                flags_of[slot] = list(c[2])
                break
    return changes, flags_of


def _top_gear(build, owned=None, locked=(), *, level: int | None = None, gear_set=None, budget=DEFAULT_BUDGET, engine: str | None = None,
              role: str | None = None, allow_type_change: bool = False, augments: str = "fixed", progress: Callable | None = None,
              data=None, ctx=None) -> dict:
    """Top Gear of ``build`` among the ``owned`` items; see the module docstring.

    ``owned``: ``None`` (items of every gear set of the build), gear-list text, or ``[(name, augment texts)]``. ``locked``: slot names
    to keep as worn. ``level``: see :func:`pick_level`. ``gear_set``: name or index of the set to start from (default: the first, the
    active one of the file). ``budget``: :func:`resolve_budget`. ``engine`` / ``role``: the user's choice (the engine must be one of the
    16 of :data:`ddoengine.gearsets.ENGINE_ROLES`). ``augments``: ``"fixed"`` (the augments listed with each item) or ``"search"``
    (the engine also chooses augments on unlocked slots, with the budget left). ``progress``: callback receiving event dicts.
    Raises :class:`UnsupportedEngine`, :class:`ddoengine.effects.UnknownBonusType`, ``ValueError`` (message ends with ``Fix:``).
    """
    if augments not in ("fixed", "search"):
        raise ValueError(f"augments {augments!r} unknown. Fix: use 'fixed' or 'search'.")
    B = resolve_budget(budget)
    lock = normalize_locked(locked)
    t_start = time.perf_counter()
    D = gs._data(data)
    L = pick_level(build, level)
    if ctx is None:
        ctx = make_context(build, engine, role, D)
    sets, set_names = _current_sets(build, D, L)
    start_name = _start_set_name(gear_set, sets, set_names)
    start = dict(sets[start_name]) if start_name is not None else {"slots": {}, "fil": (), "afil": ()}
    start["slots"] = dict(start["slots"])
    # ---- the owned instances: explicit list (or every set of the build), plus what is worn
    instances, inst_of, unresolved = _owned_instances(owned, sets, start, D, L)
    s = _TGSession(ctx, (L, L), endgame=(L == gs.ENDGAME_LEVEL), budget=B, progress=progress, phase="search")
    s.set_baseline()
    pools = Pools(s, instances, allow_type_change=allow_type_change)
    opt = _Opt(s, pools, lock, inst_of, L)
    # the worn item of a slot is always a candidate for its own slot, even if the policy rejects it for another reason
    for slot, p in start["slots"].items():
        if slot in SLOTS and not any(c[0] == inst_of[slot] for c in opt.cands[slot]):
            opt.cands[slot].append((inst_of[slot], p, ["worn_outside_policy"]))
    t_load = time.perf_counter() - t_start
    notes: list[str] = []
    with effects.strict_bonus_types():
        start_J, state, assign, passes, t_search = _search_phase(opt, s, pools, start, inst_of, lock, augments, progress, B, D, notes)
        best_J, slot_ranks, set_rows, cur_row, m_start, m_best, t_rank = _rank_phase(
            opt, s, sets, state, assign, lock, start, start_name, L)
    changes, flags_of = _changes_and_flags(start, state, opt)
    total = time.perf_counter() - t_start
    return {
        "engine": ctx.engine, "role": ctx.role, "level": L, "endgame": L == gs.ENDGAME_LEVEL, "start_set": start_name,
        "locked": sorted(lock), "budget": B, "evals": s.evals, "passes": passes, "augments": augments,
        "proposal": {s_: {"item": p.item, "augments": list(p.augs)} for s_, p in state["slots"].items()},
        "start": {s_: {"item": p.item, "augments": list(p.augs)} for s_, p in start["slots"].items()},
        "changes": changes, "flags": flags_of,
        "better_than_start": _gt(best_J, start_J),
        "terms": {"dps_model": _direction(m_start.dps, m_best.dps), "ehp": _direction(m_start.ehp, m_best.ehp)},
        "slot_ranks": slot_ranks, "set_ranks": set_rows,
        "candidates": {sl: len(opt.cands[sl]) for sl in SLOTS if opt.cands[sl]},
        "rejected": pools.owned_classes()["rejected"], "unresolved": unresolved,
        "policy": dict(gs.OWNED_POLICY), "notes": notes,
        "measures": {"unit": "model units, for tests only, never displayed: S (leveling criteria score) and the tie-break dps_model*sqrt(ehp)",
                     "start": start_J[0], "proposal": best_J[0], "start_tiebreak": start_J[1], "proposal_tiebreak": best_J[1],
                     "current_set": cur_row["J"][0] if cur_row else None},
        "timing": {"load_s": round(t_load, 3), "search_s": round(t_search, 3), "rank_s": round(t_rank, 3), "total_s": round(total, 3),
                   "evals_total": s.evals, "evals_search_budget": B,
                   "per_eval_s": round((t_search + t_rank) / max(1, s.evals), 4)},
    }
