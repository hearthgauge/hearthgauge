"""Eldritch Blast and on-cast procs: dice, shot, shapes, essences, Soul Eater, mantles, spellcast procs. Depends on params, tables, spellbook, formula.
"""
from __future__ import annotations

import math
import re
from .. import itemdamage
from .params import _defaults
from .tables import rules, tables
from .spellbook import _owned_names, _owned_names_ro, _owns, scope_memo
from .formula import immune_f, _matches, _mech_rows, _scale_all, _spell_elements, _tab, _target, _uptime, crit_expect, spell_hit


# --------------------------------------------------------------------------- Eldritch Blast
def eb_dice(build, class_levels: dict | None = None, essence=True, gear: dict | None = None) -> dict:
    """Blast d8 and pact d6: class progression (wiki Eldritch_Blast), Epic/Legendary ClassLevel tables of the feats
    'Warlock: Eldritch Blast Focused' (d8, automatic) and 'Epic Pact Dice' (d6, if owned), plus owned enhancements with the effect
    types EldritchBlastD8/D6 (cache) [E for effects, M for the class progression].

    ``essence``: essences are mutually exclusive (wiki Eldritch_Blast, Essences): True / "Vampiric" counts Vampiric Blast dice, a falsy value or
    "Utterdark" counts none of the dice-giving essences, "Penetrating" counts Penetrating Blast.

    ``gear`` (round 7): the sheet's ``eb_dice_gear`` ({"d8", "d6", "sources"}, ``stats._eb_dice_gear``): dice of the equipment (Sun / Moon dice gems, the Keeper of the
    Curse 5-piece filigree set, Power in Pact items, Curse of the Pact) added on top of the class / feat / tree dice. A build file lists its gear, so these dice are
    part of its Eldritch Blast [E: the wiki Eldritch_Blast 'Sources of bonus Pact Dice' table, SunAndMoon.Augments.xml]; a declared-dice override already holds them."""
    ess = "Vampiric" if essence is True else (essence or None)
    from .. import cache
    data = cache.load()
    cl = dict(class_levels or getattr(build, "class_levels", {}) or {})
    wl, aos = cl.get("Warlock", 0), cl.get("Acolyte of the Skin", 0)
    if not (wl or aos):
        return {"d8": 0, "d6": 0, "sources": []}
    # engine loop 135: Acolyte of the Skin gets the automatic Eldritch Blast Focused d8 (+1, with its Epic / Legendary tables) on top of the Pact Attunement
    # feats (+2 d8 and +2 d6 each, 1 + n of them); a mixed build adds the attunements to the Warlock progression [E Feats.xml]
    att = 2 * (1 + sum(aos >= x for x in (6, 12, 18))) if aos else 0
    d8, d6 = (1 + wl // 4, wl // 2) if wl else (1, 0)
    d8, d6 = d8 + att, d6 + att
    lvl = int(getattr(build, "level", 36) or 36)
    epic_l, leg_l = max(0, min(lvl, 30) - 20), max(0, lvl - 30)
    names = {f["name"] for f in getattr(build, "feats", []) or []}
    src = [f"class: {d8}d8 + {d6}d6 [M wiki]"]
    d8, d6 = _eb_feat_dice(data, names, epic_l, leg_l, d8, d6, src)
    # engine loop 92 (no output change): the tree dice are a function of the build and the essence only (the integer sums do not depend on the order), asked again for every
    # essence candidate, shape and window of one rotation call: scanned once per call (the delta and its source lines, replayed)
    t8, t6, tsrc = scope_memo(("ebtree", ess), build, lambda: _eb_tree_delta(data, build, ess))
    d8, d6 = d8 + t8, d6 + t6
    src.extend(tsrc)
    if gear and (gear.get("d8") or gear.get("d6")):
        d8 += int(gear.get("d8") or 0)
        d6 += int(gear.get("d6") or 0)
        src.extend(f"gear: {x} [E]" for x in (gear.get("sources") or [f"+{gear.get('d8', 0)}d8 +{gear.get('d6', 0)}d6"]))
    return {"d8": max(d8, 0), "d6": max(d6, 0), "sources": src}


def _eb_class_table(data, fname: str, stack: str, i: int) -> int:
    """Dice a feat's ClassLevel table gives at index ``i`` of its ``stack`` ("Epic" or "Legendary"); 0 when ``i`` is 0 or the feat has no such table."""
    for ef in data.feats[fname]["effects"]:
        if ef["atype"] == "ClassLevel" and ef.get("stack_source") == stack and i:
            return int(ef["amount"][min(i, len(ef["amount"]) - 1)])
    return 0


def _eb_feat_dice(data, names: set, epic_l: int, leg_l: int, d8: int, d6: int, src: list) -> tuple:
    """Warlock Epic / Legendary dice of the feats 'Eldritch Blast Focused' (d8) and 'Epic Pact Dice' (d6, if owned). Appends to ``src``; returns (d8, d6)."""
    for stack in ("Epic", "Legendary"):
        v = _eb_class_table(data, "Warlock: Eldritch Blast Focused", stack, epic_l if stack == "Epic" else leg_l)
        d8 += v
        if v:
            src.append(f"{stack} blast dice table +{v} [E Feats.xml]")
    if "Epic Pact Dice" in names:
        flat = int(rules()["eb"]["epic_pact_dice_blast_d8"]["v"])       # [E] ddo.com U81.4 notes: the destiny feat also grants a flat +2 Blast Dice
        d8 += flat
        src.append(f"Epic Pact Dice flat +{flat} blast dice [E U81.4 notes, data/spells/rules.json eb.epic_pact_dice_blast_d8]")
        for stack in ("Epic", "Legendary"):
            v = _eb_class_table(data, "Epic Pact Dice", stack, epic_l if stack == "Epic" else leg_l)
            d6 += v
            if v:
                src.append(f"Epic Pact Dice ({stack}) +{v} [E Feats.xml]")
    return d8, d6


def _eb_tree_dice(data, build, ess, d8: int, d6: int, src: list) -> tuple:
    """Dice of the owned enhancements and destinies with the effect types EldritchBlastD8/D6. Appends to ``src``; returns (d8, d6)."""
    for e in list(getattr(build, "enhancements", []) or []) + list(getattr(build, "destinies", []) or []):
        key = e.get("item") or ""
        for it in data.trees.get(e.get("tree"), {}).get("items") or []:
            if it["name"] != key:
                continue
            for ef in it.get("effects", []):
                if "EldritchBlastD8" in ef["types"] or "EldritchBlastD6" in ef["types"]:
                    if ("Vampiric" in key and ess != "Vampiric") or ("Penetrating" in key and ess != "Penetrating") or "Blast Shape" in key:
                        continue                     # essences are exclusive; shapes change d6 only while that shape is active: handled by the caller
                    amt = int(ef["amount"][0]) if ef["amount"] else 0
                    mult = int(e.get("ranks") or 1)
                    if "EldritchBlastD8" in ef["types"]:
                        d8 += amt * mult
                    if "EldritchBlastD6" in ef["types"]:
                        d6 += amt * mult
                    src.append(f"{key} {amt:+d} [E tree]")
    return d8, d6


def _eb_tree_delta(data, build, ess) -> tuple:
    """(d8, d6, source lines) the owned trees add to the Eldritch Blast dice (:func:`_eb_tree_dice` from zero)."""
    src: list = []
    d8, d6 = _eb_tree_dice(data, build, ess, 0, 0, src)
    return d8, d6, tuple(src)


def _override_dice(ov) -> dict | None:
    """Normalise a declared-dice override: (d8, d6), [d8, d6] or {'d8','d6'[,'essence','imbue']} -> dict with sources."""
    if ov is None:
        return None
    if isinstance(ov, dict):
        d8, d6 = int(ov.get("d8", 0)), int(ov.get("d6", 0))
        extra = {k: ov[k] for k in ("essence", "imbue") if k in ov}
    else:
        d8, d6 = int(ov[0]), int(ov[1])
        extra = {}
    return dict({"d8": d8, "d6": d6, "sources": [f"declared override {d8}d8 + {d6}d6 [E: declared by the player]"], "override": True}, **extra)


def eb_shot(build, sheet: dict, *, params: dict | None = None, scenario: dict | None = None, pact: str | None = None,
            dice: dict | None = None, essence: str | None = None, form_pct: float | None = None, riders: bool = True) -> dict:
    """Expected damage of one Eldritch Blast shot (see ``_eb_shot``), with Wellspring of Power priced like for every other spell (round 7): when it is active for the call
    (``PARAMS['wellspring']`` / scenario boosts) the shot is the mix, by the window's uptime (``spells.wellspring_uptime``, passed as ``_ws_u`` by ``spell_rotation``), of the
    plain sheet and of the sheet with +150 Universal Spell Power and +20 % Spell Critical Damage [E: Epic.class.xml ~3495]. It used to skip the Eldritch Blast stream."""
    kw = dict(params=params, scenario=scenario, pact=pact, dice=dice, essence=essence, form_pct=form_pct, riders=riders)
    P = _defaults(params)
    u = float(P.get("_ws_u") or 0.0)
    if u <= 0.0 or P.get("_ws_inner"):
        return _eb_shot(build, sheet, **kw)
    vals = sheet.get("values", sheet)
    v2 = dict(vals)
    v2["spell_power"] = _scale_all(vals.get("spell_power"), P["wellspring_usp"])
    v2["spell_crit_damage"] = _scale_all(vals.get("spell_crit_damage"), P["wellspring_scd"])
    sheet_on = dict(sheet, values=v2) if "values" in sheet else v2
    off = _eb_shot(build, sheet, **dict(kw, params=dict(P, _ws_u=0.0)))
    on = _eb_shot(build, sheet_on, **dict(kw, params=dict(P, _ws_u=0.0)))
    out = dict(off)
    for k in ("damage", "blast", "pact"):
        out[k] = (1 - u) * off[k] + u * on[k]
    out["riders"] = [dict(a, damage=(1 - u) * a["damage"] + u * b["damage"]) for a, b in zip(off["riders"], on["riders"])]
    out["wellspring_uptime"] = u
    return out


def _eb_riders(build, vals: dict, P: dict, d: dict, tgt: dict, ce, save_f: float, riders: bool) -> list:
    """Rider rows of one Eldritch Blast shot: Greater Hunger, Spiritual Retribution, and the declared imbue dice as Light (hypothesis D). Empty when ``riders`` is False."""
    rid = []
    enh = _owned_names_ro(build)
    SE = rules()["soul_eater"]
    if riders and (_owns(enh, "Greater Hunger") or vals.get("eb_greater_hunger")):          # 2d6 Chaotic per blast on Consumed targets (wiki Eldritch_Blast)
        g = SE["greater_hunger_rider"]
        rid.append({"name": "Greater Hunger (2d6 Chaos, needs Consume)", "level": "M",
                    "damage": g["dice"] * (g["sides"] + 1) / 2.0 * (1 + _tab(vals.get("spell_power"), "Chaos") / 100.0) * ce("Chaos") * tgt["mrr_f"] * save_f * immune_f(tgt, "Chaos")})
    if riders and (_owns(enh, "Spiritual Retribution") or (vals.get("eb_spiritual_retribution") and P["eb_declared_riders"])):
        imb = d.get("imbue") if d.get("imbue") is not None else vals.get("imbue_dice")
        rid.append({"name": "Spiritual Retribution (1d6 Light per imbue die)", "level": "M",
                    "damage": float(imb or 0) * 3.5 * (1 + _tab(vals.get("spell_power"), "Light") / 100.0) * ce("Light") * tgt["mrr_f"] * save_f * immune_f(tgt, "Light")})
    if riders and P["eb_imbue_light"] and not any(r["name"].startswith("Spiritual") for r in rid):    # D: declared imbue dice as Light riders (interval upper edge)
        imb = d.get("imbue") if d.get("imbue") is not None else vals.get("imbue_dice")
        if imb:
            rid.append({"name": "imbue dice as 1d6 Light (hypothesis D, wiki says only Spiritual Retribution)", "level": "D",
                        "damage": float(imb) * 3.5 * (1 + _tab(vals.get("spell_power"), "Light") / 100.0) * ce("Light") * tgt["mrr_f"] * save_f * immune_f(tgt, "Light")})
    return rid


def _eb_shot(build, sheet: dict, *, params: dict | None = None, scenario: dict | None = None, pact: str | None = None,
             dice: dict | None = None, essence: str | None = None, form_pct: float | None = None, riders: bool = True) -> dict:
    """Expected damage of one Eldritch Blast shot:
    [d8 x 4.5 x (1 + form% x SP_blast/10000) x E_crit_blast + d6 x 3.5 x (1 + SP_pact/100) x E_crit_pact] x MRR x Reaper x debuff
    (no metamagic and no caster level: wiki Eldritch_Blast). Blast element Force, Evil under the Utterdark essence (Evil SP / crit, MRR applies) or Pierce under Penetrating Blast (Pierce SP / crit, PRR applies).
    Riders: Greater Hunger (needs Consume), Spiritual Retribution (needs the enhancement, or sheet['eb_spiritual_retribution'])."""
    P = _defaults(params)
    R = rules()["eb"]
    form = form_pct if form_pct is not None else (P["eb_form_pct"] if P["eb_form_pct"] is not None else R["focused_scaling_pct"]["v"])
    vals = sheet.get("values", sheet)
    tgt = _target(scenario)
    d = dice or _override_dice(P["eb_dice_override"]) or _override_dice(vals.get("eb_dice_override")) or eb_dice(build, essence=essence or False, gear=vals.get("eb_dice_gear"))
    names = {f["name"] for f in getattr(build, "feats", []) or []}
    if pact is None:
        pact = vals.get("eb_pact") or next((p for p in R["pact_element"] if f"Pact: {p}" in names or f"Pact: The {p}" in names), "Dark Powers")
    pel = R["pact_element"].get(pact, "Evil")
    if essence is None:
        essence = d.get("essence")
    bel = {"Utterdark": "Evil", "Penetrating": "Pierce"}.get(essence, "Force")      # Penetrating Blast: base damage Pierce instead of Force [E tree text, engine loop 94]
    bmit = (tgt["prr_f"] if bel == "Pierce" else tgt["mrr_f"] if bel == "Evil" else 1.0) * immune_f(tgt, bel)      # Pierce is physical (PRR, as formula.py prices a Pierce part); Evil takes MRR; Force none; an immunity: 0

    def ce(el):
        return crit_expect(_tab(vals.get("spell_crit"), el), _tab(vals.get("spell_crit_damage"), el), P["spell_crit_form"],
                           tgt["p_fort"] if P["crit_applies_to_fort"] else 1.0)
    bkey = "Physical" if bel == "Pierce" else bel      # the sheet has no Pierce key in its spell tables: physical blast damage reads the Physical one [M sheet keys, 2026-12-16]
    blast = d["d8"] * 4.5 * (1 + form / 100.0 * _tab(vals.get("spell_power"), bkey) / 100.0) * ce(bkey) * bmit
    save_f = 1.0 - 0.5 * P["save_chance"]       # the pact dice and the riders are saveable for half; save_chance 0 (default) leaves them unchanged [D]
    pact_d = d["d6"] * 3.5 * (1 + _tab(vals.get("spell_power"), pel) / 100.0) * ce(pel) * tgt["mrr_f"] * save_f * immune_f(tgt, pel)
    rid = _eb_riders(build, vals, P, d, tgt, ce, save_f, riders)
    per = (blast + pact_d + sum(r["damage"] for r in rid)) * tgt["glob"] * P["debuff_mult"]
    return {"damage": per, "blast": blast, "pact": pact_d, "riders": rid, "dice": d, "pact_name": pact, "form_pct": form,
            "e_crit_force": ce("Force"), "blast_element": bel, "essence": essence, "pact_element": pel}


def eb_shapes_owned(build, sheet: dict) -> list:
    """Eldritch Blast shapes the build owns (rules.json eb_shapes owned_markers in the enhancement names) plus Focused; declared sheets list them in
    ``sheet['eb_shapes']``."""
    R = rules()["eb_shapes"]
    vals = sheet.get("values", sheet)
    out = ["Focused"]
    decl = vals.get("eb_shapes")
    names = _owned_names_ro(build)
    for sh, mark in R["owned_markers"].items():
        if (isinstance(decl, (list, tuple)) and sh in decl) or _owns(names, mark):
            out.append(sh)
    return out


def _aura_period(build, base: float) -> float:
    """Eldritch Aura period: the base 5 s, 4 s with Shape Vestments, 3 s with Aura of Menace and 2 s with Celestial Spirit (Enlightened Spirit tree texts "now affects
    enemies every N seconds" [E], engine loop 94, 135)."""
    names = _owned_names_ro(build)
    if _owns(names, "Enlightened Spirit: Celestial Spirit"):
        return min(base, 2.0)
    if _owns(names, "Enlightened Spirit: Aura of Menace"):
        return min(base, 3.0)
    if _owns(names, "Enlightened Spirit: Shape Vestments"):
        return min(base, 4.0)
    return base


def eb_shape_table(build, sheet: dict, *, params: dict | None = None, scenario: dict | None = None, n_targets: int = 1, shots_per_s: float = 1.5,
                   dice: dict | None = None, essence: str | None = None) -> dict:
    """Damage rate of every owned Eldritch Blast shape at ``n_targets`` (design 2.4 Q5, rules.json eb_shapes, E from the tree texts): rows
    {shape: {shot, targets, period_s, dps}} where dps = shot x targets / period (period = 1 / shots_per_s, or 5 s for the Aura). PARAMS['eb_shape'] 'auto' keeps the best.
    Returns {"shape", "rows", "choice"}; the chosen row has the keys of ``eb_shot`` plus ``targets`` and ``period_s``."""
    P = _defaults(params)
    S = rules()["eb_shapes"]
    d0 = dice or eb_dice(build, essence=essence or False, gear=sheet.get("values", sheet).get("eb_dice_gear"))
    rows = {}
    for sh in eb_shapes_owned(build, sheet):
        spec = S[sh]
        d = dict(d0, d6=max(0, d0["d6"] + spec["pact_d6"]))
        shot = eb_shot(build, sheet, params=P, scenario=scenario, dice=d, essence=essence, form_pct=spec["form_pct"])
        kind = spec["targets"]
        tg = 1.0
        if n_targets > 1:
            tg = float({"single": 1, "all": n_targets, "chain3": min(n_targets, 3), "line": min(n_targets, S["line_targets"]["v"])}[kind])
        per0 = spec.get("period_s")
        if sh == "Aura" and per0:
            per0 = _aura_period(build, per0)
        period = (per0 or (1.0 / shots_per_s)) / _uptime(P)
        rows[sh] = {"shot": shot, "targets": tg, "period_s": period, "dps": shot["damage"] * tg / period, "evidence": spec["ev"]}
    want = P["eb_shape"]
    if want != "auto" and want in rows:
        best = want
    else:
        best = max(rows, key=lambda k: rows[k]["dps"])
    return {"shape": best, "rows": rows, "choice": rows[best]}


def eb_aura_alternative(shp: dict, params: dict | None = None) -> str | None:
    """The shape to try against the Aura (engine loop 104): when ``eb_shape`` is 'auto' and the standalone table kept the Aura, the best other owned shape
    (None otherwise). The Aura is a 5 s blocking cast in the rotation, so the table's dps does not say whether it survives the solver; the caller solves both
    and keeps the higher rotation dps. [M] shape choice on the solved rotation, no new constant."""
    if shp.get("shape") != "Aura" or _defaults(params)["eb_shape"] != "auto":
        return None
    rest = {k: v for k, v in shp["rows"].items() if k != "Aura"}
    return max(rest, key=lambda k: rest[k]["dps"]) if rest else None


def eb_best_essence(build, sheet: dict, *, params: dict | None = None, scenario: dict | None = None, class_levels: dict | None = None) -> dict:
    """Essences are mutually exclusive: evaluate the owned ones (Utterdark, Vampiric) and no essence, keep the best shot [M gate, D choice].
    Returns {"essence", "shot", "candidates": {name: damage}}. A declared-dice override fixes the essence (override['essence'])."""
    P = _defaults(params)
    vals = sheet.get("values", sheet)
    ov = _override_dice(P["eb_dice_override"]) or _override_dice(vals.get("eb_dice_override"))
    if ov is not None:
        ess = ov.get("essence")
        shot = eb_shot(build, sheet, params=params, scenario=scenario, dice=ov, essence=ess)
        return {"essence": ess, "shot": shot, "candidates": {str(ess): shot["damage"]}, "fixed": "declared"}
    forced = P["eb_essence"]
    names = _owned_names_ro(build)
    cands = [None]
    if _owns(names, "Utterdark Blast") or vals.get("eb_utterdark"):
        cands.append("Utterdark")
    if _owns(names, "Vampiric Blast"):
        cands.append("Vampiric")
    if _owns(names, "Penetrating Blast"):
        cands.append("Penetrating")
    if forced != "auto":
        cands = [forced] if (forced in cands or forced is None) else [None]
    res = {}
    for ess in cands:
        d = eb_dice(build, class_levels, essence=ess or False, gear=vals.get("eb_dice_gear"))
        res[ess] = eb_shot(build, sheet, params=params, scenario=scenario, dice=d, essence=ess)
    best = max(res, key=lambda k: res[k]["damage"])
    return {"essence": best, "shot": res[best], "candidates": {str(k): v["damage"] for k, v in res.items()}, "fixed": None if forced == "auto" else "param"}


def soul_eater_spec(build, sheet: dict, P: dict) -> dict | None:
    """Consume / Stricken dice steps from the owned Soul Eater enhancements, or sheet['eb_soul_eater_steps'] for declared stats [E tree texts].
    Steps: second rank of Inhuman Nature, Greater Hunger, Supreme Hunger (+2d10 Consume, +4d6 Stricken each)."""
    if P["eb_soul_eater"] is False:
        return None
    vals = sheet.get("values", sheet)
    items = [(e.get("item") or "") for e in list(getattr(build, "enhancements", []) or [])]
    has_c = "Soul Eater: Consume" in items
    has_s = "Soul Eater: Stricken" in items
    has_f = any("Strickened Form" in x for x in items)
    steps = (1 if sum(1 for x in items if x == "Soul Eater: Inhuman Nature") >= 2 else 0) + sum(1 for x in items if "Greater Hunger" in x) \
        + sum(1 for x in items if "Supreme Hunger" in x)
    d = vals.get("eb_soul_eater_steps")
    if d is not None:
        has_c = has_s = True
        steps = int(d)
        has_f = bool(vals.get("eb_strickened_form", has_f))
    if not (has_c or has_s):
        return None
    return {"consume": has_c, "stricken": has_s, "strickened_form": has_f, "steps": steps}


def _soul_eater_entries(spec: dict) -> dict:
    """Spell entries (Spells.xml-like) for Consume and Stricken, built from rules.json soul_eater."""
    SE = rules()["soul_eater"]
    out = {}
    metas = ["Empower", "Maximize", "Intensify", "Quicken"]
    if spec["consume"]:
        c = SE["consume"]
        out["Consume"] = {"name": "Consume", "school": "Unclassified", "max_cl": None, "metamagics": metas, "save": None, "desc": "Soul Eater: Consume (tree text)",
                          "parts": [{"damage": "Chaos", "power": "Chaos", "base": [c["base_dice"] + c["per_step"] * spec["steps"], c["sides"], 0], "bonus": None, "step": None,
                                     "scale_pct": c["scale_pct"]}],
                          "dot": {"interval": c["interval_s"], "duration": c["duration_s"], "stack": True}, "cooldown_desc": c["cooldown_s"]}
    if spec["stricken"]:
        c = SE["stricken"]
        out["Stricken"] = {"name": "Stricken", "school": "Unclassified", "max_cl": None, "metamagics": metas, "save": None, "desc": "Soul Eater: Stricken (tree text, wiki)",
                           "parts": [{"damage": "Chaos", "power": "Chaos", "base": [c["base_dice"] + c["per_step"] * spec["steps"], c["sides"], 0], "bonus": None, "step": None,
                                      "scale_pct": c["scale_pct"]}],
                           "dot": None, "cooldown_desc": c["cooldown_s"]}
    return out


_MANTLE_WINDOW_S = 60.0     # [M] engine loop 90, 2026-12-16: window over which the mantle proc chance is converted to a share of the cooldown cap


def eb_mantles(build, sheet: dict, P: dict, pact: str, cl: float, scenario: dict | None, shots_per_s: float = 1.5) -> list:
    """Mantle procs EB triggers for this pact (wiki Eldritch_Blast quote) when the build owns the mantle selection [E dice, M gate, D chance].
    The chance is per matching shot, capped by the 5 s cooldown: the rate while blasting is the cooldown cap times the :func:`renewal_proc_count` ratio of the chance
    to 1.0 at ``shots_per_s`` shots per second over a 60 s blast [M, 2026-12-16]; chance 1.0 is the cap itself. Returns [{name, element, dps_when_blasting, damage_per_proc}]. Declared sheets: sheet['eb_mantles'] = [names]."""
    if not P["eb_mantles"]:
        return []
    M = rules()["eb_mantles"]
    vals = sheet.get("values", sheet)
    owned = _owned_names(build) | set(vals.get("eb_mantles") or [])
    chance = P["eb_mantle_chance"] if P["eb_mantle_chance"] is not None else M["proc_chance"]["v"]
    tgt = _target(scenario)
    lvl = float(vals.get("level") or getattr(build, "level", 36) or 36)
    out = []
    for m in M["entries"]:
        if not _owns(owned, m["enh"]) or pact not in m["pacts"]:
            continue
        el = m["pacts"][pact]
        n = lvl if m["per"] == "character level" else cl
        base = n * ((m["dice"][1] + 1) / 2.0 * m["dice"][0] + m["dice"][2])
        ce = crit_expect(_tab(vals.get("spell_crit"), el), _tab(vals.get("spell_crit_damage"), el), P["spell_crit_form"], tgt["p_fort"] if P["crit_applies_to_fort"] else 1.0)
        dmg = base * (1 + _tab(vals.get("spell_power"), el) / 100.0) * ce * tgt["mrr_f"] * tgt["glob"] * P["debuff_mult"] * immune_f(tgt, el)
        share = 1.0
        if chance < 1.0:
            casts = max(float(shots_per_s), 0.0) * _MANTLE_WINDOW_S
            full = renewal_proc_count(casts, 1.0, m["cooldown_s"], _MANTLE_WINDOW_S)
            share = renewal_proc_count(casts, chance, m["cooldown_s"], _MANTLE_WINDOW_S) / full if full > 0 else 0.0
        out.append({"name": m["name"], "element": el, "damage_per_proc": dmg, "dps_when_blasting": dmg * share / m["cooldown_s"], "chance": chance})
    return out


# --------------------------------------------------------------------------- on-spellcast procs
_PROC_DICE = re.compile(r"On Harmful Spellcast:\s*Do an additional (\d+) to (\d+) ([A-Za-z]+) damage", re.I)
_PROC_CD = re.compile(r"Cooldown:\s*([\d.]+)\s*second", re.I)
_PROC_SCALE = re.compile(r"scales? with ([A-Za-z]+) Spell Power", re.I)


def _norm_name(x: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(x).lower())


def spellcast_proc_specs(vals: dict) -> list:
    """'On Harmful Spellcast' item procs of a sheet (``sheet['spellcast_procs']``: names or {buff, item}; a build sheet gets them from ``stats._spellcast_procs`` = the buffs
    of the worn items, a declared sheet from the post's gear list). The numbers are read from the ItemBuffs.xml display text (E): "Do an additional A to B <Element> damage",
    "This effect scales with <Element> Spell Power", "Cooldown: N second(s)". A listed buff whose text has no such sentence is skipped, never guessed.
    A name of ``itemdamage`` (no figure in the game text) takes its row there instead: ``effect``, ``chance`` per cast and ``crits`` are set, and two sources of one
    stacking effect are one. Returns [{buff, item, avg, element, scales, cooldown_s, text}]."""
    lst = vals.get("spellcast_procs") or []
    if not lst:
        return []
    from .. import cache
    ib = cache.load().itembuffs
    idx = {_norm_name(k): k for k in ib}
    out, stacked = [], set()
    for e in lst:
        e = {"buff": e} if isinstance(e, str) else dict(e)
        key = itemdamage.on_spell(e.get("buff", ""), e.get("item"), e.get("slot"))
        if key:
            row = itemdamage.EFFECTS[key]
            if row.get("one") and key in stacked:
                continue
            stacked.add(key)
            kind, chance, icd = row["trigger"]
            out.append({"buff": e["buff"], "item": e.get("item"), "avg": itemdamage.average(row), "element": row["element"], "scales": None, "cooldown_s": icd or 0.0,
                        "text": row["note"], "effect": key, "chance": chance or 1.0, "crits": True})
            continue
        k = idx.get(_norm_name(e.get("buff", "")))
        if not k:
            continue
        txt = " ".join((x.get("display_text") or "") for x in ib[k])
        m = _PROC_DICE.search(txt)
        if not m:
            continue
        cd, sc = _PROC_CD.search(txt), _PROC_SCALE.search(txt)
        out.append({"buff": k, "item": e.get("item"), "avg": (float(m.group(1)) + float(m.group(2))) / 2.0, "element": m.group(3).capitalize(),
                    "scales": sc.group(1).capitalize() if sc else None, "cooldown_s": float(cd.group(1)) if cd else 0.0, "text": txt.strip()[:160]})
    return out


def spellcast_proc_rows(vals: dict, casts_per_s: float, P: dict, scenario: dict | None, swinging: float = 0.0) -> list:
    """Priced on-spellcast procs: one proc per harmful cast (Eldritch Blast shots are casts, wiki Eldritch_Blast), at most 1 / cooldown per second. Damage = average dice x
    (1 + Spell Power of the stated element / 100) when the text says it scales, else the plain dice (no crit, no MRR: the text states none, level D); target vulnerability and
    Reaper (``glob``) and the debuff multiplier apply. An ``itemdamage`` effect also takes the critical chance and damage of its element and the target's MRR, as its
    weapon side does; its clock runs once for both sides, so ``swinging`` (the share of the window spent on weapon swings, which price it already) is taken off
    its cap. Returns [{buff, item, rate_per_s, damage, dps, ...}]."""
    if not P["spellcast_procs"] or casts_per_s <= 0:
        return []
    tgt = _target(scenario)
    rows = []
    for sp in spellcast_proc_specs(vals):
        share = 1.0 - min(1.0, max(0.0, swinging)) if sp.get("effect") else 1.0
        rate = casts_per_s * sp.get("chance", 1.0)
        if sp["cooldown_s"] > 0:
            rate = min(rate, share / sp["cooldown_s"])
        dmg = sp["avg"]
        if sp.get("crits"):
            el = sp["element"]
            sp["crit_f"] = crit_expect(_tab(vals.get("spell_crit"), el), _tab(vals.get("spell_crit_damage"), el), P["spell_crit_form"],
                                       tgt["p_fort"] if P["crit_applies_to_fort"] else 1.0)
            sp["resist_f"] = 1.0 if el == "Untyped" else tgt["mrr_f"]
            dmg *= sp["crit_f"] * sp["resist_f"]
        if sp["scales"]:
            dmg *= 1.0 + _tab(vals.get("spell_power"), sp["scales"]) / 100.0
        dmg *= tgt["glob"] * P["debuff_mult"] * immune_f(tgt, sp["element"])      # an immune element prices 0 [M]
        rows.append(dict(sp, rate_per_s=rate, damage=dmg, dps=rate * dmg))
    return rows


# --------------------------------------------------------------------------- tree procs (wave engine-dps-fidelity, 2026-12-06)
def renewal_proc_count(casts: float, chance: float, cooldown_s: float, T: float) -> float:
    """Procs of a ``chance`` per cast proc with an internal ``cooldown_s`` over a window ``T`` s fed by ``casts`` matching casts (renewal model).
    Casts arrive at casts / T per second; after each proc the next one needs a cooldown plus (1 / chance - 1) failed casts, so the period is
    cooldown + (1 / chance - 1) / rate and the first proc waits (1 / chance - 1) / rate. At chance >= 1 this is the old cap floor(T / cooldown) + 1
    (bounded by the casts). Monotone in ``chance``, never above the cap floor(T / cooldown) + 1 nor above casts x chance [M: expected-wait renewal, 2026-12-07]."""
    if casts <= 0 or T <= 0 or chance <= 0:
        return 0.0
    cap = math.floor(T / cooldown_s) + 1 if cooldown_s > 0 else casts
    if chance >= 1.0:
        return min(casts, cap)
    rate = casts / T
    wait = (1.0 / chance - 1.0) / rate
    if wait > T:
        return casts * chance                           # too few casts for one expected success: the plain expectation
    n = 1 + math.floor((T - wait) / (cooldown_s + wait))
    return float(min(n, cap, casts * chance))


def _same_element(e: dict, sheet: dict) -> str:
    """The element a 'same' proc takes from a triggering spell. A spell with several elements (Tactical Detonation: Fire + Force) has no single
    one: the highest Spell Power wins, ties break on the name, so the result never depends on set order (PYTHONHASHSEED). [D, 2026-12-07]"""
    els = _spell_elements(e) - {""}
    sp = (sheet.get("values", sheet) or {}).get("spell_power")
    return max(els, key=lambda x: (_tab(sp, x), x)) if els else "Force"


def tree_proc_rows(names: set, per: list, opts_by_spell: dict, sheet: dict, T: float, P: dict, scenario: dict | None, char_level: float) -> list:
    """Rate-limited extra blasts on spellcast (``procs`` rows: Primal Avatar / Magus of the Eclipse / Exalted Angel mantles, Draconic Attune the Arcane ...).
    For each owned row and each element it covers (``per_element``) or once: procs in the window = min(matching casts x chance, T / cooldown + 1), the
    first proc at t = 0. Damage per proc: the row's dice per character (or caster) level, ceiling ``max_cl``, the element's Spell Power and crit
    (element 'same' = the triggering spell's element). The chance is the row's own when stated, else ``P['mantle_proc_chance']`` (D)."""
    out = []
    if not names or not P.get("tree_procs", True):
        return out
    spells_t, _ = tables()
    for row in _mech_rows("procs"):
        if row["enh"] not in names or any(fr not in names for fr in row.get("requires_frag", [])):
            continue
        row = dict(row)
        for up in row.get("upgrades", []):                     # later owned upgrades replace the dice or the number of applications
            if up["enh"] in names:
                row.update({k: v for k, v in up.items() if k in ("parts", "hits")})
        chance = float(row.get("chance") if row.get("chance") is not None else P["mantle_proc_chance"])
        if row.get("enh") == "Draconic Incarnation: Attune the Arcane" and P.get("attune_chance") is not None:
            chance = float(P["attune_chance"])              # the 25 % stance-text reading (sensitivity)
        cd = float(row.get("cooldown_s") or 0.0)
        same = any(p.get("power") == "same" or p.get("damage") == "same" for p in row["parts"])
        groups: dict = {}
        trig: dict = {}                                        # element group -> the spell rows whose casts trigger it (the timeline fires the proc only after one of them)
        for r in per:
            if r.get("via") in ("eb", "proc", "cantrip", "mantle", "weapon"):
                continue
            nm = r["spell"].removesuffix(" (SLA)")
            e = opts_by_spell.get(r["spell"]) or spells_t.get(nm)
            if not e or not _matches(row, nm, e):
                continue
            els = [x for x in (row.get("elements") or []) if x in _spell_elements(e)] if row.get("per_element") else ["*"]
            for el in els:
                # one cooldown group per element only when the proc takes the triggering spell's element ('same'); a fixed-element
                # proc (Attune the Arcane, Primal Mantle) is one group, whatever spells trigger it
                el_k = el if el != "*" else (row.get("element") or (_same_element(e, sheet) if same else "*"))
                groups.setdefault(el_k, 0.0)
                groups[el_k] += float(r["casts"])
                trig.setdefault(el_k, set()).add(r["spell"])
        renewal = row.get("enh") == "Draconic Incarnation: Attune the Arcane" and P.get("attune_chance") is not None and chance < 1.0
        for el, casts in groups.items():
            n = casts * chance
            if cd > 0:
                n = min(n, math.floor(T / cd) + 1)
                if renewal:                                     # opt-in attune_chance < 1: the wait after each cooldown counts (renewal model)
                    n = min(n, renewal_proc_count(casts, chance, cd, T))
            if n <= 0:
                continue
            parts = [dict(p, power=(el if p.get("power") == "same" else p.get("power")), damage=(el if p.get("damage") == "same" else p.get("damage")))
                     for p in row["parts"]]
            cl = char_level if row.get("per", "character level") == "character level" else float(P.get("_caster_level") or char_level)
            h = spell_hit(row["name"], sheet, cl, metas=(), params=P, entry={"parts": parts, "max_cl": row.get("max_cl"), "school": None, "save": None},
                          scenario=scenario)
            hits = float(row.get("hits") or 1)
            if hits > 1 and cd > 0:                         # a multi-tick DoT proc (Inevitable): does a reapplication stack or refresh? (PARAMS inevitable_dot, D)
                mode = P.get("inevitable_dot", "stack")
                if mode == "none":
                    hits = 1.0
                elif mode == "refresh":
                    spacing = max(cd, T / n)
                    hits = min(hits, 1 + math.floor(spacing / float(P.get("inevitable_tick_s", 2.0))))
            dmg = h["damage"] * hits
            out.append({"name": f"{row['name']} ({el})" if row.get("per_element") or (same and el != "*") else row["name"], "procs": n, "damage": dmg, "dps": dmg * n / T,
                        "cooldown_s": cd, "chance": chance, "ev": row.get("ev"), "src": row.get("src"), "hits": hits,
                        "triggers": sorted(trig.get(el, ()))})
    return out


def mage_hand_rows(names: set, sheet: dict, ambush: dict | None, T: float, P: dict, scenario: dict | None, char_level: float) -> list:
    """Arcane Trickster Mage Hand: Eye Poke / Slap (rules.json ``mage_hand``): 1d6 + 1d6 per sneak die of Force that scales with Force spell power, plus
    Magical Ambush (it is not a spell but applies it), 10 s cooldown, an extra action (no solver time; the 2 SP are ignored). One row per owned
    ability, first use at t = 0 (like ``tree_proc_rows``): floor(T / cooldown) + 1 uses. The stun / blind each causes is not priced. [E trees.json]"""
    out = []
    if not names or not ambush or not P.get("mage_hand", True):
        return out
    R = rules()["mage_hand"]
    cd = float(R["cooldown_s"])
    n = math.floor(T / cd) + 1
    dice = float(ambush["dice"])
    for row in R["rows"]:
        if row["enh"] not in names:
            continue
        entry = {"parts": [{"damage": "Force", "power": "Force", "base": [1 + dice, 6, 0], "bonus": None, "step": None}], "max_cl": None, "school": None, "save": None}
        h = spell_hit(row["name"], sheet, char_level, metas=(), params=P, entry=entry, scenario=scenario)
        dmg = h["damage"] + ambush["per_proj"](())
        out.append({"name": row["name"], "procs": n, "damage": dmg, "dps": dmg * n / T, "cooldown_s": cd, "chance": 1.0, "ev": R["ev"], "src": R["src"], "hits": 1.0})
    return out
