"""Weapon-side pieces of the physical terms: style rate, plain weapon of an engine, off-hand, shield bash, imbues (owned imbues, imbue
table), procs and actives DPS, off-hand chance. Depends on params and core.
"""
from __future__ import annotations

import copy
import math

from .params import PARAMS, ROOT
from .core import _by_element, _clamp, _dr_factor, _f, _weapon, base_apm, type_factor


# --------------------------------------------------------------------------- auto-attaque, sneak, imbue, procs, actives
def _style_rate(spec: dict, vals: dict, P: dict, A: list, L: dict) -> float:
    """APM de base : override, XML (melee, E) ou parametre D (distance)."""
    if P["apm_override"] is not None:
        A.append(f"Base APM forced to {P['apm_override']} (apm_override)")
        return float(P["apm_override"])
    if P.get("_apm_probe") is not None:      # interval driver "rate": a rate reading that is not a user override, so the thrower cap still binds
        return float(P["_apm_probe"])
    if spec["kind"] == "melee":
        L["apm"] = "E"
        return base_apm(spec["style"], vals.get("bab"))
    L["apm"] = "D"
    apm = float(P["repeater_apm"]) if spec["style"] == "repeater" else P["ranged_apm"][spec["style"]]
    wm = vals.get("weapon_main") or {}
    by_type = P["ranged_apm_by_type"] or {}
    for wtype in (str(wm.get("type") or ""), str(wm.get("group") or "")):      # real sheets carry either field
        if wtype in by_type:
            apm = float(by_type[wtype])
            A.append(f"Base APM {apm:g} for {wtype} (parameter ranged_apm_by_type, jg rangedCalc.ts) [D]")
            break
    if spec["style"] == "thrower":
        return apm * P["thrower_81_4_factor"]
    if spec["style"] == "bow":
        return apm * P["bow_81_4_factor"]
    return apm


_PLAIN_CACHE: dict = {}


def _cheapest_plain_weapon(items: dict, wtype: str, free: tuple):
    """Lowest ``(min_level, buff count, name)`` real item of weapon type ``wtype`` carrying at most one WeaponEnchantment buff, as
    ``(key, name, weapon)``; None when there is none."""
    best = None
    for name, it in items.items():
        w = it.get("weapon")
        if not w or w.get("type") != wtype or it.get("synthetic") or it.get("extra"):
            # synthetic = a leveling kit item added to the shared cache (leveling_gear); extra = an itemsources item that gear._merge_extra_items
            # merges into the shared cache on the first gear.resolve (Duergarcraft crafts, ML 11, [W] 1.5). Either would make the plain weapon
            # depend on what ran earlier in the process (thrower: Alchemical [3W] ML 12 or Duergarcraft [1.5W] ML 11) [D]
            continue
        bf = it.get("buffs") or []
        bf = [b for b in bf if b.get("name") not in free] if isinstance(bf, list) else bf
        if not isinstance(bf, list) or len(bf) > 1 or any(b.get("name") != "WeaponEnchantment" for b in bf):
            continue
        key = (int(it.get("min_level") or 0), len(bf), name)
        if best is None or key < best[0]:
            best = (key, name, w)
    return best


def _plain_weapon_entry(wtype: str, w: dict) -> dict:
    """``weapon_main``-shaped dict (+0) of the plain weapon ``w`` of type ``wtype``."""
    dice = w.get("damage_dice") or {}
    crit_range = int(w.get("crit_range") or 1)
    return {"name": f"plain {wtype}", "group": w.get("group") or wtype, "type": wtype, "dice_n": dice.get("n", 1), "dice_s": dice.get("s", 6),
            "w": float(w.get("w") or 1.0), "damage_bonus": 0.0, "crit_faces": crit_range, "crit_mult": float(w.get("crit_mult") or 2),
            "crit_mult_1920": float(w.get("crit_mult") or 2) + 1.0, "dr_bypass": list(w.get("dr_bypass") or [])}


def _plain_weapon_local(engine: str, P: dict, level: float | int | None = None) -> dict | None:
    """``weapon_main``-shaped dict of the plain base weapon of the engine's family (design D6): the lowest ``min_level`` real item of the
    type in ``P['missing_weapon_types']`` that carries at most one WeaponEnchantment buff, its own damage bonus removed. Re-implements the
    semantic of ``leveling_gear.plain_weapon`` locally (no import cycle); None when the data cache is unavailable [D].

    ``level`` (the sheet's character level): with ``P['missing_weapon_plus']`` the weapon's ``damage_bonus`` is the enhancement of the best plain REAL
    weapon of the type wearable at that level (``leveling_gear.WEAPON_PLUS``, imported at call time) and ``enchantment`` carries it, so a sheet that
    reaches this path is no longer priced +0 at level 36 (audit 2026-11; a +15 on a ~50-point base hit is worth ~14 % of the weapon term). No level: +0 [E]."""
    wtype = (P["missing_weapon_types"] or {}).get(engine)
    if not wtype:
        return None
    free = tuple(P.get("missing_weapon_free_buffs", PARAMS["missing_weapon_free_buffs"][0]) or ())
    ckey = (wtype, free)
    if ckey not in _PLAIN_CACHE:
        try:
            from .. import cache
            items = cache.load().items
        except Exception:  # noqa: BLE001 - best-effort cache read: no item data means no plain weapon, the caller falls back to the reference weapon
            return None
        best = _cheapest_plain_weapon(items, wtype, free)
        if best is None:
            return None
        _PLAIN_CACHE[ckey] = _plain_weapon_entry(wtype, best[2])
    out = copy.deepcopy(_PLAIN_CACHE[ckey])
    plus = _plain_plus(wtype, level, P)
    if plus:
        out["damage_bonus"] = float(plus)
        out["enchantment"] = float(plus)
    return out


def _plain_plus(wtype: str, level, P: dict) -> int:
    """Enhancement of the best plain real weapon of ``wtype`` wearable at ``level`` (0 without a level, with ``missing_weapon_plus`` off, or when the
    leveling module cannot be read) [E: leveling_gear.WEAPON_PLUS, a scan of the item cache]."""
    if not P.get("missing_weapon_plus", PARAMS["missing_weapon_plus"][0]) or not level:
        return 0
    try:
        from .. import leveling_gear
        return int(leveling_gear.WEAPON_PLUS(int(level), None, wtype))
    except Exception:  # noqa: BLE001 - the leveling module scans the item cache: any failure means +0
        return 0


def _missing_weapon(engine: str, mode: str, ref_w: dict | None, P: dict, A: list, level=None) -> dict | None:
    """Weapon used when the sheet has no ``weapon_main`` (design D6, scenario ``missing_weapon``): 'ref' = the engine's reference weapon (default,
    back-compat), 'plain' = the plain base weapon of the family (leveling and gear code), 'zero' = no weapon damage."""
    if mode == "zero":
        A.append("Sheet without weapon_main: no weapon damage (missing_weapon='zero') [D]")
        return {"name": "no weapon", "dice_n": 0, "dice_s": 0, "w": 0.0, "damage_bonus": 0.0, "crit_faces": 0, "crit_mult": 2.0}
    if mode == "plain":
        pw = _plain_weapon_local(engine, P, level)
        if pw is not None:
            plus = f" +{pw['enchantment']:g}" if pw.get("enchantment") else ""
            A.append(f"Sheet without weapon_main: the plain base weapon {pw['name']}{plus} is used (missing_weapon='plain'"
                     f"{', enhancement of the best plain real weapon at level ' + str(int(level)) + ' [E]' if plus else ''}) [D]")
            return pw
        A.append("missing_weapon='plain' but the item cache is unavailable: the reference weapon is used [D]")
    return ref_w


def _offhand(spec, vals, main, P, A) -> tuple:
    """(p_OH, f_OH, arme de main secondaire normalisee) ; (0, 0, None) pour les styles sans main secondaire."""
    if spec["style"] not in ("twf", "handwraps"):
        return 0.0, 0.0, None
    if P["offhand_chance"] is not None:
        p_oh = float(P["offhand_chance"])
    elif vals.get("offhand_chance") is not None:
        p_oh = _f(vals["offhand_chance"])
    else:
        p_oh = 1.0
        A.append("Off-hand strike chance assumed 100 % (sheet without offhand_chance, and no build stats read) [D]")
    if not 0.0 <= p_oh <= 1.0:
        A.append(f"Off-hand strike chance {p_oh:g} clamped to [0, 1]: more than 100 % has no benefit (wiki Two_weapon_fighting) [D]")
        p_oh = max(0.0, min(1.0, p_oh))
    off_raw = vals.get("weapon_off")
    if not off_raw:
        A.append("Off hand: weapon assumed identical to the main hand (sheet without weapon_off) [D]")
    off = _weapon(off_raw, None, P=P) if off_raw else dict(main)
    if off_raw and off.get("ab") is None and main.get("ab") is not None:
        off["ab"] = main["ab"]
        A.append("Off hand: weapon_off has no attack_bonus, the main hand attack bonus is used so both hands roll against the AC [D]")
    if spec["style"] == "handwraps":
        f_oh = 1.0
    else:
        f_oh = 0.65 if (P["perfect_twf"] or vals.get("perfect_twf")) else 0.5
    return p_oh, f_oh, off


def _ds_offhand(style: str, f_oh: float, ds: float, mode: str, *, cap: float | None = None) -> float:
    """Doublestrike de la main secondaire (fraction) : f x DS effectif, ou plafonne a 50 % / 65 % en mode 'cap' (TWF).

    ``cap`` (round 7, D12, wiki Doublestrike L10: 50 %, 65 % Perfect TWF, sheet ``ds_offhand_cap``) forces the cap and gives its value in
    fraction; handwraps are exempt (no cap, full main-hand rate)."""
    if style == "twf" and (mode == "cap" or cap is not None):
        return min(f_oh * ds, cap if cap is not None else (0.65 if f_oh >= 0.65 else 0.5))
    return f_oh * ds


def _off_damage_bonus(spec, vals, main, off, P, A) -> None:
    """TWF non handwraps : retire (1 - k) x modificateur de caracteristique du bonus de degats de la main secondaire [M]."""
    if spec["style"] != "twf" or vals.get("weapon_off", None) and vals["weapon_off"].get("damage_bonus") is not None:
        return
    if "str" not in vals and "dex" not in vals:
        A.append("Off hand: half ability-score bonus not applied (sheet without str/dex) [D]")
        return
    stat = max((_f(vals.get(k, 10)) - 10) // 2 for k in ("str", "dex"))
    off["bonus"] = main["bonus"] - (1 - P["offhand_stat_factor"]) * stat
    A.append(f"Off hand: damage bonus {off['bonus']:.0f} (half ability-score bonus, wiki Two_weapon_fighting) [M]")


def bash_rate_per_min(apm: float, p: float, cooldown_s: float) -> float:
    """Shield bashes per minute: ``apm`` swings per minute each trying a bash with chance ``p``, and a ``cooldown_s`` lockout after a bash.

    Discrete renewal model: swings come every tau = 60 / apm s; the swings that fall inside the cooldown after a bash cannot bash, L = ceil(cooldown / tau) - 1 of them
    (the swing exactly ``cooldown`` s later is eligible); the next eligible swings try with chance p each. A cycle is L locked swings plus 1 / p tries, so the bashes per
    swing are p / (1 + L p). Source [M]: the Vanguard player's own measurement, forum 16448 post 206074 ('the shield has a 1 second cooldown'): 1.82 swings per second
    (20 % speed) gives L = 1 and the bash DPS table 1134 / 1941 / 2551 / 3026 / 3403 at 20 / 40 / 60 / 80 / 100 % is exactly p / (1 + p) up to one constant (tested), and at
    35 % speed (2.05 swings per second, L = 2) the shield does LESS than at 30 % (1.96, L = 1), as he states. Cooldown 0 keeps the old linear rule min(1 per s, apm p)."""
    p = _clamp(p, 0.0, 1.0)
    if cooldown_s and cooldown_s > 0 and apm > 0:
        a = apm / 60.0
        lock = max(0, math.ceil(cooldown_s * a - 1e-9) - 1)
        return apm * p / (1.0 + lock * p)
    return min(60.0, max(0.0, apm) * p)


def _shield_dice(vals: dict) -> tuple:
    """Des du bouclier (n, s) selon shield_type : buckler 1d4, small/large 1d6, tower 1d8 (formules-degats §3.4) ; defaut 1d6 [D]."""
    return {"buckler": (1, 4), "small": (1, 6), "large": (1, 6), "tower": (1, 8)}.get(str(vals.get("shield_type") or "").lower(), (1, 6))


IMBUES_PATH = ROOT / "data" / "actives" / "imbues.json"
_IMBUE_TABLE: list | None = None
_IMBUE_STANCES: frozenset = frozenset()
_UNPRICED_IMBUES: list = []


def imbue_table() -> list:
    """Rows of data/actives/imbues.json (the wiki Imbue table: die, element(s), scaling, restrictions); [] if the file is absent."""
    global _IMBUE_TABLE, _IMBUE_STANCES, _UNPRICED_IMBUES
    if _IMBUE_TABLE is None:
        try:
            import json
            doc = json.loads(IMBUES_PATH.read_text(encoding="utf-8"))
            _IMBUE_TABLE = doc.get("rows", [])
            _IMBUE_STANCES = frozenset(s["name"] for r in _IMBUE_TABLE for s in r.get("stances") or ()) | frozenset(s["name"] for s in doc.get("unpriced_stances") or ())
            _UNPRICED_IMBUES = list(doc.get("unpriced_stances") or ())
        except (OSError, ValueError):
            _IMBUE_TABLE = []
    return _IMBUE_TABLE


def _norm_item(name) -> str:
    return str(name or "").split(": ", 1)[-1].replace("’", "'").strip().casefold()


def owned_imbues(build) -> list:
    """Imbue rows (imbues.json) the build owns, as ``[{'row', 'ranks', 'stances', 'elements'}]``, matched on the enhancement item name.
    ``stances``: the stances of the row the build can switch on (those of the trees it took, the selected ones when its selections name them);
    ``elements``: the elements they stand for (War Soul: Fires of Fury is Fire; Wrathful Weapons lets it turn to Light) [E tree XML]."""
    entries = []
    for lst in (getattr(build, "enhancements", None) or [], getattr(build, "destinies", None) or [], getattr(build, "reaper", None) or []):
        entries += [e for e in lst if not e.get("unresolved")]
    by_name: dict = {}
    for e in entries:
        by_name.setdefault(_norm_item(e.get("item")), []).append(e)
    out = []
    for row in imbue_table():
        held = [e for nm in [row["item"]] + list(row.get("alt_items") or []) for e in by_name.get(_norm_item(nm)) or ()]
        if held:
            picked = {e.get("selection") for e in held} - {None, ""}
            names = {e.get("item") for e in held}
            stances = [s for s in row.get("stances") or () if s.get("item") in names or not s.get("item")] or list(row.get("stances") or ())
            stances = [s for s in stances if s.get("selection", s["name"]) in picked] or stances
            elements = list(dict.fromkeys(s.get("element") for s in stances))
            if None in elements or not elements or _norm_item(row.get("all_elements_with") or "-") in by_name:
                elements = list(row.get("elements") or [])
            out.append({"row": row, "ranks": int(held[0].get("ranks") or 1), "stances": stances, "elements": elements})
    return out


def imbue_stance_names() -> frozenset:
    """Every stance of the exclusive Imbue group: those of the priced rows, and those the model has no figure for."""
    imbue_table()
    return _IMBUE_STANCES


def owned_unpriced_imbues(build) -> frozenset:
    """The imbue stances without a figure that the build can switch on: their enhancement (or its selection), else their feat or its class."""
    imbue_table()
    names = {str(x or "").split(": ")[-1].casefold() for lst in (getattr(build, "enhancements", None) or [], getattr(build, "destinies", None) or [])
             for e in lst if not e.get("unresolved") for x in (e.get("item"), e.get("selection"))}
    feats = {str(f.get("name") if isinstance(f, dict) else f) for f in getattr(build, "feats", None) or []}
    levels = getattr(build, "class_levels", None) or {}
    return frozenset(s["name"] for s in _UNPRICED_IMBUES
                     if (str(s["item"]).split(": ")[-1].casefold() in names if s.get("item") else s.get("feat") in feats or bool(levels.get(s.get("class")))))


def with_imbue_stance(cands: list, names) -> list:
    """The imbue candidates the stances ``names`` stand for, each with the element of its stance; empty when they stand for none of them."""
    return [dict(c, stance=s["name"], elements=[s["element"]] if s.get("element") else list(c.get("elements") or []))
            for c in cands for s in c.get("stances") or () if s["name"] in names]


def imbue_stance(im: dict, vals: dict) -> str | None:
    """The stance a player switches on to get the priced imbue ``im``: the one of its (best) element."""
    if im.get("stance"):
        return im["stance"]
    rows = [s for s in im.get("stances") or () if not s.get("element") or s["element"] in (im.get("elements") or [s["element"]])]
    if im.get("scaling") == "sp":
        rows.sort(key=lambda s: -_by_element(vals.get("spell_power"), s["element"]) if s.get("element") else 0.0)
    return rows[0]["name"] if rows else None


def _imbue_spec(owned: dict, spec: dict, sneak_frac: float) -> dict | None:
    """Imbue dict for ``_imbue_hit`` from an owned imbue row, or None when it cannot be active on this engine."""
    row = owned["row"]
    applies = row.get("applies", "both")
    if applies == "melee" and spec["kind"] != "melee":
        return None
    if applies in ("bow", "crossbow") and spec["style"] != applies:
        return None
    cond = row.get("condition")
    if cond == "low_hp":
        return None
    n, sd = (row.get("die_by_rank") or {}).get(str(owned["ranks"]), row["die"])
    oc = row.get("on_crit_die")
    ou = row.get("on_crit_unsourced") or {}
    scaling = row["scaling"]
    if scaling == "mp" and spec["kind"] != "melee":
        return None
    return {"name": row["id"], "n": n, "s": sd, "b": 0.0, "scaling": scaling, "pct": row["pct"], "element": None,
            "elements": list(owned.get("elements") or row.get("elements") or []), "weight": sneak_frac if cond == "sneak" else 1.0, "stances": owned.get("stances") or [],
            "on_crit_n": (oc[0] if oc else 0), "on_crit_s": (oc[1] if oc else 6),
            # Arcane Archer on-critical burst (Force / Elemental Arrows): the XML gives 1d10 to 3d10 'based on weapon critical multiplier' and no scaling rule,
            # so the point keeps 0 and the other reading (the top of the range, multiplied like the imbue dice) is the interval's upper end [D, imbues.json on_crit_unsourced, 2026-12-06]
            "on_crit_hi_n": ((ou.get("up_to") or ou.get("dice") or [0])[0] if ou and not oc else 0), "on_crit_hi_s": ((ou.get("up_to") or ou.get("dice") or [0, 6])[1] if ou else 6)}


_OH_CACHE: dict = {}


def build_offhand_chance(build, scenario: dict | None = None, data=None, errors: list | None = None):
    """Off-hand strike chance of a build (fraction, capped at 1) from its OffHandAttackBonus effects; None if it cannot be read.

    Feats.xml: standard 20 + Two Weapon Fighting / Improved / Greater 20 each, then enhancements and destinies (Deft Strikes, Wild
    Weapons...). Wiki Two_weapon_fighting: more than 100 % has no benefit. Memoised per (build object, stances).
    The stats engine runs on ``scenario`` (P0 when None), so stance-gated TWF effects count only if that scenario carries the stance.
    When the stats engine fails, None is returned and ``errors`` (if given) receives "<ExceptionType>: <message>"."""
    key = (id(build), tuple(sorted((scenario or {}).get("stances") or ())), (scenario or {}).get("name"))
    hit = _OH_CACHE.get(key)
    if hit is not None and hit[0] is build:
        return hit[1]
    value = None
    try:
        from .. import cache as cache_mod, scenario as scenario_mod, stats as stats_mod
        eng = stats_mod._Engine(build, data or cache_mod.load(), scenario or scenario_mod.get("P0"), None)
        eng.run()
        value = _clamp(eng.total({"OffHandAttackBonus"}).total / 100.0, 0.0, 1.0)
    except Exception as exc:  # noqa: BLE001 - a build the stats engine cannot read keeps the 100 % assumption, but the failure is reported
        value = None
        if errors is not None:
            errors.append(f"{type(exc).__name__}: {exc}")
        return value                      # a failure is not memoised
    if len(_OH_CACHE) > 256:
        _OH_CACHE.clear()
    _OH_CACHE[key] = (build, value)
    return value


def imbue_vs_target(im: dict, vals: dict, tgt: dict | None) -> dict | None:
    """The imbue as it lands on a target with typed defences: an immune element is dropped (every element immune -> None), the best remaining element is
    kept under its resistance (the resistance goes into ``weight``, which ``_imbue_hit`` multiplies). A target with no immunity / resistance, or an
    imbue with no element, comes back unchanged (same object) [M, scenario target keys, 2026-12-06]."""
    if not tgt or not (tgt.get("immunities") or tgt.get("resistances")):
        return im
    els = [e for e in (im.get("elements") or ([im["element"]] if im.get("element") else [])) if e]
    if not els:
        return im
    best, best_score = None, -1.0
    for e in els:
        k = type_factor(tgt, e)
        if k <= 0:
            continue
        stat = _imbue_stat(dict(im, elements=[e]), vals, 0.0) if im.get("scaling", "power") == "sp" else 0.0
        score = k * (1 + _f(im.get("pct"), 100.0) * stat / 10000.0)
        if score > best_score:
            best, best_score = (e, k), score
    if best is None:
        return None
    return dict(im, elements=[best[0]], weight=_f(im.get("weight"), 1.0) * best[1])


def _imbues(vals: dict, rot: dict, P: dict, power: float | None = None, *, tgt: dict | None = None) -> list:
    """Imbue actif : rotation / feuille (weapon_main.imbues), sinon le meilleur imbue possede par le build (un seul actif a la fois,
    wiki Imbue), sinon l'imbue par defaut si la feuille a des imbue_dice. ``tgt`` (optional): immunities / resistances of the target are applied
    to every candidate before the best one is picked (an immune imbue is replaced by the next best, as a player would)."""
    wm = vals.get("weapon_main") or {}
    lst = list(rot.get("imbues") or wm.get("imbues") or [])
    cands = vals.get("_imbue_candidates")
    if tgt and (tgt.get("immunities") or tgt.get("resistances")):
        lst = [x for x in (imbue_vs_target(i, vals, tgt) for i in lst) if x]
        if cands:
            cands = [x for x in (imbue_vs_target(i, vals, tgt) for i in cands) if x]
    if not lst and (vals.get("_imbue_control") or {}).get("choice") == "control":
        return []          # the build runs a control imbue (Paralyzing / Terror / Banishing): the Imbue stance group is exclusive, no damage imbue [D, see imbue_choice]
    if not lst and cands is not None and P["use_build_imbues"]:
        pw = max(_f(vals.get("melee_power")), _f(vals.get("ranged_power"))) if power is None else power
        if cands:
            return [max(cands, key=lambda im: _imbue_hit(im, vals, pw) + _imbue_crit_hit(im, vals, pw))]
        if P["imbue_unowned"] == "none":
            return []
    if not lst and _f(vals.get("imbue_dice")) > 0:
        if cands is None and P["imbue_sheet_only"] == "none":
            return []
        lst = [dict(P["imbue_default"], name="imbue_default")]
    return lst


def _imbue_stat(im: dict, vals: dict, power: float) -> float:
    """Stat the imbue scales with: Power of the attack, MP / RP only, or the Spell Power of its (best allowed) element."""
    scaling = im.get("scaling", "power")
    if scaling == "none":
        return 0.0
    if scaling == "power":
        return power
    if scaling == "mp":
        return _f(vals.get("melee_power"))
    if scaling == "rp":
        return _f(vals.get("ranged_power"))
    els = im.get("elements") or [im.get("element")]
    return max(_by_element(vals.get("spell_power"), e) for e in els)


def _imbue_hit(im: dict, vals: dict, power: float) -> float:
    """Degat moyen d'un imbue par coup : (n(s+1)/2 + b)(1 + imbue_dice)(1 + pct x stat/10000) x poids [CODE MIT imbues.ts, wiki Imbue, M/D]."""
    base = _f(im.get("n"), 1.0) * (_f(im.get("s"), 6.0) + 1) / 2 + _f(im.get("b"))
    return base * (1 + _f(vals.get("imbue_dice"))) * (1 + _f(im.get("pct"), 100.0) * _imbue_stat(im, vals, power) / 10000.0) \
        * _f(im.get("weight"), 1.0)


def _imbue_crit_hit(im: dict, vals: dict, power: float) -> float:
    """Extra damage of the imbue on a critical hit (Elemental Soul: one more die per imbue die), 0 otherwise."""
    n, sd = _f(im.get("on_crit_n")), _f(im.get("on_crit_s"), 6.0)
    if n <= 0 and vals.get("_imbue_oncrit_hi") and _f(im.get("on_crit_hi_n")) > 0:      # the unsourced upper reading (``_imbue_oncrit_hi`` is set only by the interval pass)
        n, sd = _f(im.get("on_crit_hi_n")), _f(im.get("on_crit_hi_s"), 10.0)
    if n <= 0:
        return 0.0
    return n * (sd + 1) / 2 * (1 + _f(vals.get("imbue_dice"))) \
        * (1 + _f(im.get("pct"), 100.0) * _imbue_stat(im, vals, power) / 10000.0) * _f(im.get("weight"), 1.0)


def _proc_dps(vals: dict, rot: dict, attacks_s: float, tgt: dict, P: dict, power: float, A: list) -> float:
    """Procs sur coup : min(p x attaques/s, 1/ICD) x degats ; fournis par la feuille ('procs') ou la rotation."""
    procs = list(vals.get("procs") or []) + list(rot.get("procs") or [])
    dps = 0.0
    for pr in procs:
        rate = _f(pr.get("p")) * attacks_s
        if _f(pr.get("icd_s")) > 0:
            rate = min(rate, 1.0 / pr["icd_s"])
        if pr.get("per_s") is not None:
            rate = _f(pr["per_s"])
        stat = {"mp": _f(vals.get("melee_power")), "rp": _f(vals.get("ranged_power")), "power": power, "none": 0.0}.get(pr.get("scaling", "none"), 0.0)
        dmg = _f(pr.get("avg")) * (1 + stat / 100.0)
        resist = {"phys": tgt["prr_f"], "mag": tgt["mrr_f"], "none": 1.0}.get(pr.get("type", "mag"), tgt["mrr_f"])
        dps += rate * dmg * resist * tgt["glob"] * _dr_factor(tgt, P, "procs") * type_factor(tgt, pr.get("damage_type") or pr.get("element"))
    if procs:
        A.append(f"{len(procs)} proc(s) supplied by the sheet/rotation: rate = chance x attacks/s (without Doublestrike), capped at 1/ICD [D]")
    return dps


def _actives_dps(rot: dict, hit_mh: float, ds: float, tgt: dict, P: dict, A: list) -> float:
    """Actives fournies par la rotation : par_utilisation / max(recharge, duree) ; coups d'arme (hits x hit x scalaire x (1+DS))."""
    acts = rot.get("actives") or []
    dps = 0.0
    for a in acts:
        per_use = _f(a.get("flat_per_use")) * tgt["glob"]
        per_use += _f(a.get("hits")) * hit_mh * _f(a.get("scalar"), 1.0) * (1 + ds) * tgt["glob"] * tgt["prr_f"] * _dr_factor(tgt, P, "weapon")
        dps += per_use / max(_f(a.get("cooldown_s")), _f(a.get("duration_s")), 0.1)
    if acts:
        A.append(f"{len(acts)} active(s) supplied by the rotation: damage per use / max(cooldown, duration) [D, supplied by the caller]")
    return dps


def _dual_shooter_shots(vals: dict, spec: dict, main: dict, P: dict, A: list) -> float:
    """Shots per attack of the Inquisitive Dual Shooter style (1.0 when it does not apply).

    Applies to the ``crossbow`` style when ``vals['dual_shooter']`` is true and the weapon is a Light or Heavy non-repeating crossbow (the Great
    Crossbow and the repeaters are excluded, src#wiki-Inquisitive: 'Light or Heavy (non-Repeating) Crossbow') [M]; the shot count is
    ``PARAMS['dual_shooter_shots']`` (2.0, swept 1.8 to 2.0 [D])."""
    if not vals.get("dual_shooter") or spec["style"] != "crossbow":
        return 1.0
    wname = f"{main.get('name', '')} {main.get('group', '')}".lower()
    if "great" in wname or "repeat" in wname:
        A.append("Dual Shooter declared but the weapon is a Great or repeating crossbow: no second shot [M, wiki Inquisitive]")
        return 1.0
    n = float(P["dual_shooter_shots"])
    A.append(f"Inquisitive Dual Shooter: {n:g} shots per attack (each shot uses the single crossbow's stats, 100 % Doubleshot) [M wiki Inquisitive; 1.8-2.0 D]")
    return n
