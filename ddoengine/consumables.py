"""Universal consumables baseline of the leveling score (audit findings S6, S1, S3, LV-03; WP D-leveling).

What every build is assumed to use while it levels, whatever its class, so that the score no longer says "a melee with nothing" versus "a
caster with a plan nobody passes". Data: ``data/consumables/baseline.json`` (every number ``{v, ev, src, range}``; E exact, M modelled,
C community, D default). The repository holds no price table, no Spell Point potion row and no wand or scroll row, so every usage rate is
D and the module reports **units per pull**, never gold. Policy ``cheap`` (default) is affordable at every level without crafting;
``rich`` multiplies the usage rates, adds a buff clickie and switches the guild ship buffs on (``scenario['boat']``).

One function, :func:`kit`, applied to ALL builds (same code, gated only by what the sheet and the build own: Use Magic Device, class
spell lists, the item slots the kit leaves free):

* **cure potions** (vendor): the cure spell of the tier of the character level, dice from ``spells.json`` at caster level ``min(level, cap)``,
  no spell power, healing amplification applies (wiki Healing amplification), ``potion_uses_per_pull`` per pull.
* **wands and scrolls of the cure line**: same amounts, free for a class that casts the spell, else Use Magic Device
  (``leveling_criteria.p_skill``, DC ``umd_dc_base + umd_dc_per_spell_level x spell level``).
* **item clickies** read from ``data/cache/items.json`` (``ItemClickie`` SLA, amount ``[caster level, max charges, charges per rest]``): one
  healing clickie (the best cure per use of the items wearable at the level) and one buff clickie (Haste goggles, Greater Heroism belt,
  Shield belt, Nightshield...). A buff counts as a scenario buff when its expected uptime over the rest interval reaches ``buff_uptime_min``.
* **scrolls / wands of self-buffs** (Blur, Displacement, Haste, Heroism...) for a build that does not cast the spell: UMD gated, same uptime rule.
* **purchasable power potions** (Long Lasting Potion of N Melee / Ranged / Universal Spell Power): scenario buffs by damage kind.
* **Spell Point restoratives**: a share of the pool per use, ``sp_potion_uses_per_pull`` per pull, written as the explicit stated SP
  regeneration that BOTH the damage solver (K1, K2) and K6 read (``scenario['sp_regen']``, which replaces the hidden 15 SP/s of
  ``spells.PARAMS['sp_regen_sustained_per_s']``). A shrine rest is NOT added: the K6 horizon (``pulls_needed``) is the rest interval.
* **own heals** (S3, LV-03): the heal ledger of ``leveling_dims`` (cure line, Heal, Vigor line, Lay on Hands, Healing Hands) plus the
  Repair line for a construct (Warforged, Bladeforged: the Artificer repair), for EVERY build, 2 casts per pull, capped at 25 % of HP
  (design 3.5); SP cost is returned as an SP drain.

``kit`` returns a plain dict (report included); :func:`apply` writes it into the computed sheet and :func:`scenario_patch` into the scenario.
Pure given its inputs; nothing here is fitted to a claim.

CLI  python3 -m ddoengine.consumables <build_ref> [--levels 1,12,24,36] [--policy cheap|rich]
"""
from __future__ import annotations

import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data" / "consumables" / "baseline.json"
POLICIES = ("cheap", "rich")
HEAL_CAP_FRAC = 0.25            # [D] design 3.5 heal_pull cap, the same constant as leveling_dims.HEAL_CAP_FRAC
N_HEAL_CASTS = 2                # [D] design 3.5 N_h: heal casts per pull
CONSTRUCT_RACES = ("Warforged", "Bladeforged")        # [E] races the Repair line heals (Spells.xml: Repair spells repair constructs)
REPAIR_SPELLS = ("Repair Light Damage", "Repair Moderate Damage", "Repair Serious Damage", "Repair Critical Damage")
_BASE: dict | None = None


def baseline() -> dict:
    """``data/consumables/baseline.json`` (memoised)."""
    global _BASE
    if _BASE is None:
        _BASE = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    return _BASE


def _build_tables() -> tuple:
    b = baseline()["params"]
    return ({k: (v["v"], v["ev"], v["src"]) for k, v in b.items()}, {k: tuple(v["range"]) for k, v in b.items() if "range" in v})


#: ``{name: (value, evidence letter, source)}`` and ``{name: (lo, hi)}``: the PARAMS-style tables of this module, read from the data file
PARAMS, PARAM_RANGES = _build_tables()


def param(name: str, over: dict | None = None) -> float:
    if over and name in over:
        return float(over[name])
    return float(PARAMS[name][0])


def mult(policy: str) -> float:
    """Usage-rate multiplier of a policy: 1 for ``cheap``, ``rich_mult`` for ``rich``."""
    if policy not in POLICIES:
        raise ValueError(f"unknown consumables policy {policy!r}. Fix: use one of {list(POLICIES)}.")
    return 1.0 if policy == "cheap" else param("rich_mult")


def _num(x, d: float = 0.0) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else d


def _vals(sheet: dict) -> dict:
    v = sheet.get("values") if isinstance(sheet, dict) else None
    return v if isinstance(v, dict) else (sheet or {})


# ----------------------------------------------------------------------------------------------------------- spell amounts
def _cure_amount(spell: str, cl: float, class_name: str | None = None) -> float | None:
    """Average HP of one cast of cure ``spell`` at caster level ``cl`` (capped by the spell), no spell power; None for a spell outside the cure table."""
    from . import sustain
    row = sustain.sources()["spells"].get(spell)
    if not row:
        return None
    cls = class_name if class_name in row["by_class"] else ("Cleric" if "Cleric" in row["by_class"] else next(iter(row["by_class"])))
    return sustain.spell_amount(spell, cls, float(cl), 0.0)


def _max_cl(spell: str) -> float:
    from . import sustain
    row = sustain.sources()["spells"].get(spell) or {}
    by = next(iter((row.get("by_class") or {}).values()), {})
    return float(by.get("max_cl") or 99)


def cure_tier(level: int) -> dict | None:
    """The potion tier of a character level: ``{"spell", "spell_level", "min_level"}`` (None below level 1)."""
    tier = None
    for t in baseline()["cure_tiers"]["tiers"]:
        if int(level) >= t["min_level"]:
            tier = t
    return tier


def potion_heal(level: int) -> dict:
    """Vendor cure potion of the level: ``{"spell", "amount"}`` (amount before healing amplification)."""
    t = cure_tier(level)
    if not t:
        return {"spell": None, "amount": 0.0}
    cl = min(float(level), _max_cl(t["spell"]))
    return {"spell": t["spell"], "amount": float(_cure_amount(t["spell"], cl) or 0.0), "spell_level": t["spell_level"]}


# ----------------------------------------------------------------------------------------------------------- items (clickies)
_ITEMS: dict | None = None


def _item_index() -> dict:
    """``{(item name, SLA name): (min_level, caster level, max charges, charges per rest, slots)}`` for every ItemClickie SLA of the cache."""
    global _ITEMS
    if _ITEMS is None:
        from . import cache
        out: dict = {}
        for n, it in (cache.load().items or {}).items():
            for e in it.get("effects") or []:
                if "ItemClickie" not in (e.get("types") or []) or e.get("atype") != "SLA":
                    continue
                am = list(e.get("amount") or [])
                if len(am) < 3:
                    continue
                for nm in e.get("items") or []:
                    out[(n, nm)] = (int(it.get("min_level") or 1), float(am[0]), float(am[1]), float(am[2]), list(it.get("slots") or []))
        _ITEMS = out
    return _ITEMS


def clickie_rows(kind: str, level: int) -> list:
    """The clickies of ``baseline['clickies'][kind]`` wearable at ``level``: one dict per (spell, item) with its caster level, charges per rest and slots."""
    idx = _item_index()
    out = []
    for spec in baseline()["clickies"][kind]:
        for item in spec["items"]:
            got = idx.get((item, spec["spell"]))
            if not got or got[0] > int(level):
                continue
            min_l, cl, mx, per_rest, slots = got
            rest = per_rest if per_rest > 0 else mx / param("clickie_finite_rests")
            out.append({"spell": spec["spell"], "item": item, "min_level": min_l, "cl": cl, "max_charges": mx, "per_rest": rest, "slots": slots,
                        "finite": per_rest <= 0})
    return out


# ----------------------------------------------------------------------------------------------------------- ownership and UMD
def _owned_spell_names(snap_build) -> set:
    try:
        from . import leveling_plan
        return set(leveling_plan.owned_view(snap_build))
    except Exception:  # noqa: BLE001 - best-effort ownership read: any failure means no owned spell
        return set()


def _umd_p(vals: dict, spell_level: int) -> float:
    from . import leveling_criteria as lc
    dc = param("umd_dc_base") + param("umd_dc_per_spell_level") * float(spell_level)
    return lc.p_skill(lc.skill_total(vals, "Use Magic Device"), dc)


def _class_unlock(spell: str) -> tuple | None:
    """(class level that unlocks ``spell`` for the cheapest class, that class) or None: the character level a scroll of it is affordable at (D)."""
    from . import cache, spells
    e = (cache.load().spells or {}).get(spell) or {}
    unlock = spells.rules()["unlock_spell_level"]
    best = None
    for c, lv in (e.get("level_by_class") or {}).items():
        u = unlock.get(c)
        sl = abs(int(lv))
        if u and 1 <= sl <= len(u) and (best is None or u[sl - 1] < best[0]):
            best = (int(u[sl - 1]), c, sl)
    return best


def _engine_kind(engine: str | None) -> str:
    try:
        from . import damage
        return damage.ENGINES[engine]["kind"]
    except Exception:  # noqa: BLE001 - best-effort engine kind: any failure falls back to melee
        return "melee"


# ----------------------------------------------------------------------------------------------------------- own heals (S3)
def _repair_dice(name: str, dice: list) -> list:
    """Dice of a Repair spell. Spells.xml gives Repair Moderate Damage its 2d6+4 as a lone bonus die, which the ledger would multiply by the caster
    level (110 HP at level 10); its description says 2d6+4 once plus 1 per caster level (max 10), the shape of the other Repair spells. [E] Spells.xml description, 2026-12-16."""
    if name == "Repair Moderate Damage" and len(dice) == 1 and dice[0].get("kind") == "bonus" and not dice[0].get("per_caster_levels"):
        return [dict(dice[0], kind="base"), dict(dice[0], kind="bonus", n=0, s=0, bonus=1, per_caster_levels=1)]
    return dice


def own_heals(final_build, snap_build, sheet: dict, level: int, *, n_casts: int = N_HEAL_CASTS, skull: int = 0) -> dict:
    """Self-heals the build OWNS at ``level``, for every build (not only the healer engine): the ledger of ``leveling_dims.heal_ledger`` (cure line, Heal,
    Vigor line through the cache dice, Lay on Hands, Healing Hands) plus the Repair line of a construct. The best single source is cast ``n_casts``
    times per pull and capped at ``HEAL_CAP_FRAC`` of HP AFTER the Reaper factor of ``skull``: ``min(raw x f, cap)`` HP received, as ``heal_pull`` (design 3.5).

    Returns ``hps`` (HP/s BEFORE healing amplification and the Reaper factor: the unit of the sheet key ``self_heal``, so it already holds
    ``min(raw x f, cap) / f``), ``pull_hp`` (before the Reaper factor, after the amplification, as in the ledger), ``sp_drain`` (SP/s the casts cost), ``source``, ``rows``, ``temp_hp`` (largest ledger temp-HP source)."""
    from . import leveling_dims as ld, reaper
    v = _vals(sheet)
    amp = (100.0 + _num(v.get("healing_amp"))) / 100.0
    by_school = v.get("healing_amp_by_school")
    # the Repair line is amplified by Repair Amplification (its own stat), not by the Positive healing amp; same lookup as ``sustain.hamp`` [E] Spells.xml
    repair_amp = (100.0 + _num(by_school["Repair"] if isinstance(by_school, dict) and "Repair" in by_school else v.get("healing_amp"))) / 100.0
    rows = []
    try:
        for r in ld.heal_ledger(final_build, sheet, int(level)):
            casts = r["casts_per_rest"] if r["casts_per_rest"] is not None else n_casts
            k = min(casts, n_casts)
            rows.append(dict(r, k=k, pull_hp=k * r["amount"]))
    except Exception as exc:  # noqa: BLE001 - a ledger crash must not hide the criteria
        rows = []
        err = f"{type(exc).__name__}: {exc}"
    else:
        err = None
    race = str(getattr(snap_build, "race", "") or "")
    if race in CONSTRUCT_RACES:
        own = _owned_spell_names(snap_build)
        from . import cache, leveling_plan
        D = cache.load()
        owned = leveling_plan.owned_view(snap_build)
        sp_all = v.get("spell_power") if isinstance(v.get("spell_power"), dict) else {}
        keep = ld._sp_keep(v)
        for n in REPAIR_SPELLS:
            if n not in own:
                continue
            e = D.spells.get(n) or {}
            dice = _repair_dice(n, e.get("dice") or [])
            # caster level of the class that owns the spell, as the ledger does for the cures; the character level only when no class is found
            cls = (owned.get(n) or {}).get("class")
            max_cl = ((e.get("max_cl_by_class") or {}).get(cls) if cls else None) or e.get("max_caster_level")
            cl0 = ld._caster_level(sheet, snap_build, cls) if cls and (v.get("caster_level") or {}).get(cls) is not None else float(level)
            cl, max_cl = ld.cure_cl_cap(v, cls, n, e.get("school"), cl0, max_cl)       # the sheet's spell_cl and spell_max_cl bonus, as the cure ledger [E, engine loop 136]
            cl = min(cl, max_cl) if max_cl else cl
            # Repair spell power (the dice's power key, "Repair" by default) scales the dice like Positive power scales the cures [E] Spells.xml dice power, 2026-12-16
            pkey = next((d.get("power") for d in dice if d.get("power")), None) or "Repair"
            pw = _num(sp_all[pkey] if pkey in sp_all else sp_all.get("Repair"))
            amount = ld._dice_amount(dice, cl, max_cl) * (1 + pw / 100.0) * repair_amp
            cost = _class_cost(n, snap_build)
            if cost:
                cost *= keep
            casts = n_casts
            rows.append({"name": n, "kind": "repair", "amount": amount, "sp_cost": cost, "casts_per_rest": None, "k": casts, "pull_hp": casts * amount,
                         "class": "construct"})
    hp = _num(v.get("hp"))
    best = max(rows, key=lambda r: r["pull_hp"], default=None)
    raw = best["pull_hp"] if best else 0.0
    cap = HEAL_CAP_FRAC * hp
    f = reaper.self_heal_combat(skull)
    pull = (min(raw * f, cap) / f if f > 0 else 0.0) if hp > 0 else raw          # the cap binds on the HP received (after the Reaper factor), then back to the sustain unit (before it)
    pull_s = param("pull_s")
    drain = (best["k"] * best["sp_cost"] / pull_s) if best and best.get("sp_cost") else 0.0
    if best and raw > 0:
        drain *= pull / raw              # a capped heal needs fewer casts
    try:
        temp = ld.temp_hp_at(final_build, sheet, int(level))["temp_hp"]
    except Exception:  # noqa: BLE001 - best-effort temp HP read: any failure degrades to 0
        temp = 0.0
    # a positive healing amp of -100% (Dhampir Dark Bargainer at level 21) cancels every positive heal: no own heal, no division by zero
    out = {"hps": (pull / amp / pull_s) if amp > 0 else 0.0, "pull_hp": pull, "raw_pull_hp": raw, "cap": cap, "capped": bool(hp > 0 and raw * f > cap),
           "sp_drain": drain, "source": best and best["name"], "temp_hp": float(temp), "ev": "D",
           "rows": [{k: r.get(k) for k in ("name", "kind", "amount", "sp_cost", "casts_per_rest", "pull_hp")}
                    for r in sorted(rows, key=lambda r: -r["pull_hp"])[:5]]}
    if err:
        out["error"] = err
    return out


def _class_cost(spell: str, snap_build) -> float | None:
    """SP cost of ``spell`` for the cheapest class of the build that owns it (``spells._sp_cost`` rule)."""
    from . import leveling_plan
    try:
        own = leveling_plan.owned_view(snap_build).get(spell)
        return leveling_plan._cost(spell, own) if own else None
    except Exception:  # noqa: BLE001 - best-effort class cost: any failure means an unknown cost
        return None


# ----------------------------------------------------------------------------------------------------------- the kit
def _kit_clickie_heal(level, ppr, pull_s, policy, params, rep: dict, worn: frozenset = frozenset()) -> float:
    """HP/s of the best healing clickies (Trinket slot); the chosen rows go to ``rep["clickie_heal"]``. ``worn`` = slots the gear already fills."""
    # healing clickies (Trinket slot)
    heal_rows = []
    for r in clickie_rows("heal", level):
        amt = _cure_amount(r["spell"], min(r["cl"], _max_cl(r["spell"])))
        if amt is None:
            continue
        per_pull = r["per_rest"] / ppr
        heal_rows.append(dict(r, amount=amt, per_pull=per_pull, hps=amt * per_pull / pull_s))
    heal_rows.sort(key=lambda r: -r["hps"])
    n_heal = int(param("clickie_slots_heal", params) * (2 if policy == "rich" else 1))
    chosen_heal, used = [], set(worn)                  # a slot the gear plan fills is not free for a clickie (engine loop 138)
    for r in heal_rows:                                # one clickie per worn slot: a second Trinket item is not worn at once
        if len(chosen_heal) >= n_heal:
            break
        if r["slots"] and set(r["slots"]) <= used:
            continue
        used.update(r["slots"] or ())
        chosen_heal.append(r)
    clickie_hps = sum(r["hps"] for r in chosen_heal)
    rep["clickie_heal"] = [{k: (round(x, 3) if isinstance(x, float) else x) for k, x in r.items() if k in ("spell", "item", "amount", "per_pull", "hps", "cl")}
                           for r in chosen_heal]
    return clickie_hps


def _kit_buffs(v, level, engine, own, policy, params, rest_s, m, rep: dict, worn: frozenset = frozenset()) -> list:
    """Scenario buffs the kit adds (clickies, scrolls and wands, power potion); the rows go to ``rep["buffs"]``."""
    # buffs: clickies, scrolls and wands, power potions
    buffs: list = []
    buff_rows: list = []
    per_cl = param("buff_duration_s_per_cl", params)
    min_up = param("buff_uptime_min", params)
    n_buff = int(param("clickie_slots_buff", params) + (1 if policy == "rich" else 0))
    taken = 0
    used: set = set(worn)                              # slots the gear plan already fills (engine loop 138)
    for r in clickie_rows("buff", level):
        if taken >= n_buff:
            break
        if r["spell"] in own or r["spell"] in buffs:
            continue
        if r["slots"] and set(r["slots"]) <= used:
            continue                                   # every slot of this clickie is already worn by a chosen one
        up = min(1.0, r["per_rest"] * per_cl * r["cl"] / rest_s)
        buff_rows.append({"spell": r["spell"], "via": "clickie", "item": r["item"], "uptime": round(up, 3)})
        if up >= min_up:
            buffs.append(r["spell"])
            used.update(r["slots"] or ())
            taken += 1
    uses = param("item_buff_uses_per_rest", params) * m
    item_slots = int(param("item_buff_slots", params))
    kept = 0
    for spell in baseline()["item_buffs"]["spells"]:
        if spell in own or spell in buffs:
            continue
        if kept >= item_slots:
            break
        u = _class_unlock(spell)
        if not u or int(level) < u[0]:
            continue                                   # no class gets the spell yet: no scroll of it is on sale (D)
        p_use = _umd_p(v, u[2])
        up = p_use * min(1.0, uses * per_cl * max(1, u[0]) / rest_s)
        buff_rows.append({"spell": spell, "via": "scroll/wand (UMD)", "uptime": round(up, 3), "p_use": round(p_use, 3)})
        if up >= min_up:
            buffs.append(spell)
            kept += 1
    pp = baseline()["power_potions"]
    kind = _engine_kind(engine)
    tier = None
    for t in pp["tiers"]:
        if int(level) >= t["min_level"]:
            tier = t
    if tier:
        name = pp["by_kind"][kind].format(n=tier["n"])
        buffs.append(name)
        buff_rows.append({"spell": name, "via": "potion", "uptime": 1.0})
    rep["buffs"] = buff_rows
    return buffs


def kit(sheet: dict, final_build, snap_build, level: int, engine: str | None, *, policy: str = "cheap", own: set | None = None,
        params: dict | None = None, pulls_per_rest: float | None = None, worn_slots=None, skull: int = 0) -> dict:
    """Consumables, clickies and own heals of ``snap_build`` at ``level`` (see the module docstring). ``sheet`` is the computed sheet WITHOUT the
    kit (UMD total, HP, SP pool, healing amplification are read from it). ``own`` = spell names the class lists give the build (default: computed). ``worn_slots`` = the item slots the gear of the level already fills (``set(gear.slots)``): a clickie only takes a slot outside it;
    None or empty (gear ``none``) keeps every slot free. ``skull`` (the scenario's Reaper skull) orders the own-heal 25 % cap after the Reaper factor.

    Returns ``{"policy", "heal_consumable_hps", "heal_parts", "buffs", "sp_regen_s", "own_heal", "temp_hp", "sp_drain", "report"}``.
    ``heal_consumable_hps`` is HP/s BEFORE amplification (potions + wands + scrolls + clickie cures); ``buffs`` the scenario buffs the kit adds."""
    v = _vals(sheet)
    m = mult(policy)
    pull_s = param("pull_s", params)
    ppr = float(pulls_per_rest if pulls_per_rest is not None else param("pulls_per_rest", params))
    rest_s = max(ppr * pull_s, 1e-9)
    own = own if own is not None else _owned_spell_names(snap_build)
    rep: dict = {"policy": policy, "level": int(level), "pull_s": pull_s, "pulls_per_rest": ppr, "evidence": "D"}
    parts: dict = {}
    worn = frozenset(worn_slots or ())

    # cure potion
    pot = potion_heal(level)
    parts["potion"] = pot["amount"] * param("potion_uses_per_pull", params) * m / pull_s
    rep["potion"] = {"spell": pot["spell"], "amount": round(pot["amount"], 2), "uses_per_pull": param("potion_uses_per_pull", params) * m}

    # wand or scroll of the cure line
    wand_hps = 0.0
    if pot["spell"]:
        owns = pot["spell"] in own
        p_use = 1.0 if owns else _umd_p(v, pot.get("spell_level", 1))
        wand_hps = pot["amount"] * param("wand_uses_per_pull", params) * m * p_use / pull_s
        rep["wand"] = {"spell": pot["spell"], "p_use": round(p_use, 3), "via": "class list" if owns else "UMD", "uses_per_pull": param("wand_uses_per_pull", params) * m}
    parts["wand"] = wand_hps

    parts["clickie"] = _kit_clickie_heal(level, ppr, pull_s, policy, params, rep, worn)

    buffs = _kit_buffs(v, level, engine, own, policy, params, rest_s, m, rep, worn)

    # Spell Point restoratives
    sp_max = _num(v.get("sp_max")) or _num(v.get("sp"))
    sp_regen = 0.0
    if sp_max > 0:
        restore = min(sp_max, max(param("sp_potion_min", params), param("sp_potion_frac_of_pool", params) * sp_max))     # a potion cannot restore more than the pool
        sp_regen = restore * param("sp_potion_uses_per_pull", params) * m / pull_s
        rep["sp_potion"] = {"restore": round(restore, 1), "uses_per_pull": param("sp_potion_uses_per_pull", params) * m, "sp_per_s": round(sp_regen, 3)}

    oh = own_heals(final_build, snap_build, sheet, level, skull=skull)
    rep["own_heal"] = {k: (round(x, 3) if isinstance(x, float) else x) for k, x in oh.items() if k != "rows"}
    rep["own_heal"]["rows"] = oh["rows"]
    consumable = sum(parts.values())
    rep["heal_consumable_hps"] = round(consumable, 4)
    rep["heal_parts"] = {k: round(x, 4) for k, x in parts.items()}
    return {"policy": policy, "heal_consumable_hps": consumable, "heal_parts": parts, "buffs": buffs, "sp_regen_s": sp_regen, "own_heal": oh,
            "temp_hp": oh["temp_hp"], "sp_drain": oh["sp_drain"], "report": rep}


def apply(sheet: dict, k: dict) -> dict:
    """Write the kit into a computed sheet: ``values['potion_heal_hps']`` (consumable heals, HP/s before amplification, read by ``sustain.potion_floor``),
    ``values['self_heal']`` (+ the own heals), ``values['temp_hp_static']`` (max with the ledger temp HP). Returns the amounts added."""
    v = sheet.setdefault("values", {})
    v["potion_heal_hps"] = float(k["heal_consumable_hps"])
    v["self_heal"] = _num(v.get("self_heal")) + float(k["own_heal"]["hps"])
    t = float(k["temp_hp"])
    if t > _num(v.get("temp_hp_static")):
        v["temp_hp_static"] = t
    return {"potion_heal_hps": round(v["potion_heal_hps"], 4), "own_self_heal_hps": round(float(k["own_heal"]["hps"]), 4), "temp_hp_static": v.get("temp_hp_static")}


def scenario_patch(sc: dict, k: dict) -> dict:
    """The scenario with the kit's buffs added and the stated SP regeneration set (the explicit baseline both K1/K2 and K6 read)."""
    out = dict(sc)
    out["buffs"] = list(sc.get("buffs") or []) + [b for b in k["buffs"] if b not in (sc.get("buffs") or [])]
    if k["policy"] == "rich":
        out["boat"] = True            # S6(d): the guild ship buffs are an explicit policy of the 'rich' kit (the 'cheap' default keeps P_leveling's boat False, D)
    if (k["sp_regen_s"] > 0 or k["report"].get("sp_potion")) and not float(sc.get("sp_regen") or 0.0) > 0:
        out["sp_regen"] = max(float(k["sp_regen_s"]), 1e-6)         # a positive value is the 'stated' regeneration (spells.resolve_regen); a caller's own wins
    if k["sp_drain"] > 0:
        dp = dict(out.get("damage_params") or {})
        sp = dict(dp.get("spells_params") or {})
        sp["sp_drain_per_s"] = float(sp.get("sp_drain_per_s") or 0.0) + float(k["sp_drain"])
        dp["spells_params"] = sp
        out["damage_params"] = dp
    return out


def strip_heals(sheet: dict) -> dict:
    """A copy of the sheet whose self-heal and consumable heals are zero (K3 takes them as a per-pull lump of effective HP instead, see leveling_criteria)."""
    v = dict(_vals(sheet))
    v["self_heal"] = 0.0
    v["potion_heal_hps"] = 0.0
    return dict(sheet, values=v) if "values" in sheet else v


# ----------------------------------------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    import argparse
    import sys
    ap = argparse.ArgumentParser(prog="python3 -m ddoengine.consumables", description="Consumables baseline of a build at chosen levels.")
    ap.add_argument("build_ref")
    ap.add_argument("--levels", default="1,12,24,36")
    ap.add_argument("--policy", default="cheap", choices=POLICIES)
    a = ap.parse_args(argv)
    from . import leveling_criteria as lc, leveling_snapshot as ls, buildmodel as bm
    try:
        build = bm.load(a.build_ref)
    except Exception as e:  # noqa: BLE001 - CLI boundary: any load failure is reported on stderr
        print(f"cannot load {a.build_ref!r}: {e}. Fix: pass a KB id or a .DDOBuild path.", file=sys.stderr)
        return 2
    eng = lc.engine_of_build(build)
    for L in [int(x) for x in a.levels.split(",") if x.strip()]:
        snap = ls.snapshot(build, L)
        sheet = snap.compute(lc.scenario_leveling(L, eng))
        k = kit(sheet, build, snap.build, L, eng, policy=a.policy, worn_slots=set(snap.gear.slots) if isinstance(getattr(snap.gear, "slots", None), dict) else None)
        print(json.dumps({"level": L, **k["report"]}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
