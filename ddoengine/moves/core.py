"""Types, context and shared helpers of the moves: ``Prov`` / ``Candidate``, ``MoveContext`` / ``make_context``, the tree and
feat helpers every operator uses, and the provenance bookkeeping (``components``, ``current_records``, ``_reconcile``).
Depends on ``constants`` and the engine modules; imports nothing else of this package."""
from __future__ import annotations

import collections
import dataclasses
import pickle
import time

from dataclasses import dataclass, field

from .. import catalog, gear, legal, objectives

from .constants import CHECK_MEMO_MAX, FEAT_FLOOR_WEIGHT, DEFAULT_WEIGHTS, SINGLETON_COMPONENTS, MoveError

@dataclass(frozen=True)
class Prov:
    """One provenance record (design section 8). ``component`` is race / alignment / class_split / stats / feat / tree /
    destiny / gear / filigrees / stances; ``subject`` names it (``feat``: ``Name@level``, ``gear``: the slot);
    ``origin`` is ``kb:<id8> | template:<name> | screened:<op> | improvised:<op> | repair:<code> | intent | seed:<id8>``;
    ``op`` is ``seed | mutate:<operator> | crossover:<kind> | transplant | cold | repair``."""
    component: str
    subject: str
    origin: str
    op: str
    parents: tuple = ()
    detail: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return component_key(self.component, self.subject)

    def to_dict(self) -> dict:
        return {"component": self.component, "subject": self.subject, "origin": self.origin, "op": self.op,
                "parents": list(self.parents), "detail": dict(self.detail)}


def component_key(component: str, subject: str) -> str:
    """``race`` for singleton components, ``feat:Name@level`` / ``tree:Name`` / ``gear:Slot`` otherwise."""
    return component if component in SINGLETON_COMPONENTS else f"{component}:{subject}"


@dataclass(frozen=True)
class Candidate:
    """A build with its gear and provenance. ``build.gear_text == gear.text()`` always; never mutated."""
    build: object
    gear: object
    prov: tuple
    fp: str

    def with_gear(self, plan) -> "Candidate":
        """Same build with another ``GearPlan`` (keeps ``build.gear_text`` in sync, recomputes the fingerprint)."""
        b = dataclasses.replace(self.build, gear_text=plan.text())
        return Candidate(b, plan, self.prov, objectives.fingerprint(b))

    def with_stats(self, base_stats, ability_level_ups) -> "Candidate":
        """Same build with other creation scores and level-up raises (recomputes the fingerprint)."""
        b = dataclasses.replace(self.build, base_stats=base_stats, ability_level_ups=ability_level_ups)
        return Candidate(b, self.gear, self.prov, objectives.fingerprint(b))


def make_candidate(build, plan, prov=()) -> Candidate:
    """Candidate whose ``build.gear_text`` is the canonical text of ``plan``."""
    b = build if build.gear_text == plan.text() else dataclasses.replace(build, gear_text=plan.text())
    return Candidate(b, plan, tuple(prov), objectives.fingerprint(b))


def _judged(build):
    """``build`` as the objective judges it: without the loader warnings. ``objectives._canonical`` (``_slim``) drops them, and legality reads
    one of them (``legal._approx_feats``: a feat the loader matched approximately, a data gap, is a warning for ``feat.dupes``). A KB seed
    with "Epic Spell Focus: Necromancy" loaded as a second "Spell Focus: Necromancy" passed ``ctx.check`` and was infeasible at every
    evaluation, so no move repaired it (round 4, found by the negative control of warlock-eb)."""
    return dataclasses.replace(build, warnings=[]) if getattr(build, "warnings", None) else build


class MoveContext:
    """Everything the operators share: data, intent, access, pools, legal index, operator weights, counters.

    ``stats`` counts attempts per operator and outcomes (``illegal_after_repair`` is the design's counter); ``timing``
    accumulates seconds per operator. ``screened`` is reserved for ``catalog.screen`` priors (not implemented upstream).
    """

    def __init__(self, intent, access, seeds, data=None):
        self.data = data if data is not None else gear._load_data(None)
        self.intent = intent
        self.access = access
        self.engine = getattr(intent, "engine", None) or (intent.get("engine") if isinstance(intent, dict) else None)
        if not self.engine:
            raise MoveError("the intent has no engine. Fix: pass an objectives.Intent with an engine.")
        self.catalog_pools = catalog.pools(self.engine, intent)
        self.legal_index = legal.index(self.data)
        self.weights = dict(DEFAULT_WEIGHTS)
        self.screened = None
        self.seeds = {s["id"]: s for s in (seeds or [])}
        self.stats = collections.Counter()
        self.timing = collections.defaultdict(float)
        self.ap = None
        self._feat_w: dict = {}
        self._demand: dict | None = None
        self._tree_kind: dict = {}
        self._gear_ok: dict = {}
        self._owned: dict = {}
        self._feat_gated: dict = {}
        self._empties: dict = {}
        self._check_memo: dict = {}         # (detail, pickled judged build) -> pickled legal.check report (engine loop 31); see check()
        self._check_memo_for = (None, None)  # the (access, data) the memo was filled for: another one empties it
        self._idx_gear = None
        self._related: list | None = None
        self.fresh: set = set()
        self.defer_fill = False             # True while mutate_ex chains operators: the final repair fills the unspent points once
        self.fill_score = None              # optional score(build) -> float for fill_unspent (generate may reuse its memoised evaluate)
        self._fill_none: set = set()        # (fingerprint, feats) known to have nothing to buy
        self.max_ml: int | None = None      # round 7: item-level ceiling of every gear operator (None = the level cap 36); set it for a level-L search (rule W: the band's lo)
        self.fit_gear_seeds = True          # seed_candidate runs fit_gear on a seed that conform stripped and that is not feasible
        self.seeding = False                # True inside seed_candidate: the scored feat fill remembers its gains per slot type for the next seeds
        self._feat_mem: dict = {}           # slot type -> {feat: gain measured by the last scored fill of a seed}
        self.fill_gain: dict = {}           # purchase key -> gain of the tier-1 objective, measured once by the seed fills and reused by the search
        self._fill_out: dict = {}           # (fingerprint, feats, scored) -> (source provenance, candidate, log, rows) of a fill that bought something
        self._filling = False               # re-entrancy guard: the final fill commits through _commit
        self._blocked: dict = {}            # gear text -> feats of the style chains the gear never uses (B7)
        self.gear_tolerated: set = set()
        self.draws = collections.Counter()
        self.last_ops: list = []
        get = (lambda n, d=None: intent.get(n, d)) if isinstance(intent, dict) else (lambda n, d=None: getattr(intent, n, d))
        self.must_classes = tuple(get("must_classes", ()) or ())
        self.fixed_alignment = get("alignment", None)
        base = next((s["build"] for s in (seeds or []) if s.get("build") is not None), None)
        if base is not None:
            self.ap = self.numbers(base)

    # -- numbers -----------------------------------------------------------------------
    def numbers(self, build) -> dict:
        """AP / DP budgets the access gives (they depend on past lives and tomes only, not on the race)."""
        b = legal.check(build, self.data, self.access, detail="fast")["budgets"]
        return {"heroic": b["ap"]["heroic"]["avail"], "racial": b["ap"]["racial"]["avail"],
                "universal": b["ap"]["universal"]["avail"], "dp": b["dp"]["avail"]}

    @property
    def index(self):
        return self.legal_index

    def kind(self, tree: str) -> str:
        """Tree kind from the cache: class | racial | universal | destiny | reaper."""
        k = self._tree_kind.get(tree)
        if k is None:
            k = (self.data.trees.get(tree) or {}).get("kind") or "class"
            self._tree_kind[tree] = k
        return k

    def items(self, tree: str) -> dict:
        return self.legal_index.items_by_tree.get(tree, {})

    def check(self, build, detail: str = "fast") -> dict:
        """``legal.check`` of ``build`` as the objective judges it. A repeated build (a repair re-checks the child its commit has just checked,
        a fill re-reads its parent's empty slots) is answered from a memo keyed on the full inputs: the pickled build (every field, the loader
        warnings dropped as ``_judged`` does), the detail, the access and the data of this context. The report is stored pickled and every hit
        loads a fresh copy, so no caller can see or change another's report (it holds dicts, lists, strings, numbers and one tuple: the copy
        is exact). An unpicklable build or report is checked without the memo. Same report as the unmemoised call, engine loop 31."""
        t = time.perf_counter()
        judged = _judged(build)
        if self._check_memo_for[0] is not self.access or self._check_memo_for[1] is not self.data:
            self._check_memo.clear()
            self._check_memo_for = (self.access, self.data)
        try:
            key = (detail, pickle.dumps(judged, 4))
        except Exception:                          # noqa: BLE001 - not picklable: no memo, the answer is the plain call
            key = None
        blob = self._check_memo.get(key) if key is not None else None
        if blob is not None:
            r = pickle.loads(blob)
        else:
            r = legal.check(judged, self.data, self.access, detail=detail)
            if key is not None:
                try:
                    blob = pickle.dumps(r, 4)
                except Exception:                  # noqa: BLE001 - an unpicklable report is not stored
                    blob = None
                if blob is not None:
                    if len(self._check_memo) >= CHECK_MEMO_MAX:
                        del self._check_memo[next(iter(self._check_memo))]          # oldest entry out (insertion order)
                    self._check_memo[key] = blob
        self.timing["check"] += time.perf_counter() - t
        self.stats["checks"] += 1
        return r

    def feat_weight(self, name: str, slot_type: str | None) -> float:
        """Priority of a feat in a slot type: 0.4 uniform floor + 0.6 x relative KB frequency (D21, level D)."""
        w = self._feat_w.get(slot_type)
        if w is None:
            try:
                w = catalog.feat_weights(self.engine, slot_type, self.intent) if slot_type else {}
            except Exception:                                # noqa: BLE001 - a missing KB weight table means no weights, never a failed move
                w = {}
            self._feat_w[slot_type] = w
        return float(w.get(name, FEAT_FLOOR_WEIGHT))

    def demanded(self) -> dict:
        """``{feat name: [(tree, internal)]}``: enhancement elements whose requirements name the feat (all-block or selection)."""
        if self._demand is None:
            out: dict = collections.defaultdict(list)
            for tn in sorted(self.legal_index.items_by_tree):
                for inn, it in sorted(self.legal_index.items_by_tree[tn].items()):
                    blocks = [it.get("requirements")] + [s.get("requirements") for s in it.get("selections", []) or []]
                    seen = set()
                    for blk in blocks:
                        for r in (blk or {}).get("all", []):
                            if r.get("type") == "Feat":
                                for f in r.get("item") or []:
                                    if f not in seen:
                                        seen.add(f)
                                        out[f].append((tn, inn))
            self._demand = dict(out)
        return self._demand

    def gear_index(self):
        if self._idx_gear is None:
            self._idx_gear = gear._index_for(self.data).with_guess(None)
        return self._idx_gear


def make_context(intent, access, seeds, data=None) -> MoveContext:
    """Build the shared :class:`MoveContext` (cheap after ``cache.load`` and ``catalog.build_catalog``)."""
    return MoveContext(intent, access, seeds, data)


def _pick(rng, items, weights):
    """Weighted choice over a list (deterministic: one ``rng.random()`` call); ``None`` when empty."""
    if not items:
        return None
    tot = float(sum(weights))
    if tot <= 0:
        return items[int(rng.random() * len(items)) % len(items)]
    x = rng.random() * tot
    acc = 0.0
    for it, w in zip(items, weights):
        acc += w
        if x < acc:
            return it
    return items[-1]


def _class_at(build, level: int) -> str:
    """Class label of a feat entry at a character level (``Epic`` / ``Legendary`` above 20, like the KB)."""
    if level <= 20:
        cbl = build.classes_by_level or []
        return cbl[level - 1] if 0 < level <= len(cbl) else (cbl[-1] if cbl else "")
    return "Epic" if level <= 30 else "Legendary"


def _feat_entry(build, level: int, name: str, slot: str | None) -> dict:
    return {"level": int(level), "name": name, "slot": slot, "class": _class_at(build, int(level))}


def _sorted_feats(feats: list) -> list:
    return sorted(feats, key=lambda f: (int(f.get("level") or 0), str(f.get("slot") or ""), str(f.get("name"))))


def _tree_group(ctx, tree: str) -> str:
    return "destinies" if ctx.kind(tree) == "destiny" else "enhancements"


def _tree_entries(build, tree: str, ctx) -> list:
    return [e for e in getattr(build, _tree_group(ctx, tree)) if e.get("tree") == tree]


def _drop_tree(build, tree: str, ctx):
    g = _tree_group(ctx, tree)
    return dataclasses.replace(build, **{g: [e for e in getattr(build, g) if e.get("tree") != tree]})


def _put_tree(build, tree: str, entries: list, ctx):
    g = _tree_group(ctx, tree)
    out, done = [], False
    for e in getattr(build, g):
        if e.get("tree") == tree:
            if not done:
                out.extend(entries)
                done = True
        else:
            out.append(e)
    if not done:
        out.extend(entries)
    return dataclasses.replace(build, **{g: out})


def _tree_ap(entries) -> int:
    return sum(int(e.get("ap") or 0) for e in entries)


def _trees_of(build, group: str, ctx) -> dict:
    """``{tree: [entries]}`` in first-appearance order, entries with AP only."""
    out: dict = {}
    for e in getattr(build, group):
        if e.get("unresolved"):
            continue
        out.setdefault(e.get("tree"), []).append(e)
    return out


def _spent_kinds(build, ctx) -> collections.Counter:
    sp = collections.Counter()
    for e in build.enhancements:
        sp[ctx.kind(e.get("tree"))] += int(e.get("ap") or 0)
    sp["destiny"] = sum(int(e.get("ap") or 0) for e in build.destinies)
    return sp


def _ap_total(cl: int, un: int, ra: int, ap: dict) -> int:
    """Heroic AP needed: class + overflow of universal and racial beyond their tomes / past lives (same formula as legal)."""
    return cl + max(0, un - ap["universal"]) + max(0, ra - ap["racial"])


def _tree_cap(base, tree: str, ctx) -> int:
    """Largest AP (DP for destinies) the tree may hold given everything else already in ``base``."""
    ap = ctx.ap
    kind = ctx.kind(tree)
    sp = _spent_kinds(base, ctx)
    if kind == "destiny":
        return max(0, ap["dp"] - sp["destiny"])
    if kind == "reaper":
        return 0
    cl, un, ra = sp["class"], sp["universal"], sp["racial"]
    t = 0
    while t < 120:
        tot = _ap_total(cl + (t + 1 if kind == "class" else 0), un + (t + 1 if kind == "universal" else 0),
                        ra + (t + 1 if kind == "racial" else 0), ap)
        if tot > ap["heroic"]:
            break
        t += 1
    return t


def _min_spent(items: dict, internal, selection) -> int:
    """AP a tree element needs spent before it opens, under its chosen selection (``legal._item_min_spent``); 0 for an unknown element."""
    it = items.get(internal)
    return legal.legal_index._item_min_spent(it, selection) if it else 0


def _wishes(entries, tree: str, ctx) -> list:
    """Wishlist ``[(internal, ranks, selection)]`` of tree entries ordered by (min_spent, tier, internal)."""
    items = ctx.items(tree)
    rows = []
    for e in entries:
        if e.get("unresolved"):
            continue
        it = items.get(e.get("internal")) or {}
        rows.append((_min_spent(items, e.get("internal"), e.get("selection")), int(it.get("tier") or e.get("tier") or 0), str(e.get("internal")),
                     int(e.get("ranks") or 1), e.get("selection")))
    rows.sort(key=lambda r: (r[0], r[1], r[2], str(r[4])))
    return [(r[2], r[3], r[4]) for r in rows]


def _rebuild(build, tree: str, wishes: list, ctx, budget: int | None = None, filler=None):
    """Rebuild one tree from a wishlist with ``legal.fill_tree`` inside the budget the rest of the build leaves.

    Returns ``(new build, fill_tree result)``; the tree is replaced in place (or appended), the other trees are untouched.
    """
    base = _drop_tree(build, tree, ctx)
    cap = _tree_cap(base, tree, ctx)
    if budget is not None:
        cap = min(cap, int(budget))
    te = legal.taken_elsewhere(base, tree, ctx.data)
    res = legal.fill_tree(base, tree, wishes, cap, taken_elsewhere=te, filler_priority=filler, access=ctx.access, data=ctx.data)
    return _put_tree(base, tree, res["entries"], ctx), res


def _is_core(internal: str) -> bool:
    return "Core" in str(internal or "")


def _kb_origin(ctx, ids, op: str) -> str:
    """``kb:<first supporting id>`` when the choice has KB support, else ``improvised:<op>``."""
    if ids:
        return "kb:" + sorted(ids)[0]
    return "improvised:" + op


def _rec(component, subject, origin, op, parents=(), **detail) -> Prov:
    return Prov(component, str(subject), origin, op, tuple(parents), dict(detail))


def _parent_ids(cand) -> tuple:
    """Distinct KB ids that the candidate's records come from (``kb:`` and ``seed:`` origins), sorted."""
    ids = {p.origin for p in cand.prov if p.origin.startswith(("kb:", "seed:"))}
    return tuple(sorted(ids))[:4]


def components(build, plan=None, ctx=None) -> list[tuple[str, str]]:
    """The components of a build that need a provenance record: ``[(component, subject)]``."""
    out = [("race", build.race or ""), ("alignment", build.alignment or ""),
           ("class_split", "/".join(f"{c} {n}" for c, n in sorted((build.class_levels or {}).items()))), ("stats", "stats")]
    out += [("feat", f"{f.get('name')}@{int(f.get('level') or 0)}") for f in _sorted_feats(list(build.feats or []))]
    seen = set()
    for e in build.enhancements or []:
        t = e.get("tree")
        if t not in seen and int(e.get("ap") or 0) > 0:
            seen.add(t)
            out.append(("tree", t))
    seen = set()
    for e in build.destinies or []:
        t = e.get("tree")
        if t not in seen and int(e.get("ap") or 0) > 0:
            seen.add(t)
            out.append(("destiny", t))
    if plan is not None:
        out += [("gear", e.slot) for e in plan.ordered_slots()]
        if plan.filigrees or plan.artifact_filigrees:
            out.append(("filigrees", "filigrees"))
    if build.stances:
        out.append(("stances", "stances"))
    return out


def current_records(prov) -> dict:
    """Latest record per component key."""
    cur: dict = {}
    for p in prov:
        cur[p.key] = p
    return cur


def coverage(cand) -> dict:
    """``{"missing": [component keys without a record], "n": components, "covered": share}``."""
    cur = current_records(cand.prov)
    keys = [component_key(c, s) for c, s in components(cand.build, cand.gear)]
    missing = [k for k in keys if k not in cur]
    return {"missing": missing, "n": len(keys), "covered": 1.0 - len(missing) / max(1, len(keys))}


def improvised_components(cand) -> list[Prov]:
    """Current records whose origin starts with ``improvised:`` (the quarantine set of design 7.2)."""
    keys = {component_key(c, s) for c, s in components(cand.build, cand.gear)}
    return [p for k, p in sorted(current_records(cand.prov).items()) if k in keys and p.origin.startswith("improvised:")]


def _compact(prov) -> tuple:
    """Keep the latest record per component key (provenance stays bounded across long chains of moves)."""
    cur = current_records(prov)
    return tuple(cur[k] for k in sorted(cur))


def _rehome(src_prov, out: Candidate, cand: Candidate, ctx, op: str) -> Candidate:
    """A memoised result ``out``, computed for a candidate that carried ``src_prov``, handed to ``cand``, a candidate of the same build with its
    own provenance: the memo is keyed by the build fingerprint, so ``out`` may carry another path's origins. The same provenance (or a result
    that is the build itself) gives ``out`` (or ``cand``) back; otherwise the records the computation added are replayed on ``cand.prov``."""
    if tuple(cand.prov) == tuple(src_prov):
        return out
    if out.fp == cand.fp:
        return cand
    src = list(src_prov)
    new = tuple(p for p in out.prov if p not in src)
    return _reconcile(cand.prov, Candidate(out.build, cand.gear, _compact(tuple(cand.prov) + new), out.fp), ctx, op)


def _reconcile(parent_prov, cand, ctx, op: str) -> Candidate:
    """Add a record for every component of ``cand`` that has none (re-placed feats, refilled trees, new stats).

    A feat that merely moved level inherits the origin of the same feat name; everything else is attributed to the
    repair step that must have produced it (``repair:reschedule`` / ``repair:refill``), so coverage is always 100%.
    """
    cur = current_records(cand.prov)
    by_feat = {}
    for p in cand.prov:
        if p.component == "feat":
            by_feat[p.subject.rsplit("@", 1)[0]] = p
    new = []
    for comp, subj in components(cand.build, cand.gear):
        k = component_key(comp, subj)
        if k in cur:
            continue
        if comp == "feat":
            name = subj.rsplit("@", 1)[0]
            src = by_feat.get(name)
            if src is not None:
                new.append(Prov("feat", subj, src.origin, src.op, src.parents, dict(src.detail, moved=True)))
                continue
            new.append(Prov("feat", subj, "repair:feat.slot_empty", "repair", (), {"added": True}))
        elif comp in ("tree", "destiny"):
            new.append(Prov(comp, subj, "repair:refill", "repair", (), {}))
        elif comp == "gear":
            new.append(Prov("gear", subj, "repair:gear", "repair", (), {}))
        else:
            old = cur.get(comp) or next((p for p in reversed(cand.prov) if p.component == comp), None)
            if old is not None:
                new.append(Prov(comp, subj, old.origin, old.op, old.parents, dict(old.detail)))
            else:
                new.append(Prov(comp, subj, "repair:reschedule", "repair", (), {}))
    return Candidate(cand.build, cand.gear, _compact(tuple(cand.prov) + tuple(new)), cand.fp)
