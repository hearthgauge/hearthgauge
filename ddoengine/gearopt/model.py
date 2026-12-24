"""The CP-SAT encoding of one round (``Model``) and the optional OR-Tools import (``cp_model``, ``SolverMissing``, ``_require_solver``).

The only module that reads ``cp_model``: tests that fake a missing solver set ``ddoengine.gearopt.model.cp_model``.
Depends on ``base``, ``problem`` and ``linear``.
"""
from __future__ import annotations

import collections

from .. import gearsets
from . import mrrcouple
from .base import AMOUNT_UNIT, AUG_COST, Contrib, FLOOR_PENALTY, SCALE, SENTIENT_FILIGREES, SOLVER_DTIME_PER_S, SOLVER_WALL_CAP, W_EPS, _is_craft, total_filigree_cap
from .problem import Problem


try:                                           # optional dependency; only a missing module is tolerated (validate.py:571 convention)
    from ortools.sat.python import cp_model
except ImportError:                            # pragma: no cover - exercised by the monkeypatch test
    cp_model = None
HAVE_ORTOOLS = cp_model is not None


BIG_MRR = 10 ** 5                                           # [D] bound of the effective MRR in 1/10 (10 000 points), 2026-12-08


class SolverMissing(RuntimeError):
    """OR-Tools is not installed (it is an optional dependency, requirements.txt)."""


def _require_solver() -> None:
    if cp_model is None:
        raise SolverMissing("gearopt needs OR-Tools (CP-SAT), which is not installed in this Python. "
                            "Fix: .venv/bin/pip install -r requirements.txt")


class Model:
    """The CP-SAT encoding of one round: items, augment counts per slot type, inline choices, filigrees, set tiers, stacking groups,
    floors and plateaus. ``self.sel`` maps every variable the solution is read from."""

    def __init__(self, P: Problem, cands: dict, augs: dict, fils: list, W: dict, ref_state: dict, ref_flat: dict, ref_T: dict):
        _require_solver()
        self.P, self.cands, self.augs, self.fils, self.W = P, cands, augs, fils, W
        w, csens = W["w"], W["c"]
        self.w, self.csens = w, csens
        self.seg = W.get("seg") or {}
        self.mrr = W.get("mrr")                     # opt-in MRR / MRRCap coupling (mrrcouple.py); None = the separable model
        self.coupled = frozenset(mrrcouple.QUERIES) if self.mrr else frozenset()   # queries valued through ``eff``, never separably
        self.eff = None                           # the integer variable of the effective MRR (units of 1/AMOUNT_UNIT) once coupled
        m = self.m = cp_model.CpModel()
        self.obj: list = []                       # (coefficient, var) in units of 1e-6 log J
        self.groups: dict = collections.defaultdict(dict)          # (q, g) -> {var: amount}  (highest only: the largest |amount| wins)
        self.one = m.NewBoolVar("one")                            # constant 1: the non-gear rows of the engine's item list are its members
        m.Add(self.one == 1)
        self.Tq: dict = collections.defaultdict(list)              # q -> [(amount, var)] for the queries of the constraints
        self.x: dict = {}
        self.cap_terms: dict = collections.defaultdict(list)       # (slot, key) -> [(count, var)]
        self.aug_vars: dict = {}
        self.inline_vars: dict = {}
        self.fil_vars: dict = {}
        self.set_terms: dict = collections.defaultdict(list)       # set name -> [(count, var)]
        self.names = {}
        art, sent, suppress_slot, suppress_item, host_sets = self._add_items(cands)
        self._add_global_augments(augs, suppress_slot, suppress_item)
        self._suppress_host_sets(host_sets, suppress_slot, suppress_item)
        self._add_filigrees(fils, art, sent)
        self._add_sets()
        self._add_stacking_groups()
        self._add_value_curves(ref_T)
        if self.mrr:
            self._add_mrr_coupling(ref_T)
        # ---- floors and plateaus -----------------------------------------------------------------------------------------
        self.slack: dict = {}
        self._constraints(ref_flat, ref_T)
        m.Maximize(sum(c * v for c, v in self.obj if c))
        self.hint = None

    # ---- construction steps (called once, in this order, by __init__: the order of the CP-SAT calls fixes the variable numbering) ----
    def _add_items(self, cands: dict) -> tuple:
        """One literal per candidate item (exactly one per slot), their contributions, sets, ring uniqueness and inline augment choices.
        Returns ``(minor artifacts [(fil_cap, var)], sentient weapon vars, suppress_slot, suppress_item, host_sets)``."""
        P, m = self.P, self.m
        for slot in P.slots:
            lits = []
            for i, o in enumerate(cands[slot]):
                v = m.NewBoolVar(f"x_{slot}_{i}")
                self.x[slot, i] = v
                lits.append(v)
            m.AddExactlyOne(lits)
        ring = collections.defaultdict(list)
        art, sent = [], []
        suppress_slot: dict = collections.defaultdict(list)       # slot -> literals "an augment that suppresses the host's set is on this slot"
        suppress_item: dict = collections.defaultdict(list)       # (slot, i) -> inline choices with that effect
        host_sets: dict = {}                                      # (slot, i) -> (item var, {set: pieces})
        for slot in P.slots:
            for i, o in enumerate(cands[slot]):
                v = self.x[slot, i]
                if o.name:
                    self._add_item_terms(slot, i, o, v, ring, art, sent, host_sets)
                    self._add_inline_choices(slot, i, o, v, suppress_item)
        self._add_item_exclusions(cands, ring, art)
        return art, sent, suppress_slot, suppress_item, host_sets

    def _add_item_terms(self, slot: str, i: int, o, v, ring: dict, art: list, sent: list, host_sets: dict) -> None:
        """The contributions, residual, set pieces, filigree role, ring name and augment slots of the candidate ``o`` (literal ``v``)."""
        self._contribs(v, o.contribs)
        if o.resid:
            self.obj.append((int(round(o.resid * SCALE)), v))
        for sname, n in o.sets.items():
            self.set_terms[sname].append((n, v))
        if o.sets:
            host_sets[slot, i] = (v, o.sets)
        if o.minor_artifact:
            art.append((o.fil_cap, v))
        if o.sentient:
            sent.append(v)
        if slot.startswith("Ring"):
            for nm in (o.name,) + o.alts:
                if not _is_craft(nm):              # crafted rings are not unique
                    ring[nm].append(v)
        for key, n in o.slots.items():
            self.cap_terms[slot, key].append((n, v))

    def _add_inline_choices(self, slot: str, i: int, o, v, suppress_item: dict) -> None:
        """The inline "Add Augment" choices of the candidate ``o``: at most one choice of each group, only when the item is chosen."""
        m = self.m
        for j, choices in enumerate(o.inline):
            ys = []
            for c in choices:
                y = m.NewBoolVar(f"y_{slot}_{i}_{j}")
                self.inline_vars[slot, i, j, c.name] = y
                ys.append(y)
                self.obj.append((-AUG_COST, y))
                self._contribs(y, c.contribs)
                for sname, n in c.sets.items():
                    self.set_terms[sname].append((n, y))
                for key, n in c.grants.items():
                    self.cap_terms[slot, key].append((n, y))
                if c.suppress:
                    suppress_item[slot, i].append(y)
            m.Add(sum(ys) <= v)

    def _add_item_exclusions(self, cands: dict, ring: dict, art: list) -> None:
        """Unique rings, two-handed main weapon versus off hand, a weapon off-hand that must be filled, one minor artifact at most."""
        P, m = self.P, self.m
        for lits in ring.values():
            if len(lits) > 1:
                m.Add(sum(lits) <= 1)
        # a two-handed main weapon leaves no off hand (a caster's staff replaces its orb or shield)
        if "Weapon1" in P.slots and "Weapon2" in P.slots:
            for i, o in enumerate(cands["Weapon1"]):
                if o.name and gearsets.is_two_handed(P.D.items.get(o.name)):
                    for j, o2 in enumerate(cands["Weapon2"]):
                        if o2.name:
                            m.AddBoolOr([self.x["Weapon1", i].Not(), self.x["Weapon2", j].Not()])
        # an item whose RestrictedSlots name another slot (Platinum Knuckles: Gloves, Shining Crescents: Weapon2) leaves that slot empty
        for slot, lst in cands.items():
            for i, o in enumerate(lst):
                for blocked in ((P.D.items.get(o.name) or {}).get("restricted_slots") or ()) if o.name else ():
                    for j, o2 in enumerate(cands.get(blocked) or ()):
                        if blocked != slot and o2.name:
                            m.AddBoolOr([self.x[slot, i].Not(), self.x[blocked, j].Not()])
        # a build whose spec has a weapon off-hand (two-weapon fighting) fills Weapon2 whenever a wearable off-hand exists
        off = P.spec.get("off") or {}
        if off.get("kind") == "weapon" and "Weapon2" in P.slots and len(cands["Weapon2"]) > 1 and cands["Weapon2"][0].name == "":
            m.Add(self.x["Weapon2", 0] == 0)
        if art:
            m.Add(sum(v for _c, v in art) <= 1)

    def _add_global_augments(self, augs: dict, suppress_slot: dict, suppress_item: dict) -> None:
        """Global augments: counts per (slot, slot key), bounded by the slots the chosen items offer."""
        m = self.m
        done: set = set()
        order: list = []
        while True:
            # a granted slot key appears while its granter is processed: sweep until no new key shows up
            todo = sorted(k for k in self.cap_terms if k not in done)
            if not todo:
                break
            for slot, key in todo:
                done.add((slot, key))
                pool = augs.get(key) or []
                if not pool:
                    continue
                vars_: list = []
                for a in pool:
                    self._add_augment(slot, key, a, self.cap_terms[slot, key], vars_, suppress_slot)
                order.append(((slot, key), vars_))
        for k, vars_ in order:                      # capacities last: a grant may reach a key after it was swept
            m.Add(sum(vars_) <= sum(n * v for n, v in self.cap_terms[k]))

    def _add_augment(self, slot: str, key: str, a, terms: list, vars_: list, suppress_slot: dict) -> None:
        """The count variable of augment ``a`` on slot type ``key`` of ``slot`` (appended to ``vars_``) and what it contributes."""
        m = self.m
        has_always = any(c.mode == "always" for c in a.contribs)
        has_set = bool(a.sets or a.grants)
        top = max(1, min(6, sum(n for n, _v in terms))) if (has_always or has_set) else 1
        n_ = m.NewIntVar(0, top, f"n_{slot}_{key}_{len(vars_)}") if top > 1 else m.NewBoolVar(f"n_{slot}_{key}_{len(vars_)}")
        self.aug_vars[slot, key, a.name] = n_
        vars_.append(n_)
        self.obj.append((-AUG_COST, n_))                  # a slotted augment costs a little: a zero-value one is never placed
        hi = [c for c in a.contribs if c.mode == "highest"]
        al = [c for c in a.contribs if c.mode == "always"]
        for c in al:
            self._always(c, n_)
        bvar = n_                                    # 1 when the augment is on the slot at all
        if top > 1 and (hi or a.suppress):
            bvar = m.NewBoolVar(f"b_{slot}_{key}_{len(vars_)}")
            m.Add(n_ >= bvar)
            m.Add(n_ <= top * bvar)
        if hi:
            self._contribs(bvar, tuple(hi))
        for sname, n in a.sets.items():
            self.set_terms[sname].append((n, n_))
        for gk, n in a.grants.items():
            self.cap_terms[slot, gk].append((n, n_))
        if a.suppress:
            suppress_slot[slot].append(bvar)

    def _suppress_host_sets(self, host_sets: dict, suppress_slot: dict, suppress_item: dict) -> None:
        """An augment that suppresses the host item's own set (gear._count_sets): the item's pieces of its sets are not counted."""
        m = self.m
        for (slot, i), (xv, own) in host_sets.items():
            lits = suppress_slot.get(slot, []) + suppress_item.get((slot, i), [])
            if not lits:
                continue
            sup = m.NewBoolVar(f"sup_{slot}_{i}")
            for lit in lits:
                m.Add(sup >= lit)
            m.Add(sup <= sum(lits))
            u = m.NewBoolVar(f"supx_{slot}_{i}")              # u = item chosen AND suppressed
            m.Add(u <= xv)
            m.Add(u <= sup)
            m.Add(u >= xv + sup - 1)
            for sname, n in own.items():
                self.set_terms[sname].append((-n, u))

    def _add_filigrees(self, fils: list, art: list, sent: list) -> None:
        """One literal per filigree; their number is bounded by the sentient weapon and the minor artifact, and by the level's total cap."""
        m, P = self.m, self.P
        fl = []
        for f in fils:
            v = m.NewBoolVar("f_" + f.name)
            self.fil_vars[f.name] = v
            fl.append(v)
            self._contribs(v, f.contribs)
            for sname, n in f.sets.items():
                self.set_terms[sname].append((n, v))
        if fl:
            if sent or art:
                m.Add(sum(fl) <= SENTIENT_FILIGREES * sum(sent) + sum(c * v for c, v in art))
                m.Add(sum(fl) <= total_filigree_cap(P.level))
            else:
                m.Add(sum(fl) == 0)

    def _add_sets(self) -> None:
        """Set tiers by joint counts: one literal per (set, pieces needed), enforced both ways, carrying the tier's contributions."""
        m, P, w, csens = self.m, self.P, self.w, self.csens
        for sname, terms in sorted(self.set_terms.items()):
            tiers = [(need, cs) for need, cs in P.set_tiers(sname)]
            tiers = [(need, tuple(c for c in cs if abs(w.get(c.q, 0.0)) > W_EPS or c.q in csens)) for need, cs in tiers]
            tiers = [(need, cs) for need, cs in tiers if cs]
            if not tiers:
                continue
            cnt = sum(n * v for n, v in terms)
            byneed: dict = {}
            for need, cs in tiers:
                byneed.setdefault(need, []).extend(cs)
            for need, cs in sorted(byneed.items()):
                y = m.NewBoolVar(f"set_{sname}_{need}")
                m.Add(cnt >= need).OnlyEnforceIf(y)
                m.Add(cnt <= need - 1).OnlyEnforceIf(y.Not())
                self._contribs(y, tuple(cs))

    def _add_stacking_groups(self) -> None:
        """Stacking groups: in every (query, bonus) group the largest absolute amount wins (the engine's ``Pool`` rule)."""
        w, csens, seg = self.w, self.csens, self.seg
        # the non-gear rows of the engine's item list are constant members of their groups (they dominate or are dominated like any row)
        self._contribs(self.one, tuple(self.P.fixed))
        for (q, g), d in self.groups.items():
            wq = w.get(q, 0.0)
            track = q in csens or q in seg or q in self.coupled
            items = sorted(d.items(), key=lambda kv: -abs(kv[1]))        # strongest first (the engine keeps the largest |amount|)
            # A larger amount is never worse for the model when every amount is positive and the group's value rises with the amount: then
            # "at most one selected, any present member" is exact, because the solver takes the strongest. Otherwise (a negative amount, a negative
            # weight, a curve, a floor or the coupled effective-MRR curve that turns down) the selection is forced to the strongest present member (chain below).
            exact = (any(a < 0 for _v, a in items) or (q not in seg and wq < -W_EPS)
                     or (q in seg and any(sl < -1e-15 for sl, _i in seg[q])) or (q in csens and any(c < 0 for c in csens[q].values()))
                     or (q in self.coupled and any(sl < -1e-15 for sl, _i in self.mrr["lines"])))
            if len(items) == 1 or not exact:
                self._group_any_member(q, items, wq, track)
            else:
                self._group_strongest_member(q, items, wq, track)

    def _group_any_member(self, q, items: list, wq: float, track: bool) -> None:
        """At most one member selected (any present member): exact when the strongest is always the best."""
        m, seg = self.m, self.seg
        zs = []
        for v, a in items:
            z = v if len(items) == 1 else m.NewBoolVar("z")
            if z is not v:
                m.AddImplication(z, v)
            zs.append(z)
            if q not in seg and q not in self.coupled:
                self.obj.append((int(round(wq * a * SCALE)), z))
            if track:
                self.Tq[q].append((a, z))
        if len(zs) > 1:
            m.Add(sum(zs) <= 1)

    def _group_strongest_member(self, q, items: list, wq: float, track: bool) -> None:
        """The selection is forced to the strongest present member (a chain of "a stronger member is present" literals)."""
        m, seg = self.m, self.seg
        prev = None                                                 # literal: a stronger member of the group is present
        for k, (v, a) in enumerate(items):
            if prev is None:
                z = v                                               # the strongest member wins whenever it is present
                prev = v
            else:
                z = m.NewBoolVar("z")                               # z = v AND NOT prev: v is the strongest present
                m.Add(z <= v)
                m.Add(z + prev <= 1)
                m.Add(z >= v - prev)
                if k < len(items) - 1:
                    pv = m.NewBoolVar("p")                          # pv = v OR prev
                    m.Add(pv >= v)
                    m.Add(pv >= prev)
                    m.Add(pv <= v + prev)
                    prev = pv
            if q not in seg and q not in self.coupled:
                self.obj.append((int(round(wq * a * SCALE)), z))
            if track:
                self.Tq[q].append((a, z))

    def _add_value_curves(self, ref_T: dict) -> None:
        """Concave value curves: v_q <= slope * (T_q - T_ref) + intercept for every segment."""
        m = self.m
        self.vq: dict = {}
        for q, lines in self.seg.items():
            terms = self.Tq.get(q)
            if not terms:
                continue
            T = sum(int(round(a * AMOUNT_UNIT)) * v for a, v in terms)
            vq = m.NewIntVar(-10 ** 15, 10 ** 15, "v")
            t_ref = ref_T.get(q, 0.0)
            for slope, icpt in lines:
                coef = int(round(slope * SCALE / AMOUNT_UNIT))
                const = int(round((icpt - slope * t_ref) * SCALE))
                m.Add(vq <= coef * T + const)
            self.obj.append((1, vq))
            self.vq[q] = vq

    def _add_mrr_coupling(self, ref_T: dict) -> None:
        """Opt-in: ``eff = min(raw MRR, MRR cap)`` as an exact integer variable and the measured concave curve of the effective MRR on it.
        ``raw`` and ``cap`` are the sheet's reference values moved by the totals of the stacking groups (``Tq``: the same bonus-type rules as every
        other query, so two pieces of one bonus type do not add). With a free Armor slot the cap follows the armour candidate
        (``_add_armour_conditional_cap``); otherwise the legacy encoding holds the reference's cap rule: no cap in force (medium / heavy armour:
        ``cap_ref`` None) gives ``eff == raw``."""
        m, M = self.m, self.mrr
        unit = AMOUNT_UNIT

        def level(q, ref):
            return int(round((ref - ref_T.get(q, 0.0)) * unit)) + sum(int(round(a * unit)) * v for a, v in self.Tq.get(q, ()))
        rules = M.get("armour")
        arm = self._armour_cap_classes(rules) if rules is not None else None     # [(literal, base cap or None)] over the armour candidates
        varies = arm is not None and {b for _v, b in arm} != {rules["base_ref"] or None}      # the armour candidates are not all the reference's class
        if not (self.Tq.get(mrrcouple.Q_RAW) or self.Tq.get(mrrcouple.Q_CAP) or varies):
            return                                       # no candidate moves either side: the stat is a constant of the round
        raw = level(mrrcouple.Q_RAW, M["raw_ref"])
        eff = m.NewIntVar(-BIG_MRR, BIG_MRR, "mrr_eff")
        if arm is not None:
            self._add_armour_conditional_cap(eff, raw, arm, rules, ref_T)
        elif M["cap_ref"] is None:
            m.Add(eff == raw)
        else:
            cap = level(mrrcouple.Q_CAP, M["cap_ref"])
            below = m.NewBoolVar("mrr_cap_binds")        # 1: the cap is the smaller side (eff == cap), 0: eff == raw
            m.Add(eff <= raw)
            m.Add(eff <= cap)
            m.Add(eff >= raw - 2 * BIG_MRR * below)
            m.Add(eff >= cap - 2 * BIG_MRR * (1 - below))
        vq = m.NewIntVar(-10 ** 15, 10 ** 15, "v_mrr_eff")
        for slope, icpt in M["lines"]:
            coef = int(round(slope * SCALE / unit))
            const = int(round((icpt - slope * M["raw_ref"]) * SCALE))
            m.Add(vq <= coef * eff + const)
        self.obj.append((1, vq))
        self.eff = eff

    def _armour_cap_classes(self, rules: dict) -> list | None:
        """``[(literal of the armour candidate, base MRR cap of the stances its type gives or None)]``; None when the Armor slot is not free
        (the cap of the reference then holds, the legacy encoding). The type is the item's ``armor.type`` (no item: no armour, a Cloth stance)."""
        cl = [(self.x["Armor", i], o) for i, o in enumerate(self.cands.get("Armor") or ())] if "Armor" in self.P.slots else []
        if not cl:
            return None
        items = self.P.D.items
        return [(v, mrrcouple.cap_base(mrrcouple.stances_of(rules, ((items.get(o.name) or {}).get("armor") or {}).get("type") if o.name else None)))
                for v, o in cl]

    def _add_armour_conditional_cap(self, eff, raw, arm: list, rules: dict, ref_T: dict) -> None:
        """``eff = raw`` when the worn armour gives no Cloth / Light stance (medium, heavy: the engine applies no cap), else ``min(raw, cap)``
        with ``cap = base(armour) + the reference's unmodelled part + T_MRRCap`` (``mrrcouple.eff_of`` is the same rule on totals).
        One boolean ``capon`` (the sum of the cap-class armour literals: exactly one armour is chosen) gates ``eff <= cap``."""
        m, M, unit = self.m, self.mrr, AMOUNT_UNIT
        unmod = (M["cap_ref"] - rules["base_ref"] - ref_T.get(mrrcouple.Q_CAP, 0.0)) if M["cap_ref"] is not None else 0.0
        cap = (int(round(unmod * unit)) + sum(int(round(a * unit)) * v for a, v in self.Tq.get(mrrcouple.Q_CAP, ()))
               + sum(int(round(b * unit)) * v for v, b in arm if b))
        on = [v for v, b in arm if b is not None]
        capon = m.NewBoolVar("mrr_cap_on")                 # 1: the worn armour is cloth / light (a cap applies)
        m.Add(sum(on) == capon)
        below = m.NewBoolVar("mrr_cap_binds")              # 1: the cap is the smaller side (eff == cap); 0: eff == raw
        m.Add(below == 0).OnlyEnforceIf(capon.Not())
        m.Add(eff <= raw)
        m.Add(eff <= cap).OnlyEnforceIf(capon)
        m.Add(eff >= raw - 2 * BIG_MRR * below)
        m.Add(eff >= cap - 2 * BIG_MRR * (1 - below)).OnlyEnforceIf(capon)

    # ---- helpers ---------------------------------------------------------------------------------------------------------
    def _always(self, c: Contrib, var) -> None:
        wq = self.w.get(c.q, 0.0)
        if c.q in self.seg or c.q in self.coupled:
            self.Tq[c.q].append((c.amount, var))
            return
        if abs(wq) > W_EPS:
            self.obj.append((int(round(wq * c.amount * SCALE)), var))
        if c.q in self.csens:
            self.Tq[c.q].append((c.amount, var))

    def _contribs(self, var, contribs) -> None:
        for c in contribs:
            wq = self.w.get(c.q, 0.0)
            if abs(wq) <= W_EPS and c.q not in self.csens and c.q not in self.seg and c.q not in self.coupled:
                continue
            if c.mode == "always":
                self._always(c, var)
                continue
            d = self.groups[c.q, c.g]
            if var in d:
                d[var] = max(d[var], c.amount, key=abs)
            else:
                d[var] = c.amount

    def _constraints(self, ref_flat: dict, ref_T: dict) -> None:
        P = self.P
        scale = 1000
        rows = [("floor", f) for f in P.floors()] + [("cap", c) for c in P.caps()]
        for kind, r in rows:
            stat = r["stat"]
            s0 = P.stat_value(ref_flat, stat)
            if s0 is None:
                continue
            coefs, s0 = self._stat_terms(stat, s0, ref_T, scale)
            if not coefs:
                continue
            expr = sum(c * v for c, v in coefs) + int(round(s0 * scale))
            if kind == "floor":
                self._floor_slack(r, stat, expr, scale)
            else:
                self._cap_excess(r, stat, expr, scale)

    def _stat_terms(self, stat: str, s0: float, ref_T: dict, scale: int) -> tuple[list, float]:
        """The integer terms ``[(coef, var)]`` of the stat in the model and the constant ``s0`` minus what the reference's totals gave."""
        if stat == "mrr_eff" and self.eff is not None:      # the coupled variable is the stat itself (units of 1/AMOUNT_UNIT)
            return [(scale // AMOUNT_UNIT, self.eff)], 0.0
        coefs = []
        for q, row in self.csens.items():
            c = row.get(stat)
            if c is None:
                continue
            for a, v in self.Tq.get(q, ()):
                coefs.append((int(round(c * a * scale)), v))
            s0 -= c * ref_T.get(q, 0.0)
        coefs = [(c, v) for c, v in coefs if c]
        return coefs, s0

    def _floor_slack(self, r: dict, stat: str, expr, scale: int) -> None:
        """A floor: a penalised slack ``sf`` covers the shortfall of ``expr`` below the minimum."""
        m = self.m
        lo = r["min"]
        if lo <= 0:
            return
        sf = m.NewIntVar(0, int(lo * scale * 2) + 10 ** 6, "sf")
        m.Add(sf >= int(round(lo * scale)) - expr)
        self.obj.append((-int(round(FLOOR_PENALTY * SCALE / (lo * scale))), sf))
        self.slack[("floor", stat)] = sf

    def _cap_excess(self, r: dict, stat: str, expr, scale: int) -> None:
        """A cap: the excess ``ex`` of ``expr`` over the cap (below it when the direction is "lower"), costing the best value any query
        sensitive to the stat could have gained from it."""
        m, w = self.m, self.w
        cap = r["value"]
        lower = r.get("direction") == "lower"
        ex = m.NewIntVar(0, 10 ** 9, "ex")
        if lower:                                          # a value below the cap is wasted (threat reduction)
            m.Add(ex >= int(round(cap * scale)) - expr)
        else:
            m.Add(ex >= expr - int(round(cap * scale)))
        credit = 0.0
        for q, row in self.csens.items():
            c = row.get(stat)
            if not c:
                continue
            if lower and c < 0 and w.get(q, 0.0) > 0:
                credit = max(credit, w[q] / -c)
            elif not lower and c > 0 and w.get(q, 0.0) > 0:
                credit = max(credit, w[q] / c)
        slope = credit * (0.5 if r["kind"] == "soft_half" else 1.0)
        coef = int(round(slope * SCALE / scale))
        if coef:
            self.obj.append((-coef, ex))
        self.slack[("cap", stat)] = ex

    # ---- solving ------------------------------------------------------------------------------------------------------------
    def add_hint(self, state: dict) -> None:
        """Warm start from a concrete state (items, augment names, filigrees); anything not named is hinted 0."""
        chosen = {}
        for slot, pick in state["slots"].items():
            for i, o in enumerate(self.cands[slot]):
                if o.name == pick.item or pick.item in o.alts:
                    chosen[slot] = i
        for (slot, i), v in self.x.items():
            self.m.AddHint(v, 1 if chosen.get(slot) == i else (1 if (i == 0 and slot not in chosen) else 0))
        fs = set(state.get("fil", ())) | set(state.get("afil", ()))
        for n, v in self.fil_vars.items():
            self.m.AddHint(v, 1 if n in fs else 0)

    def solve(self, limit: float, workers: int, extra_cuts=(), wall: float | None = None) -> dict | None:
        """Solve; returns ``{"status", "objective", "bound", "state_parts"}`` or None when infeasible.

        ``wall`` (the ``--quick`` mode only): a wall-clock limit in seconds instead of the deterministic budget of ``limit``; the result then depends on the
        host load. Without it the call is the deterministic one-thread solve of every other mode."""
        solver = cp_model.CpSolver()
        if wall is None:
            solver.parameters.max_deterministic_time = float(limit) * SOLVER_DTIME_PER_S
            solver.parameters.max_time_in_seconds = float(limit) * SOLVER_WALL_CAP
        else:
            solver.parameters.max_time_in_seconds = float(wall)
        solver.parameters.num_workers = 1 if wall is None else max(1, int(workers))   # deterministic: see SOLVER_DTIME_PER_S; a wall-clock solve (quick) uses the cores
        solver.parameters.random_seed = 1
        solver.parameters.relative_gap_limit = 0.0005
        status = solver.Solve(self.m)
        capped = wall is None and solver.WallTime() >= float(limit) * SOLVER_WALL_CAP * 0.99
        names = {cp_model.OPTIMAL: "OPTIMAL", cp_model.FEASIBLE: "FEASIBLE", cp_model.INFEASIBLE: "INFEASIBLE",
                 cp_model.MODEL_INVALID: "INVALID", cp_model.UNKNOWN: "UNKNOWN"}
        st = names.get(status, str(status))
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return {"status": st, "state": None, "objective": None, "bound": None, "wall": solver.WallTime(), "wall_capped": capped}
        return {"status": st, "state": self.extract(solver), "objective": solver.ObjectiveValue() / SCALE,
                "bound": solver.BestObjectiveBound() / SCALE, "wall": solver.WallTime(), "items": self.chosen_items(solver), "wall_capped": capped}

    def chosen_items(self, solver) -> dict:
        out = {}
        for slot in self.P.slots:
            for i, o in enumerate(self.cands[slot]):
                if solver.Value(self.x[slot, i]):
                    out[slot] = i
        return out

    def _vars_by_slot(self) -> tuple[dict, dict]:
        """``aug_vars`` and ``inline_vars`` grouped by slot, each group in the dict's own order (so ``extract`` reads the same variables in the same
        order as a scan of the whole dict per slot did, with one pass over the variables instead of one per chosen slot). Built on every call from the
        dicts as they are then (no cache to go stale; one pass is about 1 ms against 14 ms of ``Value()`` reads)."""
        aug: dict = {}
        inl: dict = {}
        for (s, _key, name), n in self.aug_vars.items():
            aug.setdefault(s, []).append((name, n))
        for (s, ii, _j, name), y in self.inline_vars.items():
            inl.setdefault(s, []).append((ii, name, y))
        return aug, inl

    def extract(self, solver) -> dict:
        """The solution as a gearsets state: items with their augments (global and inline), filigrees."""
        picks: dict = {}
        chosen = self.chosen_items(solver)
        by_slot, inl_by_slot = self._vars_by_slot()
        for slot, i in chosen.items():
            o = self.cands[slot][i]
            if not o.name:
                continue
            augs: list = []
            for name, n in by_slot.get(slot, ()):
                augs += [name] * int(solver.Value(n))
            for ii, name, y in inl_by_slot.get(slot, ()):
                if ii == i and solver.Value(y):
                    augs.append(name)
            picks[slot] = gearsets.Pick(o.name, tuple(augs))
        fils = [n for n, v in self.fil_vars.items() if solver.Value(v)]
        sent = any(self.cands[slot][i].sentient for slot, i in chosen.items())
        keep = SENTIENT_FILIGREES if sent else 0                  # the weapon takes its share first, the artifact the rest
        return {"slots": picks, "fil": tuple(fils[:keep]), "afil": tuple(fils[keep:])}

    def forbid(self, chosen: dict) -> None:
        """No-good cut on the item selection (K-best enumeration): at least one slot must pick another candidate."""
        self.m.Add(sum(self.x[slot, i] for slot, i in chosen.items()) <= len(chosen) - 1)
