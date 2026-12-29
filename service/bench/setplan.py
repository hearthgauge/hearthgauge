"""View "sets" of docs/bench.md: the sets that a few items changed together would complete.

A ranking (:mod:`rank`) tries one slot at a time, so it misses a set whose first piece brings little by itself. Here every item that belongs to
a set is screened once in its slot, the highest pieces are put together for each set bonus in reach, those gears are screened as a whole, the first
ones are tried again with other pieces, and the first of all are computed exactly like a state. The CPU budget stops the work cleanly:
``partial`` and a ``cursor`` that holds the screen figures and what is computed; the same steps are then gone through again from those figures."""
from __future__ import annotations

import json
import time

from ..errors import ServiceError
from . import cursor, damageview, gearview, rank as rank_mod, state, texts

SCHEMA = 1
GOALS = ("dps", "ehp")
#: CPU seconds of one answer, as for a ranking
BUDGET_S = 17.0
#: items one plan changes at most
CHANGES_MAX = 5
#: plans tried again with other pieces, and how many other choices of pieces each gets
REFINED, OTHERS = 10, 8
#: plans always computed exactly, and the most there can be; past the first, only those the screening puts above the present gear
PRICED_MIN, PRICED_MAX = 6, 12
#: bonuses of one set among the plans computed exactly (with 3, 4 and 5 pieces of one set, the others would not be seen)
PER_SET = 2
#: a place no item of a set is looked for in
_NO_SETS = ("Quiver",)


class _OutOfTime(Exception):
    """The answer used its CPU budget: what is done goes into the cursor."""


def _bad(message: str, fix: str) -> ServiceError:
    return ServiceError("bad_request", message, fix)


def parse_sets(value) -> dict:
    """``request['sets']`` checked and completed with its defaults; raises ``bad_request``."""
    if not isinstance(value, dict):
        raise _bad("sets is missing", "send sets {goal}")
    keys = ("goal", "only", "skip", "no_raid", "min_level", "locks")
    if any(k not in keys for k in value):
        raise _bad("unknown sets key", "use " + ", ".join(keys))
    out = {"goal": "dps", "only": None, "skip": None, "no_raid": False, "min_level": 0, "locks": []}
    out.update({k: v for k, v in value.items() if v is not None})
    if out["goal"] not in GOALS:
        raise _bad("sets.goal must be dps or ehp", "send one of the two")
    locks = out["locks"]
    if not isinstance(locks, list) or not all(isinstance(s, str) and s in gearview.SLOTS for s in locks):
        raise _bad("sets.locks must list slots", f"use names of {list(gearview.SLOTS)}")
    rank_mod.parse_rank({"slot": "Goggles", "what": "item", **{k: out[k] for k in ("only", "skip", "no_raid", "min_level")}})
    return out


def _mutes(name: str, augments: dict) -> bool:
    return bool((augments.get(name) or {}).get("suppress_set_bonus"))


class _Piece:
    """One item of a set in one slot."""

    __slots__ = ("slot", "name", "item", "row", "notes", "dropped", "sets")

    def __init__(self, slot: str, candidate: tuple, augments: dict):
        self.slot, (self.name, self.item, gear, self.notes, extra) = slot, candidate
        row = gear["slots"][slot]
        # an augment that takes the place of its item's set would undo what the piece is there for
        mute = [a["name"] for a in row["augments"] if a and _mutes(a["name"], augments)]
        self.row = dict(row, augments=[a for a in row["augments"] if not a or a["name"] not in mute])
        self.dropped = extra["dropped"] + mute
        self.sets = tuple(self.item["set_bonuses"])


class _Search:
    """The present gear of one request and the plans tried on it. A plan is a tuple of places in :attr:`pieces`, in order."""

    def __init__(self, raw, request: dict):
        self.spec = parse_sets(request.get("sets"))
        self.ranking = rank_mod._Ranking(raw, dict(request, rank={"slot": "Goggles", "what": "item", "no_raid": self.spec["no_raid"],
                                                                  "min_level": self.spec["min_level"]}))
        self.data, self.notes = self.ranking.data, list(self.ranking.notes)
        self.seen = (rank_mod.build_key(raw, request),
                     json.dumps([self.ranking.present, self.ranking.cond, self.ranking.engine], sort_keys=True))
        self.pieces: list = []
        self.figures: dict = {}          # plan -> screen figure of the goal (None: no figure)
        self.done: dict = {}             # plan computed exactly -> 1 a row, 0 none
        self.start, self.budget, self.worked, self.longest = time.process_time(), BUDGET_S, False, 0.0

    def out_of_time(self, more: float = 0.0) -> None:
        if self.worked and time.process_time() - self.start + more > self.budget:
            raise _OutOfTime

    # ---- what can be tried

    def find(self, run: state.Run) -> None:
        """Fill :attr:`pieces` and :attr:`goals`, ``[(set, pieces of the bonus, pieces missing)]``."""
        r, names = self.ranking, self.data.items
        only, skip = self.spec["only"], set(self.spec["skip"] or ())
        keep = None if only is None else set(only)
        among = {n: i for n, i in names.items() if i.get("set_bonuses") and (keep is None or n in keep) and n not in skip}
        r.style = run.engine
        found = []
        for slot in gearview.SLOTS:
            if slot in _NO_SETS or slot in self.spec["locks"]:
                continue
            r.spec["slot"] = slot
            before = len(r.notes)
            found += [_Piece(slot, c, self.data.augments) for c in r.items(among)]
            held = [n for n in r.notes[before:] if getattr(n, "code", "") == "held_type_only"]
            del r.notes[before:]
            if held:
                self.notes.append(texts.say("sets_held_types", "For the hands, only items of the type held now are tried."))
        self.counts = dict(getattr(run.stats.gear, "set_counts", None) or {})
        self.goals, live = [], set()
        for name in sorted({s for p in found for s in p.sets}):
            have, places = self.counts.get(name, 0), {p.slot for p in found if self.adds(p, name)}
            for count in sorted({t["count"] for t in (self.data.sets.get(name) or {}).get("tiers", [])}):
                if 1 <= count - have <= min(CHANGES_MAX, len(places)):
                    self.goals.append((name, count, count - have))
                    live.add(name)
        self.pieces = sorted((p for p in found if any(s in live and self.adds(p, s) for s in p.sets)),
                             key=lambda p: (gearview.SLOTS.index(p.slot), p.name))

    def adds(self, piece: _Piece, name: str) -> bool:
        """True when wearing this piece is one more of the set: what it takes the place of is not one already."""
        worn = self.ranking.present["slots"].get(piece.slot) or {}
        mute = any(a and _mutes(a["name"], self.data.augments) for a in worn.get("augments") or ())
        return name in piece.sets and (mute or name not in (self.ranking._worn_item(piece.slot).get("set_bonuses") or ()))

    def gear(self, plan: tuple) -> dict:
        present = self.ranking.present
        return dict(present, slots=dict(present["slots"], **{self.pieces[i].slot: self.pieces[i].row for i in plan}))

    def fits(self, plan: tuple) -> bool:
        """False when the pieces cannot be worn together: twice the same item, two minor artifacts, a slot another one closes."""
        slots = self.gear(plan)["slots"]
        worn = [row["item"] for row in slots.values()]
        records = [self.pieces[i] for i in plan]
        return (len({p.slot for p in records}) == len(plan) and all(worn.count(p.name) == 1 for p in records)
                and (not any(p.item.get("minor_artifact") for p in records)
                     or sum(bool((self.data.items.get(n) or {}).get("minor_artifact")) for n in worn) == 1)
                and not any(s in slots for p in records for s in p.item.get("restricted_slots") or () if s != p.slot))

    # ---- figures

    def screen(self, run: state.Run, plan: tuple) -> float:
        """The quick figure of the goal with a plan on, -1 when it has none (the empty plan: the present gear)."""
        from ddoengine import damage
        if plan not in self.figures:
            self.out_of_time()
            gear = self.gear(plan)

            def make():
                if self.spec["goal"] == "dps":
                    return rank_mod._screen(self.ranking, run, gear)
                build = self.ranking.candidate(gear)[0]
                return state.survival_block(build, self.ranking.cond, run.engine, run.on)["rows"][0]["ehp"]
            key = ("screen",) if self.spec["goal"] == "dps" else ("quick", "ehp")
            try:
                value = rank_mod.kept(self.seen + key + (json.dumps(gear, sort_keys=True),), make)
            except (damage.EngineUndetected, ServiceError):
                value = None
            self.figures[plan] = None if value is None else damageview.r6(value)
            self.worked = True
        got = self.figures[plan]
        return -1.0 if got is None else got

    def plans(self, run: state.Run) -> list:
        """``[(figure, set, pieces of the bonus, plan)]``, the highest figure first, one per bonus in reach."""
        alone = {i: self.screen(run, (i,)) for i in range(len(self.pieces))}
        ranked = sorted(alone, key=lambda i: (-alone[i], i))
        pools, out = {}, []
        for goal in self.goals:
            name, _count, need = goal
            if name not in pools:
                pools[name] = [i for i in ranked if self.adds(self.pieces[i], name)]
            plan = self.first(pools[name], need, alone)
            if plan:
                out.append([self.screen(run, plan), goal, plan])
        out.sort(key=lambda p: (-p[0], p[1]))
        for entry in out[:REFINED]:
            _, (name, _count, need), plan = entry
            for other in self.others(pools[name], plan, alone):
                value = self.screen(run, other)
                if value > entry[0]:
                    entry[0], entry[2] = value, other
        out.sort(key=lambda p: (-p[0], p[1]))
        kept, seen = [], []
        for value, (name, count, _need), plan in out:          # two bonuses can be reached by the same pieces
            if value > 0 and plan not in [p for p, _ in seen] and sum(n == name for _, n in seen) < PER_SET:
                seen.append((plan, name))
                kept.append((value, name, count, plan))
        return kept

    def first(self, pool: list, need: int, alone: dict) -> tuple:
        """The ``need`` pieces of the highest figures alone, one per slot, that can be worn together. A minor artifact goes on only where or
        when the one worn goes away: the plan that starts by replacing it is built too."""
        slots = self.ranking.present["slots"]
        held = next((s for s in slots if self.ranking._worn_item(s).get("minor_artifact")), None)
        seed = next((i for i in pool if self.pieces[i].slot == held), None)
        plans = [self.greedy(pool, need, ())] + ([] if seed is None else [self.greedy(pool, need, (seed,))])
        return max(plans, key=lambda p: (len(p), sum(alone[i] for i in p)))

    def greedy(self, pool: list, need: int, plan: tuple) -> tuple:
        for i in pool:
            if len(plan) == need:
                break
            if all(self.pieces[i].slot != self.pieces[j].slot for j in plan) and self.fits(plan + (i,)):
                plan += (i,)
        return tuple(sorted(plan)) if len(plan) == need else ()

    def others(self, pool: list, plan: tuple, alone: dict) -> list:
        """Plans with one piece changed for another, those of the highest figures alone first."""
        out = set()
        for i in pool[:len(plan) + 2 * OTHERS]:
            if i in plan:
                continue
            for j in plan:
                other = tuple(sorted(set(plan) - {j} | {i}))
                if self.fits(other):
                    out.add(other)
        return sorted(out, key=lambda p: (-sum(alone[i] for i in p), p))[:OTHERS]

    def price(self, plan: tuple) -> dict | None:
        """The exact figures of a plan, None when it is not a state (a switch asked for goes away with an item)."""
        gear = self.gear(plan)
        t = time.process_time()
        try:
            return rank_mod.kept(self.seen + ("price", json.dumps(gear, sort_keys=True)),
                                 lambda: {k: v for k, v in rank_mod._price(self.ranking, gear).items() if k != "run"})
        except ServiceError:
            return None
        finally:
            self.longest = max(self.longest, time.process_time() - t)
            self.worked = True

    def row(self, name: str, count: int, plan: tuple, got: dict, base: dict) -> dict:
        present = self.ranking.present["slots"]
        said = list(dict.fromkeys(n for i in plan for n in self.pieces[i].notes if getattr(n, "code", "") != "augments_dropped"))
        parts = [{"slot": p.slot, "from": (present.get(p.slot) or {}).get("item") or "", "name": p.name,
                  "min_level": int(p.item.get("min_level") or 0), "augments": p.row["augments"], "dropped": p.dropped,
                  "source": rank_mod._source("item", p.name, p.item, self.data)} for p in (self.pieces[i] for i in plan)]
        bonus = [t["description"] for t in self.data.sets[name]["tiers"] if t["count"] == count and t.get("description")]
        return {"set": name, "count": count, "have": self.counts.get(name, 0), "bonus": bonus, "parts": parts, "dps": got["dps"],
                "dps_pct": rank_mod._pct(got["dps"], base["dps"]), "ehp_pct": rank_mod._pct(got["ehp"], base["ehp"]),
                "sets_gained": rank_mod._tier_texts(got["tiers"] - base["tiers"]),
                "sets_lost": rank_mod._tier_texts(base["tiers"] - got["tiers"]), "note": " ".join(said), "note_codes": texts.codes(said)}

    # ---- the cursor

    def restore(self, doc: dict) -> None:
        """The figures of the answer that gave the cursor; anything that is not one is refused."""
        number = lambda v: v is None or (isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e15)          # noqa: E731

        def plan(text: str) -> tuple:
            out = tuple(int(x) for x in text.split(".")) if text else ()
            if len(out) > CHANGES_MAX or list(out) != sorted(set(out)) or any(not 0 <= i < len(self.pieces) for i in out):
                raise ValueError
            return out
        try:
            if not all(number(v) for v in doc["s"].values()) or not all(v in (0, 1) for v in doc["d"].values()):
                raise ValueError
            self.figures = {plan(k): v for k, v in doc["s"].items()}
            self.done = {plan(k): v for k, v in doc["d"].items()}
        except (KeyError, TypeError, ValueError, AttributeError):
            raise cursor.stale() from None

    def pack(self, mine: str) -> str | None:
        text = lambda plan: ".".join(map(str, plan))          # noqa: E731
        out = cursor.pack({"k": mine, "s": {text(k): v for k, v in self.figures.items()}, "d": {text(k): v for k, v in self.done.items()}})
        return out if len(out) <= cursor.TEXT_MAX else None


def sets(raw: bytes | None, request: dict, budget_s: float = BUDGET_S) -> dict:
    """The ``view: "sets"`` document for ``request`` and the file bytes. With ``request['cursor']``, the rows that follow those of the
    answer that gave it.

    Raises :class:`service.errors.ServiceError` for a bad request or an unreadable file."""
    from ddoengine import damage, score
    s = _Search(raw, request)
    s.budget = budget_s
    rows, partial, found = [], False, []
    with damage.stance_memo(), damage.rotation_memo():
        base, s.longest = rank_mod._base(s.ranking, raw, request)
        if s.longest > rank_mod.BASE_MAX_S:
            raise rank_mod.too_heavy()
        s.find(base["run"])
        mine = cursor.key(raw, request, [(p.slot, p.name) for p in s.pieces])
        had = cursor.unpack(request.get("cursor"), mine)
        if had is not None:
            s.restore(had)
        old_errors = {e["text"] for e in base["rules"]["errors"]}
        if old_errors:
            s.notes.append(texts.say("worn_breaks_a_rule", "The gear worn now already breaks a rule: " + base["rules"]["errors"][0]["text"]))
        if not s.goals:
            s.notes.append(texts.say("no_set_in_reach", f"No set bonus can be reached by changing {CHANGES_MAX} items or fewer with these "
                                                        "filters and what is worn now."))
        try:
            now = s.screen(base["run"], ())
            found = s.plans(base["run"])
            for n, (value, name, count, plan) in enumerate(found[:PRICED_MAX]):
                if n >= PRICED_MIN and value <= now:
                    break
                if plan in s.done:
                    continue
                s.out_of_time(1.1 * s.longest)
                got = s.price(plan)
                # the bonus must be there: the augments of the gear can add to a set too, and go away with their item
                fine = got is not None and (name, count) in got["tiers"] and not {e["text"] for e in got["rules"]["errors"]} - old_errors
                s.done[plan] = int(fine)
                if fine:
                    rows.append(s.row(name, count, plan, got, base))
        except _OutOfTime:
            partial = True
    goal = {"dps": "dps_pct", "ehp": "ehp_pct"}[s.spec["goal"]]
    rows.sort(key=lambda r: (-r[goal], len(r["parts"])))
    computed = len(s.figures) + len(s.done)
    most = 1 + len(s.pieces) + len(s.goals) + min(REFINED, len(s.goals)) * OTHERS + min(PRICED_MAX, len(s.goals))
    notes = list(dict.fromkeys(s.notes))
    return {"kind": "bench-sets", "schema": SCHEMA, "engine_version": score.engine_version(), "goal": s.spec["goal"],
            "base": {"dps": base["dps"], "ehp": base["ehp"]}, "items": len({p.name for p in s.pieces}),
            "sets": len({g[0] for g in s.goals}), "computed": computed, "of": max(computed, most) if partial else computed,
            "partial": partial, "cursor": s.pack(mine) if partial else None, "rows": rows, "notes": notes, "note_codes": texts.codes(notes)}
