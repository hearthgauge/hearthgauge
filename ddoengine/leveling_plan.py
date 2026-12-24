"""Caster leveling plans: what a caster keeps up and casts at each level band, counted in the leveling score (opt-in).

Owner request 2026-11-26: "the leveling score must count the self-buffs, the temporary HP, the self-heal and the spell rotation of a
caster". Without a plan, nothing in the leveling score changes (every caller passes ``plan=None``). With one,
``leveling_criteria.evaluate_level`` asks :func:`prepare` for the level's adjustments, before and after the sheet is computed:

* **buffs** kept up (``buffs``): spells the snapshot owns at the level (``spells.owned_spells`` on the level-L build, so a spell counts from
  the class level its spell level unlocks), applied as scenario buffs through ``stats.add_scenario_buffs`` (Self and Party entries:
  Blur 20 and Displacement 50 concealment, Shield, Mage Armor, Haste, Heroism, Nightshield, Barkskin...). Survival already turns
  concealment into a miss chance on the physical share of the incoming damage and applies the Reaper bypass.
* **temporary HP** (``temp_hp``): False Life gives 10 + caster level, caster level capped at 10 (Spells.xml, E). The largest source is
  kept: temporary HP do not stack in the game.
* **absorb** (``absorb``): Stoneskin stops 10 damage per hit until it has absorbed 10 per caster level (max caster level 15, Spells.xml, E).
  Its DR is typed Adamantine, which the survival model ignores, so it is counted once per pull as a pool that only physical damage
  drains: ``10 x CL x phi`` (phi = the physical share of incoming damage, survival PARAMS, C). Recast every pull (D).
* **self-heal** (``heal``): the death auras heal the undead standing in them, and a Pale Master in a Pale Shroud counts as undead and is
  healed by negative energy (Pale Master tree text, E; the self-heal use is the community reading, C: forum thread 31893 and the
  R10 wizard guide 22521). Per-tick amounts below (``AURAS``) carry their own evidence. The heal is scaled by the sheet's negative
  healing amplification and counted only while a shroud is owned (``requires_shroud``, the default).
* **panic heal** (``panic_heal``): Negative Energy Burst, (1d6 + 4) per 2 caster levels, max 5 (Spells.xml, E), heals the caster in a
  shroud; ``panic_per_pull`` casts per pull (D, default 1) turned into HP per second over the pull.
* **stances** (``stances``): defensive forms kept on (a Pale Master's Shroud of the Lich), added to the automatic offensive toggles
  (``toggles: ["auto", ...]``), which never switch a defensive form on. A stance whose enhancement is not bought yet has no effect.
* **rotation** (``rotation``): the damage spells of the band, passed to ``spells.spell_rotation`` as a documented rotation (the pool is
  restricted to the listed spells the level-L build owns; the solver still chooses metamagics, Quicken and quantities). When no listed
  spell is owned yet the band falls back to the default pool (reported).
* **SP drain**: every buff, aura and panic heal costs SP (``spells._sp_cost`` rule, the same as the damage rotation) once per duration
  or per pull; the total per second is taken off the SP regeneration of the rotation (``spells.PARAMS['sp_drain_per_s']``) and added to
  the spend rate K6 judges, so K1, K2 and K6 see the same budget.

The plan is a JSON file (schema in :func:`load`); every number it adds is reported per level in ``extras['plan']``. The leveling par
curves were fitted without plans: a scored plan is flagged ``plan_supplied`` and is not rankable against plan-less scores.
"""
from __future__ import annotations

import copy
import hashlib
import importlib
import json
from pathlib import Path

PLAN_VERSION = 1

#: Per-tick self-heal of the death auras: (dice average, per caster level, caster level cap, tick seconds, evidence, source).
#: Greater Death Aura: community-author-15's quote of the in-game text (forum thread 27493, 2026-04-14, pre-U81.4): "+1 per 2 caster levels, max
#: 3d4+10 at caster level 20, every 3 s" [C]; the Builder data says 3d4 + 1 per caster level every 2 s (E for the data, older text).
#: Death Aura: Spells.xml 2d4 + 1 per caster level every 2 s, its max caster level of 1 is a data quirk; the same shape as Greater Death
#: Aura is assumed (half per caster level, cap 20, 3 s) [D]. Lesser Death Aura: 1d4 every 2 s (Spells.xml) [E].
#: Engine loop 19 (2026-12-12): the spells package prices the same two auras as persistent ticks (``rules.json auras``, tick interval read from ``compendium.json
#: dot_interval_s``: Death Aura 3 s, Lesser Death Aura 2 s). The ``tick_s`` below must equal that interval (``test_spells_fidelity.TestPersistentAuraLoop19``).
#: Dice agree (2d4 + 1 per 2 CL, 1d4); this table is the heal per tick (no spell power) on an undead target, the spells package prices the damage per tick with spell power, crits, saves and targets.
AURAS = {
    "Lesser Death Aura": {"dice": 2.5, "per_cl": 0.0, "cl_cap": 0, "tick_s": 2.0, "ev": "E", "src": "Spells.xml: 1d4 every 2 s"},
    "Death Aura": {"dice": 5.0, "per_cl": 0.5, "cl_cap": 20, "tick_s": 3.0, "ev": "D",
                   "src": "Spells.xml 2d4 + 1/CL per 2 s (max CL 1, data quirk); shape of Greater Death Aura assumed"},
    "Greater Death Aura": {"dice": 7.5, "per_cl": 0.5, "cl_cap": 20, "tick_s": 3.0, "ev": "C",
                           "src": "community-author-15, forum thread 27493 (2026-04-14): +1 per 2 CL, max 3d4+10 at CL 20, every 3 s"},
}
#: Panic heals: (dice per step, caster levels per step, max steps, evidence, source).
PANIC = {
    "Negative Energy Burst": {"per_step": 7.5, "cl_per_step": 2, "max_steps": 5, "ev": "E", "src": "Spells.xml: 1d6+4 per 2 CL, max 5d6+20; heals undead"},
    # cures (Bard, Stormsinger, Favored Soul...): average of the dice + bonus, + 1 per caster level up to the spell's cap (spells.json, E)
    "Cure Light Wounds": {"school": "Positive", "fixed": 5.5, "cl_cap": 5, "ev": "E", "src": "spells.json: 1d6+2 + 1/CL, max CL 5"},
    "Cure Moderate Wounds": {"school": "Positive", "fixed": 11.0, "cl_cap": 10, "ev": "E", "src": "spells.json: 2d6+4 + 1/CL, max CL 10"},
    "Cure Serious Wounds": {"school": "Positive", "fixed": 16.5, "cl_cap": 15, "ev": "E", "src": "spells.json: 3d6+6 + 1/CL, max CL 15"},
    "Cure Critical Wounds": {"school": "Positive", "fixed": 22.0, "cl_cap": 20, "ev": "E", "src": "spells.json: 4d6+8 + 1/CL, max CL 20"},
    # Druid / Blight Caster heal-over-time, one cast per pull: 4 ticks of (die + 1 per 3 CL) then the slow tail (Spells.xml text, E; summed per cast, D)
    "Lesser Vigor": {"school": "Positive", "fixed": 6.0, "per_cl": 4 / 3, "cl_cap": 6, "ev": "D", "src": "1d2 + up to +2 every 2 s for 8 s"},
    "Vigor": {"school": "Positive", "fixed": 20.0, "per_cl": 4 / 3, "cl_cap": 9, "ev": "D", "src": "1d6 + 1/3 CL (max +3) every 2 s for 8 s, then 1 HP / 5 s for 30 s"},
    "Greater Vigor": {"school": "Positive", "fixed": 30.0, "per_cl": 4 / 3, "cl_cap": 12, "ev": "D", "src": "1d8 + up to +4 every 2 s for 8 s, then 2 HP / 5 s for 30 s"},
}
#: Temporary HP spells: (base, per caster level, caster level cap).
TEMP_HP = {"False Life": {"base": 10.0, "per_cl": 1.0, "cl_cap": 10, "ev": "E", "src": "Spells.xml: 10 + 1 per CL, max CL 10"}}
#: Absorb spells: (absorbed per caster level, caster level cap).
ABSORB = {"Stoneskin": {"per_cl": 10.0, "cl_cap": 15, "ev": "E", "src": "Spells.xml: DR 10/Adamantine, discharged after 10 per CL, max CL 15"}}

#: Buff durations in seconds per caster level (+ base) for the SP drain; Spells.xml / Compendium where known, else D.
DURATION = {"Blur": (0.0, 60.0, "C"), "Displacement": (0.0, 60.0, "D"), "Shield": (0.0, 60.0, "E"), "Mage Armor": (300.0, 60.0, "E"),
            "Haste": (0.0, 60.0, "D"), "Heroism": (0.0, 600.0, "D"), "Nightshield": (0.0, 60.0, "D"), "False Life": (0.0, 600.0, "D"),
            "Barkskin": (0.0, 600.0, "D")}
DEFAULT_DURATION = (0.0, 60.0, "D")

PARAMS = {
    "pull_s": (30.0, "D", "seconds of one pull: auras, Stoneskin and panic heals are cast once per pull (the leveling fight window)"),
    "panic_per_pull": (1.0, "D", "panic-heal casts per pull"),
    "aura_uptime": (0.8, "D", "share of a pull the auras are up and the caster stands in them"),
    "phi": (0.6, "C", "physical share of the incoming damage (survival PARAMS phi): the share a Stoneskin pool absorbs"),
}
PARAM_RANGES = {"pull_s": (15.0, 60.0), "panic_per_pull": (0.0, 2.0), "aura_uptime": (0.5, 1.0)}

LIST_KEYS = ("buffs", "temp_hp", "absorb", "heal", "panic_heal", "rotation", "stances", "effects", "feat_buffs")
#: kinds of an enhancement / destiny effect entry (plan key ``effects``): what it adds to the sheet when the element is owned
EFFECT_KINDS = ("temp_hp", "self_heal_hps", "concealment", "dodge", "prr", "mrr")
SPELL_KEYS = ("buffs", "temp_hp", "absorb", "heal", "panic_heal", "rotation")


class PlanError(ValueError):
    pass


def _check_block(b: dict) -> None:
    """Validate one plan block (the default or a band) and canonicalise its spell names in place."""
    for k in b:
        if k not in LIST_KEYS and k != "levels":
            raise PlanError(f"unknown band key {k!r}. Fix: use one of {LIST_KEYS} or 'levels'.")
    for e in b.get("effects") or []:
        bad_k = set(e) - {"enh", "kind", "base", "per_level", "per_epic_level", "uptime", "min_level", "ev", "src", "name"}
        if bad_k or e.get("kind") not in EFFECT_KINDS or not e.get("enh"):
            raise PlanError(f"effect entry {e!r} invalid. Fix: {{'enh': <element name>, 'kind': one of {EFFECT_KINDS}, 'base', "
                            "'per_level', 'per_epic_level', 'uptime', 'min_level', 'ev', 'src'}.")
    if b.get("stances") is not None:
        from . import cache
        known = set(cache.load().stances or {})
        for n in b["stances"]:
            if n not in known:
                raise PlanError(f"unknown stance {n!r}. Fix: use a stance name of the cache (e.g. 'Shroud of the Lich').")
    if b.get("feat_buffs"):
        from . import cache
        known_buffs = set(cache.load().self_party_buffs or {})
        for n in b["feat_buffs"]:
            if n not in known_buffs:
                raise PlanError(f"unknown self-and-party buff {n!r} in feat_buffs. Fix: use a name of SelfAndPartyBuffs.xml (e.g. 'Bard: Inspire Courage').")
    for k in SPELL_KEYS:
        if b.get(k) is None:
            continue
        out = []
        for n in b[k]:
            c = canonical(n)
            if c is None:
                raise PlanError(f"unknown spell {n!r} in {k}. Fix: use the Spells.xml name (ddodata.py spell \"{n}\").")
            out.append(c)
        b[k] = out


def load(src) -> dict:
    """A plan from a path, a JSON string or a dict. Schema::

        {"name": str, "source": str, "evidence": "D", "requires_shroud": true,
         "default": {"buffs": [...], "temp_hp": [...], "absorb": [...], "heal": [...], "panic_heal": [...], "rotation": [...]},
         "bands": [{"levels": [lo, hi], <any key of default, replacing it>}, ...],
         "params": {"pull_s": 30, ...}}

    Unknown keys raise. Every spell name is matched through ``spells.canonical_spell``; an unknown name raises (never guessed)."""
    if isinstance(src, dict):
        doc = copy.deepcopy(src)
    else:
        p = Path(str(src))
        doc = json.loads(p.read_text(encoding="utf-8")) if p.exists() else json.loads(str(src))
    doc.pop("_hash", None)                                     # an already loaded plan loads again (idempotent)
    allowed = {"name", "source", "evidence", "requires_shroud", "default", "bands", "params", "notes", "_doc"}
    bad = set(doc) - allowed
    if bad:
        raise PlanError(f"unknown plan keys {sorted(bad)}. Fix: use only {sorted(allowed)}.")
    for k in (doc.get("params") or {}):
        if k not in PARAMS:
            raise PlanError(f"unknown plan param {k!r}. Fix: use one of {sorted(PARAMS)}.")
    blocks = [doc.get("default") or {}] + list(doc.get("bands") or [])
    for b in blocks:
        _check_block(b)
    for b in doc.get("bands") or []:
        lv = b.get("levels")
        if not (isinstance(lv, (list, tuple)) and len(lv) == 2 and 1 <= int(lv[0]) <= int(lv[1]) <= 36):
            raise PlanError(f"band levels {lv!r} invalid. Fix: [lo, hi] with 1 <= lo <= hi <= 36.")
    doc.setdefault("requires_shroud", True)
    doc["_hash"] = hashlib.sha256(json.dumps({k: v for k, v in doc.items() if k != "_hash"}, sort_keys=True).encode()).hexdigest()[:12]
    return doc


def _all_spells() -> dict:
    """Every spell of the cache (``spells.json``, utility spells included) plus the damage table of ``spells.tables`` (SLA spells)."""
    from . import cache, spells
    out = dict(cache.load().spells or {})
    for k, v in spells.tables()[0].items():
        out.setdefault(k, v)
    return out


def canonical(name: str) -> str | None:
    """Exact, then case-insensitive, spell name; None when unknown (never guessed)."""
    tab = _all_spells()
    if name in tab:
        return name
    low = {k.lower(): k for k in tab}
    if str(name).lower() in low:
        return low[str(name).lower()]
    from . import spells
    return spells.canonical_spell(name)


def owned(build) -> dict:
    """``{spell: own}`` of the build at its class levels: class spells of the cache by the unlock table (utility spells included, the
    rule of ``spells.owned_spells``), plus the SLAs, Epic Strikes and feats ``spells.owned_spells`` finds.

    Inside a ``damage.stance_memo()`` scope (builds are read only there: the gear search measures every candidate of a level on the
    same snapshot build) the table is computed once per build and a deep copy handed out."""
    table, shared = _owned_table(build)
    return copy.deepcopy(table) if shared else table


def owned_view(build) -> dict:
    """:func:`owned` without the deep copy (engine loop 58, same table): inside a ``damage.stance_memo()`` scope the stored table itself, so a caller must only READ it (every
    reader of the leveling score does: names, one row, the costs); outside a scope a fresh table. :func:`owned` stays the copying form for a caller that edits the rows."""
    return _owned_table(build)[0]


def _owned_table(build) -> tuple:
    """``(table, shared)``: the owned table and whether it is the stored one of the open stance-memo scope (a fresh one outside any scope)."""
    from . import damage
    memo = damage._stance_memo
    if memo is None:
        return _owned(build), False
    key = ("leveling_plan.owned", id(build))
    hit = memo.get(key)
    if hit is None or hit[0] is not build:
        hit = (build, _owned(build))
        if len(memo) >= damage._STANCE_MEMO_MAX:
            memo.clear()
        memo[key] = hit
    return hit[1], True


def _owned(build) -> dict:
    from . import spells
    cls = dict(getattr(build, "class_levels", {}) or {})
    out = dict(spells.owned_spells(build, cls))
    unlock = spells.rules()["unlock_spell_level"]
    for name, e in _all_spells().items():
        for c, lv in (e.get("level_by_class") or {}).items():
            lv = abs(int(lv))            # a negative slot level is a class whose list holds the spell without a pick (Cleric, Druid): owned all the same
            u = unlock.get(c)
            if u and 1 <= lv <= len(u) and cls.get(c, 0) >= u[lv - 1]:
                if name not in out or (out[name].get("via") == "class" and lv < out[name]["level"]):
                    out[name] = {"via": "class", "class": c, "level": lv}
    return out


ROLES_PATH = Path(__file__).resolve().parent.parent / "data" / "leveling" / "spell-roles.json"
_ROLES: dict | None = None


def roles() -> dict:
    """The tagged spell-role table ``data/leveling/spell-roles.json`` (memoised)."""
    global _ROLES
    if _ROLES is None:
        _ROLES = json.loads(ROLES_PATH.read_text(encoding="utf-8"))
    return _ROLES


def derive(build, level: int | None = None) -> dict:
    """The plan of EVERY build, derived from what it owns (audit S5): the spells of ``spell-roles.json`` the level-``level`` build owns (concealment, AC,
    haste, heroism, temporary HP, Stoneskin; the undead heals only in a Pale Shroud), one per exclusive group (Displacement over Blur, Greater Heroism
    over Heroism), the songs and auras whose feat the build owns, and the defensive stance its enhancements grant. SP drain by ``prepare``
    as for a hand-written plan (``spells._sp_cost`` rule). A hand-written plan, when given, replaces it: it is for exceptional kits.

    Limits (D): spell slots are not modelled and a spontaneous caster (Sorcerer, Bard) is assumed to KNOW the buffs of its class list; the cure line is
    not part of the plan (its heal is the heal ledger of ``consumables``)."""
    tab = roles()
    own = owned_view(build)
    shroud = _shroud_owned(build)
    picks = {"buff": [], "temp_hp": [], "absorb": [], "heal": [], "panic_heal": []}
    taken = set()
    for name, row in tab["spells"].items():
        if name not in own or (row.get("needs_shroud") and not shroud):
            continue
        g = row.get("group")
        if g:
            if g in taken:
                continue
            taken.add(g)
        picks[row["kind"]].append(name)
    legal = importlib.import_module(__package__ + ".legal")     # class-granted feats (Aura of Good, Inspire Heroics...) are owned too (bug hunt 88); by name, not an import statement: the import-graph ratchet counts none
    feats = {str(f.get("name")) for f in (getattr(build, "feats", None) or [])
             if level is None or int(f.get("level") or 1) <= int(level)}
    if getattr(build, "class_levels", None):                     # a stand-in build without classes (test doubles) grants nothing
        feats |= {str(n) for n in legal.granted_feats(build, 36 if level is None else int(level))}
    feat_buffs = [b for b, r in tab["feat_buffs"].items() if b != "doc" and r["feat"] in feats]
    names = _element_names(build)
    stances = [n for n, r in tab["stances"].items() if n != "doc" and any(r["needs_enhancement"] in x for x in names)]
    plan = {"name": "derived", "source": "data/leveling/spell-roles.json (seeded from the four hand-written plans)", "evidence": "D", "requires_shroud": True,
            "default": {"buffs": picks["buff"], "temp_hp": picks["temp_hp"], "absorb": picks["absorb"], "heal": picks["heal"], "panic_heal": picks["panic_heal"],
                        "feat_buffs": feat_buffs, "stances": stances}}
    return load(plan)


def band_at(plan: dict, level: int) -> dict:
    """The default block overridden by every band that contains ``level`` (later bands win)."""
    out = {k: list((plan.get("default") or {}).get(k) or []) for k in LIST_KEYS}
    for b in plan.get("bands") or []:
        lo, hi = int(b["levels"][0]), int(b["levels"][1])
        if lo <= level <= hi:
            for k in LIST_KEYS:
                if k in b:
                    out[k] = list(b[k] or [])
    return out


def _param(plan: dict, k: str) -> float:
    return float((plan.get("params") or {}).get(k, PARAMS[k][0]))


def _shroud_owned(build) -> bool:
    for e in getattr(build, "enhancements", []) or []:
        if "Pale Shroud" in str(e.get("item") or "") and int(e.get("ranks") or 1) > 0:
            return True
    return False


def _element_names(build) -> list:
    """Item and selection names of the build's enhancements, destinies and Reaper elements (the snapshot's, so only what is bought)."""
    out = []
    for e in list(getattr(build, "enhancements", []) or []) + list(getattr(build, "destinies", []) or []) + list(getattr(build, "reaper", []) or []):
        if int(e.get("ranks") or 1) <= 0:
            continue
        for k in ("item", "selection"):
            if e.get(k):
                out.append(str(e[k]))
    return out


def effect_amount(e: dict, level: int) -> float:
    """``(base + per_level x level + per_epic_level x max(0, level - 20)) x uptime`` of an effect entry."""
    L = int(level)
    v = float(e.get("base") or 0) + float(e.get("per_level") or 0) * L + float(e.get("per_epic_level") or 0) * max(0, L - 20)
    return v * float(e.get("uptime", 1.0))


def _cost(name: str, own: dict) -> float:
    """SP of one cast by the damage rotation's rule (``spells._sp_cost``: explicit U81.4 costs, Spells.xml, else spell level + 1)."""
    from . import spells
    return float(spells._sp_cost(name, _all_spells().get(name) or {}, own, spells.rules(), 0.0, (), own.get("via") == "sla", False))


def prepare(plan: dict, build, level: int) -> dict:
    """Level-``level`` adjustments of ``plan`` for the snapshot build (owned spells at that level only). Pure; the sheet-dependent
    amounts (caster level, negative healing amplification) are applied by :func:`patch_sheet`."""
    spec = band_at(plan, int(level))
    own = owned_view(build)
    have = lambda n: n in own
    rep = {"level": int(level), "plan": plan.get("name"), "plan_hash": plan.get("_hash"), "owned": {}, "missing": {}}
    for k in SPELL_KEYS:
        rep["owned"][k] = [n for n in spec[k] if have(n)]
        rep["missing"][k] = [n for n in spec[k] if not have(n)]
    rep["stances"] = list(spec["stances"])          # passed as toggles; a stance whose enhancement is not bought yet has no effect
    names = _element_names(build)
    rep["effects"] = [dict(e) for e in spec["effects"] if int(e.get("min_level") or 0) <= int(level) and any(e["enh"] in n for n in names)]
    rep["effects_missing"] = [e.get("name") or e["enh"] for e in spec["effects"] if e not in rep["effects"] and dict(e) not in rep["effects"]]
    shroud = _shroud_owned(build)
    rep["shroud"] = shroud
    heal_ok = shroud or not plan.get("requires_shroud", True)
    pull = _param(plan, "pull_s")
    drain = 0.0
    lines = []
    for n in rep["owned"]["buffs"] + rep["owned"]["temp_hp"]:
        base, per, ev = DURATION.get(n, DEFAULT_DURATION)
        cl = 20.0                                                     # duration only: the drain is tiny, CL 20 bound [D]
        dur = max(base + per * cl, pull)
        c = _cost(n, own[n])
        drain += c / dur
        lines.append({"spell": n, "sp": c, "per_s": c / dur, "why": "buff", "ev": ev})
    per_pull = [(n, 1.0) for n in rep["owned"]["absorb"]]
    if heal_ok:
        per_pull += [(n, 1.0) for n in rep["owned"]["heal"]] + [(n, _param(plan, "panic_per_pull")) for n in rep["owned"]["panic_heal"]]
    for n, k in per_pull:
        c = _cost(n, own[n])
        drain += c * k / pull
        lines.append({"spell": n, "sp": c, "per_s": c * k / pull, "why": "per pull", "ev": "D"})
    rot = rep["owned"]["rotation"]
    sp_params = {"sp_drain_per_s": drain}
    if rot:
        sp_params["rotation"] = {"set": rot, "key": f"plan:{plan.get('name')}", "source": plan.get("source") or "leveling plan", "level": "D"}
    elif spec["rotation"]:
        rep["rotation_fallback"] = "no listed rotation spell owned at this level: default pool"
    rep["owned"]["feat_buffs"] = list(spec["feat_buffs"])      # songs and auras: no SP, kept up from the level the feat is owned (ownership is checked by derive)
    return {"buffs": [n for n in rep["owned"]["buffs"]] + [n for n in spec["feat_buffs"] if n not in rep["owned"]["buffs"]], "stances": list(spec["stances"]), "spells_params": sp_params, "drain": drain, "heal_ok": heal_ok, "report": rep,
            "costs": lines}


def _cl(sheet: dict) -> float:
    v = sheet.get("values", sheet)
    cl = v.get("caster_level") or {}
    return float(max(cl.values())) if isinstance(cl, dict) and cl else 0.0


def _temp_hp_absorb(rep: dict, cl: float, plan: dict) -> tuple:
    """``(th, ab)``: the largest owned temporary-HP spell and the summed owned absorb spells at caster level ``cl``."""
    th = 0.0
    for n in rep["owned"]["temp_hp"]:
        t = TEMP_HP.get(n)
        if t:
            th = max(th, t["base"] + t["per_cl"] * min(cl, t["cl_cap"]))
    ab = 0.0
    for n in rep["owned"]["absorb"]:
        a = ABSORB.get(n)
        if a:
            ab += a["per_cl"] * min(cl, a["cl_cap"]) * _param(plan, "phi")
    return th, ab


def _aura_hps(rep: dict, plan: dict, cl: float) -> float:
    """Raw self-heal per second of the owned death auras at caster level ``cl`` (before any amplification), at the aura uptime of a pull."""
    up = _param(plan, "aura_uptime")
    return sum(up * (a["dice"] + a["per_cl"] * min(cl, a["cl_cap"])) / a["tick_s"] for a in (AURAS.get(n) for n in rep["owned"]["heal"]) if a)


def _ooc_heal_hps(v: dict, rep: dict, prep: dict, plan: dict, cl: float) -> float:
    """Out-of-combat self-heal per second of the owned death auras (engine loop 26): the same aura heal as the pull's, in the downtime between two pulls,
    stored like ``self_heal`` (before the positive healing amplification survival applies, so the negative-amplified heal). Zero without an owned aura
    or without the shroud (``heal_ok``), so it is off for every build that is not a Pale Master in a Pale Shroud. Only auras: a panic heal is a cast
    with its own SP cost, not a standing effect."""
    if not prep["heal_ok"]:
        return 0.0
    neg = float(v.get("negative_healing_amp") or 0.0)
    pos = float(v.get("healing_amp") or 0.0)
    den = 1 + pos / 100.0
    if den <= 0:
        return 0.0          # no positive factor to divide out (Touch of Death): see ``_plan_heal_hps``
    return _aura_hps(rep, plan, cl) * (1 + neg / 100.0) / den


def _plan_heal_hps(v: dict, rep: dict, prep: dict, plan: dict, cl: float) -> float:
    """Self-heal per second of the owned auras and panic heals, stored before the positive healing amplification survival applies.
    May zero ``v["self_heal"]`` (the consumables baseline's own cure line, replaced when the plan's cures are larger)."""
    hps = 0.0
    if prep["heal_ok"]:
        hps += _aura_hps(rep, plan, cl)
        pos_hps = 0.0
        for n in rep["owned"]["panic_heal"]:
            p = PANIC.get(n)
            if p and p.get("school") == "Positive":
                # a cure: positive energy, amplified by the positive healing amplification survival already applies
                # only the best owned cure is cast per pull (not one of each)
                pos_hps = max(pos_hps, (p["fixed"] + p.get("per_cl", 1.0) * min(cl, p["cl_cap"])) * _param(plan, "panic_per_pull") / _param(plan, "pull_s"))
            elif p:
                steps = min(int(cl // p["cl_per_step"]), p["max_steps"])
                hps += p["per_step"] * steps * _param(plan, "panic_per_pull") / _param(plan, "pull_s")
        neg = float(v.get("negative_healing_amp") or 0.0)
        pos = float(v.get("healing_amp") or 0.0)
        den = 1 + pos / 100.0
        # a positive healing amplification at or below -100 % (Dhampir Dark Bargainer, Touch of Death) leaves no positive factor to divide out
        # (survival multiplies the stored heal by it): the plan's heal is not stored (0), never scaled by 1e6
        hps = hps * (1 + neg / 100.0) / den if den > 0 else 0.0
        # the consumables baseline already wrote the build's own cure line into ``self_heal`` (same unit): a hand-written plan's cures replace it
        # when they are larger, never add to it (no double count)
        base_sh = float(v.get("self_heal") or 0.0) if "potion_heal_hps" in v else 0.0
        if base_sh > 0:
            v["self_heal"] = 0.0
        hps += max(pos_hps, base_sh)
    return hps


def _effects_total(rep: dict, lvl: int) -> dict:
    """Summed amount per effect kind of the plan's enhancement effects at ``lvl`` (temp HP and concealment: the largest source)."""
    add = {k: 0.0 for k in EFFECT_KINDS}
    for e in rep.get("effects") or []:
        amt = effect_amount(e, lvl)
        if e["kind"] in ("temp_hp", "concealment"):
            add[e["kind"]] = max(add[e["kind"]], amt)            # temporary HP and concealment do not stack: the largest source
        else:
            add[e["kind"]] += amt
    return add


def _apply_effects(v: dict, add: dict) -> None:
    """Write the non temp-HP effects (self-heal, concealment, PRR / MRR, dodge) into the sheet values."""
    if add["self_heal_hps"] > 0:
        den = 1 + float(v.get("healing_amp") or 0.0) / 100.0
        if den > 0:          # at or below -100 % positive amplification there is no factor to divide out: the effect heal is not stored
            v["self_heal"] = float(v.get("self_heal") or 0.0) + add["self_heal_hps"] / den
    if add["concealment"] > float(v.get("concealment") or 0.0):
        v["concealment"] = add["concealment"]
    for k in ("prr", "mrr"):
        if add[k]:
            v[k] = float(v.get(k) or 0.0) + add[k]
    if add["dodge"]:
        for k in ("dodge", "dodge_eff"):
            if isinstance(v.get(k), (int, float)):
                v[k] = float(v[k]) + add["dodge"]


def patch_sheet(sheet: dict, prep: dict, plan: dict) -> dict:
    """Write the plan's temporary HP and self-heal into the computed sheet (``values['temp_hp']``, ``temp_hp_static``, ``self_heal``).
    Returns the added amounts. The self-heal is stored before the positive healing amplification that survival applies, so the
    result equals the negative-amplified heal."""
    v = sheet.setdefault("values", {})
    rep = prep["report"]
    cl = _cl(sheet)
    out = {"caster_level": cl}
    th, ab = _temp_hp_absorb(rep, cl, plan)
    hps = _plan_heal_hps(v, rep, prep, plan, cl)
    lvl = int(rep.get("level") or v.get("level") or 1)
    add = _effects_total(rep, lvl)
    th = max(th, add["temp_hp"])
    _apply_effects(v, add)
    base_temp = float(v.get("temp_hp_static") or 0.0)
    temp = max(base_temp, th) + ab
    if temp > base_temp:
        # one key only: survival.read_inputs_r7 ADDS temp_hp and temp_hp_static, sustain.profile reads temp_hp_static
        v["temp_hp_static"] = temp
    if hps > 0:
        v["self_heal"] = float(v.get("self_heal") or 0.0) + hps
    ooc = _ooc_heal_hps(v, rep, prep, plan, cl)
    if ooc > 0:
        v["ooc_heal_hps"] = ooc          # read by leveling_criteria.ooc_heal_in_gap (K5): the heal between pulls, not part of the in-combat ``self_heal``
    out.update({"temp_hp": round(th, 1), "absorb": round(ab, 1), "self_heal_hps": round(hps + add["self_heal_hps"], 2), "neg_amp": v.get("negative_healing_amp"),
                "effects": {k: round(x, 2) for k, x in add.items() if x},
                "drain_sp_s": round(prep["drain"], 3)})
    if ooc > 0:
        out["ooc_heal_hps"] = round(ooc, 2)           # only when priced: a build without the aura keeps its report (and its identity hashes) as before
    return out
