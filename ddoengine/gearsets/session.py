"""``Session``: the scored-state machine of one band (baseline state, measures of a state, objective J, weapon scaling). Depends on
``params`` and ``context``; uses ``leveling_score`` / ``leveling_criteria`` late.
"""
from __future__ import annotations

import math
from collections import Counter

from .params import BASELINE_PREFS, BASELINE_WEAPON_PLUS, DAMAGE_ELEMENTS, EHP_ROLE, HEAVY_ENGINES, P, Pick, ROLE_EXTRA, SLOTS, TRAP_SKILLS, dc_weight
from .context import Ctx, IMPLEMENT_PREFIX, Metrics, _Budget, _clamp, _lenient_bonus_types, _plain_from_any, mid_level


class Session:
    """One proposal run: the context, a band, the piece cache, one evaluator per scored level and the memo of exact evaluations."""

    def __init__(self, ctx: Ctx, band: tuple[int, int], *, difficulty: str = "hard", budget: int | None = None, endgame: bool = False):
        self.ctx, self.band, self.endgame = ctx, band, endgame
        self.lo, self.hi = band
        self.mid = mid_level(band)
        self.difficulty = difficulty
        self.D = ctx.data
        self.budget = (P("eval_budget_heavy") if ctx.engine in HEAVY_ENGINES else P("eval_budget")) if budget is None else budget
        self.evals = 0
        self.pieces: dict = {}
        self.memo: dict = {}
        self.synth: dict = {}
        self.base: dict[int, Metrics] = {}
        self.base_state = None
        self.search_level = {"lo": self.lo, "mid": self.mid, "hi": self.hi}[P("search_level")]
        self._index = None
        self._sc: dict = {}
        self._plans: dict = {}
        self._free = False
        self.cap = self.budget

    # ---- guarded criteria objective -----------------------------------------------------------------------
    def mode(self) -> str:
        return "criteria"

    # ---- items ----------------------------------------------------------------------------------------------
    def item_of(self, pick: Pick) -> dict:
        if pick.synth:
            key = tuple(pick.synth)
            if key not in self.synth:
                from .. import leveling_gear as lg
                if pick.synth[0] == "implement":          # a caster's main-hand implement: SpellcastingImplement and Potency of the level (CAST-8)
                    self.synth[key] = (lg.implement_weapon(pick.synth[1], int(pick.synth[2]), self.D)
                                       or _plain_from_any(self.D, pick.synth[1], int(lg.WEAPON_PLUS(int(pick.synth[2]), self.D))))
                else:
                    self.synth[key] = (lg.synthetic_weapon(pick.synth[1], int(pick.synth[2]), self.D)
                                       or _plain_from_any(self.D, pick.synth[1], int(pick.synth[2])))
            return self.synth[key]
        return self.D.items[pick.item]

    def synth_pick(self, wtype: str, plus: int) -> Pick:
        return Pick(f"Leveling {wtype} +{plus}", (), ("weapon", wtype, int(plus)))

    def implement_pick(self, wtype: str, level: int) -> Pick:
        """The synthetic main-hand implement of the baseline (``leveling_gear.implement_weapon``); published as ``Leveling implement <type> L<level>``."""
        return Pick(f"{IMPLEMENT_PREFIX}{wtype} L{int(level)}", (), ("implement", wtype, int(level)))

    def piece(self, slot: str, pick: Pick):
        """Effects / sets / slot entry of one worn item, resolved once (same code path as ``gear.resolve``)."""
        key = (slot, pick, self.lo)
        hit = self.pieces.get(key)
        if hit is not None:
            return hit
        from .. import gear
        item = self.item_of(pick)
        augs = gear.resolve_augments(list(pick.augs), item, gear._index_for(self.D), self.lo) if pick.augs else []
        rec = {"entry": {"slot_header": "wp12", "item": pick.item}, "item_name": pick.item, "item_method": "exact", "item": item,
               "augments": augs, "candidates": [], "filigrees": [], "artifact_filigrees": []}
        tmp = gear.GearResult(gear_set="wp12")
        gear._apply_item(tmp, slot, rec, self.D, {"buffs": 0, "names": Counter()})
        hit = self.pieces[key] = (tmp.effects, tmp.source_slots, dict(tmp.set_counts), tmp.slots[slot], augs)
        return hit

    def assemble(self, state: dict):
        """``GearResult`` of a state ``{"slots": {slot: Pick}, "fil": (...), "afil": (...)}`` (sets and filigrees through ``gear._apply_sets``)."""
        from .. import gear
        res = gear.GearResult(gear_set="wp12")
        for slot, pick in state["slots"].items():
            eff, src, sets, entry, _a = self.piece(slot, pick)
            res.effects.extend(eff)
            res.source_slots.update(src)
            for s, n in sets.items():
                res.set_counts[s] = res.set_counts.get(s, 0) + n
            res.slots[slot] = entry
        fil = [{"text": f, "name": f, "method": "exact", "rare": False} for f in state.get("fil", ())]
        afil = [{"text": f, "name": f, "method": "exact", "rare": False} for f in state.get("afil", ())]
        gear._apply_sets(res, {}, [{"filigrees": fil, "artifact_filigrees": afil}], self.D, False)
        gear._fill_views(res)
        res.coverage = {"profile": {"grade": "leveling"}, "lines": len(res.slots), "resolved": len(res.slots), "ratio": 1.0, "unresolved": [],
                        "gear_sets": [], "unquantified": 0, "empty": not res.slots}
        return res

    # ---- exact evaluation ----------------------------------------------------------------------------------
    def _scenario(self, level: int) -> dict:
        sc = self._sc.get(level)
        if sc is None:
            from .. import leveling_criteria
            # the scenario of the scoring path (leveling_criteria.scenario_leveling) with the engine pinned: without it ``sustain.heal_output``
            # finds no cure line (healer sets scored heal 0, K5 without the heals: CAST-3) and the engine of the sheet is the detected one
            sc = self._sc[level] = dict(leveling_criteria.scenario_leveling(level, self.ctx.engine), reaper_points={}, missing_weapon="plain")
            # a set is published for a style: that of a caster is chosen for the spells, not for the swings of its reference build (damage.hybrid) [D, 2026-12-27]
            sc["damage_params"] = dict(sc.get("damage_params") or {}, weapon_mix=False)
        return sc

    @staticmethod
    def sig(state: dict) -> tuple:
        return (tuple(sorted(state["slots"].items())), tuple(state.get("fil", ())), tuple(state.get("afil", ())))

    def measure(self, state: dict, level: int) -> Metrics:
        """Exact evaluation (memoised; counts against the budget unless it is the baseline or a re-score of a kept state)."""
        key = (self.sig(state), level)
        hit = self.memo.get(key)
        if hit is not None:
            return hit
        if not self._free:
            self.baseline_metrics(level)
            hit = self.memo.get(key)                  # the state measured IS the baseline: its metrics are in the memo now
            if hit is not None:
                return hit
            if self.evals >= self.cap:
                raise _Budget()
            self.evals += 1
        m = self._measure(state, level)
        self.memo[key] = m
        return m

    def _measure(self, state: dict, level: int) -> Metrics:
        from .. import damage
        ctx = self.ctx
        sn = ctx.snapshot(level)
        sc = self._scenario(level)
        res = self.assemble(state)
        sheet, sc, drain = self._kit_sheet(sn, res, level, sc)
        with _lenient_bonus_types(), damage.stance_memo():      # the stance trials repeat across the n_targets / hit-chance variants of one measure
            return self._measure_sheet(sheet, sc, drain, level)

    def _measure_sheet(self, sheet: dict, sc: dict, drain: float, level: int) -> Metrics:
        from .. import damage, objectives
        ctx = self.ctx
        vals = sheet["values"]
        try:
            # = damage.relative(...)["dps_build"], without the reference and the 15 x 2 parameter alternatives it would throw away
            if ctx.engine is None:
                raise damage.EngineUndetected(damage.undetected_message())
            dps = float(damage.evaluate(sheet, ctx.engine, sc)["dps_total"] or 0.0)
        except Exception:        # noqa: BLE001 - a sheet the damage model cannot read scores zero, never crashes the search
            dps = 0.0
        ehp_tbl = objectives.robust_ehp(sheet, EHP_ROLE[ctx.role])[0]
        ehp = float(ehp_tbl.get(P("ehp_skull"), ehp_tbl.get(1, 0.0)))
        skills = vals.get("skill_totals") or vals.get("skills") or {}
        trap = sum(float(skills.get(s, 0.0) or 0.0) for s in TRAP_SKILLS) / len(TRAP_SKILLS)
        thr = vals.get("threat")
        threat = float((thr or {}).get("melee", 0.0)) if isinstance(thr, dict) else 0.0
        heal = self._heal(sheet, sc)
        gol = bool(vals.get("gear_over_level")) or any("gear_over_level" in str(w) for w in (sheet.get("warnings") or ()))
        m = self._criteria_metrics(sheet, level, sc, dps, ehp, trap, heal, threat, drain)
        m.gol = gol
        return m

    def _heal(self, sheet: dict, sc: dict) -> float:
        from .. import sustain
        return float(sustain.profile(sheet, sc).get("heal_output") or 0.0)

    def _kit_sheet(self, sn, res, level: int, sc: dict):
        """``(sheet, scenario, sp_drain)`` of the candidate gear ``res`` under the SAME universal kit as ``leveling_criteria.evaluate_level`` (audit S1 S3 S5 S6):
        the consumables baseline (``consumables.kit``: potions, wands, clickies, power potions, SP restoratives, the build's own heals) and the plan derived for
        the build (``leveling_plan``), so that K5 / K3 / K6 meet the consumable heals and buffs their par curves were refitted with. Two passes of
        ``stats.compute`` as in evaluate_level: the kit reads the gear's UMD, SP pool and healing amplification off the first sheet, its buffs and stated SP
        regeneration go into the scenario of the second. The plan is gear independent and cached per level."""
        from .. import consumables, leveling_criteria, leveling_plan, stats
        ctx = self.ctx
        sheet = stats.compute(sn.build, sc, gear=res)
        kt = consumables.kit(sheet, ctx.build, sn.build, level, ctx.engine, policy=P("kit_policy"),
                             pulls_per_rest=leveling_criteria.pulls_needed(self.difficulty), worn_slots=set(getattr(res, "slots", None) if isinstance(getattr(res, "slots", None), dict) else ()), skull=int(sc.get("skull") or 0))
        sc2 = consumables.scenario_patch(sc, kt)
        prep = self._plans.get(level)
        if prep is None:
            pl = leveling_plan.derive(sn.build, level)
            prep = self._plans[level] = (pl, leveling_plan.prepare(pl, sn.build, level))
        pl, pr = prep
        sc2 = dict(sc2, buffs=list(sc2.get("buffs") or []) + [b for b in pr["buffs"] if b not in (sc2.get("buffs") or [])])
        if pr["stances"]:
            tg = sc2.get("toggles")
            base = ["auto"] if tg == "auto" else (list(tg) if isinstance(tg, (list, tuple, set)) else [])
            sc2["toggles"] = base + [x for x in pr["stances"] if x not in base]
        dp = dict(sc2.get("damage_params") or {})
        sp = dict(dp.get("spells_params") or {})
        for key, val in pr["spells_params"].items():
            sp[key] = (float(sp.get(key) or 0.0) + float(val)) if key == "sp_drain_per_s" else val
        dp["spells_params"] = sp
        sc2["damage_params"] = dp
        with _lenient_bonus_types():
            sheet = stats.compute(sn.build, sc2, gear=res)
        consumables.apply(sheet, kt)
        leveling_plan.patch_sheet(sheet, pr, pl)
        return sheet, sc2, float(pr["drain"]) + float(kt["sp_drain"])

    def _criteria_metrics(self, sheet, level, sc, dps, ehp, trap, heal, threat, drain: float = 0.0) -> Metrics:
        from .. import leveling_criteria, leveling_score
        lc = leveling_criteria.criteria_from_sheet(sheet, level, engine=self.ctx.engine, difficulty=self.difficulty, role=self.ctx.role,
                                                   scenario=sc, build=self.ctx.snapshot(level).build, sp_drain=drain)
        S = float(leveling_score.level_score(lc, self.ctx.role).S_final)
        crit = {k: float(r.score) for k, r in (getattr(lc, "results", None) or {}).items() if r is not None}
        vals = (sheet or {}).get("values") or {}
        dc_tbl = vals.get("spell_dc_total") or {}
        sp_tbl = vals.get("spell_power") or {}
        dc = max([float(v or 0.0) for v in dc_tbl.values()] or [0.0]) if isinstance(dc_tbl, dict) else 0.0
        elements = {e: float(sp_tbl.get(e) or 0.0) for e in DAMAGE_ELEMENTS} if isinstance(sp_tbl, dict) else {}
        sp = max(elements.values() or [0.0]) if elements else 0.0
        amp = float(vals.get("healing_amp") or 0.0) if not isinstance(vals.get("healing_amp"), dict) else 0.0
        m = Metrics(level, dps, ehp, trap, heal, threat, S, S, crit, "criteria", dc=dc, sp=sp, sp_pos=elements.get("Positive", 0.0), amp=amp,
                    elements=elements)
        m.extra = self._extra(m)
        m.J = S + m.extra
        return m

    def _extra(self, m: Metrics) -> float:
        """The uncapped terms of J (:data:`ROLE_EXTRA`): ``score_map_slope`` x weight x log2 of the ratio to the Cannith baseline of the level
        (clipped to ``extra_ratio_cap``), the DC points above the baseline, and the floor penalties of the tank (EHP) and the healer (heal).
        0 while the baseline itself is being measured (every ratio is 1)."""
        b = self.base.get(m.level)
        if b is None:
            return 0.0
        slope, cap = P("score_map_slope"), P("extra_ratio_cap")

        def lg2(x: float, y: float) -> float:
            return math.log2(_clamp(max(x, 1e-9) / max(y, 1e-9), 1.0 / cap, cap))
        out = 0.0
        for t in ROLE_EXTRA.get(self.ctx.role, ()):
            if t == "dps":
                out += slope * P("extra_weight_dps") * lg2(m.dps, b.dps)
            elif t == "ehp":
                out += slope * P("extra_weight_ehp") * lg2(m.ehp, b.ehp)
            elif t == "heal" and b.heal > 0:
                out += slope * P("extra_weight_heal") * lg2(m.heal, b.heal)
            elif t == "dc":
                out += dc_weight(self.ctx.engine) * (m.dc - b.dc)
            elif t == "floor_ehp" and b.ehp > 0 and m.ehp < b.ehp:
                out -= slope * P("floor_penalty_weight") * (1.0 - m.ehp / b.ehp)
            elif t == "floor_heal" and b.heal > 0 and m.heal < b.heal:
                out -= slope * P("floor_penalty_weight") * (1.0 - m.heal / b.heal)
        return out

    def baseline_metrics(self, level: int) -> Metrics:
        """Metrics of the Cannith baseline at ``level`` (the reference of ``delta_vs_cannith``)."""
        if self.base.get(level) is None:
            self.base[level] = None
            prev, self._free = self._free, True        # keep the caller's flag: _score_state's re-score is free of the budget
            try:
                m0 = self._measure(self.base_state, level)       # no reference yet: every ratio is 1
                self.base[level] = m0
                self.memo[(self.sig(self.base_state), level)] = m0
            finally:
                self._free = prev
        return self.base[level]

    def J(self, state: dict, level: int | None = None) -> float:
        return self.measure(state, level or self.search_level).J

    # ---- Cannith baseline ----------------------------------------------------------------------------------
    def skeleton_pick(self, slot: str, augs=()) -> Pick | None:
        from .. import leveling_gear as lg
        if slot == "Armor":
            name = lg._ARMOR_ITEMS.get(self.ctx.armor_kind(self.lo)) or lg._ARMOR_ITEMS["Light"]
        elif slot == "Weapon2":
            kind = self.ctx.off_skeleton(self.lo)         # the reference's shield, a lighter one the rules allow, or an orb (arcane spell failure)
            if kind is None:
                return None
            name = lg._SHIELD_ITEMS.get(kind) or lg._SHIELD_ITEMS["Large Shield"]
        elif slot in ("Weapon1",):
            return None
        else:
            name = lg.CANNITH_ITEM_PREFIX + ("Ring" if slot.startswith("Ring") else slot)
        return Pick(name, tuple(augs)) if name in self.D.items else None

    def _singleton_aug(self, type_name: str) -> str | None:
        names = sorted(n for n, a in self.D.augments.items() if type_name in (a.get("type") or ()))
        return names[0] if names else None

    def _baseline_prefs(self) -> dict:
        """The preference lists of the baseline of this role group, with ``ABIL1`` ... ``ABIL3`` / ``CON`` replaced by the build's abilities."""
        from .. import leveling_gear as lg
        abil = lg.ability_priority(self.ctx.build, 3)
        abil = [a for a in abil if a != "Constitution"] + ["Constitution"]
        names = {"ABIL1": abil[0], "ABIL2": abil[1] if len(abil) > 2 else abil[0], "ABIL3": abil[2] if len(abil) > 3 else abil[0],
                 "CON": "Constitution"}

        def expand(p: str) -> str:
            ins = p.startswith("Insightful ")
            core = p[len("Insightful "):] if ins else p
            core = names.get(core, core)
            return ("Insightful " + core) if ins else core
        return {f: [expand(p) for p in lst] for f, lst in BASELINE_PREFS[self.ctx.group].items()}

    def _baseline_weapons(self, slots: dict, used: set, plus: int) -> None:
        """Fills Weapon1 / Weapon2 of the baseline in ``slots`` (and marks Potency ``used`` when the main hand is the implement)."""
        spec, lo = self.ctx.spec, self.lo
        off = spec.get("off")
        # the implement of a caster or healer (CAST-8): the main hand when it is two-handed or shares the hands with a shield, else the Orb of the off hand
        # (a baseline whose Orb the wear rules refuse falls back to the main hand); its Potency is then not asked of the gloves (leveling_gear: preworn)
        implement_main = spec.get("implement") == "Weapon1" or (spec.get("implement") == "Weapon2" and self.skeleton_pick("Weapon2") is None)
        if spec.get("main"):
            slots["Weapon1"] = self.implement_pick(spec["main"], lo) if implement_main else self.synth_pick(spec["main"], plus)
            if implement_main and self.item_of(slots["Weapon1"]) is None:
                slots["Weapon1"] = self.synth_pick(spec["main"], plus)
                implement_main = False
        if implement_main:
            used.add("Potency")
        if off and off.get("kind") == "weapon":
            slots["Weapon2"] = self.synth_pick(off["type"], plus)

    def _baseline_augments(self, sk: Pick, prefs: dict, used: set) -> list[str]:
        """The augments of one Cannith skeleton: its singleton enhancement fields, then the first unused preference of each Prefix / Suffix / Extra."""
        item = self.D.items[sk.item]
        fields = [s["type"] for s in item.get("augment_slots") or () if s.get("type", "").startswith("Cannith ")]
        augs: list[str] = []
        for t in fields:                       # singleton enhancement fields first (armor / shield / orb)
            if t.split(" ", 2)[-1].lower().startswith(("enhancement", "ac bonus", "spell casting")) or t.endswith("AC Bonus"):
                a = self._singleton_aug(t)
                if a:
                    augs.append(a)
        for field in ("Prefix", "Suffix", "Extra"):
            ftype = next((t for t in fields if t.endswith(" " + field)), None)
            if not ftype:
                continue
            for cand in prefs[field]:
                adef = self.D.augments.get(cand)
                if adef and ftype in (adef.get("type") or ()) and cand not in used:
                    augs.append(cand)
                    used.add(cand)
                    break
        return augs

    def baseline_state(self) -> dict:
        """The frozen Cannith baseline (see :func:`baseline_cannith`)."""
        prefs = self._baseline_prefs()
        used: set = set()
        slots: dict = {}
        plus = BASELINE_WEAPON_PLUS[_clamp(self.lo, 1, 36).__int__() - 1]
        self._baseline_weapons(slots, used, plus)
        for slot in SLOTS:
            if slot in ("Weapon1",):
                continue
            sk = self.skeleton_pick(slot)
            if sk is None:
                continue
            slots[slot] = Pick(sk.item, tuple(self._baseline_augments(sk, prefs, used)))
        return {"slots": slots, "fil": (), "afil": ()}

    def set_baseline(self) -> dict:
        self.base_state = self.baseline_state()
        return self.base_state
