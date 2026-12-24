"""Engine state, pool and context plumbing, abilities, BAB, feats and skills (the primitives every other part uses).

Mixin of ``engine._Engine``: methods use ``self`` state defined in ``base``."""
from __future__ import annotations

from collections import Counter

from .. import effects as fx
from .consts import (
    ABILITIES,
    ACP_MULTIPLIER,
    MAX_BAB,
    SKILL_ABILITY,
    SKILL_LEVEL_CAP,
    TRAINED_ONLY_SKILLS,
    _param,
)
from . import buildmemo, settleproof
from .helpers import _item_in, named, synth, tome_cap


#: Builder XML spellings of a skill name that differ from the engine's (Arcane Trickster class skills, the Icy Pumpkin Coffee buff) [E, 2026-12-16].
_SKILL_ALIASES = {"Spellcraft": ("Spell Craft",)}


class BaseMixin:
    """Engine state, pool and context plumbing, abilities, BAB, feats and skills (the primitives every other part uses)."""

    def __init__(self, build, data, scenario: dict, gear, params: dict | None = None):
        self.build, self.data, self.sc = build, data, scenario
        self.gear = gear
        self.params = dict(params or {})
        self.assumed: list = []          # round-7 flags exported in values["assumed"]
        self._toggles: set | None = None
        self._ability_totals: dict | None = None     # engine loop 66: the six Breakdowns of the last ``refresh_abilities``
        self._ability_reuse: tuple | None = None     # engine loop 66: AbilityBonus signature at the end of a ``settle`` that proved them final
        self._grant_log: list | None = None     # engine loop 66: ``settle`` sets [granted feat names, pool signature before the first grant]
        self.reaper_assumed = False
        self.pool = fx.Pool()
        self.warnings: list = []
        self.levels: dict = {}
        self.breakdowns: dict = {}
        self.values: dict = {}
        self.level = int(getattr(build, "level", 36) or 36)
        self.feat_count: Counter = Counter()
        self.granted_done: set = set()
        self.ctx = fx.Context(total_level=self.level, data=data, race=build.race or "",
                              alignment=build.alignment or "", builder_fidelity=scenario.get("builder_fidelity", True))
        self.fate_points = 0.0
        # Engine loop 44: armed by ``compute_offense`` inside ``compute_values`` only (see there): Entry -> pristine row (``Pool.total(memo=)``), skill -> total
        self._values_run = False
        self._row_memo: dict | None = None
        self._skill_memo: dict | None = None

    def p(self, name: str):
        """PARAMS value with the per-call override."""
        return _param(name, self.params)

    def flag(self, name: str) -> None:
        """Adds a flag to ``values["assumed"]`` (once)."""
        if name not in self.assumed:
            self.assumed.append(name)

    # ----- avertissements / niveaux
    def warn(self, text: str) -> None:
        """Ajoute un avertissement sans doublon."""
        if text not in self.warnings:
            self.warnings.append(text)

    def mark(self, stat: str, level: str) -> None:
        """Niveau de preuve d'une statistique."""
        self.levels[stat] = level

    # ----- cumul
    def total(self, types, affects=None, base_extra: float = 0.0, key: str | None = None, memo: dict | None = None):
        """``Pool.total`` sur le contexte courant ; enregistre le détail sous `key` si fourni (`memo` : voir ``Pool.total``)."""
        if types.__class__ is not set:
            types = {types} if isinstance(types, str) else set(types)
        bd = self.pool.total(types, self.ctx, affects, base_extra, self._row_memo if memo is None else memo)
        if key:
            self.breakdowns[key] = bd.contributions
        return bd

    # ================================================================== niveaux et classes
    def setup_levels(self) -> None:
        """Niveaux de classe (héroïques + Epic + Legendary) et classes de base dans le contexte."""
        ctx, build = self.ctx, self.build
        levels = dict(build.class_levels or {})
        epic = max(0, min(self.level, 30) - 20)
        legendary = max(0, self.level - 30)
        if epic:
            levels["Epic"] = epic
        if legendary:
            levels["Legendary"] = legendary
        ctx.class_levels = levels
        base: dict = {}
        for cls, n in levels.items():
            info = self.data.classes.get(cls, {})
            owner = info.get("base_class") or cls
            base[owner] = base.get(owner, 0) + n
        ctx.base_class_levels = base
        ctx.classes_by_level = list(build.classes_by_level or [])
        ctx.starting_world = None

    def class_info(self, name: str) -> dict:
        """Dict de classe du cache ({} si inconnue)."""
        return self.data.classes.get(name, {})

    # ================================================================== caractéristiques
    def ability_components(self) -> dict:
        """Composantes de base de chaque caractéristique (base, racial, tome, montées) [E] §5.1."""
        build, race = self.build, self.data.races.get(self.build.race or "", {})
        out: dict = {}
        base_stats = build.base_stats
        if not base_stats:
            self.warn("[stats] creation ability scores unknown: 8 everywhere (level D)")
        for short, full in ABILITIES:
            ups = sum(1 for lv, ab in (build.ability_level_ups or {}).items() if ab == full and int(lv) <= self.level)
            tome = (build.tomes or {}).get(full, 0) or 0
            out[full] = {"base": (base_stats or {}).get(full, 8), "racial": (race.get("abilities") or {}).get(short, 0),
                         "tome": min(tome, tome_cap(self.level)), "level_up": ups}
        return out

    def add_ability_sources(self) -> None:
        """Ajoute au pool (liste « other ») les composantes de caractéristiques."""
        self.ab_parts = self.ability_components()
        for full, parts in self.ab_parts.items():
            for label, bonus, key in (("Base (point buy)", "Base", "base"), ("Racial", "Racial", "racial"),
                                      ("Tome", "Inherent", "tome"), ("Level Up", "Level Up", "level_up")):
                if parts[key]:
                    self.pool.add(synth(["AbilityBonus"], bonus, parts[key], [full], display=f"{label}: {full}"),
                                  "other", label)
        self.ctx.abilities_base = {full: float(sum(p.values())) for full, p in self.ab_parts.items()}

    def refresh_abilities(self) -> bool:
        """Recalcule les totaux de caractéristiques ; renvoie vrai si un total a changé."""
        changed = False
        self._ability_reuse = None      # the reuse tag of ``settle`` describes the totals of the last refresh only (engine loop 73)
        kept = self._ability_totals = {}
        for _, full in ABILITIES:
            bd = kept[full] = self.total({"AbilityBonus"}, _item_in(full))
            tot = bd.total
            if self.ctx.abilities_total.get(full) != tot:
                changed = True
            self.ctx.abilities_total[full] = tot
        return changed

    def mod(self, full: str) -> int:
        """Modificateur de caractéristique (total courant) [E]."""
        return fx.base_stat_to_bonus(self.ctx.abilities_total.get(full, self.ctx.abilities_base.get(full, 10)))

    # ================================================================== BAB
    def compute_bab(self) -> int:
        """BAB = somme des BAB de classe tronqués par classe, plafonné à 25 [E] §5.2."""
        total = 0
        for cls, n in self.ctx.class_levels.items():
            table = self.class_info(cls).get("bab") or []
            if table:
                total += int(table[min(n, len(table) - 1)])
        bab = min(MAX_BAB, total)
        if self.total({"OverrideBAB"}).total > 0:
            bab = max(bab, min(MAX_BAB, self.level))
        self.ctx.bab = bab
        return bab

    # ================================================================== sources : dons
    def feat_of(self, name: str) -> dict | None:
        """Don du cache par nom (None si inconnu)."""
        return self.data.feats.get(name.strip()) if name else None

    def add_feat_count(self, name: str, n: int = 1, cap: bool = True) -> None:
        """Compte `n` exemplaires du don `name` (borné par ``max_times``)."""
        feat = self.feat_of(name)
        if feat is None:
            return
        have = self.feat_count[feat["name"]] + n
        top = int(feat.get("max_times") or 1)
        self.feat_count[feat["name"]] = min(have, top) if cap else have

    def collect_feats(self) -> None:
        """Dons automatiques (race, classes, pseudo-dons), choisis et vies passées."""
        data, build = self.data, self.build
        self.add_feat_count("Attack")
        self.add_feat_count("Heroic Durability")
        race = data.races.get(build.race or "", {})
        if not race:
            self.warn(f"[race] race not in the cache: {build.race!r}")
        for af in race.get("auto_feats") or ():
            self.add_feat_count(af["feat"])
        for cls, n in self.ctx.class_levels.items():
            for af in self.class_info(cls).get("auto_feats") or ():
                if af["level"] <= n:
                    self.add_feat_count(af["feat"])
        lives: dict = {}
        if any((build.past_lives or {}).values()):
            try:
                from .. import buildmodel
                lives = buildmodel.past_life_feats(build, data)
            except Exception as exc:       # noqa: BLE001 - past-life parsing of any build must degrade to a warning, never abort the sheet
                self.warn(f"[past_lives] past lives not read: {exc}")
        for name, n in lives.items():
            self.add_feat_count(name, int(n))
        if self.completionist():
            self.add_feat_count("Completionist")
        if self.racial_completionist():
            self.add_feat_count("Racial Completionist")
        self.add_improved_heroic_durability()
        for f in build.feats or ():
            if f.get("unresolved"):
                continue
            name = f.get("name") or ""
            if self.feat_of(name) is None:
                self.warn(f"[feats] feat not in the cache: {name!r}")
                continue
            self.add_feat_count(name)
        self.add_destiny_claim_feats()
        self.ctx.feats = dict(self.feat_count)
        self.ctx.feats_trained = None
        self.ctx.feats_pre_grant = dict(self.feat_count)   # before expand_granted_feats: the "Feat" requirement reads this one

    def add_destiny_claim_feats(self) -> None:
        """One level-0 claim feat per distinct destiny tree of the build (``EpicDestinyTree`` acquire: +3 Fate Points, the DestinyTree effect) [E: Feats.xml].
        build.txt and hub builds never list them, the .DDOBuild import does: ``add_feat_count`` caps at ``max_times``, so a listed one is not doubled."""
        for tree in dict.fromkeys(e.get("tree") for e in self.build.destinies or ()):
            feat = self.feat_of(tree) if tree else None
            if feat is not None and feat.get("acquire") == "EpicDestinyTree":
                self.add_feat_count(tree)

    #: Classes sans niveau héroïque : pas de « Improved Heroic Durability » ni d'exigence de Completionist [E].
    NOT_HEROIC = frozenset({"Epic", "Legendary", "Unknown"})

    def completionist(self) -> bool:
        """Exigence dynamique de « Completionist » : une vie passée par classe de base ou archétype [E].

        ``DDOBuilder.cpp:553-611`` : pour chaque groupe (classe de base + archétypes de même ``BaseClass``) une exigence
        « une parmi » ``Past Life: <classe>`` / ``Past Life: <base> - <archétype>`` (>= 1). Le don est accordé par
        ``Build.cpp:2545-2570`` si son acquisition automatique (niveau >= 3) et ces exigences sont remplies.
        """
        have = (self.build.past_lives or {}).get("class") or {}
        groups: dict = {}
        for name, cls in self.data.classes.items():
            if name in self.NOT_HEROIC or cls.get("not_heroic"):
                continue
            groups.setdefault(cls.get("base_class") or name, []).append(name)
        return bool(groups) and self.level >= 3 and all(any(int(have.get(m, 0) or 0) >= 1 for m in members)
                                                        for members in groups.values())

    def racial_completionist(self) -> bool:
        """Exigence dynamique de « Racial Completionist » : 3 vies passées de chaque race non iconique [E].

        ``DDOBuilder.cpp:613-633`` : ``Past Life: <race>`` x 3 pour toute race ni iconique (``HasIconicClass``) ni sans
        vie passée. Évalué sur les données courantes du cache : un fichier enregistré avant l'ajout d'une race (Duergar)
        peut avoir eu le don quand le cache actuel ne l'accorde plus.
        """
        have = (self.build.past_lives or {}).get("race") or {}
        if have.get("Wood Elf"):        # shares the Past Life: Elf feat, so the lives add up (engine loop 97)
            have = {**have, "Elf": int(have.get("Elf", 0) or 0) + int(have["Wood Elf"] or 0)}
        needed = [n for n, r in self.data.races.items() if not r.get("iconic_classes") and not r.get("no_past_life")]
        return bool(needed) and all(int(have.get(n, 0) or 0) >= 3 for n in needed)

    def add_improved_heroic_durability(self) -> None:
        """« Improved Heroic Durability (<classe> N) » : +5 PV au niveau 5, 10 et 15 de chaque classe héroïque [E].

        ``Class.cpp:375-396`` crée un don par classe et par palier ; ``Build.cpp:2545-2570`` l'accorde quand la classe
        atteint ce niveau (``Requirement.cpp:813-832``).
        """
        feat = self.feat_of("Improved Heroic Durability")
        if feat is None:
            return
        for cls, n in sorted(self.ctx.class_levels.items()):
            if cls in self.NOT_HEROIC:
                continue
            for step in (5, 10, 15):
                if n >= step:
                    nm = f"Improved Heroic Durability ({cls} {step})"
                    for eff in feat.get("effects") or ():
                        self.pool.add(named(eff, nm), "feat", f"Feat: {nm}")

    def add_feat_effects(self, name: str, n: int, source_prefix: str = "Feat") -> None:
        """Ajoute `n` fois les effets du don `name` (origine « feat »), en rejouant le bloc compilé de (don, n, préfixe, valeur Docent) (engine loop 80)."""
        feat = self.feat_of(name)
        if feat is None:
            return
        docent_value = self.docent_body_value(feat["name"])

        def direct(pool, _flag):
            for _ in range(n):
                for eff in feat.get("effects") or ():
                    if docent_value is not None and self.is_feat_armor_row(eff, docent_value):
                        continue
                    pool.add(named(eff, feat["name"]), "feat", f"{source_prefix}: {feat['name']}")

        blk = buildmemo.block(self, ("feat", feat["name"], n, source_prefix, docent_value), direct, fx.compile_add)
        if blk is None:
            direct(self.pool, None)
        else:
            self.pool.add_compiled(blk[1])

    DOCENT_FEAT_KEY = {"Adamantine Body": "adamantine_body", "Mithral Body": "mithral_body"}

    def docent_body_value(self, feat_name: str):
        """Armor value a worn Docent supplies for the Body feat ``feat_name`` (a number), else ``None``."""
        key = self.DOCENT_FEAT_KEY.get(feat_name)
        armor = getattr(getattr(self, "gear", None), "armor", None)
        if not key or not armor:
            return None
        value = (armor.get("data") or {}).get(key)
        return value if value and not isinstance(value, bool) else None

    @staticmethod
    def is_feat_armor_row(eff: dict, docent_value) -> bool:
        """True for the feat's own ACBonus "Armor" row when the Docent value is at least as large.

        [E+M] Both rows have the bonus type Armor, which is Highest Only in the game: the tooltip of the Plasma Core wearer shows 26 (Docent)
        + 15, not 26 + 8 + 15 (frame Dw-84eYpvQ8). The Builder keeps feat and item lists apart (BreakdownItem.cpp:195-203) and would sum them,
        so the feat row is left out here instead of being summed, only when the Docent value wins the Highest Only comparison."""
        if (eff.get("types") or []) != ["ACBonus"] or eff.get("bonus") != "Armor" or eff.get("percent"):
            return False
        amounts = eff.get("amount") or eff.get("amounts") or []
        try:
            first = float(amounts[0] if isinstance(amounts, (list, tuple)) else amounts)
        except (TypeError, ValueError, IndexError):
            return False
        return float(docent_value) >= first

    def add_feats_to_pool(self) -> None:
        """Pousse dans le pool les effets de tous les dons comptés (deux passes : voir ``settle``)."""
        for name, n in self.feat_count.items():
            if name not in self.pooled_feats:
                self.add_feat_effects(name, n)
                self.pooled_feats[name] = n

    # ================================================================== GrantFeat
    def expand_granted_feats(self) -> bool:
        """Applique les effets ``GrantFeat`` dont les conditions sont remplies ; vrai si du nouveau."""
        changed = False
        pre_grant = self.ctx.feats_pre_grant
        for entry in self.pool.select({"GrantFeat"}):
            key = id(entry)
            # The grant chains (Shadowdancer: The Darkest Luck grants Evasion, then Improved Evasion once Evasion is owned) read the
            # feats from ANY source: only the other effects' "Feat" requirement is cut from the enhancement grants.
            self.ctx.feats_pre_grant = None
            try:
                met = fx.reqs_met(entry.effect.get("reqs"), self.ctx)
            finally:
                self.ctx.feats_pre_grant = pre_grant
            if entry.origin == "item" or not met:
                continue
            n_done = self.granted_done_n.get(key, 0)
            if n_done >= entry.stacks:
                continue
            self.granted_done_n[key] = entry.stacks
            for name in entry.effect.get("items") or ():
                feat = self.feat_of(name)
                if feat is None:
                    continue
                room = int(feat.get("max_times") or 1) - self.feat_count[feat["name"]]
                add = min(entry.stacks - n_done, room)   # un don déjà possédé n'est pas compté deux fois
                if add <= 0:
                    continue
                self.feat_count[feat["name"]] += add
                log = self._grant_log
                if log is not None:
                    if log[1] is None:
                        log[1] = settleproof.pool_signature(self.pool)     # before the first entry a grant adds
                    log[0].append(feat["name"])
                self.add_feat_effects(feat["name"], add, "Granted")
                changed = True
        if changed:
            self.ctx.feats = dict(self.feat_count)
        return changed

    # ================================================================== compétences
    def skill_ranks(self) -> dict:
        """Rangs investis par compétence (grille ddobuildhub), classe = 1 point/rang, hors classe = 1/2 [E] §5.10."""
        raw_grid = (self.build.raw or {}).get("skills_grid")
        # [E] un .DDOBuild sans TrainedSkill est une grille connue et vide (0 rang) ; seul l'absence de grille (ddobuildhub
        # sans champ skills) déclenche l'hypothèse de rangs maximaux [D].
        self.skills_known = isinstance(raw_grid, dict)
        grid = raw_grid or {}
        cbl = list(self.build.classes_by_level or [])
        ranks: dict = {}
        for skill, points in grid.items():
            total = 0.0
            for i, p in enumerate(points or ()):
                cls = cbl[i] if i < len(cbl) else None
                class_skills = self.class_info(cls).get("class_skills") if cls else None
                total += p if (class_skills is None or skill in class_skills or any(
                    alias in class_skills for alias in _SKILL_ALIASES.get(skill, ()))) else p / 2.0
            ranks[skill] = total
        return ranks

    def skill_total(self, skill: str) -> float:
        """Total d'une compétence : rangs + modificateur + effets SkillBonus (+ SkillBonusAbility).

        [E] A trained-only skill (TRAINED_ONLY_SKILLS) with 0 ranks, grid known, is 0 whole (ability modifier and SkillBonus included): the planner
        snapshots (tests/engine/fixtures/ddo-builds: yings, zentek, kemton, "Untrained - trained-only skill with 0 ranks", total 0, no [Skill] row in
        the Sonic/spell power breakdown) and the ddowiki Skills table (Usable while untrained: No); [M] tooltip frame OE-OJHhfuB0 w95/f_00131
        (cleric CHA 14, 0 Perform ranks: Sonic 0 while untrained Repair shows -1 = its INT mod). The 0 of Sonic is inferred from that one frame."""
        memo = self._skill_memo
        if memo is not None:
            hit = memo.get(skill)
            if hit is not None:
                return hit
            memo[skill] = value = self._skill_total(skill)
            return value
        return self._skill_total(skill)

    def _skill_total(self, skill: str) -> float:
        """The computation of :meth:`skill_total`."""
        ability = SKILL_ABILITY.get(skill)
        rank = self.ranks.get(skill)
        if rank is None:
            # grille de compétences connue : une compétence absente n'a aucun rang ; grille inconnue : rangs
            # maximaux supposés pour les compétences qui comptent pour le build [D]
            rank = 0 if (self.ranks or self.skills_known) else (
                3 + min(self.level, SKILL_LEVEL_CAP) if (skill in self.assumed_skills and self.p("assume_skill_ranks")) else 0)
            if not (self.ranks or self.skills_known) and skill in self.assumed_skills:
                self.warn("[skills] skill grid missing: maximum ranks assumed (level D)")
                self.flag("skills_assumed")
        if skill in TRAINED_ONLY_SKILLS and rank == 0 and (self.ranks or self.skills_known):
            return 0.0
        mod = self.mod(ability) if ability else 0
        # [E] a SkillBonus whose Item is the governing ability name applies to every skill of that ability ("+3 alchemical
        # bonus to your Strength based skills", the Bull's / Cat's / Eagle's / Fox's Skill potions); the Builder XML spells
        # Spellcraft "Spell Craft" in some entries, 2026-12-16
        names = {skill, *_SKILL_ALIASES.get(skill, ())}
        if ability:
            names.add(ability)
        bonus = self.total({"SkillBonus"}, _item_in(*names)).total
        if ability:
            bonus += self.total({"SkillBonusAbility"}, _item_in(ability)).total
        if skill in ACP_MULTIPLIER:
            bonus += self.armor_check_penalty() * ACP_MULTIPLIER[skill]
        # [E] Builder skill total = ranks + ability mod + tome + effects - 1 per negative level (the same NegativeLevel pool that
        # lowers saves and HP); the sum is exact, the tome level cap is the ability-tome cap reused [M] (skill tomes carry a level
        # cap in game, its table is not in the data), 2026-12-16
        tome = ((self.build.raw or {}).get("skill_tomes") or {}).get(skill, 0) or 0
        bonus += min(tome, tome_cap(self.level)) - self.total({"NegativeLevel"}).total
        return rank + mod + bonus

    def armor_check_penalty(self) -> float:
        """Armor check penalty on Balance / Hide / Jump / Move Silently / Swim / Tumble (<= 0): armor side + shield side, each capped at 0 [M].

        [M] frame MC2-LBi392Y f_00280 (S-0322): Balance -7 = DEX 2 + epic 5 - 14, Jump and Tumble carry the same -14, Bluff / Diplomacy none; -14 is
        the frame-confirmed SUM (armor -5 and tower shield -9 is a reading, not a verified split). Sides: ArmorCheckPenalty (armor, feats such as
        Adamantine Body -5, Vanguard reductions +1..+3) and ArmorCheckPenaltyShield (the shield's own penalty and shield-side reductions), per
        the Builder's two effect types; a reduction on one side never offsets the other side. Callers multiply it per skill (ACP_MULTIPLIER: Swim x2)."""
        memo = self._skill_memo
        if memo is not None and "\0acp" in memo:
            return memo["\0acp"]
        armor = min(0.0, self.total({"ArmorCheckPenalty"}, key="armor_check_penalty.armor").total)
        shield = min(0.0, self.total({"ArmorCheckPenaltyShield"}, key="armor_check_penalty.shield").total)
        if memo is not None:
            memo["\0acp"] = armor + shield
        return armor + shield
