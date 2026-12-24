"""Snapshot of a build at level L, derived nested AP purchase order, three-pool budgets (solo-leveling QoL v1, work item W-A).

Design: ``src#maint-leveling-qol`` sections 3.2 and 3.3. Notes, measurements and the edits asked from later waves:
``src#maint-notes-leveling-snapshot``. Nothing here edits another module: the legality checker is called as a library.

What it does
------------
* :func:`snapshot` returns the build as it is at level ``L``: class order cut to the first ``min(L, 20)`` levels, feats whose slot
  level is at most ``L``, skills grid cut, ability raises at most ``L`` (the engine already does that one), enhancements and destinies
  from a nested purchase order (never the final set), reaper only at 36, the gear of a policy (:mod:`leveling_gear`).
* :func:`purchase_order` derives that order by list scheduling over levels with ``legal.purchasable`` (legal by construction), with
  THREE pools: heroic (4 AP per level, 80 at 20: class trees plus whatever the racial and universal pools do not cover), racial
  (past-life and tome AP, racial tree only), universal (tome AP, universal trees only), plus destiny points from level 20.
  The order is a plausible rule-derived path, not a play log (evidence D); snapshots are nested prefixes (no respec).
* Round 7: the snapshot pins the engine (:func:`engine_of`, detected once on the build's own final gear and feats, never on the
  candidate gear: audit-gear-sets 6.2 measured melee-twf flipping to melee-swf with one weapon) and :meth:`Snapshot.compute` writes
  it, with ``missing_weapon: "plain"``, into the scenario (the ``P_leveling`` keys of design 5.2); the ``kit`` gear policy is accepted.
* :func:`budgets_at` and :func:`check_snapshot` are the level-L budgets that ``legal.check`` does not have (it uses the level-36
  constants 80 AP and 76 DP): see the W-F edit list in the NOTES file.

``Intent`` / ``LevelingSpec`` (``ddoengine/leveling.py``, wave Q2) is not imported: ``spec`` is any object (or dict) with the optional
attributes ``life`` (``first`` | ``tr`` | ``seed``), ``gear`` (``none`` | ``cannith`` | ``own``), ``content`` and ``order``.

Every constant carries ``# [E|M|C|D] source, date``.
"""
from __future__ import annotations

import collections
import copy
import dataclasses
import json
from typing import Any

HEROIC_AP_PER_LEVEL = 4        # [E] 4 AP at the end of each heroic level, 80 at 20 (src#maint-validite B1; ddowiki Enhancements); timing of the last 4 unresolved (D)
HEROIC_LEVELS = 20             # [E] heroic cap
DP_PER_EPIC_LEVEL = 4          # [M] 4 destiny points per epic / legendary level (src#maint-mecaniques 2.3, wiki rule not re-read)
DP_AT_36_WIKI = 64             # [M] 4 x 16 epic and legendary levels, same source; legal.py budgets 76 + bonus (open question Q2 of the generator)
DP_LEGAL_BASE = 76             # [M] legal.py base destiny budget at 36 (open question Q2, 76 vs the wiki 64); bonuses above it are owned from level 20 (reviewer finding R6-2, 2026-11-13)
DESTINY_FIRST_LEVEL = 20       # [E] destiny trees open at level 20 (cache item gates Level 20..32)
SNAPSHOT_LEVELS = tuple(range(1, 37))   # [E] level cap 36 (Update 81.4)
LIVES = ("first", "tr", "seed")         # [D] design 2.1 (`iconic` is refused in v1: legal.py cannot express it, see NOTES)
FIRST_LIFE_POINT_BUY = 28      # [E] legal.Access.first_life (point buy 28), Builder rule
ORDER_CACHE_MAX = 64           # [D] bounded memo of derived orders (one order is 0.1 to 0.3 s)
PRIORITIES = ("static",)       # [D] v1: `static`; `ablation` and `greedy` are the open follow-ups of design 3.3 (callables accepted)
TREE_FIRST = "first:"          # [D] step 3 (2026-12-06): priority "first:<tree>" = that tree's wished elements before the static key, the respec layouts of
                               # leveling_score layout="respec" (one candidate layout per heroic tree)


DEFER = "\x1edefer\x1e"         # [D] step 3: "<priority>" + DEFER + keys joined by "\x1f" (each "tree\tinternal\tselection"): those wished elements go
                               # after every other one (the respec deferral search of leveling_score)


def defer_priority(base: str, keys) -> str:
    """Priority name: ``base`` (``static`` or ``first:<tree>``) with the wished elements ``keys`` ((tree, internal, selection), ...) deferred last."""
    ks = sorted({"\t".join((str(t), str(i), str(s or ""))) for t, i, s in keys})
    return base if not ks else base + DEFER + "\x1f".join(ks)


def _split_priority(priority: str) -> tuple:
    base, _, rest = priority.partition(DEFER)
    deferred = set()
    for k in (rest.split("\x1f") if rest else ()):
        t, i, s = k.split("\t")
        deferred.add((t, i, s or None))
    return base, deferred


def _known_priority(priority) -> bool:
    if not isinstance(priority, str):
        return True
    base, _ = _split_priority(priority)
    return base in PRIORITIES or (base.startswith(TREE_FIRST) and len(base) > len(TREE_FIRST))


def order_of(build, priority="static", life: str | None = None, data=None) -> "Order":
    """The order :func:`snapshot` derives for ``build`` with ``priority`` and ``life`` (same access, same prepared build), memoised by :func:`order_for`."""
    D = _data(data)
    lf = life_of(build, None, life)
    acc = access_for(build, lf, D)
    return order_for(prepare_build(build, lf, acc, D), acc, priority, data=D)


def respec_priorities(build) -> list:
    """The candidate layouts of a respec at level L: ``static`` plus ``first:<tree>`` for every class or universal tree the final build spends AP in
    (sorted). A player who resets his enhancements at L lays them out again; the leveling score keeps the best candidate (``leveling_score``,
    ``layout="respec"``). Racial trees are left out: their own pool pays them first in every layout."""
    D = _data()
    trees = sorted({str(e.get("tree")) for e in (build.enhancements or []) if e.get("tree") in D.trees
                    and D.trees[e.get("tree")].get("kind") in ("class", "universal")})
    return ["static"] + [TREE_FIRST + t for t in trees]

_ORDER_CACHE: "collections.OrderedDict[tuple, Order]" = collections.OrderedDict()


# --------------------------------------------------------------------------- helpers

def _data(data=None):
    if data is not None:
        return data
    from . import cache
    return cache.load()


def _spec_get(spec, name: str, default=None):
    if spec is None:
        return default
    if isinstance(spec, dict):
        return spec.get(name, default)
    return getattr(spec, name, default)


def heroic_ap(level: int) -> int:
    """Heroic AP available at ``level``: ``4 * min(level, 20)``."""
    return HEROIC_AP_PER_LEVEL * min(max(int(level), 0), HEROIC_LEVELS)


def dp_available(level: int, dp_total: int) -> int:
    """Destiny points available at ``level`` given the level-36 total ``dp_total`` (legal's ``76 + bonus``). [D]
    Nothing before level 20; then 4 per epic level plus every bonus above legal.py's 76 (tomes, Epic past lives); a first life
    therefore has 0 at level 20. The 12 points by which legal.py's 76 exceeds the wiki's 64 (open question Q2) are only released at level
    36, so that ``dp_available(36, T) == T`` and the identity snapshot at 36 keeps every destiny AP of the original."""
    if level < DESTINY_FIRST_LEVEL:
        return 0
    if level >= SNAPSHOT_LEVELS[-1]:
        return max(0, int(dp_total))
    bonus = max(0, int(dp_total) - DP_LEGAL_BASE)     # tomes, Epic past lives: owned from level 20
    return max(0, min(int(dp_total), DP_PER_EPIC_LEVEL * (int(level) - DESTINY_FIRST_LEVEL) + bonus))


_ENGINE_MEMO: "collections.OrderedDict[tuple, tuple]" = collections.OrderedDict()
ENGINE_MEMO_MAX = 256          # [D] bounded memo of detected engines (one detection is a P0 sheet, 30-40 ms)


def engine_of(build, data=None, *, engine: str | None = None) -> str | None:
    """The engine a build is pinned to in every level snapshot (round 7, audit-gear-sets 6.2).

    ``engine`` (explicit override, validated against ``damage.ENGINES``) wins. Otherwise the engine is detected ONCE on the build as
    given, with its own gear at its own level and its feats (``damage.detect_engine``), memoised per build object; the candidate gear of
    a leveling policy never decides it. Returns ``None`` when no engine can be detected (the callers then keep the v1 behaviour)."""
    from . import damage
    if engine is not None:
        if engine not in damage.ENGINES:
            raise ValueError(f"unknown engine {engine!r}. Fix: use one of {sorted(damage.ENGINES)}.")
        return engine
    D = _data(data)
    key = (id(build), id(D))
    hit = _ENGINE_MEMO.get(key)
    if hit is not None and hit[0] is build:
        return hit[1]
    from . import scenario as scenmod, stats
    try:
        sheet = stats.compute(build, scenmod.get("P0"))
        found, _scores = damage.detect_engine(build, sheet, D)
    except Exception:  # noqa: BLE001 - a build the engine cannot read keeps the unpinned behaviour
        found = None
    _ENGINE_MEMO[key] = (build, found)
    while len(_ENGINE_MEMO) > ENGINE_MEMO_MAX:
        _ENGINE_MEMO.popitem(last=False)
    return found


def default_gear_policy(life: str, content: str | None = None) -> str:
    """``none`` for a first life or F2P, otherwise ``cannith`` (design 2.1 field ``gear``)."""
    return "none" if life == "first" or content == "f2p" else "cannith"


def life_of(build, spec=None, life: str | None = None) -> str:
    """The life to level: argument, then ``spec.life``, else ``seed`` (the build's own past lives)."""
    v = life or _spec_get(spec, "life") or "seed"
    if v == "iconic":
        raise ValueError("life 'iconic' is not supported in leveling v1 (legal.py cannot express an iconic first class). "
                         "Fix: use 'first', 'tr' or 'seed'.")
    if v not in LIVES:
        raise ValueError(f"unknown life {v!r}. Fix: use one of {LIVES}.")
    return v


def access_for(build, life: str, data=None, content: str | None = None):
    """The ``legal.Access`` of a life. ``first``: ``Access.first_life()`` (no tomes, no past lives, point buy 28, no destiny bonus).
    ``tr``: the permissive audit envelope with the seed's past lives minus the ones of the build's own classes, race and iconic (you
    do not yet own the lives you are about to earn). ``seed``: the audit envelope, the build's own declarations are kept."""
    from . import legal
    kw = {"content": content} if content else {}
    if life == "first":
        return legal.Access.first_life(**kw)
    acc = legal.Access.audit(**kw)
    if life == "tr":
        lives = copy.deepcopy(getattr(build, "past_lives", None) or {})
        for cat in ("class", "race", "epic", "iconic"):
            lives.setdefault(cat, {})
        own_classes = set((build.class_levels or {})) | set(build.classes_by_level or [])
        lives["class"] = {c: n for c, n in lives["class"].items() if c not in own_classes}
        own_race = "Elf" if build.race == "Wood Elf" else build.race      # Wood Elf lives are Elf lives (stats.base, legal.model)
        lives["race"] = {r: n for r, n in lives["race"].items() if r != own_race}
        lives["iconic"] = {r: n for r, n in lives["iconic"].items() if r != own_race}
        acc = acc.replace(past_lives=lives)
    return acc


def prepare_build(build, life: str, access, data=None):
    """The seed of a life: ``seed`` keeps the build as it is, ``tr`` and ``first`` follow the access (past lives, tomes, AP tomes,
    destiny bonus) through ``legal.apply_access``; ``first`` also re-spends the 28 points (a 36-point page fails ``stats.point_buy``)
    with ``legal.allocate_stats`` in the stat priority of the final build; its ability raises are kept as they are."""
    from . import legal
    if life == "seed":
        return build
    nb = legal.apply_access(build, access)
    if life == "first":
        from . import leveling_gear
        res = legal.allocate_stats(nb, {}, leveling_gear.ability_priority(build, count=6), access, _data(data))
        nb.base_stats = dict(res["base_stats"])
        nb.point_buy = FIRST_LIFE_POINT_BUY
    return nb


def pools_of(build, access, data=None) -> dict:
    """The level-36 pool totals as ``legal`` resolves them for ``build`` under ``access``: ``{"racial","universal","dp_total"}``."""
    from . import legal
    b = legal.check(build, _data(data), access, detail="fast")["budgets"]
    return {"racial": int(b["ap"]["racial"]["avail"]), "universal": int(b["ap"]["universal"]["avail"]), "dp_total": int(b["dp"]["avail"])}


def budgets_at(level: int, build=None, access=None, *, pools: dict | None = None, data=None) -> dict:
    """Budgets of a snapshot at ``level``: ``{"level","heroic","racial","universal","dp"}`` (AP, AP, AP, DP).

    ``heroic`` is the pool that class trees draw on and that universal and racial trees overflow into once their own pool (tome AP,
    past-life AP) is spent: ``4 * min(level, 20)``. ``racial`` and ``universal`` are not level-gated. ``dp`` is
    :func:`dp_available`. Give either ``pools`` (from :func:`pools_of`) or ``build`` and ``access``."""
    if pools is None:
        if build is None or access is None:
            raise ValueError("budgets_at needs `pools` or both `build` and `access`. Fix: pass pools=pools_of(build, access).")
        pools = pools_of(build, access, data)
    return {"level": int(level), "heroic": heroic_ap(level), "racial": int(pools["racial"]), "universal": int(pools["universal"]),
            "dp": dp_available(level, pools["dp_total"])}


# --------------------------------------------------------------------------- the nested purchase order

@dataclasses.dataclass(frozen=True)
class Step:
    """One bought rank: the level of the purchase, the element and its cost."""
    level: int
    tree: str
    internal: str
    selection: str | None
    rank: int
    cost: int
    kind: str            # tree kind: class | universal | racial | destiny
    probed: bool = False  # bought by the check-probe completion pass (legal.purchasable refused it, legal.check accepts it)

    def to_dict(self) -> dict:
        return {"level": self.level, "tree": self.tree, "internal": self.internal, "selection": self.selection,
                "rank": self.rank, "cost": self.cost, "kind": self.kind, "probed": self.probed}


@dataclasses.dataclass(frozen=True)
class Order:
    """The derived purchase order of a build: nested by construction (``steps_upto(L)`` is a prefix of ``steps_upto(L + 1)``)."""
    steps: tuple
    wish_heroic_ap: int          # AP drawn from the heroic pool if the whole heroic wishlist were bought
    wish_dp: int                 # destiny points of the whole destiny wishlist
    pools: dict                  # {"racial","universal","dp_total"}
    skipped: tuple               # ((tree, item, reason), ...) wishlist entries left out (unresolved, unknown tree)
    priority: str
    template: tuple              # ((section, index, tree, internal, selection, max_ranks, original entry), ...), original order
    judge_declared: bool = True  # lenient / audit access: declared ranks above an element's maximum count (False in strict mode)

    def steps_upto(self, level: int) -> tuple:
        return tuple(s for s in self.steps if s.level <= level)

    def spent_at(self, level: int) -> dict:
        """AP and DP spent at ``level``: ``{"heroic","class","universal","racial","dp"}`` (``heroic`` = what the pools leave to the
        heroic pool, the number compared with ``4 * min(level, 20)``)."""
        by = collections.Counter()
        for s in self.steps_upto(level):
            by[s.kind] += s.cost
        U, R = self.pools["universal"], self.pools["racial"]
        heroic = by["class"] + max(0, by["universal"] - U) + max(0, by["racial"] - R)
        return {"heroic": heroic, "class": by["class"], "universal": by["universal"], "racial": by["racial"], "dp": by["destiny"]}

    def to_dict(self) -> dict:
        return {"priority": self.priority, "pools": dict(self.pools), "wish_heroic_ap": self.wish_heroic_ap, "wish_dp": self.wish_dp,
                "skipped": [list(x) for x in self.skipped], "judge_declared": self.judge_declared, "steps": [s.to_dict() for s in self.steps]}

    def to_json(self) -> str:
        """Canonical JSON (sorted keys): two runs and a spawned run give byte-identical text."""
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    def entries_at(self, level: int, section: str) -> list:
        """Entry dicts (``section`` = ``enhancements`` or ``destinies``) at ``level``, in the original build order, each a copy of the
        original entry with ``ranks``, ``declared_ranks`` and ``ap`` set to what the order has bought by then."""
        bought: dict = collections.defaultdict(lambda: [0, 0])
        for s in self.steps_upto(level):
            b = bought[(s.tree, s.internal, s.selection)]
            b[0] = s.rank
            b[1] += s.cost
        out, seen = [], set()
        for sec, _i, tn, inn, sel, _mx, e in self.template:
            if sec != section:
                continue
            k = (tn, inn, sel)
            if k in seen or k not in bought:
                continue
            seen.add(k)
            ne = copy.deepcopy(e)
            ne["ranks"] = ne["declared_ranks"] = bought[k][0]
            ne["ap"] = bought[k][1]
            if self.judge_declared and bought[k][0] >= min(_mx, int(e.get("declared_ranks") or e.get("ranks") or 1)):
                # fully bought: keep the declared ranks of the original. A build may declare more ranks than the element has (older
                # rank counts, 65 of the 91 resolvable KB builds); legal.check judges those on the declared ranks in lenient / audit
                # mode (item.rank_legacy warning), and so does the order (see purchase_order), so the snapshot is judged the same way.
                ne["declared_ranks"] = int(e.get("declared_ranks") or e.get("ranks") or 1)
            out.append(ne)
        return out


def _static_key(wish: dict):
    """Static priority: biggest tree first (by wished AP), then `(min_spent, tier)`, the order `fill_tree` wants. [D] design 3.3."""
    return lambda k, w: (w["tree_rank"], w["min_spent"], w["tier"], k[1], k[2] or "")


def _wishlist(build, D, idx, legal):
    """Wishlist of the final build: `{(tree, internal, selection): {...}}` plus the template and the skipped entries."""
    wish: dict = {}
    skipped, template = [], []
    for section, lst in (("enhancements", build.enhancements), ("destinies", build.destinies)):
        for i, e in enumerate(lst or []):
            tn, inn, sel = e.get("tree"), e.get("internal"), e.get("selection")
            it = idx.items_by_tree.get(tn, {}).get(inn) if inn else None
            if e.get("unresolved") or it is None or tn not in D.trees:
                skipped.append((str(tn), str(e.get("item")), "unresolved"))
                continue
            kind = D.trees[tn].get("kind")
            if kind not in ("class", "universal", "racial", "destiny"):
                skipped.append((str(tn), str(e.get("item")), f"kind {kind}"))
                continue
            mx = legal.legal_index._item_max_ranks(it, sel)       # the chosen selection's own cap (Great Summoner 1), else the element's
            declared = int(e.get("declared_ranks") or e.get("ranks") or 1)
            ranks = min(mx, declared)
            k = (tn, inn, sel)
            w = wish.get(k)
            if w is None:
                wish[k] = {"ranks": ranks, "declared": declared, "section": section, "kind": kind,
                           "min_spent": legal.legal_index._item_min_spent(it, sel), "tier": int(it.get("tier") or 0), "item": it, "order": len(wish)}
            else:
                w["ranks"] = min(mx, w["ranks"] + ranks)
                w["declared"] += declared
            template.append((section, i, tn, inn, sel, mx, e))
    return wish, tuple(template), skipped


def _state_build(build, level: int):
    """Cheap copy of ``build`` at ``level`` for legality queries (class order, feats, raises); enhancement lists are set by the caller."""
    cbl = list(build.classes_by_level[:min(level, HEROIC_LEVELS)])
    return dataclasses.replace(
        build, level=level, classes_by_level=cbl, class_levels=dict(collections.Counter(cbl)),
        feats=[f for f in build.feats if (f.get("level") or 0) <= level],
        ability_level_ups={k: v for k, v in build.ability_level_ups.items() if int(k) <= level})


def _entry_for(tn: str, it: dict, sel, cost: int, max_ranks: int | None = None) -> dict:
    return {"tree": tn, "item": it["name"], "selection": sel, "ranks": 1, "declared_ranks": 1, "max_ranks": it.get("ranks", 1) if max_ranks is None else max_ranks,
            "tier": it.get("tier", 0), "internal": it["internal"], "costs": list(it.get("costs", [1])), "ap": cost}


#: Errors of ``legal.check`` that make a probed purchase illegal (anything else, budgets included, is judged by the order itself).
PROBE_CODES = frozenset({"item.req", "item.min_spent", "item.exclusive", "item.choice_link", "item.selection", "item.unknown",
                         "tree.access", "tree.tier5", "tree.count_class_universal", "tree.count_racial", "tree.count_destiny",
                         "tree.unknown"})                       # [D] the legality codes of legal._check_trees, 2026-11-12
PROBE_LEVELS = (HEROIC_LEVELS, 36)    # [D] the check-probe completion pass runs once at 20 (heroic) and once at 36 (destinies)


def _volatile_trees(wish: dict, idx) -> set:
    """Trees whose purchasable list can change when ANOTHER tree is bought from: a Tier 5 element (one per scope), an Exclusive group,
    or an Enhancement prerequisite living in another tree. The others are cached between purchases."""
    from . import legal
    own = {tn: set(items) for tn, items in idx.items_by_tree.items()}
    vol = set()
    for (tn, inn, sel), w in wish.items():
        it = w["item"]
        if it.get("tier") == 5 or legal._exclusive_groups(it, sel):
            vol.add(tn)
        blocks = [it.get("requirements")] + [s.get("requirements") for s in it.get("selections", []) or []]
        for blk in blocks:
            for q in (blk or {}).get("all", []) + (blk or {}).get("one_of", []) if isinstance(blk, dict) else []:
                qs = q if isinstance(q, list) else [q]
                for r in qs:
                    if isinstance(r, dict) and r.get("type") == "Enhancement" and any(x not in own.get(tn, ()) for x in r.get("item", [])):
                        vol.add(tn)
    return vol


def _tree_gates(wish: dict, D) -> dict:
    """`{tree: (all_internals, one_of_groups)}` for wished trees whose own requirement block names Enhancements of another tree
    (for example Arcane Archer needs ElfArcaneArcher): `legal.purchasable` checks element requirements but not the tree's."""
    out = {}
    for tn in sorted({k[0] for k in wish}):
        req = (D.trees.get(tn) or {}).get("requirements") or {}
        allr = [x for q in req.get("all", []) if q.get("type") == "Enhancement" for x in q.get("item", [])]
        groups = []
        for g in req.get("one_of", []) or []:
            names = [x for q in (g if isinstance(g, list) else [g]) if q.get("type") == "Enhancement" for x in q.get("item", [])]
            if names:
                groups.append(names)
        if allr or groups:
            out[tn] = (allr, groups)
    return out


class _OrderScheduler:
    """State and steps of :func:`purchase_order`: the list scheduling over levels 1 to 36 (buys, probe completion pass, per-kind AP spent)."""

    def __init__(self, legal, build, D, acc, wish: dict, keyf, gates: dict, volatile: set, heroic_trees: list, dest_trees: list, pools: dict):
        self.legal = legal
        self.build, self.D, self.acc, self.wish, self.keyf = build, D, acc, wish, keyf
        self.gates, self.volatile, self.heroic_trees, self.dest_trees = gates, volatile, heroic_trees, dest_trees
        self.state = {"enhancements": [], "destinies": []}      # entry dicts built so far (the keys are the Order sections)
        self.spent_kind: collections.Counter = collections.Counter()
        self.tree_by_min: dict = collections.defaultdict(collections.Counter)    # tree -> {item min_spent: AP}
        self.rank_of: collections.Counter = collections.Counter()
        self.steps: list[Step] = []
        self.pre814 = acc.mode != "strict" and legal._edited_before(build, legal.UPDATE_814_DATE)
        self.U, self.R, self.dp_total = pools["universal"], pools["racial"], pools["dp_total"]

    def heroic_used(self, extra_kind=None, extra=0):
        c = collections.Counter(self.spent_kind)
        if extra_kind:
            c[extra_kind] += extra
        return c["class"] + max(0, c["universal"] - self.U) + max(0, c["racial"] - self.R)

    def strict_ok(self, tn, it, sel=None) -> bool:
        ms = self.legal.legal_index._item_min_spent(it, sel)
        return not ms or sum(a for mm, a in self.tree_by_min[tn].items() if mm < ms) >= ms

    def tree_open(self, tn) -> bool:
        g = self.gates.get(tn)
        if not g:
            return True
        owned = {e["internal"] for lst in self.state.values() for e in lst}
        return all(x in owned for x in g[0]) and all(any(x in owned for x in grp) for grp in g[1])

    def remaining(self, section: str) -> bool:
        return any(self.rank_of[k] < w["ranks"] for k, w in self.wish.items() if w["section"] == section)

    def affordable(self, L, w, cost) -> bool:
        if w["kind"] == "destiny":
            return self.spent_kind["destiny"] + cost <= dp_available(L, self.dp_total)
        return self.heroic_used(w["kind"], cost) <= heroic_ap(L)

    def commit(self, L, k, w, cost, rank, probed=False):
        legal = self.legal
        tn, inn, sel = k
        it = w["item"]
        lst = self.state[w["section"]]
        ent = next((e for e in lst if e["tree"] == tn and e["internal"] == inn and e.get("selection") == sel), None)
        if ent is None:
            ent = _entry_for(tn, it, sel, cost, legal.legal_index._item_max_ranks(it, sel))
            lst.append(ent)
        else:
            ent["ranks"] += 1
            ent["declared_ranks"] += 1
            ent["ap"] += cost
        self.spent_kind[w["kind"]] += cost
        ms = legal.legal_index._item_min_spent(it, sel)
        self.tree_by_min[tn][ms] += cost
        self.rank_of[k] += 1
        extra = 0
        old = legal.LEGACY_ELEMENT_COST.get((tn, inn)) if self.pre814 else None
        if old is not None and old > cost:
            extra += old - cost        # a build edited before Update 81.4 counts the old cost for min_spent (legal.check, item.cost_legacy)
        if self.rank_of[k] == w["ranks"] and w["declared"] > w["ranks"] and self.acc.mode != "strict":
            costs = legal._item_costs(it, sel)         # declared ranks above the maximum still count for min_spent (audit / lenient)
            extra += legal._ap_of(costs, w["declared"]) - legal._ap_of(costs, w["ranks"])
            ent["declared_ranks"] = w["declared"]
        if extra:
            self.tree_by_min[tn][ms] += extra
            ent["ap"] += extra          # `legal.purchasable` reads this field for the tree's AP
        self.steps.append(Step(L, tn, inn, sel, rank, cost, w["kind"], probed))

    def probe_pass(self, L):
        """Completion pass: buy wished elements `legal.purchasable` refuses but `legal.check` accepts (see the docstring of ``purchase_order``)."""
        legal = self.legal
        progress = True
        while progress:
            progress = False
            base = _state_build(self.build, L)
            bl = dataclasses.replace(base, enhancements=self.state["enhancements"], destinies=self.state["destinies"])
            sig0 = {(v["code"], v["subject"]) for v in legal.check(bl, self.D, self.acc, detail="fast")["violations"]
                    if v["severity"] == "error" and v["code"] in PROBE_CODES}
            todo = sorted(((self.keyf(k, w), k, w) for k, w in self.wish.items() if self.rank_of[k] < w["ranks"]),
                          key=lambda c: (c[0], c[1][0], c[1][1], c[1][2] or ""))
            for _p, k, w in todo:
                if w["section"] == "destinies" and L < DESTINY_FIRST_LEVEL:
                    continue
                tn, inn, sel = k
                costs = legal._item_costs(w["item"], sel)
                cost = int(costs[min(self.rank_of[k], len(costs) - 1)])
                if not self.affordable(L, w, cost):
                    continue
                trial = {sec: [dict(e) for e in lst] for sec, lst in self.state.items()}
                ent = next((e for e in trial[w["section"]] if e["tree"] == tn and e["internal"] == inn and e.get("selection") == sel), None)
                if ent is None:
                    trial[w["section"]].append(_entry_for(tn, w["item"], sel, cost, legal.legal_index._item_max_ranks(w["item"], sel)))
                else:
                    ent["ranks"] += 1
                    ent["declared_ranks"] += 1
                    ent["ap"] += cost
                tb = dataclasses.replace(base, enhancements=trial["enhancements"], destinies=trial["destinies"])
                sig1 = {(v["code"], v["subject"]) for v in legal.check(tb, self.D, self.acc, detail="fast")["violations"]
                        if v["severity"] == "error" and v["code"] in PROBE_CODES}
                if sig1 <= sig0:
                    self.commit(L, k, w, cost, self.rank_of[k] + 1, probed=True)
                    progress = True
                    break

    def _free_pool_left(self) -> bool:
        """True when a racial or universal pool still has AP and a wished element of that kind is unbought (those cost no heroic AP)."""
        for kind, pool in (("racial", self.R), ("universal", self.U)):
            if pool - self.spent_kind[kind] > 0 and any(self.rank_of[k] < w["ranks"] for k, w in self.wish.items() if w["kind"] == kind):
                return True
        return False

    def _buy_at_level(self, L: int, h_open: bool, d_open: bool) -> None:
        """Buy, one rank at a time, the best affordable purchasable wished element until nothing is left to buy or to spend at level ``L``."""
        legal = self.legal
        base = _state_build(self.build, L)
        raw: dict = {}
        dirty: set = set(self.heroic_trees + self.dest_trees)
        while True:
            if (not h_open or (heroic_ap(L) - self.heroic_used() <= 0 and not self._free_pool_left())) and \
                    (not d_open or dp_available(L, self.dp_total) - self.spent_kind["destiny"] <= 0):
                break                                  # nothing left to spend: skip the failing full pass
            bl = dataclasses.replace(base, enhancements=self.state["enhancements"], destinies=self.state["destinies"])
            cands = []
            for tn in (self.heroic_trees if h_open else []) + (self.dest_trees if d_open else []):
                if all(self.rank_of[k] >= w["ranks"] for k, w in self.wish.items() if k[0] == tn) or not self.tree_open(tn):
                    continue
                if tn in dirty or tn in self.volatile or tn not in raw:
                    raw[tn] = legal.purchasable(bl, tn, access=self.acc, data=self.D)
                    dirty.discard(tn)
                for p in raw[tn]:
                    k = (tn, p["internal"], p["selection"])
                    w = self.wish.get(k)
                    if w is None or p["next_rank"] > w["ranks"] or self.rank_of[k] != p["next_rank"] - 1:
                        continue
                    if not self.affordable(L, w, p["cost"]) or not self.strict_ok(tn, w["item"], k[2]):
                        continue
                    cands.append((self.keyf(k, w), k, p, w))
            if not cands:
                break
            cands.sort(key=lambda c: (c[0], c[1][0], c[1][1], c[1][2] or ""))
            _, k, p, w = cands[0]
            self.commit(L, k, w, p["cost"], p["next_rank"])
            dirty.add(k[0])

    def run(self) -> None:
        """Walk the levels, buying wished elements; fills ``self.steps``."""
        for L in SNAPSHOT_LEVELS:
            if not self.remaining("enhancements") and not self.remaining("destinies"):
                break
            h_open = self.remaining("enhancements")
            d_open = L >= DESTINY_FIRST_LEVEL and self.remaining("destinies")
            if h_open or d_open:
                self._buy_at_level(L, h_open, d_open)
            if L in PROBE_LEVELS and (self.remaining("enhancements") or (L >= DESTINY_FIRST_LEVEL and self.remaining("destinies"))):
                self.probe_pass(L)


def purchase_order(build, access=None, priority="static", *, pools: dict | None = None, data=None) -> Order:
    """Derive the nested AP purchase order of ``build`` (the FINAL build: its enhancements and destinies are the wishlist).

    List scheduling over levels 1 to 36. At level L the loop buys, one rank at a time, the highest-priority wished element that is
    purchasable now (``legal.purchasable``: level gates, ``min_spent``, Enhancement prerequisites, Exclusive groups, Tier 5) and
    affordable: heroic AP ``4 * min(L, 20)``, racial and universal pools covered first for their own trees, destiny points from
    level 20. Strict ``min_spent`` post-filter (``purchasable`` counts the whole tree's AP, ``legal.check`` only the lower tiers).
    Tie-break `(priority, tree, internal, selection)`; no set iteration. ``priority`` is ``"static"`` or a callable
    ``(key, wish) -> sortable`` where ``key = (tree, internal, selection)``. Unresolved entries are skipped and listed in ``skipped``.

    Two places where ``legal.purchasable`` is stricter than ``legal.check`` (measured on the KB): it does not count the feats an
    owned enhancement grants (an element needing ``Lay on Hands`` granted by another tree) and it refuses some Exclusive pairs the
    checker accepts. At levels 20 and 36, when wished elements are still unbought, a completion pass PROBES each one with
    ``legal.check`` on the state plus that element and accepts it when the check raises no new legality error; the step is marked
    ``probed``. Builds that declare more ranks than an element has (65 of 91 KB builds) are judged on the declared ranks, as the checker
    does in lenient and audit mode: the surplus counts for the next tier's ``min_spent``."""
    from . import legal
    D = _data(data)
    acc = access or legal.Access.audit()
    idx = legal.index(D)
    if pools is None:
        pools = pools_of(build, acc, D)
    wish, template, skipped = _wishlist(build, D, idx, legal)
    pri_name = priority if isinstance(priority, str) else getattr(priority, "__name__", "callable")
    if not _known_priority(priority):
        raise ValueError(f"unknown purchase priority {priority!r}. Fix: use one of {PRIORITIES}, '{TREE_FIRST}<tree>' or pass a callable.")
    tree_ap: collections.Counter = collections.Counter()
    for (tn, inn, sel), w in wish.items():
        tree_ap[tn] += legal._ap_of(legal._item_costs(w["item"], sel), w["ranks"])
    tree_rank = {tn: i for i, (tn, _ap) in enumerate(sorted(tree_ap.items(), key=lambda kv: (-kv[1], kv[0])))}
    for (tn, _i, _s), w in wish.items():
        w["tree_rank"] = tree_rank[tn]
    if priority == "static":
        keyf = _static_key(wish)
    elif isinstance(priority, str):                  # "first:<tree>": that tree first, then the static key; DEFER keys after everything
        base, deferred = _split_priority(priority)
        first, sk = (base[len(TREE_FIRST):] if base.startswith(TREE_FIRST) else None), _static_key(wish)
        keyf = lambda k, w: (1 if (k[0], k[1], k[2] or None) in deferred else 0, 0 if k[0] == first else 1) + sk(k, w)
    else:
        keyf = lambda k, w: priority(k, w)
    heroic_trees = sorted({k[0] for k, w in wish.items() if w["section"] == "enhancements"})
    dest_trees = sorted({k[0] for k, w in wish.items() if w["section"] == "destinies"})
    volatile = _volatile_trees(wish, idx)
    gates = _tree_gates(wish, D)
    sched = _OrderScheduler(legal, build, D, acc, wish, keyf, gates, volatile, heroic_trees, dest_trees, pools)
    sched.run()
    steps = sched.steps
    U, R = sched.U, sched.R
    wish_h = collections.Counter()
    for (tn, inn, sel), w in wish.items():
        wish_h[w["kind"]] += legal._ap_of(legal._item_costs(w["item"], sel), w["ranks"])
    wish_heroic = wish_h["class"] + max(0, wish_h["universal"] - U) + max(0, wish_h["racial"] - R)
    return Order(tuple(steps), int(wish_heroic), int(wish_h["destiny"]), dict(pools), tuple(skipped), pri_name, template, acc.mode != "strict")


def order_for(build, access=None, priority="static", *, pools: dict | None = None, data=None) -> Order:
    """:func:`purchase_order` with a small memo keyed by the build skeleton, the access and the priority (callables are not memoised)."""
    from . import legal
    if not isinstance(priority, str):
        return purchase_order(build, access, priority, pools=pools, data=data)
    acc = access or legal.Access.audit()
    key = (legal.canonical_key(build), acc.key(), priority)
    hit = _ORDER_CACHE.get(key)
    if hit is not None:
        _ORDER_CACHE.move_to_end(key)
        return hit
    order = purchase_order(build, acc, priority, pools=pools, data=data)
    _ORDER_CACHE[key] = order
    while len(_ORDER_CACHE) > ORDER_CACHE_MAX:
        _ORDER_CACHE.popitem(last=False)
    return order


# --------------------------------------------------------------------------- the snapshot

@dataclasses.dataclass
class Snapshot:
    """A build at level ``level`` plus what was assumed. ``build`` goes to ``stats.compute``; ``gear`` (a ``GearResult`` or None) must be
    passed along as ``gear=`` when set (it carries the synthetic weapons of the cannith policy): use :meth:`compute`."""
    build: Any
    level: int
    life: str
    gear_policy: str
    gear: Any
    gear_plan: dict
    access: Any
    budgets: dict
    spent: dict
    skipped: tuple
    warnings: list
    engine: str | None = None          # round 7: the pinned engine (``engine_of``), None when it could not be detected

    def scenario(self, base: dict | None = None, *, pin_engine: bool = True) -> dict:
        """The scenario of this snapshot: ``base`` (default ``P0``) with ``level`` and, when ``pin_engine``, the pinned ``engine`` and
        ``missing_weapon: "plain"`` (design 5.2 ``P_leveling``); keys the caller already set are kept."""
        from . import scenario as scenmod
        sc = dict(base if base is not None else scenmod.get("P0"), level=self.level)
        if pin_engine:
            if self.engine and sc.get("engine") is None:
                sc["engine"] = self.engine
            sc.setdefault("missing_weapon", "plain")
        return sc

    def compute(self, scenario: dict | None = None, *, pin_engine: bool = True) -> dict:
        """``stats.compute`` on the snapshot with the level (and the pinned engine) in the scenario and the gear of the policy."""
        from . import stats
        return stats.compute(self.build, self.scenario(scenario, pin_engine=pin_engine), gear=self.gear)

    def meta(self) -> dict:
        """JSON-safe description (level, life, gear policy, budgets, AP spent), printed with every output."""
        return {"level": self.level, "life": self.life, "gear": self.gear_plan, "budgets": dict(self.budgets),
                "spent": dict(self.spent), "skipped": [list(x) for x in self.skipped], "warnings": list(self.warnings),
                "order": "nested, derived (evidence D), no respec", "engine": self.engine}


def _cut_skills(raw: dict, level: int) -> dict:
    raw = dict(raw or {})
    grid = raw.get("skills_grid")
    if isinstance(grid, dict):                    # stats.skill_ranks sums every entry: keep the first min(level, 20) heroic levels
        raw["skills_grid"] = {k: list(v)[:min(level, HEROIC_LEVELS)] for k, v in grid.items()}
    return raw


def snapshot(build, level: int, order: Order | None = None, spec=None, access=None, *, gear: str | None = None, life: str | None = None,
             priority: str = "static", data=None, gear_affixes: dict | None = None, resolve_gear: bool = True,
             engine: str | None = None) -> Snapshot:
    """The build at ``level`` (design 3.2). ``spec`` supplies ``life``, ``gear``, ``content``, ``order`` when not given as arguments.

    Defaults: ``life`` ``seed`` (the build's own declarations, ``access`` the audit envelope) and ``gear`` per
    :func:`default_gear_policy`. The invariant ``snapshot(build, 36, gear="own")`` equals ``build`` (stats within 1e-9, same
    ``legal.canonical_key``) holds for builds whose enhancements all resolve and whose pools cover the wishlist (LQ-1).
    ``engine`` (round 7, keyword-only) pins the engine explicitly; by default it is detected once on ``build`` (:func:`engine_of`)."""
    from . import leveling_gear
    D = _data(data)
    level = int(level)
    if not 1 <= level <= 36:
        raise ValueError(f"level {level} outside 1..36. Fix: pass a level between 1 and 36.")
    lf = life_of(build, spec, life)
    content = _spec_get(spec, "content")
    acc = access or access_for(build, lf, D, content=content)
    policy = leveling_gear.check_policy(gear or _spec_get(spec, "gear") or default_gear_policy(lf, content))
    pri = _spec_get(spec, "order") if priority == "static" and _spec_get(spec, "order") in PRIORITIES else priority
    if isinstance(order, str):                       # a priority name in place of an order (leveling_score layout="respec")
        pri, order = order, None
    seed = prepare_build(build, lf, acc, D)
    if order is None:
        order = order_for(seed, acc, pri, data=D)
    snap = _state_build(seed, level)
    snap = dataclasses.replace(
        snap, enhancements=order.entries_at(level, "enhancements") if level >= 1 else [],
        destinies=order.entries_at(level, "destinies") if level >= DESTINY_FIRST_LEVEL else [],
        reaper=copy.deepcopy(seed.reaper) if level >= 36 else [], raw=_cut_skills(seed.raw, level))
    eng = engine_of(build, D, engine=engine)
    plan = leveling_gear.plan(seed, level, policy, affixes=gear_affixes, data=D, resolve=resolve_gear, engine=eng)
    if policy in ("cannith", "own", "kit"):
        snap = dataclasses.replace(snap, gear_text=plan.text)
    elif policy == "none":
        snap = dataclasses.replace(snap, gear_text=None)
    warns = []
    if order.skipped:
        warns.append(f"{len(order.skipped)} enhancement entries unresolved in the cache were skipped (not carried through snapshots)")
    spent = order.spent_at(level)
    budgets = budgets_at(level, pools=order.pools)
    if spent["heroic"] < min(budgets["heroic"], order.wish_heroic_ap) and level <= 20:
        warns.append(f"heroic AP spent {spent['heroic']} below min(4 x level, wishlist) = {min(budgets['heroic'], order.wish_heroic_ap)}: "
                     "gated by level requirements or prerequisites")
    return Snapshot(snap, level, lf, policy, plan.gear, plan.to_dict(), acc, budgets, spent, order.skipped, warns, eng)


def check_snapshot(snap, level: int | None = None, access=None, budgets: dict | None = None, *, data=None) -> dict:
    """``legal.check`` of a snapshot with the level-L budgets instead of the level-36 constants.

    ``snap`` is a :class:`Snapshot` or a ``Build``. The checker's ``ap.budget`` and ``dp.budget`` (80 AP, 76 + bonus) and ``meta.level``
    are replaced by ``ap.budget`` / ``dp.budget`` errors against ``budgets_at(level)``. Returns the checker's dict with ``ok``,
    ``errors``, ``warnings``, ``violations`` recomputed and a ``snapshot_budgets`` block (``avail`` / ``spent`` per pool)."""
    from . import legal
    D = _data(data)
    if isinstance(snap, Snapshot):
        b, level, access, budgets = snap.build, snap.level, access or snap.access, budgets or snap.budgets
    else:
        b = snap
        level = int(level if level is not None else b.level)
        access = access or legal.Access.audit()
    rep = legal.check(b, D, access, detail="fast")
    if budgets is None:
        budgets = budgets_at(level, b, access, data=D)
    keep = [v for v in rep["violations"] if v["code"] not in ("ap.budget", "dp.budget", "meta.level")]
    ap = rep["budgets"]["ap"]
    used, dp_spent = int(ap["heroic"]["spent"]), int(rep["budgets"]["dp"]["spent"])
    if used > budgets["heroic"]:
        keep.append({"code": "ap.budget", "severity": "error", "level": "M", "scope": "tree", "subject": "ap",
                     "message": f"{used} AP needed from the heroic pool of {budgets['heroic']} at level {level}",
                     "detail": {"level": level, "used": used, "avail": budgets["heroic"]}, "fix": "purchase_order"})
    if dp_spent > budgets["dp"]:
        keep.append({"code": "dp.budget", "severity": "error", "level": "M", "scope": "dest", "subject": "dp",
                     "message": f"{dp_spent} destiny points spent, {budgets['dp']} available at level {level}",
                     "detail": {"level": level, "spent": dp_spent, "avail": budgets["dp"]}, "fix": "purchase_order"})
    out = dict(rep)
    out["violations"] = keep
    out["ok"] = not any(v["severity"] == "error" for v in keep)
    out["errors"] = [f"[{v['code']}] {v['message']}" for v in keep if v["severity"] == "error"]
    out["warnings"] = [f"[{v['code']}] {v['message']}" for v in keep if v["severity"] == "warning"]
    out["snapshot_budgets"] = {"level": level, "heroic": {"avail": budgets["heroic"], "spent": used},
                               "racial": {"avail": budgets["racial"], "spent": ap["racial"]["spent"]},
                               "universal": {"avail": budgets["universal"], "spent": ap["universal"]["spent"]},
                               "dp": {"avail": budgets["dp"], "spent": dp_spent}}
    return out


def unbought(order: Order) -> list:
    """Wished elements the order could not buy by level 36 (the reason an identity snapshot differs from its build), each
    `{"tree","item","wanted","got","section","cause"}`. Causes: ``declared_ranks_above_max`` (the build declares more ranks than
    the element has, so its higher tiers rely on AP the current rules cannot give, ``min_spent`` unreachable), ``not_purchasable``
    (level, prerequisite or exclusivity gate never opens in the order) or ``budget`` (pool exhausted)."""
    bought: dict = {}
    for s in order.steps:
        bought[(s.tree, s.internal, s.selection)] = s.rank
    inflated = {tn for _sec, _i, tn, _inn, _sel, mx, e in order.template if int(e.get("declared_ranks") or e.get("ranks") or 1) > mx}
    heroic_spent = order.spent_at(36)
    out, seen = [], set()
    for sec, _i, tn, inn, sel, mx, e in order.template:
        k = (tn, inn, sel)
        want = min(mx, int(e.get("declared_ranks") or e.get("ranks") or 1))
        if k in seen or bought.get(k, 0) >= want:
            continue
        seen.add(k)
        if tn in inflated:
            cause = "declared_ranks_above_max"
        elif sec == "enhancements" and heroic_spent["heroic"] >= heroic_ap(36):
            cause = "budget"
        else:
            cause = "not_purchasable"
        out.append({"tree": tn, "item": e.get("item"), "wanted": want, "got": bought.get(k, 0), "section": sec, "cause": cause})
    return out
