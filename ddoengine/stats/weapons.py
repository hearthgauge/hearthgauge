"""Offence: power / doublestrike values, weapon blocks, damage riders, round-7 numbers, alacrity and crit exports.

Mixin of ``engine._Engine``: methods use ``self`` state defined in ``base``."""
from __future__ import annotations

from .. import effects as fx
from .consts import (
    ALACRITY_BUCKETS,
    ALACRITY_GENERIC,
    STYLE_STANCES,
    SWF_ALACRITY_FEATS,
    WEAPON_ATTACK_TYPES,
    WEAPON_DAMAGE_TYPES,
)
from .helpers import _ability_list, _items_match, _keen_base_range, _row


_ITEM_ALIASES = {"Bow": "Bows", "Hand Axe": "Handaxe"}


class WeaponsMixin:
    """Offence: power / doublestrike values, weapon blocks, damage riders, round-7 numbers, alacrity and crit exports."""

    # ----- attaque : puissances, doublestrike, sneak...
    def compute_offense(self, v: dict) -> None:
        """Puissance, Doublestrike/shot, Strikethrough, sneak, imbue, alacrité, dégâts d'immobilisation."""
        # Strikethrough d'abord : HalfStrikethrough (Lock In...) en dépend dans les puissances [E] §2.2
        v["strikethrough"] = self.total({"Strikethrough"}, key="strikethrough").total
        self.ctx.strikethrough = v["strikethrough"]
        if self._values_run:                      # the last write of the context in ``compute_values`` (engine loop 44, see there)
            self._row_memo, self._skill_memo = {}, {}
        v["melee_power"] = self.total({"MeleePower"}, key="melee_power").total
        v["ranged_power"] = self.total({"RangedPower"}, key="ranged_power").total
        v["doublestrike"] = ds = self.total({"Doublestrike"}, key="doublestrike").total
        v["doubleshot"] = self.total({"Doubleshot"}, key="doubleshot").total
        perfect = bool(self.ctx.feats.get("Perfect Two Weapon Fighting"))
        v["offhand_doublestrike"] = ds * (0.65 if perfect else 0.5) + self.total({"DoublestrikeOffhand"}).total
        v["sneak_dice"] = self.total({"SneakAttackDice"}, key="sneak_dice").total
        v["sneak_damage"] = self.total({"SneakAttackDamage"}, key="sneak_damage").total
        v["sneak_range"] = self.total({"SneakAttackRange"}, key="sneak_range").total   # metres added to the ranged sneak cut-off
        v["imbue_dice"] = self.total({"ImbueDice"}, key="imbue_dice").total
        v["alacrity"] = self.total({"Weapon_Alacrity"}, _items_match({"All"}), key="alacrity").total
        v["helpless_damage"] = self.total({"HelplessDamage"}, key="helpless_damage").total
        for stat in ("melee_power", "ranged_power", "doublestrike", "doubleshot", "offhand_doublestrike", "strikethrough",
                     "sneak_dice", "sneak_damage", "sneak_range", "imbue_dice", "helpless_damage"):
            self.mark(stat, "E")
        self.mark("alacrity", "M")

    # ----- armes
    def style(self) -> str | None:
        """Style de combat d'après les stances automatiques."""
        for stance, label in STYLE_STANCES:
            if stance in self.ctx.stances:
                return label
        return None

    def compute_weapons(self, v: dict) -> None:
        """Blocs ``weapon_main`` / ``weapon_off`` (composantes d'arme, pas de DPS) [E/M] §5.11."""
        v["weapon_main"] = self._weapon_block(self.gear.weapon_main, 1)
        v["weapon_off"] = self._weapon_block(self.gear.weapon_off, 2)
        self.mark("weapon_main", "M")
        self.mark("weapon_off", "M")
        self.compute_damage_riders(v)

    def compute_damage_riders(self, v: dict) -> None:
        """Keys damage.py reads with a default of 0 / 1: ``seeker``, ``pct_phys``, ``offhand_chance`` (new, wave 5).

        * ``seeker`` (flat, added to the base damage of a CRITICAL hit before the multiplier): effects ``Weapon_AttackAndDamageCritical``
          (the Seeker item enchantment, Dragon Lord / Kensei... enhancements) plus ``Weapon_DamageCritical`` (Seeker augments, Thief-Acrobat,
          Dragon Disciple, Dreadnought; a separate total, so each effect type stacks by its own bonus types) plus the crit-only class riders
          ``WeaponDamageBonusCriticalClass`` that affect the main-hand weapon. Source: ddo-builds ``breakdowns.ts:148-175`` (breakdownSeeker
          = type ``Weapon_AttackAndDamageCritical``) and ``meleeCalc.ts:413, 483`` (``seeker = engine.seeker + klass.critDamageRider``);
          ItemBuffs.xml "Seeker": "bonus to critical hit damage (before multipliers are applied)" [E text, M sum].
        * ``pct_phys`` (percent, separate multiplier ``1 + pct/100`` on the scaled weapon damage): effects ``Weapon_Damage`` /
          ``Weapon_AttackAndDamage`` carrying the ``<Percent/>`` flag that apply to the main-hand weapon and are active (Primal Force rank 3,
          FuryOfTheWild.tree.xml:957-1000: "+2% Epic Damage bonus to all physical attacks", only while the Two Weapon Fighting or an animal
          stance is on). Source: ddo-builds ``meleeCalc.ts:65-67`` (physDamagePct, ``x(1 + pct/100)``). Same-bonus-type percents do not stack:
          only the highest per bonus type is kept (level M). NOTE: ``damage_bonus`` of the weapon block already contains the Builder's own
          rounding of the percent effect (``int(base * pct / 100 + 0.5)`` points, effects.Pool.total, BreakdownItem.cpp:449-470), a
          difference of at most 1-2 points of damage; a consumer that applies ``pct_phys`` is double counting that sliver (D, < 0.5 % DPS).
        * ``offhand_chance`` (fraction 0..1): sum of ``OffHandAttackBonus`` (Feats.xml: 20 standard + 20 each for Two Weapon Fighting,
          Improved and Greater, then enhancements/destinies), capped at 100 % (wiki Two_weapon_fighting: more has no benefit). Same number as
          ``damage.build_offhand_chance`` (which re-runs this engine); exported so the sheet-only path reads it too. ``None`` for no off-hand
          weapon block would be misleading, so it is always a number (level E for the sum, M for the cap).
        """
        wm = self.gear.weapon_main
        aff = self._weapon_affects(wm, 1) if wm else _items_match({"All", "Melee"})   # no weapon: bare hands are melee, no class or type
        seeker = self.total({"Weapon_AttackAndDamageCritical", "WeaponDamageBonusCriticalClass"}, aff, key="seeker").total
        # [M] Weapon_DamageCritical (Seeker augments, Thief-Acrobat, Dragon Disciple, Dreadnought) is the same "critical hit damage before
        # multipliers" as the Seeker item, 2026-12-16; its own total so bonus-type stacking applies inside each effect type.
        seek_dc = self.total({"Weapon_DamageCritical"}, aff, key="seeker_dc").total
        v["seeker"] = max(0.0, float(seeker) + float(seek_dc))
        pct = self.total(WEAPON_DAMAGE_TYPES, aff)
        by_bonus: dict = {}
        for c in pct.contributions:
            if c.get("percent") and c.get("applied"):
                by_bonus[c.get("bonus") or ""] = max(by_bonus.get(c.get("bonus") or "", 0.0), float(c["amount"]))
        v["pct_phys"] = sum(by_bonus.values())
        self.breakdowns["pct_phys"] = [c for c in pct.contributions if c.get("percent")]
        oh = self.total({"OffHandAttackBonus"}, key="offhand_chance")
        v["offhand_chance"] = min(1.0, max(0.0, oh.total / 100.0))
        self.mark("seeker", "M")
        self.mark("pct_phys", "M")
        self.mark("offhand_chance", "E")
        if not wm:
            # [M] no weapon block carries the all-weapons critical multiplier, while their attack speed still reaches the sheet (Epic.class.xml
            # Patience: -10 % speed for +1 multiplier), 2026-12-26: exported for the stand-in weapon of the damage model. Not the 19-20 type:
            # the stand-in weapons already hold +1 on 19-20.
            mult = self.total({"Weapon_CriticalMultiplier", "WeaponCriticalMultiplierClass"}, _items_match({"All"}), key="crit_mult_no_weapon").total
            if mult:
                v["crit_mult_no_weapon"] = float(mult)
                self.mark("crit_mult_no_weapon", "M")

    def _weapon_affects(self, w: dict, index: int):
        """Prédicat « cet effet d'arme vise l'arme `w` à l'emplacement `index` »."""
        names = set(w.get("groups") or ()) | ({w["type"]} if w.get("type") else set()) | {"All"}
        names |= (getattr(self, "_granted_groups", None) or {}).get(index, set())       # AddGroupWeapon (see apply_group_weapon_effects)
        # [E] data spellings that name no weapon group: "Bows" (Bow Strength, Arcane Archer, Heavy Draw, Sharpshooter, Expert Builder) is the Bow
        # group (Longbow, Shortbow); Weapon Finesse writes "Handaxe" for the "Hand Axe" weapon type. Builder feat / enhancement text, 2026-12-16
        names |= {alias for name, alias in _ITEM_ALIASES.items() if name in names}

        def affects(effect: dict) -> bool:
            if effect.get("weapon") and effect["weapon"] != index:
                return False
            items = effect.get("items") or ()
            return not items or not names.isdisjoint(items)
        return affects

    def _best_mod(self, w: dict, field: str, effect_types, affects) -> int:
        """Meilleur modificateur de caractéristique autorisé pour l'attaque / les dégâts de l'arme."""
        return self._best_mod_named(w, field, effect_types, affects)[0]

    def _best_mod_named(self, w: dict, field: str, effect_types, affects) -> tuple:
        """``(modificateur, caractéristique gagnante)``.

        Caractéristique de l'arme (``damage_ability`` / ``attack_ability``, une chaîne ou une liste quand l'objet porte
        plusieurs tags ``AttackModifier`` / ``DamageModifier``, ex. Stave of the Seer : Intelligence et Wisdom) ; une arme
        sans donnée n'en a pas pour les dégâts (arbalète, arc : aucun modificateur) [E] et la Force / la Dextérité pour
        l'attaque [D]. Toutes les caractéristiques listées sont candidates, la meilleure gagne [E] (le Builder prend le
        maximum des ``Weapon*Ability`` ; ``_item_weapon`` ne gardait que le premier tag). Les effets ``Weapon*Ability`` et
        ``Weapon*AbilityClass`` actifs ajoutent leurs caractéristiques.
        """
        default = _ability_list(w.get(field))
        if not default and field == "attack_ability":
            default = ["Dexterity" if "Ranged" in (w.get("groups") or ()) else "Strength"]
        candidates = list(default)
        types = {effect_types} if isinstance(effect_types, str) else set(effect_types)
        for e in self.pool.select(types, affects):
            if fx.reqs_met(e.effect.get("reqs"), self.ctx):
                candidates += [fx.ability_name(i) or i for i in e.effect.get("items") or () if i != "All"]
        scored = [(self.mod(a), a) for a in dict.fromkeys(candidates) if a in self.ctx.abilities_total]
        if not scored:
            return 0, "".join(default[:1])
        best = max(m for m, _ in scored)
        return best, next(a for m, a in scored if m == best)

    def _weapon_block(self, w: dict | None, index: int) -> dict | None:
        """Bloc d'arme du contrat §5 (W, dés, bonus de dégâts, d'attaque, critique)."""
        if not w:
            return None
        ctx = self.ctx
        aff = self._weapon_affects(w, index)
        dice = w.get("damage_dice") or {}
        tot = lambda types: self.total(types, aff)       # noqa: E731
        w_mult = float(w.get("w") or 1.0) + tot({"Weapon_BaseDamage"}).total
        mult_type = "DamageAbilityMultiplier" if index == 1 else "DamageAbilityMultiplierOffhand"
        mult = self.total({mult_type}).total
        dmg_mod = self._best_mod(w, "damage_ability", {"Weapon_DamageAbility", "WeaponDamageAbilityClass"}, aff)
        enchant = tot({"Weapon_Enchantment", "Weapon_EnchantmentClass"}).total
        dice_bonus = int(dice.get("bonus", 0) or 0)
        dmg_types = tot(WEAPON_DAMAGE_TYPES)       # read twice (the sum and the breakdown): nothing changes between the two reads
        flat = int(dmg_mod * mult) + enchant + dmg_types.total
        # [M] S4: the +b of "7.35[1d8+3]+79" is exported apart (dice_bonus, damage_bonus_flat); damage_bonus keeps the old sum unless
        # PARAMS["dice_bonus_in_damage_bonus"] is turned off (a consumer that applies b inside [W] reads damage_bonus_flat)
        damage = flat + (dice_bonus if self.p("dice_bonus_in_damage_bonus") else 0)
        att_mod, att_name = self._best_mod_named(w, "attack_ability", {"Weapon_AttackAbility", "WeaponAttackAbilityClass"}, aff)
        twf = self._twf_penalty(w, index)
        att_types = tot(WEAPON_ATTACK_TYPES)
        neg = self.total({"NegativeLevel"}).total
        attack = ctx.bab + att_mod + enchant + att_types.total + twf - neg          # [E] -1 attack per negative level, as saves and HP
        self.breakdowns["attack_bonus" if index == 1 else "attack_bonus_off"] = (
            [_row("BAB", ctx.bab), _row(f"Attack ability mod ({att_name})", att_mod),
             _row("Weapon enchantment", enchant, "Enhancement"), _row("Two Weapon Fighting penalty", twf, "Penalty")]
            + ([_row("Negative levels", -neg, "Penalty")] if neg else []) + list(att_types.contributions))
        base_range = int(w.get("crit_range") or 1)
        faces = base_range + tot({"Weapon_CriticalRange", "WeaponCriticalRangeClass"}).total
        # [E] BreakdownItemWeaponCriticalThreatRange.cpp:131-170: the first ACTIVE Weapon_Keen (Keen, Impact) or matching
        # WeaponKeenDamageType (Improved Critical) row adds the weapon TYPE's base range once (bonus type "Keen": no stacking).
        # The data stores these effects with Amount 0, so presence, not the total, decides. Base range per type:
        # GlobalSupportFunctions.cpp:2305-2350 (WeaponBaseCriticalRange). Not the item's own crit_range (some items hold 4 for a longsword).
        keen = tot({"Weapon_Keen", "WeaponKeenDamageType"})
        if any(c.get("applied") for c in keen.contributions):
            faces += _keen_base_range(w.get("type"))
        mult_crit = float(w.get("crit_mult") or 2) + tot({"Weapon_CriticalMultiplier", "WeaponCriticalMultiplierClass"}).total
        m1920 = mult_crit + tot({"Weapon_CriticalMultiplier19To20"}).total
        self.breakdowns[f"weapon_{'main' if index == 1 else 'off'}.damage_bonus"] = dmg_types.contributions
        return {"name": w.get("name"), "group": w.get("group") or w.get("type"), "type": w.get("type"),
                "style": self.style(), "dice_n": dice.get("n", 1), "dice_s": dice.get("s", 6), "w": w_mult,
                "damage_bonus": damage, "damage_bonus_flat": flat, "dice_bonus": dice_bonus, "attack_bonus": attack,
                "crit_faces": faces, "crit_mult": mult_crit, "crit_mult_1920": m1920, "damage_mod": dmg_mod, "enchantment": enchant}

    def _twf_penalty(self, w: dict, index: int) -> int:
        """Pénalité de combat à deux armes [E] §5.11 (0 hors stance Two Weapon Fighting).

        -4 avec le don, sinon -6 (principale) / -10 (secondaire) ; +2 aux DEUX mains si l'arme SECONDAIRE est
        légère ou avec Oversized Two Weapon Fighting (``w`` est l'arme de la main évaluée, gardée pour la signature).
        """
        if "Two Weapon Fighting" not in self.ctx.stances:
            return 0
        feats = self.ctx.feats
        base = -4 if feats.get("Two Weapon Fighting") else (-6 if index == 1 else -10)
        off = getattr(self.gear, "weapon_off", None) or (w if index == 2 else None)
        if "Light" in ((off or {}).get("groups") or ()) or feats.get("Oversized Two Weapon Fighting"):
            base += 2
        return base

    # ================================================================== round 7 exports (design 5.1)
    def compute_round7(self, v: dict) -> None:
        """Every new sheet key of design 5.1, in one place (each helper writes its keys and marks their evidence level)."""
        self.compute_alacrity(v)
        self.compute_crit_exports(v)
        self.compute_spell_exports(v)
        self.compute_defense_exports(v)
        self.compute_utility_exports(v)
        self.compute_sustain_exports(v)
        v["stances_available"] = self.stances_available()
        self.mark("stances_available", "D")
        self.compute_assumed(v)

    # ----- S3: alacrity families, haste split, SWF
    def _main_alacrity_class(self):
        """Weapon bucket of the main hand: thrown, bow, repeater, crossbow, melee (None for a non-weapon)."""
        w = self.ctx.weapon_main or {}
        groups = set(w.get("groups") or ())
        for bucket, group in (("thrown", "Thrown"), ("bow", "Bow"), ("repeater", "RepeatingCrossbow"), ("crossbow", "Crossbow")):
            if group in groups:
                return bucket
        if "Melee" in groups or w.get("empty"):
            return "melee"
        return None

    def _alacrity_pred(self, buckets, haste: bool = False):
        """Predicate on an Effect: does it count for the listed alacrity buckets of the main weapon?

        ``all`` takes Item ``All`` or empty; a class bucket takes its generic Item names and, for the bucket of the actual main weapon, the
        weapon type / group names the effect lists (Quarterstaff, Dagger, One Handed...). The SWF feat line is held back unless
        ``PARAMS["swf_alacrity"]``; Haste effects (tagged ``haste_source`` by :meth:`add_scenario_buffs`) only when ``haste`` [design S3]."""
        buckets = tuple(buckets)
        main_class = self._main_alacrity_class()
        every = set().union(*ALACRITY_GENERIC.values())
        w = self.ctx.weapon_main or {}
        weapon_names = (set(w.get("groups") or ()) | ({w["type"]} if w.get("type") else set())) - every
        swf_on = bool(self.p("swf_alacrity"))

        def affects(effect: dict) -> bool:
            if not swf_on and effect.get("display") in SWF_ALACRITY_FEATS:
                return False
            if effect.get("haste_source") and not haste:
                return False
            items = set(effect.get("items") or ())
            for b in buckets:
                if b == "all":
                    if not items or "All" in items:
                        return True
                    continue
                if "All" in items:
                    continue
                if items & ALACRITY_GENERIC[b]:
                    return True
                if b == main_class and items & weapon_names:
                    return True
            return False
        return affects

    def compute_alacrity(self, v: dict) -> None:
        """``alacrity_by_class`` (signed, unclamped), ``haste_pct`` (separate), ``alacrity_main``, ``alacrity_swf`` [S3, E/M]."""
        types = {"Weapon_Alacrity", "WeaponAlacrityClass"}
        by = {}
        for b in ALACRITY_BUCKETS:
            by[b] = float(self.total(types, self._alacrity_pred((b,))).total) if b != "spell" else 0.0
        v["alacrity_by_class"] = by
        main_class = self._main_alacrity_class()
        chosen = ["all"] + ([main_class] if main_class else []) + (["ranged"] if main_class in ("thrown", "bow", "crossbow", "repeater") else [])
        bd = self.total(types, self._alacrity_pred(chosen), key="alacrity_main")
        v["alacrity_main"] = float(bd.total)
        # Engine loop 131: damage sums all + the weapon buckets, which counts a bonus type twice when it sits in two buckets (an Enhancement
        # in `all` and another in `melee`). The dominated part goes to `all` as a residual so that the sum equals the stacking-correct alacrity_main.
        residual = v["alacrity_main"] - sum(by[b] for b in chosen)
        if abs(residual) > 1e-9:
            by["all"] += residual
        haste = {"melee": 0.0, "ranged": 0.0}
        haste_entries = [e for e in self.pool.select({"Weapon_Alacrity"}) if e.effect.get("haste_source")]
        if haste_entries:
            with_h = self.total(types, self._alacrity_pred(chosen, haste=True)).total
            marginal = with_h - bd.total
            amount = sum(fx.amount(e.effect, self.ctx, e.stacks) for e in haste_entries
                         if fx.reqs_met(e.effect.get("reqs"), self.ctx)) or 0.0
            share = max(0.0, min(1.0, marginal / amount)) if amount > 0 else 0.0
            table = self.p("haste_pct")
            haste = {"melee": table["melee"] * share, "ranged": table["ranged"] * share}
            if share < 1.0:
                self.flag("haste_dominated" if share == 0 else "haste_partly_dominated")
        v["haste_pct"] = haste
        swf = self.total({"Weapon_Alacrity", "WeaponAlacrityClass"}, lambda e: e.get("display") in SWF_ALACRITY_FEATS
                         and (not e.get("items") or bool(set(e["items"]) & (self._main_names() | {"All"}))))
        v["alacrity_swf"] = float(swf.total)
        v["alacrity_swf_applied"] = bool(self.p("swf_alacrity")) and swf.total != 0
        self.mark("alacrity_by_class", "M")
        self.mark("alacrity_main", "M")
        self.mark("haste_pct", "C")
        self.mark("alacrity_swf", "D")
        self.mark("alacrity_swf_applied", "D")

    # ----- S10: crit and doublestrike exports
    def compute_crit_exports(self, v: dict) -> None:
        wm = self.gear.weapon_main
        aff = self._weapon_affects(wm, 1) if wm else _items_match({"All"})
        # [M] Seeker (Weapon_AttackAndDamageCritical, ItemBuffs.xml "Seeker": confirm AND critical damage before multipliers) is part of the
        # sheet line "Critical Hit Damage Bonus" (frame 4tX5FC3hjxA w2/f_00561). Two separate totals: one total() over both types would
        # take the max inside a bonus type instead of adding. WeaponDamageBonusCriticalClass stays out (no source). v["seeker"] is kept
        # for damage.py, which adds it after the multiplier: a consumer must not apply both crit_damage_bonus and seeker.
        crit_dmg = self.total({"Weapon_DamageCritical"}, aff, key="crit_damage_bonus")
        seek_dmg = self.total({"Weapon_AttackAndDamageCritical"}, aff, key="crit_damage_bonus_seeker")
        v["crit_damage_bonus"] = float(crit_dmg.total) + float(seek_dmg.total)
        self.breakdowns["crit_damage_bonus"] = list(crit_dmg.contributions) + list(seek_dmg.contributions)
        v["crit_confirm_bonus"] = float(self.total({"Weapon_AttackCritical", "WeaponAttackBonusCriticalClass",
                                                    "Weapon_AttackAndDamageCritical"}, aff, key="crit_confirm_bonus").total)
        v["song_ds"] = float(self.total({"SongDoublestrike"}, key="song_ds").total)
        v["song_dshot"] = float(self.total({"SongDoubleshot"}, key="song_dshot").total)
        v["vorpal_range"] = float(self.total({"Weapon_VorpalRange"}, aff, key="vorpal_range").total)
        v["ds_offhand_cap"] = 65 if self.ctx.feats.get("Perfect Two Weapon Fighting") else 50
        for key in ("crit_damage_bonus", "crit_confirm_bonus", "song_ds", "song_dshot", "vorpal_range"):
            self.mark(key, "M")
        self.mark("ds_offhand_cap", "E")
