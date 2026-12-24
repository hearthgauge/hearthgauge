"""The calculation driver (run / settle), hit points, miscellaneous values, assumptions and the final StatSheet.

Mixin of ``engine._Engine``: methods use ``self`` state defined in ``base``."""
from __future__ import annotations

import math

from .. import effects as fx
from . import buildmemo, settleproof
from .consts import ABILITIES, EPIC_STANCES_DEFAULT, SKILL_ABILITY, SPELL_POWER_SKILL
from .helpers import _item_in, _pct, _row, stance_req, synth

#: Hypothèse sur les PV des niveaux épiques et légendaires : "full" = dé complet à chaque niveau
#: (le code du Builder, §8.9) ; "half" = demi-dé. Tranchée sur les cas d'or, voir src#maint-notes-stats.
EPIC_HP_MODE = "full"


class SheetValuesMixin:
    """The calculation driver (run / settle), hit points, miscellaneous values, assumptions and the final StatSheet."""

    # ================================================================== calcul principal
    def run(self) -> None:
        """Enchaîne : sources, boucle de stabilisation, puis calcul des statistiques."""
        self.pooled_feats: dict = {}
        self.granted_done_n: dict = {}
        self.assumed_skills = set(SPELL_POWER_SKILL.values()) | {"Spellcraft", "Intimidate"}
        self.setup_levels()
        self.resolve_gear()
        self.drop_unwearable_gear()
        self.setup_gear_context()
        buildmemo.start(self)       # ability components, feats, enhancement / destiny / Reaper trees: no gear read, kept per build (engine loop 53)
        self.add_gear_effects()
        buildmemo.late(self, fx.compile_add)     # scenario buffs, guild buffs, effects of the counted feats: no gear read, replayed after the gear
        self.ranks = self.skill_ranks()
        self.ctx.skills = dict(self.ranks)
        self.settle()
        self.warn_gated_gear()
        self.add_derived_sources()
        self.compute_values()

    def _weapon_groups_state(self) -> tuple:
        """The weapon groups of the main and off hand as ``auto_stances`` reads them (``apply_group_weapon_effects`` rewrites them)."""
        ctx = self.ctx
        return tuple(frozenset(w.get("groups") or ()) if w else None for w in (ctx.weapon_main, ctx.weapon_off))

    def settle(self) -> None:
        """Point fixe : stances automatiques, caractéristiques, BAB et dons accordés (4 tours au plus)."""
        stable = False
        ctx = self.ctx
        self._ability_reuse = None
        past_lives = self.sc.get("epic_past_life_stances", EPIC_STANCES_DEFAULT) not in (None, False, "none")
        for _ in range(5):
            groups, bab = self._weapon_groups_state(), ctx.bab
            read0 = settleproof.weapon_read_state(ctx)
            self.auto_stances()
            groups_fixed = groups == self._weapon_groups_state()
            read_fixed = read0 == settleproof.weapon_read_state(ctx)
            changed = abilities_changed = self.refresh_abilities()
            self.compute_bab()
            log = self._grant_log = [[], None]
            try:
                granted = self.expand_granted_feats()
            finally:
                self._grant_log = None
            if granted:
                changed = True
            if not changed and _ > 0:
                # Engine loop 40: the repeat below is then a no-op. ``auto_stances`` reads only the abilities, the BAB, the feats, the pool
                # and the weapon groups: this round changed none of them (abilities and grants unchanged, BAB equal to the one the round
                # started with, groups left as they were read), so a further call starts from the same inputs and returns the same stances.
                stable = groups_fixed and bab == ctx.bab
                break
            # Engine loop 66: the same conclusion before running the round, when what this round changed is read by nothing a round reads
            # (``settleproof``; the feats it granted and the entries they added are in ``log``).
            if settleproof.round_is_fixed(
                    self.pool, self.data, abilities_changed=abilities_changed, bab_changed=bab != ctx.bab, feats_changed=set(log[0]),
                    pool_changed=log[1] is not None and log[1] != settleproof.pool_signature(self.pool),
                    weapon_changed=not read_fixed, archers_focus=self.sc.get("archers_focus_stacks") is not None, past_life_stances=past_lives):
                stable = True
                self._ability_reuse = (settleproof.ability_signature(self.pool), dict(ctx.sliders), frozenset(ctx.stances))
                break
        if not stable:
            self.auto_stances()
            self.refresh_abilities()
            self.compute_bab()
        self.ctx.sliders = dict(self.sc.get("sliders") or {})

    # ================================================================== sources dérivées
    def add_derived_sources(self) -> None:
        """Effets « maison » dépendant de l'état stabilisé : PRR d'armure (BAB), plafond de MRR."""
        ctx, bab = self.ctx, self.ctx.bab
        st, feats = ctx.stances, ctx.feats
        prr = 0
        label = None
        if feats.get("Mithral Body"):
            prr, label = bab, "Mithral Body"
        elif "Light Armor" in st and feats.get("Light Armor Proficiency"):
            prr, label = bab, "Light Armor"
        if "Medium Armor" in st and feats.get("Medium Armor Proficiency"):
            prr, label = max(prr, int(bab * 1.5 + 0.5)), "Medium Armor"
        if feats.get("Adamantine Body"):
            prr, label = bab * 2, "Adamantine Body"
        elif "Heavy Armor" in st and feats.get("Heavy Armor Proficiency"):
            prr, label = bab * 2, "Heavy Armor"
        self.armor_prr = (prr, label)
        if prr:
            self.pool.add(synth(["PRR"], "Armor", prr, display=f"Armor PRR ({label})"), "other", f"Armor PRR ({label})")
        self.pool.add(synth(["MRRCap"], "Base", 50, display="Base MRR cap (Cloth)", reqs=stance_req("Cloth Armor")), "other", "Base MRR cap (Cloth)")
        self.pool.add(synth(["MRRCap"], "Base", 100, display="Base MRR cap (Light)", reqs=stance_req("Light Armor")), "other", "Base MRR cap (Light)")

    # ================================================================== valeurs
    def compute_values(self) -> None:
        """Calcule toutes les clés de ``values`` (contrat §5)."""
        v = self.values
        self.compute_abilities_out(v)
        v["bab"] = self.ctx.bab
        self.mark("bab", "E")
        self.compute_hp(v)
        self.compute_defense(v)
        # Engine loop 44: ``compute_offense`` writes the last field of the context (``ctx.strikethrough``) and then arms ``_row_memo`` and ``_skill_memo``:
        # from there to the end of this method nothing changes the context or the pool (``add_derived_sources`` was the last add), so a row (reqs and amount
        # of one entry) and a skill total are the same at every read. Anything added here that changes the context, even temporarily, must set
        # ``self._row_memo``/``self._skill_memo`` to None first (the end-of-window check in test_stats would not see a change that is restored).
        self._values_run = True
        try:
            self.compute_offense(v)
            self.compute_spells(v)
            self.compute_saves(v)
            self.compute_misc(v)
            self.compute_weapons(v)
            self.compute_round7(v)
        finally:
            self._values_run, self._row_memo, self._skill_memo = False, None, None
        for key in v:
            self.levels.setdefault(key, "E")

    def compute_abilities_out(self, v: dict) -> None:
        """str..cha (totaux), str_base.. (bases)."""
        # Engine loop 66: when ``settle`` proved its last round a repeat (``settleproof``) the six totals of that round's ``refresh_abilities`` read the
        # state the sheet still has here (same stances, same sliders, no AbilityBonus entry added since): they are the totals asked for below.
        reuse, tag = self._ability_totals, self._ability_reuse
        if tag is None or tag != (settleproof.ability_signature(self.pool), dict(self.ctx.sliders), frozenset(self.ctx.stances)):
            reuse = None
        for short, full in ABILITIES:
            v[short] = self.ctx.abilities_total[full]
            v[f"{short}_base"] = self.ctx.abilities_base[full]
            bd = reuse[full] if reuse else self.total({"AbilityBonus"}, _item_in(full))
            self.breakdowns[short] = bd.contributions
            self.mark(short, "E")
            self.mark(f"{short}_base", "E")

    # ----- points de vie
    def hit_die(self, cls: str) -> int:
        """Dé de vie de la classe (cache) ; 8 par défaut avec avertissement."""
        info = self.class_info(cls)
        if "hit_die" not in info:
            self.warn(f"[hp] hit die unknown for class {cls!r}: 8 (level D)")
        return int(info.get("hit_die", 8))

    def compute_hp(self, v: dict) -> None:
        """PV = classes + destin + niveaux négatifs + CON + style + False Life + effets, puis pourcentage [E] §5.3."""
        ctx, rows = self.ctx, []
        class_hp = style_base = 0.0
        for cls, n in ctx.class_levels.items():
            hd = self.hit_die(cls)
            epic = bool(self.class_info(cls).get("not_heroic"))
            full = hd * n
            part = full / 2.0 if (epic and EPIC_HP_MODE == "half") else full
            class_hp += part
            style_base += hd * n / 2.0 if epic else full
            rows.append(_row(f"Class HP: {cls} {n} x d{hd}" + (" (epic)" if epic else ""), part, "Base"))
        fate = self.total({"FatePoint"}, key="fate_points").total + (self.build.tomes or {}).get("fate", 0)
        self.fate_points = fate
        fate_hp = 2 * fate if self.level >= 20 else 0
        neg = self.total({"NegativeLevel"}).total
        con = self.mod("Constitution") * self.level
        style_n = min(4, self.total({"HitpointsStyleBonus"}).total)
        style_hp = int(0.25 * style_n * style_base)
        false_life = self.total({"FalseLife"}, key="false_life").total
        reaper_hp = 0.0
        if "Reaper" in ctx.stances:
            reaper_hp = self.total({"HitpointsReaper"}).total
            cap = self._reaper_hp_cap()
            reaper_hp = min(reaper_hp, cap)
        rows += [_row("Destiny (fate points x2)", fate_hp), _row("Negative levels", -5 * neg),
                 _row(f"Constitution mod {self.mod('Constitution')} x level {self.level}", con),
                 _row(f"Combat style ({style_n:g} feats x 25% of class HP)", style_hp),
                 _row("False Life", false_life), _row("Reaper HP", reaper_hp)]
        base_extra = class_hp + fate_hp - 5 * neg + con + style_hp + false_life + reaper_hp
        hp = self.total({"Hitpoints"}, base_extra=base_extra)
        pct = self.total({"HitpointsPercent"}, key="hp_percent").total
        pct_hp = _pct(hp.total, pct)
        v["hp"] = hp.total + pct_hp
        rows += [c for c in hp.contributions if c["source"] != "(base_extra)"]
        rows.append(_row(f"HitpointsPercent +{pct:g}% of {hp.total:g}", pct_hp, "Percent", percent=True))
        self.breakdowns["hp"] = rows
        v["temp_hp"] = 0
        self.mark("hp", "M" if EPIC_HP_MODE == "half" else "E")
        self.mark("temp_hp", "D")

    def _reaper_hp_cap(self) -> float:
        """Plafond de PV Reaper selon le niveau (§5.3) ; décalé d'un niveau si BUILDER_FIDELITY."""
        lvl = self.level + (1 if fx.fidelity(self.ctx) else 0)
        for top, cap in ((5, 50), (10, 100), (15, 200), (20, 400), (25, 800)):
            if lvl <= top:
                return cap
        return math.inf

    # ----- divers
    def compute_misc(self, v: dict) -> None:
        """Amplifications de soin, compétences clés, types d'armure et de bouclier."""
        v["healing_amp"] = self.total({"HealingAmplification"}, key="healing_amp").total
        v["negative_healing_amp"] = self.total({"NegativeHealingAmplification"}, key="negative_healing_amp").total
        v["repair_amp"] = self.total({"RepairAmplification"}, key="repair_amp").total
        armor = self.gear.armor or {}
        a_type = (armor.get("type") or "").lower()
        v["armor_type"] = a_type if a_type else "cloth"
        sh = self.gear.shield or {}
        # [E] round 7 (5.1): only real shields count (the contract enum is buckler / small / large / tower); a Rune Arm or Orb held in the
        # off hand used to read as a shield type and made damage.detect_engine see a shield on caster builds
        kind = (sh.get("type") or "").lower().replace(" shield", "")
        v["shield_type"] = kind if kind in ("buckler", "small", "large", "tower") else None
        v["skills"] = {s: self.skill_total(s) for s in SKILL_ABILITY}
        v["intimidate"] = v["skills"]["Intimidate"]
        v["level"] = self.level
        for stat in ("healing_amp", "negative_healing_amp", "repair_amp", "armor_type", "shield_type"):
            self.mark(stat, "E")
        self.mark("skills", "D")
        self.mark("intimidate", "D")
        self.mark("level", "E")

    # ----- assumptions flags
    def compute_assumed(self, v: dict) -> None:
        """``values["assumed"]``: flags of the hypotheses this sheet rests on (design 5.1)."""
        self.flag("ac_residual_D")                      # S11: AC is a level-D number until the character-sheet captures exist (collection C0)
        if self.reaper_assumed:
            self.flag("reaper_points_assumed")
        if any(int(((ent.get("data") or {}).get("min_level")) or 0) > self.level for ent in (self.gear.slots or {}).values()):
            self.flag("gear_over_level")
        if not self.skills_known and not self.ranks:
            self.flag("skills_assumed")
        mode = self.sc.get("epic_past_life_stances", EPIC_STANCES_DEFAULT)
        if mode not in (None, False, "none"):
            self.flag("epic_stances_assumed")
        v["assumed"] = list(self.assumed)

    # ================================================================== feuille
    def assumptions(self) -> list:
        """Hypothèses actives de ce calcul (lisibles, pour le rapport de validation et les notes)."""
        sc, out = self.sc, []
        mode = sc.get("epic_past_life_stances", EPIC_STANCES_DEFAULT)
        out.append(f"epic past-life stances: {mode} [D]")
        out.append(f"HP of epic/legendary levels: {'full die' if EPIC_HP_MODE == 'full' else 'half die'} [D]")
        if "Reaper" in self.ctx.stances and not self.build.reaper:
            pts = sc.get("reaper_points")
            out.append(f"Reaper: stance active, simulated trees {pts} [D]" if pts else
                       "Reaper: stance active but no Reaper points (no Reaper effect counted)")
        gl = self.guild_level()
        if gl is not None:
            out.append(f"guild buffs (ship): GuildBuffs.xml amenities of level <= {gl} [D unless the guild level comes from the file or the scenario]")
        else:
            out.append("guild buffs: off (neither boat nor guild_level)")
        out.append("potions, non-item mythic bonuses, curses not written in the build: not counted")
        out.append(f"toggles: {sc.get('toggles') or 'none'} [D]; builder_fidelity: {fx.fidelity(self.ctx)}")
        out.append("attack_bonus: BAB + ability + enchant + effects + TWF penalty, residual against declared values reported by validate [M]")
        out.append("alacrity: buckets by weapon class, SWF feat line " + ("applied" if self.p("swf_alacrity") else "held back (PARAMS swf_alacrity off)")
                   + "; Haste exported apart as haste_pct [D]")
        return out

    def sheet(self) -> dict:
        """StatSheet complète (contrat §5)."""
        ctx = self.ctx
        gear_cov = dict(getattr(self.gear, "coverage", {}) or {})
        warnings = list(self.warnings) + list(getattr(self.gear, "warnings", []) or [])
        summary = {"stances": sorted(ctx.stances), "feats": sum(self.feat_count.values()),
                   "feat_names": dict(self.feat_count), "class_levels": dict(ctx.class_levels), "level": self.level,
                   "bab": ctx.bab, "abilities": dict(ctx.abilities_total), "fate_points": self.fate_points,
                   "pool_entries": len(self.pool), "armor_prr": getattr(self, "armor_prr", None),
                   "epic_hp_mode": EPIC_HP_MODE, "scenario": self.sc.get("name"), "assumptions": self.assumptions()}
        return {"values": self.values, "breakdowns": self.breakdowns, "levels": self.levels, "warnings": warnings,
                "coverage": {"build": {"warnings": len(getattr(self.build, "warnings", []) or []),
                                       "name": self.build.name}, "gear": gear_cov},
                "context": summary}
