"""``Searcher``: coordinate ascent over the pools (set seeds, weapon / ring coupling, augment and filigree phases). Depends on
``params``, ``context``, ``session`` and ``pools``.
"""
from __future__ import annotations

from collections import defaultdict

from .params import DAMAGE_ELEMENTS, IMPLEMENT_GROUPS, P, Pick, SLOTS, _PW, _PW_COMMON, is_two_handed
from .context import ENGINE_ELEMENT, _Budget, _eff_proxy, _is_craft, _is_universal_caster
from .session import Session
from .pools import Pools, _free_off_hand, _minor_artifacts, _with


# --------------------------------------------------------------------------- search
class Searcher:
    """Coordinate ascent over the slots with coupling, set seeds, augment and filigree phases (design 4.3 steps 3-6)."""

    def __init__(self, s: Session, pools: Pools):
        self.s, self.pools, self.D = s, pools, s.D
        self.notes: list[str] = []
        self.delta: dict[str, dict[str, float]] = defaultdict(dict)
        self.cur: dict | None = None
        self.locked: frozenset = frozenset()        # slots the search must not touch (Top Gear slot locking)

    # ---- main element, neutral return, off-role strip (CAST-4, M5) ----------------------------------------------
    def main_element(self, state: dict) -> str | None:
        """The damage element a caster or healer set aims at: the engine's own when it names one (:data:`ENGINE_ELEMENT`), else the element of the
        highest spell power of ``state`` at the search level (ties go to the order of :data:`DAMAGE_ELEMENTS`). None for the other groups."""
        s = self.s
        if s.ctx.group not in IMPLEMENT_GROUPS:
            return None
        if s.ctx.engine in ENGINE_ELEMENT:
            return ENGINE_ELEMENT[s.ctx.engine]
        el = s.measure(state, s.search_level).elements or {}
        return max(DAMAGE_ELEMENTS, key=lambda e: (el.get(e, 0.0), -DAMAGE_ELEMENTS.index(e))) if el else None

    def return_to_neutral(self, state: dict, base: dict) -> dict:
        """Slots that hold a named item whose swap back to the baseline's Cannith skeleton costs nothing return to it (a start state, the kit or
        a set seed may have placed a piece with no modelled effect on this role: Dhovras' Amulet on an archer, M5). The skeleton is then
        free for the augment phase; an item that earns its slot (J drops without it) stays."""
        s = self.s
        J = s.J(state)
        for slot in SLOTS:
            old, neutral = state["slots"].get(slot), base["slots"].get(slot)
            if slot in self.locked or old is None or neutral is None or old == neutral or old.synth or _is_craft(old.item):
                continue
            trial = _with(state, slot, neutral)
            j = s.J(trial)
            if j >= J - 1e-9:
                state, J = trial, max(J, j)
                self.notes.append(f"{slot}: {old.item} has no marginal value on this role, the Cannith piece is kept")
        return state

    def strip_off_role(self, state: dict) -> dict:
        """Drop a slotted augment whose effects the role's proxy weights give no value (a caster augment on an archer's armour piece)
        when removing it costs nothing (M5). Exact check, one evaluation per such augment."""
        s = self.s
        W = dict(_PW_COMMON, **_PW.get(s.ctx.group, {}))
        from .. import gear
        J = s.J(state)
        for slot in SLOTS:
            pick = state["slots"].get(slot)
            if pick is None or pick.synth or not pick.augs or slot in self.locked:
                continue
            item = self.D.items[pick.item]
            for a in list(pick.augs):
                adef = self.D.augments.get(a)
                if adef is None:
                    continue
                eff, _x, _y = gear.augment_effects(adef, item, s.lo)
                if not eff or _eff_proxy([(e, "") for e in eff], W) > 0 or adef.get("set_bonuses") or adef.get("grant_augment"):
                    continue
                cur = state["slots"][slot]
                trial = _with(state, slot, Pick(cur.item, tuple(x for x in cur.augs if x != a)))
                j = s.J(trial)
                if j >= J - 1e-9:
                    state, J = trial, max(J, j)
                    self.notes.append(f"{slot}: augment {a} has no value on this role and was dropped")
        return state

    # ---- variants of a slot change -----------------------------------------------------------------------
    def variants(self, state: dict, slot: str, cand: str) -> list[dict]:
        D = self.D
        it = D.items[cand]
        if slot in ("Ring1", "Ring2"):
            other = state["slots"].get("Ring2" if slot == "Ring1" else "Ring1")
            if other and other.item == cand:
                return []
        if slot == "Weapon2":
            main = state["slots"].get("Weapon1")
            if main is not None and is_two_handed(self.s.item_of(main)):
                return []                                  # a two-hander leaves no off hand
        trial = _with(state, slot, Pick(cand))
        if slot == "Weapon1" and is_two_handed(it):
            trial = _with(trial, "Weapon2", None)          # a staff replaces the orb or shield of the baseline (the exact score decides)
        if it.get("minor_artifact") and _minor_artifacts(D, trial) > 1:
            return []
        out = [trial]
        off = self.s.ctx.spec.get("off")
        if slot == "Weapon1" and off and off.get("kind") == "weapon" and "Weapon2" in (it.get("slots") or ()) \
                and (it.get("weapon") or {}).get("type") == off.get("type"):
            out.append(_with(trial, "Weapon2", Pick(cand)))            # matched pair
        return out

    def sweep(self, state: dict, passes: int) -> dict:
        s = self.s
        J = s.J(state)
        ranked = {sl: list(self.pools.ranked(sl)[: (P("proxy_top_weapon") if sl.startswith("Weapon") else P("proxy_top"))]) for sl in SLOTS}
        for sl in SLOTS:
            ranked[sl] = list(dict.fromkeys(ranked[sl] + self.pools.forced(sl)))
        for p in range(passes):
            improved = False
            for slot in SLOTS:
                names = ranked[slot]
                if not names or slot in self.locked:
                    continue
                cur = state["slots"].get(slot)
                for cand in names:
                    if cur is not None and cur.item == cand and not cur.augs:
                        continue
                    for trial in self.variants(state, slot, cand):
                        j = s.J(trial)
                        self.delta[slot][cand] = max(self.delta[slot].get(cand, -1e9), j - J)
                        if j > J * (1 + 1e-9):
                            state, J, improved = trial, j, True
                            self.cur = state
                            cur = state["slots"].get(slot)
                # later passes only re-test the best K by recorded delta
                best = sorted(self.delta[slot], key=lambda n: (-self.delta[slot][n], n))[: P("top_k")]
                ranked[slot] = best
            if not improved:
                break
        return state

    # ---- starts: set seeds, curated, kit --------------------------------------------------------------------
    def starts(self, base: dict) -> dict:
        """Best of the baseline, the curated list, the level-legal kit and the set seeds (one exact evaluation each)."""
        s = self.s
        cands = [("baseline", base)]
        cur = self.curated_state(base)
        if cur is not None:
            cands.append(("curated", cur))
        kit = self.kit_state(base)
        if kit is not None:
            cands.append(("kit", kit[0]))
        for name, st in self.set_seeds(base):
            cands.append((f"set:{name}", st))
        cands = [(label, _free_off_hand(self.D, st)) for label, st in cands]
        best, bj = base, s.J(base)
        for label, st in cands[1:]:
            try:
                j = s.J(st)
            except _Budget:
                break
            if j > bj:
                best, bj = st, j
                self.notes.append(f"start from {label}")
        return best

    def curated_state(self, base: dict) -> dict | None:
        s = self.s
        from .. import itemsources
        rows = itemsources.curated(s.ctx.engine, s.band)
        st = base
        placed: set[str] = set()                                   # ring slots already filled by a curated "Ring" row
        alts: dict[str, list[str]] = {}                            # non-ring slot -> wearable curated alternatives, in file order
        for row in rows or ():
            slot, name = row.get("slot"), row.get("item")
            if name not in self.D.items:
                continue
            if slot == "Ring":                                      # a generic ring row fills Ring1, then Ring2, with distinct rings
                held = next((r for r in ("Ring1", "Ring2") if st["slots"].get(r) is not None and st["slots"][r].item == name), None)
                if held is not None:
                    placed.add(held)                               # a ring listed twice (or already worn) is worn once, in the slot it holds
                    continue
                for phys in ("Ring1", "Ring2"):
                    if phys not in placed and name in self.pools.wearable(phys):
                        placed.add(phys)
                        st = _with(st, phys, Pick(name))
                        break
                continue
            for phys in ([slot] if slot in SLOTS else [x for x in SLOTS if x.startswith(slot or "?")]):
                if name in self.pools.wearable(phys):
                    alts.setdefault(phys, [])
                    if name not in alts[phys]:
                        alts[phys].append(name)
                    break
        for phys, names in alts.items():                            # several wearable rows for one slot: keep the best, not the last in file order
            if len(names) > 1:
                names = [max(names, key=lambda n: self._curated_J(_with(st, phys, Pick(n))))]    # max keeps the first of equal scores
            st = _with(st, phys, Pick(names[0]))
        return st if st is not base else None

    def _curated_J(self, state: dict) -> float:
        """Mean J of a state over the band levels, free of the budget (picks the best of several curated rows of one slot)."""
        s = self.s
        prev, s._free = s._free, True                               # keep the caller's flag
        try:
            js = []
            for lv in sorted({s.lo, s.mid, s.hi}):
                s.baseline_metrics(lv)
                js.append(s.measure(state, lv).J)
            return sum(js) / len(js)
        except RuntimeError:                                        # a state the gates would refuse (gear over level) never wins
            return float("-inf")
        finally:
            s._free = prev

    def kit_state(self, base: dict) -> tuple[dict, list] | None:
        """The reference kit of the engine restricted to what is level-legal at ``lo`` on top of ``base``; ``(state, gap)``."""
        s = self.s
        kit = s.ctx.ref_kit
        if not kit:
            return None
        st, gap = base, []
        for slot in SLOTS:
            row = (kit.get("slots") or {}).get(slot)
            if not row:
                continue
            name = row["item"]
            it = self.D.items.get(name)
            if it is None:
                gap.append(f"{slot}: {name} (not in data)")
                continue
            if int(it.get("min_level") or 0) > s.lo:
                gap.append(f"{slot}: {name} (min_level {it.get('min_level')} > {s.lo})")
                continue
            from .. import objectives
            if objectives.item_requirements_unmet(it, s.ctx.race, self.pools.feats, self.D):
                gap.append(f"{slot}: {name} (requirement unmet)")
                continue
            if slot in ("Weapon1", "Weapon2", "Armor") and not self.pools._type_ok(slot, it):    # same type filter as the pool candidates: the kit may not change the armor or weapon type of the spec
                if slot == "Armor":
                    gap.append(f"{slot}: {name} (armor type {(it.get('armor') or {}).get('type')} != spec {s.ctx.spec.get('armor')})")
                else:
                    gap.append(f"{slot}: {name} (weapon type {(it.get('weapon') or {}).get('type')} != spec {s.ctx.spec.get('main' if slot == 'Weapon1' else 'off')})")
                continue
            if self.pools.owned is None and not self.pools._ok_common(name, it):    # the pool's access / unobtainable / Thunderforged filters (the owned mode bypasses them by OWNED_POLICY)
                gap.append(f"{slot}: {name} (not obtainable by the profile: access, unobtainable or Thunderforged)")
                continue
            if slot in ("Ring1", "Ring2"):                                  # the legality of Searcher.variants: never two identical rings
                other = "Ring2" if slot == "Ring1" else "Ring1"
                held = st["slots"].get(other)                               # Ring1 is placed before Ring2: the second ring is the one refused
                if held is not None and held.item == name:
                    gap.append(f"{slot}: {name} (duplicate ring)")
                    continue
            if it.get("minor_artifact") and _minor_artifacts(self.D, _with(st, slot, Pick(name))) > 1:
                gap.append(f"{slot}: {name} (second minor artifact)")
                continue
            augs = tuple(a for a in row.get("augments", [])
                         if a in self.D.augments and int(self.D.augments[a].get("min_level") or 0) <= s.lo)    # same level gate as augment_names
            st = _with(st, slot, Pick(name, augs))
        if int(s.lo) >= int(P("sentient_min_level")):
            main = st["slots"].get("Weapon1")
            sentient = main is not None and not main.synth and bool((self.D.items.get(main.item) or {}).get("accepts_sentience"))
            fil = tuple(f for f in kit.get("filigrees", []) if f in self.D.filigrees)[: P("sentient_filigrees")] if sentient else ()
            afil = tuple(f for f in kit.get("artifact_filigrees", []) if f in self.D.filigrees)[: P("artifact_filigrees")] \
                if _minor_artifacts(self.D, st) else ()          # only a sentient weapon takes filigrees, only a worn minor artifact takes artifact ones
            st = {"slots": st["slots"], "fil": fil, "afil": afil}
        return st, gap

    def set_seeds(self, base: dict) -> list[tuple[str, dict]]:
        """Seeds for the sets with >= 2 pieces in the pool whose tier screen passes (design 4.3 step 3)."""
        D = self.D
        bySet: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for slot in SLOTS:
            for n in self.pools.ranked(slot)[: 3 * P("proxy_top")]:
                for sn in D.items[n].get("set_bonuses") or ():
                    bySet[sn][slot].append(n)
        scored = []
        W = dict(_PW_COMMON, **_PW.get(self.s.ctx.group, {}))
        for sn, per in bySet.items():
            rings = {n for k, v in per.items() if k.startswith("Ring") for n in v}          # Ring1 and Ring2 share one list: count distinct rings
            pieces = sum(1 for k in per if not k.startswith("Ring")) + min(len(rings), 2)
            sdef = D.sets.get(sn) or {}
            tiers = [t for t in sdef.get("tiers", []) if t["count"] <= pieces and t.get("effects")]
            if pieces < 2 or not tiers:
                continue
            val = sum(_eff_proxy([(e, "") for e in t["effects"]], W) for t in tiers)
            if val > 0:
                scored.append((-val, sn))
        out = []
        for _v, sn in sorted(scored)[: P("set_seed_max")]:
            st = base
            for slot, names in sorted(bySet[sn].items()):
                if slot == "Ring2":
                    continue
                pick = names[0]
                for trial in self.variants(st, slot, pick):
                    st = trial
                    break
                if slot == "Ring1" and len(names) > 1:
                    for trial in self.variants(st, "Ring2", names[1]):
                        st = trial
                        break
            if st is not base:
                out.append((sn, st))
        return out

    # ---- augment phase ----------------------------------------------------------------------------------------
    def _fields(self, slot: str, pick: Pick) -> list[str]:
        item = self.D.items.get(pick.item) or {}
        out = []
        for a in item.get("augment_slots") or ():
            t = (a.get("type") or "").strip()
            if not t or t.startswith(("Add Augment", "Thunderforged")) or t in ("Reaper", "Mythic", "Deck Curse"):
                continue
            if _is_craft(pick.item) and not t.endswith((" Prefix", " Suffix", " Extra")):
                continue                                          # the singleton enhancement fields stay as in the baseline
            out.append(t)
        return out

    def augment_names(self, item: dict, ftype: str, element: str | None) -> list[str]:
        """The augments of field ``ftype`` of ``item`` that reach the exact screen: the ``augment_top`` best by the (element-aware) proxy, then the
        ``augment_universal`` best universal spell-power / DC / healing ones for a caster or healer set (Potency is never displaced by a school
        that does not help, CAST-4). Candidates with the same effect signature count once."""
        s, D = self.s, self.D
        from .. import gear
        cands, uni, seen = [], [], set()
        W = dict(_PW_COMMON, **_PW.get(s.ctx.group, {}))
        caster = s.ctx.group in IMPLEMENT_GROUPS
        for name, adef in D.augments.items():
            if ftype not in (adef.get("type") or ()) or int(adef.get("min_level") or 0) > s.lo:
                continue
            if any(t.startswith("Thunderforged") for t in adef.get("type") or ()):
                continue
            eff, _a, _b = gear.augment_effects(adef, item, s.lo)
            # candidates with the same effect signature are one candidate (the first by name): ties no longer fill the screen
            sig = tuple(sorted((tuple(e.get("types") or ()), tuple(e.get("items") or ()), tuple(e.get("amount") or ()), e.get("bonus"))
                               for e in eff)) + (tuple(adef.get("set_bonuses") or ()), tuple(adef.get("grant_augment") or ()))
            if sig in seen:
                continue
            seen.add(sig)
            v = _eff_proxy([(e, "") for e in eff], W, element)
            cands.append((-v, name))
            if caster and _is_universal_caster([(e, "") for e in eff], s.ctx.group):
                uni.append((-v, name))
        cands.sort()
        uni.sort()
        return list(dict.fromkeys([n for _v, n in cands[: P("augment_top")]] + [n for _v, n in uni[: int(P("augment_universal"))]]))

    def augment_phase(self, state: dict) -> dict:
        from .. import gear
        s, D = self.s, self.D
        index = gear._index_for(D)
        element = self.pools.element = self.main_element(state)        # school-specific spell power counts for this element only (CAST-4)
        for slot in SLOTS:
            pick = state["slots"].get(slot)
            if pick is None or pick.synth or slot in self.locked:
                continue
            item = D.items[pick.item]
            fields = self._fields(slot, pick)
            craft = _is_craft(pick.item)
            for fi, ftype in enumerate(fields):
                if not craft and fi >= P("augment_slots_leveling") and not s.endgame:
                    break
                cur_pick = state["slots"][slot]
                recs = gear.resolve_augments(list(cur_pick.augs), item, index, s.lo) if cur_pick.augs else []
                held = [r["text"] for r in recs if r["slot"] == ftype]
                others = [a for a in cur_pick.augs if a not in held]
                names = list(dict.fromkeys(held + self.augment_names(item, ftype, element)))
                J = s.J(state)
                best = (J, cur_pick)
                for nm in names:
                    if held == [nm]:
                        continue
                    trial = Pick(cur_pick.item, tuple(others + [nm]))
                    j = s.J(_with(state, slot, trial))
                    if j > best[0] * (1 + 1e-9):
                        best = (j, trial)
                state = _with(state, slot, best[1])
                self.cur = state
        return state

    # ---- filigrees ------------------------------------------------------------------------------------------------
    def filigree_phase(self, state: dict) -> dict:
        s, D = self.s, self.D
        main = state["slots"].get("Weapon1")
        if s.lo < P("sentient_min_level") or main is None or main.synth or not (D.items.get(main.item) or {}).get("accepts_sentience"):
            return {"slots": state["slots"], "fil": (), "afil": ()}      # a weapon that cannot take sentience carries no filigree (a start state may hold the kit's)
        W = dict(_PW_COMMON, **_PW.get(s.ctx.group, {}))
        scored = sorted(((-_eff_proxy([(e, "") for e in f.get("effects", [])], W), n) for n, f in D.filigrees.items()))
        names = [n for _v, n in scored[: P("filigree_top")]]
        sets: dict[str, list[str]] = defaultdict(list)
        for n, f in D.filigrees.items():
            for sn in (f.get("sets") or ([f["set"]] if f.get("set") else [])):
                sets[sn].append(n)
        base_state = {"slots": state["slots"], "fil": (), "afil": ()}
        j0 = s.J(base_state)
        marg = {}
        for n in names:
            marg[n] = s.J({"slots": state["slots"], "fil": (n,), "afil": ()}) - j0
        pos = [n for n in sorted(marg, key=lambda x: (-marg[x], x)) if marg[n] > 0]
        nsent = int(P("sentient_filigrees"))
        fil = tuple(pos[:nsent])
        cur = {"slots": state["slots"], "fil": fil, "afil": ()}
        jc = s.J(cur)
        for sn, members in sorted(sets.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:6]:      # set pass: bundle a filigree set
            ms = [m for m in sorted(members, key=lambda x: (-marg.get(x, -1e9), x)) if m in marg][:6]
            if len(ms) < 2:
                continue
            trial_fil = tuple(ms + [x for x in fil if x not in ms])[:nsent]
            j = s.J({"slots": state["slots"], "fil": trial_fil, "afil": ()})
            if j > jc * (1 + 1e-9):
                fil, jc = trial_fil, j
        art = ()
        if _minor_artifacts(D, state):
            marg_a = {}
            for n in pos[: 2 * int(P("artifact_filigrees"))]:
                marg_a[n] = s.J({"slots": state["slots"], "fil": fil, "afil": (n,)}) - jc
            art = tuple([n for n in sorted(marg_a, key=lambda x: (-marg_a[x], x)) if marg_a[n] > 0][: int(P("artifact_filigrees"))])
        return {"slots": state["slots"], "fil": fil, "afil": art}
