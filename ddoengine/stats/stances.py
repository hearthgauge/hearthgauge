"""Stances: automatic ones, epic past-life stances, owned / available stances and the toggle choice.

Mixin of ``engine._Engine``: methods use ``self`` state defined in ``base``."""
from __future__ import annotations

import re

from .. import effects as fx
from . import settleproof
from .consts import EPIC_STANCES_DEFAULT, METAMAGIC_STANCES, OFFENSIVE_TYPES

_BURST_RX = re.compile(r"\bfor (?:the next |up to )?(\d+) seconds", re.I)
_BURST_MEMO: dict = {}


def _burst_seconds(text: str):
    """Seconds named by a stance description ("for the next 30 seconds"), as the matched string, else ``None``; a pure function of
    the text, memoised by it (engine loop 13)."""
    try:
        return _BURST_MEMO[text]
    except KeyError:
        m = _BURST_RX.search(text)
        if len(_BURST_MEMO) >= 65536:
            _BURST_MEMO.clear()
        out = _BURST_MEMO[text] = m.group(1) if m else None
        return out


_STANCE_NAMES: dict = {}        # id(reqs) -> (reqs, stance_names(reqs)); the requirement blocks of the effects are shared and never edited (``effects.freeze``)


class StancesMixin:
    """Stances: automatic ones, epic past-life stances, owned / available stances and the toggle choice."""

    # ================================================================== stances
    def auto_stances(self) -> set:
        """Stances du scénario + automatiques (équipement) + type d'arme [E] §7."""
        ctx = self.ctx
        stances = set(self.sc.get("stances") or ())
        stances |= set(getattr(self.build, "stances", None) or ())     # stances déclarées par l'auteur (build.txt)
        known = None
        for name in sorted(self._declared_stances()):               # engine loop 144: an unknown or unowned declared stance warns, as a toggle does
            if known is None:
                groups = getattr(self.data, "weapon_groups", None) or {}
                known = dict(self.owned_stances())
                known.update(dict.fromkeys(groups))                 # a weapon group or weapon type ('Handwraps', 'Melee') is added by the wielded weapon, a Builder import lists it
                known.update(dict.fromkeys(t for v in groups.values() for t in v))
            if name not in self.data.stances and name not in known and name not in self.data.races and name != self.build.race:     # a Builder file lists the race among its active stances
                self.warn(f"[stances] declared stance {name!r} is unknown or not owned. Fix: use a stance name of the game (Stances.xml) that the build owns")
        if self.sc.get("reduce_size"):
            stances.add("Reduce Self")
        if self.sc.get("metamagics"):
            stances |= set(METAMAGIC_STANCES)
        stances |= self.epic_past_life_stances()
        self.resolve_as_played_sliders()
        ctx.sliders = dict(self.sc.get("sliders") or {})        # engine loop 96: the sliders are read by every round (they used to be set only after the last one)
        stances |= self.toggle_stances()
        for w in (ctx.weapon_main, ctx.weapon_off):
            if w and w.get("type") and not w.get("empty"):
                stances.add(w["type"])
        if ctx.weapon_main and not ctx.weapon_main.get("empty"):
            groups = ctx.weapon_main.get("groups", set())
            if "Melee" in groups:
                stances.add("Melee")
            if "All Ranged" in groups or "Ranged" in groups:
                stances.add("Ranged")
        plan = settleproof.auto_plan(self.data)
        loop_found: set = set()                     # every automatic stance the loop switched on (re-checked below)
        added = None                                # the stances the previous pass added (None: first pass, every automatic stance is tested)
        for _ in range(4):
            ctx.stances = set(stances)
            groups_moved = self.apply_group_weapon_effects()
            # engine loop 38: ``new`` keeps ``stances`` anyway, a stance already in it is not tested again. Engine loop 66: from the second pass
            # on, only the automatic stances that test a stance the last pass added, or weapon groups the pass rewrote, can have changed their
            # answer (``settleproof.auto_plan``); the others tested False with the same inputs.
            found = {n for n, reqs, refs, weapons, unknown in plan
                     if n not in stances and (added is None or unknown or (weapons and groups_moved) or not refs.isdisjoint(added))
                     and fx.reqs_met(reqs, ctx)}
            new = stances | found
            if new == stances:
                break
            added = found
            loop_found |= found
            stances = new
        stances = self._drop_unmet_stances(stances, loop_found, plan)
        # [E] Build.cpp:3892-3905 (``Build::IsStanceActive``): the no-space stance "FavoredWeapon" (Grace / Knowledge of Battle in
        # FavoredSoul.class.xml l.1298, 1322, 1356, 1380) is the auto stance "Favored Weapon" (weapon-group check) AND at least min(20, level)/2
        # Favored Soul levels. Not a frame-only alias: the Builder code does it.
        stances.discard("FavoredWeapon")      # IsStanceActive overwrites the result: a listed FavoredWeapon is dropped when the conditions fail
        cbl = list(self.build.classes_by_level or [])
        fs_levels = cbl[:self.level].count("Favored Soul") if cbl else ctx.class_levels.get("Favored Soul", 0)   # ClassLevels("Favored Soul", Level())
        if "Favored Weapon" in stances and fs_levels >= min(20, self.level) // 2:
            stances.add("FavoredWeapon")
        ctx.stances = set(stances)
        return stances

    def _drop_unmet_stances(self, stances: set, loop_found: set, plan: list) -> set:
        """Engine loop 96: drops the stances whose conditions fail against the final stance set, until none more drops (it only removes, so it ends).

        Two kinds: (1) an automatic stance the loop switched on whose ``none_of`` stance appeared in the same pass (Swashbuckling under Medium
        Armor: the loop only adds); (2) a stance that ``Stances.xml`` gates with ActiveRequirements without the Auto flag (Wind / Mountain / Ocean /
        Sun Stance need Centered, the Imbue stances a wild-shape form), whether it came from a toggle, the scenario or the build [E]. A dropped
        non-automatic stance is reported in a warning."""
        ctx = self.ctx
        reqs_of = {n: reqs for n, reqs, *_ in plan}
        gated = {n: (self.data.stances.get(n) or {}).get("auto_reqs") for n in stances
                 if n not in loop_found and not (self.data.stances.get(n) or {}).get("auto")}
        gated = {n: r for n, r in gated.items() if r}
        if not loop_found and not gated:
            return stances
        dropped_any = False
        for _ in range(6):
            ctx.stances = set(stances)
            bad = {n for n in stances if (n in loop_found and not fx.reqs_met(reqs_of[n], ctx)) or (n in gated and not fx.reqs_met(gated[n], ctx))}
            if not bad:
                break
            for n in sorted(bad & set(gated)):
                self.warn(f"[stances] {n} is switched off: its ActiveRequirements are not met")
            stances = stances - bad
            loop_found -= bad
            dropped_any = True
        if dropped_any:
            ctx.stances = set(stances)
            self.apply_group_weapon_effects()
        return stances

    # ----- as-played state of the build (scenario keys archers_focus_stacks, defensive_stance, battle_guard_stacks)
    #: [E] slider name of Precise Shot in Feats.xml is "Archer's Focus " (trailing space, to keep it apart from the stance); data/cache/feats.json
    #: stores it WITHOUT the space (measured 2026-12-06), so both spellings are set: a lookup is by exact name.
    ARCHERS_FOCUS_SLIDERS = ("Archer's Focus", "Archer's Focus ")
    ARCHERS_FOCUS_CAP = (15, 25)                      # [E] Feats.xml Precise Shot: "Max stacks: 15 or 25 with Deepwood Stalker enhancement"
    DEFENSIVE_GROUP = "Defensive Combat Stance"       # [E] Stances.xml group of Sacred / Stalwart / Nature's Defense

    def owns_improved_archers_focus(self) -> bool:
        """True when the build bought Improved Archer's Focus (Deepwood Stalker, Horizon Walker or Ninja Spy: 25 stacks instead of 15) [E]."""
        return any("improved archer's focus" in str(part).lower() for key in self.ctx.enhancements for part in key if part)

    def archers_focus_stacks(self):
        """Stacks of the scenario's Archer's Focus, or None when it is not applied (key absent, no Precise Shot, no ranged weapon in hand).

        ``"auto"`` = the owned cap (15, or 25 with Improved Archer's Focus); an integer is clamped to that cap. Level E for the +5 Ranged Power per
        stack and the cap (Feats.xml), D for the uptime (the stance needs standing still; the XML gives no stacking time) [2026-12-06]."""
        want = self.sc.get("archers_focus_stacks")
        if want is None or not self.feat_count.get("Precise Shot"):
            return None
        wm = self.ctx.weapon_main
        if not wm or wm.get("empty") or not ({"All Ranged", "Ranged"} & set(wm.get("groups") or ())):
            return None
        cap = self.ARCHERS_FOCUS_CAP[1 if self.owns_improved_archers_focus() else 0]
        n = cap if want == "auto" else min(int(want), cap)
        if want != "auto" and int(want) > cap:
            self.warn(f"[scenario] archers_focus_stacks {want} exceeds the owned cap {cap}: clamped")
        return n

    def resolve_as_played_sliders(self) -> None:
        """Puts the as-played sliders (Archer's Focus, Battle Guard) into ``self.sc["sliders"]`` on a copy of the scenario; explicit sliders win.

        ``settle`` copies ``sc["sliders"]`` into the effect context after the last ``auto_stances`` call, so this runs from ``auto_stances``."""
        sliders = dict(self.sc.get("sliders") or {})
        before = dict(sliders)
        n = self.archers_focus_stacks()
        if n is not None and not any(k in sliders for k in self.ARCHERS_FOCUS_SLIDERS):
            for k in self.ARCHERS_FOCUS_SLIDERS:
                sliders[k] = float(n)
            self.flag(f"archers_focus_stacks={n}")
        bg = self.sc.get("battle_guard_stacks")
        if bg is not None and "Battle Guard" not in sliders:
            # Battle Guard comes from Shield Attack (Vanguard Shield Smash, Unyielding Sentinel Celestial Mandate), not from a Defensive Combat Stance:
            # the XML slider has no stance requirement [E]. The stacks are a slider value (no effect without an owned source).
            sliders["Battle Guard"] = float(bg)
            self._bg_slider_set = True
        if getattr(self, "_bg_slider_set", False) and (self.sc.get("defensive_stance") is True or self.owns_battle_guard_source()):
            self.flag(f"battle_guard_stacks={bg}")      # said for a stance-on sheet (as before) and for a build that owns a source
        if sliders != before:
            self.sc = dict(self.sc, sliders=sliders)

    def owns_battle_guard_source(self) -> bool:
        """True when an owned effect reads the ``Battle Guard`` slider (Vanguard Shield Smash, Unyielding Sentinel Celestial Mandate: its ``CreateSlider``) [E]."""
        return any("Battle Guard" in (e.effect.get("items") or ()) for _, e in self.pool._by_type.get("CreateSlider", ()))

    def defensive_stances(self) -> set:
        """The owned Defensive Combat Stance (one: the group's stances exclude each other) when ``scenario["defensive_stance"]`` is True.

        ``"auto"`` is not resolved here (stats does not know the role): ``simparse`` sets it to True for a tank engine; stats leaves it off and flags it."""
        mode = self.sc.get("defensive_stance")
        if mode == "auto":
            if any(g == self.DEFENSIVE_GROUP for g in self.owned_stances().values()):
                self.flag("defensive_stance_unresolved")     # the caller (simparse) knows the role: it sets True for a tank engine
            return set()
        if mode is not True:
            return set()
        owned = sorted(n for n, g in self.owned_stances().items() if g == self.DEFENSIVE_GROUP)
        if len(owned) > 1:
            gain = self._defensive_gains(owned)
            owned.sort(key=lambda n: (-gain[n], n))      # best PRR + MRR first, the name breaks a tie (the former pick)
        if owned:
            self.flag("defensive_stance=" + owned[0])
        return set(owned[:1])

    def _defensive_gains(self, owned: list) -> dict:
        """``{stance: PRR + MRR it adds}`` for each owned Defensive Combat Stance, read from the PRR / MRR effects gated by that stance (the stance's own
        +8 / +10 and the Improved / Greater effects that need it) with the other defensive stances off. The stances exclude each other, so the player
        switches on the one that adds the most [M, the sum ignores stacking caps, 2026-12-16]."""
        ctx = self.ctx
        gated = self._stance_effects()
        saved = ctx.stances
        base = set(saved) - set(owned)
        out = {}
        try:
            for name in owned:
                ctx.stances = base | {name}
                out[name] = sum(fx.amount(e.effect, ctx, e.stacks) for e in gated.get(name, ())
                                if e.type in ("PRR", "MRR") and fx.reqs_met(e.effect.get("reqs"), ctx))
        finally:
            ctx.stances = saved
        return out

    def epic_past_life_stances(self) -> set:
        """Stances des vies passées épiques possédées, selon ``scenario["epic_past_life_stances"]``.

        ``"all"`` : toutes (les stances d'un Past Life: <sphère>: <nom> sont des bascules du joueur, §7 : le
        scénario décide) ; ``"none"`` : aucune. Défaut : voir ``EPIC_STANCES_DEFAULT`` [D].
        """
        mode = self.sc.get("epic_past_life_stances", EPIC_STANCES_DEFAULT)
        if mode in (None, False, "none"):
            return set()
        out: set = set()
        for name in self.feat_count:
            feat = self.data.feats.get(name) or {}
            if feat.get("acquire") == "EpicPastLife":
                out |= {s["name"] for s in feat.get("stances") or ()}
        if isinstance(mode, (list, tuple, set, frozenset)):      # round 7 (S1): only the named stances (Doublestrike on, Fortification off...)
            out &= set(mode)
        return out

    # ----- stances: owned, offensive, toggles
    def _stance_effects(self) -> dict:
        """``{stance: [Entry, ...]}`` pool entries whose requirements name the stance (positive requirement)."""
        # The index is built once per pool and extended with the entries added since (a pool only grows, in insertion order), so the
        # dict equals a rebuild from scratch; callers only read it.
        # Invariant: Pool entries are append-only and an entry's effect["reqs"] is not edited after the entry is added; removing or editing
        # entries would leave this index stale (gear.py edits reqs before the effect reaches the pool).
        pool = self.pool
        state = self.__dict__.get("_stance_fx")
        if state is None or state[0] is not pool:
            state = self._stance_fx = [pool, 0, {}]
        entries, out = pool._entries, state[2]
        n = len(entries)
        if state[1] < n:
            for e in entries[state[1]:] if state[1] else entries:
                reqs = e.effect.get("reqs")
                if not reqs:
                    continue              # no requirements, no stance (``stance_names`` returns an empty set)
                key = id(reqs)
                hit = _STANCE_NAMES.get(key)
                if hit is None or hit[0] is not reqs:
                    if len(_STANCE_NAMES) > 100_000:
                        _STANCE_NAMES.clear()
                    hit = _STANCE_NAMES[key] = (reqs, fx.stance_names(reqs))     # engine loop 66: a pure function of the shared, never edited block
                for name in hit[1]:
                    out.setdefault(name, []).append(e)
            state[1] = n
        return out

    def owned_stances(self) -> dict:
        """``{name: group}`` of the stances this build can switch on: stances of owned feats, bought items and selections, and stances named in the
        requirements of an effect whose own source name contains the stance name (Trick Shot style) [D]."""
        out: dict = {}
        for name in self.feat_count:
            for st in (self.feat_of(name) or {}).get("stances") or ():
                out[st["name"]] = self._stance_group(st)
        self._add_enhancement_stances(out)
        self._add_effect_named_stances(out)
        return out

    def _stance_group(self, st: dict) -> str:
        """Group of a stance block: its own, else the one of ``Stances.xml``, else ``""``."""
        return st.get("group") or (self.data.stances.get(st["name"]) or {}).get("group") or ""

    def tree_item_index(self, tree: str) -> dict:
        """``{item name: first item of that name}`` of an enhancement tree of the data, built once per engine (the data does not change during a run);
        the former ``next(i for i in items if i.get("name") == name)`` scans return the same item."""
        indexes = self.__dict__.get("_tree_idx")
        if indexes is None:
            indexes = self._tree_idx = {}
        index = indexes.get(tree)
        if index is None:
            index = indexes[tree] = {}
            for i in (self.data.trees.get(tree) or {}).get("items") or ():
                index.setdefault(i.get("name"), i)
        return index

    def _add_enhancement_stances(self, out: dict) -> None:
        """Adds to ``out`` the stances of the bought enhancement items and of their selected selection."""
        for (tree, item_name, sel), ranks in self.ctx.enhancements.items():
            it = self.tree_item_index(tree).get(item_name)
            if it is None:
                continue
            blocks = [it] + ([s for s in it.get("selections") or () if s.get("name") == sel] if sel else [])
            for blk in blocks:
                for st in blk.get("stances") or ():
                    out[st["name"]] = self._stance_group(st)

    def _add_effect_named_stances(self, out: dict) -> None:
        """Adds to ``out`` the stances named in effect requirements, when a non-item source (or its display) contains the stance name."""
        for name, entries in self._stance_effects().items():
            if name in out:
                continue
            if any(name.lower() in str(e.source).lower() or name.lower() in str(e.effect.get("display") or "").lower() for e in entries
                   if e.origin != "item"):
                out[name] = (self.data.stances.get(name) or {}).get("group") or ""

    def _stance_profile(self, name: str, gated: dict) -> tuple:
        """``(score, drawback, summary)`` of a stance from the effects gated by it."""
        weights = self.p("toggle_weights")
        if weights == "uniform":                      # sweep alternative (PARAM_RANGES): every offensive point is worth 1
            weights = {}
        score, parts, drawback = 0.0, [], False
        for e in gated.get(name, ()):
            amt = fx.amount(e.effect, self.ctx, e.stacks)
            if e.type in OFFENSIVE_TYPES:
                if amt < 0 and e.type not in ("SpellPower", "UniversalSpellPower"):
                    drawback = True
                score += weights.get(e.type, 1.0) * amt
                parts.append(f"{amt:+g} {e.type}")
        return score, drawback, ", ".join(parts[:4])

    def stances_available(self) -> list:
        """``[{"name", "group", "offensive", "effects_summary"}]`` for every stance the build owns (design 5.1)."""
        gated = self._stance_effects()
        out = []
        members = set().union(*(getattr(self.data, "weapon_groups", None) or {}).values()) if getattr(self.data, "weapon_groups", None) else set()
        for name, group in sorted(self.owned_stances().items()):
            st = self.data.stances.get(name) or {}
            if st.get("auto") or name in members:        # automatic stances (armour, shield, style) and weapon types switch themselves on
                continue
            score, drawback, summary = self._stance_profile(name, gated)
            out.append({"name": name, "group": group or st.get("group") or "", "offensive": bool(score > 0 and not drawback),
                        "effects_summary": summary or (st.get("description") or "").split("\n")[0][:80]})
        return out

    def _toggle_class_excluded(self, name: str, st: dict) -> bool:
        """Stances that ``toggles: "auto"`` leaves to other scenario keys: past-life stances (``epic_past_life_stances`` decides the epic
        ones; iconic and racial past-life stances are never assumed on), metamagic stances (``metamagics``) and the player's own "User"
        group (size changes, boosts, Reaper) [D]."""
        if (st.get("group") or "") in ("User", "Metamagics", "Iconic", "Major Form"):
            return True
        if any(name in members for members in (getattr(self.data, "weapon_groups", None) or {}).values()):
            return True                      # weapon-type stances (Dagger, Longsword...) follow the wielded weapon, they are not toggles
        burst = _burst_seconds(st.get("description") or "")
        if burst is not None and float(burst) <= float(self.p("toggle_max_burst_s")):
            return True
        return any(str(src).startswith("Feat: Past Life:") for src in st.get("sources") or ())

    def _auto_toggles(self) -> set:
        """Offensive stances to switch on for ``toggles: "auto"``: owned, not automatic, offensive without an attack drawback, not excluded,
        and one per mutually exclusive set (best weighted score) [audit-dps-weapon fix 3, level D weights]."""
        gated = self._stance_effects()
        exclude = set(self.p("toggle_exclude"))
        groups = set(self.p("toggle_exclusive_groups"))
        cands = []
        for name, group in self.owned_stances().items():
            st = self.data.stances.get(name) or {}
            if name in exclude or st.get("auto") or self._toggle_class_excluded(name, st):
                continue
            score, drawback, _ = self._stance_profile(name, gated)
            if score > 0 and not drawback:
                cands.append((score, name, group or st.get("group") or "", set(st.get("incompatible") or ())))
        cands.sort(key=lambda c: (-c[0], c[1]))
        chosen: list = []
        declared = self._declared_stances()         # engine loop 144: declared stances are on already, so a same-group or incompatible auto pick is dropped
        owned = self.owned_stances()
        for name in sorted(declared):
            st = self.data.stances.get(name) or {}
            chosen.append((0.0, name, owned.get(name) or st.get("group") or "", set(st.get("incompatible") or ())))
        for score, name, group, bad in cands:
            clash = any(name in c[3] or c[1] in bad or (group and group == c[2] and group in groups) for c in chosen)
            if not clash:
                chosen.append((score, name, group, bad))
        return {c[1] for c in chosen if c[1] not in declared}

    def _declared_stances(self) -> set:
        """Stances the scenario (``stances``) and the build file (``Stances:`` header) switch on by name."""
        return set(self.sc.get("stances") or ()) | set(getattr(self.build, "stances", None) or ())

    def toggle_stances(self) -> set:
        """Stances added by the scenario key ``toggles``: ``"none"`` / absent (nothing), ``"auto"`` or an explicit list of names (a list
        that holds ``"auto"`` adds the automatic stances to the listed ones)."""
        if self._toggles is not None:
            return self._toggles
        mode = self.sc.get("toggles")
        out: set = set()
        if mode == "auto":
            out = self._auto_toggles()
            self.flag("toggles_auto")
        elif isinstance(mode, (list, tuple, set, frozenset)):
            out = set(mode)
            if "auto" in out:
                # "auto" inside a list: the automatic offensive stances plus the listed ones (a leveling plan's defensive forms, e.g. a
                # Pale Master shroud, which "auto" never switches on)
                out = (out - {"auto"}) | self._auto_toggles()
                self.flag("toggles_auto")
            for name in out:
                if name not in self.data.stances and name not in self.owned_stances():
                    self.warn(f"[scenario] toggle names an unknown stance: {name!r}")
            self.flag("toggles_list")
        elif mode not in (None, False, "none", ""):
            self.warn(f"[scenario] toggles {mode!r} not understood (use 'none', 'auto' or a list of stance names)")
        out = out | self.defensive_stances()
        self._toggles = out
        return out
