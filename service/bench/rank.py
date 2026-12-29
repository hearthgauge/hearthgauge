"""View "rank" of docs/bench.md: the candidates of one slot (items), one socket (augments) or one filigree place.

Every candidate is screened with the sheet-only damage figure plus an estimate of its on-hit effects at the hit rates of the
present state (no abilities: fast; filigrees with equal effects are computed once), then the first ones of that order are computed exactly
as a state with the change (:func:`state.run`), with survival and rules. The CPU budget stops the work cleanly: the answer says
``partial`` and holds a ``cursor`` that goes on from there (screen figures and rows done), so nothing is worked out twice."""
from __future__ import annotations

import hashlib
import json
import time
from collections import OrderedDict

from ..errors import ServiceError
from . import conditions, cursor, damageview, gearview, source, state, texts

SCHEMA = 1
WHAT = ("item", "augment", "filigree")
#: CPU seconds of one ranking, below the 20 s of the contract (the request is read before the clock starts)
BUDGET_S = 17.0
#: share of the budget the screening may always use, whatever pricing is expected to cost
SCREEN_SHARE = 0.55
LIMIT_DEFAULT, LIMIT_MAX = 25, 50
#: names a request may list to keep or to leave out
NAMES_MAX = 6000
#: CPU seconds one computation of the present gear may take; above it a ranking or a scan could not fit its budget and is refused
BASE_MAX_S = 6.0
#: rows always priced; past them, a candidate the screening does not put above the present gear is not priced
ROWS_MIN = 8
#: a difference under this many percent is said to be about the same
SAME_PCT = 0.3
#: filigree list -> words
_FIL_WORDS = {"weapon_filigrees": "weapon", "artifact_filigrees": "artifact"}


def _bad(message: str, fix: str) -> ServiceError:
    return ServiceError("bad_request", message, fix)


def parse_rank(rank) -> dict:
    """``request['rank']`` checked and completed with its defaults; raises ``bad_request``."""
    if not isinstance(rank, dict):
        raise _bad("rank is missing", "send rank {slot, what}")
    unknown = sorted(set(rank) - {"slot", "what", "index", "types", "min_level", "no_raid", "limit", "only", "skip", "bare"})
    if unknown:
        raise _bad(f"unknown rank key {texts.shown(unknown[0])}", "use slot, what, index, types, min_level, no_raid, limit, only, skip, bare")
    what, slot = rank.get("what"), rank.get("slot")
    if what not in WHAT:
        raise _bad("rank.what must be item, augment or filigree", "send one of the three")
    fil_names = ("weapon_filigrees", "artifact_filigrees", "weapon", "artifact")
    if not isinstance(slot, str) or (slot not in gearview.SLOTS and not (what == "filigree" and slot in fil_names)):
        raise _bad(f"unknown slot {texts.shown(slot)}", f"use one of {list(gearview.SLOTS)}")
    out = {"slot": slot, "what": what, "index": 0, "types": [], "min_level": 0, "no_raid": False, "limit": LIMIT_DEFAULT,
           "only": None, "skip": None, "bare": False}
    out.update({k: v for k, v in rank.items() if v is not None})
    for key, lo, hi in (("index", 0, 40), ("min_level", 0, 40), ("limit", 1, LIMIT_MAX)):
        v = out[key]
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise _bad(f"rank.{key} must be a whole number from {lo} to {hi}", "send a value in that range")
    if not isinstance(out["types"], list) or len(out["types"]) > 64 or not all(isinstance(t, str) for t in out["types"]):
        raise _bad("rank.types must be a list of item types", "send e.g. [\"Great Axe\"]")
    for key in ("only", "skip"):
        v = out[key]
        if v is not None and (not isinstance(v, list) or len(v) > NAMES_MAX or not all(isinstance(n, str) for n in v)):
            raise _bad(f"rank.{key} must be a list of names", "send the names as the game data writes them")
    for key in ("no_raid", "bare"):
        if not isinstance(out[key], bool):
            raise _bad(f"rank.{key} must be true or false", "send true or false")
    return out


def _raid(what: str, name: str, record: dict) -> bool:
    """True when getting this item, augment or filigree takes a raid. Augments and filigrees are not items: each has its own
    source reading (the item lookup would search every item name for them, which costs seconds and finds nothing)."""
    from ddoengine import itemsources
    if what == "filigree":
        return bool(itemsources.filigree_source(record)["raid"])
    if what == "augment":
        src = itemsources.augment_source(record)
        need = any if src["all_needed"] else all            # a recipe needs every quest it names, a drop any one of them
        return bool(src["alts"]) and need(a["raid"] for a in src["alts"])
    return bool(itemsources.source_of(name).get("raid"))


def _source(what: str, name: str, record: dict, data) -> dict:
    """``{where, pack, raid}`` of a row."""
    from ddoengine import itemsources

    from . import exportview
    if what == "augment":
        out = exportview.augment_source(name, data)
        return dict(out, raid=_raid(what, name, record)) if name in data.augments else out
    if what == "filigree":
        return exportview.filigree_source(name, data)
    rec = itemsources.source_of(name)
    where = texts.drop_place(record.get("drop_location"))
    return {"where": where if len(where) <= 160 else where[:157].rstrip() + "...", "pack": str(rec.get("pack") or ""),
            "raid": bool(rec.get("raid"))}


def _type_of(item: dict) -> str:
    return str((item.get("weapon") or {}).get("type") or (item.get("armor") or {}).get("type") or "")


class _Ranking:
    """The present state of one request and the changes a ranking tries on it."""

    def __init__(self, raw, request: dict):
        from ddoengine import damage

        from . import _worn_set
        self.spec = parse_rank(request.get("rank"))
        engine = request.get("engine")
        if engine is not None and (not isinstance(engine, str) or engine not in damage.ENGINES):
            raise _bad(f"unknown fighting style {texts.shown(engine)}", "use a value of build.engine.choices")
        self.engine = engine
        self.style = engine          # the style the figures are priced with; :func:`rank` sets the one read when none is sent
        self.cond = conditions.normalise(request.get("conditions"))
        self.file_build = source.load_request(raw, request)[1]
        self.data = gearview.item_data(self.file_build)
        self.view = gearview.read(self.file_build, self.data, _worn_set(self.file_build, engine))
        self.original = gearview.value_of(self.view)
        wanted = request.get("gear")
        self.present = self.original if wanted is None else gearview.check(wanted, self.original, self.data)
        self.build = gearview.apply(self.file_build, self.view, self.original, self.present)
        self.level = int(self.file_build.level or 36)
        self.notes: list = [] if self.build is self.file_build else gearview.held(self.present, self.data, self.level)[1]

    def removed(self, gear: dict) -> frozenset:
        return frozenset(s for s in ("Weapon1", "Weapon2") if s in self.original["slots"] and s not in gear["slots"])

    def candidate(self, gear: dict):
        """``(build, checked gear, emptied weapon slots)`` of a whole gear, on the same path as a state request with it."""
        checked = gearview.check(gear, self.original, self.data)
        return gearview.apply(self.file_build, self.view, self.original, checked), checked, self.removed(checked)

    def with_slot(self, row: dict) -> dict:
        return dict(self.present, slots=dict(self.present["slots"], **{self.spec["slot"]: row}))

    # ---- candidates: (name, record, gear, note, extra row keys), highest level first (a scaling augment counts as the character's)

    def candidates(self) -> list:
        out = {"item": self.items, "augment": self.augments, "filigree": self.filigrees}[self.spec["what"]]()
        only, skip = self.spec["only"], set(self.spec["skip"] or ())         # filtered before screening, so none is left unpriced
        if only is not None or skip:
            keep = None if only is None else set(only)
            out = [c for c in out if (keep is None or c[0] in keep) and c[0] not in skip]
        def level(record: dict) -> int:          # an augment whose level is chosen has minimum level 0 in the data
            return self.level if record.get("choose_level") else int(record.get("min_level") or 0)
        out.sort(key=lambda c: (-level(c[1]), c[0]))
        return out

    def _wanted(self, name: str, record: dict) -> bool:
        ml = int(record.get("min_level") or 0)
        return self.spec["min_level"] <= ml <= self.level and not (self.spec["no_raid"] and _raid(self.spec["what"], name, record))

    def _worn_item(self, slot: str) -> dict:
        row = self.present["slots"].get(slot)
        return (self.data.items.get(row["item"]) or {}) if row else {}

    def _types(self) -> set:
        """The types asked for; for a weapon slot with none asked, the type held now (the feats of the build are for it)."""
        if self.spec["types"]:
            return set(self.spec["types"])
        slot = self.spec["slot"]
        held = _type_of(self._worn_item(slot)) if slot in ("Weapon1", "Weapon2") else ""
        if held:
            self.notes.append(texts.say("held_type_only", f"Only the type held now is compared: {held}. Choose other types to compare them."))
        return {held} if held else set()

    def _hands(self, item: dict) -> bool:
        """False when the weapon or off hand could not be held with what the other hand holds now."""
        from ddoengine import wear
        slot = self.spec["slot"]
        two = "Two Handed" in ((item.get("weapon") or {}).get("groups") or ())
        if slot == "Weapon1":
            main = self._worn_item("Weapon1").get("weapon") or {}
            return not (two and "Weapon2" in self.present["slots"] and "Two Handed" not in (main.get("groups") or ()))
        if slot == "Weapon2":
            if two:
                return False
            main = self._worn_item("Weapon1").get("weapon") or {}
            if "Two Handed" in (main.get("groups") or ()):
                return _type_of(item) in wear.RUNE_ARM_TYPES and "Crossbow" in str(main.get("type") or "")
        return True

    def items(self, among: dict | None = None) -> list:
        """The items this build can wear in the slot; ``among``: the only ones to look at (name -> record), all of the data without it. A second
        minor artifact is then left in: view "sets" may change the first one too, and checks its whole plans."""
        from ddoengine import gear, wear
        from ddoengine.legal import gear_check
        slot, present = self.spec["slot"], self.present["slots"]
        old = present.get(slot)
        rules = wear.rules_for(self.build)
        owned = gear_check._owned_feats(self.build, self.level, self.data, gear_check.Access.from_build(self.build))
        context = gear_check.gear_context(self.build, owned, self.data)
        types = self._types()
        family = None
        if slot == "Weapon1" and not types and slot not in present:
            family = state.STYLE_FAMILIES.get(self.style)
        if family:
            named = {"bow": "bows", "crossbow": "crossbows", "thrown": "thrown weapons", "melee": "melee weapons",
                     "handwraps": "handwraps"}[family]
            self.notes.append(texts.say("style_weapon_only", f"Only {named} are compared, to fit your fighting style. Choose other "
                                                             "types to compare them."))
        worn = self._worn_item(slot)
        # a build may hold what the rules do not grant (a proficiency from a source they miss): its own type is then not filtered
        excused = _type_of(worn) if worn and not wear.allowed(worn, slot, rules)[0] else ""
        if excused:
            self.notes.append(texts.say("type_not_granted", f"The rules do not grant what is worn here to this build ({excused}); "
                                                            "items of that type are listed anyway."))
        other_artifact = among is None and any(self._worn_item(s).get("minor_artifact") for s in present if s != slot)
        index = gear._index_for(self.data).with_guess(None)
        out = []
        for name, item in (self.data.items if among is None else among).items():
            if (old and name == old["item"]) or slot not in gear._physical(item) or not self._wanted(name, item):
                continue
            if types and _type_of(item) not in types:
                continue
            if family and state.weapon_family(item.get("weapon") or {}) != family:
                continue
            if (item.get("minor_artifact") and other_artifact) or any(s in present for s in item.get("restricted_slots") or () if s != slot):
                continue
            if not (_type_of(item) == excused and excused) and not wear.allowed(item, slot, rules)[0]:
                continue
            if not self._hands(item) or gear_check._item_unmet(item, context):
                continue
            augments, dropped = ([], []) if self.spec["bare"] else self.refit(old, item, index)
            notes = []
            if self.spec["bare"] and any((old or {}).get("augments") or []):
                notes.append(texts.say("tried_bare", "Tried without augments."))
            if dropped:
                notes.append(texts.say("augments_dropped", "Augments that do not fit are removed: " + ", ".join(dropped) + "."))
            if self.present["weapon_filigrees"] and slot == "Weapon1" and not item.get("accepts_sentience"):
                notes.append(texts.say("no_sentience", "This weapon cannot hold sentient filigrees."))
            if self.present["artifact_filigrees"] and old and self._worn_item(slot).get("minor_artifact") and not item.get("minor_artifact"):
                notes.append(texts.say("no_artifact_carrier", "Not a minor artifact: the artifact filigrees have no carrier."))
            row = {"item": name, "augments": augments}
            out.append((name, item, self.with_slot(row), notes, {"augments": augments, "dropped": dropped}))
        return out

    def refit(self, old: dict | None, item: dict, index) -> tuple:
        """``(augment entries for the new item, names dropped)``: the old augments that find a socket on ``item``."""
        from ddoengine import gear
        kept = [a for a in (old or {}).get("augments") or [] if a]
        if not kept:
            return [], []
        found = gear.resolve_augments([a["name"] for a in kept], item, index, self.level, [a["level"] for a in kept],
                                      [a["socket"] for a in kept])
        out, dropped = [], []
        for a, rec in zip(kept, found):
            if rec["slot"] is not None and rec["name"] == a["name"]:
                out.append({"name": a["name"], "level": a["level"], "socket": rec["slot"]})
            else:
                dropped.append(a["name"])
        return out, dropped

    def augments(self) -> list:
        from ddoengine import gear
        slot = self.spec["slot"]
        view = gearview.read(self.build, self.data, self._set_name())
        rec = view["placed"].get(slot)
        if rec is None or rec["item"] is None:
            raise _bad(f"no item of the game data is worn in {slot}", "pick an item first")
        sockets = gearview.sockets_of(rec)
        index = self.spec["index"]
        if index >= len(sockets) or sockets[index][0] is None:
            raise _bad(f"{slot} has no socket number {index}", "use a socket of gear.slots")
        socket, at = sockets[index]
        item = rec["item"]
        base = gearview.value_of(view)["slots"][slot]["augments"]           # one entry per socket, in the order of ``sockets``
        replaced = base[index]["name"] if at is not None else None
        groups = gear._item_groups(item)
        slots_of_item = gear._item_aug_slots(item)
        declared = slots_of_item[index]["declared"] if index < len(slots_of_item) else None
        pool = {name: (adef, None) for name, adef in self.data.augments.items()}
        if declared is not None:
            pool.update({a["name"]: (a, declared) for a in item["augment_slots"][declared].get("augments", [])})
        lookup = gear._index_for(self.data).with_guess(None)
        out = []
        for name, cand in pool.items():
            adef = cand[0]
            if name == replaced or not self._wanted(name, adef) or not gear._fits(cand, {"type": socket, "declared": declared}, groups):
                continue
            new = {"name": name, "level": None, "socket": socket}
            augments = base[:index] + [new] + base[index + 1:]
            filled = [a for a in augments if a]
            found = gear.resolve_augments([a["name"] for a in filled], item, lookup, self.level,
                                          [a["level"] for a in filled], [a["socket"] for a in filled])
            lost = [a["name"] for a, r in zip(filled, found) if r["slot"] is None and a is not new]
            note = [texts.say("augments_no_longer_fit", "Augments that no longer fit: " + ", ".join(lost) + ".")] if lost else []
            out.append((name, adef, self.with_slot({"item": self.present["slots"][slot]["item"], "augments": augments}), note, {}))
        return out

    def _set_name(self):
        from ddoengine import gear
        names = gear.gear_sets(gear.parse(self.build.gear_text or ""))
        return self.view["set"] if self.view["set"] in names else (names[0] if names else None)

    def same(self, name: str, record: dict, gear: dict, counts: dict) -> str:
        """Candidates with the same key give the same figures: filigrees with equal effects whose sets cannot reach a bonus with
        what is worn (``counts``: pieces per set now). Anything else is its own key."""
        if self.spec["what"] != "filigree":
            return name
        sets = record.get("sets") or ([record["set"]] if record.get("set") else [])
        live = [x for x in sets
                if x not in self.data.sets or any(t["count"] <= counts.get(x, 0) + 1 for t in self.data.sets[x].get("tiers", []))]
        rare = any(f["rare"] for key in _FIL_WORDS for f in gear[key] if f["name"] == name)      # the extra effects count only then
        effects = list(record.get("effects") or []) + list((record.get("rare_effects") or []) if rare else [])
        # "display" only names the line on screen, and differs from one set to the next
        return json.dumps([[{k: v for k, v in e.items() if k != "display"} for e in effects], sorted(live)], sort_keys=True, default=str)

    def holds(self, artifact: bool, index: int) -> bool:
        """False, with the reason in the notes, when nothing worn can hold a filigree at this place of the list."""
        from ddoengine.legal import gear_check
        rows = self.present["artifact_filigrees" if artifact else "weapon_filigrees"]
        why = ""
        if artifact:
            levels = [int(i.get("min_level") or 0) for i in map(self._worn_item, self.present["slots"]) if i.get("minor_artifact")]
            if not levels:
                why = texts.say("artifact_no_carrier", "No minor artifact is worn, so nothing can hold artifact filigrees.")
            elif index >= gear_check.artifact_filigree_cap(max(levels)):
                why = texts.say("artifact_full", f"The minor artifact worn (level {max(levels)}) holds "
                                f"{gear_check.artifact_filigree_cap(max(levels))} filigrees: there is no place after that.")
        elif not self._worn_item("Weapon1").get("accepts_sentience"):
            why = texts.say("no_sentient_weapon", "No weapon that can hold sentient filigrees is in the main hand.")
        elif self.level < gear_check.SENTIENT_MIN_LEVEL:
            why = texts.say("sentient_level", f"Sentient filigrees need character level {gear_check.SENTIENT_MIN_LEVEL}.")
        total = len(self.present["weapon_filigrees"]) + len(self.present["artifact_filigrees"])
        cap = gear_check.total_filigree_cap(self.level)
        if not why and index == len(rows) and total >= cap:
            why = texts.say("filigree_cap", f"At level {self.level} a character can wear {cap} filigrees in all, and that many are worn.")
        if why:
            self.notes.append(why)
        return not why

    def filigrees(self) -> list:
        slot, index = self.spec["slot"], self.spec["index"]
        artifact = slot.startswith("artifact") or bool(self._worn_item(slot).get("minor_artifact") and slot != "Weapon1")
        key = "artifact_filigrees" if artifact else "weapon_filigrees"
        rows = self.present[key]
        limit = gearview.FILIGREE_LIMITS[_FIL_WORDS[key]]
        if index > len(rows) or index >= limit:
            raise _bad(f"there is no {_FIL_WORDS[key]} filigree place number {index}", "use a place of gear.filigrees or the next free one")
        if not self.holds(artifact, index):
            return []
        replaced = rows[index] if index < len(rows) else None
        rare = bool(replaced and replaced["rare"])
        taken = {f["name"] for i, f in enumerate(rows) if i != index}
        out = []
        for name, record in self.data.filigrees.items():
            if name in taken or (replaced and name == replaced["name"]) or (self.spec["no_raid"] and _raid("filigree", name, record)):
                continue
            new = rows[:]
            new[index:index + 1] = [{"name": name, "rare": rare}]
            note = [texts.say("tried_rare", "Tried as a rare filigree, like the one it replaces.")] if rare else []
            out.append((name, record, dict(self.present, **{key: new}), note, {}))
        return out


def _on_hit(base: state.Run, build, sheet: dict, worn) -> float:
    """Damage of the on-hit effects of a candidate at the hit rates of the present state (0 when those are not counted, as for a
    caster). Without it an augment or item that only adds such an effect ties with those that add nothing."""
    from ddoengine import procs
    rates = ((base.ev.get("extras") or {}).get("procs") or {}).get("rates")
    if not rates:
        return 0.0
    out = procs.proc_dps(procs.procs_for(build, sheet, gear_result=worn), rates["attacks_per_s"], rates["crits_per_s"], base.trace["vals"],
                         base.trace["target"], kind=base.trace["spec"]["kind"], vorpals_per_s=rates["vorpals_per_s"],
                         offhand_frac=rates["offhand_frac"], ds_main=rates["ds_effective"], build_level=int(build.level or 36),
                         scenario=base.trace["scenario"])
    return float(out["total"])


def _screen(ranking: _Ranking, base: state.Run, gear: dict) -> float:
    """The quick damage figure of a gear: one sheet, one evaluation without the abilities of the build, and its on-hit effects."""
    from ddoengine import damage
    build, _, removed = ranking.candidate(gear)
    sc = base.scenario
    engine, sheet = state.sheet_engine(build, sc)
    params = {"n_targets": max(1, int(sc.get("n_targets") or 1))}
    if "Weapon1" in removed:
        sc = dict(sc, missing_weapon="zero")
    return float(damage.evaluate(sheet, base.engine, sc, params=params)["dps_total"]) + _on_hit(base, build, sheet, engine.gear)


def _set_tiers(run: state.Run, data) -> set:
    """``{(set name, pieces of an active bonus)}`` of a priced state."""
    counts = getattr(run.stats.gear, "set_counts", None) or {}
    return {(name, t["count"]) for name, n in counts.items() for t in (data.sets.get(name) or {}).get("tiers", []) if t["count"] <= n}


def _next_tiers(counts: dict, before: dict, data) -> set:
    """The bonuses one more piece would reach, of the sets that ``counts`` has more pieces of than ``before``."""
    return {(name, n + 1) for name, n in counts.items() if n > before.get(name, 0)
            and any(t["count"] == n + 1 for t in (data.sets.get(name) or {}).get("tiers", []))}


def _tier_texts(tiers: set) -> list:
    return [f"{name} ({count} pieces)" for name, count in sorted(tiers)]


#: figures already worked out from one gear, kept for the requests that follow (the same ranking again, another scan of the slots, a
#: ranking continued): the same build, gear, conditions and engine give the same figures. A few hundred bytes to a few KB each.
_KEPT: OrderedDict = OrderedDict()
_KEPT_MAX = 2000


def build_key(raw: bytes | None, request: dict) -> str:
    """Which build a request names: the content of its file, or the library or example id, and the character put on it."""
    spec = request.get("build") or {}
    if spec.get("kind", "file") == "file":
        named = hashlib.sha256(raw or b"").hexdigest()
    else:
        named = f"{spec.get('kind')}:{spec.get('id')}"
    pick = source.pick_of(spec)
    if pick:
        named += f":{json.dumps(pick, sort_keys=True)}"
    if request.get("character") is None:
        return named
    text = json.dumps(request["character"], sort_keys=True, default=str)
    return f"{named}:{hashlib.sha256(text.encode('utf-8')).hexdigest()}"


def kept(key: tuple, make):
    """``make()``, computed once for ``key`` (and this engine) while it stays among the last ``_KEPT_MAX``. A failure is not kept."""
    from ddoengine import score
    key = key + (score.engine_version(),)
    if key in _KEPT:
        _KEPT.move_to_end(key)
        return _KEPT[key]
    value = _KEPT[key] = make()
    if len(_KEPT) > _KEPT_MAX:
        _KEPT.popitem(last=False)
    return value


def forget() -> None:
    """Drop everything kept between requests (tests of the CPU budget)."""
    _KEPT.clear()
    _BASES.clear()


def _price(ranking: _Ranking, gear: dict) -> dict:
    """Damage, survival, sets and rules of one gear, each computed as view "state" does."""
    build, checked, removed = ranking.candidate(gear)
    run = state.run(build, ranking.cond, ranking.engine, removed)
    defence = state.survival_block(run.build, ranking.cond, run.engine, run.on)
    rules = state.rules_view(run.build, {s: r["item"] for s, r in checked["slots"].items()}, checked)
    return {"dps": damageview.r6(run.ev["dps_total"]), "ehp": defence["rows"][0]["ehp"], "rules": rules,
            "tiers": _set_tiers(run, ranking.data), "counts": dict(getattr(run.stats.gear, "set_counts", None) or {}), "run": run}


def _pct(new: float, old: float) -> float:
    return round(100.0 * (new - old) / old, 2) if old else 0.0


def too_heavy() -> ServiceError:
    return ServiceError("unsupported_engine", "Working out this gear once takes too long to try others on it.",
                        "Change one thing at a time instead.")


#: the present state of the last requests: a continuation, and a ranking of another slot, ask for the same one
_BASES: OrderedDict = OrderedDict()
_BASES_MAX = 2


def _base(ranking: _Ranking, raw: bytes | None, request: dict) -> tuple:
    """``(present state, CPU seconds it took)``, computed once for one build, gear and conditions."""
    from ddoengine import score
    key = (build_key(raw, request), json.dumps([ranking.present, ranking.cond, ranking.engine], sort_keys=True), score.engine_version())
    hit = _BASES.get(key)
    if hit is None:
        t = time.process_time()
        got = _price(ranking, ranking.present)
        hit = _BASES[key] = (got, time.process_time() - t)
        if len(_BASES) > _BASES_MAX:
            _BASES.popitem(last=False)
    else:
        _BASES.move_to_end(key)
    return hit


def _restore(text, expected: str, count: int) -> tuple:
    """``(screen figures by candidate, rows already worked out {candidate: 1 row, 0 none}, screen figure of the present gear,
    True when the rows left out by the quick check are asked for too)``."""
    doc = cursor.unpack(text, expected)
    if doc is None:
        return {}, {}, None, False
    figures, done, present, every = doc.get("s"), doc.get("d"), doc.get("p"), doc.get("a", 0)
    number = lambda v: v is None or (isinstance(v, (int, float)) and not isinstance(v, bool))          # noqa: E731
    if not (isinstance(figures, list) and len(figures) == count and all(v == "x" or number(v) for v in figures)
            and isinstance(done, list) and all(isinstance(d, list) and len(d) == 2 and isinstance(d[0], int) and 0 <= d[0] < count
                                               and d[1] in (0, 1) for d in done) and number(present) and every in (0, 1)):
        raise cursor.stale()
    return ({i: None if v == "x" else v for i, v in enumerate(figures) if v is not None}, dict(done), present, bool(every))


def rank(raw: bytes | None, request: dict, budget_s: float = BUDGET_S) -> dict:
    """The ``view: "rank"`` document for ``request`` and the file bytes. With ``request['cursor']``, the rows that follow those of the
    answer that gave it: the walk over all the answers ends with every row one computation without a budget gives.

    Raises :class:`service.errors.ServiceError` for a bad request or an unreadable file."""
    from ddoengine import damage, score
    start = time.process_time()

    def spent() -> float:
        return time.process_time() - start

    ranking = _Ranking(raw, request)
    spec = ranking.spec
    with damage.stance_memo(), damage.rotation_memo():
        base, price_s = _base(ranking, raw, request)
        if price_s > BASE_MAX_S:
            raise too_heavy()
        run = base["run"]
        ranking.style = run.engine
        found = ranking.candidates()
        if base["rules"]["errors"]:
            ranking.notes.append(texts.say("worn_breaks_a_rule",
                                           "The gear worn now already breaks a rule: " + base["rules"]["errors"][0]["text"]))
        if not found and not (spec["what"] == "filigree" and ranking.notes):
            ranking.notes.append(texts.say("nothing_fits", "Nothing else fits here with these filters and what is worn now."))
        limit = spec["limit"]
        mine = cursor.key(raw, request, [c[0] for c in found])
        by_index, done, present, every = _restore(request.get("cursor"), mine, len(found))
        # what a figure of a candidate depends on, besides the candidate's gear
        seen = (build_key(raw, request), json.dumps([ranking.present, ranking.cond, ranking.engine], sort_keys=True))
        screen_until = max(budget_s * SCREEN_SHARE, budget_s - price_s * max(0, min(limit, len(found)) - len(done)))
        counts = getattr(run.stats.gear, "set_counts", None) or {}
        keys = [ranking.same(c[0], c[1], c[2], counts) for c in found]
        figures, prices, new = {keys[i]: v for i, v in by_index.items()}, {}, 0
        for i, cand in enumerate(found):
            if i in by_index:
                continue
            key = keys[i]
            if key not in figures:
                if spent() >= screen_until and new:
                    continue                            # out of time for new ones; a twin of a screened one still costs nothing
                new += 1                                # every answer goes further than the one before it
                try:
                    figures[key] = kept(seen + ("screen", json.dumps(cand[2], sort_keys=True)), lambda: _screen(ranking, run, cand[2]))
                except damage.EngineUndetected:
                    figures[key] = None
            by_index[i] = figures[key]
        screened = [(by_index[i], i) for i in range(len(found)) if by_index.get(i) is not None]
        screened.sort(key=lambda s: -s[0])                  # stable: equal figures keep the higher minimum level first
        complete = len(by_index) == len(found)
        if present is None and len(screened) > ROWS_MIN:
            present = kept(seen + ("screen", json.dumps(ranking.present, sort_keys=True)), lambda: _screen(ranking, run, ranking.present))
        rows, longest, count, worked, pending = [], price_s, 0, 0, False
        for figure, i in screened if every else screened[:limit]:
            if not every and count >= ROWS_MIN and figure <= present:     # nor any after it: they are in falling order
                break
            if i in done:
                count += done[i]
                continue
            key, (name, record, gear, said, extra) = keys[i], found[i]
            if key not in prices:
                if spent() + 1.1 * longest > budget_s and worked:
                    pending = True
                    break
                t = time.process_time()
                try:
                    prices[key] = kept(seen + ("price", json.dumps(gear, sort_keys=True)),
                                       lambda: {k: v for k, v in _price(ranking, gear).items() if k != "run"})
                except ServiceError:                        # a switch asked for that this change takes away: not a state either
                    prices[key] = None
                longest = max(longest, time.process_time() - t)
                worked += 1
            got = prices[key]
            done[i] = 0 if got is None else 1
            count += done[i]
            if got is None:
                continue
            dps_pct = _pct(got["dps"], base["dps"])
            said = list(said)
            if abs(dps_pct) < SAME_PCT:
                said.append(texts.say("about_the_same", "Damage is about the same as now."))
            old_errors = {e["text"] for e in base["rules"]["errors"]}
            new_errors = [e["text"] for e in got["rules"]["errors"] if e["text"] not in old_errors]
            if new_errors:
                said.append(texts.say("breaks_a_rule", "Breaks a rule: " + new_errors[0]))
            elif not got["rules"]["ok"]:
                said.append(texts.say("worn_already_breaks_a_rule", "The gear worn now already breaks a rule."))
            rows.append(dict(extra, name=name, min_level=int((record or {}).get("min_level") or 0), dps=got["dps"], dps_pct=dps_pct,
                             ehp_pct=_pct(got["ehp"], base["ehp"]), sets_gained=_tier_texts(got["tiers"] - base["tiers"]),
                             sets_lost=_tier_texts(base["tiers"] - got["tiers"]),
                             sets_next=_tier_texts(_next_tiers(got["counts"], base["counts"], ranking.data)), rules_ok=got["rules"]["ok"], note=" ".join(said),
                             note_codes=texts.codes(said), source=_source(spec["what"], name, record, ranking.data)))
    rows.sort(key=lambda r: -r["dps"])
    partial = not complete or pending
    computed = sum(done.values())
    rest = not partial and any(i not in done for _, i in screened)       # left out by the quick check or the limit
    expected = computed
    if partial:
        expected = max(computed, len(screened) if every else min(limit, len(found)))
    elif rest:
        expected = computed + sum(1 for _, i in screened if i not in done)
    more = None
    if partial or rest:
        stored = [None if i not in by_index else "x" if by_index[i] is None else by_index[i] for i in range(len(found))]
        more = cursor.pack({"k": mine, "s": stored, "d": sorted(done.items()), "p": present, "a": int(every or rest)})
        if len(more) > cursor.TEXT_MAX:
            more = None
    return {"kind": "bench-rank", "schema": SCHEMA, "slot": spec["slot"], "what": spec["what"],
            "base": {"dps": base["dps"], "ehp": base["ehp"]}, "candidates": len(found), "screened": len(screened), "priced": len(rows),
            "computed": computed, "of": expected, "partial": partial, "cursor": more, "rows": rows, "notes": ranking.notes,
            "note_codes": texts.codes(ranking.notes), "engine_version": score.engine_version()}
