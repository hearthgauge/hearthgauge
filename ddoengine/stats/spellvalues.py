"""Spell values: spell power / crit / DC, caster levels, spell points, and the spell exports.

Mixin of ``engine._Engine``: methods use ``self`` state defined in ``base``."""
from __future__ import annotations

from collections import Counter

from .. import effects as fx, itemdamage
from .consts import SP_CASTING_STATS, SPELL_ELEMENTS, SPELL_POWER_SKILL, SPELL_SCHOOLS
from .helpers import _item_in, _item_in_or_empty, _item_only, _items_match, _row

#: metamagic names of the ``MetamagicCost<X>`` effect types in the tree data (exported as ``metamagic_cost``) [E data/cache/trees.json]
METAMAGIC_COST_KEYS = ("Empower", "Maximize", "Intensify", "Quicken", "Heighten", "Enlarge", "Extend", "Accelerate", "Embolden", "EmpowerHealing",
                       "EschewMaterials")


#: selection name of the U81.4 enhancement and its caster-level ceiling [E] https://www.ddo.com/update-notes/ddo-update-81-4-release-notes (Wizard / Sorcerer / Rogue tree additions)
MIXED_MAGICS = "Mixed Magics"
MIXED_MAGICS_MAX_CL = 20


class SpellValuesMixin:
    """Spell values: spell power / crit / DC, caster levels, spell points, and the spell exports."""

    # ----- sorts
    def compute_spells(self, v: dict) -> None:
        """Puissance, critique et DC de sort, niveau de lanceur, points de sort [E] §5.7."""
        usp = self.total({"UniversalSpellPower"}, key="universal_spell_power").total
        impl = self._implement_bonus()
        # [E] Implement bonuses do not stack (same bonus type, highest wins): an Implement-typed UniversalSpellPower row already applied (e.g. the
        # SpellcastingImplement buff) and the implement-in-your-hands value compete; the higher one counts once.
        have = max([c["points"] for c in self.breakdowns["universal_spell_power"] if c["applied"] and c["bonus"] == "Implement"] or [0.0])
        if impl > have:
            usp += impl - have
            self.breakdowns["universal_spell_power"].append(_row("Implement in your hands", impl - have, "Implement", "item"))
        v["universal_spell_power"] = usp
        usl = self.total({"UniversalSpellLore"}).total
        uscd = self.total({"UniversalSpellCriticalDamage"}).total
        power, crit, crit_dmg = {}, {}, {}
        # Engine loop 44: the entries each query selects are read first (``select`` has no side effect); two elements (or schools) that select the same entries
        # in the same order have the same total and the same rows, so the second reads what the first computed (rows copied: the caller owns its breakdown).
        spell_types = ({"SpellPower"}, {"SpellLore"}, {"SpellCriticalDamage"})
        el_names = [("Light", "Light/Alignment") if el in ("Light", "Light/Alignment") else (el,) for el in SPELL_ELEMENTS]
        el_preds = [_item_in(*names) for names in el_names]
        # [E] a SpellPower effect with an empty Item is universal (the Melony's Melody Rare effect, "+4 Universal Spell Power"); SpellLore and
        # SpellCriticalDamage keep empty = false (the one empty SpellLore augment names its element in a field the cache drops: not "all").
        sp_preds = [_item_in_or_empty(*names) for names in el_names]
        sels = [[tuple(self.pool.select(t, p)) for p in (sp_preds if t == {"SpellPower"} else el_preds)] for t in spell_types]
        counts = [Counter(s) for s in sels]
        stores: list = [{}, {}, {}]
        skill_totals: dict = {}       # 4 distinct skills over the 19 elements; nothing in this loop changes the context
        memo: dict = self._row_memo if self._row_memo is not None else {}    # entry -> pristine row (``Pool.total``): the context does not change either, so an entry selected for several elements is evaluated once
        for k, el in enumerate(SPELL_ELEMENTS):
            skill = SPELL_POWER_SKILL.get(el, "Spellcraft")
            if skill not in skill_totals:
                skill_totals[skill] = self.skill_total(skill)
            # [E] "Light" and "Light/Alignment" are ONE pool: the Builder has no separate Light element (SpellPowerTypes.h has only
            # SpellPower_LightAlignment) and writes every Light source (Radiance, Radiance Lore, Epic Spell Power Light, Sign of the Silver Flame,
            # Flamecleansed set) with Item "Light/Alignment"; the tooltip frame C8sK5yKNl5c sheet/f_00558.jpg shows a single Light row (947 | 66% | 101%)
            # = Chaos row (932 | 66% | 101%) + the 15 of the Silver Flame guild buff; U82 renamed Epic Spell Power Light to "Light and Alignment".
            # One union predicate, so bonus-type stacking applies once. Light-only effects (Summer's Impertinence, Harper Agent crit damage)
            # reach both Light keys; Chaos/Evil/Good/Lawful are unchanged. Both output keys are kept (spells.py and damage.py read "Light").
            bd = self._total_shared(stores[0], counts[0], sels[0][k], memo)
            self.breakdowns[f"spell_power.{el}"] = bd.contributions
            power[el] = skill_totals[skill] + usp + bd.total
            crit[el] = usl + self._total_value_shared(stores[1], counts[1], sels[1][k], memo)
            crit_dmg[el] = uscd + self._total_value_shared(stores[2], counts[2], sels[2][k], memo)
        for table in (power, crit, crit_dmg):
            self._apply_replacements(table)
        v["spell_power"], v["spell_crit"], v["spell_crit_damage"] = power, crit, crit_dmg
        # GlobalDC = effets dont Item est « Global » seulement : ``All`` est déjà compté dans chaque école [E] §5.7
        dc_sels = [tuple(self.pool.select({"SpellDC"}, p)) for p in [_item_only("Global")] + [_item_in(s) for s in SPELL_SCHOOLS]]
        dc_counts, dc_store = Counter(dc_sels), {}
        bd = self._total_shared(dc_store, dc_counts, dc_sels[0], memo)
        self.breakdowns["spell_dc.Global"] = bd.contributions
        glob = bd.total
        spell_dc = {}
        for s, sel in zip(SPELL_SCHOOLS, dc_sels[1:]):
            bd = self._total_shared(dc_store, dc_counts, sel, memo)
            self.breakdowns[f"spell_dc.{s}"] = bd.contributions
            spell_dc[s] = bd.total + glob
        v["spell_dc"] = spell_dc
        v["caster_level"] = self._caster_levels()
        v["sp"] = self._spell_points()
        v["eb_dice_gear"] = self._eb_dice_gear()
        v["spellcast_procs"] = self._spellcast_procs()
        for stat in ("spell_power", "universal_spell_power", "spell_crit", "spell_crit_damage"):
            self.mark(stat, "D" if stat == "spell_power" else "E")
        self.mark("spell_dc", "E")
        self.mark("caster_level", "M")
        self.mark("sp", "D")

    def _total_shared(self, store: dict, counts: Counter, selected: tuple, memo) -> "fx.Breakdown":
        """``Pool.total`` of ``selected`` (entries already selected) for queries of one ``compute_spells`` that may select the same entries: the first query
        computes it (and, when another query will select the same entries, keeps a copy of its finished rows), the others get a Breakdown of copied rows."""
        hit = store.get(selected)
        if hit is None:
            bd = self.pool.total_of(selected, self.ctx, 0.0, memo)
            if counts[selected] > 1:
                store[selected] = (bd.total, bd.base, [dict(c, sources=list(c["sources"])) for c in bd.contributions])
            return bd
        total, base, rows = hit
        return fx.Breakdown(total, [dict(c, sources=list(c["sources"])) for c in rows], base)

    def _total_value_shared(self, store: dict, counts: Counter, selected: tuple, memo) -> float:
        """The ``.total`` of :meth:`_total_shared` for a query whose rows nobody reads (a float: nothing shared)."""
        value = store.get(selected)
        if value is None:
            value = self.pool.total_of(selected, self.ctx, 0.0, memo).total
            if counts[selected] > 1:
                store[selected] = value
        return value

    def _spellcast_procs(self) -> list:
        """What the worn items do on a harmful cast [{buff, item, slot}]: the 'On Harmful Spellcast' buffs (Burning Glory, Radiant Glory, Sounding ...) [E: ItemBuffs.xml display
        text] and the effects of ``itemdamage`` that spells trigger too, from the items and their augments; ``spells.spellcast_proc_rows`` prices them per cast.
        The weapon-implement buff 'SpellcastingImplement' is a passive, not a proc, and has no such sentence."""
        ib = getattr(self.data, "itembuffs", None) or {}
        out = []
        for slot, ent in (self.gear.slots or {}).items():
            for b in ((ent.get("data") or {}).get("buffs") or []):
                rows = ib.get(b.get("name")) or []
                if any("On Harmful Spellcast" in (r.get("display_text") or "") for r in rows) or itemdamage.on_spell(b.get("name"), ent.get("item"), slot):
                    out.append({"buff": b["name"], "item": ent.get("item"), "slot": slot})
        for det in getattr(self.gear, "details", None) or []:
            for _txt, name, _how, _aslot in det.get("augments", []):
                if itemdamage.on_spell(name, det.get("item"), det.get("slot")):
                    out.append({"buff": name, "item": det.get("item"), "slot": det.get("slot")})
        return out

    def _eb_dice_gear(self) -> dict:
        """Eldritch Blast dice that come from EQUIPMENT (round 7, spell family): Sun / Moon dice gems (Artifact / Profane, different bonus types so they
        add), Keeper of the Curse 5-piece filigree set (+3 pact dice), Power in Pact items, Deck of Many Curses (Curse of the Pact). Only item-origin rows
        that survive the bonus stacking are summed (the trees are counted by ``spells.eb_dice``, so they are left out here) [E: ItemBuffs.xml,
        SunAndMoon.Augments.xml, KeeperOfTheCurse.Filigree.xml; stacking = same-type highest, wiki Eldritch_Blast table]."""
        out = {"d8": 0, "d6": 0, "sources": []}
        for kind, key in (("EldritchBlastD8", "d8"), ("EldritchBlastD6", "d6")):
            bd = self.total({kind})
            for c in bd.contributions:
                if c.get("origin") != "item" or not c.get("applied") or not c.get("points"):
                    continue
                out[key] += int(round(c["points"]))
                out["sources"].append(f"{c.get('source')} {c['points']:+g} {kind[-2:].lower()} ({c.get('bonus')})")
        return out

    def _apply_replacements(self, table: dict) -> None:
        """``SpellPowerReplacement`` actif : l'élément `Item[0]` prend le maximum de son total et de ceux de
        `Item[1:]`, calculé sur les totaux d'origine, sans cascade (``ReplacementTotal``) [E] §5.7."""
        original = dict(table)
        for e in self.pool.select({"SpellPowerReplacement"}):
            items = e.effect.get("items") or ()
            if len(items) < 2 or items[0] not in table or not fx.reqs_met(e.effect.get("reqs"), self.ctx):
                continue
            table[items[0]] = max([table[items[0]]] + [original[i] for i in items[1:] if i in original])

    def _implement_bonus(self) -> float:
        """« Implement in your hands » : niveau minimum de l'objet tenu qui devient implement, le meilleur de tous [D] §5.7.

        [E-rule] The implement bonus equals the minimum level of the item that is the implement (src#wiki-Spell_power l.102,
        Cannith_Crafting.txt l.1130); implements do not stack so the best wielded one wins. [M] frame 6RkYgdLIwiQ a/f_04035.jpg: a Legendary
        buckler (ML 34) carrying The Eye of Lamannia shows Spellcasting Implement +34 while the main-hand mace is ML 31/32. Each applied
        ``ImplementInYourHands`` entry that comes from a wielded item (slot Weapon1 / Weapon2, the off hand being a weapon or a shield) counts that
        item's minimum level, its ``Item`` filter being read against that item's own types and groups; an entry with no slot (enhancement trees:
        Duergar axes, Eldritch Knight ...) keeps the old rule, the main weapon's minimum level with the main weapon's types."""
        best = 0.0
        for e in self.pool.select({"ImplementInYourHands"}):
            row = fx.Pool._row(e, self.ctx)
            if not row["active"] or row["amount"] <= 0:
                continue
            slot = {"Weapon1": 1, "Weapon2": 2}.get(e.slot, e.slot)
            if slot == 1:
                item = self.gear.weapon_main
            elif slot == 2:
                item = self.gear.weapon_off or self.gear.shield
            else:
                item, slot = self.gear.weapon_main, None
            if not item:
                continue
            if slot is None:
                names = self._main_names()
            else:
                ctx_w = self._weapon_ctx(item)
                names = set(ctx_w.get("groups") or ()) | ({ctx_w["type"]} if ctx_w.get("type") else set())
            if not _items_match(names)(e.effect):
                continue
            value = float((item.get("data") or {}).get("min_level") or 0)
            if value > 0 and self._conduit_doubles(item):
                value *= 2
            best = max(best, value)
        return best

    def _conduit_doubles(self, item: dict) -> bool:
        """Draconic Incarnation: Conduit trained and ``item`` a Quarterstaff: its implement bonus doubles [E, text of the enhancement
        "Double the Implement bonus of Quarterstaves you wield", Builder data, 2026-12-16]; the rule is read as the text states it."""
        ctx_w = self._weapon_ctx(item)
        names = set(ctx_w.get("groups") or ()) | ({ctx_w["type"]} if ctx_w.get("type") else set())
        return "Quarterstaff" in names and fx.enhancement_ranks(self.ctx, "U51DraconicIncarnationConduit") > 0

    def _main_names(self) -> set:
        """Types et groupes de l'arme principale."""
        w = self.ctx.weapon_main or {}
        return set(w.get("groups") or ()) | ({w["type"]} if w.get("type") else set())

    def _caster_levels(self) -> dict:
        """Niveau de lanceur par classe lanceuse : niveaux + effets ``CasterLevel`` [M]."""
        out = {}
        mixed = self._mixed_magics_level()
        for cls, n in self.ctx.class_levels.items():
            info = self.class_info(cls)
            if cls in ("Epic", "Legendary") or not (info.get("class_spells") or any(info.get("spell_points_per_level") or ())):
                continue
            out[cls] = max(n, mixed) + self.total({"CasterLevel"}, _item_in(cls)).total
        return out

    def _mixed_magics_level(self) -> int:
        """The base caster level of every class when the build owns the Mixed Magics selection (Wild Mage, Arcane Trickster and Archmage trees), else 0 [E]:
        Update 81.4, 'Your Caster Level with spells is now equal to your Character Level instead of individual class levels (max 20)'
        (https://www.ddo.com/update-notes/ddo-update-81-4-release-notes). The Builder data carries the text only, no effect. The CasterLevel bonuses stay on top ('base'). A class whose own level is already above the
        replacement keeps it [M]: the sentence reads as a floor for multiclass casters, and an epic class level with its epic bonus would otherwise lose caster levels."""
        if any(len(k) > 2 and k[2] == MIXED_MAGICS and r > 0 for k, r in self.ctx.enhancements.items()):
            return min(int(self.ctx.level), MIXED_MAGICS_MAX_CL)
        return 0

    def _spell_points(self) -> float:
        """Points de sort : table de classe + bonus de caractéristique de lanceur + bonus de Fate Points (niveau 20+) + effets ``SpellPoints``.

        [E] The casting-ability bonus is (class level + 9) x casting-ability modifier, per class that has class spell points at its level,
        never summed across classes (BreakdownItemSpellPoints.cpp:60-115, which quotes the ddowiki Spell_Points page; src#wiki-Spell_Points
        l.181-187; tooltip frame 0gVesXJM0Fw gear/f_02130.jpg: Artificer 3 / INT 23 = 100 base + 72 ability + 80 feat). The modifier is the total
        ability (tomes, gear, buffs) and is not clamped when negative (Builder: ``abilitySps != 0``). [D] The level term is the class level, not
        the caster level with CasterLevel effects (the Builder uses the class level too)."""
        base = 0.0
        rows = []
        for cls, n in self.ctx.class_levels.items():
            table = self.class_info(cls).get("spell_points_per_level") or []
            if table:
                class_sp = table[min(n, len(table) - 1)]
                base += class_sp
                stat = self._sp_casting_stat(cls)
                if class_sp > 0 and stat:
                    bonus = (n + 9) * self.mod(stat)
                    if bonus:
                        rows.append(_row(f"{cls}({stat}) ability bonus", bonus, "Base", "class"))
        if self.level >= 20 and int(self.fate_points) > 0:     # [E] Fate Points bonus: +1 SP per fate point at level 20+ (BreakdownItemSpellPoints.cpp, mirrors the 2 HP per point of compute_hp); added flat, like the ability rows
            rows.append(_row("Fate Points bonus", float(int(self.fate_points)), "Base", "class"))
        bd = self.total({"SpellPoints"}, key="sp")
        self.breakdowns["sp"] = list(self.breakdowns.get("sp") or []) + rows
        return base + sum(r["points"] for r in rows) + bd.total

    def _sp_casting_stat(self, cls: str) -> str:
        """Casting ability of a class for the spell-point bonus: the cache keeps the first ``CastingStat`` only; classes with several take the
        highest [E] (Class.cpp:249-275 ClassCastingStat; FavoredSoul.class.xml:40-41 lists Charisma and Wisdom; wiki Which_Class_Do_I_Choose:
        'The highest of Wisdom or Charisma affects their Spell Point pool')."""
        stats_ = SP_CASTING_STATS.get(cls) or ((self.class_info(cls).get("casting_stat"),) if self.class_info(cls).get("casting_stat") else ())
        return max(stats_, key=self.mod) if stats_ else ""

    # ----- S6, S8: spells
    def _primary_caster(self, v: dict):
        """Casting class with the most class levels, then the highest caster level, then the first by name (never by dict order), or ``None``."""
        cl = v.get("caster_level") or {}
        levels = self.ctx.class_levels
        return max(sorted(cl), key=lambda c: (levels.get(c, 0), cl[c])) if cl else None

    def _max_spell_level(self, cls: str, n: int) -> int:
        """Highest spell level a class can cast at class level ``n`` (``spell_slots`` rows of the cache) [E]; 0 if unknown."""
        info = self.class_info(cls)
        slots = info.get("spell_slots") or {}
        if slots:
            row = slots.get(str(min(n, max(int(k) for k in slots))))
            if row:
                return max((i + 1 for i, x in enumerate(row) if x), default=0)
        return max((int(s.get("level") or 0) for s in info.get("class_spells") or ()), default=0)

    def compute_spell_exports(self, v: dict) -> None:
        """``spell_dc_total``, ``spell_cl``, ``spell_max_cl``, ``spell_penetration``, SP cost keys, ``sp_max``, ``sp_regen`` [S6, S8]."""
        primary = self._primary_caster(v)
        dc_total: dict = {}
        top_level = 0
        cl: dict = {}
        max_cl: dict = {}
        if primary:
            n = self.ctx.class_levels.get(primary, 0)
            info = self.class_info(primary)
            stat = info.get("casting_stat") or "Intelligence"
            top = top_level = self._max_spell_level(primary, n)
            mod = self.mod(stat)
            for school, bonus in v["spell_dc"].items():
                dc_total[school] = int(10 + top + mod + bonus)
            base_cl = int(v["caster_level"][primary] + self.total({"SongCasterLevel"}).total)
            cl["*"] = base_cl
            max_cl["*"] = int(self.total({"MaxCasterLevel"}, _item_in(primary)).total)
            names: set = set()
            for e in self.pool.select({"CasterLevelSpell", "CasterLevelSchool", "MaxCasterLevelSpell", "MaxCasterLevelSchool"}):
                if fx.reqs_met(e.effect.get("reqs"), self.ctx):
                    names |= {i for i in e.effect.get("items") or () if i != "All"}
            for name in sorted(names):
                delta = self.total({"CasterLevelSpell", "CasterLevelSchool"}, _item_in(name)).total
                if delta:
                    cl[name] = int(base_cl + delta)
                mdelta = self.total({"MaxCasterLevelSpell", "MaxCasterLevelSchool"}, _item_in(name)).total
                if mdelta:
                    max_cl[name] = int(mdelta)
        v["spell_dc_total"], v["spell_cl"], v["spell_max_cl"] = dc_total, cl, max_cl
        v["spell_dc_top"] = top_level
        # per casting class: its own top slot level, casting stat and school DCs (engine loop 128: a spell of a class that is not the primary one used the primary DC) [M]
        by_class: dict = {}
        for cls in sorted(v.get("caster_level") or {}):
            c_top = self._max_spell_level(cls, self.ctx.class_levels.get(cls, 0))
            c_mod = self.mod(self.class_info(cls).get("casting_stat") or "Intelligence")
            by_class[cls] = {"top": c_top, "dc": {school: int(10 + c_top + c_mod + bonus) for school, bonus in v["spell_dc"].items()}}
        v["spell_dc_by_class"] = by_class
        v["spell_penetration"] = int(self.total({"SpellPenetrationBonus", "SongSpellPenetration"}, key="spell_penetration").total)
        v["sp_cost_pct"] = float(self.total({"SpellPointCostPercent"}).total)
        v["sp_cost_reduction"] = float(self.total({"SpellCostReduction"}, lambda e: e.get("stack_source") != "Form of Pain").total)
        # MetamagicCost<X>: the metamagic feat carries its own extra cost (Feats.xml: Empower Spell +15, Maximize Spell +20 ...) and the tree / destiny /
        # past-life effects lower it (Efficient Empower -2/-4/-6, Master of Magic -1 ...); the Builder sums them, so the total IS the extra SP of that
        # metamagic for this character (floored at 0 by the cost function). Without a positive row (the feat is not owned: a granted or bought metamagic
        # whose cost the data does not carry) the sum is a reduction only and goes to ``metamagic_cost_reduction`` (added to the rules.json cost) [E data]
        mm: dict = {}
        mm_red: dict = {}
        for meta in METAMAGIC_COST_KEYS:
            bd = self.total({"MetamagicCost" + meta})
            rows = [r for r in (bd.contributions or []) if isinstance(r, dict) and r.get("active", True)]
            if not rows and not bd.total:
                continue
            if any(float(r.get("amount") or 0) > 0 for r in rows):
                mm[meta] = float(bd.total)
            elif bd.total:
                mm_red[meta] = float(bd.total)
        v["metamagic_cost_reduction"] = mm_red
        v["metamagic_cost"] = mm
        v["sp_max"] = int(round(v["sp"]))
        v["sp_regen"] = float(self.p("sp_regen_base"))
        for key in ("spell_dc_total", "spell_dc_top", "spell_dc_by_class", "spell_cl", "spell_penetration"):
            self.mark(key, "M")
        # spell_max_cl is a BONUS added to each spell's own max caster level (class_spells max_caster_level), not an absolute cap
        self.mark("spell_max_cl", "M")
        self.mark("sp_cost_pct", "E")
        self.mark("sp_cost_reduction", "E")
        self.mark("metamagic_cost", "E")
        self.mark("metamagic_cost_reduction", "E")
        self.mark("sp_max", "D")
        self.mark("sp_regen", "E")
