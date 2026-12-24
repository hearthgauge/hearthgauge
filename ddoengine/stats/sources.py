"""Effect sources: enhancement / destiny / Reaper tree entries, resolved gear and reference kit, scenario and guild buffs.

Mixin of ``engine._Engine``: methods use ``self`` state defined in ``base``."""
from __future__ import annotations

import copy
import re
from collections import Counter

from .. import effects as fx
from . import buildmemo
from .consts import GUILD_LEVEL_DEFAULT, HASTE_BUFFS, SPELL_BUFF_FALLBACK
from .helpers import named, pick_selection, simulate_purchase, simulate_purchase_at_level, synth

_GEAR_MEMO: dict = {}


def _gear_copy(g):
    """A private copy of a resolved ``GearResult`` for :meth:`_Engine.resolve_gear`'s memo: deep, except the item dicts of the
    cache (``slots[*]["data"]``), which are shared with ``data.items`` in any case. Cheaper than ``gear.resolve`` (parse, name
    matching, augment placement, set tiers) and safe against a caller that mutates the result."""
    memo = {id(ent["data"]): ent["data"] for ent in (g.slots or {}).values() if isinstance(ent, dict) and isinstance(ent.get("data"), dict)}
    if hasattr(type(g), "__deepcopy__"):
        return copy.deepcopy(g, memo)
    y = type(g).__new__(type(g))
    memo[id(g)] = y
    y.__dict__.update(_fast_deepcopy(g.__dict__, memo))
    return y


_ATOMS = frozenset({str, int, float, bool, type(None), bytes, complex})


def _fast_deepcopy(x, memo: dict):
    """Same algorithm as ``buildmodel._fast_copy`` (kept apart to add no module-level import between engine modules): a fix to one belongs in both.
    ``copy.deepcopy(x, memo)`` for the plain containers of a ``GearResult`` (dict, list, tuple, set), with the same memo semantics (shared
    sub-objects stay shared, a memoised object is returned as is, a tuple of unchanged members is returned itself); any other type goes to
    ``copy.deepcopy`` with the same memo. [C] engine loop 23, 2026-12-08: about 2.5x faster than ``copy.deepcopy`` on these dicts (no
    per-element ``__reduce_ex__`` / dispatch lookups), ``test_buildopt.ScorerCpuTests.test_gear_copy_equals_deepcopy_and_shares_nothing_mutable`` compares it with ``copy.deepcopy`` by pickled form."""
    t = type(x)
    if t in _ATOMS:
        return x
    i = id(x)
    y = memo.get(i, memo)                         # ``memo`` itself is the "missing" marker: it is never a memoised copy
    if y is not memo:
        return y
    if t is dict:
        y = memo[i] = {}
        for k, v in x.items():
            y[_fast_deepcopy(k, memo)] = _fast_deepcopy(v, memo)
        return y
    if t is list:
        y = memo[i] = []
        for v in x:
            y.append(_fast_deepcopy(v, memo))
        return y
    if t is tuple:
        items = [_fast_deepcopy(v, memo) for v in x]
        y = memo.get(i, memo)
        if y is not memo:
            return y
        for a, b in zip(x, items):
            if a is not b:
                y = tuple(items)
                break
        else:
            y = x
        memo[i] = y
        return y
    return copy.deepcopy(x, memo)


def reset_gear_memo() -> None:
    """Forget the resolved gear texts (tests that patch gear data or alias tables)."""
    _GEAR_MEMO.clear()


#: Timed Morale doublestrike clicks the Builder XML applies as permanent sheet effects (Shintao / Henshin Mystic Quick Strike: "You gain a 25% Morale bonus to
#: Doublestrike for 10 seconds", cooldown 12 s, ``ApplyAsItemEffect``). Outside ``builder_fidelity`` they are left off the sheet: ``actives`` prices them at their real
#: uptime (min(1, duration / cooldown) = 10 s per 12 s, the click's own cost included) and the sheet-only figure is flagged ``timed_click_unapplied=...``.
#: [E] text and effect rows in data/cache/trees.json (Monk_Shintao.tree.xml 811-838); the uptime shape is [M]; 2026-12-06.
BUILDER_PARITY_PROFILES = frozenset({"P0", "P_parity"})      # [D] parity.snapshot_scenario uses P0; P_parity is the documented parity profile, 2026-12-06
TIMED_CLICK_TYPES = frozenset({"Doublestrike", "Doubleshot"})
_TIMED_CLICK_TEXT = re.compile(r"\bfor\s+(\d+)\s*(?:seconds?|secs?)\b", re.I)
_TIMED_CLICK_CD = re.compile(r"Cooldown:?\s*(\[[\d/ ]+\]|\d+)\s*(?:seconds?|secs?)", re.I)


def is_timed_click_effect(item: dict, eff: dict) -> bool:
    """True for a Morale Doublestrike / Doubleshot effect of a clickie tree item whose text gives a duration SHORTER than its cooldown (a timed buff with an
    uptime under 100 % that the XML applies permanently). Vistani Rapid Attack (10 s every 10 s, "Can be kept up 100%") stays on the sheet."""
    if not item.get("clickie") or str(eff.get("bonus")) != "Morale" or not eff.get("as_item"):
        return False
    if not eff.get("types") or not set(eff["types"]) <= TIMED_CLICK_TYPES:
        return False
    text = re.sub(r"\s+", " ", str(item.get("description") or ""))
    md, mc = _TIMED_CLICK_TEXT.search(text), _TIMED_CLICK_CD.search(text)
    if not md or not mc:
        return False
    cds = [float(x) for x in re.findall(r"\d+", mc.group(1))]
    return float(md.group(1)) < min(cds)


class SourcesMixin:
    """Effect sources: enhancement / destiny / Reaper tree entries, resolved gear and reference kit, scenario and guild buffs."""

    def timed_clicks_off_sheet(self) -> bool:
        """True when timed clicks the Builder applies permanently are left off the sheet (``actives`` prices their uptime).

        ``scenario["timed_click_unapplied"]`` (bool) decides when present; otherwise on, except for the Builder-parity profiles (``BUILDER_PARITY_PROFILES``:
        their figures are compared with the Builder's own, which applies them) [D default, 2026-12-06]. ``builder_fidelity`` cannot decide: the
        clean-room and as-played profiles carry it too."""
        want = self.sc.get("timed_click_unapplied")
        return bool(want) if want is not None else self.sc.get("name") not in BUILDER_PARITY_PROFILES

    # ================================================================== sources : arbres
    def tree_item(self, tree: dict, entry: dict) -> dict | None:
        """Élément d'arbre correspondant à une entrée du build (interne, puis nom)."""
        items = tree.get("items") or []
        internal = entry.get("internal")
        if internal:
            for it in items:
                if it.get("internal") == internal and it.get("name") == entry.get("item"):
                    return it
            for it in items:
                if it.get("internal") == internal:
                    return it
        for it in items:
            if it.get("name") == entry.get("item"):
                return it
        return None

    def add_tree_entries(self, entries, label: str) -> None:
        """Effets des améliorations rang par rang, avec leur sélection (§4.5)."""
        applied: Counter = Counter()
        for entry in entries or ():
            if entry.get("unresolved"):
                continue
            tree = self.data.trees.get(entry.get("tree"))
            if tree is None:
                continue
            item = self.tree_item(tree, entry)
            if item is None:
                self.warn(f"[trees] enhancement not found: {entry.get('tree')} / {entry.get('item')}")
                continue
            ranks = int(entry.get("ranks") or 0)
            sel = None
            if entry.get("selection"):
                sel = next((s for s in item.get("selections") or () if s.get("name") == entry["selection"]), None)
                if sel is None:
                    self.warn(f"[trees] selection not found: {entry['item']} / {entry['selection']}")
            key = (entry["tree"], item["name"])
            start = applied[key]
            applied[key] = start + ranks
            off = self.timed_clicks_off_sheet()
            seln = entry["selection"] if sel else None

            def direct(pool, flag, item=item, sel=sel, entry=entry, start=start, ranks=ranks, off=off):
                for r in range(start + 1, start + ranks + 1):
                    src = f"{label}: {entry['tree']} / {item['name']}" + (f" ({entry['selection']})" if sel else "") + f" r{r}"
                    shown = item["name"] + (f": {entry['selection']}" if sel else "")      # EnhancementTreeItem::Name(selection)
                    for eff in item.get("effects") or ():
                        if eff.get("rank") in (None, r):
                            if off and is_timed_click_effect(item, eff):
                                flag("timed_click_unapplied=" + item["name"])     # priced by actives at its uptime, not permanent on the sheet
                                continue
                            pool.add(named(eff, shown), "feat", src)
                    if sel is not None:
                        for eff in sel.get("effects") or ():
                            if eff.get("rank") in (None, r):
                                pool.add(named(eff, shown), "feat", src)

            blk = buildmemo.block(self, ("tree", label, entry["tree"], item["name"], id(item), id(sel), seln, start, ranks, off), direct, fx.compile_add) if ranks else None
            if blk is None:
                direct(self.pool, self.flag)
            else:
                self.pool.add_compiled(blk[1])
                for name in blk[2]:
                    self.flag(name)
            if ranks:
                skey = (entry["tree"], item["name"], entry.get("selection") if sel else None)
                self.ctx.enhancements[skey] = self.ctx.enhancements.get(skey, 0) + ranks
                self.ctx.ap_by_tree[entry["tree"]] = self.ctx.ap_by_tree.get(entry["tree"], 0) + int(entry.get("ap") or 0)

    def reaper_entries(self) -> list:
        """Arbres Reaper du build, sinon achat simulé ``scenario["reaper_points"] = {arbre: PA}`` [D].

        Les builds ddobuildhub n'ont pas d'arbres Reaper (src#maint-notes-buildmodel) : sans hypothèse du scénario,
        aucun effet Reaper n'est compté (écart systématique attendu en Reaper).
        """
        # Reaper leveling (skull > 0 and the purchase level set by reaper_leveling.scenario_overrides, which also sets reaper_points even as {}):
        # the simulated purchase replaces the build's own trees, so "none" / "some" / "max" mean the same at level 36 as below it. The
        # reaper_points key alone is not the marker: P_parse and P_endgame carry it at skull 6 and keep the build's own trees.
        profile = self.sc.get("reaper_points_level") is not None and int(self.sc.get("skull") or 0) > 0
        if self.build.reaper and not profile:
            return list(self.build.reaper)
        points = self.sc.get("reaper_points") or {}
        if points:
            self.reaper_assumed = True
        out: list = []
        # [D, 2026-12-16] selection policy of the simulated purchase: a caster role (scenario["reaper_caster"], set by reaper_leveling.scenario_overrides)
        # takes MRR on Bulwark/Shroud, anyone else PRR (see helpers.pick_selection). Without the key (hand-made scenario) the points stand in for
        # the role: more points in Dire Thaumaturge than in Dread Adversary means a caster.
        flag = self.sc.get("reaper_caster")
        caster = bool(flag) if flag is not None else int(points.get("Dire Thaumaturge") or 0) > int(points.get("Dread Adversary") or 0)
        abilities = getattr(getattr(self, "ctx", None), "abilities_base", None) or {}

        def pick(item, caster=caster, abilities=abilities):
            return pick_selection(item, caster, abilities)
        for name, budget in points.items():
            tree = self.data.trees.get(name)
            if tree is None or tree.get("kind") != "reaper":
                self.warn(f"[reaper] unknown Reaper tree: {name!r}")
                continue
            lvl = self.sc.get("reaper_points_level")
            out += simulate_purchase(tree, int(budget), pick) if lvl is None else simulate_purchase_at_level(tree, int(budget), int(lvl), pick)
        return out

    # ================================================================== sources : équipement
    def resolve_gear(self) -> None:
        """Résout l'équipement du build si aucun `GearResult` n'est fourni.

        Clés de scénario lues (toutes facultatives) : ``gear_set`` (nom ou indice ; sans lui, jeu choisi par
        ``gear.auto_gear_set`` quand le build vient de ddobuildhub ou d'un ``build.txt``), ``rare``, ``gear_guess``
        (seuil de similarité, voir ``gear.resolve``), ``reference_kit`` (voir :meth:`apply_reference_kit`).
        """
        if self.gear is not None:
            return
        from .. import gear as gearmod
        text = getattr(self.build, "gear_text", None)
        if not text:
            self.warn("[gear] no equipment in the build: sheet without items")
            self.gear = gearmod.GearResult()
            self.gear.coverage = gearmod._finish(gearmod._empty_stats())
            self.gear.coverage["profile"] = gearmod.gear_profile(self.gear)
            self.gear.coverage["gear_sets"] = []
            self.apply_reference_kit()
            return
        entries = gearmod.parse(text)
        if not entries:
            self.warn("[gear] equipment text not recognised (prose format?): sheet without items")
        data = self.data
        raw = getattr(self.build, "raw", None) or {}
        embedded = raw.get("embedded_items") or {}
        if embedded:
            # [D] frozen item copies of a .DDOBuild file, used only for names the cache lacks (ddobuild_import)
            import copy
            data = copy.copy(data)
            data.items = {**data.items, **embedded}
        gear_set = self.sc.get("gear_set")
        if gear_set is None and not embedded and not raw.get("gear_set"):
            gear_set = "auto"       # an imported file names its active set; a ddobuildhub page does not
        rare = self.sc.get("rare", False)
        key = None
        if entries and not embedded:
            try:
                key = (text, self.level, id(data), gear_set, rare if isinstance(rare, (bool, int, float, str, type(None))) else repr(sorted(rare)),
                       self.sc.get("gear_guess"))
                hash(key)
            except TypeError:
                key = None
        hit = _GEAR_MEMO.get(key) if key is not None else None
        if hit is not None and hit[0] is data and hit[1] is gearmod._INDEX_CACHE.get(id(data)):
            self.gear = _gear_copy(hit[2])
        else:
            self.gear = gearmod.resolve(entries, self.level, data, gear_set=gear_set, rare=rare, guess=self.sc.get("gear_guess"))
            if key is not None:
                if len(_GEAR_MEMO) >= 256:
                    _GEAR_MEMO.clear()
                # the name index is part of the key by identity: a correction or an extra-item merge rebuilds it (gear._INDEX_CACHE)
                _GEAR_MEMO[key] = (data, gearmod._INDEX_CACHE.get(id(data)), _gear_copy(self.gear))
        self.apply_reference_kit()

    def drop_unwearable_gear(self) -> None:
        """Remove the items the build's race cannot wear (item ``Requirements``: Race, RaceConstruct, NotConstruct) [E].

        The Builder lists such items and the game refuses them, so their effects, armor, shield and weapon values must not reach the
        sheet (review finding F4, 2026-11-06: a Gnome in a construct-only armor read +27 AC and +15 weapon damage). The race is known
        here; a requirement on a feat from ANY source (FeatAnySource) depends on feats granted later, so it is left to the lazy gate
        ``gear._gate`` (every effect of the item carries the requirements and is judged on the stabilised context) and only reported
        by :meth:`warn_gated_gear`. A dropped item is no longer a set piece: its sets are taken out of ``set_counts`` and the tiers are recomputed
        from the pieces that stay (engine loop 137; a FeatAnySource-gated piece still counts, level D)."""
        from .. import gear as gearmod
        g = self.gear
        bad: dict = {}
        for slot, ent in (g.slots or {}).items():
            reqs = gearmod._item_requirements(ent.get("data"))
            if not reqs:
                continue
            early = {"all": [r for r in reqs["all"] if r.get("type") != "FeatAnySource"],
                     "one_of": [grp for grp in reqs["one_of"] if not any(r.get("type") == "FeatAnySource" for r in grp)],
                     "none_of": reqs["none_of"]}
            if not fx.reqs_met(early, self.ctx):
                bad[slot] = (ent.get("item"), early)
        if not bad:
            return
        g = copy.copy(g)
        lost = Counter(n for slot in bad for n in ((g.slots[slot].get("sets") if "sets" in g.slots[slot] else
                                                    (g.slots[slot].get("data") or {}).get("set_bonuses")) or ()))
        g.slots = {k: v for k, v in g.slots.items() if k not in bad}
        g.effects = [(e, src) for e, src in g.effects if g.source_slots.get(src) not in bad]
        if "Armor" in bad:
            g.armor = None
        if "Weapon1" in bad:
            g.weapon_main = None
        if "Weapon2" in bad:
            g.weapon_off = g.shield = None
        for slot, (name, early) in bad.items():
            need = "; ".join(f"{r.get('type')}{'(' + '/'.join(map(str, r.get('item') or [])) + ')' if r.get('item') else ''}"
                             for r in list(early["all"]) + [x for grp in early["none_of"] for x in grp])
            msg = (f"[gear.requirement] {name} in {slot} cannot be used by a {self.ctx.race or '?'} (requirements: {need or 'see item'}): "
                   "its effects, armor and weapon values are ignored [E]")
            self.warn(msg)
        if lost:
            counts = dict(g.set_counts)
            for n, c in gearmod._canonical_set_counts(dict(lost), self.data, counts).items():
                if counts.get(n, 0) - c > 0:
                    counts[n] = counts[n] - c
                else:
                    counts.pop(n, None)
            g.set_counts = counts
            g.effects = list(g.effects)
            gearmod._strip_set_effects(g)
            gearmod._apply_set_tiers(g, self.data)
        self.gear = g

    def warn_gated_gear(self) -> None:
        """After the context settled: report items whose FeatAnySource requirement is unmet (their effects are gated out already)."""
        from .. import gear as gearmod
        for slot, ent in (self.gear.slots or {}).items():
            reqs = gearmod._item_requirements(ent.get("data"))
            if reqs and not fx.reqs_met(reqs, self.ctx):
                self.warn(f"[gear.requirement] {ent.get('item')} in {slot} needs a feat this build lacks (from any source): its effects are ignored [E]")

    def apply_reference_kit(self) -> None:
        """Replace missing or leveling-grade gear by the reference endgame kit of the build's engine, ONLY when asked.

        ``scenario["reference_kit"]`` : ``True`` (apply when ``gear.gear_adequate`` is false), ``"force"`` (always) or
        falsy (never, the default). ``scenario["reference_kit_engine"]`` pins the engine (``melee-twf``...) the
        kit is taken for; without it the engine is the one the unkitted run resolves (``detect_kit_engine``: the build's own
        gear, same scenario), never a re-detection on a naked sheet (EG-3). The kit is hypothetical gear [D]: ``coverage["reference_kit"]``
        says so, the original coverage is kept in ``coverage["reference_kit"]["replaced"]`` and a warning is added.
        """
        mode = self.sc.get("reference_kit")
        if not mode:
            return
        from .. import gear as gearmod
        before = dict(self.gear.coverage or {})
        if mode != "force" and gearmod.gear_adequate(before):
            self.gear.coverage["reference_kit"] = {"requested": True, "applied": False,
                                                   "reason": "the build's own gear is adequate"}
            return
        engine = self.detect_kit_engine(self.sc.get("reference_kit_engine"))
        kit = (gearmod.resolve_reference_kit(engine, self.level, self.data, max_ml=self.level if self.level < 36 else None)
               if engine else None)         # below level 36 the kit is made level-legal (gear NOTES, audit 6.3); at 36 it is bit-identical
        if kit is None:
            self.warn(f"[gear] reference kit requested but no kit for engine {engine!r}: sheet keeps the build's gear")
            self.gear.coverage["reference_kit"] = {"requested": True, "applied": False,
                                                   "reason": f"no kit for engine {engine!r}"}
            return
        kit.coverage["reference_kit"]["replaced"] = {k: before.get(k) for k in ("lines", "ratio", "profile", "gear_set")}
        kit.warnings.insert(0, f"[gear] REFERENCE KIT applied (engine {engine}, level D, pool {kit.coverage['reference_kit']['pool']} "
                               "KB builds): hypothetical gear, not the player's; the sheet is a like-for-like comparison, not a "
                               "measurement of this build's gear")
        self.gear = kit

    def detect_kit_engine(self, engine: str | None = None) -> str | None:
        """Engine whose reference kit is applied: ``engine`` when given, else the engine the UNKITTED run resolves (EG-3, round 8).

        ``engine`` pins the engine already resolved by the caller (``damage.detect_engine`` of the unkitted run, which carries the name hints and the
        role arbitration): it is returned as is and never re-detected, so a healer, a ki caster or a caster cannot become a melee build because its naked
        sheet holds no weapon. Without it the engine is detected on the build with its OWN gear and the same scenario (reference kit off): exactly the
        sheet the unkitted ranking prices. When that sheet has no weapon to read, a melee engine takes the weapon style of the build's style feats
        (``gear.melee_style_from_feats``, D). ``None`` when no engine is evidenced (the caller applies no kit)."""
        from .. import damage, gear as gearmod
        if engine:
            return engine
        sc = dict(self.sc, reference_kit=None)
        from . import _Engine
        own = _Engine(self.build, self.data, sc, self.gear)
        own.run()
        sheet = own.sheet()
        engine, _ = damage.detect_engine(self.build, sheet)
        if engine and engine.startswith("melee-") and not (sheet.get("values") or {}).get("weapon_main"):
            style = gearmod.melee_style_from_feats([f.get("name", "") for f in getattr(self.build, "feats", None) or ()])
            if style and style != engine:
                self.warn(f"[gear] no weapon to read: melee style {style} taken from the weapon-style feats (engine detection said {engine}) [D]")
                engine = style
        return engine

    def setup_gear_context(self) -> None:
        """Slots, armes, boucliers et compteurs de sets dans le contexte."""
        g, ctx = self.gear, self.ctx
        ctx.slots = dict(g.slots or {})
        ctx.set_counts = dict(g.set_counts or {})
        ctx.weapon_main = self._weapon_ctx(g.weapon_main)
        off = g.weapon_off if g.weapon_off else g.shield
        ctx.weapon_off = self._weapon_ctx(off)
        self._base_groups = {1: set(ctx.weapon_main.get("groups") or ()), 2: set(ctx.weapon_off.get("groups") or ())}

    def apply_group_weapon_effects(self) -> bool:
        """``AddGroupWeapon`` : les armes listées rejoignent un groupe tant que l'effet est actif [E].

        ``Build.cpp:5434-5480`` (``AddWeaponToGroup``) : ``Item[0]`` est le nom du groupe, les ``Item[1:]`` des TYPES
        d'arme (``Effect.cpp:143-160`` : « bad enum value » sinon) ; l'entrée porte les Requirements de l'effet. On
        recalcule à partir des groupes de base de l'arme à chaque passe (aucun groupe périmé) et le dict d'équipement
        n'est pas modifié. Renvoie vrai si un groupe a changé.
        """
        ctx, changed = self.ctx, False
        base = getattr(self, "_base_groups", None) or {}
        granted = {1: set(), 2: set()}
        # Engine loop 66: the requirements of an effect are tested only when it names the type of a wielded weapon (``reqs_met`` has no side
        # effect and the result of an effect no weapon matches was never read), instead of for every ``AddGroupWeapon`` effect of the pool.
        hands = [(idx, w, w.get("type")) for idx, w in ((1, ctx.weapon_main), (2, ctx.weapon_off)) if w and not w.get("empty") and idx in base]
        if hands:
            for e in (e.effect for e in self.pool.select({"AddGroupWeapon"})):
                items = e.get("items") or ()
                if len(items) > 1:
                    items = list(items)
                    hits = [idx for idx, _w, typ in hands if typ in items[1:]]
                    if hits and fx.reqs_met(e.get("reqs"), ctx):
                        for idx in hits:
                            granted[idx].add(items[0])
        for idx, w, _typ in hands:
            new = base[idx] | granted[idx]
            if new != set(w.get("groups") or ()):
                w["groups"] = new
                changed = True
        self._granted_groups = granted
        return changed

    def _weapon_ctx(self, w: dict | None) -> dict:
        """Arme -> ``{"type", "groups"}`` pour les Requirements ; un emplacement vide vaut le type ``Empty``.

        ``WeaponGroupings.xml`` met ``Empty`` dans les groupes Centered et SwashbucklingOffhand : sans main
        secondaire, un moine en tissu reste « Centered » [E].
        """
        if not w:
            groups = {g for g, members in (getattr(self.data, "weapon_groups", None) or {}).items() if "Empty" in members}
            return {"type": "Empty", "groups": groups | {"Empty"}, "name": None, "empty": True}
        return {"type": w.get("type"), "groups": set(w.get("groups") or ()), "name": w.get("name")}

    def add_gear_effects(self) -> None:
        """Effets de l'équipement, puis effets de base d'armure et de bouclier."""
        slots = getattr(self.gear, "source_slots", None) or {}
        for eff, src in self.gear.effects or ():
            self.pool.add(eff, "item", src, slot=slots.get(src))
        armor = self.gear.armor
        if armor:
            src = f"Item: {armor.get('name')}"
            self.add_armor_bonus_effects(armor, src)
            # [E] Build.cpp:5855-5863 (ApplyArmorEffects): ArmorCheckPenalty of the worn armor, bonus "Armor". A positive value in the data (5 items)
            # is clamped to 0 so it never offsets a real penalty (S35 verifier); reductions come from the feats / enchantments of the pool.
            if armor.get("check_penalty"):
                self.pool.add(synth(["ArmorCheckPenalty"], "Armor", min(0, armor["check_penalty"]),
                                    display=f"Armor check penalty: {armor.get('name')}"), "item", src)
            if armor.get("max_dex") not in (None, 0) or armor.get("type") in ("Light", "Medium", "Heavy"):
                self.pool.add(synth(["MaxDexBonus"], "Armor", armor.get("max_dex", 0) or 0,
                                    display=f"Max Dex: {armor.get('name')}"), "item", src)
        shield = self.gear.shield
        if shield:
            src = f"Item: {shield.get('name')}"
            if shield.get("shield_bonus"):
                self.pool.add(synth(["ACBonus"], "Shield", shield["shield_bonus"], display=f"Shield: {shield.get('name')}"), "item", src)
            # [E] the shield side has its own effect type (ArmorCheckPenaltyShield, ItemBuffs.xml:5374); the shield's own penalty is clamped like the armor's
            if shield.get("check_penalty"):
                self.pool.add(synth(["ArmorCheckPenaltyShield"], "Shield", min(0, shield["check_penalty"]),
                                    display=f"Shield check penalty: {shield.get('name')}"), "item", src)
            if shield.get("type") == "Tower Shield":
                self.pool.add(synth(["MaxDexBonusTowerShield"], "Shield", shield.get("max_dex", 0) or 0,
                                    display=f"Tower Max Dex: {shield.get('name')}"), "item", src)

    def add_armor_bonus_effects(self, armor: dict, src: str) -> None:
        """ACBonus "Armor" of the worn armor [E] Build.cpp:5807-5870 (``Build::ApplyArmorEffects``).

        An item without the MithralBody tag applies ArmorBonus unconditionally. A Docent (MithralBody / AdamantineBody tags: the armor value
        a Warforged / Bladeforged gets from the Docent) applies ArmorBonus only with the feat "Composite Plating", the MithralBody value
        (ACBonus "Armor") only with the feat "Mithral Body" and the AdamantineBody value only with "Adamantine Body". The effects go
        through the pool like any other armor row: no new stacking rule (the feat's own Armor +8 / +5 sits in the feat list and is summed,
        as the Builder lists are separate, BreakdownItem.cpp:695). Evidence I-0338 (Legendary Plasma Core).
        """
        name = armor.get("name")
        data = armor.get("data") or {}
        mithral, adamantine = data.get("mithral_body"), data.get("adamantine_body")
        has_number = lambda v: v and not isinstance(v, bool)

        def feat_req(feat: str) -> dict:
            return {"all": [{"type": "FeatAnySource", "item": [feat], "value": None}], "one_of": [], "none_of": []}

        bonus = armor.get("armor_bonus")
        if mithral:                                   # HasMithralBody: Build.cpp:5809
            if bonus:
                self.pool.add(synth(["ACBonus"], "Armor", bonus, display=f"Armor Bonus (Composite Plating): {name}",
                                    reqs=feat_req("Composite Plating")), "item", src)
            if has_number(mithral):
                self.pool.add(synth(["ACBonus"], "Armor", mithral, display=f"Armor Bonus (Mithral Body): {name}",
                                    reqs=feat_req("Mithral Body")), "item", src)
        elif bonus:                                   # non war/bladeforged item: Build.cpp:5832-5845
            self.pool.add(synth(["ACBonus"], "Armor", bonus, display=f"Armor: {name}"), "item", src)
        if has_number(adamantine):                    # Build.cpp:5848-5860
            self.pool.add(synth(["ACBonus"], "Armor", adamantine, display=f"Armor Bonus (Adamantine Body): {name}",
                                reqs=feat_req("Adamantine Body")), "item", src)

    def add_scenario_buffs(self) -> None:
        """Buffs « Self and Party » cochés dans le scénario (inactifs par défaut) [E] §6.5."""
        for name in self.sc.get("buffs") or ():
            buff = self.data.self_party_buffs.get(name)
            if buff is None:
                # [E] a spell of Spells.xml absent from SelfAndPartyBuffs.xml (Bear's Endurance: Enhancement +4 Constitution, ApplyAsItemEffect;
                # Plant Growth) is a plain buff: its effects go in the pool as item effects (Highest Only) like a Self and Party entry; evidence
                # S-0456 / S-0459 (frame "Spell: Bear's Endurance 4 Enhancement"). Spells whose amounts are indexed by caster level
                # (ClassCasterLevel: Bless, Prayer...) are NOT handled here: they keep the unknown-buff warning (their flat Self and Party
                # entry is the default).
                spell = (getattr(self.data, "spells", None) or {}).get(name)
                effects = (spell or {}).get("effects") or ()
                if name in SPELL_BUFF_FALLBACK and spell and effects and not any(e.get("atype") == "ClassCasterLevel" for e in effects):
                    for eff in effects:
                        self.pool.add(eff, "item", f"Buff: {name}")
                    continue
                self.warn(f"[scenario] unknown buff: {name!r}")
                continue
            for eff in buff.get("effects") or ():
                if name in HASTE_BUFFS:            # tagged so S3 can export Haste separately (haste_pct) from the alacrity families
                    eff = dict(eff, haste_source=True)
                self.pool.add(eff, "item", f"Buff: {name}")

    def guild_level(self):
        """Niveau de guilde appliqué, ou ``None`` si les buffs de guilde sont éteints [E/D].

        ``scenario["guild_level"]`` (entier) prime ; sinon ``scenario["boat"]`` vrai applique
        ``GUILD_LEVEL_DEFAULT`` (``None`` = tous les aménagements). ``guild_level: 0`` ou ``boat`` faux : éteints.
        """
        sc = self.sc
        if sc.get("guild_level") is not None:
            return int(sc["guild_level"]) or None
        if not sc.get("boat"):
            return None
        if GUILD_LEVEL_DEFAULT is not None:
            return int(GUILD_LEVEL_DEFAULT)
        levels = [b.get("level", 0) for b in (getattr(self.data, "guild_buffs", None) or {}).values()]
        return max(levels) if levels else None

    def add_guild_buffs(self) -> None:
        """Buffs de guilde (aménagements du bateau) de niveau <= niveau de guilde, comme effets d'objet [E].

        Règle du Builder : ``Build.cpp:5994-6090`` applique chaque ``GuildBuff`` dont ``Level`` est compris dans
        ``]niveau précédent, niveau de guilde]`` par ``NotifyItemEffect`` (donc dans la liste d'effets d'objet,
        soumise à Highest Only), seulement si la vie coche « buffs de guilde ». Ici le drapeau est ``boat`` ou
        ``guild_level`` du scénario ; le niveau de guilde réel d'un cas d'or est inconnu (D).
        """
        gl = self.guild_level()
        if gl is None:
            return
        for name, buff in sorted((getattr(self.data, "guild_buffs", None) or {}).items(), key=lambda kv: kv[1].get("level", 0)):
            if buff.get("level", 0) > gl:
                continue
            for eff in buff.get("effects") or ():
                self.pool.add(eff, "item", f"Guild: {name}")
