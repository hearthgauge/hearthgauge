"""The "which few gear changes help this build most" mode (``upgrades``): single swaps from the player's own gear, no whole-set solver.

From the gear the build wears, every slot gets a shortlist of replacement items (the linear model of ``linear``: stat weights at the worn set,
priced on the whole swapped set so that stacking and set tiers are seen), each shortlisted swap is evaluated with the engine's own objective
(``Problem.evaluate``, the figure of merit and floors of ``optimise``), and the best changes are picked greedily: after each pick the shortlists
are re-priced and every remaining swap is evaluated again on the set reached so far, so two changes that overlap (two items that give the same
bonus type, a set whose tier the first pick already completed) are not both counted.

Rules of a swap (every one is a hard filter, nothing is a penalty):

* the item is an allowed candidate of the slot at the build's level: ``Problem.item_allowed`` (minimum level at most the build's level, race and
  feat requirements, wear rules, weapon and off-hand kind, owned / source filters), and the swapped set adds no violation to the set it starts from (``violations``: one minor
  artifact at most, a unique ring worn once, restricted slots, no off-hand with a two-hander) and passes ``refine.fil_legal`` (filigrees);
* a two-handed main weapon takes the off-hand out of the set (it is part of the same change), a swap that leaves the set illegal is skipped;
* augments: the augments of the replaced item are moved to the new item where a slot of their kind exists (``gear.resolve_augments`` sockets
  an augment only into a compatible free slot); an augment with no slot on the new item is dropped (reported), a slot of the new item the old one
  did not fill stays EMPTY. The new item is never credited with augments the old one did not carry [M, 2026-12-22: the alternative, the best
  augments in every slot as ``optimise`` does, rewards an item for sockets the player has not filled];
* filigrees stay as worn, cut to what the new weapon / artifact allows (``search._trim_filigrees``), the loss is part of the evaluated change;
* Cannith Crafted items are not proposed unless asked (``no_craft=False``): their value sits in affixes the player must craft.

Deterministic: shortlists and picks are sorted by (value, item name), the evaluations are pure functions of the set, and ``run_parallel``
returns results in task order, so the answer does not depend on ``workers``.

Depends on ``base``, ``problem``, ``linear``, ``refine`` and ``search`` (``_seed_state``, ``_trim_filigrees``).
"""
from __future__ import annotations

import math
import os
import time

from .. import gear, gearsets
from .base import INTRINSIC_SLOTS
from .linear import item_kind, lin_state, sig, totals
from .problem import Problem, run_parallel
from .base import _is_craft
from .refine import _MOVE_SKIP, _relevant, _role_stats, fil_legal
from .search import _seed_state, _trim_filigrees

TOP_N = 3                      # changes reported by default
PER_SLOT = 10                  # [D] replacement items per slot that reach the engine (best by the linear model)
PER_SLOT_INTRINSIC = 30        # [D] same for the weapons and the armour, whose dice / armour class the linear model does not see
PER_KIND = 8                   # [D] off-hand and armour: at most this many per kind (armour type, shield type, orb) so one kind does not crowd out the others
MIN_GAIN = 0.005               # [D] smallest gain of the penalised log J that counts as an improvement (0.5 % of J): below it the swap is within what the model cannot tell apart
HIT_CAUTION = 1.25             # [D, 2026-12-22] a change that raises the attack bonus and the DPS figure by this factor is flagged: the figure is a hit-chance cliff against the assumed monster's AC (evidence D)
SCENARIO_BELOW_CAP = "P_leveling"      # [D, 2026-12-22] below level 36: an ordinary monster with no assumed armour class. The band scenario of the leveling search assumes a
                                       # high AC at each level and turned a +1 % ring of the public report into +22 % (hit-chance cliff); ``P_played`` prices damage
                                       # like the report but its target is a CR 1 dummy, where survival means nothing (a cloak read x4.7)
RANKING = 10                   # single changes listed in the ranking
Pick = gearsets.Pick


class UpgradeError(ValueError):
    """A request the mode cannot answer (message ends with a ``Fix:`` line)."""


def _default_content(level: int) -> str:
    """Role floors of the endgame solo content from level 36, the ``leveling`` content (no survival floors of Reaper play) below it [D, 2026-12-22]."""
    return "solo_r4_r7" if level >= 36 else "leveling"


def violations(P: Problem, state: dict) -> frozenset:
    """The cross-slot rules a set breaks, as tags (``refine.items_legal`` says only yes or no): more than one minor artifact, a unique ring worn
    twice, an item beside a slot its restricted slots must leave empty, an off-hand under a two-hander. A swap is legal when it adds no tag to the set
    it starts from: gear the player already wears and that breaks a rule (a sample build wears a weapon that needs empty gloves) must not make every
    swap illegal, and is not proposed by this mode, only reported."""
    D, out, arts, rings, worn = P.D, set(), 0, set(), {}
    for slot, pk in state["slots"].items():
        if pk.synth or not pk.item:
            continue
        it = D.items.get(pk.item) or {}
        worn[slot] = it
        if it.get("minor_artifact"):
            arts += 1
        if slot.startswith("Ring") and not _is_craft(pk.item):
            if pk.item in rings:
                out.add(f"ring:{pk.item}")
            rings.add(pk.item)
    if arts > 1:
        out.add("minor_artifacts")
    if "Weapon1" in worn and "Weapon2" in worn and gearsets.is_two_handed(worn["Weapon1"]):
        out.add("two_hander_with_off_hand")
    out.update(f"restricted:{slot}>{b}" for slot, it in worn.items() for b in it.get("restricted_slots") or () if b != slot and b in worn)
    return frozenset(out)


def _swap_state(P: Problem, cur: dict, slot: str, name: str, base_violations: frozenset | None = None) -> dict | None:
    """``cur`` with ``name`` in ``slot`` under the augment and filigree policy of the module docstring, ``None`` when the result is not wearable
    (it adds a rule violation to ``cur``, or the filigrees do not fit)."""
    it = P.D.items[name]
    worn = cur["slots"].get(slot)
    augs = tuple(worn.augs) if worn is not None and not worn.synth else ()
    slots = dict(cur["slots"])
    if slot == "Weapon1" and "Weapon2" in slots and gearsets.is_two_handed(it):
        slots.pop("Weapon2")                                  # a two-hander leaves no off-hand: the off-hand goes with it
    pick = Pick(name, augs)
    if augs:                                                   # keep only the augments the new item can socket: the set text must not carry the others
        socketed = tuple(rec["name"] or rec["text"] for rec in P.session.piece(slot, pick)[4] if rec["slot"] is not None)
        pick = Pick(name, socketed)
    slots[slot] = pick
    st, _cut = _trim_filigrees(P, {"slots": slots, "fil": cur.get("fil", ()), "afil": cur.get("afil", ())})
    base = violations(P, cur) if base_violations is None else base_violations
    after = violations(P, st)
    if not after <= base or any(tag.startswith("restricted:") and slot in tag[len("restricted:"):].split(">") and tag in after for tag in after):
        return None           # [E, 2026-12-22] a restricted slot the worn gear already blocks stays blocked under any new item: it cannot be worn
    return st if fil_legal(P, st) else None


def _unit(slot: str, name: str, state: dict) -> dict:
    return {"slot": slot, "item": name, "state": state}


def _shortlist(P: Problem, cur: dict, W: dict, ref_T: dict, slots, per_slot: int, per_slot_intrinsic: int) -> list[dict]:
    """The swaps of the given slots that go to the engine: per slot the best replacements by the linear value of the whole swapped set
    (``lin_state``), ties by name; the intrinsic slots keep their best per kind first."""
    out: list[dict] = []
    base = violations(P, cur)
    for slot in slots:
        worn = cur["slots"].get(slot)
        worn_names = {worn.item} if worn is not None and not worn.synth else set()
        rows = []
        for o in P.items.get(slot, ()):
            if o.name in worn_names:
                continue
            st = _swap_state(P, cur, slot, o.name, base)
            if st is None:
                continue
            rows.append((lin_state(P, st, W, ref_T), o, st))
        rows.sort(key=lambda r: (-r[0], r[1].name))
        if slot in INTRINSIC_SLOTS:
            kinds: dict = {}
            keep = []
            for r in rows:
                k = item_kind(r[1], P.D) if slot != "Weapon1" else "weapon"
                if kinds.get(k, 0) < (per_slot_intrinsic if slot == "Weapon1" else PER_KIND) and len(keep) < per_slot_intrinsic:
                    kinds[k] = kinds.get(k, 0) + 1
                    keep.append(r)
            rows = keep
        else:
            rows = rows[:per_slot]
        out += [_unit(slot, o.name, st) for _v, o, st in rows]
    return out


def _evaluate(P: Problem, states: list[dict], workers: int) -> list[dict]:
    """Engine evaluations (with the penalised score) of states, in order; one evaluation per distinct set."""
    uniq: dict = {}
    for s in states:
        uniq.setdefault(sig(s), s)
    keys = list(uniq)
    res = run_parallel(P, [("state", (uniq[k], ())) for k in keys], workers)
    by = {}
    for k, r in zip(keys, res):
        r["score"] = P.score(r)
        by[k] = r
    return [by[sig(s)] for s in states]


def _item_row(P: Problem, name: str | None, augs=()) -> dict | None:
    if not name:
        return None
    it = P.D.items.get(name) or {}
    return {"item": name, "minimum_level": int(it.get("min_level") or 0), "drop_location": it.get("drop_location") or None, "augments": list(augs)}


def _aug_plan(P: Problem, slot: str, old: Pick | None, new: Pick) -> dict:
    """What happens to the augments of the replaced item: moved to a slot of the new item, dropped (no slot), and the slots the new item leaves empty."""
    def slots_of(name):
        return [s["type"] for s in gear._item_aug_slots(P.D.items.get(name))]
    kept, dropped = [], []
    if new.augs:
        for rec in P.session.piece(slot, new)[4]:
            (kept if rec["slot"] is not None else dropped).append(rec["name"] or rec["text"])
    old_slots = slots_of(old.item) if old is not None and not old.synth else []
    new_slots = slots_of(new.item)
    return {"policy": "augments of the replaced item are moved to a free slot of their kind on the new item; the others are dropped; "
                      "slots the replaced item did not fill stay empty",
            "moved": kept, "dropped": dropped,
            "old_item_slots": len(old_slots), "old_item_filled": len(old.augs) if old is not None else 0,
            "new_item_slots": len(new_slots), "new_item_filled": len(kept), "new_item_empty": max(0, len(new_slots) - len(kept))}


def _moves(P: Problem, before: dict, after: dict, levels_after: dict, n: int = 8) -> list[dict]:
    """The sheet values that moved most between two evaluations (gains and losses), the role's own stats first; each carries its evidence letter."""
    role_stats = _role_stats(P)
    rows = []
    for k, a in after["flat"].items():
        b = before["flat"].get(k)
        if b is None or k.split(".")[0] in _MOVE_SKIP or k.endswith("_base") or isinstance(a, bool) or not isinstance(a, (int, float)):
            continue
        d = a - b
        if abs(d) < 0.5 and abs(d) < 0.005 * max(abs(a), abs(b), 1.0):
            continue
        rows.append((0 if _relevant(P, k, role_stats) else 1, -abs(d) / max(abs(a), abs(b), 10.0), k, b, a))
    rows.sort()
    return [{"stat": k, "before": round(b, 2), "after": round(a, 2), "delta": round(a - b, 2), "evidence": levels_after.get(k.split(".")[0], "E"),
             "role_stat": role == 0} for role, _r, k, b, a in rows[:n]]


def _change(P: Problem, cur: dict, cur_ev: dict, unit: dict, ev: dict, alone_ev: dict | None, start_logj: float) -> dict:
    """One reported change: slot, item out, item in, augment plan, figures before and after, index before and after."""
    slot = unit["slot"]
    old = cur["slots"].get(slot)
    new = unit["state"]["slots"][slot]
    removed = [s for s in cur["slots"] if s not in unit["state"]["slots"]]
    fil_cut = [f for f in tuple(cur.get("fil", ())) + tuple(cur.get("afil", ())) if f not in tuple(unit["state"].get("fil", ())) + tuple(unit["state"].get("afil", ()))]
    out_rows = [_item_row(P, old.item if old is not None and not old.synth else None, old.augs if old is not None else ())]
    out_rows += [_item_row(P, cur["slots"][s].item, cur["slots"][s].augs) for s in removed]
    ratio = math.exp(ev["logJ"] - cur_ev["logJ"])
    a0, a1 = cur_ev["flat"].get("weapon_main.attack_bonus"), ev["flat"].get("weapon_main.attack_bonus")
    d0, d1 = float(cur_ev["parts"].get("dps") or 0), float(ev["parts"].get("dps") or 0)
    hit_driven = bool(isinstance(a0, (int, float)) and isinstance(a1, (int, float)) and a1 > a0 and d0 > 0 and d1 / d0 >= HIT_CAUTION)
    return {"slot": slot, "hit_chance_driven": hit_driven, "target_ac": (P.sc.get("target") or {}).get("ac"), "out": [r for r in out_rows if r], "removed_slots": removed, "in": _item_row(P, new.item, new.augs),
            "augments": _aug_plan(P, slot, old, new), "filigrees_lost": fil_cut,
            "J_ratio": ratio, "sets": _sets_delta(P, cur, unit["state"]),
            "J_ratio_alone": None if alone_ev is None else math.exp(alone_ev["logJ"] - start_logj),
            "parts_before": {k: round(float(v), 4) for k, v in cur_ev["parts"].items()},
            "parts_after": {k: round(float(v), 4) for k, v in ev["parts"].items()},
            "moves": _moves(P, cur_ev, ev, ev["levels"]),
            "floors_before": _floor_state(P, cur_ev), "floors_after": _floor_state(P, ev),
            "score_gain": ev["score"] - cur_ev["score"]}


def _sets_delta(P: Problem, before: dict, after: dict) -> list[dict]:
    """The item sets whose piece count changes between two states: pieces and active tiers before and after (the engine evaluates the whole set)."""
    a, b = P.assemble(before).set_counts, P.assemble(after).set_counts
    rows = []
    for name in sorted(set(a) | set(b)):
        n0, n1 = int(a.get(name, 0)), int(b.get(name, 0))
        if n0 == n1:
            continue
        tiers = sorted(int(t["count"]) for t in (P.D.sets.get(name) or {}).get("tiers", []))
        rows.append({"set": name, "pieces_before": n0, "pieces_after": n1, "tiers_before": sum(1 for c in tiers if c <= n0),
                     "tiers_after": sum(1 for c in tiers if c <= n1), "tiers_total": len(tiers), "evidence": "E"})
    return rows


def _floor_state(P: Problem, ev: dict) -> dict:
    """Role floors of the content: stat -> ``{value, min, ok}``."""
    out = {}
    for f in P.floors():
        v = P.stat_value(ev["flat"], f["stat"])
        if v is not None:
            out[f["stat"]] = {"value": round(float(v), 2), "min": f["min"], "ok": bool(v >= f["min"])}
    return out


def upgrades(build, *, role=None, content=None, level=None, top: int = TOP_N, workers=None, dps_model: str = "build", rotation=None,
             no_craft: bool = True, profile=None, exclude_sources=(), scenario=None, per_slot: int = PER_SLOT, progress=None) -> dict:
    """The ``top`` single gear changes that help ``build`` most, found greedily (the module docstring says how and under which rules).

    ``level`` defaults to the build's own level, ``content`` to the role floors of the endgame from level 36 and the ``leveling`` content below.
    ``scenario`` defaults to ``SCENARIO_BELOW_CAP`` below level 36 and to the endgame scenario of ``optimise`` at 36. ``dps_model``: ``build`` (default: the build's own spells, ``Problem`` docs) or ``sheet`` (faster, credits every element). Returns
    ``{"changes", "ranking", "together", "independent_together", "start", "role", ...}``. Raises :class:`UpgradeError` with a ``Fix:`` line."""
    t0 = time.time()
    say = progress or (lambda m: None)
    workers = max(1, int(workers or min(4, os.cpu_count() or 1)))
    lvl = int(level if level is not None else (getattr(build, "level", None) or 36))
    if not 1 <= lvl <= 36:
        raise UpgradeError(f"level {lvl} is outside 1..36. Fix: pass --level between 1 and 36.")
    if top < 1:
        raise UpgradeError("--top must be at least 1. Fix: pass --top 3.")
    if profile is not None:
        from . import profile_filter
        profile = profile_filter.load(profile)
    P = Problem(build, role=role, level=lvl, content=content or _default_content(lvl), no_craft=no_craft, exclude_sources=exclude_sources,
                rotation=rotation, dps_model=dps_model, profile=profile, scenario_name=scenario or (SCENARIO_BELOW_CAP if lvl < 36 else None), access=profile.access() if profile is not None else None)
    start, notes = _seed_state(P)
    if start is None or not start["slots"]:
        raise UpgradeError("the build has no gear that the engine can wear, so there is nothing to swap from (" + "; ".join(notes) + "). "
                           "Fix: export the .DDOBuild with the gear set you wear equipped, or use 'gearopt' to build a set from scratch.")
    raw = P.state_from_build_gear()
    uncounted = sorted(s for s in (raw["slots"] if raw else ()) if s not in start["slots"])   # worn, but the engine cannot count the item
    if uncounted:
        notes = notes + [f"{s}: the item you wear there is not counted by the engine, so its slot is left alone: the set read as worn lacks it and "
                         f"its filigrees, and any swap there would be credited with what the real item gives you now [E, 2026-12-22]" for s in uncounted]
    P.set_reference(start)
    say(f"build {P.build.name!r}: engine {P.engine}, role {P.role}, level {P.level}, content {P.content}")
    start_ev = _evaluate(P, [start], 1)[0]
    flat_parts = sorted(k for k, v in start_ev["parts"].items() if float(v) <= 0.0)
    if flat_parts:                       # a figure the worn set does not have at all (threat below zero for a caster, no healing): a ratio against it is meaningless
        for k in flat_parts:             # [E, 2026-12-22] J multiplies figures; log(max(v, 1e-6)) turns 0 -> 5 into a gain of e^14 (a tank run gave x8212 for a pair of goggles)
            P.exps[k] = 0
        if not any(P.exps[k] for k in start_ev["parts"]):
            raise UpgradeError(f"every figure of the objective of role {P.role} is zero or negative on the gear you wear ({', '.join(flat_parts)}), so no change can be ranked. "
                               "Fix: pass --role with the role you play (caster, melee, ranged, tank...).")
        notes = notes + [f"objective: {', '.join(flat_parts)} is zero or negative on the gear you wear, so a ratio against it means nothing: it is left out of the "
                         f"objective of role {P.role} (the figure is still shown in the sheet moves) [E, 2026-12-22]"]
        start_ev = _evaluate(P, [start], 1)[0]
    P.build_candidates(None)
    t_cand = time.time() - t0
    W = P.compute_weights(start, workers, curves=False)
    ref_T = totals(P.reduce_gear(P.assemble(start)))
    t_w = time.time() - t0 - t_cand
    say(f"weights: {len(W['w'])} queries ({t_w:.1f} s), candidates {sum(len(v) for v in P.items.values())} ({t_cand:.1f} s)")
    locked = set(uncounted)
    if "Weapon1" in uncounted:       # [E, 2026-12-22] what may go in the off-hand (even an empty one) depends on the main-hand item the engine cannot read: that slot stays too
        locked.add("Weapon2")
        notes = notes + ["Weapon2: left alone too, because what the off-hand may hold depends on the main-hand item you wear and the engine cannot read it [E, 2026-12-22]"]
    cur, cur_ev, changed = start, start_ev, locked
    picks: list[dict] = []
    first: list[tuple[dict, dict]] = []                       # round 1: every shortlisted single change against the start set
    n_eval = 1
    for rnd in range(top):
        free = [s for s in P.slots if s not in changed]                 # one change per slot (a two-hander's off-hand counts as changed)
        units = _shortlist(P, cur, W, ref_T, free, per_slot, PER_SLOT_INTRINSIC)
        # a two-hander that would drop an off-hand already changed by an earlier pick is not a candidate
        units = [u for u in units if not ("Weapon2" in changed and u["slot"] == "Weapon1" and "Weapon2" not in u["state"]["slots"])]
        evs = _evaluate(P, [u["state"] for u in units], workers)
        n_eval += len(units)
        say(f"round {rnd + 1}: {len(units)} swaps evaluated ({time.time() - t0:.0f} s)")
        if rnd == 0:
            first = list(zip(units, evs))
        if not units:
            break
        best_i = max(range(len(units)), key=lambda i: (evs[i]["score"], -i))
        gain = evs[best_i]["score"] - cur_ev["score"]
        if gain < MIN_GAIN:
            break
        u, ev = units[best_i], evs[best_i]
        alone = next((e for x, e in first if x["slot"] == u["slot"] and x["item"] == u["item"]), None)
        ch = _change(P, cur, cur_ev, u, ev, alone, start_ev["logJ"])
        ch["index_before"] = 100.0 * math.exp(cur_ev["logJ"] - start_ev["logJ"])      # indexes chain: 100 = the set as worn, each step starts where the last ended
        ch["J_ratio_cumulative"] = math.exp(ev["logJ"] - start_ev["logJ"])
        ch["index_after"] = 100.0 * ch["J_ratio_cumulative"]
        picks.append(ch)
        changed.add(u["slot"])
        changed.update(ch["removed_slots"])
        cur, cur_ev = u["state"], ev
    ranking = []
    for u, e in sorted(first, key=lambda t: (-t[1]["score"], t[0]["slot"], t[0]["item"]))[:RANKING]:
        ranking.append({"slot": u["slot"], "item": u["item"], "J_ratio": math.exp(e["logJ"] - start_ev["logJ"]), "score_gain": e["score"] - start_ev["score"],
                        "improves": bool(e["score"] - start_ev["score"] >= MIN_GAIN)})
    improving = sum(1 for _u, e in first if e["score"] - start_ev["score"] >= MIN_GAIN)
    # the three independent winners applied together, for the comparison with the greedy pick (slots must not clash)
    indep = None
    ordered = sorted(first, key=lambda t: (-t[1]["score"], t[0]["slot"], t[0]["item"]))
    st_i, used = start, []
    for u, e in ordered:
        if len(used) >= len(picks) or e["score"] - start_ev["score"] < MIN_GAIN:
            break
        s2 = _swap_state(P, st_i, u["slot"], u["item"])
        if s2 is not None and all(u["slot"] != x for x in used):
            st_i = s2
            used.append(u["slot"])
    if used and len(used) == len(picks):
        e_i = _evaluate(P, [st_i], 1)[0]
        indep = {"slots": used, "J_ratio": math.exp(e_i["logJ"] - start_ev["logJ"]), "score_gain": e_i["score"] - start_ev["score"]}
    rot = None
    if P.dps_model == "build":
        try:
            rot = P.rotation_info(start)
        except Exception as exc:                          # noqa: BLE001 - said, never fatal
            rot = {"error": f"{type(exc).__name__}: {exc}"}
    together = None
    if picks:
        together = {"J_ratio": math.exp(cur_ev["logJ"] - start_ev["logJ"]), "index_before": 100.0, "index_after": 100.0 * math.exp(cur_ev["logJ"] - start_ev["logJ"]),
                    "parts_before": {k: round(float(v), 4) for k, v in start_ev["parts"].items()},
                    "parts_after": {k: round(float(v), 4) for k, v in cur_ev["parts"].items()},
                    "moves": _moves(P, start_ev, cur_ev, cur_ev["levels"], 10),
                    "floors_before": _floor_state(P, start_ev), "floors_after": _floor_state(P, cur_ev),
                    "sum_of_picks_alone": math.prod(p["J_ratio_alone"] for p in picks if p["J_ratio_alone"] is not None) if all(p["J_ratio_alone"] for p in picks) else None}
    return {
        "build": P.build.name or "", "level": P.level, "engine": P.engine, "role": P.role, "role_given": role is not None, "content": P.content,
        "scenario": P.scenario_name, "dps_model": P.dps_model, "rotation": rot, "objective": {"exponents": {k: v for k, v in P.exps.items() if v}, "evidence": "D"},
        "floors": P.floors(), "start_notes": notes, "warnings": list(P.warnings), "changes": picks, "ranking": ranking, "improving_singles": improving,
        "singles_evaluated": len(first), "together": together, "independent_together": indep,
        "no_change_helps": not picks, "min_gain": MIN_GAIN,
        "start": {k: {"item": p.item, "augments": list(p.augs)} for k, p in sorted(start["slots"].items()) if not p.synth},
        "start_filigrees": list(start.get("fil", ())) + list(start.get("afil", ())),
        "start_parts": {k: round(float(v), 4) for k, v in start_ev["parts"].items()},
        "_start_state": start, "_final_state": cur, "_problem": P,
        "seconds": round(time.time() - t0, 1), "evaluations": n_eval, "workers": workers, "evidence": "D"}
