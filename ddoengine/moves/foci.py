"""Spell schools and elements of a caster's foci (round 3): ``spell_profile``, ``focus_off_rotation``, ``retarget_candidate``.
Depends on ``commit`` and ``repair_feats``; the spell modules are imported late."""
from __future__ import annotations

import collections
import dataclasses

from .. import objectives

from .constants import SCHOOLS, FOCUS_MIN_SHARE, FOCUS_FAMILIES, FOCUS_DEAD_SHARE
from .core import Candidate, _sorted_feats, _rec, _compact, _reconcile
from .gate import _log
from .repair_feats import _fill_empty_slots
from .commit import _finalize

def spell_profile(ctx, build):
    """School and damage-element shares of the spell rotation of ``build``: ``{"schools": {school: share}, "elements": {element: share}}``,
    or ``None`` when it cannot be rotated. ``spells.spell_rotation`` ``per_spell`` shares; the school and damage type of each spell come
    from ``spells.tables``. A Spell Focus only raises the DCs of its own school and an Epic Spell Power only its own element, so a focus
    outside the rotation is dead spend (round 3, finding 8). One rotation costs 1-2 s: it is read for the proposals only, not per move.
    [D] 2026-11-07"""
    try:
        from .. import scenario as scenario_mod, spells, stats as stats_mod
        scn = getattr(ctx.intent, "scenario", None) or (ctx.intent.get("scenario") if isinstance(ctx.intent, dict) else None) or "P_reaper"
        sc = scenario_mod.get(scn)
        table = spells.tables()[0]
        schools: collections.Counter = collections.Counter()
        elements: collections.Counter = collections.Counter()
        rot = spells.spell_rotation(build, stats_mod.compute(build, sc), scenario=sc)
        for row in rot.get("per_spell") or []:
            ent = table.get(row.get("spell")) or {}
            w = float(row.get("share") or 0.0)
            if ent.get("school") in SCHOOLS:
                schools[ent["school"]] += w
            for part in ent.get("parts") or []:
                if part.get("damage"):
                    elements[part["damage"]] += w / max(1, len(ent["parts"]))
        return {"schools": dict(schools), "elements": dict(elements)} if schools else None
    except Exception:                                                  # noqa: BLE001 - no profile, no retargeting
        return None


def focus_off_rotation(build, ctx, prof=None) -> list:
    """Round 4 (expert review): the school-bound focus picks of ``build`` (Spell Focus, Greater Spell Focus, Spell Specialty feats and the
    school choices of the destiny focus elements) that sit on a school the spell rotation barely casts, as ``[{"pick", "school", "share"}]``.
    Disclosure only, no move: the destiny focus elements are exclusive per school, so a second and third element cannot all follow the rotation
    (:func:`_retarget_foci`). A Spell Focus only raises the DCs of its own school [E] cache feat text; no scenario target carries a sourced saving
    throw, so the objective prices no DC at all (src#maint-notes-spells, "Spell DC: wired but inactive") and these picks are unpriced either way.
    An Epic Spell Power is not listed: each one also gives +5% Universal spell critical damage [E] cache effects. ``[]`` when the rotation cannot be read."""
    prof = prof if prof is not None else spell_profile(ctx, build)
    if not prof:
        return []
    share = prof["schools"]
    out = []
    for f in build.feats or []:
        n = f.get("name") or ""
        for fam in FOCUS_FAMILIES:
            if n.startswith(fam + ": ") and share.get(n.split(": ", 1)[1], 0.0) < FOCUS_DEAD_SHARE:
                out.append({"pick": n, "school": n.split(": ", 1)[1], "share": round(share.get(n.split(": ", 1)[1], 0.0), 3)})
    for grp in (build.enhancements or [], build.destinies or []):
        for e in grp:
            item, sel = str(e.get("item")), e.get("selection")
            if ("Spell Focus" in item or "Spell Specialty" in item) and sel:
                school = next((s_ for s_ in SCHOOLS if s_ in sel), None)
                if school and share.get(school, 0.0) < FOCUS_DEAD_SHARE:
                    out.append({"pick": f"{e.get('tree')}/{item}: {sel}", "school": school, "share": round(share.get(school, 0.0), 3)})
    return out


def retarget_candidate(cand: "Candidate", ctx) -> "Candidate | None":
    """The candidate with its spell foci moved to the schools and elements its own rotation casts (:func:`_retarget_foci`), or ``None``
    when nothing changes or the result is not legal. Used on the proposals only (generate, before tier 2); provenance
    ``repair:normalize`` for the renamed feats."""
    log: list = []
    nb, ch = _retarget_foci(cand.build, ctx, log, prof=spell_profile(ctx, cand.build))
    if not ch or not ctx.check(nb)["ok"]:
        return None
    old = collections.Counter(f["name"] for f in cand.build.feats or [])
    recs = []
    for f in nb.feats or []:
        if old.get(f["name"], 0) > 0:
            old[f["name"]] -= 1
        else:
            recs.append(_rec("feat", f"{f['name']}@{int(f['level'])}", "repair:normalize", "repair", (), added=True, reason="feat.focus_school"))
    out = Candidate(nb, cand.gear, _compact(tuple(cand.prov) + tuple(recs)), objectives.fingerprint(nb))
    return _finalize(_reconcile(cand.prov, out, ctx, "normalize"))


def _focus_feat_renames(names: list, taken: set, ctx, prof: dict, order: list, main: set) -> dict:
    """Spell Focus / Greater Spell Focus / Spell Specialty feats of ``names`` whose school is outside ``main``, mapped to the feat of the
    best school the rotation casts. ``taken`` (the feat names in play) is updated in place. Returns ``{old name: new name}``."""
    new_name: dict = {}
    sf_schools = {n.split(": ", 1)[1] for n in names if n.startswith("Spell Focus: ")}
    mapping: dict = {}
    for fam in FOCUS_FAMILIES:
        for n in names:
            if not n.startswith(fam + ": "):
                continue
            old = n.split(": ", 1)[1]
            if old in main:
                continue
            tgt = mapping.get(old) if fam == "Greater Spell Focus" else None
            if tgt is None or f"{fam}: {tgt}" in taken:
                tgt = next((s_ for s_ in order if prof["schools"].get(s_, 0.0) > 0 and f"{fam}: {s_}" not in taken and f"{fam}: {s_}" in ctx.data.feats
                            and (fam != "Spell Specialty" or s_ not in sf_schools)), None)
            if tgt and tgt != old:
                if fam == "Spell Focus":
                    mapping[old] = tgt
                    sf_schools.discard(old)
                    sf_schools.add(tgt)
                new_name[n] = f"{fam}: {tgt}"
                taken.discard(n)
                taken.add(new_name[n])
    return new_name


def _epic_power_renames(names: list, taken: set, new_name: dict, ctx, prof: dict, elem: list) -> set:
    """Epic Spell Power feats on an element the rotation barely casts: renamed into ``new_name`` (and ``taken`` updated) when another element
    qualifies, else returned as the set to drop."""
    held_esp = [n for n in names if n.startswith("Epic Spell Power: ")]
    drop_esp: set = set()
    for n in held_esp:
        el = n.split(": ", 1)[1]
        if prof["elements"].get(el, 0.0) >= FOCUS_MIN_SHARE:
            continue
        repl = next((f"Epic Spell Power: {e}" for e in elem if f"Epic Spell Power: {e}" in ctx.data.feats and f"Epic Spell Power: {e}" not in taken
                     and prof["elements"].get(e, 0.0) >= FOCUS_MIN_SHARE), None)
        if repl:
            new_name[n] = repl
            taken.discard(n)
            taken.add(repl)
        else:
            drop_esp.add(n)                                         # an element the rotation never casts: the slot goes to the best filler
    return drop_esp


def _retarget_destiny_foci(enh: list, des: list, ctx, log, prof: dict, order: list, main: set) -> bool:
    """Destiny focus elements (exclusive per school) that sit on a school outside ``main`` move to a distinct school of the rotation.
    ``enh`` and ``des`` are edited in place. Returns whether anything changed."""
    changed = False
    slots = []
    for grp in (enh, des):
        for i, e in enumerate(grp):
            if "Spell Focus" in str(e.get("item")) or "Spell Specialty" in str(e.get("item")):
                sel = e.get("selection")
                school = next((s_ for s_ in SCHOOLS if sel and s_ in sel), None)
                if school:
                    slots.append((grp, i, e, school))
    used = {sc for _g, _i, _e, sc in slots}
    for grp, i, e, school in slots:
        if school in main:
            continue
        offered = [x["name"] for x in (ctx.items(e.get("tree")).get(e.get("internal")) or {}).get("selections") or []]
        tgt = next((s_ for s_ in order if prof["schools"].get(s_, 0.0) > 0 and s_ not in used and e["selection"].replace(school, s_) in offered), None)
        if tgt:
            used.discard(school)
            used.add(tgt)
            grp[i] = dict(e, selection=e["selection"].replace(school, tgt))
            changed = True
            _log(log, "retarget", "tree", f"{e.get('tree')}/{e.get('item')}", "feat.focus_school", was=e["selection"], now=grp[i]["selection"])
    return changed


def _retarget_foci(build, ctx, log, prof=None):
    """Spell Focus / Greater Spell Focus / Spell Specialty feats, the school choices of the destiny focus elements and the Epic Spell Power
    feats that sit on a school or element the rotation (``prof``) barely casts go to the schools and elements it casts most. A school with
    ``FOCUS_MIN_SHARE`` of the damage keeps its foci. Rules of the data: Spell Specialty is excluded by the Spell Focus of its school (E,
    ``feat.none_of``), a Greater Spell Focus follows its Spell Focus, and the three destiny focus elements are exclusive per school (E,
    group "Destiny <school>"), so they take distinct schools. Returns ``(build, changed)``."""
    if not prof:
        return build, False
    order = [s_ for s_, _w in sorted(prof["schools"].items(), key=lambda kv: (-kv[1], kv[0])) if s_ in SCHOOLS]
    order += [s_ for s_ in SCHOOLS if s_ not in order]
    elem = [e for e, _w in sorted(prof["elements"].items(), key=lambda kv: (-kv[1], kv[0]))]
    main = {s_ for s_ in order if prof["schools"].get(s_, 0.0) >= FOCUS_MIN_SHARE} or set(order[:1])
    names = [f["name"] for f in build.feats or []]
    taken = set(names)
    new_name = _focus_feat_renames(names, taken, ctx, prof, order, main)
    drop_esp = _epic_power_renames(names, taken, new_name, ctx, prof, elem)
    changed = bool(new_name) or bool(drop_esp)
    feats = [dict(f, name=new_name[f["name"]]) if f["name"] in new_name else f for f in build.feats or [] if f["name"] not in drop_esp]
    if drop_esp:
        feats = _fill_empty_slots(dataclasses.replace(build, feats=_sorted_feats(feats)), list(feats), ctx, log, avoid=drop_esp)
        for n in sorted(drop_esp):
            _log(log, "drop", "feat", n, "feat.focus_school")
    for a_, b_ in sorted(new_name.items()):
        _log(log, "retarget", "feat", a_, "feat.focus_school", now=b_)
    # destiny focus elements: distinct schools (exclusive group per school)
    enh, des = list(build.enhancements), list(build.destinies)
    if _retarget_destiny_foci(enh, des, ctx, log, prof, order, main):
        changed = True
    if not changed:
        return build, False
    return dataclasses.replace(build, feats=_sorted_feats(feats), enhancements=enh, destinies=des), True
