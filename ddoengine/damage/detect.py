"""Engine detection: family scores from trees, items and text (classify_engine, detect_engine), the role arbitration rules and the
EngineUndetected error. Depends on core and engines.
"""
from __future__ import annotations

import re

from .core import _f, _g, _vals
from .engines import ENGINES


# --------------------------------------------------------------------------- detection du moteur
TREE_FAMILY = {   # famille -> arbres (reecriture de ddoeval.TREE_FAMILY, 05/11/2026)
    "caster-cold": ["Water Savant"],
    "caster": ["Air Savant", "Earth Savant", "Fire Savant", "Pale Master", "Archmage", "Dark Apostate", "Blight Caster",
               "Season's Herald", "Wild Mage", "Spellsinger", "Stormsinger", "Angel of Vengeance", "Divine Disciple",
               "Bombardier", "Arcanotechnician", "Draconic Incarnation", "Magus of the Eclipse", "Primal Avatar", "Exalted Angel"],
    "dc-caster": ["Arcane Trickster"],
    "warlock-eb": ["Tainted Scholar", "Soul Eater", "Enlightened Spirit"],
    "healer": ["Radiant Servant", "Beacon of Hope", "Apothecary"],
    "tank": ["Stalwart Defender", "Sacred Defender"],
    "bow": ["Arcane Archer", "Deepwood Stalker", "Dark Hunter", "Horizon Walker", "Falconry"],
    "repeater": ["Battle Engineer"],
    "crossbow": ["Inquisitive", "Mechanic"],
    "melee": ["Dragon Lord", "Kensei", "Ravager", "Frenzied Berserker", "Occult Slayer", "Vanguard", "Knight of the Chalice",
              "Swashbuckler", "Assassin", "Thief-Acrobat", "Nature's Warrior", "Vile Chemist", "Renegade Mastermaker",
              "War Soul", "Acolyte of the Skin", "Dragon Disciple", "Sacred Fist", "Henshin Mystic", "Shintao", "Ninja Spy",
              "Warpriest", "Fury of the Wild", "Legendary Dreadnought", "Grandmaster of Flowers", "Vistani Knife Fighter",
              "Duergar Mindcleaver", "Purple Dragon Knight", "Razorclaw Shifter", "Tabaxi Trailblazer"],
}
#: Indices du titre : mots ENTIERS seulement (\bice\b ne reconnait pas « Artificer », \bbow\b pas « Rainbow »).
NAME_HINTS = [("ki-caster", r"\b(Incinerating Wave|Orchid Blossom|Ki Bolt|ki[- ]?caster)\b"), ("tank", r"\b(tank|tanks|tanky|tanking)\b"),
              ("healer", r"\b(healer|healers|healing)\b"), ("repeater", r"\b(repeater|repeaters|repeating)\b"),
              ("crossbow", r"\b(crossbows?|inquisitives?)\b"), ("thrower", r"\b(throwers?|throwing|shuriken)\b"),
              ("bow", r"\b(bows?|archers?|archery)\b"), ("caster-cold", r"\b(cold|ice|polar)\b"), ("melee", r"\bmelee\b")]
#: Poids maximal d'un indice du titre (simple departage) ; il ne depasse jamais le meilleur score d'arbres ou d'arme.
TITLE_HINT_WEIGHT = 5.0

#: Engine-detection heuristics added in round 8 (audit EG-3 / EG-5 / IMP-3 / RK-1 / F5 / LV-04): name -> (value, evidence letter, source).
#: They are classification rules, not game rules, so every letter is D (no measurement exists); none was fitted to a single build, and the
#: audit builds that motivated them are listed only as the case each rule must keep right (tests/engine/test_damage.py TestEngineStructure).
DETECT_PARAMS: dict[str, tuple] = {
    "ki_struct_sf_levels": (10, "D", "Sacred Fist levels from which the class line is a ki-caster line (the 3 KB ki casters carry 11-12; the 5 Sacred Fist melee builds carry 14-18 with <= 2 caster levels)"),
    "ki_struct_caster_levels": (4, "D", "levels in full-casting classes (_CASTING_CLASSES) that, with >= ki_struct_sf_levels Sacred Fist levels, make the build a ki-caster: the Sacred Fist melee builds of the KB carry <= 2, the ki casters >= 5"),
    "ki_struct_split_classes": (("Arcane Trickster", "Dragon Disciple"), "D", "prestige lines that count as caster levels for the ki-caster structure: a Sacred Fist 14 / Dragon Disciple 3 / Arcane Trickster 3 split "
                                "is the ki-caster line of the KB authors (5dea768e, 949970b2: 'Healer/Blaster cuz Ki Spells do too much damage'), but both prestige classes carry the casting of the class "
                                "they were taken from and are in no _CASTING_CLASSES entry, so the structure read 0 caster levels and the title ('healer', weight 5) plus the Radiant Servant points typed "
                                "the build healer (finding ki-build-typed-healer, 2026-12-06). No Sacred Fist melee build of the KB (5 of them, 4-18 levels) carries either class"),
    "ki_struct_weight": (60.0, "D", "score added to ki-caster by that structure (the weight ddoeval.guess_engine gave a 'ki caster' title, now carried by the structure instead of the name), and at least enough to lead every other family: the same Sacred Fist + caster split reads 'caster' (caster trees 58-70) or 'ki-caster' (ki text, 43-45) by a few tree points otherwise"),
    "melee_declared_chain": (2, "D", "weapon-style feats (Two Weapon / Two Handed / Single Weapon Fighting, Improved, Greater, Perfect) a build must own, with 'melee' in its name, for the name to be believed over its class trees: "
                                      "20-level Wizard / Bard / Cleric builds of the KB carry the whole chain without playing melee (the Builder grants it), so the chain alone proves nothing"),
    "melee_declared_weight": (40.0, "D", "score added to melee when the name says 'melee' and the style chain is there, and at least enough to lead every caster family (a Warlock 'Melee Lock' with Single Weapon Fighting: tree evidence 56-64 for warlock-eb against 26-45 for melee)"),
    "kit_weight": (40.0, "D", "score added to tank (tank name or tank tree) or melee for a large / tower shield + heavy armor + a melee weapon in hand, unless the sheet is caster-dominant (CASTER_SP_RATIO): beats 20 Bard tree points on a 'Tanky' bard"),
    "kit_shields": (("large", "tower"), "D", "shield types counted by the kit rule (a buckler or an orb is a caster's or a rogue's off hand)"),
    "kit_healer_cap": (30.0, "D", "healer tree score from which the kit rule stays silent: a cleric or Favored Soul who invested in the healing trees wears the shield and the heavy armor of a healer (the tank threshold of the tank filter, 30)"),
    "sheet_melee_floor": (200.0, "D", "Melee / Ranged Power below which the sheet fallback of a build with no tree, weapon, feat or name evidence is not believed (an empty sheet reads about 96): half the Melee Power of a geared 36 melee build"),
    "prior_share": (0.5, "D", "share of the levels in Rogue / Ranger classes from which a build with no other evidence is melee (no casting tree, no casting class majority)"),
}
#: Classes whose levels count as caster levels for the ki-caster structure and the class prior (class names as the Build carries them, archetypes included).
_CASTING_CLASSES = frozenset({"Wizard", "Sorcerer", "Wild Mage", "Favored Soul", "Cleric", "Dark Apostate", "Druid", "Blight Caster", "Artificer",
                              "Warlock", "Bard", "Stormsinger", "Alchemist"})
#: Rogue and Ranger lines (archetypes included): a majority of them with no other evidence is a melee build.
_SKIRMISH_CLASSES = frozenset({"Rogue", "Ranger", "Dark Hunter"})
_STYLE_CHAIN = re.compile(r"^(?:Improved |Greater |Perfect )?(?:Two Weapon|Two Handed|Single Weapon) Fighting$")
MELEE_STYLE = [("melee-snb", r"Shield Mastery|Improved Shield Bash|Shield Bash"), ("melee-thf", r"Two Handed Fighting"),
               ("melee-swf", r"Single Weapon Fighting"), ("melee-twf", r"Two Weapon Fighting")]
_WEAPON_FAMILY = [("repeater", r"repeat"), ("crossbow", r"crossbow"), ("bow", r"\bbow\b|longbow|shortbow|bows"),
                  ("thrower", r"throw|shuriken|dart|javelin|throwing"), ("handwraps", r"hand ?wrap|unarmed|fist|wraps")]
_STYLE_WORDS = [("handwraps", r"handwrap|unarmed|wraps"), ("melee-twf", r"two.?weapon|twf|dual"), ("melee-thf", r"two.?hand|thf|hand.and.a.half"),
                ("melee-swf", r"single.?weapon|swf"), ("melee-snb", r"sword and board|snb|shield")]


def _weapon_family(w: dict | None) -> str | None:
    """Famille de moteur d'une arme de feuille (nom, groupe, style) : bow, crossbow, repeater, thrower, handwraps, ou None."""
    if not w:
        return None
    text = " ".join(str(w.get(k) or "") for k in ("name", "group", "style")).lower()
    # handwraps match on the group / style; the name only decides when the group is empty (a "Giant's Fist" maul is not a handwrap)
    typed = " ".join(str(w.get(k) or "") for k in ("group", "style")).lower()
    named = text if not str(w.get("group") or "").strip() else typed
    for fam, pat in _WEAPON_FAMILY:
        if re.search(pat, named if fam == "handwraps" else text):
            return fam
    return None


def _melee_style(w: dict | None, vals: dict, build, feats_text: str) -> str | None:
    """Style de melee : style de l'arme de la feuille, bouclier, sinon don de style du build."""
    text = " ".join(str((w or {}).get(k) or "") for k in ("style", "group")).lower()
    for eng, pat in _STYLE_WORDS:
        if text and re.search(pat, text):
            return eng
    if vals.get("shield_type") and not vals.get("weapon_off"):
        return "melee-snb"
    return next((e for e, pat in MELEE_STYLE if re.search(pat, feats_text, re.I)), None)


def _item_ap(it: dict, trees: dict | None) -> float:
    """PA depenses dans un element : champ ``ap`` de buildmodel, sinon couts du cache, sinon 2 PA par rang [D].

    Le cout du rang i est ``costs[min(i, len-1)]`` (une seule valeur = cout par rang), comme ``buildmodel._ap``.
    """
    if it.get("ap") is not None:
        return float(it["ap"])
    ranks = int(_f(it.get("ranks"), 1.0) or 1)
    try:
        for el in trees[it["tree"]]["items"]:
            if el["name"] == it.get("item") and el.get("costs"):
                from ..buildmodel import _ap
                return float(_ap(el["costs"], ranks))
    except (KeyError, TypeError):
        pass
    return 2.0 * ranks


def _add_title_hints(score: dict, title: str) -> None:
    """Departage par le titre : mots entiers, poids <= ``TITLE_HINT_WEIGHT`` et jamais au-dessus du meilleur score
    d'arbres / d'arme deja acquis (seul, le titre peut decider)."""
    best = max(score.values(), default=None)
    for fam, pat in NAME_HINTS:
        if re.search(pat, title, re.I):
            w = TITLE_HINT_WEIGHT if best is None else min(TITLE_HINT_WEIGHT, best)
            score[fam] = score.get(fam, 0.0) + w


#: Families whose damage comes from spells (a weapon override must not hide them).
CASTER_FAMILIES = ("caster", "caster-cold", "dc-caster", "warlock-eb", "ki-caster")
#: Spell-power elements that only heal or repair: left out of the caster-dominance test.
_NON_DAMAGE_SP = ("Positive", "Repair")
#: Role arbitration thresholds, level D (classification heuristics, not game rules; revision 06/11/2026, src#maint-dps-gap section 5).
CASTER_SP_RATIO = 3.0       # best damage Spell Power >= 3 x max(Melee Power, Ranged Power)
CASTER_SP_FLOOR = 400.0     # ... and at least this Spell Power (the KB's melee builds stay at or below ~330 once Positive is left out)
CASTER_SCORE_SHARE = 0.3    # ... and the best caster family holds >= 30 % of the winner's score, or the winner is weak (<= 30)
TANK_SENTINEL_AP = 35.0     # Unyielding Sentinel (the defender destiny) points ...
TANK_SHIELD = "tower"       # ... together with a tower shield


def _destiny_ap(build, tree: str) -> float:
    """Action points spent in one destiny tree of a build (0 when absent)."""
    return sum(_item_ap(d, None) for d in (_g(build, "destinies", []) or []) if (d.get("tree") or "") == tree)


def _damage_spell_power(vals: dict) -> float:
    """Highest Spell Power of the sheet over damaging elements (Positive and Repair only heal)."""
    sp = vals.get("spell_power")
    if isinstance(sp, dict):
        return max((_f(v) for k, v in sp.items() if k not in _NON_DAMAGE_SP), default=0.0)
    return _f(sp)


def _arbitrate_role(fam: str, score: dict, vals: dict, build, feats_text: str, enh_text: str) -> str:
    """Role arbitration after the tree/weapon scoring: a caster and a tank leave the weapon engines (level D).

    Tank: a melee winner carrying a tower shield AND >= 35 points in Unyielding Sentinel is a defender build (the shield and the
    defender destiny are what the build is built around; its Melee Power is low). Caster: when the best damaging Spell Power is
    >= 3 x the weapon Power and >= 400, and a caster family holds a real share of the evidence, the weapon override (a crossbow in
    the hand of an Arcane Trickster, a club in the hand of a caster paladin) must not decide: ki-caster if the build owns ki spells
    on a monk line, else the best caster family, else generic 'caster'.
    """
    if fam in CASTER_FAMILIES or fam in ("tank", "healer"):
        return fam
    if fam == "melee" and str(vals.get("shield_type") or "").lower() == TANK_SHIELD and _destiny_ap(build, "Unyielding Sentinel") >= TANK_SENTINEL_AP:
        return "tank"
    sp, power = _damage_spell_power(vals), max(_f(vals.get("melee_power")), _f(vals.get("ranged_power")))
    if sp >= CASTER_SP_FLOOR and sp >= CASTER_SP_RATIO * max(power, 1.0):
        best = max((score.get(c, 0.0), c) for c in CASTER_FAMILIES if c != "ki-caster")
        win = score.get(fam, 0.0)
        classes = _g(build, "class_levels", {}) or {}
        monk = sum(v for k, v in classes.items() if re.search(r"monk|sacred fist", k, re.I))
        ki_content = bool(re.search(NAME_HINTS[0][1], feats_text + " " + enh_text, re.I))
        if ki_content and monk >= 8:      # detect_engine already added the +20 ki-caster points for the same text
            return "ki-caster"
        if best[0] >= CASTER_SCORE_SHARE * win or win <= 30:
            return best[1] if best[0] > 0 else "caster"
    return fam


class EngineUndetected(ValueError):
    """The build carries no evidence of an engine (no tree, weapon, feat structure, name hint or class prior): a caller must refuse, not guess."""


def undetected_message(what: str = "engine") -> str:
    return (f"{what} undetected: the build has no tree, destiny, weapon, feat or name evidence and its sheet Power is the empty-sheet value. "
            "Fix: give the build its enhancements or its gear, or name the engine explicitly (profile 'Engine:', scenario or --engine).")


def _caster_dominant(vals: dict) -> bool:
    """True when the best damaging Spell Power is >= CASTER_SP_RATIO x the weapon Power and >= CASTER_SP_FLOOR (the test of ``_arbitrate_role``)."""
    sp, power = _damage_spell_power(vals), max(_f(vals.get("melee_power")), _f(vals.get("ranged_power")))
    return sp >= CASTER_SP_FLOOR and sp >= CASTER_SP_RATIO * max(power, 1.0)


def _style_chain_depth(feats_text: str) -> int:
    """Number of weapon-style feats (Two Weapon / Two Handed / Single Weapon Fighting, Improved, Greater, Perfect) in a feat text or name list."""
    return len(re.findall(r"(?:Improved |Greater |Perfect )?(?:Two Weapon|Two Handed|Single Weapon) Fighting", feats_text or ""))


def _lift(score: dict, fam: str, over, weight: float) -> None:
    """Structural evidence for ``fam``: add ``weight``, and at least enough to lead every family of ``over`` by one point (a structure rule is decisive over the
    families it names, not one more vote among them) [D]."""
    rival = max((score.get(f, 0.0) for f in over if f != fam), default=0.0)
    score[fam] = max(score.get(fam, 0.0) + weight, rival + 1.0)


def _class_prior(vals: dict, classes: dict) -> str | None:
    """Last-resort family of a build with no tree, weapon, feat or name evidence: the sheet's own Power when it is real (a geared sheet), else the class mix.

    Spell Power >= CASTER_SP_FLOOR and above the weapon Powers -> caster; Melee / Ranged Power >= ``sheet_melee_floor`` -> melee; a Rogue / Ranger majority
    (``prior_share``) -> melee; anything else -> None (the caller refuses: an empty sheet reads about 96 Power and says nothing) [D]."""
    spv = vals.get("spell_power")
    sp = max((_f(x) for x in spv.values()), default=0.0) if isinstance(spv, dict) else _f(spv)
    mp, rp = _f(vals.get("melee_power")), _f(vals.get("ranged_power"))
    if sp >= CASTER_SP_FLOOR and sp > mp and sp > rp:
        return "caster"
    if max(mp, rp) >= DETECT_PARAMS["sheet_melee_floor"][0]:
        return "melee"
    total = sum(classes.values()) or 0
    if total and sum(v for k, v in classes.items() if k in _SKIRMISH_CLASSES) >= DETECT_PARAMS["prior_share"][0] * total:
        return "melee"
    return None


def _add_score(score: dict, fam, w) -> None:
    """Adds ``w`` to the score of family ``fam``."""
    score[fam] = score.get(fam, 0.0) + w


def _score_trees(score: dict, build, trees: dict | None, kinds: dict | None) -> None:
    """Family scores from the AP spent in enhancement and destiny trees (universal / racial trees weigh half)."""
    if kinds is None:
        kinds = {n: t.get("kind", "class") for n, t in (trees or {}).items()}
    fams = [(fam, tuple(n.lower() for n in names)) for fam, names in TREE_FAMILY.items()]      # lowered once per call, not once per item and name (engine loop 31)
    for key, base_w in (("enhancements", 1.0), ("destinies", 0.33)):
        for it in _g(build, key, []) or []:
            name, kind = it.get("tree") or "", kinds.get(it.get("tree"), "class")
            w = _item_ap(it, trees) * base_w * (0.5 if kind in ("universal", "racial") else 1.0)
            low = name.lower()
            for fam, lowered in fams:
                if low.startswith(lowered):                         # same test as any(low.startswith(n) for n in lowered), in the same family order
                    _add_score(score, fam, w)


def _ki_structure(classes: dict, wfam, P: dict) -> bool:
    """Structural ki-caster rule: Sacred Fist levels plus caster levels, and no real ranged weapon in hand."""
    sf = sum(v for k, v in classes.items() if k == "Sacred Fist")
    split = P.get("ki_struct_split_classes", ())
    return sf >= P["ki_struct_sf_levels"] and sum(v for k, v in classes.items() if k in _CASTING_CLASSES or k in split) >= P["ki_struct_caster_levels"] \
        and wfam not in ("bow", "crossbow", "repeater", "thrower")      # a real ranged weapon in hand is not a ki caster


def _score_weapon(score: dict, wm, wfam) -> None:
    """The weapon in hand votes: a real ranged weapon beats the trees, handwraps and any other weapon vote melee."""
    if wfam in ("bow", "crossbow", "repeater", "thrower"):
        _add_score(score, wfam, 80)                                  # arme reelle : prime sur les arbres
    elif wfam == "handwraps":
        _add_score(score, "melee", 40)
    elif wm:
        _add_score(score, "melee", 15)


def _score_kit(score: dict, vals: dict, P: dict, wm, wfam) -> None:
    """Shield, heavy armor and a melee weapon: a tank (tank name or tree) or a melee build, unless the sheet is caster-dominant."""
    shield, armor = str(vals.get("shield_type") or "").lower(), str(vals.get("armor_type") or "").lower()
    if shield in P["kit_shields"] and armor == "heavy" and wm and wfam is None and not _caster_dominant(vals) and score.get("healer", 0) < P["kit_healer_cap"]:
        _add_score(score, "tank" if score.get("tank", 0) > 0 else "melee", P["kit_weight"])    # a tank name or a tank tree makes it a tank (still dropped below 30)


def _melee_family(vals: dict, build, classes: dict, title: str, feats_text: str, enh_text: str, wm, wfam) -> str:
    """Melee style family (``melee-twf`` ...) of a build whose role was decided as melee."""
    style = "handwraps" if wfam == "handwraps" else _melee_style(wm, vals, build, feats_text)
    monk = sum(v for k, v in classes.items() if "monk" in k.lower())
    text = " ".join([title, feats_text, enh_text])
    # l'arme reelle de la feuille prime : un moine aux kamas garde le style de son arme
    if not wm and style in (None, "melee-twf") and monk >= 12 and not re.search(r"quarterstaff|Henshin", text, re.I):
        style = "handwraps"
    return style or "melee-twf"


def classify_engine(build, vals: dict, trees: dict | None = None, *, kinds: dict | None = None, feats_text: str | None = None,
                    enh_text: str | None = None) -> tuple:
    """The ONE engine classifier: family scores from trees, destinies, structure, equipment and name, then role arbitration (round 8).

    ``build`` is a Build, or any dict with ``name``, ``enhancements`` / ``destinies`` (``tree`` + ``ap``, or ``item`` + ``ranks``), ``feats`` and ``class_levels``
    (``ddoeval.guess_engine`` builds one from its text parse, so it cannot disagree with ``detect_engine`` on what the same build is); ``vals`` are the sheet values
    (empty when there is no sheet: only the structural rules then speak); ``trees`` is the cache's tree table (AP costs and kinds), ``kinds`` a tree -> kind map
    used instead when there is no cache (universal / racial trees weigh half). Returns (family, scores), or (None, {}) when nothing is evidenced.

    Structural rules, all D (``DETECT_PARAMS``): Sacred Fist >= 10 levels with >= 4 caster levels is a ki-caster (EG-5 / F5 / RK-6); a name saying 'melee' over
    a weapon-style feat chain beats a caster tree guess and is not flipped back by the caster arbitration (EG-5); a large / tower shield with heavy armor and a
    melee weapon is a tank (tank name or tank tree) or a melee build unless the sheet is caster-dominant (IMP-3); with no evidence at all the sheet's Power, then a
    Rogue / Ranger class majority, decide, else None (RK-1)."""
    score: dict = {}
    P = {k: v[0] for k, v in DETECT_PARAMS.items()}
    _score_trees(score, build, trees, kinds)
    if feats_text is None:
        feats_text = " ".join(f.get("name", "") for f in (_g(build, "feats", []) or []))
    if enh_text is None:
        enh_text = " ".join(str(it.get("item") or "") for it in (_g(build, "enhancements", []) or []))
    title = _g(build, "name", "") or ""
    classes = _g(build, "class_levels", {}) or {}
    if re.search(NAME_HINTS[0][1], feats_text + " " + enh_text, re.I):
        _add_score(score, "ki-caster", 20)
    wm = vals.get("weapon_main")
    wfam = _weapon_family(wm)
    ki_struct = _ki_structure(classes, wfam, P)
    _score_weapon(score, wm, wfam)
    melee_declared = bool(re.search(dict(NAME_HINTS)["melee"], title, re.I)) and _style_chain_depth(feats_text) >= P["melee_declared_chain"]
    _add_title_hints(score, title)
    _score_kit(score, vals, P, wm, wfam)
    if ki_struct:                  # the structure rules come last: decisive over the families they name, not one more vote
        _lift(score, "ki-caster", tuple(score), P["ki_struct_weight"])
    if melee_declared:
        _lift(score, "melee", CASTER_FAMILIES, P["melee_declared_weight"])
    if score.get("tank", 0) < 30:
        score.pop("tank", None)
    if not score:
        fam0 = _class_prior(vals, classes)
        if fam0 is None:
            return None, {}
        score[fam0] = 1.0
    fam = max(score, key=score.get)
    if not melee_declared:
        fam = _arbitrate_role(fam, score, vals, build, feats_text, enh_text)
    if fam == "melee":
        fam = _melee_family(vals, build, classes, title, feats_text, enh_text, wm, wfam)
    return fam, {k: round(v) for k, v in sorted(score.items(), key=lambda kv: -kv[1])}


def detect_engine(build, sheet: dict, data=None) -> tuple:
    """Moteur d'un build et scores par famille (``classify_engine``) : arbres d'ameliorations et destinees, structure, arme et equipement reels, titre.

    `build` = Build (contrat §3) ou dict ; `sheet` fournit weapon_main/weapon_off/shield_type/armor_type et les puissances. `data` : cache.load() pour les couts
    de PA et le genre d'arbre ; None = tentative de chargement ; False = ne pas charger (tests). Renvoie (None, {}) quand rien n'est evident (feuille vide) :
    l'appelant refuse (``EngineUndetected`` par ``damage.evaluate`` / ``relative``) au lieu de deviner. Une feuille chiffree avec un kit de reference
    (``coverage.gear.reference_kit``) garde le moteur pour lequel le kit a ete resolu."""
    trees = None
    if data is None:
        try:
            from .. import cache  # type: ignore
            trees = cache.load().trees
        except Exception:  # noqa: BLE001 - best-effort cache read: any failure (missing file, bad XML cache) means no tree table, the classifier then runs without it
            trees = None
    elif data is not False:
        trees = getattr(data, "trees", None)
    fam, scores = classify_engine(build, _vals(sheet or {}), trees)
    kit = (((sheet or {}).get("coverage") or {}).get("gear") or {}).get("reference_kit") if isinstance(sheet, dict) else None
    if isinstance(kit, dict) and kit.get("hypothetical") and kit.get("engine") in ENGINES:
        return kit["engine"], scores        # a sheet priced with a reference kit keeps the engine the kit was resolved for: the kit's own weapon and shield must not re-classify the build (EG-3)
    return fam, scores
