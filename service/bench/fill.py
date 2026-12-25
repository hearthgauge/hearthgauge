"""View "fill": the empty augment sockets and filigree places of the gear, filled one step at a time.

A step is one augment or filigree, or a few that only count together (an augment that adds a socket with what goes in it, the filigrees
that reach the next bonus of a set). Choices are screened like a ranking (:mod:`rank`), the first ones are computed exactly like a state, and a
step is taken only when the figure of the goal goes up and no rule that held is broken. A choice screened earlier is screened again only when
its earlier gain could still be the largest, so a large pool costs little after its first place. The CPU budget stops the work cleanly:
``partial`` and a ``cursor`` that holds all the state (the gear so far, what is done, the screen figures)."""
from __future__ import annotations

import heapq
import json
import re
import time

from ..errors import ServiceError
from . import cursor, damageview, explain, gearview, rank as rank_mod, state, statsview, texts

SCHEMA = 1
WHAT = ("augment", "filigree")
#: CPU seconds of one answer, as for a ranking
BUDGET_S = 17.0
#: choices of one step computed in full before it is given up
PRICED_MAX = 3
#: a second choice this close to the first on the screening is computed too (the screening leaves the abilities out)
CLOSE = 0.9
#: sockets and places one request goes through at most (an item of the game has a dozen; this only stops an endless chain of added sockets)
PLACES_MAX = 300
_LISTS = (("weapon_filigrees", "weapon"), ("artifact_filigrees", "artifact"))
#: the order the slots are filled in
_ORDER = ("Weapon1", "Weapon2", "Armor") + tuple(s for s in gearview.SLOTS if s not in ("Weapon1", "Weapon2", "Armor"))
WHY = {"nothing_fits": "Nothing in the game data fits here with these filters and what is worn.",
       "nothing_raises": "Nothing that fits here raises {goal} with what is already there.",
       "breaks_a_rule": "What would raise {goal} here breaks a rule of the game.",
       "item_unknown": "This item is not in the game data, so its sockets are not known."}


class _OutOfTime(Exception):
    """The answer used its CPU budget: what is done goes into the cursor."""


def _bad(message: str, fix: str) -> ServiceError:
    return ServiceError("bad_request", message, fix)


def parse_fill(value) -> dict:
    """``request['fill']`` checked and completed with its defaults; raises ``bad_request``."""
    if not isinstance(value, dict):
        raise _bad("fill is missing", "send fill {what, goal}")
    if any(k not in ("what", "goal", "keep", "only", "skip", "min_level") for k in value):
        raise _bad("unknown fill key", "use what, goal, keep, only, skip, min_level")
    out = {"what": list(WHAT), "goal": "dps", "keep": True, "only": None, "skip": None, "min_level": 0}
    out.update({k: v for k, v in value.items() if v is not None})
    what = out["what"]
    if not isinstance(what, list) or not 0 < len(what) <= len(WHAT) or not all(isinstance(w, str) and w in WHAT for w in what) \
            or len(set(what)) != len(what):
        raise _bad("fill.what must list augment, filigree or both", 'send e.g. ["augment"]')
    if not isinstance(out["goal"], str) or not 0 < len(out["goal"]) <= 64:
        raise _bad("fill.goal must be dps, ehp or a figure of the build", "send a key of stats")
    if not isinstance(out["keep"], bool):
        raise _bad("fill.keep must be true or false", "send true or false")
    for key in ("only", "skip"):
        v = out[key]
        if v is not None and (not isinstance(v, list) or len(v) > rank_mod.NAMES_MAX or not all(isinstance(n, str) for n in v)):
            raise _bad(f"fill.{key} must be a list of names", "send the names as the game data writes them")
    if type(out["min_level"]) is not int or not 0 <= out["min_level"] <= 40:
        raise _bad("fill.min_level must be a whole number from 0 to 40", "send a value in that range")
    return out


def _stats(run: state.Run, goal: str, cond: dict) -> dict:
    """``stats`` of view "state" for a priced state, with ``goal`` among those shown (and what a bonus of the player names)."""
    from . import _elements
    elements = _elements(run)
    if "." in goal:
        elements = list(dict.fromkeys(elements + [goal.split(".", 1)[1]]))
    return statsview.build(explain.Explainer(run.stats), run.sheet, elements, run.trace["spec"]["kind"] == "caster", run.trace["vals"],
                           [t["name"] for t in run.ev.get("toggles_on") or []], (goal, *(b["stat"] for b in cond.get("bonus") or ())))


def _sheet_value(sheet: dict, goal: str) -> float:
    """The figure ``goal`` read on a sheet alone (screening: what the fight adds is left to the full computation)."""
    values = sheet["values"]
    table, _, name = goal.partition(".")
    if name:
        value = (values.get("skills" if table == "skill" else table) or {}).get(name)
    elif goal in ("weapon_dice", "attack_bonus", "damage_bonus", "crit_faces", "crit_mult", "crit_mult_19_20"):
        key = {"weapon_dice": "w", "crit_mult_19_20": "crit_mult_1920"}.get(goal, goal)
        value = (values.get("weapon_main") or {}).get(key)
    else:
        key = next((vkey for k, _label, _group, _unit, vkey, _b in statsview._PLAIN if k == goal), goal)
        value = values.get(key)
    return float(value or 0)


def _signature(record: dict) -> tuple | None:
    """``(what it is, its amounts)`` of an augment whose effects are plain numbers; two with the same first part differ by size only.
    None when it cannot be compared that way."""
    effects = record.get("effects") or []
    if not effects or record.get("set_bonuses") or any(not e.get("amount") or e.get("dice") for e in effects):
        return None
    amounts = [float(x) for e in effects for x in e["amount"]] + [float(x) for x in record.get("level_values") or []]
    if any(x < 0 for x in amounts):
        return None
    words = lambda t: re.sub(r"[\d.]+", "#", str(t or ""))          # noqa: E731 - a tier names its size in its text
    rest = {k: v for k, v in record.items() if k not in ("name", "file", "min_level", "effects", "level_values", "levels", "description",
                                                          "effect_description", "variants")}
    rest["effects"] = [{k: v for k, v in e.items() if k not in ("amount", "raw", "display")} for e in effects]
    return json.dumps([rest, words(record.get("description")), words(record.get("effect_description"))], sort_keys=True, default=str), \
        tuple(amounts)


def _undominated(candidates: list) -> list:
    """``candidates`` of a socket without those another one gives more of, effect by effect."""
    signed = [(c, _signature(c[1])) for c in candidates]
    groups: dict = {}
    for _, sig in signed:
        if sig:
            groups.setdefault((sig[0], len(sig[1])), []).append(sig[1])
    tops = {key: [a for a in set(rows) if not any(b != a and all(y >= x for x, y in zip(a, b)) for b in rows)]
            for key, rows in groups.items()}
    out, seen = [], set()
    for c, sig in signed:
        if sig:
            if sig[1] not in tops[(sig[0], len(sig[1]))] or sig in seen:
                continue
            seen.add(sig)
        out.append(c)
    return out


class _Filling:
    """One request's gear as it gets filled."""

    def __init__(self, raw, request: dict):
        from ddoengine import damage, gear
        self.spec = parse_fill(request.get("fill"))
        self.ranking = rank_mod._Ranking(raw, dict(request, rank={"slot": "Goggles", "what": "item"}))
        self.raw, self.request = raw, request
        self.goal = self.spec["goal"]
        self.data = self.ranking.data
        self.dynamic = {t.lower() for t in gear.DYNAMIC_SLOTS} | {t.lower() for t in gear.REAPER_SLOT.values()} | {"reaper weapon", "reaper shield"}
        self.undetected = damage.EngineUndetected
        self.start, self.budget = time.process_time(), BUDGET_S
        self.worked = False
        self.price_s = 0.0
        self.memo, self.stamp = {}, 0
        self.placed, self.done, self.left, self.notes = [], set(), {}, list(self.ranking.notes)

    # ---- figures

    def out_of_time(self, more: float = 0.0) -> None:
        if self.worked and time.process_time() - self.start + more > self.budget:
            raise _OutOfTime

    def seen(self) -> tuple:
        return (rank_mod.build_key(self.raw, self.request), json.dumps([self.ranking.cond, self.ranking.engine], sort_keys=True), self.goal)

    def price(self, gear: dict) -> dict:
        """The figures of one gear, computed as view "state" does, with the rules of the gear it breaks."""
        def make():
            from ddoengine.legal import gear_check
            got = rank_mod._price(self.ranking, gear)
            run = got["run"]
            build = self.ranking.candidate(gear)[0]
            found = gear_check.check_gear(build, data=self.data, filigrees=True)["violations"]
            out = {"dps": got["dps"], "ehp": got["ehp"], "errors": [e["text"] for e in got["rules"]["errors"]],
                   "broken": {(v["code"], str(v.get("subject"))) for v in found},
                   "sets": dict(getattr(run.stats.gear, "set_counts", None) or {})}
            if self.goal in ("dps", "ehp"):
                out["goal"], out["label"] = out[self.goal], None
            else:
                stat = _stats(run, self.goal, self.ranking.cond).get(self.goal)
                out["goal"], out["label"] = (stat["value"], stat["label"]) if stat else (0, None)
            return out
        t = time.process_time()
        value = rank_mod.kept(self.seen() + ("fill", json.dumps(gear, sort_keys=True)), make)
        self.price_s = max(self.price_s, time.process_time() - t)
        return value

    def screen(self, run: state.Run, gear: dict) -> float:
        """The quick figure of the goal for one gear."""
        def make():
            if self.goal == "dps":
                return rank_mod._screen(self.ranking, run, gear)
            build = self.ranking.candidate(gear)[0]
            if self.goal == "ehp":
                return state.survival_block(build, self.ranking.cond, run.engine, run.on)["rows"][0]["ehp"]
            return _sheet_value(state.sheet_engine(build, run.scenario)[1], self.goal)
        return rank_mod.kept(self.seen() + ("quick", json.dumps(gear, sort_keys=True)), make)

    # ---- places

    def look(self, gear: dict) -> None:
        """Make the ranking's build the one wearing ``gear``, and read its sockets."""
        r = self.ranking
        r.present, r.build = gear, r.candidate(gear)[0]
        self.view = gearview.read(r.build, self.data, r._set_name())

    def sockets(self, slot: str) -> list:
        """``[(type, ordinal among its type, index, augment name or "")]`` of the item worn in ``slot``."""
        rec = self.view["placed"].get(slot)
        if rec is None or rec["item"] is None:
            return []
        out, count = [], {}
        for index, (socket, i) in enumerate(gearview.sockets_of(rec)):
            if socket is None:
                continue
            n = count[socket] = count.get(socket, -1) + 1
            out.append((socket, n, index, "" if i is None else str(rec["augments"][i]["name"] or rec["augments"][i]["text"])))
        return out

    def open_sockets(self):
        """``(slot, type, ordinal, index, augment)`` of every socket this request may fill, in filling order."""
        for slot in _ORDER:
            if slot not in self.ranking.present["slots"]:
                continue
            for socket, n, index, name in self.sockets(slot):
                if (name and self.spec["keep"]) or (not name and socket.lower() in self.dynamic):
                    continue
                yield slot, socket, n, index, name

    def capacity(self, key: str) -> tuple:
        """``(places of a filigree list that something worn can hold, the sentence that says why none or no more)``."""
        r = self.ranking
        rows = r.present[key]
        artifact = key == "artifact_filigrees"
        kind = "artifact" if artifact else "weapon"
        before = len(r.notes)
        n = 0
        while n < gearview.FILIGREE_LIMITS[kind]:
            probe = dict(r.present, **{key: (rows + [{"name": "", "rare": False}] * n)[:n]})
            other = r.present
            r.present = probe
            ok = r.holds(artifact, n)
            r.present = other
            if not ok:
                break
            n += 1
        why = r.notes[before:]
        del r.notes[before:]
        return n, why[0] if why else None

    # ---- choices

    def pool(self, slot: str, what: str, index: int) -> list:
        """The candidates a ranking of this place would try, filtered by the request."""
        r = self.ranking
        r.spec = rank_mod.parse_rank({"slot": slot, "what": what, "index": index, "min_level": self.spec["min_level"],
                                      "only": self.spec["only"], "skip": self.spec["skip"]})
        before = len(r.notes)
        out = r.candidates()
        del r.notes[before:]
        return [c for c in out if "augments_no_longer_fit" not in texts.codes(c[3])]

    def augment_options(self, slot: str, index: int) -> list:
        """``[(memo key, places it fills, gear, [(slot, name)])]`` for one socket."""
        worn = {name for _, _, _, name in self.sockets(slot) if name}
        weapon = slot if slot in ("Weapon1", "Weapon2") else ""
        item = self.ranking.present["slots"][slot]["item"]
        inline = {a["name"] for s in (self.data.items.get(item) or {}).get("augment_slots", []) for a in s.get("augments", [])}
        out = []
        for name, record, gear, _, _ in _undominated(self.pool(slot, "augment", index)):
            if name in worn and record.get("set_bonuses"):             # a set piece is not taken twice from one item
                continue
            key = f"a/{weapon}/{item if name in inline else ''}/{name}"
            out.append((key, 1, gear, [(slot, name)], record))
        return out

    def filled_grants(self, run, slot: str, option: tuple) -> tuple:
        """``option`` (an augment that adds sockets) with the choice of largest screened gain in each socket it adds."""
        from ddoengine import gear as enginegear
        key, places, gear, names, record = option
        back = self.ranking.present
        try:
            for socket in list(dict.fromkeys(enginegear._grants(record)))[:4]:
                self.look(gear)
                index = next((i for t, _, i, name in self.sockets(slot) if t == socket and not name), None)
                if index is None:
                    continue
                # keys of their own: these gains are over the gear with the socket, not over the present one
                inner = [(f"g/{socket}/{o[0]}",) + o[1:] for o in self.augment_options(slot, index) if not enginegear._grants(o[4])]
                found = self.best_of(run, inner, self.screen(run, gear), 1)
                if found:
                    gear, names, places = found[0][1][2], names + found[0][1][3], places + 1
        finally:
            self.look(back)
        return (key + "+" + ",".join(n for _, n in names[1:]), places, gear, names, record)

    def best_of(self, run, options: list, now: float, wanted: int) -> list:
        """The ``wanted`` options of largest screened gain per place, ``[(gain, option)]``. A gain screened at an earlier step is
        only screened again while it is above what was already found (:data:`memo`, key -> [gain, step])."""
        heap = []
        for n, option in enumerate(options):
            had = self.memo.get(option[0])
            heap.append((-had[0] if had else float("-inf"), n, had[1] if had else None))
        heapq.heapify(heap)
        out = []
        while heap and len(out) < wanted:
            gain, n, stamp = heapq.heappop(heap)
            option = options[n]
            if stamp == self.stamp:
                if len(self.memo[option[0]]) > 2:          # computed at this step and not taken
                    continue
                if -gain > 0:
                    out.append((-gain, option))
                    continue
                break
            self.out_of_time()
            try:
                value = (self.screen(run, option[2]) - now) / option[1]
            except (self.undetected, ServiceError):
                value = -1.0
            value = round(value, 6)
            self.memo[option[0]] = [value, self.stamp]
            self.worked = True
            heapq.heappush(heap, (-value, n, self.stamp))
        return out

    def step(self, run, current: dict, options: list) -> tuple:
        """``(option, its figures)`` of the step to take, or ``(None, why)``: the figure of the goal goes up and nothing new breaks."""
        if not options:
            return None, "nothing_fits"
        now = self.screen(run, self.ranking.present)
        found = self.best_of(run, options, now, PRICED_MAX)
        best, why = None, "nothing_raises"
        if found:                   # one check: once started, the choices of a step are compared in the same answer
            self.out_of_time(1.1 * self.price_s)
        for n, (gain, option) in enumerate(found):
            if best and (n > 1 or gain < CLOSE * found[0][0]):
                break
            try:
                got = self.price(option[2])
            except ServiceError:                        # a switch asked for that this change takes away: not a state either
                got = None
            self.worked = True
            raises = got is not None and got["goal"] > current["goal"] + 1e-9 * max(1.0, abs(current["goal"]))
            breaks = got is not None and bool(got["broken"] - current["broken"] or set(got["errors"]) - set(current["errors"]))
            if raises and not breaks:
                if best is None or got["goal"] > best[1]["goal"]:
                    best = (option, got)
            else:
                self.memo[option[0]] = [gain, self.stamp, 1]          # not at this step; the gain stays for the next ones
                if raises:
                    why = "breaks_a_rule"
        return best if best else (None, why)

    def take(self, option: tuple, got: dict, current: dict) -> None:
        for n, (slot, name) in enumerate(option[3]):
            self.placed.append([self.stamp, slot, name, 0.0 if n else rank_mod._pct(got["dps"], current["dps"]),
                                0.0 if n else rank_mod._pct(got["ehp"], current["ehp"])])
        self.stamp += 1

    # ---- the two kinds of places

    def next_socket(self):
        if len(self.done) >= PLACES_MAX:
            return None
        return next((p for p in self.open_sockets() if (p[0], p[1], p[2]) not in self.done), None)

    def fill_socket(self, run, current: dict, place: tuple) -> dict:
        from ddoengine import gear as enginegear
        slot, socket, n, index, _ = place
        options = self.augment_options(slot, index)
        options = [self.filled_grants(run, slot, o) if enginegear._grants(o[4]) else o for o in options]
        option, got = self.step(run, current, options)
        self.done.add((slot, socket, n))
        self.worked = True
        if option is None:
            self.left[(slot, socket)] = got
            for other, t, m, _, _ in list(self.open_sockets()):        # the same choices with the same gear: the same answer
                if (other, t) == (slot, socket):
                    self.done.add((other, t, m))
            return current
        self.take(option, got, current)
        self.look(option[2])
        return got

    def next_filigree(self):
        for key, kind in _LISTS:
            if (key,) in self.done:
                continue
            rows = self.ranking.present[key]
            room, why = self.capacity(key)
            if why and why not in self.notes and (room == 0 or len(rows) >= room):
                self.notes.append(why)
            if not self.spec["keep"]:
                for i in range(min(len(rows), room)):
                    if (key, i) not in self.done:
                        return key, i, room
            if len(rows) < room:
                return key, len(rows), room
        return None

    def set_options(self, key: str, singles: list, room: int, current: dict) -> list:
        """The filigrees that together reach the next bonus of a set, as one step each."""
        rows = self.ranking.present[key]
        free = room - len(rows)
        members: dict = {}
        for o in singles:
            record = o[4]
            for name in record.get("sets") or ([record["set"]] if record.get("set") else []):
                members.setdefault(name, []).append(o)
        out = []
        for name, pool in sorted(members.items()):
            have = current["sets"].get(name, 0)
            need = min((t["count"] - have for t in (self.data.sets.get(name) or {}).get("tiers", []) if t["count"] > have), default=0)
            if not 2 <= need <= min(free, len(pool)):
                continue
            chosen = sorted(pool, key=lambda o: -(self.memo.get(o[0]) or [0])[0])[:need]
            names = [o[3][0][1] for o in chosen]
            gear = dict(self.ranking.present, **{key: rows + [{"name": x, "rare": False} for x in names]})
            out.append((f"s/{key}/{name}/" + "|".join(sorted(names)), need, gear, [(key, x) for x in names], {}))
        return out

    def fill_filigree(self, run, current: dict, place: tuple) -> dict:
        key, i, room = place
        rows = self.ranking.present[key]
        counts = current["sets"]
        singles, twins = [], set()
        for name, record, gear, _, _ in self.pool(key, "filigree", i):
            same = self.ranking.same(name, record, gear, counts)
            if same in twins:
                continue
            twins.add(same)
            singles.append((f"f/{key}/{name}", 1, gear, [(key, name)], record))
        options = singles
        if i == len(rows):          # the singles first: the members of a set are picked by what each gives alone
            self.best_of(run, singles, self.screen(run, self.ranking.present), PRICED_MAX)
            options = singles + self.set_options(key, singles, room, current)
        option, got = self.step(run, current, options)
        self.worked = True
        if option is None:
            if i == len(rows):                  # nothing for the next free place: nothing for those after it either
                self.done.add((key,))
                self.left[(key, "")] = got
            else:
                self.done.add((key, i))
            return current
        self.take(option, got, current)
        if i < len(rows):
            self.done.add((key, i))
        else:
            self.done.update((key, len(rows) + n) for n in range(option[1]))
        self.look(option[2])
        return got

    # ---- the answer and the cursor

    def restore(self, doc: dict) -> None:
        """The state of the answer that gave the cursor; anything that is not one is refused."""
        number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)          # noqa: E731
        short = lambda v: isinstance(v, str) and len(v) <= 1000                             # noqa: E731
        try:
            gear = gearview.check(doc["g"], self.ranking.original, self.data)
            placed, done, left, memo, stamp = doc["p"], doc["d"], doc["e"], doc["m"], doc["t"]
            if not (all(len(p) == 5 and type(p[0]) is int and short(p[1]) and short(p[2]) and number(p[3]) and number(p[4]) for p in placed)
                    and all(0 < len(d) <= 3 and short(d[0]) and all(short(x) or type(x) is int for x in d) for d in done)
                    and all(len(e) == 3 and short(e[0]) and short(e[1]) and e[2] in WHY for e in left)
                    and all(2 <= len(v) <= 3 and number(v[0]) and type(v[1]) is int for v in memo.values()) and type(stamp) is int):
                raise ValueError
            self.placed, self.done, self.memo, self.stamp = [list(p) for p in placed], {tuple(d) for d in done}, dict(memo), stamp
            self.left = {(e[0], e[1]): e[2] for e in left}
        except (KeyError, TypeError, ValueError, AttributeError):
            raise cursor.stale() from None
        self.look(gear)

    def pack(self, mine: str) -> str | None:
        doc = {"k": mine, "g": self.ranking.present, "p": self.placed, "d": sorted(map(list, self.done), key=repr),
               "e": [[a, b, why] for (a, b), why in self.left.items()], "m": self.memo, "t": self.stamp}
        out = cursor.pack(doc)
        if len(out) > cursor.TEXT_MAX:          # the screen figures can be worked out again
            out = cursor.pack(dict(doc, m={}))
        return out if len(out) <= cursor.TEXT_MAX else None

    def rows_placed(self) -> list:
        """``placed`` with the index each augment or filigree has in the gear of the answer."""
        taken: set = set()
        out = []
        for step, slot, name, dps_pct, ehp_pct in self.placed:
            if slot.endswith("_filigrees"):
                found = [i for i, f in enumerate(self.ranking.present.get(slot) or []) if f["name"] == name]
            else:
                found = [index for _, _, index, held in self.sockets(slot) if held == name]
            index = next((i for i in found if (slot, i) not in taken), None)
            if index is None:                    # replaced by a later step
                continue
            taken.add((slot, index))
            out.append({"slot": slot, "index": index, "name": name, "dps_pct": dps_pct, "ehp_pct": ehp_pct, "step": step})
        return out

    def rows_left(self, label: str) -> list:
        out = []
        if "augment" in self.spec["what"]:
            for slot, socket, n, index, name in self.open_sockets():
                why = self.left.get((slot, socket))
                if not name and why:
                    out.append({"slot": slot, "index": index, "why": texts.say(why, WHY[why].format(goal=label))})
            for slot in _ORDER:
                rec = self.view["placed"].get(slot)
                if slot in self.ranking.present["slots"] and rec is not None and rec["item"] is None:
                    out.append({"slot": slot, "index": 0, "why": texts.say("item_unknown", WHY["item_unknown"])})
        if "filigree" in self.spec["what"]:
            for key, _ in _LISTS:
                why = self.left.get((key, ""))
                if why:
                    room = self.capacity(key)[0]
                    out += [{"slot": key, "index": i, "why": texts.say(why, WHY[why].format(goal=label))}
                            for i in range(len(self.ranking.present[key]), room)]
        return [dict(row, why_code=row["why"].code) for row in out]

    def places(self) -> int:
        """How many places are filled or still to look at."""
        n = len(self.done)
        if "augment" in self.spec["what"]:
            n += sum(1 for p in self.open_sockets() if (p[0], p[1], p[2]) not in self.done)
        if "filigree" in self.spec["what"]:
            for key, _ in _LISTS:
                if (key,) not in self.done:
                    rows = len(self.ranking.present[key])
                    n += max(0, self.capacity(key)[0] - rows)
        return n


def fill(raw: bytes | None, request: dict, budget_s: float = BUDGET_S) -> dict:
    """The ``view: "fill"`` document for ``request`` and the file bytes. With ``request['cursor']``, the filling goes on from the answer
    that gave it: ``gear``, ``placed`` and ``after`` are always those of all the answers so far.

    Raises :class:`service.errors.ServiceError` for a bad request or an unreadable file."""
    from ddoengine import damage, score
    f = _Filling(raw, request)
    f.budget = budget_s
    partial = False
    with damage.stance_memo(), damage.rotation_memo():
        start_gear = f.ranking.present
        base, price_s = rank_mod._base(f.ranking, raw, request)
        if price_s > rank_mod.BASE_MAX_S:
            raise rank_mod.too_heavy()
        run = base["run"]
        first = f.price(start_gear)
        label = {"dps": "the estimated DPS", "ehp": "physical effective hit points"}.get(f.goal) or first["label"]
        if label is None:
            raise _bad(f"this build has no figure {texts.shown(f.goal)}", "use dps, ehp or a key of stats")
        mine = cursor.key(raw, request)
        had = cursor.unpack(request.get("cursor"), mine)
        if had is None:
            f.look(start_gear)
        else:
            f.restore(had)
        if base["rules"]["errors"]:
            f.notes.append(texts.say("worn_breaks_a_rule", "The gear worn now already breaks a rule: " + base["rules"]["errors"][0]["text"]))
        current = f.price(f.ranking.present)
        try:
            while True:
                f.out_of_time()
                place = f.next_socket() if "augment" in f.spec["what"] else None
                if place:
                    current = f.fill_socket(run, current, place)
                    continue
                place = f.next_filigree() if "filigree" in f.spec["what"] else None
                if not place:
                    break
                current = f.fill_filigree(run, current, place)
        except _OutOfTime:
            partial = True
        more = f.pack(mine) if partial else None
        if "augment" in f.spec["what"] and any(not name and socket.lower() in f.dynamic for slot in f.ranking.present["slots"]
                                               for socket, _, _, name in f.sockets(slot)):
            f.notes.append(texts.say("drop_bonus_sockets", "Mythic, Reaper and Deck Curse places are bonuses an item drops with: "
                                                           "they are not filled."))
        f.notes.append(texts.say("one_step_at_a_time", "Each step is the largest one found at that place, one place after another: "
                                                       "other choices taken together can give more."))
        notes = list(dict.fromkeys(f.notes))
        figures = lambda got: {"dps": got["dps"], "ehp": got["ehp"], "goal": damageview.r6(got["goal"])}          # noqa: E731
        return {"kind": "bench-fill", "schema": SCHEMA, "engine_version": score.engine_version(), "goal": f.goal,
                "base": figures(first), "after": figures(current), "gear": f.ranking.present, "placed": f.rows_placed(),
                "left_empty": f.rows_left(label), "computed": len(f.done), "of": f.places(), "partial": partial, "cursor": more,
                "notes": notes, "note_codes": texts.codes(notes)}
