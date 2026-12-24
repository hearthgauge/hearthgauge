"""``_Report`` (violation collector) and ``LegalIndex``, the lookup tables built once per cache load (feat prerequisites, trees, slots),
plus the small cache helpers shared by every rule (``_feat``, ``_base_of``, ``_item_costs``, ``_ap_of``). Depends on ``rules`` only."""
from __future__ import annotations

import collections
import itertools

from .. import buildmodel as bm
from .. import cache
from .rules import PLAYABLE_ALIGNMENTS, RULES, _SOFT_IN_LOOSE


# --------------------------------------------------------------------------- violations

def _is_soft(code: str, mode: str) -> bool:
    return mode != "strict" and code in _SOFT_IN_LOOSE


class _Report:
    """Collects violations with the severity the mode gives them."""

    def __init__(self, mode: str):
        self.mode = mode
        self.items: list[dict] = []
        self._seen: set = set()

    def add(self, code: str, scope: str, subject, message: str, *, detail=None, fix: str = "",
            severity: str | None = None, level: str | None = None) -> None:
        base = code.split(":")[0]
        sev = severity or ("warning" if _is_soft(base, self.mode) else "error")
        key = (code, str(subject), message)
        if key in self._seen:
            return
        self._seen.add(key)
        rule = RULES.get(base, {})
        self.items.append({"code": base, "severity": sev, "level": level or rule.get("level", "M"), "scope": scope,
                           "subject": str(subject), "message": message, "detail": detail or {}, "fix": fix})

    def errors(self) -> list[str]:
        return [f"[{v['code']}] {v['message']}" for v in self.items if v["severity"] == "error"]

    def warnings(self) -> list[str]:
        return [f"[{v['code']}] {v['message']}" for v in self.items if v["severity"] == "warning"]


# --------------------------------------------------------------------------- index over the cache

_PAST_KIND = {"class": "HeroicPastLife", "race": "RacialPastLife", "iconic": "IconicPastLife", "epic": "EpicPastLife"}


class LegalIndex:
    """Lookup tables derived once from a ``Data`` (see :func:`index`).

    ``slot_choices``: slot type -> feats it accepts through the ``choices`` of ANY class/race slot of that type (the cache only
    lists choices on the first slot of a type, trap L5-1). ``feat_prereqs`` / ``feat_dependents``: feat -> feats named by its
    mandatory Feat requirements, and the reverse. ``item_by_internal``: InternalName -> (tree, item). ``item_dependents``:
    InternalName -> [(tree, internal)] elements that name it in an Enhancement requirement. ``exclusive_groups``: group ->
    [(tree, internal, selection|None)]. ``tree_access_flags``: tree -> {kind, legacy, gated}. ``auto_acquire``: feats granted
    automatically when their ``auto_acquire`` requirements hold.
    """

    def __init__(self, data):
        D = data
        feats = getattr(D, "feats", {}) or {}
        trees = getattr(D, "trees", {}) or {}
        self.owned_memo: dict = {}          # model._Model.owned_at results, keyed on everything the verdict reads (engine loop 14)
        self.feats_memo: dict = {}          # check_build._check_feats results keyed on the feat slice of the build (engine loop 41)
        self.check_memo: dict = {}          # checker.check reports (detail="fast") keyed on every build field but the gear text (engine loop 51)
        self.granted_memo: dict = {}        # model.granted_feats results keyed on every build field but the gear text (engine loop 51)
        self.trees_memo: dict = {}          # check_trees entry verdicts and element statics, keyed on every field they read (engine loop 42)
        self._index_slot_choices(D)
        self._index_feats(feats)
        self._index_past_lives(feats)
        self._index_trees(trees)
        self.exclusive_groups = dict(self.exclusive_groups)
        self.item_dependents = dict(self.item_dependents)
        self.feat_dependents = dict(self.feat_dependents)
        self.feats_by_group = dict(self.feats_by_group)

    def _index_slot_choices(self, D) -> None:
        """``slot_choices`` from the ``choices`` of every class and race feat slot."""
        ch = collections.defaultdict(set)
        for src in itertools.chain((getattr(D, "classes", {}) or {}).values(), (getattr(D, "races", {}) or {}).values()):
            for s in src.get("feat_slots", []) or []:
                ch[s["type"]].update(s.get("choices") or [])
        self.slot_choices: dict[str, frozenset] = {k: frozenset(v) for k, v in ch.items()}

    def _index_feats(self, feats: dict) -> None:
        """``feat_prereqs``, ``feat_dependents``, ``auto_acquire`` and ``feats_by_group`` (sorted by name)."""
        self.feat_prereqs: dict[str, set] = {}
        self.feat_dependents: dict[str, set] = collections.defaultdict(set)
        self.auto_acquire: list[str] = []
        self.feats_by_group: dict[str, list] = collections.defaultdict(list)
        for name, f in feats.items():
            for g in f.get("groups") or []:
                self.feats_by_group[g].append(name)
            req = f.get("requirements") or {}
            need = {r["item"][0] for r in req.get("all", []) if r.get("type") in ("Feat", "FeatAnySource") and r.get("item")}
            self.feat_prereqs[name] = need
            for n in need:
                self.feat_dependents[n].add(name)
            # Every feat named by an all-of item or by any member of a one_of group guards the dependent (loop 143).
            for grp in [[r] for r in req.get("all", [])] + list(req.get("one_of") or []):
                for r in grp:
                    if r.get("type") in ("Feat", "FeatAnySource"):
                        for n in r.get("item") or []:
                            self.feat_dependents[n].add(name)
            aa = f.get("auto_acquire")
            if aa and (aa.get("all") or aa.get("one_of")):
                self.auto_acquire.append(name)
        for k in self.feats_by_group:
            self.feats_by_group[k].sort()

    def _index_past_lives(self, feats: dict) -> None:
        """Past-life feats by acquire kind: normalised tail variants -> feat name (same matching as buildmodel.Resolver)."""
        self.past_life_keys: dict[str, dict] = collections.defaultdict(dict)
        for name, f in feats.items():
            if name.startswith("Past Life: ") and f.get("acquire") in _PAST_KIND.values():
                tail = name[len("Past Life: "):]
                for k in {bm._key(tail), bm._key(tail.rsplit(" - ", 1)[-1]), bm._key(tail.rsplit(": ", 1)[-1])}:
                    self.past_life_keys[f["acquire"]].setdefault(k, name)

    def _index_trees(self, trees: dict) -> None:
        """``item_by_internal``, ``item_dependents``, ``exclusive_groups``, ``tree_access_flags`` and ``items_by_tree``."""
        self.item_by_internal: dict[str, tuple] = {}
        self.item_dependents: dict[str, list] = collections.defaultdict(list)
        self.exclusive_groups: dict[str, list] = collections.defaultdict(list)
        self.tree_access_flags: dict[str, dict] = {}
        self.items_by_tree: dict[str, dict] = {}
        for tn, t in trees.items():
            legacy = bool(t.get("legacy")) or str(tn).endswith(" V1") or str(t.get("file", "")).startswith("Legacy")
            gated = t.get("kind") in ("universal", "destiny")
            self.tree_access_flags[tn] = {"kind": t.get("kind"), "legacy": legacy, "gated": gated}
            by = {}
            for it in t.get("items", []):
                by[it["internal"]] = it
                self._index_item(tn, it)
            self.items_by_tree[tn] = by

    def _index_item(self, tn: str, it: dict) -> None:
        """One element of tree ``tn``: first owner of its InternalName, Exclusive groups and Enhancement references (also per selection)."""
        self.item_by_internal.setdefault(it["internal"], (tn, it))
        for r in (it.get("requirements") or {}).get("all", []):
            if r["type"] == "Exclusive" and len(r["item"]) > 1:
                self.exclusive_groups[r["item"][1]].append((tn, it["internal"], None))
        for ref in _enh_refs(it.get("requirements")):
            self.item_dependents[ref].append((tn, it["internal"]))
        for s in it.get("selections", []) or []:
            for r in (s.get("requirements") or {}).get("all", []):
                if r["type"] == "Exclusive" and len(r["item"]) > 1:
                    self.exclusive_groups[r["item"][1]].append((tn, it["internal"], s["name"]))
            for ref in _enh_refs(s.get("requirements")):
                self.item_dependents[ref].append((tn, it["internal"]))


def _enh_refs(reqs) -> list[str]:
    """InternalNames named by the Enhancement requirements of a block (all and one_of groups)."""
    out = []
    if not reqs:
        return out
    for r in reqs.get("all", []):
        if r["type"] == "Enhancement" and r.get("item"):
            out.append(r["item"][0])
    for g in reqs.get("one_of", []):
        out += [r["item"][0] for r in g if r["type"] == "Enhancement" and r.get("item")]
    return out


_INDEX: dict[int, tuple] = {}


def index(data=None) -> LegalIndex:
    """Memoised :class:`LegalIndex` of ``data`` (default: the loaded cache)."""
    data = data if data is not None else cache.load()
    hit = _INDEX.get(id(data))
    if hit is not None and hit[0] is data:
        return hit[1]
    idx = LegalIndex(data)
    _INDEX[id(data)] = (data, idx)
    return idx


# --------------------------------------------------------------------------- small helpers

def _feat(D, name):
    """Cache feat by exact or stripped name (None if unknown)."""
    if not name:
        return None
    f = D.feats.get(name)
    return f if f is not None else D.feats.get(str(name).strip())


def _base_of(D, cls: str) -> str:
    return (D.classes.get(cls) or {}).get("base_class") or cls


def _alignments_of(D, cls: str):
    """Playable alignments of a class (None = unconstrained / unknown class)."""
    info = D.classes.get(cls)
    if not info:
        return None
    al = [a for a in info.get("alignments", []) if a != "Any"]
    return al or None


def allowed_alignments(classes, data=None) -> list[str]:
    """Playable alignments shared by every class in ``classes`` ([] = illegal split)."""
    D = data if data is not None else cache.load()
    out = list(PLAYABLE_ALIGNMENTS)
    for c in classes:
        al = _alignments_of(D, c)
        if al is not None:
            out = [a for a in out if a in al]
    return out


def _racial_ap_from_lives(D, race_lives: dict) -> int:
    """+1 racial AP per non-iconic race with 3 past lives; Elf and Wood Elf share theirs [M] ddowiki Racial Past Life Feats."""
    lives: dict = {}
    for r, n in (race_lives or {}).items():      # Elf and Wood Elf share one feat: their lives add up (engine loop 85)
        canon = "Elf" if r == "Wood Elf" else r
        lives[canon] = lives.get(canon, 0) + int(n or 0)
    seen = set()
    for canon, n in lives.items():
        if n < bm.PAST_LIFE_MAX:
            continue
        info = D.races.get(canon) or {}
        if canon in D.races and not info.get("iconic_classes"):
            seen.add(canon)
    return len(seen)


def _req_text(r: dict) -> str:
    v = r.get("value")
    items = "/".join(str(i) for i in (r.get("item") or []))
    return f"{r.get('type')} {items}".strip() + (f" {v:g}" if isinstance(v, (int, float)) else "")


def _ap_of(costs, ranks: int) -> int:
    """AP cost of the first ``ranks`` ranks (the last cost repeats)."""
    costs = costs or [1]
    r, n = max(0, ranks), len(costs)
    return sum(int(c) for c in costs[:min(r, n)]) + max(0, r - n) * int(costs[-1])   # closed form: a huge declared rank must not loop


def _item_costs(item: dict, selection) -> list:
    if selection:
        for s in item.get("selections", []) or []:
            if s.get("name") == selection and s.get("costs"):
                return s["costs"]
    return item.get("costs") or [1]


def _selection_of(item: dict, selection) -> dict:
    """The selection object named ``selection`` of ``item``, else an empty dict."""
    if selection:
        for s in item.get("selections", []) or []:
            if s.get("name") == selection:
                return s
    return {}


def _item_min_spent(item: dict, selection) -> int:
    """AP that must be spent in the tree before the element is open: the larger of the element's ``min_spent`` and its chosen selection's."""
    return max(int(item.get("min_spent") or 0), int(_selection_of(item, selection).get("min_spent") or 0))


def _item_max_ranks(item: dict, selection) -> int:
    """Rank cap of the element under ``selection``: the selection's own ``ranks`` when the cache gives one, else the element's."""
    return int(_selection_of(item, selection).get("ranks") or item.get("ranks") or 1)
