"""Normalisation of choices and dead spend (round 3): which elements a build can use (``wielded_types``, ``element_alive``),
``_normalize_selections``, ``_retire_feats`` and the public ``normalize``. Depends on ``repair_steps`` and ``repair_feats``."""
from __future__ import annotations

import collections
import dataclasses
import re

from .. import gear, legal, objectives

from .constants import FROZEN_FEAT_SLOTS, DUMP_RANKS, RETIRE_BY_VALUE
from .core import Candidate, _sorted_feats, _tree_entries, _tree_ap, _wishes, _rebuild, _rec, _compact, _reconcile, _rehome
from .gate import _log
from .repair_steps import _stat_priority
from .repair_feats import _protected_feats, _fill_empty_slots

def _weapon_type_names(ctx) -> frozenset:
    got = getattr(ctx, "_wtypes", None)
    if got is None:
        got = ctx._wtypes = frozenset((it.get("weapon") or {}).get("type") for it in ctx.data.items.values()
                                      if (it.get("weapon") or {}).get("type"))
    return got


def wielded_types(ctx, build) -> frozenset:
    """Weapon types in the main hand and off hand of the build's gear (empty when no weapon is worn). Memoised by gear text."""
    text = build.gear_text or ""
    memo = ctx.__dict__.setdefault("_wield", {})
    got = memo.get(text)
    if got is None:
        names: set = set()
        try:
            res = gear.resolve(gear.parse(text), level=int(build.level or 36), data=ctx.data) if text.strip() else None
            for w in ((res.weapon_main, res.weapon_off) if res else ()):
                if w and w.get("type"):
                    names.add(w["type"])
        except Exception:                                      # noqa: BLE001 - an unreadable gear judges nothing
            names = set()
        got = frozenset(names)
        if len(memo) > 512:
            memo.clear()
        memo[text] = got
    return got


def _effect_scope(ctx, ef: dict):
    """Weapon type names an effect is limited to (its ``items`` and stance requirements), or ``None`` when it is not weapon-limited."""
    wt = _weapon_type_names(ctx)
    names = {i for i in ef.get("items") or [] if i in wt}
    for r in ((ef.get("reqs") or {}).get("all") or []):
        if r.get("type") == "Stance":
            names |= {i for i in r.get("item") or [] if i in wt}
    return frozenset(names) if names else None


def element_alive(ctx, wield: frozenset, tree: str, internal: str, selection) -> bool:
    """False when every effect of the element (and of its chosen selection) is limited to weapon types the build does not wield
    (Acrobat Staff Training with throwing daggers, Axe Training with a warhammer). True when nothing is known (no weapon worn) or
    when some effect is not weapon-limited. Level E on the effect data, the wielded types come from the gear."""
    if not wield:
        return True
    memo = ctx.__dict__.setdefault("_scope", {})
    key = (tree, internal, selection)
    scopes = memo.get(key)
    if scopes is None:
        it = ctx.items(tree).get(internal) or {}
        effs = list(it.get("effects") or [])
        for s in it.get("selections") or []:
            if s.get("name") == selection:
                effs += list(s.get("effects") or [])
        scopes = memo[key] = tuple(_effect_scope(ctx, ef) for ef in effs if ef.get("types") != ["GrantFeat"])
    if not scopes or any(sc is None for sc in scopes):
        return True
    return any(sc & wield for sc in scopes)


def _sel_ability(ctx, tree: str, internal: str, selection):
    it = ctx.items(tree).get(internal) or {}
    for s in it.get("selections") or []:
        if s.get("name") == selection:
            ab = {i for ef in s.get("effects") or [] if "AbilityBonus" in (ef.get("types") or []) for i in ef.get("items") or []}
            return next(iter(ab)) if len(ab) == 1 else None
    return None


def _links_of(tree: str, internal: str) -> list:
    return [(refs, mode) for t, inn, refs, mode in legal.CHOICE_LINKS if t == tree and inn == internal]


def _choice_constraints(held: dict, tn: str, inn: str) -> tuple:
    """``(forbid, must)`` of a choice element from :data:`legal.CHOICE_LINKS`: the selections its linked elements hold that it must differ
    from, and the selection it must equal (``None`` when no link holds)."""
    forbid, must = set(), None
    for refs, mode in _links_of(tn, inn):
        for r in refs:
            if held.get((tn, r)) is not None:
                if mode == "differ":
                    forbid.add(held[(tn, r)])
                else:
                    must = held[(tn, r)]
    return forbid, must


def _pick_selection(ctx, wield, prio: list, rank: dict, tn: str, inn: str, sel, opts: list, forbid: set, must) -> tuple:
    """``(new selection, reason)`` for one held choice: the best-ranked allowed ability when it sits on a dump ability or breaks a link,
    the linked selection, or the first selection that fits the wielded weapons; ``(sel, "normalize")`` when nothing changes."""
    new, why = sel, "normalize"
    ab = _sel_ability(ctx, tn, inn, sel)
    if ab is not None:
        pairs = sorted((rank.get(a2, 99), o) for o in opts for a2 in [_sel_ability(ctx, tn, inn, o)] if a2)
        ok = [p for p in pairs if p[1] not in forbid]
        if ok and (sel in forbid or rank.get(ab, 0) >= len(prio) - DUMP_RANKS) and ok[0][1] != sel:
            new = ok[0][1]
            why = "item.choice_link" if sel in forbid else "stat.dump_choice"
    elif must is not None:
        if sel != must and must in opts:
            new, why = must, "item.choice_link"
    elif wield and not element_alive(ctx, wield, tn, inn, sel):
        alive = [o for o in sorted(opts) if element_alive(ctx, wield, tn, inn, o)]
        if alive:
            new, why = alive[0], "item.engine_dead"
    return new, why


def _normalize_selections(build, ctx, log):
    """Ability choices and weapon-limited choices of the held elements. An ability choice on a dump ability (the lowest
    ``DUMP_RANKS`` of the build's stat priority) or breaking a :data:`legal.CHOICE_LINKS` rule takes the best-ranked ability the element
    offers that the links allow (Adaptability gets the primary ability, Greater Adaptability the next one). A weapon-limited choice that
    does not fit the wielded weapons takes the first selection that does (Dwarf Weapon Training: Axe Training for an axe); Weapon Training
    II-IV follows the previous tier. Returns ``(build, changed)``."""
    prio = _stat_priority(build)
    rank = {a: i for i, a in enumerate(prio)}
    wield = wielded_types(ctx, build)
    held = {(e.get("tree"), e.get("internal")): e.get("selection") for grp in ("enhancements", "destinies") for e in getattr(build, grp)}
    todo = sorted(((grp, i) for grp in ("enhancements", "destinies") for i in range(len(getattr(build, grp)))),
                  key=lambda gi: (str(getattr(build, gi[0])[gi[1]].get("tree")), str(getattr(build, gi[0])[gi[1]].get("internal"))))
    newsel: dict = {}
    for grp, i in todo:
        e = getattr(build, grp)[i]
        sel, tn, inn = e.get("selection"), e.get("tree"), e.get("internal")
        it = ctx.items(tn).get(inn) or {}
        opts = [s["name"] for s in it.get("selections") or []]
        if not sel or len(opts) < 2:
            continue
        forbid, must = _choice_constraints(held, tn, inn)
        new, why = _pick_selection(ctx, wield, prio, rank, tn, inn, sel, opts, forbid, must)
        if new != sel:
            held[(tn, inn)] = new
            newsel[(grp, i)] = new
            _log(log, "reselect", "tree", f"{tn}/{inn}", why, was=sel, now=new)
    if not newsel:
        return build, False
    return dataclasses.replace(
        build,
        enhancements=[dict(e, selection=newsel[("enhancements", i)]) if ("enhancements", i) in newsel else e for i, e in enumerate(build.enhancements)],
        destinies=[dict(e, selection=newsel[("destinies", i)]) if ("destinies", i) in newsel else e for i, e in enumerate(build.destinies)]), True


def _dead_elements(build, ctx) -> list:
    """Held elements the wielded weapons make worthless and that nothing else needs: ``[(tree, entry)]``."""
    wield = wielded_types(ctx, build)
    if not wield:
        return []
    held = {(e.get("tree"), e.get("internal")) for e in build.enhancements}
    out = []
    for e in build.enhancements:
        tn, inn = e.get("tree"), e.get("internal")
        if e.get("unresolved") or ctx.kind(tn) == "reaper" or element_alive(ctx, wield, tn, inn, e.get("selection")):
            continue
        if any(d in held for d in legal.dependents(tn, inn, ctx.data)):
            continue
        out.append((tn, e))
    return out


def _retire_sets(build, ctx) -> tuple:
    """``(dead, bad, chain_feats, held_names)`` of ``_retire_feats``: the feats the engine cannot use, the feats under a class threshold
    or in a style chain the weapons never use, every feat of a fighting-style chain, and the names the build holds."""
    dead = set(legal.dead_feats(ctx.engine, ctx.data))
    bad = {r["feat"] for r in legal.class_threshold_issues(build)}
    held_names = {f.get("name") for f in build.feats or []}
    chain_feats = {n for _cn, feats, _s in legal.STYLE_CHAINS for n in feats}
    if held_names & chain_feats and build.gear_text:                  # fighting-style chains the weapons never put in their stance (B7, finding 14)
        try:
            bad |= {n for row in legal.style_mismatch(build, ctx.data) for n in row["feats"]}
        except Exception:                                              # noqa: BLE001 - an unreadable gear judges nothing
            pass
    return dead, bad, chain_feats, held_names


def _retire_unneeded(build, ctx, dead: set, bad: set, keep: set) -> set:
    """Ids of the feat entries to retire: the dead / threshold feats nothing that stays needs (a whole chain goes in one pass)."""
    names = collections.Counter(f["name"] for f in build.feats or [])
    dependents = ctx.legal_index.feat_dependents
    gone: set = set()          # ids of the entries dropped; a feat goes once nothing that stays needs it, so a whole chain goes in one pass
    progress = True
    while progress:
        progress = False
        for f in build.feats or []:
            n = f["name"]
            if id(f) in gone or n not in (dead | bad) or n in keep or f.get("slot") in FROZEN_FEAT_SLOTS:
                continue
            if any(names.get(d, 0) for d in dependents.get(n, ())):
                continue
            gone.add(id(f))
            names[n] -= 1
            progress = True
    return gone


def _retire_one_of_dependents(build, ctx, gone: set, keep: set) -> None:
    """A held feat that needs a retired one through a one-of requirement (Overwhelming Critical wants any Improved Critical) goes too:
    its id is added to ``gone`` in place."""
    for _ in range(3):
        entries = [f for f in build.feats or [] if id(f) not in gone]
        errs = ctx.check(dataclasses.replace(build, feats=_sorted_feats(entries)))["errors"]
        more = {m.group(1) for e in errs for m in [re.match(r"\[feat\.(?:prereq|none_of)\] (.+?) at level", e)] if m}
        extra = [f for f in entries if f["name"] in more and f["name"] not in keep and f.get("slot") not in FROZEN_FEAT_SLOTS]
        if not extra:
            break
        gone |= {id(f) for f in extra}


def _log_retired(log, dropped: list, dead: set, chain_feats: set) -> None:
    for f in dropped:
        _log(log, "drop", "feat", f["name"], "feat.engine_dead" if f["name"] in dead else "feat.style_mismatch" if f["name"] in chain_feats
             else "feat.class_threshold", level=f.get("level"))


def _refill_retired(build, ctx, tmp, avoid: set, kept_names: set):
    """Fill the slots freed in ``tmp`` with fillers by value (up to four tries, a filler that fails the check is refused and the slots are
    filled again). Returns ``(new build, fill log)``, or ``None`` when no legal fill was found."""
    for _try in range(4):
        fill_log: list = []
        filled = _sorted_feats(_fill_empty_slots(tmp, list(tmp.feats), ctx, fill_log, avoid=avoid, by_value=RETIRE_BY_VALUE))
        nb = dataclasses.replace(build, feats=filled)
        errs = ctx.check(nb)["errors"]
        if not errs:
            return nb, fill_log
        # two fillers of one level can exclude each other (Spell Specialty and Spell Focus of one school): refuse the filler that failed and refill
        bad = {m.group(1) for e in errs for m in [re.match(r"\[feat\.(?:prereq|none_of)\] (.+?) at level", e)] if m}
        bad |= {n.strip() for e in errs for n in re.findall(r"Feat ([^|)]+)", e)}
        bad -= kept_names
        if not bad:
            return None
        avoid |= bad
    return None


def _retire_feats(build, ctx, log, leave_empty: bool = False):
    """Replace the feats the engine cannot use (``legal.dead_feats``) and the class-threshold feats below their threshold by the best legal
    filler of the same slot. A feat that a held element needs, or that another held feat has as a prerequisite, stays. Returns
    ``(build, changed)``. With ``leave_empty`` the freed slots stay empty (round 4: a seed's slots are then filled by the scored fill,
    ``fill_empty_feats``, which prices every filler with the engine's tier-1 objective instead of the static value prior)."""
    dead, bad, chain_feats, held_names = _retire_sets(build, ctx)
    if not (dead | bad) & held_names:
        return build, False
    keep = _protected_feats(build, ctx)
    gone = _retire_unneeded(build, ctx, dead, bad, keep)
    if not gone:
        return build, False
    _retire_one_of_dependents(build, ctx, gone, keep)
    dropped = [f for f in build.feats or [] if id(f) in gone]
    entries = [f for f in build.feats or [] if id(f) not in gone]
    tmp = dataclasses.replace(build, feats=_sorted_feats(entries))
    avoid = {f["name"] for f in dropped}
    kept_names = {f["name"] for f in entries}
    if leave_empty:                                           # the caller fills the freed slots by the tier-1 objective
        nb = dataclasses.replace(build, feats=_sorted_feats(entries))
        if not ctx.check(nb)["ok"]:
            return build, False
        _log_retired(log, dropped, dead, chain_feats)
        return nb, True
    refilled = _refill_retired(build, ctx, tmp, avoid, kept_names)
    if refilled is None:
        return build, False
    nb, fill_log = refilled
    log.extend(fill_log)
    _log_retired(log, dropped, dead, chain_feats)
    return nb, True


def normalize(cand: "Candidate", ctx, leave_empty: bool = False) -> "Candidate":
    """Deterministic clean-up of a committed child or a seed (round 3): feats the engine cannot use, class-threshold feats, ability choices
    on dump stats or against a choice link, weapon-limited elements the wielded weapons make worthless. Returns ``cand`` itself when nothing
    applies. The result is legal or ``cand`` is returned unchanged. Provenance: ``repair:normalize`` records for what changed."""
    memo = ctx.__dict__.setdefault("_norm", {})
    mkey = (cand.fp, leave_empty)
    got = memo.get(mkey)
    if got is not None:
        return cand if got is False else _rehome(got[0], got[1], cand, ctx, "normalize")
    b, log = cand.build, []
    try:
        nb, c1 = _normalize_selections(b, ctx, log)
        nb2, c2 = _retire_feats(nb, ctx, log, leave_empty=leave_empty)
        dead = _dead_elements(nb2, ctx)
        c3 = False
        for tn, e in dead:                                              # drop the dead element, the tree is refilled by the legal fill
            ents = [x for x in _tree_entries(nb2, tn, ctx) if not (x.get("internal") == e.get("internal") and x.get("selection") == e.get("selection"))]
            nb3, _res = _rebuild(nb2, tn, _wishes(ents, tn, ctx), ctx, budget=_tree_ap(_tree_entries(nb2, tn, ctx)))
            if any(x.get("internal") == e.get("internal") for x in _tree_entries(nb3, tn, ctx)):
                continue                                                 # the legal fill put it back as a prerequisite filler
            if ctx.check(nb3)["ok"]:
                nb2, c3 = nb3, True
                _log(log, "drop", "tree", f"{tn}/{e.get('item')}", "item.engine_dead")
    except Exception:                                                    # noqa: BLE001 - a clean-up never breaks a candidate
        memo[mkey] = False
        return cand
    if not (c1 or c2 or c3) or not ctx.check(nb2)["ok"]:
        memo[mkey] = False
        return cand
    fp = objectives.fingerprint(nb2)
    recs = []
    old_names = collections.Counter(f["name"] for f in b.feats or [])
    for f in nb2.feats or []:
        if old_names.get(f["name"], 0) > 0:
            old_names[f["name"]] -= 1
        else:
            recs.append(_rec("feat", f"{f['name']}@{int(f['level'])}", "repair:normalize", "repair", (), added=True))
    out = _reconcile(cand.prov, Candidate(nb2, cand.gear, _compact(tuple(cand.prov) + tuple(recs)), fp), ctx, "normalize")
    ctx.stats["normalized"] += 1
    memo[mkey] = (tuple(cand.prov), out)               # the provenance the result was built from: a later caller of the same build gets its own
    return out
