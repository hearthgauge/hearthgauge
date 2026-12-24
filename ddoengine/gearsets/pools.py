"""``Pools``: the candidate items per slot (rule W, requirements, access, armour / weapon types, owned-items policy) and the small
state helpers ``_with``, ``_free_off_hand``, ``_minor_artifacts``. Depends on ``params``, ``context`` and ``session``.
"""
from __future__ import annotations

import json

from .. import wear

from .params import IMPLEMENT_GROUPS, Pick, SHIELD_RANK, SLOTS, UNOBTAINABLE, _PW, _PW_COMMON, data_suspect, is_implement, is_two_handed
from .context import _accessible, _eff_proxy, _is_craft, _item_class, _slot_index
from .session import Session


# --------------------------------------------------------------------------- pools (rule W, requirements, access, role types)
def _with(state: dict, slot: str, pick: Pick | None) -> dict:
    slots = dict(state["slots"])
    if pick is None:
        slots.pop(slot, None)
    else:
        slots[slot] = pick
    return {"slots": slots, "fil": state.get("fil", ()), "afil": state.get("afil", ())}


def _free_off_hand(D, state: dict) -> dict:
    """``state`` without its Weapon2 when its Weapon1 is two-handed (a two-hander leaves no off hand [E]): the start states (curated list, kit,
    set seeds) are assembled slot by slot and could keep the off hand of another start under a staff (review 2026-12-01: Staff of the Golden
    Wizard published with a dagger or a Forum Post in the off hand)."""
    main = state["slots"].get("Weapon1")
    if main is not None and "Weapon2" in state["slots"] and not main.synth and is_two_handed(D.items.get(main.item)):
        return _with(state, "Weapon2", None)
    return state


def _minor_artifacts(D, state: dict) -> int:
    return sum(1 for p in state["slots"].values() if not p.synth and (D.items.get(p.item) or {}).get("minor_artifact"))


#: What the owned-items mode does with each of the four filters of the published-set pool (``Pools.wearable``). Evidence D: these are
#: design decisions of the Top Gear tool, not game rules, except the upper level bound and the requirements (E, they are wear rules).
OWNED_POLICY: dict[str, str] = {
    "level_band": "the lower bound (0 < min_level) is lifted: an owned item below the band is allowed; the upper bound stays, an item "
                  "above the character level is rejected with its reason",
    "craft": "an owned Cannith Crafted skeleton is allowed and keeps the augments listed with it; the search never rewrites its affixes",
    "thunderforged": "the endgame Thunder-Forged exclusion is lifted for an owned item and the item is flagged "
                     "'thunderforged_endgame' (its scaling is not modelled); race / feat requirements and the access (pack) test: "
                     "requirements stay, access is bypassed (the player owns the item)",
    "type": "the weapon / armour / shield type of the worn kit stays required (the engine and its damage model are fixed by it); "
            "allow_type_change=True lifts it and flags the item 'type_changed'",
}


class Pools:
    """Candidate items per slot for a session: wear rule W, race / feat requirements, access, armour and weapon types."""

    def __init__(self, s: Session, owned=None, *, allow_type_change: bool = False):
        """``owned``: ``None`` (the published-set behaviour, the four filters below) or an iterable of ``(item name, augment texts)``
        the player owns (app milestone M5, Top Gear). With ``owned`` the candidates of a slot are exactly those items, judged by
        :data:`OWNED_POLICY` instead of the four filters; ``allow_type_change`` lifts the weapon / armour type filter."""
        from .. import objectives
        self.s, self.D = s, s.D
        self.owned = None if owned is None else [(str(n), tuple(a)) for n, a in owned]
        self.allow_type_change = bool(allow_type_change)
        self._owned_cls: dict | None = None
        self.feats = None
        try:
            self.feats = objectives._owned_feats(s.ctx.snapshot(s.lo).build, s.D)
        except Exception:      # noqa: BLE001 - unknown feats leave FeatAnySource unevaluated
            self.feats = None
        self._wear: dict = {}
        self.rank: dict[str, list[str]] = {}
        self.swap: dict[str, list[str]] = {}
        self.element: str | None = None          # main damage element of a caster or healer set (set by the search; None = no element preference)

    def _ok_common(self, name: str, it: dict) -> bool:
        from .. import objectives
        if self.owned is None and UNOBTAINABLE.search(it.get("drop_location") or ""):
            return False                                         # Founder's items and the like: cannot be obtained now (same rule as gearopt)
        if self.owned is None and data_suspect(it):
            return False                                         # Wizard's Ward: Builder data +50 DC (reviewer finding, see PARAMS suspect_spell_focus_value)
        if self.s.endgame and "Thunder-Forged" in name:
            return False                                         # design 4.3a: endgame sets exclude Thunderforged
        if self.s.endgame and any((a.get("type") or "").startswith("Thunderforged") for a in it.get("augment_slots") or ()):
            return False                                         # outside endgame the item still passes the requirement and access checks below
        if objectives.item_requirements_unmet(it, self.s.ctx.race, self.feats, self.D):
            return False
        return _accessible(name, self.s.ctx.owned, self.D)

    def _type_ok(self, slot: str, it: dict) -> bool:
        """Role types of a slot, then the wear rules of the build at ``lo`` (``Ctx.wear_rules``).

        Martial groups: Weapon1 is the reference's main type, Weapon2 its off-hand family (a shield up to the reference's rank, a tank never below
        a Large Shield), Armor the kind the build wears (``Ctx.armor_kind``). Caster and healer groups (:data:`IMPLEMENT_GROUPS`, CAST-1 / CAST-2):
        Weapon1 is any spellcasting implement the build may wield (or a plain weapon of the reference type), Weapon2 any shield or orb the rules
        allow or a one-handed implement, Armor any kind the rules allow (an arcane caster's spell failure is 0 after its reductions)."""
        ctx = self.s.ctx
        spec, lo = ctx.spec, self.s.lo
        if slot in ("Weapon1", "Weapon2", "Armor"):
            ok, _why = wear.allowed(it, slot, ctx.wear_rules(lo))
            if not ok:
                return False
        w = it.get("weapon") or {}
        cls = _item_class(it)
        if ctx.group in IMPLEMENT_GROUPS:
            if slot == "Weapon1":
                return cls == "weapon" and (is_implement(it) or (bool(spec.get("main")) and w.get("type") == spec["main"]))
            if slot == "Weapon2":
                return cls in ("shield", "orb") or (cls == "weapon" and is_implement(it) and not is_two_handed(it))
            if slot == "Armor":
                return bool((it.get("armor") or {}).get("type")) and cls != "shield"
            return True
        if slot == "Weapon1":
            return bool(spec.get("main")) and w.get("type") == spec["main"]
        if slot == "Weapon2":
            off = spec.get("off")
            if not off:
                return False
            if off["kind"] == "shield":
                if w.get("type") not in SHIELD_RANK:
                    return False
                return cls == "shield" and (2 if ctx.role == "tank" else 0) <= SHIELD_RANK[w["type"]] <= SHIELD_RANK.get(off["type"], 3)
            if off["kind"] == "orb":
                return cls == "orb"
            return cls == "weapon" and w.get("type") == off["type"]
        if slot == "Armor":
            at = (it.get("armor") or {}).get("type")
            return at == ctx.armor_kind(lo) and not cls == "shield"
        return True

    # ---- owned items (Top Gear): an explicit policy per filter --------------------------------------------------------
    def _owned_check(self, slot: str, name: str, it: dict) -> tuple[bool, str | None, list[str]]:
        """``(ok, reason, flags)`` of an owned item in a slot, one rule per bypassed filter (see :data:`OWNED_POLICY`)."""
        from .. import objectives
        flags: list[str] = []
        ml = int(it.get("min_level") or 0)
        if ml > self.s.lo:                                                       # 1. level band: only the upper bound stays
            return False, f"min_level {ml} above the character level {self.s.lo}", flags
        if self.s.endgame and ("Thunder-Forged" in name or any((a.get("type") or "").startswith("Thunderforged")
                                                               for a in it.get("augment_slots") or ())):
            flags.append("thunderforged_endgame")                                # 3. Thunderforged: kept, flagged
        if objectives.item_requirements_unmet(it, self.s.ctx.race, self.feats, self.D):       # 3. requirements still apply
            return False, "race or feat requirement not met by the build", flags
        if not self.allow_type_change and not self._type_ok(slot, it):           # 4. type: kept unless allow_type_change
            return False, "weapon or armour type differs from the worn kit (the engine is fixed by it)", flags
        if self.allow_type_change and slot in ("Weapon1", "Weapon2", "Armor") and not self._type_ok(slot, it):
            flags.append("type_changed")
        if _is_craft(name):
            flags.append("crafted_skeleton")                                     # 2. craft: kept, augments as listed
        return True, None, flags

    def owned_classes(self) -> dict:
        """``{(index, slot): (name, augs, flags)}`` of the owned items that can be worn, and ``rejected`` rows for the others."""
        if self._owned_cls is None:
            from .. import gear
            ok: dict = {}
            rejected: list = []
            for i, (name, augs) in enumerate(self.owned or ()):
                it = self.D.items.get(name)
                if it is None:
                    rejected.append({"item": name, "reason": "not in the item data"})
                    continue
                phys = gear._physical(it)
                reasons = []
                for slot in SLOTS:
                    if slot not in phys:
                        continue
                    good, why, flags = self._owned_check(slot, name, it)
                    if good:
                        ok[(i, slot)] = (name, augs, flags)
                    else:
                        reasons.append(why)
                if not any(k[0] == i for k in ok):
                    rejected.append({"item": name, "reason": reasons[0] if reasons else "fits no slot of the profile"})
            self._owned_cls = {"ok": ok, "rejected": rejected}
        return self._owned_cls

    def picks(self, slot: str) -> list[tuple[int, Pick, list[str]]]:
        """``(instance index, Pick, flags)`` of the owned instances wearable in ``slot`` (empty without ``owned``)."""
        if self.owned is None:
            return []
        return [(i, Pick(n, a), f) for (i, sl), (n, a, f) in sorted(self.owned_classes()["ok"].items()) if sl == slot]

    def wearable(self, slot: str) -> list[str]:
        """Items worn from the first level of the band (rule W): ``0 < min_level <= lo``. With ``owned``: the owned items judged by
        :data:`OWNED_POLICY`."""
        if self.owned is not None:
            return list(dict.fromkeys(p.item for _i, p, _f in self.picks(slot)))
        hit = self._wear.get(slot)
        if hit is None:
            idx = _slot_index(self.D).get(slot, ())
            out = []
            for name in idx:
                it = self.D.items[name]
                ml = int(it.get("min_level") or 0)
                if _is_craft(name) or not 0 < ml <= self.s.lo or not self._type_ok(slot, it):
                    continue
                if self._ok_common(name, it):
                    out.append(name)
            hit = self._wear[slot] = out
        return hit

    def swap_candidates(self, slot: str) -> list[str]:
        """Items with ``min_level`` in ``(lo, hi]``: annotation only, never scored in the set."""
        if self.s.lo == self.s.hi or self.owned is not None:
            return []
        out = []
        for name in _slot_index(self.D).get(slot, ()):
            it = self.D.items[name]
            ml = int(it.get("min_level") or 0)
            if not _is_craft(name) and self.s.lo < ml <= self.s.hi and self._type_ok(slot, it) and self._ok_common(name, it):
                out.append(name)
        return out

    def proxy(self, slot: str, name: str) -> float:
        s = self.s
        W = dict(_PW_COMMON, **_PW.get(s.ctx.group, {}))
        eff = s.piece(slot, Pick(name))[0]
        group = s.ctx.group
        val = _eff_proxy(eff, W, self.element if group in IMPLEMENT_GROUPS else None)
        it = self.D.items[name]
        w = it.get("weapon") or {}
        if slot in ("Weapon1", "Weapon2") and w.get("damage_dice") and _item_class(it) == "weapon" and group not in IMPLEMENT_GROUPS:
            d = w["damage_dice"]
            avg = (d.get("n", 1) * (d.get("s", 4) + 1) / 2.0 + d.get("bonus", 0)) * (w.get("w") or 1.0)
            crit = 1.0 + (w.get("crit_mult", 2) - 1) * (21 - w.get("crit_low", 20)) / 20.0
            val += 4.0 * avg * crit
        if it.get("set_bonuses"):
            val += 1.0
        return val

    def ranked(self, slot: str) -> list[str]:
        """Candidates by static proxy (desc, then name); forced inclusions are added by the caller."""
        hit = self.rank.get(slot)
        if hit is None:
            names = self.wearable(slot)
            scored = sorted(((-self.proxy(slot, n), n) for n in names))
            # dominance filter: same effect signature (buffs, set bonuses, weapon, armour block, augment slots) as a better-or-equal-ML item adds nothing
            seen: dict = {}
            keep = []
            for sc_, n in scored:
                it = self.D.items[n]
                # the buff target (ability / skill), its bonus type and value2 are effects too: +4 Str and +4 Dex gloves are not the same item
                sig = (tuple(sorted(((b.get("name") or ""), str(b.get("item")), str(b.get("bonus_type")), repr(b.get("value1")), repr(b.get("value2")))
                                    for b in it.get("buffs") or ())), tuple(it.get("set_bonuses") or ()),
                       (it.get("weapon") or {}).get("type"), json.dumps((it.get("weapon") or {}).get("damage_dice"), sort_keys=True),
                       # the armour block (base bonus, max Dex, penalties) and the augment slots are effects too: a better block or more slots is not "nothing"
                       json.dumps(it.get("armor") or {}, sort_keys=True), tuple(sorted(str(a.get("type")) for a in it.get("augment_slots") or ())),
                       # a sentience slot opens sentient filigrees and a minor artifact is capped at one worn: neither is "nothing"
                       bool(it.get("accepts_sentience")), bool(it.get("minor_artifact")))
                if sig in seen and not it.get("set_bonuses"):
                    continue
                seen[sig] = n
                keep.append(n)
            hit = self.rank[slot] = keep
        return hit

    def forced(self, slot: str) -> list[str]:
        """Names always screened: curated list (WP13), kit item, the two highest-ML wearable items."""
        out: list[str] = []
        s = self.s
        from .. import itemsources
        for row in itemsources.curated(s.ctx.engine, s.band):
            if row.get("slot") in (slot, slot.rstrip("12")) and row.get("item") in self.D.items:
                out.append(row["item"])
        kit = (s.ctx.ref_kit or {}).get("slots", {}).get(slot)
        if kit and kit["item"] in self.D.items:
            out.append(kit["item"])
        names = self.wearable(slot)
        top = sorted(names, key=lambda n: (-(self.D.items[n].get("min_level") or 0), -self.proxy(slot, n), n))[:2]
        out += top
        if slot in ("Weapon1", "Weapon2") and s.ctx.group not in IMPLEMENT_GROUPS and self.owned is None:
            # M4: the best REAL plain weapon of the type at lo (+14 at ML 26 for an axe) is always screened exactly: a named item with better dice
            # and a +5 enchantment used to win by the proxy alone and stay for 15 bands
            from .. import leveling_gear as lg
            off_spec = s.ctx.spec.get("off") or {}
            kind = s.ctx.spec.get("main") if slot == "Weapon1" else (off_spec.get("type") if off_spec.get("kind") == "weapon" else None)
            plain = lg.real_plain_weapon(kind, s.lo, self.D) if kind else None
            if plain is not None:
                out.append(plain["name"])
        return [n for n in dict.fromkeys(out) if n in set(names)]
