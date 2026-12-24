"""Per-dimension values and ledgers for solo-leveling quality of life (work item W-C1, round 6).

Design: src#maint-leveling-qol 3.5 (dimensions), 3.7 (milestone ledger), 1.2 (support), 3.8 (interval). Report-only v1: nothing here prunes a search.

What the module computes, for ONE snapshot of a build at level L (a ``buildmodel.Build`` cut to level L by ``leveling_snapshot``, plus its
``stats.compute`` sheet):

* ``milestones``       arrival levels (first AoE, first self-heal, first CC, key class features, Death Ward, destiny access, Core 2),
                       from class auto-feats, spell-slot gates and enhancement gates (E), never from a play log.
* ``aoe_stream``       the capped AoE stream A(L) from the curated ledger ``data/leveling/aoe-sources.json``.
* ``ehp_kernel``       the tough kernel: it REUSES ``survival.mitigation`` (one EHP definition for the whole engine), adds ledger temp HP.
* ``heal_pull``        the heal ledger value (cure spells from the cache, Lay on Hands, Healing Hands), bounded by SP and 25 % of HP.
* ``duty``             casts per rest over casts needed.
* ``pace``             1 + MovementSpeed / 100 (permanent sources only).
* ``utility``          trap / lock / UMD totals against a placeholder DC curve (ledger only, weight 0).
* ``supply``           quests available at level L for the access (annotation).
* ``cliff``            heroic-to-epic annotation window (annotation only).

No other leveling module is imported: this module needs only the existing engine (``cache``, ``spells``, ``survival``, ``reaper``,
``scenario``, ``stats``) and duck-types the build (``classes_by_level``, ``class_levels``, ``feats``, ``enhancements``, ``destinies``, ``race``).
Evidence letters follow ``CONTRACT.md`` (E exact, M modelled with a sourced rule, C calibrated or community statement, D default); every
constant carries ``# [E|M|C|D] source, date``.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER_PATH = ROOT / "data" / "leveling" / "aoe-sources.json"
DIMS_VERSION = 1      # bump when a formula or a constant below changes: part of the leveling memo key (design 5.2)

# --------------------------------------------------------------------------- constants (all tagged)
C_CAP = 2.0                      # [D] design 3.5: indices are used capped at 2.0 (anti-Goodhart), 2026-11-07
AOE_CAP_FRAC = 0.25              # [D] design 3.5: AoE stream capped at 25 % of the pool-median single-target stream, 2026-11-07
N_TGT = {"lo": 2, "mid": 3, "hi": 4}         # [D] design 3.5 target count of an AoE pack, 2026-11-07
HEAL_CAP_FRAC = 0.25             # [D] design 3.5: heal_pull capped at 25 % of HP, 2026-11-07
N_HEAL = {"lo": 1, "mid": 2, "hi": 3}        # [D] design 3.5: casts of the heal per pull, 2026-11-07
CASTS_NEEDED_RANGE = (4, 10)     # [D] design 3.5: a pull model constant, range 4-10, 2026-11-07
# [M] rest-shrine interval by difficulty, src#wiki-Difficulty (Update 75 copy, may predate U81.4), read 2026-11-12:
# Solo / Casual every 5 minutes, Normal every 15 minutes, Hard / Elite / Reaper single-use shrines.
REST_INTERVAL_MIN = {"solo": 5, "casual": 5, "normal": 15, "hard": None, "elite": None, "reaper": None}
# [D] casts a pull model needs per rest interval: short interval means few casts needed, single-use shrines mean a whole quest per rest, 2026-11-12.
CASTS_NEEDED = {5: 4, 15: 7, None: 10}
ZONE_TICKS = 2.0                 # [D] a persistent zone / aura is priced as 2 damage pulses per cast (spells.py excludes zones from DPS for the same reason), 2026-11-12
SAVE_HALF_FACTOR = 0.75          # [D] expected fraction of a half-on-save spell that lands (50 % save rate), 2026-11-12
SAVE_NEGATE_FACTOR = 0.5         # [D] expected fraction of a negate-on-save spell, 2026-11-12
ONE_USE_S = 1.0                  # [D] a weapon-based AoE use is worth one second of the single-target stream times weapon_pct x hits, 2026-11-12
STRIKETHROUGH_TARGET_CAP = 4     # [M] src#wiki-Strikethrough: effectively caps at 400 % (4 extra targets), copy 2026-03-07
TRAP_DC_BASE, TRAP_DC_PER_LEVEL = 10.0, 1.5   # [D] placeholder trap DC curve (design 3.5: the real curve by quest level is missing), 2026-11-12
CLIFF_WINDOW = (20, 23)          # [D] design 1.2 `cliff`: ONE source (Axlett 2026-08-08, pre-U81.4), window of the annotation, 2026-11-07
CLIFF_NOTES = (                  # [M] src#wiki-Difficulty (Update 75 copy, may predate U81.4), read 2026-11-12
    "Epic Hard and above: enemies have Epic Ward (Difficulty.txt line 198)",
    "Epic Elite: +6 to saves against magic while healthy, +4 once hurt, +2 between 75 % and 50 % (Epic Resilience, lines 202-206)",
    "Monster DR is not modelled as a step: U81.4 replaced it by a flat weapon-damage cut (src#maint-etat-du-jeu INV-814-DR)",
)
HEAL_NAME = re.compile(r"^(Cure |Heal\b|Heal,|Regenerate|Healing )")      # [D] name pattern of the cache spells that restore HP, 2026-11-12
PERMANENT_NOT = {"Action Boost"}  # [D] MovementSpeed bonus types that are clickies (20-second boosts), not a steady speed, 2026-11-12


# --------------------------------------------------------------------------- ledger
_LEDGER: dict = {}


def ledger() -> dict:
    """The curated ledger ``data/leveling/aoe-sources.json`` (memoised, read-only)."""
    if not _LEDGER:
        _LEDGER.update(json.loads(LEDGER_PATH.read_text(encoding="utf-8")))
    return _LEDGER


def ledger_hash() -> str:
    """Short SHA-256 of the ledger file: part of the leveling memo key and of the 'frozen before scoring' pin (design 5.2)."""
    return hashlib.sha256(LEDGER_PATH.read_bytes()).hexdigest()[:16]


def validate_ledger(led: dict | None = None) -> list:
    """Schema problems of the ledger as a list of strings (empty means valid): every entry needs id, kind, source, date and evidence."""
    led = led or ledger()
    bad, seen = [], set()
    for e in led.get("aoe", []):
        for k in ("id", "kind", "name", "grade", "ev", "source_date"):
            if k not in e:
                bad.append(f"{e.get('id', '?')}: missing {k}")
        if e.get("id") in seen:
            bad.append(f"duplicate id {e.get('id')}")
        seen.add(e.get("id"))
        if e.get("ev") not in ("E", "M", "C", "D"):
            bad.append(f"{e.get('id')}: bad evidence letter {e.get('ev')!r}")
        if not (e.get("src") or e.get("community")):
            bad.append(f"{e.get('id')}: no source")
        if e.get("ev") == "C" and not e.get("community"):
            bad.append(f"{e.get('id')}: evidence C without a community citation")
        if e.get("grade") not in ("starter", "core", "capstone"):
            bad.append(f"{e.get('id')}: bad grade")
    for k in ("n_tgt", "heal", "temp_hp", "supply", "features", "spike_levels"):
        if k not in led:
            bad.append(f"missing block {k}")
    return bad


def _data():
    from . import cache
    return cache.load()


# --------------------------------------------------------------------------- class timeline helpers
def class_level_at(classes_by_level, L: int, cls: str | None = None):
    """Levels taken in `cls` among the first min(L, 20) heroic levels (a dict class -> levels when cls is None)."""
    head = list(classes_by_level)[:max(0, min(int(L), 20))]
    if cls is None:
        out: dict = {}
        for c in head:
            out[c] = out.get(c, 0) + 1
        return out
    return sum(1 for c in head if c == cls)


def arrival_level(classes_by_level, cls: str, k: int):
    """Character level at which the build reaches class level `k` in `cls` (None if it never does within the heroic path)."""
    n = 0
    for lv, c in enumerate(classes_by_level, 1):
        if c == cls:
            n += 1
            if n >= k:
                return lv
    return None


def _cbl(build) -> list:
    cbl = list(getattr(build, "classes_by_level", None) or [])
    if not cbl:                                  # a declared build without an order: classes in dict order
        for c, n in (getattr(build, "class_levels", {}) or {}).items():
            if c not in ("Epic", "Legendary"):
                cbl += [c] * int(n)
    return cbl


def _slot_class_level(cname: str, spell_level: int):
    """First class level with a slot of `spell_level` (cache spell_slots, E), else the unlock table of data/spells/rules.json (E)."""
    cl = _data().classes.get(cname) or {}
    slots = cl.get("spell_slots") or {}
    if slots:
        for lv in range(1, 21):
            row = slots.get(str(lv))
            if row and len(row) >= spell_level and row[spell_level - 1] > 0:
                return lv
        return None
    from . import spells
    un = spells.rules()["unlock_spell_level"].get(cname)
    if un and 1 <= spell_level <= len(un):
        return un[spell_level - 1]
    return None


_STAT_KEY = {"Strength": "str", "Dexterity": "dex", "Constitution": "con", "Intelligence": "int", "Wisdom": "wis", "Charisma": "cha"}
SPELL_STAT_BASE = 10          # [E] a spell of level N needs a casting ability of 10 + N (ddowiki Spellcasting ability, review finding R6-4, 2026-11-13)


def final_ability(build, stat: str):
    """The build's final ability score (full sheet, every bonus: an optimistic upper bound for any level), cached on the build; None when unknown."""
    key = _STAT_KEY.get(stat)
    if key is None:
        return None
    cache_ = getattr(build, "_lv_final_abilities", None)
    if cache_ is None:
        try:
            from . import stats as _stats
            cache_ = {k: float(v) for k, v in _values(_stats.compute(build)).items() if k in _STAT_KEY.values() and isinstance(v, (int, float))}
        except Exception:      # noqa: BLE001 - unknown stat: the check is skipped, never invented
            cache_ = {}
        try:
            build._lv_final_abilities = cache_
        except Exception:      # noqa: BLE001
            pass
    return cache_.get(key)


def ability_at(build, stat: str, level: int):
    """Optimistic ability score at ``level``: the final score minus the level-up raises of that stat gained after ``level`` (tomes and gear
    counted as owned from level 1, so this is an upper bound); None when unknown."""
    v = final_ability(build, stat)
    if v is None:
        return None
    later = sum(1 for lv, st in (getattr(build, "ability_level_ups", None) or {}).items() if int(lv) > int(level) and st == stat)
    return v - later


def castable_level(build, cls: str, spell_level: int, at: int):
    """First character level >= ``at`` at which the casting ability of ``cls`` reaches 10 + spell level (optimistic, see :func:`ability_at`);
    None when never (a milestone that cannot happen must not be reported, review finding R6-4)."""
    st = (_data().classes.get(cls) or {}).get("casting_stat")
    if not st or final_ability(build, st) is None:
        return at
    need = SPELL_STAT_BASE + int(spell_level)
    for L in range(int(at), 37):
        if ability_at(build, st, L) >= need:
            return L
    return None


def spell_arrival(build, spell: str):
    """(character level, class, spell level) of the first slot the build has for the class spell `spell`, or None.

    Evidence E for the class level (cache slots); owning every class spell is D (``spells.owned_spells`` does the same).
    """
    e = _data().spells.get(spell)
    if not e:
        return None
    cbl = _cbl(build)
    best = None
    for c, lv in (e.get("level_by_class") or {}).items():
        sl = abs(int(lv))
        if sl < 1:
            continue
        k = _slot_class_level(c, sl)
        if not k:
            continue
        at = arrival_level(cbl, c, k)
        if at is not None:
            at = castable_level(build, c, sl, at)
        if at is not None and (best is None or at < best[0]):
            best = (at, c, sl)
    return best


# --------------------------------------------------------------------------- ownership and enhancement gates
def _enh_names(build) -> set:
    out = set()
    for e in list(getattr(build, "enhancements", []) or []) + list(getattr(build, "destinies", []) or []):
        item, sel = e.get("item"), e.get("selection")
        for k in (item, sel):
            if k:
                out.add(k)
        if item and sel:
            out.add(item + " / " + sel)
    return out


_ITEM_INDEX: dict = {}


def _find_item(item_name: str, tree: str | None = None):
    """(tree name, item dict) by exact item name, optionally restricted to a tree; None if unknown."""
    if not _ITEM_INDEX:
        for tn, t in _data().trees.items():
            for it in t["items"]:
                _ITEM_INDEX.setdefault(it["name"], []).append((tn, it))
    for tn, it in _ITEM_INDEX.get(item_name, []):
        if tree is None or tn == tree:
            return tn, it
    return None


def _item_by_internal(tree: str, internal: str):
    for it in (_data().trees.get(tree) or {}).get("items", []):
        if it.get("internal") == internal:
            return it
    return None


def gate_arrival(build, it: dict, tree_kind: str | None = None, tree: str | None = None, _depth: int = 0):
    """Earliest character level at which a tree item is purchasable: the OPTIMISTIC bound of its gates (basis 'gate').

    Level gate (`Level`), class gates (`Class`, `ClassMinLevel`, `BaseClassMinLevel` through the build's class order), the prerequisite
    enhancement chain (`Enhancement` requirements, recursively) and the AP needed (tier min_spent plus the first rank, 4 AP per level).
    Evidence E for the gates, D for the order: a real purchase order can only be later. None when a class gate is never met.
    """
    cbl = _cbl(build)
    lvl = 1
    for r in (it.get("requirements") or {}).get("all", []) or []:
        t, items, val = r.get("type"), r.get("item") or [], r.get("value")
        if t == "Enhancement" and items and tree and _depth < 6:
            pre = _item_by_internal(tree, items[0])
            if pre is not None:
                g = gate_arrival(build, pre, tree_kind, tree, _depth + 1)
                if g is None:
                    return None
                lvl = max(lvl, g)
            continue
        if val is None:
            continue
        val = int(val)
        if t == "Level":
            lvl = max(lvl, val)
        elif t in ("Class", "ClassMinLevel", "BaseClassMinLevel") and items:
            ats = [arrival_level(cbl, c, val) for c in items]
            ats = [a for a in ats if a is not None]
            if not ats:
                return None
            lvl = max(lvl, min(ats))
    need = int(it.get("min_spent") or 0) + int((it.get("costs") or [1])[0])
    if tree_kind != "destiny":
        lvl = max(lvl, math.ceil(need / 4))
    return lvl


def _order_arrival(enh_by_level, item_name: str, internal: str | None):
    """First level at which the purchase order (``{L: [entries]}``) owns the item, else None."""
    if not enh_by_level:
        return None
    for L in sorted(enh_by_level):
        for e in enh_by_level[L]:
            if e.get("item") == item_name or (internal and e.get("internal") == internal):
                return L
    return None


# --------------------------------------------------------------------------- milestones
def _mk(level, source, ev, basis, **extra):
    return dict({"level": level, "source": source, "ev": ev, "basis": basis}, **extra)


def _entry_arrival(build, ent: dict, enh_by_level=None):
    """Arrival of one AoE-ledger entry for this build: (level, basis, ev, extra) or None when the build cannot or does not own it."""
    kind = ent["kind"]
    if kind == "spell":
        got = spell_arrival(build, ent["name"])
        return (got[0], "class", "E", {"class": got[1], "spell_level": got[2]}) if got else None
    if kind in ("sla", "enhancement"):
        names = _enh_names(build)
        if kind == "sla":
            item_name = ent["enh"].split(" / ")[0]
            owned = ent["enh"] in names or item_name in names
        else:
            item_name = ent["name"]
            owned = item_name in names
        if not owned:
            return None
        found = _find_item(item_name, ent.get("tree"))
        if not found:
            return None
        tn, it = found
        by_order = _order_arrival(enh_by_level, item_name, it.get("internal"))
        if by_order is not None:
            return (by_order, "order", "D", {"tree": tn})
        gate = gate_arrival(build, it, _data().trees[tn].get("kind"), tn)
        return (gate, "gate", "D", {"tree": tn}) if gate is not None else None
    if kind == "feat":
        for f in getattr(build, "feats", []) or []:
            if f.get("name") == ent["name"]:
                return (int(f.get("level") or 1), "feat", "E", {})
    return None


def aoe_events(build, enh_by_level=None) -> list:
    """Every ledger AoE source the build owns with its arrival level, sorted by level then grade; evidence per entry."""
    out = []
    for ent in ledger()["aoe"]:
        got = _entry_arrival(build, ent, enh_by_level)
        if not got:
            continue
        lvl, basis, ev, extra = got
        out.append(dict({"id": ent["id"], "name": ent["name"], "kind": ent["kind"], "grade": ent["grade"], "spammable": bool(ent.get("spammable")),
                         "level": lvl, "basis": basis, "ev": ev, "ledger_ev": ent["ev"]}, **extra))
    out.sort(key=lambda r: (r["level"], {"core": 0, "starter": 1, "capstone": 2}.get(r["grade"], 3), r["name"]))
    return out


def heal_events(build, enh_by_level=None) -> list:
    """Self-heal sources the build owns with arrival levels: cure spells (cache), Lay on Hands, Healing Hands, temp-HP clickies."""
    data = _data()
    cbl = _cbl(build)
    out = []
    for name in data.spells:
        if not HEAL_NAME.match(name):
            continue
        got = spell_arrival(build, name)
        if got:
            out.append({"id": f"spell:{name}", "name": name, "kind": "spell", "level": got[0], "class": got[1], "spell_level": got[2],
                        "basis": "class", "ev": "E"})
    for sp in ledger()["heal"]["special"]:
        if sp["kind"] == "feat":
            need = {"Healing Hands": "Wisdom", "Lay on Hands": "Charisma"}.get(sp["name"])
            if need and (final_ability(build, need) or 99) < 12:      # (score-10)//2 = 0: the heal would restore 0 HP (review finding R6-4)
                continue
            for c in sp["classes"]:
                at = arrival_level(cbl, c, sp["first_class_level"])
                if at is not None:
                    out.append({"id": "feat:" + sp["name"], "name": sp["name"], "kind": "feat", "level": at, "class": c, "basis": "class", "ev": sp["ev"]})
                    break
        elif sp["kind"] == "race_ability" and (getattr(build, "race", "") or "") in sp["races"]:
            out.append({"id": "race:" + sp["name"], "name": sp["name"], "kind": "race", "level": 1, "basis": "race", "ev": sp["ev"]})
    names = _enh_names(build)
    for t in ledger()["temp_hp"]["sources"]:
        if t.get("proc") or t["item"] not in names:
            continue
        found = _find_item(t["item"], t.get("tree")) or _find_item(t["item"])
        if not found:
            continue
        tn, it = found
        lvl = _order_arrival(enh_by_level, t["item"], it.get("internal"))
        basis = "order"
        if lvl is None:
            lvl, basis = gate_arrival(build, it, data.trees[tn].get("kind"), tn), "gate"
        if lvl is not None:
            out.append({"id": "temp_hp:" + t["id"], "name": t["item"], "kind": "temp_hp", "level": lvl, "basis": basis, "ev": "D"})
    out.sort(key=lambda r: (r["level"], r["name"]))
    return out


def feature_events(build) -> dict:
    """Arrival levels of the tracked class auto-feats (by feat name) and of the first CC spell / Death Ward spell, each as a milestone dict."""
    data = _data()
    cbl = _cbl(build)
    feats = ledger()["features"]
    out: dict = {}
    for fname in feats["auto_feats"]:
        best = None
        for c in set(cbl):
            for a in (data.classes.get(c) or {}).get("auto_feats", []):
                if a["feat"] == fname:
                    at = arrival_level(cbl, c, int(a["level"]))
                    if at is not None and (best is None or at < best[0]):
                        best = (at, c)
        if best:
            out[fname] = _mk(best[0], f"class auto-feat of {best[1]}", "E", "class", cls=best[1])
    for key, names in (("first_cc", feats["cc_spells"]), ("first_death_ward", feats["death_ward_spells"])):
        best = None
        for n in names:
            got = spell_arrival(build, n)
            if got and (best is None or got[0] < best[0]):
                best = (got[0], n, got[1])
        if best:
            out[key] = _mk(best[0], f"spell {best[1]} ({best[2]})", "E", "class", spell=best[1], cls=best[2])
    return out


def milestones(build, enh_by_level=None) -> dict:
    """The milestone ledger of design 3.7 for a FINAL build and (optionally) its nested purchase order ``enh_by_level`` ({L: [entries]}).

    Keys: first_aoe_any, first_aoe_core, first_aoe_core_spammable, first_self_heal, first_cc, first_evasion, first_uncanny_dodge,
    first_death_ward, key_features (Magical Ambush, ...), destiny_access, core2, aoe_events, heal_events. A value is a dict
    {level, source, ev, basis} or None. basis 'class' / 'feat' is exact (E); 'gate' is the optimistic earliest purchase (D); 'order' comes
    from the supplied purchase order (D).
    """
    aoe = aoe_events(build, enh_by_level)
    heal = heal_events(build, enh_by_level)
    feats = feature_events(build)

    def first(rows, pred=lambda r: True):
        for r in rows:
            if pred(r):
                return _mk(r["level"], r["name"], r["ev"], r["basis"], grade=r.get("grade"), kind=r["kind"])
        return None

    def earliest(*keys):
        return min((feats[k] for k in keys if k in feats), key=lambda x: x["level"], default=None)

    f = ledger()["features"]
    return {
        "first_aoe_any": first(aoe),
        "first_aoe_core": first(aoe, lambda r: r["grade"] == "core"),
        "first_aoe_core_spammable": first(aoe, lambda r: r["grade"] == "core" and r["spammable"]),
        "first_self_heal": first(heal),
        "first_cc": feats.get("first_cc"),
        "first_evasion": earliest("Evasion", "Improved Evasion"),
        "first_uncanny_dodge": earliest("Uncanny Dodge", "Improved Uncanny Dodge"),
        "first_death_ward": feats.get("first_death_ward"),
        "key_features": {k: v for k, v in feats.items() if not k.startswith("first_")},
        "destiny_access": _mk(f["destiny_access_level"]["v"], f["destiny_access_level"]["src"], "E", "rule"),
        "core2": _mk(f["core2_level"]["v"], f["core2_level"]["src"], "E", "rule"),
        "aoe_events": aoe, "heal_events": heal,
        "note": "class/feat basis is exact (E); gate basis is the earliest conceivable purchase (D); a class spell is owned when its class list has it (D).",
    }


# --------------------------------------------------------------------------- AoE stream
def _values(sheet) -> dict:
    return (sheet or {}).get("values", sheet or {})


def _caster_level(sheet, build, cls: str | None) -> float:
    cl = (_values(sheet).get("caster_level") or {})
    if cls and cls in cl:
        return float(cl[cls])
    if cl:
        return float(max(cl.values()))
    return float(class_level_at(_cbl(build), 20, cls)) if cls else 1.0


def spell_cast_damage(spell: str, sheet, build, cls: str | None = None) -> dict:
    """Expected damage of ONE cast on ONE target: dice at the sheet's per-spell caster level and cap (E), hits, each part's spell power (sheet), save factor (D). No crit, no metamagic.

    Returns {dmg, dmg_after_save, cl, power, save_factor}; zeros for a spell with no damage part.
    """
    spells = _spells_mod()
    sp, _ = spells.tables()
    e = sp.get(spell)
    if not e or not e["parts"]:
        return {"dmg": 0.0, "dmg_after_save": 0.0, "cl": 0.0, "power": 0.0, "save_factor": 1.0}
    v = _values(sheet)
    cl = _caster_level(sheet, build, cls)
    eff = spells.effective_cl(v, spell, e, cl, spells._defaults(None))      # spell_cl override, primer bonus, max CL plus its bonus: the one rule spell_hit prices with [E, engine loop 136]
    cap = (spells.rules().get("flat_damage_cap", {}).get("names", {}).get(spell) or {}).get("max_base")
    n_proj = spells.projectiles(spell, int(eff))
    hits = float(e.get("hits") or 1)                                         # Meteor Swarm 4 meteors, Shard Storm 6 shards (options._option_damage)
    dmg = 0.0
    power = 0.0
    for p in e["parts"]:
        pb = spells.part_base(p, eff, spell)
        if cap is not None:
            pb = min(pb, float(cap))
        pw = spells._tab(v.get("spell_power"), p.get("power") or p.get("damage") or "Force") * (p.get("scale_pct", 100.0) / 100.0)    # each part has its own spell-power key
        dmg += pb * n_proj * hits * (1 + pw / 100.0)
        power = max(power, pw)
    stype = ((e.get("save") or {}).get("type") or "").lower()
    # half or "Reduced Damage" halves (spells.formula); only a plain damage "Negate(s)" takes the negate factor, a status rider ("Negates Stun", "Negates Slow") leaves the damage whole (engine loop 146)
    sf = SAVE_HALF_FACTOR if spells._halves_on_save(e.get("save")) else SAVE_NEGATE_FACTOR if re.fullmatch(r"negates?", stype.strip()) else 1.0
    return {"dmg": dmg, "dmg_after_save": dmg * sf, "cl": eff, "power": power, "save_factor": sf}


def _cycle_s(ent: dict) -> float:
    """Seconds per cast: cast time (D, rules.json) plus the cooldown of the ledger entry or of rules.json."""
    from . import spells
    cd = ent.get("cooldown_s")
    if cd is None and ent["kind"] == "spell":
        cd = (spells.rules()["cooldown_s"].get(ent["name"]) or {}).get("v")
    return float(spells.rules()["cast_time_s"]["v"]) + float(cd or 0.0)


def aoe_stream(build, sheet, L: int, S: float | None = None, n_tgt: int = 3, ref_S: float | None = None, enh_by_level=None) -> dict:
    """The AoE stream A(L) of the best owned source, in the same unit as ``S`` (the single-target rate of the sheet).

    Spell or SLA: per-cast damage x ``n_tgt`` / cycle seconds (dice E, spell power M, save D). Active weapon AoE: weapon_pct x hits x S x 1 s
    x ``n_tgt`` / cooldown. Passive (cleave): S x min(extra targets, n_tgt-1) x coverage; the sheet's ``strikethrough`` likewise. The best
    source is kept, not the sum. When ``ref_S`` (pool median single-target stream) is given the design cap of 25 % applies; ``A_raw`` is always
    returned. ``S`` None prices spell sources only. Evidence D (caster), ledger entries C or D per entry.
    """
    own = [r for r in aoe_events(build, enh_by_level) if r["level"] <= L]
    byid = {e["id"]: e for e in ledger()["aoe"]}
    v = _values(sheet)
    rows = []
    for r in own:
        ent = byid[r["id"]]
        a = 0.0
        if ent["kind"] in ("spell", "sla"):
            d = spell_cast_damage(ent["name"], sheet, build, r.get("class"))
            ticks = ZONE_TICKS if ent.get("shape") == "zone" else 1.0
            a = d["dmg_after_save"] * ticks * n_tgt / _cycle_s(ent)
        elif S is not None:
            m = ent["model"]
            if m["type"] == "active":
                a = S * (m["weapon_pct"] / 100.0) * m["hits"] * ONE_USE_S * n_tgt / max(m["cooldown_s"], 1.0)
            elif m["type"] == "passive":
                a = S * min(m["extra_targets"], n_tgt - 1) * m["coverage"]
        if a > 0:
            rows.append({"id": r["id"], "name": r["name"], "A": a, "spammable": r["spammable"], "grade": r["grade"]})
    st = float(v.get("strikethrough") or 0)
    if S is not None and st > 0:
        extra = min(st / 100.0, STRIKETHROUGH_TARGET_CAP)
        rows.append({"id": "stat:strikethrough", "name": "Strikethrough", "A": S * min(extra, n_tgt - 1), "spammable": True, "grade": "core"})
    best = max(rows, key=lambda x: x["A"], default=None)
    raw = best["A"] if best else 0.0
    cap = AOE_CAP_FRAC * ref_S if ref_S else None
    return {"A_raw": raw, "A": min(raw, cap) if cap is not None else raw, "cap": cap, "capped": bool(cap is not None and raw > cap),
            "best": best, "rows": sorted(rows, key=lambda x: -x["A"])[:8], "n_tgt": n_tgt, "level": L, "ev": "D", "unit": "same as S"}


def clear_eff(S: float, A: float, ref_S: float, duty_v: float = 1.0) -> float:
    """Design 3.5: ``(S + min(A, 0.25 x ref_S)) x duty``. S, A, ref_S in the same unit."""
    return (S + min(A, AOE_CAP_FRAC * ref_S)) * duty_v


# --------------------------------------------------------------------------- tough: EHP kernel, temp HP
def temp_hp_at(build, sheet, L: int, enh_by_level=None) -> dict:
    """Steady temp HP the build can carry into a pull at level L: the largest ledger source owned (not their sum) or the sheet's own value.

    The sources are description-only clickies (no Effect type carries them: probe in src#maint-notes-leveling-dims). Procs are excluded.
    Evidence M for the amounts (tree text), D for treating them as available at every pull.
    """
    v = _values(sheet)
    names = _enh_names(build)
    epic = max(0, int(L) - 20)
    cha, wis = float(v.get("cha", 10)), float(v.get("wis", 10))
    best, rows = 0.0, []
    for t in ledger()["temp_hp"]["sources"]:
        if t.get("proc") or t["item"] not in names:
            continue
        found = _find_item(t["item"], t.get("tree")) or _find_item(t["item"])
        if not found:
            continue
        arr = _order_arrival(enh_by_level, t["item"], found[1].get("internal"))
        if arr is None:
            arr = gate_arrival(build, found[1], _data().trees[found[0]].get("kind"), found[0])
        if arr is None or arr > L:
            continue
        a = t["temp_hp"]
        amt = (a.get("base", 0) + a.get("per_epic_level", 0) * epic + a.get("per_character_level", 0) * L + a.get("per_wis", 0) * ((wis - 10) // 2)
               + a.get("per_cha_score", 0) * cha + a.get("pct_max_hp", 0) / 100.0 * float(v.get("hp", 0)))
        rows.append({"id": t["id"], "temp_hp": float(amt), "level": arr})
        best = max(best, float(amt))
    own = float(v.get("temp_hp") or 0)
    return {"temp_hp": max(best, own), "from_ledger": best, "from_sheet": own, "sources": rows, "ev": "M"}


def ehp_kernel(sheet, skull: int = 0, temp_hp: float | None = None, phi: float | None = None, params: dict | None = None) -> dict:
    """Effective HP of the sheet at Reaper skull `skull` (0 = off), on ``survival.mitigation`` (the engine's single EHP definition).

    ehp = (HP + temp HP) / (damage_taken(skull) x mitigation mix), mix = phi x physical (dodge, concealment, PRR, crits) + (1-phi) x MRR.
    AC and saves are not modelled (design 1.3: ``ac_mob_attack`` forced to None). ``temp_hp`` overrides the sheet's value (pass
    ``temp_hp_at(...)['temp_hp']``). The literal design expression is ``ehp_design_form`` (agreement test in test_leveling_dims.py).
    """
    from . import reaper, survival
    p = dict(survival.DEFAULT_PARAMS)
    p.update(params or {})
    p["ac_mob_attack"] = None            # [D] AC is not in the kernel (design 1.3), 2026-11-12
    ph = p["phi"] if phi is None else phi
    inp = survival.read_inputs(sheet, p)
    if temp_hp is not None:
        inp["temp_hp"] = float(temp_hp)
    skull = reaper.check_skull(skull or 0)
    m = survival.mitigation(inp, skull, ph, p)
    dt = reaper.dmg_taken(skull)
    return {"ehp": (inp["hp"] + inp["temp_hp"]) / (dt * m["mix"]), "ehp_no_temp": inp["hp"] / (dt * m["mix"]), "hp": inp["hp"],
            "temp_hp": inp["temp_hp"], "mix": m["mix"], "phys": m["phys"], "mag": m["mag"], "skull": skull, "phi": ph, "ev": "C",
            "assumed": inp["assumed"]}


def ehp_design_form(sheet) -> float:
    """The literal expression of design 3.5: HP x [0.7 x (100+PRR)/100 / (1-dodge) + 0.3 x (100+MRR_eff)/100] (scale-free comparison form)."""
    from . import survival
    inp = survival.read_inputs(sheet, survival.DEFAULT_PARAMS)
    return inp["hp"] * (0.7 * (100 + inp["prr"]) / 100.0 / max(1e-6, 1 - inp["dodge"] / 100.0) + 0.3 * (100 + inp["mrr"]) / 100.0)


# --------------------------------------------------------------------------- heal ledger and heal_pull
def _dice_amount(dice: list, cl: float, max_cl: float | None) -> float:
    """Average HP of a cache cure spell (dice: 'base' once, 'bonus' per `per_caster_levels` levels) at caster level cl capped by max_cl."""
    c = min(cl, max_cl) if max_cl else cl
    tot = 0.0
    for d in dice:
        avg = d["n"] * (d["s"] + 1) / 2.0 + (d.get("bonus") or 0)
        if d["kind"] == "base":
            tot += avg
        else:
            tot += (c // (d.get("per_caster_levels") or 1)) * avg
    return tot


def _survival_mod():
    """The survival module (late import, one for the module)."""
    from . import survival
    return survival


def _sustain_mod():
    """The sustain module, reached through survival (which already imports it, so this adds no import edge)."""
    return _survival_mod().sustain


def cure_cl_cap(v: dict, cls: str | None, name: str, school: str | None, default_cl: float, max_cl) -> tuple:
    """``(caster level, cap)`` a cure of class ``cls`` is priced at: the sheet's ``spell_cl`` (spell, school, ``'*'``, shifted for a secondary class) and the spell's
    own cap plus the ``spell_max_cl`` bonus, the rules ``sustain.heal_output`` uses [E, engine loop 136]. ``cap`` None when the spell has no cap."""
    su = _sustain_mod()
    cl = su._cl_lookup(su._heal_cl_table(v, cls), name, school or "", float(default_cl))
    return cl, ((float(max_cl) + su._cap_bonus(v, name, school or "")) if max_cl else None)


def _class_spell(cname: str, spell: str):
    for s in (_data().classes.get(cname) or {}).get("class_spells", []):
        if s["name"] == spell:
            return s
    return None


def _lay_on_hands_uses(build) -> int:
    n = 1
    for e in list(getattr(build, "enhancements", []) or []):
        found = _find_item(e.get("item"), e.get("tree"))
        if not found:
            continue
        for fx in found[1].get("effects", []):
            if "ExtraLayOnHands" in fx["types"]:
                amts = fx.get("amount") or [0]
                n += int(amts[min(max(int(e.get("ranks") or 1), 1), len(amts)) - 1])
    return n


_SP_SHARE: dict | None = None
_SP_COST: dict | None = None
SP_PER_SLOT_LEVEL = 5.0  # [D] SP cost of a cure the class list gives no cost for and sources.json lacks: 5 x slot level, the table's own estimate (Mass Cure Light 5 x 5 = 25 checks it), 2026-12-16


def _cure_cost(cname: str, spell: str, cs) -> float | None:
    """SP cost of a cure row: the class-list cost (E), else ``data/sustain/sources.json`` for that class (E, or D when the table flags it), else ``SP_PER_SLOT_LEVEL`` x slot level (D)."""
    global _SP_COST
    got = float((cs or {}).get("cost") or 0)
    if got > 0:
        return got
    if _SP_COST is None:
        with open(ROOT / "data" / "sustain" / "sources.json", encoding="utf-8") as f:
            _SP_COST = {k: {c: float(r["cost"]) for c, r in (e.get("by_class") or {}).items() if r.get("cost")} for k, e in json.load(f)["spells"].items()}
    got = (_SP_COST.get(spell) or {}).get(cname)
    if got:
        return got
    lvl = float((cs or {}).get("level") or 0)
    return SP_PER_SLOT_LEVEL * lvl if lvl > 0 else None


def _spell_power_share(name: str) -> float:
    """Share of the spell power a cure takes: 0.5 for Heal and Heal, Mass, 1.0 for the Cure line (E, ``data/sustain/sources.json``, the table ``sustain.spell_amount`` reads)."""
    global _SP_SHARE
    if _SP_SHARE is None:
        with open(ROOT / "data" / "sustain" / "sources.json", encoding="utf-8") as f:
            _SP_SHARE = {k: float(r.get("spell_power_share", 1.0)) for k, r in json.load(f)["spells"].items()}
    return _SP_SHARE.get(name, 1.0)


def _spells_mod():
    """The spells package (late import, one for the module)."""
    from . import spells
    return spells


def _sp_keep(values: dict) -> float:
    """Fraction of the class-list SP cost a cast really pays: ``1 - spells.sp_cost_reduction`` of the sheet (sp_cost_pct, sp_cost_reduction; 1.0 when none)."""
    spells = _spells_mod()
    return 1.0 - spells.sp_cost_reduction(values, spells._defaults(None))


def heal_ledger(build, sheet, L: int, enh_by_level=None) -> list:
    """Heal sources owned at L with HP per use, SP cost and uses per rest: cache cure spells (E), Lay on Hands (M), Healing Hands (M)."""
    v = _values(sheet)
    cbl = _cbl(build)
    amp = max(0.0, 100 + float(v.get("healing_amp") or 0)) / 100.0  # amp <= -100 % heals nothing, never a negative heal
    pos = float((v.get("spell_power") or {}).get("Positive", 0)) if ledger()["heal"]["positive_spell_power_scales_cures"]["v"] else 0.0
    sp_pool = float(v.get("sp") or 0)
    data = _data()
    out = []
    for ev_ in heal_events(build, enh_by_level):
        if ev_["level"] > L:
            continue
        if ev_["kind"] == "spell":
            cs = _class_spell(ev_["class"], ev_["name"])
            cl, cap = cure_cl_cap(v, ev_["class"], ev_["name"], data.spells[ev_["name"]].get("school"), _caster_level(sheet, build, ev_["class"]), (cs or {}).get("max_caster_level"))
            amount = _dice_amount(data.spells[ev_["name"]]["dice"], cl, cap) * (1 + pos * _spell_power_share(ev_["name"]) / 100.0) * amp
            cost = _cure_cost(ev_["class"], ev_["name"], cs)
            if cost:
                cost *= _sp_keep(v)
            out.append(dict(ev_, amount=amount, sp_cost=cost, casts_per_rest=math.floor(sp_pool / cost) if cost else None, cl=cl))
        elif ev_["name"] == "Lay on Hands":
            cha_mod = (float(v.get("cha", 10)) - 10) // 2
            pl = class_level_at(cbl, L, ev_["class"])
            out.append(dict(ev_, amount=(10 + pl) * max(cha_mod, 0) * amp, sp_cost=None, casts_per_rest=_lay_on_hands_uses(build)))
        elif ev_["name"] == "Healing Hands":
            wis_mod = (float(v.get("wis", 10)) - 10) // 2
            out.append(dict(ev_, amount=(10 + L) * max(wis_mod, 0) * amp, sp_cost=None, casts_per_rest=1))
    return out


def heal_pull(build, sheet, L: int, skull: int = 0, n_h: int = 2, enh_by_level=None) -> dict:
    """Design 3.5 ``heal_pull``: min(uses per rest, N_h) x potency x reaper.SELF_HEAL_COMBAT[skull], capped at 25 % of HP; best single source.

    Evidence: slot gates and cure dice E (cache), Lay on Hands M (wiki), N_h and the cap D, Reaper table M. Returns {hp, raw, cap, capped, source, rows}.
    """
    from . import reaper
    skull = reaper.check_skull(skull or 0)
    hp = float(_values(sheet).get("hp") or 0)
    rows = []
    for s in heal_ledger(build, sheet, L, enh_by_level):
        casts = s["casts_per_rest"] if s["casts_per_rest"] is not None else n_h
        k = min(casts, n_h)
        rows.append(dict(s, pull_hp=k * s["amount"] * reaper.self_heal_combat(skull), casts_used=k))
    best = max(rows, key=lambda r: r["pull_hp"], default=None)
    raw = max(0.0, best["pull_hp"]) if best else 0.0
    cap = HEAL_CAP_FRAC * hp
    return {"hp": min(raw, cap), "raw": raw, "cap": cap, "capped": raw > cap, "source": best and best["name"], "n_h": n_h, "skull": skull,
            "rows": [{k: r.get(k) for k in ("name", "kind", "level", "amount", "sp_cost", "casts_per_rest", "pull_hp")}
                     for r in sorted(rows, key=lambda r: -r["pull_hp"])[:6]], "ev": "D"}


def ehp_eff(build, sheet, L: int, skull: int = 0, n_h: int = 2, enh_by_level=None) -> dict:
    """``EHP(L) + heal_pull(L)`` (design 3.5) with ledger temp HP; ``tough_floor`` is the kernel WITHOUT heal_pull (the floor must ignore it)."""
    t = temp_hp_at(build, sheet, L, enh_by_level)
    k = ehp_kernel(sheet, skull, temp_hp=t["temp_hp"])
    h = heal_pull(build, sheet, L, skull, n_h, enh_by_level)
    return {"ehp_eff": k["ehp"] + h["hp"], "tough_floor": k["ehp"], "kernel": k, "heal": h, "temp": t}


# --------------------------------------------------------------------------- duty
def casts_needed(difficulty: str | None = None) -> dict:
    """Casts a pull model needs per rest: from the rest interval of ``difficulty`` (M) when given, else the whole D range (lo/mid/hi)."""
    lo, hi = CASTS_NEEDED_RANGE
    if difficulty:
        d = difficulty.lower()
        if re.fullmatch(r"r\d+", d):
            d = "reaper"
        if d not in REST_INTERVAL_MIN:
            raise ValueError(f"unknown difficulty {difficulty!r}. Fix: use one of {sorted(REST_INTERVAL_MIN)} or r1..r10")
        mid = CASTS_NEEDED[REST_INTERVAL_MIN[d]]
        interval = REST_INTERVAL_MIN[d]
    else:
        mid, interval = round((lo + hi) / 2), None
    return {"lo": lo, "mid": mid, "hi": hi, "difficulty": difficulty, "rest_interval_min": interval, "ev": "D"}


def main_spell(build, sheet, L: int) -> dict | None:
    """The owned damage spell with the best expected damage per SP at level L (cost from the class list, E, after the sheet's SP cost reduction): {name, cost, dmg, class} or None."""
    spells = _spells_mod()
    sp, _ = spells.tables()
    keep = _sp_keep(_values(sheet))
    best = None
    for name, e in sp.items():
        if not e["parts"]:
            continue
        got = spell_arrival(build, name)
        if not got or got[0] > L:
            continue
        cost = float((_class_spell(got[1], name) or {}).get("cost") or 0) * keep
        if cost <= 0:
            continue
        dmg = spell_cast_damage(name, sheet, build, got[1])["dmg_after_save"]
        if best is None or dmg / cost > best["dmg_per_sp"]:
            best = {"name": name, "cost": cost, "dmg": dmg, "dmg_per_sp": dmg / cost, "class": got[1]}
    return best


def duty(build, sheet, L: int, difficulty: str | None = None) -> dict:
    """``min(1, casts_per_rest / casts_needed)`` with casts_per_rest = SP / main-spell cost; 1.0 for a build with no resource (design 3.5).

    lo / mid / hi use casts_needed hi / mid / lo, so lo is the pessimistic value. Evidence D (casts needed), E (SP pool and cost).
    """
    sp_pool = float(_values(sheet).get("sp") or 0)
    main = main_spell(build, sheet, L) if sp_pool > 0 else None
    cn = casts_needed(difficulty)
    if not main:
        return {"lo": 1.0, "mid": 1.0, "hi": 1.0, "casts_per_rest": None, "main": None, "casts_needed": cn, "ev": "D"}
    cpr = math.floor(sp_pool / main["cost"])
    return {"lo": min(1.0, cpr / cn["hi"]), "mid": min(1.0, cpr / cn["mid"]), "hi": min(1.0, cpr / cn["lo"]), "casts_per_rest": cpr,
            "main": main["name"], "casts_needed": cn, "ev": "D"}


# --------------------------------------------------------------------------- pace
_MS_INV: dict = {}


def movement_sources() -> dict:
    """Inventory of every ``MovementSpeed`` effect in the cache by source kind, permanent versus clickie (the W-C1 probe, src#maint-notes-leveling-dims)."""
    if _MS_INV:
        return _MS_INV
    data = _data()
    rows = []

    def scan(kind, name, effects):
        for e in effects or []:
            if "MovementSpeed" in e["types"]:
                rows.append({"kind": kind, "name": name, "bonus": e.get("bonus"), "amount": (e.get("amount") or [])[:4],
                             "permanent": e.get("bonus") not in PERMANENT_NOT})
    for k, v in data.feats.items():
        scan("feat", k, v.get("effects"))
    for tn, t in data.trees.items():
        for it in t["items"]:
            scan("tree:" + tn, it["name"], it.get("effects"))
            for s in it.get("selections", []):
                scan("tree:" + tn, it["name"] + " / " + s["name"], s.get("effects"))
    for k, v in data.items.items():
        scan("item", k, v.get("effects"))
    for k, vs in data.itembuffs.items():
        for v in vs:
            scan("itembuff", k, v.get("effects"))
    for k, v in data.augments.items():
        scan("augment", k, v.get("effects"))
    for k, v in data.races.items():
        scan("race", k, v.get("effects"))
    for k, v in data.self_party_buffs.items():
        scan("buff", k, v.get("effects"))
    for k, v in data.guild_buffs.items():
        scan("guildbuff", k, v.get("effects"))
    _MS_INV.update({"rows": rows, "n": len(rows), "permanent": sum(1 for r in rows if r["permanent"])})
    return _MS_INV


def movement_speed(build, sheet=None, scenario: dict | None = None) -> dict:
    """Permanent MovementSpeed total (percent) of the build.

    Uses ``sheet['values']['movement_speed_pct']`` when stats.py exports it (change request CR-3 in src#maint-notes-leveling-dims); otherwise runs the
    source-collection half of ``stats._Engine`` (a private class, about 0.25 s) and sums the applied contributions that are not Action Boost
    clickies. Evidence E for the effect values, D for the permanent / clickie split.
    """
    v = _values(sheet)
    if isinstance(v.get("movement_speed_pct"), (int, float)):
        # the sheet total sums every applied MovementSpeed row, Action Boost clickies (20 s) included: take their points back out of it
        rows = [c for c in ((sheet or {}).get("breakdowns") or {}).get("movement_speed_pct") or []
                if c.get("applied", True) and c.get("points") and c.get("bonus") in PERMANENT_NOT]
        return {"ms": float(v["movement_speed_pct"]) - float(sum(c["points"] for c in rows)), "source": "sheet", "ev": "E", "contributions": [],
                "clickies_ignored": [{"source": c["source"], "points": c["points"]} for c in rows]}
    from . import scenario as sc_mod, stats
    sc = scenario if scenario is not None else sc_mod.get("P0")
    eng = stats._Engine(build, _data(), sc, None)
    eng.pooled_feats, eng.granted_done_n = {}, {}
    eng.assumed_skills = set(stats.SPELL_POWER_SKILL.values()) | {"Spellcraft", "Intimidate"}
    eng.setup_levels()
    eng.resolve_gear()
    eng.drop_unwearable_gear()
    eng.setup_gear_context()
    eng.add_ability_sources()
    eng.collect_feats()
    eng.add_tree_entries(build.enhancements, "Enh")
    eng.add_tree_entries(build.destinies, "Destiny")
    eng.add_gear_effects()
    eng.add_scenario_buffs()
    eng.add_guild_buffs()
    eng.add_feats_to_pool()
    eng.ranks = eng.skill_ranks()
    eng.ctx.skills = dict(eng.ranks)
    eng.settle()
    rows = [c for c in eng.total({"MovementSpeed"}).contributions if c.get("applied", True) and c.get("points")]
    perm = [c for c in rows if c.get("bonus") not in PERMANENT_NOT]
    return {"ms": float(sum(c["points"] for c in perm)), "source": "engine", "ev": "E",
            "contributions": [{"source": c["source"], "bonus": c["bonus"], "points": c["points"]} for c in perm],
            "clickies_ignored": [{"source": c["source"], "points": c["points"]} for c in rows if c.get("bonus") in PERMANENT_NOT]}


def pace(build, sheet=None, scenario: dict | None = None) -> dict:
    """``1 + MovementSpeed total / 100`` (design 3.5)."""
    m = movement_speed(build, sheet, scenario)
    return dict(m, pace=1.0 + m["ms"] / 100.0)


# --------------------------------------------------------------------------- utility, supply, cliff
def utility(sheet, L: int) -> dict:
    """Trap / lock / UMD skill totals against a placeholder trap DC curve (design 3.5: ledger only, weight 0 by default). Totals E, DC D."""
    sk = _values(sheet).get("skills") or {}
    dc = TRAP_DC_BASE + TRAP_DC_PER_LEVEL * min(int(L), 36)
    tot = {"disable_device": sk.get("Disable Device"), "open_lock": sk.get("Open Lock"), "search": sk.get("Search"),
           "use_magical_device": sk.get("Use Magic Device")}
    best_trap = max([x for x in (tot["disable_device"], tot["search"]) if x is not None], default=None)
    return {"totals": tot, "trap_dc_placeholder": dc, "trap_reach": (best_trap - dc) if best_trap is not None else None, "ev": "D", "weight": 0.0}


def supply(L: int, content: str = "vip", window: int = 1) -> dict:
    """Quests at level L +-window for the access: 'f2p' counts only the Free to Play pack, 'vip' / 'premium' every pack (data E, threshold D)."""
    sup = ledger()["supply"]
    key = "f2p" if content == "f2p" else "all"
    n = sum(sup[key][str(x)] for x in range(L - window, L + window + 1) if 1 <= x <= 36)
    return {"level": L, "content": content, "count_window": n, "count_level": sup[key].get(str(L), 0), "gap": n < sup["min_for_content"],
            "min": sup["min_for_content"], "ev": "D"}


def cliff(difficulty: str = "elite", lo: int = 1, hi: int = 36) -> dict:
    """The heroic-to-epic annotation: window 20-23 when the band touches it and difficulty is hard or above (single source, evidence D)."""
    d = difficulty.lower()
    hard_up = d in ("hard", "elite") or bool(re.fullmatch(r"r\d+", d))
    on = hard_up and lo <= CLIFF_WINDOW[1] and hi >= CLIFF_WINDOW[0]
    return {"window": list(CLIFF_WINDOW) if on else None, "notes": list(CLIFF_NOTES) if on else [], "ev": "D",
            "single_source": "Axlett 2026-08-08, pre-U81.4 (src#maint-leveling-qol 1.2)"}


# --------------------------------------------------------------------------- composition helpers (design 3.5, pure arithmetic)
def capped(x: float | None, cap: float = C_CAP) -> float | None:
    """Index capped at 2.0 (design 3.5); None stays None."""
    return None if x is None else min(float(x), cap)


def comfort(c_clear: float, c_ehp: float) -> float:
    """``sqrt(min(c_clear, 2) x min(c_ehp, 2))`` (design 3.5)."""
    return math.sqrt(min(c_clear, C_CAP) * min(c_ehp, C_CAP))


def speed(c_clear: float, c_pace: float, tau: float = 0.45) -> float:
    """``1 / ((1-tau)/min(c_clear,2) + tau/c_pace)`` (design 3.5, harmonic: fight time plus travel time)."""
    return 1.0 / ((1 - tau) / max(min(c_clear, C_CAP), 1e-9) + tau / max(c_pace, 1e-9))


def sustain_values(build, sheet, L: int, enh_by_level=None) -> dict:
    """What stats.py would need to put in ``temp_hp`` / ``self_heal`` (change request CR-1): ledger temp HP and heal per fight second.

    ``self_heal`` is HP per second over survival's nominal fight (``fight_s`` 30 s): heal_pull / fight_s, the unit ``survival.margins`` expects.
    """
    from . import survival
    t = temp_hp_at(build, sheet, L, enh_by_level)
    h = heal_pull(build, sheet, L, 0, 2, enh_by_level)
    return {"temp_hp": t["temp_hp"], "self_heal": h["hp"] / survival.DEFAULT_PARAMS["fight_s"], "ev": "D"}
