"""View "slots" of docs/bench.md: what each worn slot and each filigree group brings to the Estimated DPS and to survival.

Each row is the state of the present gear with that one thing taken off, computed exactly as view "state" computes it (same conditions, and the fighting
style of the present gear, except for an emptied hand: a single weapon is not fought with as two). The stance and rotation memos are kept over all of them. The CPU budget stops the work
cleanly: the answer says ``partial`` and holds a ``cursor`` that goes on from there."""
from __future__ import annotations

import json
import time

from ..errors import ServiceError
from . import cursor, damageview, exportview, gearview, statsview, texts
from . import state as pricing
from .rank import BASE_MAX_S, _pct, _set_tiers, _tier_texts, build_key, kept, too_heavy

SCHEMA = 1
#: CPU seconds of one answer, as for a ranking (the request is read before the clock starts)
BUDGET_S = 17.0
#: most stats named per row
LOST_MAX = 6
_FILIGREES = (("weapon", "weapon_filigrees"), ("artifact", "artifact_filigrees"))
#: computed before the other slots: the ones a player looks at first, kept when the budget stops a large build
_FIRST = ("Weapon1", "Weapon2", "Armor", "Quiver")


def _numbers(sheet: dict) -> dict:
    """``{label: value}`` of the figures a player reads on the sheet."""
    values = sheet["values"]
    out = {name: values.get(key) for key, name in texts.ABILITY_NAMES.items()}
    out.update({label: values.get(vkey) for _key, label, _group, _unit, vkey, _bkeys in statsview._PLAIN})
    out.update({f"{element} Spell Power": v for element, v in (values.get("spell_power") or {}).items()})
    return {k: float(v) for k, v in out.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def _lost(before: dict, after: dict) -> list:
    """The stats that go down, the largest share of their value first; equal falls of several spell powers are one row."""
    falls = [(name, after.get(name, 0.0) - old) for name, old in before.items() if after.get(name, 0.0) - old < -1e-6]
    falls.sort(key=lambda f: (f[1] / max(abs(before[f[0]]), 1.0), f[0]))
    out, spell = [], {}
    for name, delta in falls:
        value = damageview.r6(delta)
        if name.endswith(" Spell Power") and name != "Universal Spell Power":
            if value in spell:
                spell[value]["label"] = "Spell Power of several elements"
                continue
            spell[value] = {"label": name, "value": value}
            out.append(spell[value])
        else:
            out.append({"label": name, "value": value})
    return out[:LOST_MAX]


class _Gear:
    """The present gear of a request and the states with one thing taken off."""

    def __init__(self, raw, request: dict):
        self.w = w = exportview.wanted(raw, request)
        self.key = build_key(raw, request)
        self.level = int(w.original.level or 36)
        self.engine = w.engine
        self.base = self.price(w.after)
        if self.base["seconds"] > BASE_MAX_S:
            raise too_heavy()
        self.engine = self.base["engine"]              # an emptied slot must not change how the build is said to fight

    def price(self, gear: dict) -> dict:
        """The figures of one gear, kept between requests: a slot of an unchanged gear is worked out once."""
        hands = [s for s in ("Weapon1", "Weapon2") if s in self.w.after["slots"] and s not in gear["slots"]]
        engine = self.w.engine if hands else self.engine          # an emptied hand: the style the state view finds for that gear
        key = (self.key, "slot", json.dumps([gear, self.w.cond, engine, self.w.engine], sort_keys=True))
        return kept(key, lambda: self._price(gear, engine))

    def _price(self, gear: dict, engine) -> dict:
        t = time.thread_time()          # what one pricing costs; the budget below is read from the process clock
        w = self.w
        build = gearview.apply(w.original, w.view, w.before, gear)
        removed = frozenset(s for s in ("Weapon1", "Weapon2") if s in w.before["slots"] and s not in gear["slots"])
        run = pricing.run(build, w.cond, engine, removed)
        defence = pricing.survival_block(run.build, w.cond, run.engine, run.on)
        return {"engine": run.engine, "auto": float(run.ev.get("terms", {}).get("auto") or 0), "kind": run.trace["spec"]["kind"],
                "dps": damageview.r6(run.ev["dps_total"]), "ehp": defence["rows"][0]["ehp"],
                "numbers": _numbers(run.sheet), "tiers": _set_tiers(run, w.data), "seconds": time.thread_time() - t}

    def without(self, gear: dict) -> dict:
        got, base = self.price(gear), self.base
        return {"dps": damageview.r6(got["dps"] - base["dps"]), "dps_pct": _pct(got["dps"], base["dps"]),
                "ehp_pct": _pct(got["ehp"], base["ehp"]), "lost": _lost(base["numbers"], got["numbers"]),
                "sets_lost": _tier_texts(base["tiers"] - got["tiers"])}

    def two_hands(self, slot: str) -> bool:
        item = self.w.data.items.get(self.w.after["slots"][slot]["item"]) or {}
        return (slot == "Weapon1" and "Two Handed" in ((item.get("weapon") or {}).get("groups") or ())
                and self.base["kind"] != "caster")     # a caster's figure does not come from the blade

    def moved_hand(self, slot: str, gear: dict) -> str:
        """Said when taking off the main hand leaves a weapon that the engine then reads there."""
        from ddoengine import gear as enginegear
        other = gear["slots"].get("Weapon2") if slot == "Weapon1" else None
        item = self.w.data.items.get(other["item"]) if other else None
        return texts.say("off_hand_as_main", texts.OFF_HAND_COUNTED_AS_MAIN) if item and "Weapon1" in enginegear._physical(item) else ""

    def carried(self, gear: dict) -> str:
        """What else stops counting when ``gear`` is worn instead of the present one: the filigrees that lose their carrier."""
        was = gearview.held(self.w.after, self.w.data, self.level)[0]
        now = gearview.held(gear, self.w.data, self.level)[0]
        said = [f"{len(was[key]) - len(now[key])} {kind} filigrees" for kind, key in _FILIGREES if len(now[key]) < len(was[key])]
        if not said:
            return ""
        return texts.say("filigrees_lose_carrier", f"Without it, {texts.joined(said)} cannot be held and are not counted.")


def slots(raw: bytes | None, request: dict, budget_s: float = BUDGET_S) -> dict:
    """The ``view: "slots"`` document for ``request`` and the file bytes (None for a library build or an example). With
    ``request['cursor']``, the rows that follow those of the answer that gave it.

    Raises :class:`service.errors.ServiceError` for a bad request or an unreadable file."""
    from ddoengine import damage, score
    start = time.process_time()
    with damage.stance_memo(), damage.rotation_memo():
        gear = _Gear(raw, request)
        after, base = gear.w.after, gear.base
        longest = time.process_time() - start
        notes = list(gear.w.left_out)
        not_emptied, jobs = [], []
        held = gearview.held(after, gear.w.data, gear.level)[0] if gear.w.build is not gear.w.original else after
        for kind, key in _FILIGREES:                      # first: two states at most, and the page needs both or neither
            if held[key]:
                jobs.append((kind, dict(after, **{key: []}), None))
        for slot in sorted(gearview.SLOTS, key=lambda s: s not in _FIRST):
            if slot not in after["slots"]:
                continue
            if gear.two_hands(slot):
                not_emptied.append({"slot": slot, "deals": damageview.r6(base["auto"]),
                                    "note": "A two-handed weapon is not emptied; this is what its hits deal now.",
                                    "note_code": "two_handed_kept"})
                continue
            rest = {s: r for s, r in after["slots"].items() if s != slot}
            jobs.append((slot, dict(after, slots=rest), slot))
        mine = cursor.key(raw, request, [j[0] for j in jobs])
        before = cursor.unpack(request.get("cursor"), mine) or {"d": []}
        done = before.get("d")
        if not isinstance(done, list) or not all(isinstance(n, str) for n in done):
            raise cursor.stale()
        rows, filigrees, worked = [], {"weapon": None, "artifact": None}, 0
        for name, changed, slot in jobs:
            if name in done:
                continue
            if time.process_time() - start + 1.1 * longest > budget_s and worked:
                break
            t = time.process_time()
            try:
                got = gear.without(changed)
            except ServiceError:                          # a switch asked for that goes away with the item: not a state either
                got = None
                notes.append(texts.say("switch_from_slot", f"No figure without {exportview.SLOT_NAMES.get(name, name)}: a switch set "
                                                           "in the conditions comes from it."))
            longest = max(longest, time.process_time() - t)
            worked += 1
            done = done + [name]
            if got is None:
                continue
            if slot is None:
                filigrees[name] = got
            else:
                said = [gear.carried(changed), gear.moved_hand(slot, changed)]
                said = [x for x in said if x]
                rows.append(dict(got, slot=slot, note=" ".join(said), note_codes=texts.codes(said)))
        rows.sort(key=lambda r: gearview.SLOTS.index(r["slot"]))
    partial = any(j[0] not in done for j in jobs)
    return {"kind": "bench-slots", "schema": SCHEMA, "engine_version": score.engine_version(),
            "base": {"dps": base["dps"], "ehp": base["ehp"]}, "partial": partial, "computed": len(done), "of": len(jobs),
            "cursor": cursor.pack({"k": mine, "d": done}) if partial else None, "rows": rows, "filigrees": filigrees,
            "not_emptied": not_emptied, "notes": notes, "note_codes": texts.codes(notes)}
