"""Defence values: AC, saves, and the defence exports read by survival / damage.

Mixin of ``engine._Engine``: methods use ``self`` state defined in ``base``."""
from __future__ import annotations

import math

from .. import effects as fx
from .consts import SAVES
from .helpers import _item_in, _item_only, _pct, _row

# [E] same nine elements as survival.ELEMENTS (duplicated: no engine-module import is added), 2026-12-16
ELEMENTS = ("Fire", "Cold", "Electric", "Acid", "Sonic", "Force", "Light", "Negative", "Poison")


def _save_item_in(name):
    """Predicate on an Effect: ``name`` or ``All`` in ``Item``, and an EMPTY ``Item`` counts as every save (the Stolen Necklace augments
    "Resistance +5 / +9" carry no Item and read "bonus to Fortitude, Reflex, and Will Saving Throws"; 6 cache entries) [E, 2026-12-16]."""
    base = _item_in(name)

    def affects(effect: dict) -> bool:
        return not effect.get("items") or base(effect)
    return affects


class DefenseMixin:
    """Defence values: AC, saves, and the defence exports read by survival / damage."""

    # ----- défense
    def compute_defense(self, v: dict) -> None:
        """PRR, MRR (+ plafond), esquive, Dex max, CA, Fortification et assimilés [E] §5.4-5.6."""
        ctx, st = self.ctx, self.ctx.stances
        v["prr"] = self.total({"PRR"}, key="prr").total
        v["mrr"] = self.total({"MRR"}, key="mrr").total
        no_cap = "Cloth Armor" not in st and "Light Armor" not in st
        if no_cap:
            v["mrr_cap"] = None
            v["mrr_eff"] = v["mrr"]
        else:
            v["mrr_cap"] = self.total({"MRRCap"}, key="mrr_cap").total
            v["mrr_eff"] = min(v["mrr"], v["mrr_cap"])
        v["max_dex_bonus"] = mdb = self.total({"MaxDexBonus"}, key="max_dex_bonus").total
        tower = self.total({"MaxDexBonusTowerShield"}).total if "Tower Shield" in st else None
        v["dodge"] = dodge = self.total({"DodgeBonus"}, key="dodge").total
        v["dodge_cap"] = cap = self.total({"DodgeCapBonus"}, key="dodge_cap").total
        # [E] quirk du Builder (§5.5, §8.6) : la Dex max d'armure (un nombre) est comparée à l'esquive en %.
        # Hors fidélité (BUILDER_FIDELITY faux), seul le plafond d'esquive (et celui du bouclier tour) limite.
        # [C] S9: outside the Builder reading the Max-Dex clamp still applies in the engine profiles (PARAMS["dodge_maxdex_cap"], wiki Dodge_bonus)
        armor_mdb = mdb if ("Cloth Armor" not in st and (fx.fidelity(ctx) or self.p("dodge_maxdex_cap"))) else math.inf
        limit = min(cap, armor_mdb, tower if tower is not None else math.inf)
        v["dodge_eff"] = max(0.0, min(dodge, limit))
        self.compute_ac(v, mdb, tower)
        v["fortification"] = self.total({"Fortification"}, key="fortification").total
        v["fort_bypass"] = self.total({"FortificationBypass"}, key="fort_bypass").total
        v["concealment"] = self._highest_only({"Displacement"}, "concealment")
        v["incorporeality"] = self._highest_only({"Incorporeality"}, "incorporeality")
        for stat in ("prr", "mrr", "mrr_cap", "mrr_eff", "dodge", "dodge_cap", "dodge_eff", "max_dex_bonus",
                     "fortification", "fort_bypass", "concealment", "incorporeality"):
            self.mark(stat, "E")

    def _highest_only(self, types: set, key: str) -> float:
        """Miss-chance stacking: only the highest applied source counts, whatever its bonus type.

        # [E] "Concealment effects don't stack. Only the highest percentage effect applies." and "Like Concealment, effects from
        # Incorporeality don't stack. Only the higher effect percentage applies." (Book of Syncletica, Dodge, Concealment and
        # Incorporeality, https://sites.google.com/view/ddobookofsyncletica/the-adept/dodge-concealment-and-incorporeality);
        # "Multiple concealment bonuses do not stack with each other" (https://www.ddocompendium.com/w/Concealment), 2026-12-08.
        The Builder sums Racial / Destiny / Stacking / feat-list rows; the game does not (loop 27). Dodge is NOT concerned."""
        bd = self.total(types, key=key)
        rows = [c for c in bd.contributions if c["applied"]]
        # [M] 'Stacking' rows (Twilight's Cloak / Night Revels' Gifts set bonuses: "+5% increased chance for miss with Displacement") are
        # the one bonus type whose name says it adds: kept on top of the highest source, 2026-12-08
        # [M] percent rows (Wild Shape: Hive Master, Racial Displacement 50 % of the base) are not a miss chance of their own: Pool.total
        # already turned them into points of the base, kept as is and added on top, as before the fix; build 242d6d1f measured unchanged with the Hive Master stance, 2026-12-08
        base_rows = [c for c in rows if c["bonus"] != "Stacking" and not c.get("percent")]
        best = max((c["amount"] for c in base_rows), default=0.0)
        winner = next((c for c in base_rows if c["amount"] == best), None)
        for c in base_rows:       # keep the first row at the maximum, mark the others as dominated in the breakdown
            if c is winner:
                continue
            c["applied"], c["points"] = False, 0.0
            c["reason"] = "dominated (miss chances: highest only)"
            c["dominated_by"] = winner.get("display") or winner.get("source")
        return best + sum(c["amount"] for c in rows if c["bonus"] == "Stacking") \
            + sum(c["points"] for c in rows if c.get("percent"))

    def compute_ac(self, v: dict, mdb: float, tower) -> None:
        """AC = bonus + capped Dex + armour/shield % + natural armour, then ACPercent [E] section 5.5."""
        ctx = self.ctx
        bonus = self.total({"ACBonus", "EnchantArmor"}, key="ac_bonus")
        dex = self.mod("Dexterity")
        cap_dex = min(mdb, tower if tower is not None else math.inf)
        dex_bonus = min(dex, cap_dex) if dex > 0 else dex
        natural = self.total({"NaturalArmor"}, key="ac_natural").total
        applied = [c for c in bonus.contributions if c["applied"]]

        def by(b):
            return sum(c["amount"] for c in applied if c["bonus"] == b)
        armor_pct = self.total({"ArmorACBonus"}).total
        shield_pct = self.total({"ACBonusShield"}).total
        armor_extra = _pct(by("Armor") + by("Armor Enhancement"), armor_pct) if armor_pct else 0
        shield_extra = _pct(by("Shield"), shield_pct) if (shield_pct and "Shield" in ctx.stances) else 0
        shield_ench = 0
        if self.p("ac_shield_enchant") and self.gear.shield:
            shield_ench = int(self.total({"ShieldEnchantment"}, key="ac_shield_enchant").total)      # [D] S11
        base = bonus.total + dex_bonus + armor_extra + shield_extra + natural + shield_ench
        pct_bd = self.total({"ACPercent"}, key="ac_percent")
        ac_pct = pct_bd.total
        # [E] BreakdownItemAC.cpp:158-169 adds ONE percent effect "Total AC % Bonus" whose value is the total of the
        # Breakdown_TotalACPercent breakdown (BreakdownsPane.cpp:863-871, a BreakdownItemSimple that sums its
        # ACPercent effects as plain numbers: none of the 50 ACPercent effects in the data carries the <Percent/>
        # flag). BreakdownItem.cpp:449-470 (DoPercentageEffects) then rounds that single amount once:
        # int(base * total% / 100 + 0.5). (Wave 2 rounded each ACPercent effect separately: a misreading, since
        # the per-effect loop runs over the one aggregated effect.)
        pct_amount = _pct(base, ac_pct)
        v["ac"] = base + pct_amount
        rows = list(bonus.contributions) + [_row(f"Dex bonus (mod {dex}, cap {cap_dex:g})", dex_bonus),
                                            _row("Armor % bonus", armor_extra), _row("Shield % bonus", shield_extra),
                                            _row("Natural armor", natural, "Natural Armor")]
        if shield_ench:
            rows += [_row("Shield enchantment (PARAMS ac_shield_enchant)", shield_ench, "Shield Enhancement")]
        rows += [_row(f"ACPercent +{ac_pct:g}%", pct_amount, "Percent", percent=True)]
        self.breakdowns["ac"] = rows
        # [D] S11: the AC rule is the Builder's, but the sheet sits 20 % under the declared values (audit-stats-sheet 3): level D until
        # the character-sheet captures (collection C0) say which source is missing
        self.mark("ac", "D")

    # ----- sauvegardes
    def compute_saves(self, v: dict) -> None:
        """Vigueur/Réflexes/Volonté : classes + caractéristique + grâce divine + effets - niveaux négatifs [E] §5.9."""
        neg = self.total({"NegativeLevel"}).total
        for key, name, short, ability in SAVES:
            cls_part = 0
            for cls, n in self.ctx.class_levels.items():
                kind = (self.class_info(cls).get("saves") or {}).get(short)
                if kind == "type1" and n:
                    cls_part += n // 3
                elif kind == "type2" and n:
                    cls_part += 2 + n // 2
            bd = self.total({"SaveBonus"}, _save_item_in(name), key=key)
            holy = max(self.ctx.class_levels.get("Paladin", 0), self.ctx.class_levels.get("Sacred Fist", 0))
            cha = self.mod("Charisma")
            # the real Divine Grace comes with Paladin / Sacred Fist level 2: at level 1 only the feat itself (owned) opens it, not the
            # dilettante's marker effect (engine loop 130)
            real = holy >= 2 or bool(self.ctx.feats.get("Divine Grace"))
            grace = min(cha, 2 + 3 * holy) if (holy and real and cha > 0 and self._has_active("DivineGrace")) else 0
            if cha > 0 and self.ctx.feats.get("Half-Elf Dilettante: Paladin") and self._has_active("DivineGrace"):
                # Lesser Divine Grace of the Half-Elf dilettante: up to 2 points of Cha (3 with Improved Dilettante), no Paladin level
                # needed and no stacking with a real Divine Grace, so the larger one counts (engine loop 97)
                # each trained tier (I, II, III) adds one point: cap 2 / 3 / 4 / 5 (engine loop 130)
                tiers = sum(1 for key, r in self.ctx.enhancements.items() if r > 0 and "Improved Dilettante: Paladin" in key)
                grace = max(grace, min(cha, 2 + min(tiers, 3)))
            abil, abil_name = self._save_ability(name, ability)
            v[key] = cls_part + abil + grace + bd.total - neg
            self.breakdowns[key] = [_row(f"Class {name}", cls_part), _row(f"{abil_name} mod", abil),
                                    _row("Divine grace", grace), _row("Negative levels", -neg)] + bd.contributions
            self.mark(key, "E")

    def _has_active(self, effect_type: str) -> bool:
        """Au moins un effet de ce type dont les requirements sont remplis (marqueur sans montant, ex. ``DivineGrace``)."""
        return any(fx.reqs_met(e.effect.get("reqs"), self.ctx) for e in self.pool.select({effect_type}))

    def _save_ability(self, save: str, default: str) -> tuple[float, str]:
        """Modificateur de caractéristique d'une sauvegarde : le plus grand de la caractéristique d'origine et de
        celles accordées par ``SaveBonusAbility`` (Item = [caractéristique, sauvegarde]) [E] §5.0."""
        best, name = self.mod(default), default
        for e in self.pool.select({"SaveBonusAbility"}):
            items = e.effect.get("items") or ()
            if len(items) < 2 or items[1] != save or not fx.reqs_met(e.effect.get("reqs"), self.ctx):
                continue
            cand = fx.ability_name(items[0]) or items[0]
            if cand in self.ctx.abilities_total and self.mod(cand) > best:
                best, name = self.mod(cand), cand
        return best, name

    # ----- S7, S9, S11: defensive exports
    def compute_defense_exports(self, v: dict) -> None:
        feats = self.ctx.feats
        armor, shield = v.get("armor_type"), v.get("shield_type")
        # a Docent body feat gives the Heavy / Medium Armor stance while armor_type reads "docent" (engine loop 130)
        blocked = (armor in ("medium", "heavy") or shield in ("large", "tower")
                   or bool({"Medium Armor", "Heavy Armor"} & set(self.ctx.stances)))
        has_ev = bool(feats.get("Evasion") or feats.get("Improved Evasion"))
        v["evasion"] = bool(has_ev and not blocked)
        v["evasion_blocked"] = bool(has_ev and blocked)
        by_save = {}
        for name in ("Fortitude", "Reflex", "Will"):
            by_save[name] = bool(self.total({"SaveNoFailOn1"}, _item_in(name)).total > 0)
        if feats.get("Improved Evasion"):
            by_save["Reflex"] = True                 # wiki WK-EVA: Improved Evasion removes the natural-1 failure of Reflex saves
        v["no_nat1_fail_by_save"] = by_save
        v["no_nat1_fail"] = bool(by_save["Reflex"])
        names = set()
        for e in self.pool.select({"EnergyResistance", "EnergyAbsorbance"}):
            names |= {i for i in e.effect.get("items") or () if i != "All"}
        if any("All" in (e.effect.get("items") or ()) for e in self.pool.select({"EnergyResistance", "EnergyAbsorbance"})):
            names |= set(ELEMENTS)     # an Item "All" reaches every element, not only those another effect names (engine loop 86)
        res, ab = {}, {}
        for el in sorted(names):
            r = self.total({"EnergyResistance"}, _item_in(el)).total
            a = self.total({"EnergyAbsorbance"}, _item_in(el)).total
            if r:
                res[el] = float(r)
            if a:
                ab[el] = float(a)
        v["energy_res"], v["energy_abs"] = res, ab
        kinds = set()
        for e in self.pool.select({"DR"}):
            kinds |= {i for i in e.effect.get("items") or () if i != "%"}
        v["dr_flat"] = {k: float(t) for k in sorted(kinds) if (t := self.total({"DR"}, _item_in(k)).total)}
        v["dr_pct"] = float(self.total({"DR"}, _item_only("%")).total)
        v["unconscious_range"] = float(max(0.0, -self.total({"UnconsciousRange"}, key="unconscious_range").total))
        if feats.get("Improved Uncanny Dodge"):
            temp = float(self.p("improved_uncanny_dodge_pct"))
        elif feats.get("Uncanny Dodge"):
            temp = float(self.p("uncanny_dodge_pct"))
        else:
            temp = 0.0
        # survival.py already reads ``dodge_temp`` and adds it at FULL uptime: exporting the amount unconditionally would silently move every
        # round-6 verdict (measured: test_score held-out false positives 1 -> 2). The amount is therefore always in ``dodge_temp_available``
        # and in ``dodge_temp`` only when the scenario assumes an uptime (``temp_dodge_uptime`` > 0, WP2 key). Only the Round 7 consumer
        # (``survival.read_inputs_r7``) multiplies it by that uptime (design E2); the legacy ``read_inputs`` path adds the whole amount as soon
        # as the uptime is > 0 (deliberate, kept for the round-6 verdicts), and a scenario without uptime reads 0 exactly as before.
        v["dodge_temp_available"] = temp
        v["dodge_temp"] = temp if float(self.sc.get("temp_dodge_uptime", 0.0) or 0.0) > 0 else 0.0
        v["temp_hp_static"] = float(self.total({"TemporaryHitpoints", "TempHitpoints"}).total)
        v["movement_speed_pct"] = float(self.total({"MovementSpeed"}, key="movement_speed_pct").total)
        v["prr_raw"] = float(v["prr"])
        for key in ("evasion", "evasion_blocked", "no_nat1_fail", "no_nat1_fail_by_save", "energy_res", "energy_abs", "dr_flat", "dr_pct",
                    "unconscious_range", "dodge_temp", "dodge_temp_available", "movement_speed_pct", "prr_raw"):
            self.mark(key, "E" if key not in ("dodge_temp",) else "E")
        self.mark("temp_hp_static", "D")      # no XML effect type carries static temporary HP (0 of 210 types): text-only on items
