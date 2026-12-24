"""Rules tied to the damage engines: fighting style versus weapons (``STYLE_CHAINS``, ``gear_stances``, ``style_mismatch``), class
thresholds, feats that are dead for an engine (``dead_feats``) and alignment-half feats. Depends on ``rules`` and ``gear_check``."""
from __future__ import annotations

from .. import cache
from .. import effects as fx
from .rules import HEROIC_LEVELS
from .gear_check import _gear_text


# --------------------------------------------------------------------------- fighting style versus weapons (B7)

# Fighting-style feat chains and the stances in which their effects work. [E] every effect of these feats (cache feats.effects) is
# gated by one of the stances named here (Single Weapon Fighting, Two Handed Fighting / Bastard Sword / Dwarven Axe, Shield, Sword and
# Board) except Two Weapon Fighting, whose offhand-attack effects are not stance-gated: for it the stances are the ones that give an
# offhand attack, a weapon in each hand or handwraps [M] ddowiki Two weapon fighting ("Handwraps users ... this feat grants them the
# off-hand proc bonuses", copy of 2026-02-19 in data/wiki) and the effect of Two Weapon Defense (stance Two Weapon Fighting or
# Handwraps). The four chains are verified against the cache by tests (``StyleMismatchTests.test_chain_table_matches_effects``).
# Ranged chains (Point Blank Shot, Rapid Shot ...) are not covered: they serve prerequisites of other lines (Arcane Archer ...). 2026-11-07
STYLE_CHAINS = (
    ("Single Weapon Fighting", ("Single Weapon Fighting", "Improved Single Weapon Fighting", "Greater Single Weapon Fighting",
                                "Perfect Single Weapon Fighting", "Single Weapon Specialty"), ("Single Weapon Fighting",)),
    ("Two Weapon Fighting", ("Two Weapon Fighting", "Improved Two Weapon Fighting", "Greater Two Weapon Fighting",
                             "Perfect Two Weapon Fighting", "Oversized Two Weapon Fighting", "Two Weapon Defense",
                             "Two Weapon Specialty"), ("Two Weapon Fighting", "Handwraps")),
    ("Two Handed Fighting", ("Two Handed Fighting", "Improved Two Handed Fighting", "Greater Two Handed Fighting",
                             "Perfect Two Handed Fighting", "Two Handed Specialty"),
     ("Two Handed Fighting", "Bastard Sword", "Dwarven Axe")),
    ("Shield", ("Shield Mastery", "Improved Shield Mastery", "Greater Shield Mastery", "Perfect Shield Mastery",
                "Improved Shield Bash", "Shield Mastery Specialty"), ("Shield", "Sword and Board")),
    # Round 3 (finding 6): the martial-arts feats of a monk work only while Centered (cloth or no armour, light load, an off hand that is
    # empty or a centering weapon: Stances.xml "Centered" auto_reqs, so a shield breaks it). [E] Legendary Martial Arts: every effect gated
    # by Stance Centered. Improved Martial Arts has an ungated effect and is left out. 2026-11-07
    ("Centered", ("Legendary Martial Arts",), ("Centered",)),
)
#: Stances read from the gear (the auto stances of ``Stances.xml`` plus the weapon type names, as ``stats.auto_stances`` does).
_STYLE_STANCES_SEEN = frozenset(st for _n, _f, sts in STYLE_CHAINS for st in sts) | {
    "Sword and Board", "Unarmed", "Thrown Weapon", "Ranged Combat", "Melee", "Ranged"}
_STYLE_CACHE: dict = {}
_STYLE_CACHE_MAX = 256                          # [D] bounded memo of gear text -> stances (one gear resolve is about 70 ms), 2026-11-07


def _weapon_ctx_dict(w, D) -> dict:
    """An effects weapon dict; an empty slot is the type ``Empty`` (WeaponGroupings.xml puts ``Empty`` in several groups) [E]."""
    if not w:
        groups = {g for g, members in (getattr(D, "weapon_groups", None) or {}).items() if "Empty" in members}
        return {"type": "Empty", "groups": groups | {"Empty"}, "name": None, "empty": True}
    return {"type": w.get("type"), "groups": set(w.get("groups") or ()), "name": w.get("name")}


def gear_stances(gear_text: str, level: int = 36, data=None):
    """Stances the gear puts the build in, over every gear set that holds a main-hand weapon: ``frozenset`` of the style-related
    stance names, or ``None`` when no set has one (nothing to judge). Same rule as ``stats.auto_stances`` (the
    automatic stances of ``Stances.xml`` evaluated on the main hand, the off hand or shield and the slot types) [E]."""
    from .. import gear as gearmod
    D = data if data is not None else cache.load()
    key = (id(D), int(level), gear_text or "")
    if key in _STYLE_CACHE:
        return _STYLE_CACHE[key]
    entries = gearmod.parse(gear_text or "")
    names = gearmod.gear_sets(entries) if entries else []
    out = None
    for name in (names or [None]):
        if not entries:
            break
        res = gearmod.resolve(entries, level=level, data=D, gear_set=name)
        if not res.weapon_main:                         # no main-hand weapon read (conformed or partial gear): nothing to judge
            continue
        ctx = fx.Context(data=D)
        ctx.slots = dict(res.slots or {})
        ctx.weapon_main = _weapon_ctx_dict(res.weapon_main, D)
        ctx.weapon_off = _weapon_ctx_dict(res.weapon_off if res.weapon_off else res.shield, D)
        stances = set()
        for w in (ctx.weapon_main, ctx.weapon_off):
            if w.get("type") and not w.get("empty"):
                stances.add(w["type"])
        if not ctx.weapon_main.get("empty"):
            groups = ctx.weapon_main.get("groups", set())
            if "Melee" in groups:
                stances.add("Melee")
            if "All Ranged" in groups or "Ranged" in groups:
                stances.add("Ranged")
        autos = [(n, st) for n, st in (getattr(D, "stances", None) or {}).items() if st.get("auto") and st.get("auto_reqs")]
        for _ in range(4):
            ctx.stances = set(stances)
            found = {n for n, st in autos if fx.reqs_met(st["auto_reqs"], ctx)}
            if stances | found == stances:
                break
            stances |= found
        ctx.stances = set(stances)
        out = (out or frozenset()) | frozenset(stances & _STYLE_STANCES_SEEN)
    if len(_STYLE_CACHE) >= _STYLE_CACHE_MAX:
        _STYLE_CACHE.clear()
    _STYLE_CACHE[key] = out
    return out


def _chosen_prerequisites(D, keep: list, owned: set) -> set:
    """Feats of ``owned`` that the Feat requirements of ``keep`` need, transitively."""
    needed: set = set()
    stack = list(keep)
    while stack:
        ft = D.feats.get(stack.pop()) or {}
        reqs = ft.get("requirements") or {}
        groups = [reqs.get("all") or []] + [g if isinstance(g, list) else [g] for g in reqs.get("one_of") or []]
        for grp in groups:
            for r in grp:
                if isinstance(r, dict) and r.get("type") == "Feat":
                    for it in r.get("item") or []:
                        if it in owned and it not in needed:
                            needed.add(it)
                            stack.append(it)
    return needed


def style_mismatch(build, data=None, gear=None) -> list[dict]:
    """Fighting-style feat chains the build took but its weapons never use (B7): ``[{"chain", "feats", "needs", "active",
    "hp_style_feats"}]``, empty when the gear is unknown (no main-hand weapon read) or every chain is usable.

    A chain is usable when the gear puts the build in one of its stances (:data:`STYLE_CHAINS`). A feat of an unusable chain is
    left out when another chosen feat that is not itself in an unusable chain needs it (for example Greater Single Weapon
    Fighting is the prerequisite of Two Handed Specialty, which wants "a greater style other than its own"). The combat-style
    hit-point bonus (``HitpointsStyleBonus``, 25 % of the class hit points per feat, at most 4 feats, ``stats.compute_hp``) is not
    stance-gated, so ``hp_style_feats`` says how many of the build's chosen style feats still count for it.
    """
    D = data if data is not None else cache.load()
    text = _gear_text(build, gear)
    if not text.strip():
        return []
    chosen = [f.get("name") for f in (build.feats or []) if f.get("name")]
    chain_of = {n: (cn, sts) for cn, feats, sts in STYLE_CHAINS for n in feats}
    mine = [n for n in dict.fromkeys(chosen) if n in chain_of]
    if not mine:
        return []
    active = gear_stances(text, int(build.level or 36), D)
    if active is None:
        return []
    bad = {cn for cn, _f, sts in STYLE_CHAINS if not (set(sts) & active)}
    unusable = [n for n in mine if chain_of[n][0] in bad]
    if not unusable:
        return []
    # prerequisites (transitively, among the chosen feats) of chosen feats that stay usable
    keep = [n for n in dict.fromkeys(chosen) if n not in unusable]
    needed = _chosen_prerequisites(D, keep, set(chosen))
    rows = []
    for cn, feats, sts in STYLE_CHAINS:
        if cn not in bad:
            continue
        flagged = [n for n in unusable if chain_of[n][0] == cn and n not in needed]
        if flagged:
            rows.append({"chain": cn, "feats": flagged, "needs": list(sts), "active": sorted(active),
                         "hp_style_feats": min(4, len(mine))})
    return rows


#: Feats whose text limits the benefit to a class level share of the heroic levels. [E] feat descriptions of the cache
#: ("This benefit only applies if your Favored Soul level is equal to or greater than half of your total Heroic Character level"):
#: Knowledge of Battle, Grace of Battle. {feat: (class, share)}. The table is verified against the cache by tests. 2026-11-07
CLASS_THRESHOLD_FEATS = {"Knowledge of Battle": ("Favored Soul", 0.5), "Grace of Battle": ("Favored Soul", 0.5)}


def class_threshold_unmet(build) -> frozenset:
    """Names of the :data:`CLASS_THRESHOLD_FEATS` whose class-level share the build's split does not reach (held or not): a feat to keep out
    of every filler and option list of that build."""
    cl = dict(build.class_levels or {})
    total = sum(int(n) for c, n in cl.items() if c not in ("Epic", "Legendary")) or HEROIC_LEVELS
    return frozenset(f for f, (cls, share) in CLASS_THRESHOLD_FEATS.items() if int(cl.get(cls, 0)) < int(-(-share * total // 1)))


def class_threshold_issues(build) -> list:
    """Feats of :data:`CLASS_THRESHOLD_FEATS` the build holds with a class level share below the threshold: ``[{"feat", "class",
    "levels", "needed"}]`` (Knowledge of Battle with 9 Favored Soul levels of 20 does nothing)."""
    cl = dict(build.class_levels or {})
    total = sum(int(n) for c, n in cl.items() if c not in ("Epic", "Legendary")) or HEROIC_LEVELS
    out = []
    for f in dict.fromkeys(x.get("name") for x in build.feats or []):
        if f in CLASS_THRESHOLD_FEATS:
            cls, share = CLASS_THRESHOLD_FEATS[f]
            need = int(-(-share * total // 1))
            if int(cl.get(cls, 0)) < need:
                out.append({"feat": f, "class": cls, "levels": int(cl.get(cls, 0)), "needed": need})
    return out


#: Engines that cast (their damage is spell or Eldritch Blast damage, no weapon attack). [M] damage.ENGINES families, 2026-11-07
SPELL_ENGINES = frozenset({"caster", "dc-caster", "warlock-eb"})
#: Engines whose attacks are melee weapon attacks. [M] damage.ENGINES families, 2026-11-07
MELEE_ENGINES = frozenset({"melee-twf", "melee-swf", "melee-snb", "melee-thf", "handwraps", "tank"})
# Effect types that act on a weapon attack and nothing else (attack roll, weapon damage, critical, doublestrike, imbue, weapon
# alacrity, off-hand attack, melee / ranged power). A feat whose effects are all of these types does nothing for a caster.
# [E] effect types of the cache feats (``ddodata feat``), reviewed on the 2026-11-07 sample of delivered builds.
_WEAPON_ONLY_EFFECTS = frozenset({
    "MeleePower", "RangedPower", "WeaponAlacrityClass", "DamageAbilityMultiplier", "Weapon_VorpalRange", "Strikethrough", "ImbueDice",
    "FortificationBypass", "Weapon_Attack", "Weapon_Damage", "Weapon_AttackAndDamage", "WeaponAttackBonusClass", "WeaponAttackAbilityClass",
    "WeaponDamageBonusClass", "WeaponAttackBonusCriticalClass", "WeaponDamageBonusCriticalClass",
    "WeaponKeenDamageType", "Weapon_CriticalRange", "Weapon_CriticalMultiplier", "WeaponAttackBonusDamageType", "OffHandAttackBonus",
    "Doublestrike", "Doubleshot", "Weapon_AttackAbility", "Weapon_DamageAbility", "WeaponDamageBonusDamageType"})
# AddGroupWeapon (weapon proficiencies, deity feats, Zen Archery's "treat bows as centering") is NOT in the set: a proficiency feat or a deity
# feat is a prerequisite and a wear permission, not a damage feat. [E] cache effects of the "Proficiency" / "Follower of" feats, 2026-11-07
# Feats that only help a ranged missile weapon (bows, crossbows, repeaters); a melee or thrower build wastes the slot.
# [E] ddodata feat text of Zen Archery ("ranged missile weapons (but not thrown weapons)"), 2026-11-07
_MISSILE_ONLY_FEATS = frozenset({"Zen Archery"})
_DEAD_MEMO: dict = {}


# Effects the Eldritch Blast model may use: the spell model of this repo does not read them (spells.eb_shot) and the game's rules for them
# on Eldritch Blast could not be checked offline, so a warlock-eb build keeps feats made of these only. [D] 2026-11-07
_EB_UNSURE_EFFECTS = frozenset({"RangedPower", "Doubleshot", "Doublestrike"})


def _is_weapon_effect(t: str) -> bool:
    return t in _WEAPON_ONLY_EFFECTS or t.startswith(("Weapon_", "WeaponAttack", "WeaponDamage", "WeaponKeen", "WeaponAlacrity"))


def feat_is_weapon_only(D, name: str, keep: frozenset = frozenset()) -> bool:
    """True when every effect of the feat is a weapon-attack effect (see :data:`_WEAPON_ONLY_EFFECTS`; effect types beginning with
    ``Weapon_`` / ``WeaponAttack`` / ``WeaponDamage`` / ``WeaponKeen`` / ``WeaponAlacrity`` count) other than the ``keep`` types, and the
    feat has at least one. The combat-style hit-point effect (``HitpointsStyleBonus``) is ignored here: the style chains are handled by
    :func:`dead_feats`."""
    ft = D.feats.get(name) or {}
    types = {t for e in ft.get("effects") or [] for t in e.get("types") or []}
    types.discard("HitpointsStyleBonus")
    return bool(types) and all(_is_weapon_effect(t) and t not in keep for t in types)


def dead_feats(engine: str, D=None) -> frozenset:
    """Feats that cannot pay for a slot with ``engine``'s damage source. Spell engines (caster, dc-caster, warlock-eb): weapon-only feats
    (Weapon Focus, Improved Critical, Precision, Offhand Versatility, the Perfect fighting styles ...) and the four fighting-style
    chains of :data:`STYLE_CHAINS`; melee and thrower engines: ranged missile feats (:data:`_MISSILE_ONLY_FEATS`). The combat-style
    hit-point bonus (``HitpointsStyleBonus``) is real [E] but 20-30 hit points per feat for a d4-d6 class against 38 for Toughness: a
    spell engine does not keep a style chain for it (round 3 finding). [M] 2026-11-07"""
    D = D if D is not None else cache.load()
    key = (id(D), engine)
    got = _DEAD_MEMO.get(key)
    if got is None:
        if engine in SPELL_ENGINES:
            chain = {n for _cn, feats, _s in STYLE_CHAINS for n in feats}
            keep = _EB_UNSURE_EFFECTS if engine == "warlock-eb" else frozenset()
            got = frozenset(n for n in D.feats if n in chain or feat_is_weapon_only(D, n, keep))
        elif engine in MELEE_ENGINES or engine in ("thrower",):
            got = frozenset(_MISSILE_ONLY_FEATS & set(D.feats))
        else:
            got = frozenset()
        _DEAD_MEMO[key] = got
    return got


def engine_dead_feats_held(build, engine: str, D=None) -> list:
    """The feats of ``build`` that :func:`dead_feats` lists for ``engine`` (names, build order, no duplicates)."""
    dead = dead_feats(engine, D)
    return [n for n in dict.fromkeys(f.get("name") for f in build.feats or []) if n in dead]


#: Alignment stances whose effects a feat can gate; a feat with such an effect works only half for the other alignments. [E] Stances.xml
_ALIGNMENT_STANCES = frozenset({"Chaotic", "Lawful", "Good", "Evil"})


def alignment_half_feats(build, D=None) -> list:
    """Feats of ``build`` with an effect gated by an alignment stance the build's alignment does not give (Harbinger of Chaos on a
    Neutral Good character: the +2 Imbue dice need Chaotic): ``[{"feat", "needs", "alignment"}]``."""
    D = D if D is not None else cache.load()
    al = (build.alignment or "")
    have = {w for w in ("Chaotic", "Lawful", "Good", "Evil", "Neutral") if w in al}
    out = []
    for n in dict.fromkeys(f.get("name") for f in build.feats or []):
        ft = D.feats.get(n) or {}
        need = set()
        free = False
        for e in ft.get("effects") or []:
            st = {i for r in ((e.get("reqs") or {}).get("all") or []) if r.get("type") == "Stance" for i in (r.get("item") or [])}
            gate = st & _ALIGNMENT_STANCES
            if gate:
                need |= gate
            elif not e.get("reqs"):
                free = True
        if need and free and not (need & have):
            out.append({"feat": n, "needs": sorted(need), "alignment": al})
    return out
