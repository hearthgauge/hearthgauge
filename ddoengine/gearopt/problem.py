"""``Problem``: everything one optimisation needs about one build at one level (context, scenario, evaluator, wear rules, caches,
candidate items, weights), plus the fork-based parallel evaluation (``run_parallel``; the module-level ``_W`` holds the problem the workers share).

Depends on ``base`` only.
"""
from __future__ import annotations

import collections
import copy
import dataclasses
import math
import multiprocessing

from .. import cache, criteria, effects as fx, gear, gearsets, stats, wear
from . import mrrcouple
from .base import (
    ALACRITY_POOL, BAD_SLOT_PREFIXES, CASTER_ROLES, CONTENT_SKULL, CURVE_MIN, Contrib, EHP_CAP, ENDGAME_SCENARIO,
    ENGINE_CAPPED, ENGINE_TO_ROLE, FLOOR_PENALTY, ITEM_READ, LIGHT_POOLED, NAME_UNIVERSE, Opt, SENTIENT_MIN_LEVEL, SLOTS,
    SPELL_ELEMENTS, SPELL_SCHOOLS, STEP_BY_TYPE, STEP_DEFAULT, TYPE_POOLS, UNOBTAINABLE, _flat, _is_craft, _slot_key, _tier_rank,
    artifact_filigree_cap, dc_landing, family, mob_save)


class Problem:
    """Everything one optimisation needs about one build at one level (context, scenario, evaluator, wear rules, caches)."""

    mrr_coupling = False                     # opt-in (``optimise(mrr_coupling=True)``): ``compute_weights`` adds the effective-MRR curve ``W["mrr"]``

    def __init__(self, build, *, role=None, level=36, content="solo_r4_r7", access=None, owned=None, rare=False, data=None,
                 scenario_name=None, dc_school=None, objective=None, no_craft=False, exclude_sources=(), rotation=None,
                 dps_model="sheet", element=None, profile=None, advise=False):
        from .. import scenario
        self.advise = bool(advise)           # True (the CLI): advisory warnings the library result does not carry by default
        self.profile = profile               # accountprofile.Profile | None: opt-in source filter (profile_filter.py); None = unchanged
        self.no_craft = bool(no_craft)       # True: no Cannith Crafted item (a player with no crafting level)
        # item source classes refused (itemsources.classify_location: raid, event, craft, store, exchange...): an item is refused when
        # every source it has is in the set; an item whose source is unknown is kept. 'craft' also refuses the Lamordia (Viktranium)
        # augments, 'event' the Festive augments.
        self.exclude_sources = frozenset(exclude_sources or ())
        self._src_cache: dict = {}
        self._acc_owned = False              # the ctx.owned object the _acc_cache was filled for (identity)
        self._acc_cache: dict = {}
        self.D = data or cache.load()
        self.ctx = gearsets.make_ctx(build, None, access=access, data=self.D)
        self.build = self.ctx.build
        self.level = int(level)
        self.endgame = self.level >= gearsets.ENDGAME_LEVEL
        self.engine = self.ctx.engine
        self.role = role if role in criteria.roles() else ENGINE_TO_ROLE.get(self.engine, "melee")
        if role and role not in criteria.roles():
            raise ValueError(f"unknown role {role!r}; known roles: {', '.join(criteria.roles())}. Fix: pass one of them.")
        self.crit = criteria.load_criteria(self.role)
        self.content = content
        if content not in criteria.CONTENTS:
            raise ValueError(f"unknown content {content!r}; known: {', '.join(criteria.CONTENTS)}. Fix: pass one of them.")
        self.exps = dict(self.crit["objective"])
        self.rare = bool(rare)
        self.owned_items = None if owned is None else frozenset(str(n) for n in owned)
        self.session = gearsets.Session(self.ctx, (self.level, self.level), endgame=self.endgame)
        if self.endgame:
            # P_endgame (Reaper points of a typical endgame character, epic past-life stance, auto toggles) by default: the role
            # floors come from players' endgame sheets, which carry those bonuses. P_reaper (no Reaper points) for a low-RP character.
            self.scenario_name = scenario_name or ENDGAME_SCENARIO
            self.ebuild, self.sc = self.build, scenario.get(self.scenario_name)
        else:
            self.scenario_name = "P_leveling"
            self.ebuild = self.ctx.snapshot(self.level).build
            self.sc = self.session._scenario(self.level)
            if scenario_name:                # asked for explicitly (``upgrades`` below level 36): same build at that level, other target
                self.scenario_name, self.sc = scenario_name, scenario.get(scenario_name)
        self.skull = self.sc["skull"] if isinstance(self.sc.get("skull"), int) else 0
        self._init_dps_model(rotation, dps_model, element)
        self.notes: list[str] = []
        self.ctx.spec = dict(self.ctx.spec)
        self._fix_weapon_types()
        self.spec = self.ctx.spec
        self.rules = wear.rules_for(self.build, self.D, main=self.spec.get("main"))
        if not self.endgame:
            # a leveling band is worn by the build AT that level: the proficiencies (Shield Training, armour feats) and ASF reductions it owns
            # then, while the arcane rule follows the final build (a pure Wizard is an arcane caster from level 1, not from 10 arcane levels)
            snap_rules = wear.rules_for(self.ebuild, self.D, main=self.spec.get("main"), arcane_levels=self.rules.arcane_levels)
            self.rules = dataclasses.replace(snap_rules, notes=snap_rules.notes + (f"band rules: proficiencies of the level-{self.level} snapshot, arcane rule of the final build",))
        self.slots = SLOTS + (("Quiver",) if self.engine == "bow" else ())
        self.unmodelled: collections.Counter = collections.Counter()
        self.evals = 0
        self._wnames: dict = {}
        self.refctx = None
        self.ref_flat: dict = {}
        self.element = None
        self.eng = None
        self.fixed: list = []                      # contributions of the non-gear rows of the engine's item list (finding 7)
        self._alac_pred = None
        self.warnings: list[str] = []
        self.pruning: dict = {}
        self.exps.setdefault("dc", 0)
        if self._element_arg:
            if self._element_arg not in SPELL_ELEMENTS:
                raise ValueError(f"unknown element {self._element_arg!r}; known: {', '.join(SPELL_ELEMENTS)}. Fix: pass one of them.")
            self.element = self._element_arg
            self.notes.append(f"main element {self.element}: given")
        if objective:                                   # override of the role's exponents, e.g. {"dc": 1} for a hybrid DC build
            bad = [k for k in objective if k not in criteria.OBJECTIVE_KEYS]
            if bad:
                raise ValueError(f"unknown objective keys {bad}; known: {', '.join(criteria.OBJECTIVE_KEYS)}. Fix: use those names.")
            self.exps.update({k: float(v) for k, v in objective.items()})
        self.dc_skull = CONTENT_SKULL.get(content, self.skull) if self.endgame else 0
        self.dc_school = None
        if self.exps["dc"] or dc_school:
            if not self.exps["dc"]:
                self.exps["dc"] = 1.0
            self._pick_dc_school(dc_school)

    # ---- DPS model: sheet-only (default) or build-aware with the build's spell rotation (opt-in) ----------------------------
    def _init_dps_model(self, rotation, dps_model, element) -> None:
        """Opt-in rotation awareness. ``rotation``: spell names (list, or a comma string) or a rotation spec of ``spellbook.resolve_rotation``;
        it implies ``dps_model='build'`` unless ``dps_model='sheet-rotation'`` is given. ``dps_model``: 'sheet' (default, the sheet-only spell model
        that casts every class spell), 'build' (``damage.evaluate(..., build=)``: the build's rotation, SLAs, tree procs) or 'sheet-rotation' (the
        sheet model restricted to the owned class spells of ``rotation``: about 10x faster than 'build', no SLAs / tree procs / Epic Strikes; without a
        rotation it is the plain sheet model). ``element``: the main element of the
        ``spell_power.*`` floors, instead of the one derived at the first reference."""
        if dps_model not in ("sheet", "build", "sheet-rotation"):
            raise ValueError(f"unknown dps model {dps_model!r}; known: sheet, build, sheet-rotation. Fix: pass one of them.")
        if isinstance(rotation, str):
            rotation = rotation.split(",")
        if isinstance(rotation, (list, tuple)):
            rotation = [str(x).strip() for x in rotation if str(x).strip()]
        self.rotation = rotation or None
        self.dps_model = "build" if (self.rotation and dps_model != "sheet-rotation") else dps_model
        # the build's own gear text would price its item procs as a constant for every candidate set: pricing uses a build with no gear text
        self.dps_build = dataclasses.replace(self.ebuild, gear_text="") if self.dps_model == "build" else None
        self.element_source = "given" if element else None
        self.rotation_ref: dict | None = None             # what the build model priced at the first reference (see ``_note_reference``)
        self._ref_noted = False
        self._element_arg = element

    def dps_of(self, sheet: dict, sc=None) -> dict:
        """``damage.evaluate`` result of a sheet under the problem's DPS model (the one every figure of the run uses: J, the DPS scales and
        the justification). The default sheet model is the plain ``damage.evaluate(sheet, engine, sc)`` call."""
        from .. import damage
        sc = self.sc if sc is None else sc
        if self.dps_model == "sheet-rotation" and self.rotation:
            return damage.evaluate(sheet, self.engine, sc, params={"spells_params": {"sheet_rotation_spells": copy.deepcopy(self.rotation)}})
        if self.dps_model != "build":
            return damage.evaluate(sheet, self.engine, sc)
        params = {"spells_params": {"rotation": copy.deepcopy(self.rotation)}} if self.rotation else None
        if (damage.ENGINES.get(self.engine) or {}).get("kind") == "caster":
            # A caster's build rotation also solves the sensitivity interval and the burst / sustained windows, about 3/4 of its time; every reader of this
            # function takes ``dps_total``, the per-spell rows and the rotation report, which the variant run (``interval=False, _fast=True``) returns
            # unchanged (``buildopt.Scorer._damage_params``, same request). [D] engine loop 52, 2026-12-15: a given rotation replaces the scenario's
            # spells_params as before; without one they stay.
            sp = dict(params["spells_params"]) if params else dict(((sc or {}).get("damage_params") or {}).get("spells_params") or {})
            sp[damage.spell_models.NO_INTERVAL_KEY] = True
            params = {"spells_params": sp}
        with damage.stance_memo():
            return damage.evaluate(sheet, self.engine, sc, params=params, build=self.dps_build)

    @staticmethod
    def rotation_report(dmg: dict) -> dict:
        """What a build-model evaluation priced: ``{mode, source, spells_priced [(spell, dps)], not_owned, unmatched}``."""
        det = dmg.get("details") or {}
        rep = (det.get("spell_model") or {}).get("rotation") or det.get("sheet_rotation") or {}
        return {"mode": rep.get("mode"), "source": rep.get("source"),
                "spells_priced": [(x.get("spell"), round(float(x["dps"] if x.get("dps") is not None else float(x.get("damage") or 0.0) / float(det.get("cycle_s") or 1.0))))
                                  for x in det.get("spells") or ()],
                "not_owned": list(rep.get("not_owned") or ()), "unmatched": list(rep.get("unmatched") or ())}

    def rotation_info(self, state: dict) -> dict:
        """The ``rotation`` block of a result (build model only): what was given, what the engine priced for ``state``."""
        info = {"dps_model": self.dps_model, "given": copy.deepcopy(self.rotation)}
        try:
            info.update(self.rotation_report(self.dps_of(self.sheet_of(self.assemble(state)))))
        except Exception as exc:                          # noqa: BLE001 - a report that cannot be read is said, never fatal
            info["error"] = f"{type(exc).__name__}: {exc}"
        return info

    def element_of_gain(self, res, step: float = 30.0):
        """The damage element whose ``step`` extra spell power adds the most DPS to the gear ``res`` under the problem's model, None when no
        element does. Measured on the engine (the element the model really casts: a rotation of Fire spells gives Fire), not read from a table."""
        base = float(self.dps_of(self.sheet_of(res))["dps_total"] or 0.0)
        best, best_gain = None, 1e-9 * max(base, 1.0)
        for el in SPELL_ELEMENTS:
            if el in ("Untyped", "Positive", "Repair", "Rust"):             # no damage element (Positive / Repair / Rust only heal)
                continue
            r2 = copy.copy(res)
            r2.effects = list(res.effects) + [(self.synth_effect(("SpellPower", el, False, None), step), "Synthetic: probe")]
            gain = float(self.dps_of(self.sheet_of(r2))["dps_total"] or 0.0) - base
            if gain > best_gain:
                best, best_gain = el, gain
        return best

    def _note_reference(self, sheet: dict, res) -> None:
        """Once, at the first reference: warnings and the main element of the opt-in DPS model (the default model only gets one warning).

        Build model: the rotation the engine priced, a warning for a spell the build does not own or that no table knows, one for a caster
        priced on the auto pool (slow and noisy), and the main element from the highest-DPS spell when no ``element`` was given. Sheet model:
        a warning for a spell caster, whose sheet model casts every class spell and so credits every element
        (advisory: only with ``advise=True``, so the library result of a default call carries no new warning)."""
        self._ref_noted = True
        if not self.exps.get("dps"):
            return
        caster = self.role in ("caster", "dc_caster")
        if self.dps_model == "sheet-rotation":
            self._note_sheet_rotation(sheet, res)
            return
        if self.dps_model != "build":
            if caster and self.advise:
                self.warnings.append("the sheet spell model casts every class spell, so every element is credited (spell power of elements the build "
                                     "never casts has a positive weight); pass --rotation (or --dps-model build) to price only the build's spells")
            return
        try:
            rep = self.rotation_report(self.dps_of(sheet))
        except Exception as exc:                          # noqa: BLE001 - the build model cannot read this sheet: the figures fall back to 0, say so
            self.warnings.append(f"the build DPS model could not price the reference set ({type(exc).__name__}: {exc}); every DPS figure is 0. "
                                 "Fix: pass --dps-model sheet or a rotation the build owns.")
            return
        self.rotation_ref = rep
        if rep["not_owned"]:
            self.warnings.append(f"rotation spell(s) the build does not own, ignored: {', '.join(rep['not_owned'])}")
        if rep["unmatched"]:
            self.warnings.append(f"rotation name(s) no spell table knows, ignored: {', '.join(map(str, rep['unmatched']))}")
        ignored = {str(x) for x in rep["not_owned"]} | {str(x) for x in rep["unmatched"]}
        named = {str(x) for x in self.rotation} if isinstance(self.rotation, (list, tuple)) else set()
        if self.rotation and (not any(d for _n, d in rep["spells_priced"]) or rep["mode"] is None or (named and named <= ignored)):
            # every named spell ignored (or the rotation not applied at all, mode None): what is priced is the engine's fallback, not the rotation
            self.warnings.append("none of the rotation's spells is priced by the build model (all unowned or unknown): the DPS figure is the engine's "
                                 "fallback. Fix: pass spells the build owns.")
        if caster and not self.rotation and rep["mode"] != "documented":
            self.warnings.append("dps_model=build without a rotation, and the build has no documented rotation (## Rotation, ## Spells): the engine "
                                 "casts its automatic pool, which costs about 0.8 s per evaluation and makes the element weights noisy; pass --rotation")
        if self._element_arg is None and self.element is None:
            el = self.element_of_gain(res)
            if el:
                self.element, self.element_source = el, "rotation"
                self.notes.append(f"main element {el}: the element the build model's spells gain most from (not the Cannith baseline's best element)")

    def _note_sheet_rotation(self, sheet: dict, res) -> None:
        """``_note_reference`` of the 'sheet-rotation' model: the spells it priced, unowned / unknown names, the main element from the rotation's gain."""
        if not self.rotation:
            self.warnings.append("dps_model=sheet-rotation without a rotation is the plain sheet model (every class spell is cast). Fix: pass --rotation.")
            return
        try:
            rep = self.rotation_report(self.dps_of(sheet))
        except Exception as exc:                          # noqa: BLE001 - said, never fatal
            self.warnings.append(f"the sheet-rotation DPS model could not price the reference set ({type(exc).__name__}: {exc}). Fix: pass --dps-model sheet or a rotation the build owns.")
            return
        self.rotation_ref = rep
        if rep["not_owned"]:
            self.warnings.append(f"rotation spell(s) the build does not own, ignored: {', '.join(rep['not_owned'])}")
        if rep["unmatched"]:
            self.warnings.append(f"rotation name(s) no spell table knows, ignored: {', '.join(map(str, rep['unmatched']))}")
        if not any(d for _n, d in rep["spells_priced"]):
            self.warnings.append("none of the rotation's spells is priced by the sheet-rotation model (all unowned, unknown or not class spells): the DPS figure is the "
                                 "engine's fallback. Fix: pass class spells the build owns, or --dps-model build for SLAs.")
        if self._element_arg is None and self.element is None:
            el = self.element_of_gain(res)
            if el:
                self.element, self.element_source = el, "rotation"
                self.notes.append(f"main element {el}: the element the sheet-rotation model's spells gain most from")

    # ---- weapon proficiency (defect 5) ----------------------------------------------------------------------------------
    def _has_gear_weapon(self) -> bool:
        from .. import leveling_gear as lg
        try:
            final = lg._resolve_final_gear(self.build, self.D)
            return final is not None and bool(lg._weapon_type(final.weapon_main))
        except Exception:                                      # noqa: BLE001
            return False

    def _fix_weapon_types(self) -> None:
        """The main (and a weapon off-hand) type must be one the build is proficient in. When it is not (an engine default of the kit, or the
        type of a gear text the build cannot legally use), the best proficient type of the same kind replaces it: same melee / ranged family,
        one-handed when there is an off-hand, ranked by the best level-legal item's weapon dice x critical profile."""
        D, spec = self.D, self.ctx.spec
        owned = wear._owned_feats(self.build, D)
        # same proficiency set as wear.rules_for and check_gear: owned feats plus the AddGroupWeapon grants (Gnomish Proficiencies, Follower of ...)
        wfeats = {f for f, n in owned.items() if n and "Weapon Proficiency:" in f} | set(wear.legal.gear_check.effect_weapon_feats(owned, D))
        groups = getattr(D, "weapon_groups", None) or {}

        def prof(t):
            feat = wear.type_feat(t, D)
            return feat is None or feat not in D.feats or feat in wfeats
        best: dict = {}
        for n, it in D.items.items():
            w = it.get("weapon") or {}
            ml = int(it.get("min_level") or 0)
            if w.get("type") and 0 < ml <= self.level and not it.get("user_sets_level"):
                dd = w.get("damage_dice") or {}
                avg = float(dd.get("n") or 0) * (float(dd.get("s") or 0) + 1) / 2 + float(dd.get("bonus") or 0)
                score = avg * float(w.get("w") or 0) * (1 + (float(w.get("crit_mult") or 2) - 1) * float(w.get("crit_range") or 1) / 20.0)
                for sl in it.get("slots") or ():
                    if sl in ("Weapon1", "Weapon2"):
                        k = (sl, w["type"])
                        best[k] = max(best.get(k, 0.0), score)
        off = spec.get("off")

        def replace(orig, slot, one_handed):
            ranged = orig in (groups.get("All Ranged") or ())
            fam = set(groups.get("All Ranged") or ()) if ranged else set(groups.get("Melee") or ())
            cands = [t for t in fam if prof(t) and (slot, t) in best and (not one_handed or t in (groups.get("One Handed") or ()))]
            kit = ((gear.load_kits().get(self.engine) or {}).get("slots") or {}).get(slot)
            kit_t = ((D.items.get((kit or {}).get("item")) or {}).get("weapon") or {}).get("type")
            if kit_t in cands and kit_t != orig:
                return kit_t
            return max(cands, key=lambda t: (best[(slot, t)], t), default=None)
        main = spec.get("main")
        if main and not prof(main):
            new = replace(main, "Weapon1", bool(off))
            src = "the build's gear text" if self._has_gear_weapon() else "the engine's default kit"
            self.notes.append(f"main weapon type {main} (from {src}) needs {wear.type_feat(main, D)}, which the build does not own: "
                              f"{new or 'no proficient type found'} is used instead")
            if new:
                spec["main"] = new
        if off and off.get("kind") == "weapon" and off.get("type") and not prof(off["type"]):
            new = replace(off["type"], "Weapon2", True)
            self.notes.append(f"off-hand weapon type {off['type']} needs {wear.type_feat(off['type'], D)}, which the build does not own: "
                              f"{new or 'no proficient type found'} is used instead")
            if new:
                spec["off"] = dict(off, type=new)

    def _pick_dc_school(self, forced=None) -> None:
        """The school whose saving-throw DC the build aims at, fixed once so that the search cannot switch school: ``forced`` when given, else
        the highest ``spell_dc_total`` of the build as published (its own gear text shows the author's school), else of the build with no gear
        (feats, enhancements, destinies and the casting stat). Ties go to the first school in stats order."""
        from .. import stats
        how = "forced"
        if forced:
            if forced not in SPELL_SCHOOLS:
                raise ValueError(f"unknown DC school {forced!r}; known: {', '.join(SPELL_SCHOOLS)}. Fix: pass one of them.")
            sheet = self.sheet_of(self.assemble({"slots": {}, "fil": (), "afil": ()}))
        elif (self.build.gear_text or "").strip():
            sheet, how = stats.compute(self.ebuild, self.sc), "the highest with the build's own gear"
        else:
            sheet, how = self.sheet_of(self.assemble({"slots": {}, "fil": (), "afil": ()})), "the highest without gear"
        tot = sheet["values"].get("spell_dc_total") or {}
        if not isinstance(tot, dict) or not tot:
            self.notes.append("dc objective: the sheet reports no spell_dc_total; the dc figure is 0.05 (no DC school)")
            return
        best = forced or max(SPELL_SCHOOLS, key=lambda k: (float(tot.get(k) or 0.0), -SPELL_SCHOOLS.index(k)))
        self.dc_school = best
        self.notes.append(f"dc objective: school {best} ({how}: DC {float(tot.get(best) or 0):.0f}), mob save "
                          f"{mob_save(self.level, self.dc_skull):.1f} (level {self.level}, skull {self.dc_skull} for content {self.content})")

    def dc_of(self, sheet: dict) -> float:
        tot = sheet["values"].get("spell_dc_total") or {}
        return float(tot.get(self.dc_school) or 0.0) if isinstance(tot, dict) and self.dc_school else 0.0

    # ---- engine evaluation -------------------------------------------------------------------------------------
    def assemble(self, state: dict, extra=()):
        """``GearResult`` of a state (``Session.assemble`` with the rare flag and optional synthetic effects)."""
        s = self.session
        res = gear.GearResult(gear_set="gearopt")
        for slot, pick in state["slots"].items():
            eff, src, sets, entry, _a = s.piece(slot, pick)
            res.effects.extend(eff)
            res.source_slots.update(src)
            for n, c in sets.items():
                res.set_counts[n] = res.set_counts.get(n, 0) + c
            res.slots[slot] = entry
        fil = [{"text": f, "name": f, "method": "exact", "rare": False} for f in state.get("fil", ())]
        afil = [{"text": f, "name": f, "method": "exact", "rare": False} for f in state.get("afil", ())]
        gear._apply_sets(res, {}, [{"filigrees": fil, "artifact_filigrees": afil}], self.D, self.rare)
        gear._fill_views(res)
        res.coverage = {"profile": {"grade": "gearopt"}, "lines": len(res.slots), "resolved": len(res.slots), "ratio": 1.0,
                        "unresolved": [], "gear_sets": [], "unquantified": 0, "empty": not res.slots}
        if extra:
            res.effects = list(res.effects) + list(extra)
        return res

    def state_from_build_gear(self) -> dict | None:
        """The build's own gear text as a search state ``{"slots": {slot: Pick}, "fil", "afil"}`` (one gear set, level-gated like the
        scenarios: ``gear.resolve(..., gear_set="auto", max_ml=level)``), or None when it has no gear. Raw: ``search._seed_state`` makes it
        wearable and legal. What the problem has no slot for (a Quiver on a non-bow build) or no item for is left out and noted."""
        text = (self.build.gear_text or "").strip()
        if not text:
            return None
        entries = gear.parse(text)
        res = gear.resolve(entries, self.level, self.D, gear_set="auto", max_ml=self.level)
        slots: dict = {}
        for row in res.details:
            slot, item = row["slot"], row["item"]
            if item not in self.D.items:
                continue
            if slot not in self.slots:
                self.notes.append(f"seed gear: {item} (slot {slot}) dropped, this build has no {slot} slot")
                continue
            augs = tuple(a[1] for a in row["augments"] if a[1] and a[3])           # resolved augments that sit in a slot
            slots[slot] = gearsets.Pick(item, augs)
        fil: list = []
        afil: list = []
        for e in entries:
            if e.get("slot_header") != res.gear_set:
                continue
            for key, out in (("filigrees", fil), ("artifact_filigrees", afil)):
                for t in e.get(key) or ():
                    name, _how = gear.match_filigree(t, self.D)
                    if name:
                        out.append(name)
        return {"slots": slots, "fil": tuple(fil), "afil": tuple(afil)} if slots else None

    def sheet_of(self, res) -> dict:
        return stats.compute(self.ebuild, self.sc, gear=res)

    def dps_figure(self, sheet: dict) -> float:
        """The DPS figure of a sheet under the problem's model (0.0 when the damage model cannot read the sheet)."""
        try:
            return float(self.dps_of(sheet)["dps_total"] or 0.0)
        except Exception:                              # noqa: BLE001 - a sheet the damage model cannot read scores zero
            return 0.0

    def figures(self, sheet: dict, *, with_dps: bool = True) -> dict:
        """The role's engine figures of a sheet: dps, ehp, heal, threat (only those with a non-zero exponent).

        ``with_dps=False`` leaves the ``dps`` entry out (a caller that prices it itself, ``buildopt.Scorer``: the sheet-model DPS it would
        otherwise compute here is replaced by the build-aware figure, which is the cost of a spell rotation per score for a caster)."""
        from .. import survival, sustain
        e, out = self.exps, {}
        if e["dps"] and with_dps:
            out["dps"] = self.dps_figure(sheet)
        if e["ehp"]:
            try:
                out["ehp"] = float(survival.ehp_report(sheet, self.sc, skull=self.skull)["ehp_time"] or 0.0)
            except ZeroDivisionError:                  # a probe that mitigates every hit (EHP is unbounded): cap it
                out["ehp"] = EHP_CAP
        if e["heal"]:
            eng = self.engine if self.engine in ("healer", "caster", "dc-caster") else "healer"
            out["heal"] = float(sustain.heal_output(sheet, dict(self.sc, engine=eng))["hps"] or 0.0)
        if e["threat"]:
            th = sheet["values"].get("threat")
            out["threat"] = float(th.get("melee", 0.0) if isinstance(th, dict) else (th or 0.0))
        if e.get("dc"):
            out["dc"] = dc_landing(self.dc_of(sheet), self.level, self.dc_skull)
        return out

    def logj(self, parts: dict) -> float:
        return sum(self.exps[k] * math.log(max(float(v), 1e-6)) for k, v in parts.items())

    def stat_value(self, flat: dict, stat: str):
        """Value of a criteria stat in a flat sheet: ``key``, ``key.sub``, or ``key.*``, which is the literal ``*`` entry when the sheet has
        one (``spell_max_cl``), the best school for the school-keyed keys (``spell_dc``, ``spell_dc_total``), else the build's main element.
        None when the sheet has no such value."""
        if stat.endswith(".*"):
            root = stat[:-2]
            if stat in flat:
                return flat[stat]
            if root in criteria.SCHOOL_KEYS:
                vals = [v for k, v in flat.items() if k.startswith(root + ".")]
                return max(vals) if vals else None
            if self.element is None:
                return None
            stat = f"{root}.{self.element}"
        return flat.get(stat)

    def evaluate(self, state: dict, extra=(), want_values=True) -> dict:
        """Full engine evaluation of a state: figures, log J, floor shortfall and the flat sheet values."""
        res = self.assemble(state, extra)
        sheet = self.sheet_of(res)
        parts = self.figures(sheet)
        lj = self.logj(parts)
        flat = _flat(sheet["values"])
        return {"parts": parts, "logJ": lj, "flat": flat if want_values else {}, "levels": dict(sheet.get("levels") or {}),
                "warnings": list(sheet.get("warnings") or ())[:8]}

    # ---- constraints (floors and caps) --------------------------------------------------------------------------
    def floors(self) -> list[dict]:
        rows = self.crit["floors"].get(self.content) or []
        return [dict(r) for r in rows]

    def cap_note(self, c: dict) -> str:
        """Empty when the cap is modelled as a plateau, else why it is not (reported in the result)."""
        if c["stat"] in ENGINE_CAPPED:
            return f"not modelled: the stats engine applies this cap itself ({'mrr_eff' if c['stat'] == 'mrr' else 'dodge_eff'}), the weights already see it"
        if sum(1 for x in self.crit["caps"] if x["stat"] == c["stat"]) > 1:
            return "not modelled: the stat has several caps by context"
        return ""

    def caps(self) -> list[dict]:
        """Caps modelled as plateaus: the caps of stats the sheet reports once and the engine does not cap itself (the others are listed
        with the reason in the result, ``cap_note``)."""
        return [dict(c) for c in self.crit["caps"] if not self.cap_note(c)]

    def floor_gaps(self, flat: dict) -> dict:
        """Relative shortfall per floor stat (0 when the floor holds); a floor whose stat the sheet does not report is absent."""
        out = {}
        for f in self.floors():
            v = self.stat_value(flat, f["stat"])
            if v is not None and f["min"] > 0:
                out[f["stat"]] = max(0.0, (f["min"] - v) / f["min"])
        return out

    def shortfall(self, flat: dict) -> float:
        """Sum over the floors of the relative shortfall (0 when every floor holds)."""
        return sum(self.floor_gaps(flat).values())

    def score(self, ev: dict) -> float:
        """Penalised log J of an evaluation (the number the search maximises)."""
        return ev["logJ"] - FLOOR_PENALTY * self.shortfall(ev["flat"])

    # ---- reference context ---------------------------------------------------------------------------------------
    def set_reference(self, state: dict) -> dict:
        """Run the stats engine on ``state`` and keep its context (requirements are judged against it), its flat sheet and the non-gear
        rows of its item list. The main element of the floors (``spell_power.*``) is fixed by the first reference and never changes, so
        that scores stay comparable from one round to the next."""
        res = self.assemble(state)
        eng = stats._Engine(self.ebuild, self.D, self.sc, res, None)
        eng.run()
        self.eng = eng
        self.refctx = eng.ctx
        self._alac_pred = None
        sheet = eng.sheet()
        self.ref_flat = _flat(sheet["values"])
        if not self._ref_noted:
            self._note_reference(sheet, res)
        if self.element is None:
            sp = {k.split(".", 1)[1]: v for k, v in self.ref_flat.items() if k.startswith("spell_power.")}
            self.element = max(sp, key=sp.get) if sp else None
        self._wnames = {}
        for idx, w in ((1, res.weapon_main), (2, res.weapon_off)):
            if w:
                wd = (w.get("data") or w).get("weapon") or w
                names = set(wd.get("groups") or ()) | ({wd["type"]} if wd.get("type") else set()) | {"All"}
                self._wnames[idx] = names
        self._set_fixed_rows()
        return sheet

    def _set_fixed_rows(self) -> None:
        """Non-gear rows of the engine's item list (feats and enhancements flagged ``as_item``, scenario ``Buff:``, ``Guild:``): they take part
        in highest-only with the gear, so a gear row that one of them dominates earns nothing. Read from the reference engine's pool (gear rows
        have origin ``item`` and no ``Buff:`` / ``Guild:`` prefix); requirements and amounts are judged in the reference context."""
        rows = []
        for e in self.eng.pool.entries:
            if e.list_name != "item" or (e.origin == "item" and not str(e.source).startswith(("Buff:", "Guild:"))):
                continue
            eff = e.effect
            if eff.get("reqs") and not fx.reqs_met(eff["reqs"], self.refctx):
                continue
            rows.append(dict(eff, atype="Simple", amount=[fx.amount(eff, self.refctx, e.stacks)]))
        self.fixed = self.reduce(rows, track=False)

    # ---- reduction of effects ------------------------------------------------------------------------------------
    def _alacrity_ok(self, e: dict) -> bool:
        """Does the effect count for the alacrity the engine reads (``alacrity_main``: the buckets of the main weapon)?"""
        eng = self.eng
        if eng is None:
            return True
        if self._alac_pred is None:
            main = eng._main_alacrity_class()
            chosen = ["all"] + ([main] if main else []) + (["ranged"] if main in ("thrown", "bow", "crossbow", "repeater") else [])
            self._alac_pred = eng._alacrity_pred(chosen)
        return bool(self._alac_pred(e))

    @staticmethod
    def _names_of(t: str, items) -> list:
        """The names an effect of type ``t`` with Item list ``items`` feeds: "All" is every name the engine reads for the type, the other
        names themselves ("Light/Alignment" is the same pool as "Light"). Empty Item: [None] for the types read without a name filter,
        nothing for the types the engine reads by name (``_item_in`` ignores an effect with no Item)."""
        if t not in ITEM_READ:
            return [None]
        uni = NAME_UNIVERSE.get(t)
        if uni is None:
            return list(dict.fromkeys(items)) or [None]
        out: list = []
        for i in items:
            if i == "All":
                out += uni
            else:
                out.append("Light" if t in LIGHT_POOLED and i == "Light/Alignment" else i)
        return list(dict.fromkeys(out))

    def reduce(self, effects, track: bool = True) -> list[Contrib]:
        """Effects (dicts or ``(dict, source)``) -> contributions to queries; effects inactive in the reference context are dropped
        and effects that are not a plain amount (dice, stacks, formulas) are counted in ``unmodelled``.

        A query is what the engine totals in one ``Pool.total`` call: ``(pool, name, percent, weapon index)``, where the pool is the set of
        effect types it sums (``POOL_MEMBERS``) and the name the Item it is read for. Highest-only runs inside ``(query, bonus, value)``
        whatever the sign of the amount (``effects._dominates`` compares absolute values)."""
        out: list[Contrib] = []
        ctx = self.refctx
        for e in effects:
            if isinstance(e, tuple):
                e = e[0]
            atype = e.get("atype") or "Simple"
            amt = e.get("amount") or []
            if atype != "Simple":
                if atype != "NotNeeded" and track:
                    self.unmodelled[f"{atype}:{','.join(e.get('types') or ())}"] += 1
                continue
            if len(amt) != 1 or not amt[0]:
                continue
            if e.get("reqs") and not fx.reqs_met(e["reqs"], ctx):
                continue
            a = float(amt[0])
            bonus = e.get("bonus") or ""
            mode = fx.bonus_mode(bonus, ctx)
            g = (bonus, e.get("value"))
            pct = bool(e.get("percent"))
            items = list(e.get("items") or ())
            for t in e.get("types") or ():
                for pid in TYPE_POOLS.get(t) or (t,):
                    if pid == ALACRITY_POOL:
                        if self._alacrity_ok(e):
                            out.append(Contrib((pid, None, pct, None), g, mode, a))
                    elif pid.startswith("Weapon"):
                        for idx in ((1, 2) if not e.get("weapon") else (e["weapon"],)):
                            names = self._wnames.get(idx)
                            if names is None:
                                continue
                            if not items or any(i in names for i in items):
                                out.append(Contrib((pid, None, pct, idx), g, mode, a))
                    else:
                        for name in self._names_of(pid, items):
                            out.append(Contrib((pid, name, pct, None), g, mode, a))
        return out

    # ---- armour and shield rows (not buff effects: the engine adds them from the worn armour, ``add_armor_bonus_effects``) ----------------
    @staticmethod
    def armour_effects(armor: dict | None, shield: dict | None) -> list[dict]:
        """The ACBonus rows the stats engine adds for the worn armour and shield (Armor and Shield bonus types)."""
        rows = []
        if armor:
            data = armor.get("data") or {}
            mithral, adamantine = data.get("mithral_body"), data.get("adamantine_body")
            number = lambda v: v and not isinstance(v, bool)            # noqa: E731

            def feat_req(feat):
                return {"all": [{"type": "FeatAnySource", "item": [feat], "value": None}], "one_of": [], "none_of": []}
            bonus = armor.get("armor_bonus")
            if mithral:
                if bonus:
                    rows.append(stats.synth(["ACBonus"], "Armor", bonus, reqs=feat_req("Composite Plating")))
                if number(mithral):
                    rows.append(stats.synth(["ACBonus"], "Armor", mithral, reqs=feat_req("Mithral Body")))
            elif bonus:
                rows.append(stats.synth(["ACBonus"], "Armor", bonus))
            if number(adamantine):
                rows.append(stats.synth(["ACBonus"], "Armor", adamantine, reqs=feat_req("Adamantine Body")))
        if shield and shield.get("shield_bonus"):
            rows.append(stats.synth(["ACBonus"], "Shield", shield["shield_bonus"]))
        return rows

    def reduce_gear(self, res) -> list[Contrib]:
        """Contributions of a whole gear result as the engine sees its item list: the gear's effects, its armour and shield rows, and the
        constant non-gear rows."""
        return self.reduce(list(res.effects) + self.armour_effects(res.armor, res.shield), track=False) + list(self.fixed)

    # ---- candidates ----------------------------------------------------------------------------------------------
    def _tier_of(self, t: str, item: dict):
        """Lamordia slots carry the augment tier of the item (Heroic on ML 8, Legendary on ML 34: gear._pick_tier, I01)."""
        tiers = self.lam_tiers.get(t)
        if not tiers:
            return None
        ml = int(item.get("min_level") or 0)
        ok = [m for m in tiers if m <= ml]
        return max(ok) if ok else -1

    def _prepare(self) -> None:
        """Indexes shared by the candidate builders: augments by slot type, Lamordia tiers, canonical set names, owned feats."""
        from .. import objectives
        D = self.D
        self.feats = objectives._owned_feats(self.ebuild, D)
        self.aug_by_type: dict[str, list[str]] = collections.defaultdict(list)
        self.lam_tiers: dict[str, set] = collections.defaultdict(set)
        for n, a in D.augments.items():
            lam = str(a.get("file", "")).startswith("Lamordia")
            for t in a.get("type") or ():
                self.aug_by_type[t].append(n)
                if lam:
                    self.lam_tiers[t].add(int(a.get("min_level") or 0))
        self.canon = {" ".join(str(n).split()).casefold(): n for n in D.sets}
        self.main_type = self.spec.get("main")
        self.families: dict = {}
        self.setdef_cache: dict = {}

    def canon_set(self, name: str) -> str:
        return self.canon.get(" ".join(str(name).split()).casefold(), name)

    def set_tiers(self, name: str) -> list[tuple[int, tuple]]:
        """``[(pieces needed, contributions)]`` of the tiers of a set (cumulative in the engine: every tier with count <= pieces)."""
        hit = self.setdef_cache.get(name)
        if hit is None:
            sdef = self.D.sets.get(name) or {}
            hit = self.setdef_cache[name] = [(int(t["count"]), tuple(self.reduce(t.get("effects") or ()))) for t in sdef.get("tiers", [])]
        return hit

    def item_allowed(self, slot: str, name: str, it: dict) -> bool:
        ml = int(it.get("min_level") or 0)
        craft = _is_craft(name)
        # the checks are pure predicates: the cheap slot test goes first (most items fail it), the verdict is the same conjunction
        ok = (self._fits_slot(slot, it) and self._obtainable(name, it, ml, craft) and self._has_power(name, it)
              and self._available_to_build(slot, name, it))
        if ok and self.profile is not None:
            from . import profile_filter
            ok = profile_filter.item_ok(self, name, it)
        return ok

    def _obtainable(self, name: str, it: dict, ml: int, craft: bool) -> bool:
        """Can the item be had now at this level (drop location, data sanity, craft or level rules, excluded sources)?"""
        if UNOBTAINABLE.search(it.get("drop_location") or ""):
            return False                                       # Founder's account, no longer available: cannot be obtained now
        if gearsets.data_suspect(it):
            return False                                       # a Builder data value that is not a game value (Wizard's Ward: Spell Focus 50)
        if craft:
            if ml != 0 or self.no_craft:
                return False
        elif not 0 < ml <= self.level or it.get("user_sets_level"):
            return False
        if self.exclude_sources and not craft:
            srcs = self._src_cache.get(name)
            if srcs is None:
                from .. import itemsources
                srcs = frozenset(itemsources.classify_location(it.get("drop_location"), ml).get("sources") or ())
                self._src_cache[name] = srcs
            if srcs and srcs <= self.exclude_sources:
                return False
        return True

    def _has_power(self, name: str, it: dict) -> bool:
        """An item with no power of its own is no candidate; endgame sets leave out Thunder-Forged items."""
        # an item with no power of its own is no candidate; a Cannith Crafted skeleton has its whole value in its affix slots
        if not (it.get("buffs") or it.get("effects") or it.get("weapon") or it.get("armor") or it.get("augment_slots")):
            return False
        if self.endgame and ("Thunder-Forged" in name or any((a.get("type") or "").startswith("Thunderforged")
                                                             for a in it.get("augment_slots") or ())):
            return False
        return True

    def _available_to_build(self, slot: str, name: str, it: dict) -> bool:
        """Owned (when a list is given), requirements met, accessible to the build, wearable in the slot under the wear rules."""
        from .. import objectives
        if self.owned_items is not None and name not in self.owned_items:
            return False
        if objectives.item_requirements_unmet(it, self.ctx.race, self.feats, self.D):
            return False
        if not self._accessible(name):
            return False
        ok, _why = wear.allowed(it, slot, self.rules)
        return bool(ok)

    def _accessible(self, name: str) -> bool:
        """``gearsets._accessible`` memoised per item name for this Problem (the verdict depends on the name, the owned packs and the data only)."""
        owned = self.ctx.owned
        if self._acc_owned is not owned:
            self._acc_owned, self._acc_cache = owned, {}
        v = self._acc_cache.get(name)
        if v is None:
            v = self._acc_cache[name] = bool(gearsets._accessible(name, owned, self.D))
        return v

    def _fits_slot(self, slot: str, it: dict) -> bool:
        """Does the item match what the build puts in this slot (main weapon type, off-hand kind, armour)?"""
        spec = self.spec
        w = it.get("weapon") or {}
        cls = gearsets._item_class(it)
        if slot == "Weapon1":
            if self.role in CASTER_ROLES and cls == "weapon" and gearsets.is_implement(it):
                return True                    # RK-8: a caster's Weapon1 is any implement the build may wield, not the weapon type of its gear text
            return bool(spec.get("main")) and w.get("type") == spec["main"]
        if slot == "Weapon2":
            off = spec.get("off")
            if self.role in CASTER_ROLES and cls == "weapon" and gearsets.is_implement(it) and not gearsets.is_two_handed(it):
                return True                    # an off-hand implement
            if not off:
                return False
            caster = self.role in CASTER_ROLES
            if off["kind"] in ("shield", "orb"):
                return cls == "shield" or (cls == "orb" and (caster or off["kind"] == "orb")) if off["kind"] == "shield" or caster \
                    else cls == "orb"
            return cls == "weapon" and w.get("type") == off["type"]
        if slot == "Armor":
            return bool((it.get("armor") or {}).get("type")) and cls != "shield"
        return True

    def augment_opt(self, adef: dict, item: dict | None, kind: str) -> Opt | None:
        if self.profile is not None:
            from . import profile_filter
            if not profile_filter.augment_ok(self, adef, kind):
                return None
        eff, _assumed, _unq = gear.augment_effects(adef, item, self.level)
        contribs = tuple(self.reduce(eff))
        sets = collections.Counter(self.canon_set(s) for s in adef.get("set_bonuses") or ())
        grants = collections.Counter(t.strip() for k in ("grant_augment", "add_augment") for t in adef.get(k) or () if t)
        # GrantAugment and AddAugment; the conditional grant (the Red slot of the Thunderforged tier 3 augments) is left out: it is not always present [M, 2026-12-08]
        sup = bool(adef.get("suppress_set_bonus"))
        if not contribs and not sets and not grants and not sup:
            return None
        return Opt(adef["name"], kind, contribs, dict(sets), dict(grants), minor_artifact=False, suppress=sup)

    def item_opt(self, slot: str, name: str) -> Opt:
        it = self.D.items[name]
        eff, _src, sets, _entry, _a = self.session.piece(slot, gearsets.Pick(name))
        slots: collections.Counter = collections.Counter()
        inline = []
        for a in it.get("augment_slots") or ():
            t = a.get("type") or ""
            if a.get("augments"):
                # a choice of an "Add Augment" slot has its own min_level (the granted slot's): not usable below it
                ch = [o for o in (self.augment_opt(adef, it, "inline") for adef in a["augments"]
                                  if int(adef.get("min_level") or 0) <= self.level) if o is not None]
                if ch:
                    inline.append(tuple(ch))
                continue
            if t.startswith(BAD_SLOT_PREFIXES):
                continue
            tier = self._tier_of(t, it)
            if tier == -1:
                continue
            slots[_slot_key(t, tier)] += 1
        rows = list(eff)
        if slot == "Armor":                                    # the worn armour / shield adds its own ACBonus row (Armor / Shield bonus type)
            rows += self.armour_effects(gear._view(slot, _entry), None)
        elif slot == "Weapon2" and gear._is_shield(it):
            rows += self.armour_effects(None, gear._view(slot, _entry))
        minor = bool(it.get("minor_artifact"))
        return Opt(name, "item", tuple(self.reduce(rows)), dict(sets and {self.canon_set(k): v for k, v in sets.items()}), {},
                   dict(slots), tuple(inline), minor, artifact_filigree_cap(int(it.get("min_level") or 0)) if minor else 0, False,
                   slot == "Weapon1" and bool(it.get("accepts_sentience")) and self.level >= SENTIENT_MIN_LEVEL)

    def siblings(self, slot: str) -> dict:
        """Family -> candidate names of ``slot`` (level variants and Epic / Legendary versions of one item)."""
        fam = self.families.get(slot)
        if fam is None:
            fam = collections.defaultdict(list)
            for o in self.items.get(slot, ()):
                fam[family(o.name)].append(o.name)
            self.families[slot] = fam
        return fam

    def best_sibling(self, slot: str, name: str) -> str | None:
        """Highest-level sibling of ``name`` allowed at the result level (same slots), or None when ``name`` is it."""
        D = self.D
        me = D.items[name]
        rows = [n for n in self.siblings(slot).get(family(name), ()) if D.items[n].get("slots") == me.get("slots")]
        top = max(rows, key=lambda n: (int(D.items[n].get("min_level") or 0), _tier_rank(n), n), default=name)
        return top if top != name else None

    def build_candidates(self, progress=None) -> None:
        """Items per slot, global augments per slot key and filigrees, all reduced to the model (before any weight is known)."""
        self._prepare()
        self.families = {}
        self.unmodelled = collections.Counter()
        D = self.D
        self.items: dict[str, list[Opt]] = {}
        self._candidate_items(progress)
        self._crafted_candidates()
        self._augment_pools()
        self.fils: list[Opt] = []
        for n, f in sorted(D.filigrees.items()):
            eff = list(f.get("effects") or ()) + (list(f.get("rare_effects") or ()) if self.rare else [])
            sets = collections.Counter(self.canon_set(s) for s in (f.get("sets") or ([f["set"]] if f.get("set") else [])))
            o = Opt(n, "fil", tuple(self.reduce(eff)), dict(sets))
            if o.contribs or o.sets:
                self.fils.append(o)
        if self.profile is not None:
            from . import profile_filter
            profile_filter.filter_filigrees(self)

    def _candidate_items(self, progress) -> None:
        """The allowed items of every slot (from the slot index), reduced to options."""
        D = self.D
        idx = gearsets._slot_index(D)
        for slot in self.slots:
            names = []
            for n in idx.get(slot, ()):
                it = D.items[n]
                if self.item_allowed(slot, n, it):
                    names.append(n)
            self.items[slot] = [self.item_opt(slot, n) for n in names]
            if progress:
                progress(f"candidates {slot}: {len(names)}")

    def _crafted_candidates(self) -> None:
        """Crafted items are not in _slot_index (ML 0 "user_sets_level"): add them."""
        D = self.D
        for slot in self.slots:
            have = {o.name for o in self.items[slot]}
            for n, it in D.items.items():
                if _is_craft(n) and n not in have and any(s == slot or (s == "Ring" and slot.startswith("Ring")) for s in it.get("slots") or ()):
                    if self.item_allowed(slot, n, it):
                        self.items[slot].append(self.item_opt(slot, n))

    def _augment_pools(self) -> None:
        """Global augments per slot key (``type`` or ``type|tier``) of the augment slots the candidate items offer."""
        keys: set = set()
        for opts in self.items.values():
            for o in opts:
                keys.update(o.slots)
                for ch in o.inline:
                    for c in ch:
                        keys.update(c.grants)
        self.augs: dict[str, list[Opt]] = {}
        for key in sorted(keys):
            t, _, tier = key.partition("|")
            tier_i = int(tier) if tier else None
            lst = []
            for n in self.aug_by_type.get(t, ()):
                adef = self.D.augments[n]
                if not self._augment_allowed(n, adef, tier_i):
                    continue
                o = self.augment_opt(adef, None, "aug")
                if o is not None:
                    lst.append(o)
            self.augs[key] = lst
        # a global augment that adds a slot (the Legendary Alchemical materials add their tier slot) opens that slot's pool too
        todo = [g for lst in self.augs.values() for o in lst for g in o.grants]
        while todo:
            key = todo.pop()
            if key in self.augs:
                continue
            t, _, tier = key.partition("|")
            lst = [o for o in (self.augment_opt(self.D.augments[n], None, "aug") for n in self.aug_by_type.get(t, ())
                               if self._augment_allowed(n, self.D.augments[n], int(tier) if tier else None)) if o is not None]
            self.augs[key] = lst
            todo.extend(g for o in lst for g in o.grants)

    def _augment_allowed(self, n: str, adef: dict, tier_i: int | None) -> bool:
        """Level, tier, choosable slot type and excluded sources of one global augment."""
        if int(adef.get("min_level") or 0) > self.level or adef.get("enter_value"):
            return False
        if tier_i is not None and int(adef.get("min_level") or 0) != tier_i:
            return False
        if any(str(x).startswith(BAD_SLOT_PREFIXES) for x in adef.get("type") or ()):
            return False
        if "craft" in self.exclude_sources and str(adef.get("file", "")).startswith("Lamordia"):
            return False                     # Viktranium / Lamordia crafted augments need ingredients
        if "event" in self.exclude_sources and "Festive" in n:
            return False
        return True

    def all_queries(self) -> list[tuple]:
        qs: set = set()
        neg: set = set()

        def take(contribs):
            for c in contribs:
                qs.add(c.q)
                if c.amount < 0:
                    neg.add(c.q)
        for opts in self.items.values():
            for o in opts:
                take(o.contribs)
                for ch in o.inline:
                    for c in ch:
                        take(c.contribs)
        for lst in self.augs.values():
            for o in lst:
                take(o.contribs)
        for o in self.fils:
            take(o.contribs)
        sets: set = set()
        for opts in self.items.values():
            for o in opts:
                sets.update(o.sets)
        for lst in self.augs.values():
            for o in lst:
                sets.update(o.sets)
        for o in self.fils:
            sets.update(o.sets)
        self.sets_used = sorted(sets)
        for s in self.sets_used:
            for _n, cs in self.set_tiers(s):
                take(cs)
        self.neg_queries = neg
        return sorted(qs, key=repr)

    # ---- weights by engine finite differences ---------------------------------------------------------------------------
    def synth_effect(self, q: tuple, step: float) -> dict:
        from .. import stats
        t, item, pct, widx = q
        return stats.synth([t], "Untyped", step, items=[item] if item else [], display="gearopt weight probe",
                           percent=pct, weapon=widx, as_item=True)

    def constraint_stats(self) -> list[str]:
        stats_ = {f["stat"] for f in self.floors()} | {c["stat"] for c in self.caps()}
        return sorted(stats_)

    def compute_weights(self, ref_state: dict, workers: int = 1, progress=None, curves: bool = True) -> dict:
        """Marginal of log J per unit of every query at ``ref_state`` (engine finite differences), the sensitivity of the floor and cap
        stats to every query, and for the queries that matter a concave piecewise-linear value curve measured at 5x and 25x the step
        (and at minus 1x, 5x, 25x for the queries some candidate lowers): ``{"w", "c", "seg", "curve", "base"}``."""
        self._ref_res = self.assemble(ref_state)
        base = self.evaluate(ref_state)
        queries = self.all_queries()
        step_of = lambda q: STEP_BY_TYPE.get(q[0], STEP_DEFAULT)         # noqa: E731
        tasks = [("syn", (q, step_of(q))) for q in queries]
        results = run_parallel(self, tasks, workers)
        w, c = {}, {}
        cstats = self.constraint_stats()
        for (_k, (q, step)), r in zip(tasks, results):
            w[q] = (r["logJ"] - base["logJ"]) / step
            row = {}
            for s in cstats:
                v1, v0 = self.stat_value(r["flat"], s), self.stat_value(base["flat"], s)
                if v1 is not None and v0 is not None and abs(v1 - v0) > 1e-9:
                    row[s] = (v1 - v0) / step
            if row:
                c[q] = row
        curve: dict = {q: {0.0: 0.0, step_of(q): w[q] * step_of(q)} for q in queries}
        if curves:
            live = [q for q in queries if (abs(w[q]) * step_of(q) * 25 > CURVE_MIN) or q in c]
            more = []
            for q in live:
                st = step_of(q)
                more += [(q, m * st) for m in (5, 25)]
                if q in self.neg_queries:
                    more += [(q, -m * st) for m in (1, 5, 25)]
            res2 = run_parallel(self, [("syn", x) for x in more], workers)
            for (q, x), r in zip(more, res2):
                curve[q][x] = r["logJ"] - base["logJ"]
        seg = {q: concave_lines(sorted(pts.items())) for q, pts in curve.items() if len(pts) > 2 or q in c}
        out = {"w": w, "c": c, "seg": seg, "curve": curve, "base": base}
        if self.mrr_coupling:
            self._mrr_coupling_weights(out, queries, workers)
        return out

    def _mrr_coupling_weights(self, W: dict, queries: list, workers: int) -> None:
        """Opt-in MRR / MRRCap coupling: measure the curve of the EFFECTIVE MRR with the real evaluator (the cap lifted by ``LIFT``, the raw MRR
        moved by ``x`` around the reference) and store it in ``W["mrr"]``; the two queries leave the separable value (``W["seg"]``), keep a
        ranking weight (the slope of the curve at the reference, for the pruning and shortlists only) and stay tracked (empty row of ``W["c"]``).
        Nothing is stored (``W["mrr"]`` absent) when no candidate carries either query or the sheet has no MRR."""
        base_flat = W["base"]["flat"]
        raw_ref = base_flat.get("mrr")
        qs = [q for q in mrrcouple.QUERIES if q in queries]
        if not qs or not isinstance(raw_ref, (int, float)):
            return
        cap_ref = base_flat.get("mrr_cap")
        cap_ref = float(cap_ref) if isinstance(cap_ref, (int, float)) else None
        step = STEP_BY_TYPE.get("MRR", STEP_DEFAULT)
        xs = {0.0} | {m * step for m in mrrcouple.STEPS} | {-m * step for m in mrrcouple.STEPS}
        if cap_ref is not None and cap_ref < raw_ref:
            xs.add(cap_ref - raw_ref)                           # the kink of the reference itself: the curve is exact at the cap
        xs = sorted(xs)
        res = run_parallel(self, [("mrrc", (x, cap_ref is not None)) for x in xs], workers)
        j0 = res[xs.index(0.0)]["logJ"]
        pts = {x: r["logJ"] - j0 for x, r in zip(xs, res)}
        lines = concave_lines(sorted(pts.items()))
        slope0 = max(0.0, (pts[step] - pts[0.0]) / step)
        for q in qs:
            W["seg"].pop(q, None)
            W["w"][q] = slope0
            W["c"].setdefault(q, {})
        declared = set(self.sc.get("stances") or ()) | set(getattr(self.ebuild, "stances", None) or ())
        W["mrr"] = {"raw_ref": float(raw_ref), "cap_ref": cap_ref, "lines": lines, "slope0": slope0, "points": pts,
                    "armour": mrrcouple.armour_rules(self.refctx.stances, declared, self.refctx.feats)}


def concave_lines(points: list) -> list[tuple[float, float]]:
    """Lines ``(slope, intercept)`` whose minimum is the concave piecewise-linear fit of ``points`` ``[(x, g)]`` (``(0, 0)`` included):
    the chord slopes left to right are made non-increasing by pooling adjacent violators; ``g(x) = min(slope * x + intercept)``."""
    segs = [[x0, g0, x1, g1] for (x0, g0), (x1, g1) in zip(points, points[1:]) if x1 > x0]
    stack: list = []
    for sg in segs:
        stack.append(sg)
        while len(stack) >= 2:
            a, b = stack[-2], stack[-1]
            sa, sb = (a[3] - a[1]) / (a[2] - a[0]), (b[3] - b[1]) / (b[2] - b[0])
            if sa < sb - 1e-15:
                stack.pop()
                stack.pop()
                stack.append([a[0], a[1], b[2], b[3]])
            else:
                break
    out = []
    for x0, g0, x1, g1 in stack:
        slope = (g1 - g0) / (x1 - x0)
        out.append((slope, g0 - slope * x0))
    return out or [(0.0, 0.0)]


# ---------------------------------------------------------------------------------------------------------------------
# parallel evaluation (fork: the workers share the loaded data and the problem)
# ---------------------------------------------------------------------------------------------------------------------
_W: Problem | None = None


def _worker(task):
    kind, arg = task
    P = _W
    if kind == "syn":
        q, step = arg
        res = copy.copy(P._ref_res)
        res.effects = list(P._ref_res.effects) + [(P.synth_effect(q, step), "Synthetic: probe")]
        sheet = P.sheet_of(res)
        parts = P.figures(sheet)
        return {"logJ": P.logj(parts), "flat": _flat(sheet["values"])}
    if kind == "mrrc":                                   # effective MRR probe: cap lifted (when one is in force), raw MRR moved by x
        x, lift = arg
        res = copy.copy(P._ref_res)
        extra = ([(P.synth_effect(mrrcouple.Q_CAP, mrrcouple.LIFT), "Synthetic: probe")] if lift else [])
        if x:
            extra.append((P.synth_effect(mrrcouple.Q_RAW, x), "Synthetic: probe"))
        res.effects = list(P._ref_res.effects) + extra
        sheet = P.sheet_of(res)
        return {"logJ": P.logj(P.figures(sheet)), "flat": _flat(sheet["values"])}
    if kind == "state":
        state, extra = arg
        return P.evaluate(state, extra)
    raise ValueError(kind)


def run_parallel(problem: Problem, tasks: list, workers: int = 1) -> list:
    """Run ``_worker`` over tasks, in forked processes when ``workers > 1`` (each task costs one stats.compute, ~0.1-0.4 s)."""
    global _W
    _W = problem
    problem.evals += len(tasks)
    if workers <= 1 or len(tasks) < 4 or "fork" not in multiprocessing.get_all_start_methods():
        return [_worker(t) for t in tasks]
    ctx = multiprocessing.get_context("fork")
    with ctx.Pool(min(workers, len(tasks))) as pool:
        return pool.map(_worker, tasks, chunksize=max(1, len(tasks) // (workers * 4)))
