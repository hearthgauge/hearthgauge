"""Utility and sustain exports: owned texts, taunt sources, wielded buffs.

Mixin of ``engine._Engine``: methods use ``self`` state defined in ``base``."""
from __future__ import annotations

import re

_TAUNT_RX = re.compile(r"\btaunt|\bprovok|\baggro\b|forces? (?:nearby )?(?:enemies|monsters|targets?) to attack you", re.I)
_TAUNT_MEMO: dict = {}


def _taunt_of(text: str):
    """``(taunts?, skill)`` of a game text: a pure function of the text, memoised by it (engine loop 13; a compute reads the same few
    hundred texts every time)."""
    hit = _TAUNT_MEMO.get(text)
    if hit is None:
        taunts = bool(_TAUNT_RX.search(text))
        skill = next((s for s in ("Intimidate", "Diplomacy", "Bluff") if s.lower() in text.lower()), None) if taunts else None
        if len(_TAUNT_MEMO) >= 65536:
            _TAUNT_MEMO.clear()
        hit = _TAUNT_MEMO[text] = (taunts, skill)
    return hit


class ExportsMixin:
    """Utility and sustain exports: owned texts, taunt sources, wielded buffs."""

    # ----- S13: utility exports
    def compute_utility_exports(self, v: dict) -> None:
        v["skill_totals"] = {s: int(round(t)) for s, t in v["skills"].items()}
        v["threat"] = {k: float(self.total({t}, key=f"threat.{k}").total)
                       for k, t in (("melee", "ThreatBonusMelee"), ("ranged", "ThreatBonusRanged"), ("spell", "ThreatBonusSpell"))}
        v["taunt_sources"] = self.taunt_sources()
        self.mark("skill_totals", "D")
        self.mark("threat", "M")
        self.mark("taunt_sources", "D")

    def _owned_texts(self):
        """``(kind, name, description)`` of the owned feats, bought enhancement items and their selections."""
        for name in self.feat_count:
            f = self.feat_of(name) or {}
            yield "feat", name, f.get("description") or ""
        for (tree, item_name, sel), ranks in self.ctx.enhancements.items():
            it = self.tree_item_index(tree).get(item_name)
            if it is None:
                continue
            if sel:
                s = next((x for x in it.get("selections") or () if x.get("name") == sel), None)
                yield "enhancement", f"{item_name}: {sel}", (s or {}).get("description") or it.get("description") or ""
            else:
                yield "enhancement", item_name, it.get("description") or ""

    def taunt_sources(self) -> list:
        """Owned abilities whose game text taunts or provokes (``[{"name", "kind", "skill"}]``) [D, text match]."""
        out, seen = [], set()
        for kind, name, text in self._owned_texts():
            if name in seen:
                continue
            taunts, skill = _taunt_of(text or "")
            if not taunts:
                continue
            seen.add(name)
            out.append({"name": name, "kind": kind, "skill": skill})
        return out

    # ----- S14: sustain exports
    def _wielded_buff_names(self, slot: str) -> list:
        ent = (self.gear.slots or {}).get(slot) or {}
        return [b.get("name") for b in ((ent.get("data") or {}).get("buffs") or ()) if b.get("name")]

    def compute_sustain_exports(self, v: dict) -> None:
        """``lifesteal_pct`` (+ ``lifesteal_hp_per_hit``), ``hp_regen_hps``, ``incoming_healing_amp``, ``healing_amp_by_school`` [S14]."""
        table = self.p("vampirism_hp_per_hit")
        per_hit = {}
        for hand, slot in (("main", "Weapon1"), ("off", "Weapon2")):
            per_hit[hand] = float(max([table.get(n, 0.0) for n in self._wielded_buff_names(slot)] or [0.0]))
        v["lifesteal_hp_per_hit"] = per_hit
        refs = {}          # per hand: a missing main-hand block must not shift the off-hand reference onto the main hand
        for hand, block in (("main", v.get("weapon_main")), ("off", v.get("weapon_off"))):
            refs[hand] = (max(1.0, (block["dice_n"] * (block["dice_s"] + 1) / 2.0 + block["dice_bonus"]) * float(block.get("w") or 1.0)
                              + block["damage_bonus_flat"]) if block else None)
        pct = 0.0
        for hand in ("main", "off"):
            hit, ref = per_hit[hand], refs[hand]
            if hit and ref:
                pct = max(pct, 100.0 * hit / ref)
        v["lifesteal_pct"] = pct       # [D] flat hp per hit as a percent of the unscaled average hit of the same weapon
        regen = 0.0
        fixed = self.p("regeneration_hps")
        tier = {"Regeneration": fixed["Regeneration"], "Lesser Regeneration": self.p("regeneration_lesser_hps"),
                "Improved Regeneration": self.p("regeneration_improved_hps"), "Greater Regeneration": self.p("regeneration_greater_hps")}
        item_regen, other = 0.0, set()
        for slot in (self.gear.slots or {}):
            for n in self._wielded_buff_names(slot):
                if n in tier:
                    item_regen = max(item_regen, tier[n])           # the Regeneration tiers do not stack with each other [D]
                elif n in fixed:
                    other.add(n)                                    # other regeneration enchantments count once per name [D]
        regen += item_regen + sum(fixed[n] for n in other)
        regen += max(0.0, float(self.total({"Regeneration"}, key="regeneration").total)) / float(self.p("regeneration_effect_period_s"))
        v["hp_regen_hps"] = regen
        v["incoming_healing_amp"] = 0.0
        v["healing_amp_by_school"] = {"Positive": float(v["healing_amp"]), "Negative": float(v["negative_healing_amp"]),
                                      "Repair": float(v["repair_amp"])}
        self.mark("lifesteal_pct", "D")
        self.mark("lifesteal_hp_per_hit", "E")
        self.mark("hp_regen_hps", "D")
        self.mark("incoming_healing_amp", "D")       # no source in the data: healing_amp only raises the healing you cast
        self.mark("healing_amp_by_school", "E")
