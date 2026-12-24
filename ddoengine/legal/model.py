"""``_Model``: the resolved level-36 state of a build (inputs, classes, feats, grants, supply of feat slots) that every rule reads, and the
feat slot machinery (supply, Kuhn matching, ``feat_slots``, ``granted_feats``, ``context_at``, ``explain_feat``, ``_slot_options``).
Depends on ``rules``, ``access`` and ``legal_index``."""
from __future__ import annotations

import collections
import copy
import dataclasses
import hashlib
import pickle

from .. import buildmodel as bm
from .. import cache
from .. import effects as fx
from ..stats import tome_cap
from .rules import ABILITIES, ALTER_DARK_GIFT, ALTER_DARK_GIFT_LEVEL, DESTINY_DP_BONUS_MAX, HEROIC_LEVELS, MAX_RACIAL_TOME_AP, MAX_UNIVERSAL_AP, STD_FEAT_LEVELS
from .legal_index import LegalIndex, _PAST_KIND, _Report, _base_of, _feat, _racial_ap_from_lives, _req_text, allowed_alignments, index
from .access import Access, declared_inputs, epic_past_life_dp, fate_point_dp, max_past_lives

OWNED_MEMO_MAX = 50_000         # [D] entries of LegalIndex.owned_memo before it is cleared (about 2-5 KB each: a 69-feat dict plus a ~50-pair key, so <= 250 MB per process), 2026-12-08


# --------------------------------------------------------------------------- resolved inputs

class _Inputs:
    """The tomes / past lives / pools a check is judged on, after applying the mode's policy for undeclared inputs."""

    def __init__(self):
        self.tomes = {a: 0 for a in ABILITIES}
        self.racial_tome = 0
        self.universal = 0
        self.dp_bonus = 0
        self.dp_tomes = 0                # tome part of ``dp_bonus`` (before the Epic past-life and Fate Point DP)
        self.lives = {"class": {}, "race": {}, "epic": {}, "iconic": {}}
        self.lives_ap = 0
        self.racial_total = 0            # racial AP usable in the racial tree (past lives + tomes, or the declared total)
        self.pool = 36
        self.assumed: list[str] = []
        self.undeclared: set = set()


def _note_undeclared(inp: _Inputs, rep: _Report, mode: str, name: str, assumed_text: str) -> None:
    """Record an undeclared input and report it as the mode requires (audit: assumed, lenient: assumed none, strict: error)."""
    inp.undeclared.add(name)
    if mode == "audit":
        inp.assumed.append(f"{name}: {assumed_text}")
        rep.add("meta.undeclared", "stats", name, f"{name} not declared: audit assumes {assumed_text}", severity="warning",
                detail={"input": name, "assumed": assumed_text})
    elif mode == "lenient":
        rep.add("meta.undeclared", "stats", name, f"{name} not declared: assumed none (lenient)", severity="warning",
                detail={"input": name})
    else:
        rep.add("meta.undeclared", "stats", name, f"{name} not declared (strict requires it)",
                fix="apply_access", detail={"input": name})


def _resolve_tomes_and_ap(b, acc: Access, rep: _Report, inp: _Inputs, dec) -> None:
    """Tomes, racial / universal AP tomes and destiny points: the declared value, or the policy of ``acc.mode`` when undeclared."""
    mode, t = acc.mode, (b.tomes or {})
    if "tomes" in dec:
        inp.tomes = {a: int(t.get(a, 0) or 0) for a in ABILITIES}
    else:
        _note_undeclared(inp, rep, mode, "tomes", f"+{max(acc.tomes.values(), default=0)} inherent on every ability")
        if mode == "audit":
            inp.tomes = {a: int(acc.tomes.get(a, 0)) for a in ABILITIES}
    if "racial_ap" in dec:
        inp.racial_tome = min(int(t.get("racial_ap", 0) or 0), MAX_RACIAL_TOME_AP)
    else:
        _note_undeclared(inp, rep, mode, "racial_ap", f"{acc.racial_ap_tomes} racial AP tomes")
        inp.racial_tome = acc.racial_ap_tomes if mode == "audit" else 0
    if "universal_ap" in dec:
        inp.universal = min(int(t.get("universal_ap", 0) or 0), MAX_UNIVERSAL_AP)
    else:
        _note_undeclared(inp, rep, mode, "universal_ap", f"{acc.universal_ap_tomes} universal AP tomes")
        inp.universal = acc.universal_ap_tomes if mode == "audit" else 0
    if "destiny_points" in dec:
        inp.dp_bonus = int(t.get("destiny_points", 0) or 0)
    else:
        _note_undeclared(inp, rep, mode, "destiny_points", f"+{acc.destiny_bonus} destiny points")
        inp.dp_bonus = acc.destiny_bonus if mode == "audit" else 0


def _resolve_past_lives(b, acc: Access, D, rep: _Report, inp: _Inputs, dec) -> None:
    """Past lives and the racial AP they give: the declared ones, or the policy of ``acc.mode`` when undeclared."""
    if "past_lives" in dec:
        inp.lives = copy.deepcopy(b.past_lives) if b.past_lives else inp.lives
        inp.lives_ap = _racial_ap_from_lives(D, inp.lives.get("race", {}))
    else:
        _note_undeclared(inp, rep, acc.mode, "past_lives", "3 past lives of every non-iconic race")
        if acc.mode == "audit":
            inp.lives = max_past_lives(D)
            inp.lives_ap = _racial_ap_from_lives(D, inp.lives["race"])


def _check_inputs_fit_access(acc: Access, rep: _Report, inp: _Inputs) -> None:
    """Strict mode: the declarations must fit the access (decision D10), ``meta.access``."""
    for a in ABILITIES:
        if inp.tomes.get(a, 0) > acc.tomes.get(a, 8):
            rep.add("meta.access", "stats", a, f"{a} tome +{inp.tomes[a]} above the access maximum +{acc.tomes.get(a)}",
                    fix="apply_access")
    for name, have, cap in (("racial_ap", inp.racial_tome, acc.racial_ap_tomes),
                            ("universal_ap", inp.universal, acc.universal_ap_tomes),
                            ("destiny_points", inp.dp_tomes, acc.destiny_bonus)):
        if have > cap:
            rep.add("meta.access", "stats", name, f"{name} {have} above the access maximum {cap}", fix="apply_access")
    if inp.pool > acc.point_buy:
        rep.add("meta.access", "stats", "point_buy", f"point buy {inp.pool} above the access pool {acc.point_buy}",
                fix="apply_access")
    if acc.past_lives is not None:
        for cat, lives in (inp.lives or {}).items():
            lives = dict(lives or {})
            if cat == "race" and "Wood Elf" in lives:      # Elf and Wood Elf lives share one feat: they add up against the Elf maximum
                lives["Elf"] = int(lives.get("Elf") or 0) + int(lives.pop("Wood Elf") or 0)
            for name, n in lives.items():
                if int(n or 0) > int((acc.past_lives.get(cat) or {}).get(name, 0)):
                    rep.add("meta.access", "stats", f"past life {name}", f"past life {name} x{n} above the access",
                            fix="apply_access")


def _resolve_inputs(b, acc: Access, D, rep: _Report) -> _Inputs:
    """Apply the undeclared-input policy of ``acc.mode`` (decision D7) and report what was assumed."""
    inp = _Inputs()
    dec, t = declared_inputs(b), (b.tomes or {})
    _resolve_tomes_and_ap(b, acc, rep, inp, dec)
    _resolve_past_lives(b, acc, D, rep, inp, dec)
    inp.dp_tomes = inp.dp_bonus             # the part the access caps (``acc.destiny_bonus``); Epic lives and Fate Points are checked on their own
    if "destiny_points" in dec:             # tomes + Epic past lives + Fate Points, capped at the KB maximum (91 total)
        inp.dp_bonus = min(inp.dp_bonus + epic_past_life_dp(inp.lives.get("epic", {})) + fate_point_dp(b, inp.lives.get("epic", {})), DESTINY_DP_BONUS_MAX)
    inp.racial_total = int(t["racial_ap_total"]) if "racial_ap_total" in t else inp.lives_ap + inp.racial_tome
    inp.pool = int(b.point_buy) if "point_buy" in dec else int(acc.point_buy)
    if acc.mode == "strict":                    # declarations must fit the access (decision D10)
        _check_inputs_fit_access(acc, rep, inp)
    return inp


# --------------------------------------------------------------------------- the build model

class _Model:
    """Everything derived from one build that the rules share: class counts, abilities, granted feats, contexts."""

    def __init__(self, build, D, acc: Access, rep: _Report):
        self.b, self.D, self.acc, self.mode = build, D, acc, acc.mode
        self.idx = index(D)
        self.level = max(1, min(36, int(build.level or 36)))
        cbl = list(build.classes_by_level or [])
        if not cbl and build.class_levels:
            for c, n in build.class_levels.items():
                cbl += [c] * int(n)
        self.cbl_raw = cbl
        self.cbl = cbl[:HEROIC_LEVELS]
        self.race = D.races.get(build.race) or {}
        self.inp = _resolve_inputs(build, acc, D, rep)
        self._cc: dict = {}
        self._bc: dict = {}
        self._ab: dict = {}
        self._gr: dict = {}
        self._owned_key = None
        self.skills_needed: dict[str, float] = {}
        self.alignments = allowed_alignments(list(dict.fromkeys(self.cbl)), D)
        self.alignment = build.alignment or (self.alignments[0] if self.alignments else "")
        self.supply = _slot_supply(self)

    # -- class and ability state at a level
    def class_counts(self, L: int) -> dict:
        r = self._cc.get(L)
        if r is None:
            r = dict(collections.Counter(self.cbl[:min(L, HEROIC_LEVELS)]))
            if L > 20 and "Epic" in self.D.classes:
                r["Epic"] = min(L, 30) - 20
            if L > 30 and "Legendary" in self.D.classes:
                r["Legendary"] = L - 30
            self._cc[L] = r
        return r

    def base_counts(self, L: int) -> dict:
        r = self._bc.get(L)
        if r is None:
            r = collections.Counter()
            for c, n in self.class_counts(L).items():
                r[_base_of(self.D, c)] += n
            r = dict(r)
            self._bc[L] = r
        return r

    def bab_at(self, L: int) -> int:
        tot = 0
        for c, n in self.class_counts(L).items():
            table = (self.D.classes.get(c) or {}).get("bab") or [0]
            tot += int(table[min(n, len(table) - 1)])
        return min(tot, fx.MAX_BAB)

    def abilities_at(self, L: int) -> dict:
        r = self._ab.get(L)
        if r is None:
            b = self.b
            r = {}
            unknown = not b.base_stats
            rmods = (self.race.get("abilities") or {})
            for short, full in bm.ABILITY_ABBR.items():
                if unknown:
                    r[full] = 30.0           # [D] unknown creation scores: ability prerequisites cannot be judged, assume met
                    continue
                v = b.base_stats.get(full, 8) + rmods.get(short, 0)
                v += sum(1 for lv, ab in (b.ability_level_ups or {}).items() if ab == full and int(lv) <= L)
                v += min(self.inp.tomes.get(full, 0), tome_cap(L))
                r[full] = float(v)
            self._ab[L] = r
        return r

    # -- feats
    def completionist(self, lives: dict) -> bool:
        have = (lives or {}).get("class") or {}
        groups: dict = {}
        for name, cls in self.D.classes.items():
            if cls.get("not_heroic") or name == "Unknown":
                continue
            groups.setdefault(cls.get("base_class") or name, []).append(name)
        return bool(groups) and all(any(int(have.get(mm, 0) or 0) >= 1 for mm in mem) for mem in groups.values())

    def racial_completionist(self, lives: dict) -> bool:
        """Three past lives of every non-iconic race that allows past lives (the Builder rule, as in ``stats.base``)."""
        have = (lives or {}).get("race") or {}
        if have.get("Wood Elf"):        # shares the Past Life: Elf feat, so the lives add up (engine loop 97)
            have = {**have, "Elf": int(have.get("Elf", 0) or 0) + int(have["Wood Elf"] or 0)}
        needed = [n for n, r in self.D.races.items() if not r.get("iconic_classes") and not r.get("no_past_life")]
        return bool(needed) and all(int(have.get(n, 0) or 0) >= 3 for n in needed)

    def past_life_feats(self) -> collections.Counter:
        g = getattr(self, "_plf", None)
        if g is None:
            g = collections.Counter()
            lives = self.inp.lives
            for cat, kind in _PAST_KIND.items():
                table = self.idx.past_life_keys.get(kind, {})
                for name, n in ((lives or {}).get(cat) or {}).items():
                    words = bm._clean(name).split(" ")
                    for start in range(len(words)):
                        hit = table.get(bm._key(" ".join(words[start:])))
                        if hit:
                            g[hit] += int(n)       # Elf and Wood Elf share one feat: their lives add up
                            break
            for hit in list(g):                    # Elf + Wood Elf lives share one feat: capped at its max_times (engine loop 97)
                f = self.D.feats.get(hit) or {}
                g[hit] = min(g[hit], int(f.get("max_times") or 3)) if f.get("acquire") == "RacialPastLife" else g[hit]
            if self.level >= 3 and self.completionist(lives) and "Completionist" in self.D.feats:
                g["Completionist"] = 1
            if self.racial_completionist(lives) and "Racial Completionist" in self.D.feats:
                g["Racial Completionist"] = 1
            self._plf = g
        return g

    def granted_base(self, L: int) -> collections.Counter:
        """Automatic feats at character level ``L``: race, class (by class level), Epic/Legendary, past lives."""
        r = self._gr.get(L)
        if r is None:
            D = self.D
            r = collections.Counter()
            for af in self.race.get("auto_feats", []) or []:
                if af.get("level", 1) <= max(L, 1):
                    r[af["feat"]] = 1
            for c, n in self.class_counts(L).items():
                for af in (D.classes.get(c) or {}).get("auto_feats", []) or []:
                    if af["level"] <= n:
                        r[af["feat"]] += 1
            for name in list(r):
                f = _feat(D, name)
                top = int((f or {}).get("max_times") or 1)
                if r[name] > top:
                    r[name] = top
            for n, c in self.past_life_feats().items():
                r[n] = c
            self._gr[L] = r
        return r

    def ctx(self, L: int, owned: dict, skills=None) -> "fx.Context":
        return fx.Context(total_level=self.level, eval_level=L, class_levels=self.class_counts(L),
                          base_class_levels=self.base_counts(L), abilities_base=self.abilities_at(L), bab=self.bab_at(L),
                          feats=owned, feats_trained=owned, race=self.b.race or "", alignment=self.alignment or "",
                          skills=skills or {}, data=self.D, classes_by_level=self.cbl)

    def owned_at(self, L: int, chosen) -> dict:
        """Feats owned at level ``L``: granted + chosen + automatic-acquire feats whose conditions hold."""
        memo = self.idx.owned_memo
        try:
            fixed = self._owned_key
            if fixed is None:               # what does not change with the level: judged once per model
                fixed = self._owned_key = (self.level, self.b.race or "", self.alignment or "", tuple(self.cbl),
                                           tuple(sorted(self.past_life_feats().items())))
            key = (L, fixed, tuple(self.abilities_at(L).values()), tuple(chosen.items()))     # insertion order kept: it fixes the order of the returned dict
            hit = memo.get(key)
        except TypeError:                   # keys that do not sort or hash: judged from scratch
            key = hit = None
        if hit is not None:
            return dict(hit)
        own = dict(self.granted_base(L))
        for k, v in chosen.items():
            own[k] = own.get(k, 0) + v
        ctx = self.ctx(L, own)
        for name in self.idx.auto_acquire:
            if own.get(name) or name in ("Completionist", "Racial Completionist"):
                continue                    # the two Completionists need past lives: granted by past_life_feats only
            f = self.D.feats.get(name) or {}
            if fx.reqs_met(f.get("auto_acquire"), ctx):
                own[name] = 1
        if key is not None:
            if len(memo) >= OWNED_MEMO_MAX:
                memo.clear()
            memo[key] = dict(own)
        return own

    # -- requirement evaluation with the module's own Enhancement / Exclusive / Skill handlers
    def req_ok(self, r: dict, ctx, owned_enh) -> bool:
        t = r["type"]
        if t == "Exclusive":
            return True
        if t == "Skill":
            return True
        if t == "Enhancement" and owned_enh is not None:
            items = r.get("item") or []
            if not items:
                return False
            need = int(r.get("value") or 1)
            have = owned_enh.get(items[0], {})
            if len(items) > 1:
                return have.get(items[1], 0) >= need
            return have.get(None, 0) >= need
        return fx.requirement_met(r, ctx)

    def unmet(self, reqs, ctx, owned_enh=None) -> list:
        """Unmet parts of a requirement block: ``[("all", req) | ("one_of", [req...]) | ("none_of", [req...])]``."""
        out = []
        if not reqs:
            return out
        for r in reqs.get("all") or ():
            if not self.req_ok(r, ctx, owned_enh):
                out.append(("all", r))
        for g in reqs.get("one_of") or ():
            if g and not any(self.req_ok(r, ctx, owned_enh) for r in g):
                out.append(("one_of", list(g)))
        for g in reqs.get("none_of") or ():
            hit = [r for r in g if self.req_ok(r, ctx, owned_enh)]
            if hit:
                out.append(("none_of", hit))
        if not out:
            for r in reqs.get("all") or ():
                if r["type"] == "Skill" and r.get("item"):
                    self.skills_needed[r["item"][0]] = max(self.skills_needed.get(r["item"][0], 0), float(r.get("value") or 0))
        return out


def _describe(unmet: list) -> str:
    parts = []
    for kind, r in unmet:
        if kind == "all":
            parts.append(_req_text(r))
        elif kind == "one_of":
            parts.append("one of (" + " | ".join(_req_text(x) for x in r) + ")")
        else:
            parts.append("excluded by (" + " | ".join(_req_text(x) for x in r) + ")")
    return "; ".join(parts)


# --------------------------------------------------------------------------- feat slots and matching

_SLOT_ALIAS = {ALTER_DARK_GIFT: "Dark Gift"}       # [M] the optional swap slot takes the Dark Gift feats, KB 65/107, 2026-11-06


def _slot_supply(m: "_Model") -> list[dict]:
    """Every feat slot of the build up to its level: ``{"level", "type", "source", "order"}`` (class slot levels are CLASS levels)."""
    D = m.D
    sup: list[dict] = []
    for lv in STD_FEAT_LEVELS:
        if lv <= m.level:
            sup.append({"level": lv, "type": "Standard", "source": "standard"})
    for s in m.race.get("feat_slots", []) or []:
        sup.append({"level": int(s["level"]), "type": s["type"], "source": "race"})
    seen: collections.Counter = collections.Counter()
    for i, c in enumerate(m.cbl):
        if i + 1 > m.level:
            break
        seen[c] += 1
        for s in (D.classes.get(c) or {}).get("feat_slots", []) or []:
            if s["level"] == seen[c]:
                sup.append({"level": i + 1, "type": s["type"], "source": f"class:{c}"})
    for L in range(21, m.level + 1):
        cn, n = ("Epic", L - 20) if L <= 30 else ("Legendary", L - 30)
        for s in (D.classes.get(cn) or {}).get("feat_slots", []) or []:
            if s["level"] == n:
                sup.append({"level": L, "type": s["type"], "source": "epic" if L <= 30 else "legendary"})
    if m.level >= ALTER_DARK_GIFT_LEVEL:
        sup.append({"level": ALTER_DARK_GIFT_LEVEL, "type": ALTER_DARK_GIFT, "source": "alter", "optional": True})
    for i, s in enumerate(sup):
        s["order"] = i
    sup.sort(key=lambda s: (s["level"], s["order"]))
    return sup


_APPROX_RE = None


def _approx_feats(b) -> dict:
    """Feats the loader matched approximately: ``{matched name: author's text}`` read from the build warnings (data gap)."""
    global _APPROX_RE
    import re
    if _APPROX_RE is None:
        _APPROX_RE = re.compile(r"^\[feats\].*approx[^:]*:\s*(.+?)\s*->\s*(.+?)\s*$", re.I)
    out = {}
    for w in b.warnings or ():
        m_ = _APPROX_RE.match(str(w))
        if m_:
            out[m_.group(2)] = m_.group(1)
    return out


def _feat_fits(idx: LegalIndex, ft: dict, slot_type: str, groups=None) -> bool:
    """A feat may fill a slot when the slot type is one of its groups (``groups`` = the effective groups, including the
    conditional ones that hold for the build) or one of the slot's ``choices`` (trap L5-1)."""
    g = groups if groups is not None else (ft.get("groups") or ())
    t = _SLOT_ALIAS.get(slot_type, slot_type)
    return t in g or slot_type in g or ft["name"] in idx.slot_choices.get(slot_type, ())


def _eff_groups(ft: dict, ctx) -> list:
    """Feat groups plus the ``conditional_groups`` whose requirements hold in ``ctx`` (e.g. a Follower-of feat becomes a
    Standard feat for a Sacred Fist) [E] cache feats.conditional_groups."""
    g = list(ft.get("groups") or ())
    for cg in ft.get("conditional_groups") or ():
        if fx.reqs_met(cg.get("requirements"), ctx):
            g += [x for x in cg.get("groups") or () if x not in g]
    return g


def _kuhn(options: list[list[int]]) -> list:
    """Maximum bipartite matching; ``options[i]`` = acceptable slots of feat i by preference. Returns slot per feat or None."""
    owner: dict[int, int] = {}

    def attempt(i: int, seen: set) -> bool:
        for s in options[i]:
            if s not in owner:
                owner[s] = i
                return True
        for s in options[i]:
            if s in seen:
                continue
            seen.add(s)
            if attempt(owner[s], seen):
                owner[s] = i
                return True
        return False

    for i in sorted(range(len(options)), key=lambda k: (len(options[k]), k)):
        attempt(i, set())
    res: list = [None] * len(options)
    for s, i in owner.items():
        res[i] = s
    return res


def _match_slots(idx: LegalIndex, feats: list[dict], slots: list[dict]) -> list:
    """Assign feats (``{"ft", "label"}``) to ``slots`` of one level: a declared label is a hint (tried first), not the authority."""
    options = []
    for f in feats:
        ok = [j for j, s in enumerate(slots) if _feat_fits(idx, f["ft"], s["type"], f.get("groups"))]
        ok.sort(key=lambda j: (0 if slots[j]["type"] == f.get("label") else 1, 1 if slots[j].get("optional") else 0, j))
        options.append(ok)
    return _kuhn(options)


def feat_slots(build, data=None) -> list[dict]:
    """The slots of a build: ``[{"level","type","source","choices"}]`` (class slot levels converted to character levels)."""
    D = data if data is not None else cache.load()
    rep = _Report("lenient")
    m = _Model(build, D, Access.from_build(build), rep)
    return [{"level": s["level"], "type": s["type"], "source": s["source"],
             "choices": sorted(m.idx.slot_choices.get(s["type"], ()))} for s in m.supply]


_SKELETON_FIELDS: dict = {}     # build class -> the field names :func:`skeleton_key` reads, filled at the first call
GRANTED_MEMO_MAX = 2048        # [D] entries of LegalIndex.granted_memo before it is cleared (a Counter of about 70 feats), engine loop 51, 2026-12-15


def skeleton_key(build, *extra):
    """Key of everything a check that ignores the gear text reads: the sha1 of the pickled build fields but ``gear_text``, then ``extra`` (access, level...).
    The digest, not the pickle, is stored: a pickle is about 12 KB and the memos hold thousands of keys. ``None`` when a part cannot be pickled (the
    caller then makes the plain call)."""
    names = _SKELETON_FIELDS.get(type(build))
    if names is None:
        names = _SKELETON_FIELDS[type(build)] = tuple(f.name for f in dataclasses.fields(build) if f.name != "gear_text")
    try:
        return hashlib.sha1(pickle.dumps(([getattr(build, n) for n in names], extra), 4)).digest()
    except Exception:                                   # noqa: BLE001 - an unpicklable field: no memo
        return None


def granted_feats(build, level, data=None, access=None) -> collections.Counter:
    """:func:`_granted_feats` through a memo on the legal index (engine loop 51): builds that differ only in their gear text share the answer, and each
    call gets its own Counter."""
    D = data if data is not None else cache.load()
    acc = access or Access.from_build(build)
    key = skeleton_key(build, acc, level)
    memo = index(D).granted_memo
    hit = memo.get(key) if key is not None else None
    if hit is not None:
        return collections.Counter(hit)
    out = _granted_feats(build, level, D, acc)
    if key is not None:
        if len(memo) >= GRANTED_MEMO_MAX:
            memo.clear()
        memo[key] = dict(out)
    return out


def _granted_feats(build, level, data=None, access=None) -> collections.Counter:
    """Feats the build owns without choosing them at ``level``: race, class, Epic/Legendary, past lives, automatic-acquire,
    and the feats granted by its purchased enhancements and destinies. Those purchases carry no level, so they are counted
    only when ``level`` reaches the build's own level (a build judged at its own declared level owns what its declared trees
    grant; level 34 for a level-34 file) or 36; a question about an earlier level (the leveling path) must not see grants bought later.
    The memo key of :func:`granted_feats` holds both the build (its level) and ``level``."""
    D = data if data is not None else cache.load()
    acc = access or Access.from_build(build)
    rep = _Report(acc.mode)
    m = _Model(build, D, acc, rep)
    g = collections.Counter(m.owned_at(level, {}))
    if level >= min(36, int(build.level or 36)):
        for name in _enhancement_grants(m):
            g[name] = max(g[name], 1)
    return g


def _grant_names(it: dict, sel) -> list[str]:
    """Feats named by the ``GrantFeat`` effects of an element and of the selection taken on it."""
    effs = list(it.get("effects") or [])
    for s in it.get("selections", []) or []:
        if s.get("name") == sel:
            effs += list(s.get("effects") or [])
    out = []
    for eff in effs:
        if "GrantFeat" in (eff.get("types") or ()):
            out += list(eff.get("items", []))
    return out


def _enhancement_grants(m: "_Model") -> list[str]:
    """Feats granted by the purchased elements and selections (granted at the end, level 36 only)."""
    out = []
    for e in list(m.b.enhancements) + list(m.b.destinies):
        if e.get("unresolved"):
            continue
        it = m.idx.items_by_tree.get(e.get("tree"), {}).get(e.get("internal"))
        if it:
            out += [n for n in _grant_names(it, e.get("selection")) if n in m.D.feats]
    return out


def context_at(build, level, owned=None, data=None, access=None) -> "fx.Context":
    """An :class:`effects.Context` of the build at ``level`` (feats = granted + ``owned``)."""
    D = data if data is not None else cache.load()
    acc = access or Access.from_build(build)
    m = _Model(build, D, acc, _Report(acc.mode))
    return m.ctx(int(level), m.owned_at(int(level), _owned_counter(owned)))


def explain_feat(build, feat, level, owned, data=None, access=None):
    """``(ok, reasons)``: whether ``feat`` can be taken at ``level`` given ``owned`` feats, and the unmet requirements."""
    D = data if data is not None else cache.load()
    acc = access or Access.from_build(build)
    m = _Model(build, D, acc, _Report(acc.mode))
    ft = _feat(D, feat)
    if ft is None:
        return False, [f"unknown feat {feat!r}"]
    own = m.owned_at(int(level), _owned_counter(owned))
    n = own.get(ft["name"], 0)
    reasons = []
    if n >= int(ft.get("max_times") or 1):
        reasons.append(f"already owned {n} time(s) (max {ft.get('max_times')})")
    um = m.unmet(ft.get("requirements"), m.ctx(int(level), own))
    reasons += [_describe([u]) for u in um]
    return not reasons, reasons


# --------------------------------------------------------------------------- constructive primitives: feats

def _owned_counter(owned) -> collections.Counter:
    if owned is None:
        return collections.Counter()
    if isinstance(owned, dict):
        return collections.Counter({k: int(v) for k, v in owned.items()})
    return collections.Counter(owned)


def _slot_of(slot) -> tuple[int, str]:
    if isinstance(slot, dict):
        return int(slot.get("level", 36)), slot["type"]
    if isinstance(slot, (tuple, list)):
        return int(slot[0]), slot[1]
    return 36, str(slot)


def _slot_options(m: "_Model", L: int, typ: str, own, free=(), first: bool = False, only=None) -> list[str]:
    """Feats a slot ``typ`` at level ``L`` could take given the feats owned there (``own``): trainable, fit the slot, not at
    ``max_times`` (except the feats in ``free``), prerequisites met; ``first`` stops at the first feat found (alphabetical order, so the answer is deterministic); ``only`` restricts
    the candidates to those names. Shared by
    :func:`feat_options` and the empty-slot warning (B5)."""
    D = m.D
    ctx = m.ctx(L, own)
    reserved = dict(m.skills_needed)               # m.unmet records Skill requirements: merely considered feats must not reserve points
    alias = _SLOT_ALIAS.get(typ, typ)
    names = set(m.idx.feats_by_group.get(typ, ())) | set(m.idx.feats_by_group.get(alias, ())) | set(m.idx.slot_choices.get(typ, ()))
    cond = getattr(m.idx, "_cond_feats", None)
    if cond is None:
        cond = m.idx._cond_feats = tuple(n for n, f in D.feats.items() if f.get("conditional_groups"))
    names.update(cond)
    if only is not None:
        names &= set(only)
    out = []
    for n in sorted(names) if first else names:
        ft = D.feats.get(n)
        if ft is None or ft.get("acquire") != "Train":
            continue
        if not _feat_fits(m.idx, ft, typ, _eff_groups(ft, ctx)):
            continue
        if own.get(n, 0) >= int(ft.get("max_times") or 1) and n not in free:
            continue
        if m.unmet(ft.get("requirements"), ctx):
            continue
        out.append(n)
        if first:
            break
    m.skills_needed.clear()
    m.skills_needed.update(reserved)
    return sorted(out)
