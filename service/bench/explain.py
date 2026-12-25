"""Why a source counts: the state of each effect of the sheet engine (counted, beaten and by what, inactive and why, not counted).

Reads the engine object after ``run``: its pool of effects, its breakdown rows and its context. Nothing is recomputed differently:
the stacking rule is the engine's own (highest only, by bonus type, for items, buffs, augments, filigrees and sets)."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from . import gearview, texts

ROOT = Path(__file__).resolve().parent.parent.parent


@lru_cache(maxsize=1)
def read_types() -> frozenset:
    """Effect types the model reads anywhere (quoted in the sheet, damage, spell, survival or proc code)."""
    found: set = set()
    engine = ROOT / "ddoengine"
    files = [p for d in ("stats", "damage", "spells") for p in (engine / d).glob("*.py")]
    files += [p for n in ("procs", "survival", "sustain", "actives", "ki") for p in (engine / f"{n}.py",) if p.is_file()]
    for f in files:
        found.update(re.findall(r'["\']([A-Z][A-Za-z0-9_]+)["\']', f.read_text(encoding="utf-8")))
    return frozenset(found)


class Explainer:
    """States of the effects of one finished sheet engine."""

    def __init__(self, engine):
        from ddoengine import effects as fx
        from ddoengine.stats.consts import HASTE_BUFFS
        self.fx, self.e = fx, engine
        self.haste = frozenset(HASTE_BUFFS)
        self.gear_slots = dict(getattr(engine.gear, "source_slots", {}) or {})
        for rows in engine.breakdowns.values():
            self._settle_ties(rows)
        self.entries = list(engine.pool.entries)
        self.by_key: dict = {}
        self.by_type: dict = {}
        self.by_source: dict = {}
        for entry in self.entries:
            self.by_key.setdefault((entry.source, entry.type, entry.bonus), []).append(entry)
            self.by_type.setdefault(entry.type, []).append(entry)
            for s in dict.fromkeys(entry.sources):
                self.by_source.setdefault(s, []).append(entry)
        self.seen: dict = {}            # (source, type, bonus, amount) -> breakdown row
        for rows in engine.breakdowns.values():
            for r in rows:
                if "list" in r:
                    key = (r["source"], r.get("type"), r["bonus"], r["amount"])
                    held = self.seen.get(key)
                    # one effect can feed two stats (attack and damage): beaten in one, it still counts through the other
                    if held is None or (r.get("applied") and not held.get("applied")):
                        self.seen[key] = r
        self._memo: dict = {}

    # ------------------------------------------------------------------ equal bonuses
    def _place(self, source: str) -> tuple:
        """Where a source comes in the fixed order that decides which of two equal bonuses is said to count: what is not worn
        first, then the slots in the order of ``gearview.SLOTS``, then the name. Never the order the gear was put together in. A Haste
        buff comes last: the attack speed of the sheet is read without it, so an equal bonus of the gear is the one that counts."""
        slot = self.gear_slots.get(source)
        if str(source).removeprefix("Buff: ") in self.haste:
            return (len(gearview.SLOTS), str(source))
        return (gearview.SLOTS.index(slot) if slot in gearview.SLOTS else -1, str(source))

    def _settle_ties(self, rows: list) -> None:
        """Among equal highest-only bonuses the engine keeps the one added last, and names as the winner over a smaller one
        whichever larger one it met first: both depend on how the gear text was written. Credit the first of :meth:`_place`
        instead and name it over every beaten row (same points, same total: only the credit moves)."""
        kinds: dict = {}
        for r in rows:
            if r.get("list") == "item" and (r.get("applied") or r.get("dominated_by")):          # an inactive row has neither
                kinds.setdefault((r.get("type"), r.get("bonus"), bool(r.get("percent"))), []).append(r)
        for group in kinds.values():
            won = [r for r in group if r.get("applied")]
            if len(group) < 2 or len(won) != 1:          # several kept: they raise different things, leave them as they are
                continue
            old = won[0]
            new = min((r for r in group if r.get("amount") == old.get("amount")), key=lambda r: self._place(r["source"]))
            if old is not new:
                new["applied"], new["points"], new["dominated_by"] = True, old.get("points"), None
                old["applied"], old["points"] = False, 0.0
            for r in group:
                if r is not new:
                    r["dominated_by"] = new["source"]

    # ------------------------------------------------------------------ one entry
    def _with_slot(self, entry, call):
        ctx = self.e.ctx
        previous = ctx.current_slot
        ctx.current_slot = entry.slot
        try:
            return call()
        finally:
            ctx.current_slot = previous

    def amount(self, entry) -> float:
        """Amount of one entry as the sheet reads it."""
        return self._with_slot(entry, lambda: float(self.fx.amount(entry.effect, self.e.ctx, entry.stacks)))

    def active(self, entry) -> bool:
        """True when the requirements of the entry are met."""
        return not entry.reqs or self._with_slot(entry, lambda: self.fx.reqs_met(entry.reqs, self.e.ctx))

    def why(self, entry) -> str:
        """What an inactive entry needs, in words."""
        def missing():
            met = lambda r: self.fx.requirement_met(r, self.e.ctx)          # noqa: E731
            reqs, out = entry.reqs or {}, []
            out += ["needs " + texts.requirement_text(r) for r in reqs.get("all") or () if not met(r)]
            for group in reqs.get("one_of") or ():
                if group and not any(met(r) for r in group):
                    out.append("needs " + " or ".join(dict.fromkeys(texts.requirement_text(r) for r in group)))
            for group in reqs.get("none_of") or ():
                out += ["does not work with " + texts.requirement_text(r) for r in group if met(r)]
            return "; ".join(dict.fromkeys(out))
        return self._with_slot(entry, missing) or "its condition is not met"

    def _winner(self, entry, amount: float) -> str:
        """The source that beats ``entry`` under the highest-only rule, or ''."""
        if entry.list_name != "item" or self.fx.bonus_mode(entry.bonus, self.e.ctx) != "highest":
            return ""
        mine = set(entry.effect.get("items") or ())
        order = self.entries.index(entry)
        best = None
        for other in self.by_type.get(entry.type, ()):
            if other is entry or other.list_name != "item" or other.bonus != entry.bonus or other.percent != entry.percent \
                    or other.effect.get("value") != entry.effect.get("value"):
                continue
            theirs = set(other.effect.get("items") or ())
            if mine != theirs and not (mine & theirs) and "All" not in mine | theirs:
                continue
            if not self.active(other):
                continue
            size = abs(self.amount(other))
            if size > abs(amount) or (size == abs(amount) and (self._place(other.source), order) < (self._place(entry.source), self.entries.index(other))):
                if best is None or size > best[0] or (size == best[0] and self._place(other.source) < self._place(best[1].source)):
                    best = (size, other)
        return self.name_of(best[1].source) if best else ""

    def name_of(self, source: str) -> str:
        """A source as a player reads it: the augment, item, feat or set name, with its item for an augment."""
        parts = self.augment_parts(source)
        if parts:
            return f"{parts[2]} (on {parts[0]})"
        return texts.source_name(source)[1].strip()

    def is_augment(self, source: str) -> bool:
        """True for the label of an augment socketed in a worn item."""
        return self.augment_parts(source) is not None

    def augment_parts(self, source: str) -> tuple | None:
        """``(item, socket, augment)`` of an augment's label, or None for any other label. Items ("Prototype I: Siren Test"), sockets
        ("Nearly Complete: Ability Score (Legendary)") and augments ("Scale: +15 Strength") may all hold a colon: the item is the one worn
        in the label's slot, the augment the longest ending that is an augment of the game data."""
        source = str(source)
        slot = self.gear_slots.get(source)
        item = str((self.e.gear.slots.get(slot) or {}).get("item") or "") if slot else ""
        head = f"Item: {item}: "
        if not item or not source.startswith(head):
            return None
        from ddoengine import cache
        known = cache.load().augments
        words = source[len(head):].rstrip().split(": ")
        cut = next((i for i in range(1, len(words)) if ": ".join(words[i:]) in known), 1)
        return item, ": ".join(words[:cut]), ": ".join(words[cut:])

    def state(self, entry) -> dict:
        """``{"state", "by", "why", "amount"}`` of one entry (not memo of stacks: one fused entry has one state)."""
        hit = self._memo.get(id(entry))
        if hit is not None:
            return hit
        amount = self.amount(entry)
        row = self.seen.get((entry.source, entry.type, entry.bonus, amount))
        if not self.active(entry):
            out = {"state": "inactive", "by": "", "why": self.why(entry)}
        elif row is not None and row.get("dominated_by"):
            out = {"state": "beaten", "by": self.name_of(row["dominated_by"]), "why": ""}
        elif row is not None and row.get("applied"):
            out = {"state": "counted", "by": "", "why": ""}
        else:
            by = self._winner(entry, amount)
            if by:
                out = {"state": "beaten", "by": by, "why": ""}
            elif entry.type not in read_types():
                out = {"state": "not_counted", "by": "", "why": ""}
            else:
                out = {"state": "counted", "by": "", "why": ""}
        out["amount"] = amount
        self._memo[id(entry)] = out
        return out

    # ------------------------------------------------------------------ lines of one source
    def lines(self, source: str) -> list:
        """Readable effect lines of one source label (an item, an augment, a filigree or a set tier)."""
        groups: dict = {}
        for entry in self.by_source.get(source, ()):
            st = self.state(entry)
            eff = entry.effect
            value = eff.get("value") if isinstance(eff.get("value"), str) else None
            key = (entry.bonus, st["amount"], st["state"], st["by"], st["why"], bool(entry.percent), value)
            g = groups.setdefault(key, {"types": [], "items": []})
            if entry.type not in g["types"]:
                g["types"].append(entry.type)
            g["items"] += [i for i in eff.get("items") or () if i not in g["items"]]
        out = []
        for (bonus, amount, state, by, why, percent, value), g in groups.items():
            text = texts.effect_text(g["types"], bonus, amount, g["items"], percent, value)
            if why:
                text = f"{text} ({why})"
            out.append({"text": text, "state": state, "by": by, "stat": stat_key(g["types"][0], g["items"])})
        return out


_STAT_OF_TYPE = {"MeleePower": "melee_power", "RangedPower": "ranged_power", "Doublestrike": "doublestrike", "Doubleshot": "doubleshot",
                 "PRR": "prr", "MRR": "mrr", "Hitpoints": "hp", "FalseLife": "hp", "ACBonus": "ac", "DodgeBonus": "dodge",
                 "Fortification": "fortification", "FortificationBypass": "fort_bypass", "Seeker": "seeker", "SpellPoints": "sp",
                 "UniversalSpellPower": "universal_spell_power", "SneakAttackDice": "sneak_dice", "SneakAttackDamage": "sneak_damage",
                 "ImbueDice": "imbue_dice", "Strikethrough": "strikethrough", "HelplessDamage": "helpless_damage",
                 "SpellPenetrationBonus": "spell_penetration", "AttackBonus": "attack_bonus", "Weapon_Attack": "attack_bonus",
                 "Weapon_Damage": "damage_bonus", "DamageBonus": "damage_bonus"}


def stat_key(effect_type: str, items) -> str:
    """The key of ``stats`` an effect feeds, or '' when it feeds none that the answer lists."""
    first = next((i for i in items or () if i != "All"), "")
    if effect_type == "AbilityBonus":
        return first[:3].lower()
    if effect_type == "SpellPower":
        return f"spell_power.{first}" if first else "universal_spell_power"
    if effect_type == "SpellLore":
        return f"spell_crit.{first}" if first else ""
    if effect_type == "SpellCriticalDamage":
        return f"spell_crit_damage.{first}" if first else ""
    if effect_type == "SpellDC":
        return f"spell_dc.{first}" if first else ""
    if effect_type == "SaveBonus":
        return {"Fortitude": "save_fort", "Reflex": "save_ref", "Will": "save_will"}.get(first, "")
    if effect_type == "SkillBonus":
        return f"skill.{first}" if first else ""
    return _STAT_OF_TYPE.get(effect_type, "")
