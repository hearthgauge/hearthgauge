"""Cache JSON des données DDO Builder (contrat §1).

Lit les XML de ``data/ddobuilder/Output/DataFiles`` (réécriture : on parse les
fichiers de données, aucun code de DDO Builder n'est repris) et écrit un fichier
JSON par attribut de :class:`Data` dans ``data/cache/``, plus ``meta.json``
(empreinte des sources : nombre de fichiers + mtime max par dossier).

    from ddoengine import cache
    data = cache.load()          # relit le cache (< 5 s), le reconstruit si besoin
    data.feats["Power Attack"]

CLI : ``python -m ddoengine.cache [--force] [--verbose]``.

Conventions de normalisation (voir aussi ``src#maint-notes-cache``) :

* les clés des dict sont les balises ``<Name>`` (``<Type>`` pour ``itembuffs``)
  *strippées* ; seul ``bonustypes`` garde les noms exacts (``"Competence "``
  avec espace final reste une entrée distincte, comme dans le XML : 74 types) ;
* un champ absent du XML est absent du dict (sauf le format ``Effect`` du
  contrat, qui a toujours toutes ses clés) ;
* tout ce qui n'a pas de champ normalisé va dans ``raw``.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "ddobuilder" / "Output" / "DataFiles"
CACHE_DIR = ROOT / "data" / "cache"
CACHE_VERSION = 3            # à incrémenter quand le format du cache change
READ_THREADS = 32            # lecture des .item : I/O disque réseau ou synchronisé, les threads divisent le temps par ~10

# Attributs de Data qui sont un fichier JSON chacun (raw compris).
ATTRIBUTES = ("bonustypes", "feats", "trees", "classes", "races", "items", "itembuffs", "augments",
              "sets", "filigrees", "spells", "stances", "self_party_buffs", "guild_buffs",
              "attackrates", "weapon_groups", "raw")

# Sources attendues sous DataFiles/ ; celles qui manquent sont listées dans raw["missing_sources"].
EXPECTED_SOURCES = ("BonusTypes.xml", "AttackRates.xml", "WeaponGroupings.xml", "Feats.xml", "ItemBuffs.xml",
                    "Spells.xml", "Stances.xml", "SelfAndPartyBuffs.xml", "GuildBuffs.xml", "SetBonuses.xml",
                    "Items", "Classes", "Races", "EnhancementTrees", "Augments", "FiligreeSets")

ABILITY_KEYS = {"Strength": "str", "Dexterity": "dex", "Constitution": "con",
                "Intelligence": "int", "Wisdom": "wis", "Charisma": "cha"}
METAMAGICS = ("Embolden", "Empower", "EmpowerHealing", "Enlarge", "Extend", "Heighten",
              "Intensify", "Maximize", "Quicken", "Accelerate")


# --------------------------------------------------------------------------- Utilitaires XML

def _text(el, tag: str, default=None):
    """Texte strippé du premier enfant ``tag`` (``default`` si absent ou vide)."""
    if el is None:
        return default
    child = el.find(tag)
    if child is None or child.text is None or not child.text.strip():
        return default
    return child.text.strip()


def _num(text):
    """Convertit un texte en int (si entier) ou float ; ``None`` si illisible."""
    token = str(text).strip()
    if "_" in token:                       # float() accepts "1_0" as 10: not a DDO Builder number
        return None
    try:
        value = float(token)
        if value != value or value in (float("inf"), float("-inf")):
            return None                    # nan / inf / 1e999 are not usable amounts
        return int(value) if value == int(value) else value
    except (TypeError, ValueError, OverflowError):
        return None


def _nums(text) -> list:
    """Liste de nombres séparés par des espaces (« 0 1.5 2 ») ; les jetons illisibles sont ignorés."""
    out = []
    for token in (text or "").split():
        value = _num(token)
        if value is not None:
            out.append(value)
    return out


def _floats(text) -> list:
    """Comme :func:`_nums` mais toujours en float (format de ``Effect.amount``)."""
    return [float(v) for v in _nums(text)]


def _int(el, tag: str, default=None):
    """Entier d'un enfant, ``default`` si absent ou illisible."""
    value = _num(_text(el, tag))
    return int(value) if value is not None else default


def _flag(el, tag: str) -> bool:
    """Vrai si la balise vide ``<tag/>`` est présente."""
    return el is not None and el.find(tag) is not None


def _texts(el, tag: str) -> list:
    """Textes strippés de tous les enfants ``tag`` (vides ignorés)."""
    return [c.text.strip() for c in el.findall(tag) if c.text and c.text.strip()] if el is not None else []


def plain(el):
    """Conversion générique d'un sous-arbre XML en dict/liste/valeur (pour les champs ``raw``).

    Feuille vide -> ``True`` ; feuille avec ``size`` -> liste de nombres ; balises répétées -> liste.
    """
    kids = list(el)
    if not kids:
        text = (el.text or "").strip()
        if "size" in el.attrib:
            return _nums(text)
        return text if text else True
    out: dict = {}
    multi: set = set()
    for kid in kids:
        value = plain(kid)
        if kid.tag in out:
            if kid.tag not in multi:
                out[kid.tag] = [out[kid.tag]]
                multi.add(kid.tag)
            out[kid.tag].append(value)
        else:
            out[kid.tag] = value
    return out


def parse_xml_bytes(raw: bytes):
    """Parse un fichier XML (BOM UTF-8 toléré) et renvoie la racine."""
    return ET.fromstring(raw)


def read_xml(path: Path):
    """Lit et parse un fichier XML du disque."""
    return parse_xml_bytes(path.read_bytes())


# --------------------------------------------------------------------------- Requirements

def parse_requirement(el) -> dict:
    """``<Requirement>`` -> ``{"type", "item": [..], "value": float|None}``."""
    value = _text(el, "Value")
    number = _num(value) if value is not None else None
    return {"type": _text(el, "Type", ""), "item": _texts(el, "Item"),
            "value": float(number) if number is not None else None}


def parse_reqs(el) -> dict | None:
    """``<Requirements>`` -> ``{"all", "one_of", "none_of"}`` ; ``None`` si l'élément manque ou est vide."""
    if el is None:
        return None
    req = {"all": [], "one_of": [], "none_of": []}
    for child in el:
        if child.tag == "Requirement":
            req["all"].append(parse_requirement(child))
        elif child.tag == "RequiresOneOf":
            req["one_of"].append([parse_requirement(r) for r in child.findall("Requirement")])
        elif child.tag == "RequiresNoneOf":
            req["none_of"].append([parse_requirement(r) for r in child.findall("Requirement")])
    return req if (req["all"] or req["one_of"] or req["none_of"]) else None


def _effect_reqs(el) -> dict | None:
    """Requirements of an ``<Effect>``. A ``<RequiresOneOf>`` or ``<RequiresNoneOf>`` written straight under the effect, without its ``<Requirements>``
    wrapper, counts too (Bone Paws, ItemBuffs.xml of Builder 2.0.0.88): dropping it would make the effect unconditional."""
    reqs = parse_reqs(el.find("Requirements"))
    bare = [c for c in el if c.tag in ("RequiresOneOf", "RequiresNoneOf")]
    if not bare:
        return reqs
    loose = parse_reqs(bare)
    if reqs and loose:
        return {k: reqs[k] + loose[k] for k in reqs}
    return reqs or loose


def reqs_or_empty(el) -> dict:
    """Comme :func:`parse_reqs` mais renvoie un Req vide plutôt que ``None``."""
    return parse_reqs(el) or {"all": [], "one_of": [], "none_of": []}


def iter_requirements(req):
    """Parcourt tous les Requirement d'un Req (``all``, ``one_of``, ``none_of``)."""
    if not req:
        return
    yield from req["all"]
    for group in req["one_of"] + req["none_of"]:
        yield from group


# --------------------------------------------------------------------------- Effect

EFFECT_KNOWN = {"Type", "Bonus", "AType", "Amount", "Item", "Value", "StackSource", "Percent",
                "ApplyAsItemEffect", "Rank", "DisplayName", "Weapon1", "Weapon2", "IsItemSpecific",
                "Rare", "Cap", "Dice", "Requirements", "RequiresOneOf", "RequiresNoneOf"}


def parse_dice(el) -> dict:
    """``<Dice>`` -> ``{"n","s","bonus","type", ...}`` ; n/s/bonus valent 0 si absents, liste si ``size`` > 1."""
    def sized(tag):
        child = el.find(tag)
        values = _nums(child.text) if child is not None else []
        if not values:
            return 0
        return values[0] if len(values) == 1 else values
    dice = {"n": sized("Number"), "s": sized("Sides"), "bonus": sized("Bonus"), "type": _text(el, "Damage")}
    for tag, key in (("ScalesWithMeleePower", "scales_melee"), ("ScalesWithRangedPower", "scales_ranged")):
        if _flag(el, tag):
            dice[key] = True
    return dice


def parse_effect(el) -> dict:
    """``<Effect>`` -> dict normalisé du contrat (toutes les clés présentes, ``Type`` répétés conservés)."""
    amount_el = el.find("Amount")
    cap = _num(_text(el, "Cap"))
    rank = _num(_text(el, "Rank"))
    dice_el = el.find("Dice")
    weapon = 1 if _flag(el, "Weapon1") else (2 if _flag(el, "Weapon2") else None)
    effect = {
        "types": _texts(el, "Type"),
        "bonus": _text(el, "Bonus", ""),
        "atype": _text(el, "AType", ""),
        "amount": _floats(amount_el.text) if amount_el is not None else [],
        "items": [(i.text or "").strip() for i in el.findall("Item")],
        "value": _text(el, "Value"),
        "stack_source": _text(el, "StackSource"),
        "percent": _flag(el, "Percent"),
        "as_item": _flag(el, "ApplyAsItemEffect"),
        "rank": int(rank) if rank is not None else None,
        "display": _text(el, "DisplayName"),
        "weapon": weapon,
        "item_specific": _flag(el, "IsItemSpecific"),
        "rare": _flag(el, "Rare"),
        "cap": float(cap) if cap is not None else None,
        "dice": parse_dice(dice_el) if dice_el is not None else None,
        "reqs": _effect_reqs(el),
    }
    raw = {c.tag: plain(c) for c in el if c.tag not in EFFECT_KNOWN}
    effect["raw"] = raw
    return effect


def parse_effects(el) -> list:
    """Tous les ``<Effect>`` enfants directs de ``el``."""
    return [parse_effect(e) for e in el.findall("Effect")] if el is not None else []


# --------------------------------------------------------------------------- Stances

def parse_stance(el, log: list | None = None, source: str = "") -> dict:
    """``<Stance>`` -> ``{"name","auto","incompatible",...}`` ; consigne la stance dans ``log`` si fourni."""
    group = _text(el, "Group")
    stance = {"name": _text(el, "Name", ""), "auto": group == "Auto" or _flag(el, "AutoControlled"),
              "incompatible": _texts(el, "IncompatibleStance")}
    if group:
        stance["group"] = group
    auto_reqs = parse_reqs(el.find("Requirements"))
    if auto_reqs:
        stance["auto_reqs"] = auto_reqs
    description = _text(el, "Description")
    if description:
        stance["description"] = description
    if log is not None:
        log.append((source, stance))
    return stance


def merge_stances(log: list) -> dict:
    """Fusionne les stances rencontrées (même nom à plusieurs endroits) : 1re définition + incompatibilités réunies."""
    out: dict = {}
    for source, stance in log:
        name = stance["name"]
        if not name:
            continue
        cur = out.get(name)
        if cur is None:
            cur = out[name] = {**stance, "incompatible": [], "sources": []}
        for inc in stance["incompatible"]:
            if inc not in cur["incompatible"]:
                cur["incompatible"].append(inc)
        if source and source not in cur["sources"]:
            cur["sources"].append(source)
        for key in ("group", "auto_reqs", "description"):
            if key not in cur and key in stance:
                cur[key] = stance[key]
        cur["auto"] = cur["auto"] or stance["auto"]
    return out


# --------------------------------------------------------------------------- Dons (Feats)

def parse_feat(el, source: str, log: list, owner: dict | None = None) -> dict:
    """``<Feat>`` (Feats.xml ou imbriqué dans une classe/race) -> dict de feat."""
    name = _text(el, "Name", "")
    feat = {
        "name": name, "source": source,
        "groups": _texts(el, "Group"),
        "acquire": _text(el, "Acquire", ""),
        "max_times": _int(el, "MaxTimesAcquire", 1),
        "stances": [parse_stance(s, log, f"Feat: {name}") for s in el.findall("Stance")],
        "effects": parse_effects(el),
        "requirements": reqs_or_empty(el.find("Requirements")),
        "description": _text(el, "Description", ""),
    }
    if owner:
        feat["owner"] = owner
    auto = el.find("AutomaticAcquisition")
    if auto is not None:
        feat["auto_acquire"] = reqs_or_empty(auto)
    spheres = _texts(el, "Sphere")
    if spheres:
        feat["sphere"] = spheres
    attacks = [plain(a) for a in el.findall("Attack")]
    if attacks:
        feat["attacks"] = attacks
    dcs = [plain(d) for d in el.findall("DC")]
    if dcs:
        feat["dc"] = dcs
    subs = [plain(s) for s in el.findall("SubItem")]
    if subs:
        feat["sub_items"] = subs
    cond = [{"groups": _texts(c, "Group"), "requirements": reqs_or_empty(c.find("Requirements"))}
            for c in el.findall("ConditionalGroup")]
    if cond:
        feat["conditional_groups"] = cond
    return feat


def parse_feats_xml(root, source: str, log: list) -> dict:
    """Tous les dons de Feats.xml, par nom strippé."""
    out: dict = {}
    for el in root.findall("Feat"):
        feat = parse_feat(el, source, log)
        if feat["name"] and feat["name"] not in out:
            out[feat["name"]] = feat
    return out


# --------------------------------------------------------------------------- Classes et races

def _feat_slots(el) -> list:
    """``<FeatSlot>`` -> ``[{"level","type","choices", ...}]``."""
    slots = []
    for s in el.findall("FeatSlot"):
        slot = {"level": _int(s, "Level", 0), "type": _text(s, "FeatType", ""),
                "choices": _texts(s, "FeatUpdateList")}
        if _flag(s, "AutoPopulate"):
            slot["auto_populate"] = True
        if _flag(s, "Singular"):
            slot["singular"] = True
        slots.append(slot)
    return slots


def parse_class(el, source: str, log: list) -> tuple[dict, list]:
    """``<Class>`` -> (dict de classe, dons imbriqués)."""
    name = _text(el, "Name", "")
    saves = {}
    for tag, key in (("Fortitude", "fort"), ("Reflex", "ref"), ("Will", "will")):
        saves[key] = (_text(el, tag, "None")).lower()
    slots = {}
    for child in el:
        m = re.fullmatch(r"Level(\d+)", child.tag)
        if m:
            slots[m.group(1)] = [int(v) for v in _nums(child.text)]
    cls = {
        "name": name, "file": source,
        "hit_die": _int(el, "HitPoints", 0),
        "bab": [float(v) for v in _nums(_text(el, "BAB", ""))],
        "saves": saves,
        "skill_points": _int(el, "SkillPoints", 0),
        "auto_feats": [{"level": _int(a, "Level", 0), "feat": f.text.strip()}
                       for a in el.findall("AutomaticFeats") for f in a.findall("Feats") if f.text and f.text.strip()],
        "feat_slots": _feat_slots(el),
        "alignments": _texts(el, "Alignment"),
        "class_skills": _texts(el, "ClassSkill"),
        "auto_buy_skills": _texts(el, "AutoBuySkill"),
        "spell_points_per_level": [int(v) for v in _nums(_text(el, "SpellPointsPerLevel", ""))],
        "spell_slots": slots,
        "class_spells": [{"name": _text(c, "Name", ""), "level": _int(c, "Level", 0),
                          **({"cost": _int(c, "Cost")} if _text(c, "Cost") else {}),
                          **({"max_caster_level": _int(c, "MaxCasterLevel")} if _text(c, "MaxCasterLevel") else {})}
                         for c in el.findall("ClassSpell")],
    }
    base = _text(el, "BaseClass")
    if base:
        cls["base_class"] = base
    if _text(el, "CastingStat"):
        cls["casting_stat"] = _text(el, "CastingStat")
    if _text(el, "ClassSpecificFeatType"):
        cls["class_feat_type"] = _text(el, "ClassSpecificFeatType")
    if _flag(el, "NotHeroic"):
        cls["not_heroic"] = True
    feats = [parse_feat(f, source, log, {"kind": "class", "name": name}) for f in el.findall("Feat")]
    cls["feats"] = [f["name"] for f in feats]
    return cls, feats


def parse_race(el, source: str, log: list) -> tuple[dict, list]:
    """``<Race>`` -> (dict de race, dons imbriqués)."""
    name = _text(el, "Name", "")
    abilities = {key: _int(el, tag, 0) for tag, key in ABILITY_KEYS.items()}
    # ``<Strength>+2</Strength>`` : le signe explicite est accepté par int()
    race = {
        "name": name, "file": source, "short_name": _text(el, "ShortName", name),
        "abilities": abilities,
        "auto_feats": [{"level": 1, "feat": f} for f in _texts(el, "GrantedFeat")],
        "effects": parse_effects(el),
        "build_points": [int(v) for v in _nums(_text(el, "BuildPoints", ""))],
        "feat_slots": _feat_slots(el),
        "starting_world": _text(el, "StartingWorld", ""),
        "iconic_classes": _texts(el, "IconicClass"),
        "is_construct": _flag(el, "IsConstruct"),
        "no_past_life": _flag(el, "NoPastLife"),
        "skill_points": _int(el, "SkillPoints", 0),
        "auto_buy_skills": _texts(el, "AutoBuySkill"),
    }
    feats = [parse_feat(f, source, log, {"kind": "race", "name": name}) for f in el.findall("Feat")]
    race["feats"] = [f["name"] for f in feats]
    return race, feats


# --------------------------------------------------------------------------- Arbres d'améliorations

def tree_kind(tree_el, reqs) -> str:
    """Genre d'un arbre d'après ses balises (``IsEpicDestiny``, ``IsReaperTree``, ``IsUniversalTree``, ``IsRacialTree``).

    Un arbre non marqué dont une exigence est une ``Race`` est raciale (règle de ddodata.trees()).
    """
    if _flag(tree_el, "IsEpicDestiny"):
        return "destiny"
    if _flag(tree_el, "IsReaperTree"):
        return "reaper"
    if _flag(tree_el, "IsUniversalTree"):
        return "universal"
    if _flag(tree_el, "IsRacialTree"):
        return "racial"
    if any(r["type"] in ("Race", "RaceConstruct") for r in iter_requirements(reqs)):
        return "racial"
    return "class"


def _costs(el, default=None) -> list:
    """``CostPerRank`` -> liste d'entiers (``default`` si absent)."""
    values = [int(v) for v in _nums(_text(el, "CostPerRank", ""))]
    return values or (default if default is not None else [1])


def _extras(el, log: list, source: str) -> dict:
    """Champs communs aux items et sélections d'arbre : stances, clickie, attaques, DC."""
    out: dict = {}
    stances = [parse_stance(s, log, source) for s in el.findall("Stance")]
    if stances:
        out["stances"] = stances
    if _flag(el, "Clickie"):
        out["clickie"] = True
    attacks = [plain(a) for a in el.findall("Attack")]
    if attacks:
        out["attacks"] = attacks
    dcs = [plain(d) for d in el.findall("DC")]
    if dcs:
        out["dc"] = dcs
    return out


def parse_selection(el, item_costs: list, log: list, source: str) -> dict:
    """``<EnhancementSelection>`` -> sélection (coûts hérités de l'item si absents)."""
    sel = {"name": _text(el, "Name", ""), "costs": _costs(el, item_costs),
           "effects": parse_effects(el), "requirements": reqs_or_empty(el.find("Requirements")),
           "description": _text(el, "Description", "")}
    if _text(el, "Ranks"):
        sel["ranks"] = _int(el, "Ranks", 1)
    if _text(el, "MinSpent"):
        sel["min_spent"] = _int(el, "MinSpent", 0)
    sel.update(_extras(el, log, source))
    return sel


def parse_tree_item(el, tree_name: str, log: list) -> dict:
    """``<EnhancementTreeItem>`` -> item d'arbre (tier = YPosition, 0 pour le cœur)."""
    name = _text(el, "Name", "")
    source = f"Enh: {tree_name} / {name}"
    costs = _costs(el)
    ypos = _int(el, "YPosition", 0)
    item = {
        "name": name, "internal": _text(el, "InternalName", ""),
        "tier": ypos, "xpos": _int(el, "XPosition", 0), "ypos": ypos,
        "ranks": _int(el, "Ranks", 1), "costs": costs, "min_spent": _int(el, "MinSpent", 0),
        "effects": parse_effects(el),
        "selections": [parse_selection(s, costs, log, source)
                       for sel in el.findall("Selector") for s in sel.findall("EnhancementSelection")],
        "requirements": reqs_or_empty(el.find("Requirements")),
        "description": _text(el, "Description", ""),
    }
    if _flag(el, "Tier5"):
        item["tier5"] = True
    item.update(_extras(el, log, source))
    return item


def parse_tree(root_tree, source: str, log: list) -> dict:
    """``<EnhancementTree>`` -> arbre (kind, items)."""
    name = _text(root_tree, "Name", "")
    reqs = reqs_or_empty(root_tree.find("Requirements"))
    tree = {"name": name, "file": source, "kind": tree_kind(root_tree, reqs), "requirements": reqs,
            "items": [parse_tree_item(i, name, log) for i in root_tree.findall("EnhancementTreeItem")]}
    if _flag(root_tree, "Legacy") or "Legacy" in source:
        tree["legacy"] = True
    return tree


# --------------------------------------------------------------------------- Buffs d'objets, augments, sets, filigranes

def parse_itembuff(el, log: list) -> dict:
    """``<Buff>`` de ItemBuffs.xml (gabarit) -> variante ``{"name", "effects", ...}``."""
    name = _text(el, "Type", "")
    buff = {"name": name, "display_text": _text(el, "DisplayText", ""), "effects": parse_effects(el)}
    if _text(el, "Ignore"):
        buff["ignore"] = _text(el, "Ignore")
    if _flag(el, "ApplyToWeaponOnly"):
        buff["apply_to_weapon_only"] = True
    if _flag(el, "NegativeValues"):
        buff["negative_values"] = True
    reqs = parse_reqs(el.find("Requirements"))
    if reqs:
        buff["requirements"] = reqs
    stances = [parse_stance(s, log, f"ItemBuff: {name}") for s in el.findall("Stance")]
    if stances:
        buff["stances"] = stances
    return buff


def parse_augment(el, source: str) -> dict:
    """``<Augment>`` (fichier Augments ou imbriqué dans un objet) -> augment."""
    aug = {
        "name": _text(el, "Name", ""), "file": source,
        "type": _texts(el, "Type"),
        "min_level": _int(el, "MinLevel", 0),
        "effects": parse_effects(el),
        "set_bonuses": _texts(el, "SetBonus"),
        "description": _text(el, "Description", ""),
    }
    if _flag(el, "ChooseLevel"):
        aug["choose_level"] = True
    for tag, key in (("Levels", "levels"), ("LevelValue", "level_values"), ("LevelValue2", "level_values2")):
        node = el.find(tag)
        if node is not None:
            aug[key] = _nums(node.text)
    for tag, key in (("GrantAugment", "grant_augment"), ("AddAugment", "add_augment"),
                     ("GrantConditionalAugment", "grant_conditional_augment"), ("WeaponClass", "weapon_class")):
        values = _texts(el, tag)
        if values:
            aug[key] = values
    for tag, key in (("SuppressSetBonus", "suppress_set_bonus"), ("EnterValue", "enter_value"), ("DualValues", "dual_values")):
        if _flag(el, tag):
            aug[key] = True
    if _text(el, "EffectDescription"):
        aug["effect_description"] = _text(el, "EffectDescription")
    return aug


def parse_set_bonus(el) -> dict:
    """``<SetBonus>`` de SetBonuses.xml / FiligreeSets -> set ``{"name", "tiers": [...]}``."""
    tiers = [{"count": _int(b, "EquippedCount", 0), "effects": parse_effects(b),
              "description": _text(b, "Description", "")} for b in el.findall("Buff")]
    out = {"name": _text(el, "Type", ""), "tiers": tiers}
    if _text(el, "AdditionalDescription"):
        out["additional_description"] = _text(el, "AdditionalDescription")
    if _flag(el, "IgnoreForParse"):
        out["ignore_for_parse"] = True
    return out


def parse_filigree(el) -> dict:
    """``<Filigree>`` -> ``{"name","set","effects","rare_effects",...}`` (effets ``<Rare/>`` séparés)."""
    effects = parse_effects(el)
    fil = {"name": _text(el, "Name", ""),
           "effects": [e for e in effects if not e["rare"]],
           "rare_effects": [e for e in effects if e["rare"]],
           "description": _text(el, "Description", "")}
    sets = _texts(el, "SetBonus")
    if sets:
        fil["set"] = sets[0]
        if len(sets) > 1:
            fil["sets"] = sets
    if _text(el, "Menu"):
        fil["menu"] = _text(el, "Menu")
    return fil


def parse_optional_buff(el, kind: str) -> dict:
    """``<OptionalBuff>`` / ``<GuildBuff>`` -> ``{"name","effects","description", ...}``."""
    buff = {"name": _text(el, "Name", ""), "effects": parse_effects(el), "description": _text(el, "Description", "")}
    if kind == "guild":
        buff["level"] = _int(el, "Level", 0)
    return buff


# --------------------------------------------------------------------------- Sorts

def parse_spell(el, log: list) -> dict:
    """``<Spell>`` de Spells.xml -> sort (dés, élément, DC ; niveaux par classe ajoutés plus tard)."""
    name = _text(el, "Name", "")
    dice = []
    for block, dmg in enumerate(el.findall("SpellDamage")):
        for sd in dmg.findall("SpellDice"):
            per = _int(sd, "PerCasterLevels")
            for tag, kind in (("BaseDice", "base"), ("BonusDice", "bonus")):
                for d in sd.findall(tag):
                    entry = {"kind": kind, "n": _int(d, "Number", 0), "s": _int(d, "Sides", 0),
                             "bonus": _int(d, "Bonus", 0), "per_caster_levels": per,
                             "damage": _text(dmg, "Damage", ""), "power": _text(dmg, "SpellPower", ""), "block": block}
                    dice.append(entry)
    elements = [d["power"] or d["damage"] for d in dice if d["power"] or d["damage"]]
    spell = {"name": name, "school": _text(el, "School", ""), "level_by_class": {}, "dice": dice,
             "element": elements[0] if elements else "",
             "metamagics": [m for m in METAMAGICS if _flag(el, m)],
             "effects": parse_effects(el)}
    dc = el.find("SpellDC")
    if dc is not None:
        spell["dc"] = {"type": _text(dc, "DCType", ""), "versus": _text(dc, "DCVersus", ""),
                       "school": _text(dc, "School", ""), "casting_stat_mod": _flag(dc, "CastingStatMod"),
                       **({"mod_ability": _text(dc, "ModAbility")} if _text(dc, "ModAbility") else {}),
                       **({"amount": _num(_text(dc, "Amount"))} if _text(dc, "Amount") else {})}
    if _text(el, "Cost"):
        spell["cost"] = _int(el, "Cost")
    if _text(el, "MaxCasterLevel"):
        spell["max_caster_level"] = _int(el, "MaxCasterLevel")
    if _text(el, "Primer"):
        spell["primer"] = _text(el, "Primer")
    stances = [parse_stance(s, log, f"Spell: {name}") for s in el.findall("Stance")]
    if stances:
        spell["stances"] = stances
    return spell


def attach_class_spells(spells: dict, classes: dict) -> None:
    """Renseigne ``level_by_class`` / ``cost_by_class`` / ``max_cl_by_class`` des sorts d'après ``ClassSpell``."""
    for cname, cls in classes.items():
        for cs in cls["class_spells"]:
            spell = spells.get(cs["name"].strip())
            if spell is None:
                continue
            spell["level_by_class"][cname] = cs["level"]
            if "cost" in cs:
                spell.setdefault("cost_by_class", {})[cname] = cs["cost"]
            if "max_caster_level" in cs:
                spell.setdefault("max_cl_by_class", {})[cname] = cs["max_caster_level"]


# --------------------------------------------------------------------------- Petits fichiers

def parse_bonustypes(root) -> dict:
    """BonusTypes.xml -> ``{nom exact: "always" | "highest"}``."""
    out = {}
    for b in root.findall("Bonus"):
        name = b.findtext("Name")
        if name is None:
            continue
        rule = (_text(b, "Stacking", "") or "").lower()
        out[name] = "highest" if rule.startswith("highest") else "always"
    return out


def parse_attackrates(root) -> dict:
    """AttackRates.xml -> ``{style: {bab: attaques/minute}}`` (valeurs nulles omises : « inconnu »)."""
    out = {}
    for rate in root.findall("Rate"):
        style = _text(rate, "Style")
        if not style:
            continue
        values = _nums(_text(rate, "AttacksPerMinute", ""))
        out[style] = {bab: v for bab, v in enumerate(values) if v}
    return out


def parse_weapon_groups(root) -> dict:
    """WeaponGroupings.xml -> ``{groupe: [types d'armes]}``."""
    return {_text(g, "Name", ""): _texts(g, "Weapon") for g in root.findall("WeaponGroup") if _text(g, "Name")}


# --------------------------------------------------------------------------- Objets (.item)

def _item_buff(el, templates: dict) -> dict:
    """``<Buff>`` d'un objet -> ``{"name","value1",...}`` (champs absents omis, flags recopiés du gabarit si non ambigus)."""
    name = _text(el, "Type", "")
    buff = {"name": name}
    for tag, key in (("Value1", "value1"), ("Value2", "value2")):
        if _text(el, tag) is not None:
            number = _num(_text(el, tag))
            buff[key] = float(number) if number is not None else _text(el, tag)
    for tag, key in (("BonusType", "bonus_type"), ("Item", "item"), ("Item2", "item2"), ("Description1", "description1")):
        if _text(el, tag) is not None:
            buff[key] = _text(el, tag)
    variants = templates.get(name, [])
    ignores = {v.get("ignore") for v in variants}
    if len(ignores) == 1 and None not in ignores:
        buff["ignore"] = ignores.pop()
    flags = {bool(v.get("apply_to_weapon_only")) for v in variants}
    if flags == {True}:
        buff["apply_to_weapon_only"] = True
    reqs = parse_reqs(el.find("Requirements"))
    if reqs:
        buff["requirements"] = reqs
    effects = parse_effects(el)
    if effects:
        buff["effects"] = effects
    return buff


def _item_augment_slot(el, file_stem: str) -> dict:
    """``<ItemAugment>`` -> ``{"type", "selected"?, "selected_level_index"?, "augments"?}``."""
    slot = {"type": _text(el, "Type", "")}
    if _text(el, "SelectedAugment"):
        slot["selected"] = _text(el, "SelectedAugment")
    if _text(el, "SelectedLevelIndex"):
        slot["selected_level_index"] = _int(el, "SelectedLevelIndex", 0)
    inline = [parse_augment(a, f"Items/{file_stem}") for a in el.findall("Augment")]
    if inline:
        slot["augments"] = inline
    return slot


def _item_weapon(it, groups_by_type: dict) -> dict:
    """Bloc ``weapon`` d'un objet (type, dés, critique, groupes)."""
    wtype = _text(it, "Weapon", "")
    dice_el = it.find("BaseDice")
    weapon = {"type": wtype, "group": wtype, "groups": groups_by_type.get(wtype, [])}
    if dice_el is not None:
        weapon["damage_dice"] = {"n": _int(dice_el, "Number", 0), "s": _int(dice_el, "Sides", 0),
                                 "bonus": _int(dice_el, "Bonus", 0)}
    if _text(it, "WeaponDamage") is not None:
        weapon["w"] = float(_num(_text(it, "WeaponDamage")) or 0)
    if _text(it, "CriticalThreatRange") is not None:
        crit = _int(it, "CriticalThreatRange", 1)
        weapon["crit_range"] = crit
        weapon["crit_low"] = 21 - crit if crit >= 1 else 20      # [S] 1 = 20 seul, 2 = 19-20, 3 = 18-20
    if _text(it, "CriticalMultiplier") is not None:
        weapon["crit_mult"] = _int(it, "CriticalMultiplier", 2)
    # [E] several AttackModifier / DamageModifier tags can repeat (Inner Sight, Stave of the Seer): keep them all, a string for a
    # single tag (backward compatible with items-extra.json and the tests), a list otherwise; stats._best_mod takes the best one.
    for tag, key in (("AttackModifier", "attack_ability"), ("DamageModifier", "damage_ability")):
        mods = [m for m in _texts(it, tag) if m]
        if mods:
            weapon[key] = mods[0] if len(mods) == 1 else mods
    bypass = _texts(it, "DRBypass")
    if bypass:
        weapon["dr_bypass"] = bypass
    return weapon


ARMOR_TAGS = (("Armor", "type", str), ("ArmorBonus", "armor_bonus", int), ("MaximumDexterityBonus", "max_dex", int),
              ("ArcaneSpellFailure", "arcane_spell_failure", int), ("ArmorCheckPenalty", "check_penalty", int),
              ("ShieldBonus", "shield_bonus", int), ("DamageReduction", "damage_reduction", int))


def _item_armor(it) -> dict | None:
    """Bloc ``armor`` d'un objet (armure ou bouclier) ; ``None`` si aucune balise d'armure."""
    armor = {}
    for tag, key, kind in ARMOR_TAGS:
        raw = _text(it, tag)
        if raw is None:
            continue
        number = _num(raw)
        armor[key] = raw if kind is str else (int(number) if number is not None else raw)
    return armor or None


def parse_item(it, file_stem: str, templates: dict, groups_by_type: dict) -> dict:
    """``<Item>`` d'un fichier .item -> objet du contrat (effets propres, buffs non résolus)."""
    slot_el = it.find("EquipmentSlot")
    item = {
        "name": _text(it, "Name", file_stem), "file": file_stem,
        "slots": [c.tag for c in slot_el] if slot_el is not None else [],
        "min_level": _int(it, "MinLevel", 0),
        "effects": parse_effects(it),
        "buffs": [_item_buff(b, templates) for b in it.findall("Buff")],
        "augment_slots": [_item_augment_slot(a, file_stem) for a in it.findall("ItemAugment")],
        "set_bonuses": _texts(it, "SetBonus"),
    }
    if it.find("Weapon") is not None:
        item["weapon"] = _item_weapon(it, groups_by_type)
    armor = _item_armor(it)
    if armor:
        item["armor"] = armor
    for tag, key in (("DropLocation", "drop_location"), ("Material", "material")):
        if _text(it, tag):
            item[key] = _text(it, tag)
    reqs = parse_reqs(it.find("Requirements"))
    if reqs:
        item["requirements"] = reqs
    for tag, key in (("NoAutoUpdate", "no_auto_update"), ("UserSetsLevel", "user_sets_level"),
                     ("MinorArtifact", "minor_artifact"), ("IsAcceptsSentience", "accepts_sentience"),
                     ("IsGreensteel", "greensteel")):
        if _flag(it, tag):
            item[key] = True
    # [E] Build.cpp:5807-5870 (ApplyArmorEffects): Docents carry MithralBody / AdamantineBody as ARMOR VALUES (15 / 26), applied as
    # ACBonus "Armor" with the matching feat; keep the number (truthy, so older readers still work), True for an empty tag.
    for tag, key in (("MithralBody", "mithral_body"), ("AdamantineBody", "adamantine_body")):
        if _flag(it, tag):
            number = _num(_text(it, tag))
            item[key] = int(number) if number else True
    upgrades = [plain(s) for s in it.findall("SlotUpgrade")]
    if upgrades:
        item["slot_upgrades"] = upgrades
    restricted = it.find("RestrictedSlots")
    if restricted is not None:
        item["restricted_slots"] = [c.tag for c in restricted]
    return item


# --------------------------------------------------------------------------- Empreinte et E/S disque

def fingerprint(src: Path = DATA_DIR) -> dict:
    """Empreinte des sources : ``{dossier: {"files", "mtime_max", "bytes"}}`` ('.' = fichiers à la racine)."""
    def scan(path: str) -> dict:
        count = size = mtime = 0
        with os.scandir(path) as entries:
            for e in entries:
                if e.is_file():
                    st = e.stat()
                    count += 1
                    size += st.st_size
                    mtime = max(mtime, st.st_mtime_ns)
        return {"files": count, "mtime_max": mtime, "bytes": size}
    out = {".": scan(str(src))}
    with os.scandir(str(src)) as entries:
        for e in sorted((e for e in entries if e.is_dir()), key=lambda e: e.name):
            out[e.name] = scan(e.path)
    return out


def _write_json(path: Path, obj) -> None:
    """Écriture atomique (fichier temporaire puis remplacement) d'un JSON compact UTF-8."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def _read_json(path: Path):
    """Lecture d'un JSON UTF-8."""
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


class _Progress:
    """Barre de progression sur stderr, active seulement si ``verbose``."""

    def __init__(self, verbose: bool):
        self.verbose = verbose
        self.t0 = time.time()

    def step(self, label: str, done: int, total: int) -> None:
        if not self.verbose:
            return
        width = 30
        filled = int(width * done / total) if total else width
        sys.stderr.write(f"\r{label:<22} [{'#' * filled}{'.' * (width - filled)}] {done}/{total}")
        if done >= total:
            sys.stderr.write(f"  ({time.time() - self.t0:.0f}s)\n")
        sys.stderr.flush()

    def note(self, text: str) -> None:
        if self.verbose:
            sys.stderr.write(text + "\n")
            sys.stderr.flush()


# --------------------------------------------------------------------------- Construction complète

def _parse_dir_trees(src: Path, log: list, progress: _Progress, errors: list) -> dict:
    """Arbres d'améliorations (fichiers ``*.tree.xml`` ; le doublon obsolète ``Rogue_ArcaneTrickster.xml`` est ignoré)."""
    files = sorted((src / "EnhancementTrees").glob("*.tree.xml"))
    out: dict = {}
    for n, path in enumerate(files, 1):
        try:
            root = read_xml(path)
        except ET.ParseError as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        for t in root.findall("EnhancementTree"):
            tree = parse_tree(t, path.name, log)
            out.setdefault(tree["name"], tree)
        progress.step("arbres", n, len(files))
    return out


def _parse_classes_races(src: Path, log: list, errors: list) -> tuple[dict, dict, dict]:
    """Classes et races, plus les dons imbriqués ``{nom: feat}``."""
    classes, races, nested = {}, {}, {}
    for path in sorted((src / "Classes").glob("*.class.xml")):
        for el in _safe_root(path, errors).findall("Class"):
            cls, feats = parse_class(el, path.name, log)
            classes.setdefault(cls["name"], cls)
            for f in feats:
                nested.setdefault(f["name"], f)
    for path in sorted((src / "Races").glob("*.race.xml")):
        for el in _safe_root(path, errors).findall("Race"):
            race, feats = parse_race(el, path.name, log)
            races.setdefault(race["name"], race)
            for f in feats:
                nested.setdefault(f["name"], f)
    return classes, races, nested


def _safe_root(path: Path, errors: list):
    """Racine XML d'un fichier ; élément vide si absent, et aussi (avec erreur consignée) si illisible."""
    if not path.exists():
        return ET.Element("Empty")
    try:
        return read_xml(path)
    except (ET.ParseError, OSError) as exc:
        errors.append(f"{path.name}: {exc}")
        return ET.Element("Empty")


def _parse_augments(src: Path, errors: list) -> dict:
    """Augments du dossier Augments ; les doublons de nom deviennent ``variants`` du premier."""
    out: dict = {}
    for path in sorted((src / "Augments").glob("*.xml")):
        for el in _safe_root(path, errors).findall("Augment"):
            aug = parse_augment(el, path.name)
            first = out.get(aug["name"])
            if first is None:
                out[aug["name"]] = aug
            else:
                first.setdefault("variants", []).append(aug)
    return out


def _parse_sets(src: Path, errors: list) -> tuple[dict, dict]:
    """Sets (SetBonuses.xml + sets de filigranes) et filigranes."""
    sets: dict = {}
    for el in _safe_root(src / "SetBonuses.xml", errors).findall("SetBonus"):
        _add_set(sets, parse_set_bonus(el), "SetBonuses.xml")
    filigrees: dict = {}
    for path in sorted((src / "FiligreeSets").glob("*.Filigree.xml")):
        root = _safe_root(path, errors)
        for el in root.findall("SetBonus"):
            _add_set(sets, parse_set_bonus(el), path.name, filigree=True)
        for el in root.findall("Filigree"):
            fil = parse_filigree(el)
            fil["file"] = path.name
            filigrees.setdefault(fil["name"], fil)
    return sets, filigrees


def _add_set(sets: dict, new: dict, source: str, filigree: bool = False) -> None:
    """Ajoute un set ; une définition en double devient ``variants`` de la première (Builder : 1re trouvée)."""
    new["source"] = source
    if filigree:
        new["filigree"] = True
    first = sets.get(new["name"])
    if first is None:
        sets[new["name"]] = new
    else:
        first.setdefault("variants", []).append(new)


def _read_items(src: Path, progress: _Progress) -> list:
    """Lit les octets des .item en parallèle (I/O disque synchronisé) ; renvoie ``[(stem, bytes)]`` triés."""
    paths = sorted((src / "Items").glob("*.item"))
    done = [0]

    def read(path: Path):
        data = path.read_bytes()
        done[0] += 1
        if done[0] % 200 == 0 or done[0] == len(paths):
            progress.step("objets (lecture)", done[0], len(paths))
        return path.stem, data

    with ThreadPoolExecutor(READ_THREADS) as pool:
        return list(pool.map(read, paths))


def _parse_items(src: Path, templates: dict, groups: dict, progress: _Progress, errors: list) -> tuple[dict, list]:
    """Objets par nom ; renvoie aussi la liste des doublons de nom."""
    groups_by_type: dict = {}
    for gname, types in groups.items():
        for wtype in types:
            groups_by_type.setdefault(wtype, []).append(gname)
    blobs = _read_items(src, progress)
    items: dict = {}
    duplicates: list = []
    for n, (stem, data) in enumerate(blobs, 1):
        try:
            root = parse_xml_bytes(data)
        except ET.ParseError as exc:
            errors.append(f"{stem}.item: {exc}")
            continue
        for el in root.findall("Item"):
            item = parse_item(el, stem, templates, groups_by_type)
            if item["name"] in items:
                duplicates.append({"name": item["name"], "files": [items[item["name"]]["file"], stem]})
            else:
                items[item["name"]] = item
        if n % 500 == 0 or n == len(blobs):
            progress.step("objets (analyse)", n, len(blobs))
    return items, duplicates


def _shared_feat_effects(feats: dict) -> list:
    """Effets identiques recopiés sur plusieurs dons (ex. métamagies) : à dédupliquer par l'agrégateur."""
    seen: dict = {}
    for name, feat in feats.items():
        for eff in feat["effects"]:
            key = json.dumps(eff, sort_keys=True, ensure_ascii=False)
            seen.setdefault(key, []).append(name)
    out = []
    for key, owners in seen.items():
        distinct = sorted(set(owners))
        if len(distinct) > 1:
            eff = json.loads(key)
            out.append({"types": eff["types"], "atype": eff["atype"], "display": eff["display"], "feats": distinct})
    return out


def _implicit_stances(parts: dict) -> list:
    """Noms de stance exigés par un Requirement mais définis nulle part (stances implicites à fournir par le moteur)."""
    required: set = set()

    def scan(obj):
        if isinstance(obj, dict):
            if obj.get("type") == "Stance" and "item" in obj:
                required.update(obj["item"])
            for v in obj.values():
                scan(v)
        elif isinstance(obj, list):
            for v in obj:
                scan(v)

    for attr in ("feats", "trees", "classes", "races", "itembuffs", "augments", "sets", "filigrees",
                 "spells", "self_party_buffs", "guild_buffs", "stances"):
        scan(parts[attr])
    return sorted(required - set(parts["stances"]))


def _bonus_type_aliases(parts: dict) -> list:
    """Types de bonus utilisés par un Effect mais absents de BonusTypes.xml (traités « always » par le contrat)."""
    known = {k.strip().lower() for k in parts["bonustypes"]}
    used: set = set()

    def scan(obj):
        if isinstance(obj, dict):
            if "bonus" in obj and "types" in obj and isinstance(obj["bonus"], str):
                used.add(obj["bonus"])
            for v in obj.values():
                scan(v)
        elif isinstance(obj, list):
            for v in obj:
                scan(v)

    for attr in ("feats", "trees", "races", "itembuffs", "augments", "sets", "filigrees", "self_party_buffs"):
        scan(parts[attr])
    return sorted(b for b in used if b and b.strip().lower() not in known)


def parse_all(src: Path = DATA_DIR, verbose: bool = False) -> dict:
    """Lit toutes les sources XML et renvoie ``{attribut: données}`` (sans rien écrire)."""
    progress = _Progress(verbose)
    errors: list = []
    stance_log: list = []
    missing = [n for n in EXPECTED_SOURCES if not (src / n).exists()]

    def root_of(name):
        path = src / name
        return _safe_root(path, errors) if path.exists() else ET.Element("Empty")

    progress.note("lecture des petits fichiers...")
    bonustypes = parse_bonustypes(root_of("BonusTypes.xml"))
    attackrates = parse_attackrates(root_of("AttackRates.xml"))
    weapon_groups = parse_weapon_groups(root_of("WeaponGroupings.xml"))
    feats = parse_feats_xml(root_of("Feats.xml"), "Feats.xml", stance_log)
    classes, races, nested = _parse_classes_races(src, stance_log, errors)
    for name, feat in nested.items():
        feats.setdefault(name, feat)
    trees = _parse_dir_trees(src, stance_log, progress, errors)
    itembuffs: dict = {}
    for el in root_of("ItemBuffs.xml").findall("Buff"):
        buff = parse_itembuff(el, stance_log)
        itembuffs.setdefault(buff["name"], []).append(buff)
    augments = _parse_augments(src, errors)
    sets, filigrees = _parse_sets(src, errors)
    spells = {}
    for el in root_of("Spells.xml").findall("Spell"):
        spell = parse_spell(el, stance_log)
        spells.setdefault(spell["name"], spell)
    attach_class_spells(spells, classes)
    for el in root_of("Stances.xml").findall("Stance"):
        parse_stance(el, stance_log, "Stances.xml")
    self_party = {b["name"]: b for b in (parse_optional_buff(e, "party") for e in root_of("SelfAndPartyBuffs.xml").findall("OptionalBuff")) if b["name"]}
    guild = {b["name"]: b for b in (parse_optional_buff(e, "guild") for e in root_of("GuildBuffs.xml").findall("GuildBuff")) if b["name"]}
    items, duplicates = _parse_items(src, itembuffs, weapon_groups, progress, errors) if (src / "Items").exists() else ({}, [])
    parts = {"bonustypes": bonustypes, "feats": feats, "trees": trees, "classes": classes, "races": races,
             "items": items, "itembuffs": itembuffs, "augments": augments, "sets": sets, "filigrees": filigrees,
             "spells": spells, "stances": merge_stances(stance_log), "self_party_buffs": self_party,
             "guild_buffs": guild, "attackrates": attackrates, "weapon_groups": weapon_groups}
    parts["raw"] = {"parse_errors": errors, "missing_sources": missing, "duplicate_items": duplicates,
                    "implicit_stances": _implicit_stances(parts),
                    "unknown_bonus_types": _bonus_type_aliases(parts),
                    "shared_feat_effects": _shared_feat_effects(feats)}
    return parts


def _cache_files(dest: Path) -> list:
    """Chemins des JSON attendus dans le dossier de cache."""
    return [dest / f"{attr}.json" for attr in ATTRIBUTES] + [dest / "meta.json"]


def cache_is_fresh(src: Path = DATA_DIR, dest: Path = CACHE_DIR) -> bool:
    """Vrai si le cache existe, a la bonne version et correspond à l'empreinte courante des sources.

    Si le dossier des sources est absent, un cache complet est accepté tel quel.
    """
    if not all(p.exists() for p in _cache_files(dest)):
        return False
    try:
        meta = _read_json(dest / "meta.json")
    except (OSError, ValueError):
        return False
    if meta.get("version") != CACHE_VERSION:
        return False
    if not src.exists():
        return True
    return meta.get("fingerprint") == fingerprint(src)


LOCK_STALE_S = 900           # un verrou plus vieux que 15 min est considéré abandonné


class _BuildLock:
    """Verrou de fichier (``build.lock``) : une seule construction à la fois entre processus."""

    def __init__(self, dest: Path):
        self.path = dest / "build.lock"
        self._token = f"{os.getpid()}:{os.urandom(4).hex()}"      # pid plus a nonce: threads of one process differ

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        while True:
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, self._token.encode())
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > LOCK_STALE_S:
                        # Take the stale lock over by renaming it to a name only we use, so a lock
                        # another builder just created under the old name is never the one unlinked.
                        grave = self.path.with_name(f"{self.path.name}.stale.{self._token.replace(':', '-')}")
                        os.replace(str(self.path), str(grave))
                        with contextlib.suppress(OSError):
                            grave.unlink()
                        continue
                except OSError:
                    continue
                time.sleep(0.5)

    def __exit__(self, *exc):
        # Unlink only a lock that still holds our token: after a stale takeover the file belongs to another builder.
        with contextlib.suppress(OSError):
            if self.path.read_text(encoding="ascii", errors="replace") == self._token:
                self.path.unlink()


def build(force: bool = False, verbose: bool = False, src: Path | None = None, dest: Path | None = None) -> Path:
    """Lit les XML et écrit ``data/cache/*.json`` + ``meta.json`` ; renvoie le dossier du cache.

    Ne refait rien si le cache est à jour (sauf ``force``). ``verbose`` affiche une progression sur stderr.
    ``src`` / ``dest`` permettent de pointer d'autres dossiers (tests).
    """
    src = Path(src) if src else DATA_DIR
    dest = Path(dest) if dest else CACHE_DIR
    if not force and cache_is_fresh(src, dest):
        return dest
    if not src.exists():
        raise FileNotFoundError(f"sources DDO Builder introuvables : {src}")
    with _BuildLock(dest):
        if not force and cache_is_fresh(src, dest):      # un autre processus a construit pendant l'attente
            return dest
        _build_locked(src, dest, verbose)
    if dest == CACHE_DIR:
        reset_memo()
    return dest


def _build_locked(src: Path, dest: Path, verbose: bool) -> None:
    """Corps de :func:`build` (verrou déjà pris) : analyse, écriture des JSON, puis ``meta.json``."""
    t0 = time.time()
    fp = fingerprint(src)
    parts = parse_all(src, verbose)
    for attr in ATTRIBUTES:
        _write_json(dest / f"{attr}.json", parts[attr])
    counts = {attr: len(parts[attr]) for attr in ATTRIBUTES if attr != "raw"}
    meta = {"version": CACHE_VERSION, "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "seconds": round(time.time() - t0, 1), "source": str(src), "fingerprint": fp, "counts": counts}
    _write_json(dest / "meta.json", meta)          # écrit en dernier : un cache sans meta est invalide


# --------------------------------------------------------------------------- Data

class BonusTypeTable(dict):
    """``bonustypes`` : nom -> ``"always"`` | ``"highest"`` ; un nom inconnu vaut ``"always"``.

    La recherche tolère les espaces de bord et la casse (``"competence "`` -> ``"Competence"``).
    """

    def _normalized(self) -> dict:
        cache = self.__dict__.get("_norm")
        if cache is None or len(cache) != len(self):
            cache = {k.strip().lower(): v for k, v in self.items()}
            self.__dict__["_norm"] = cache
        return cache

    def get(self, key, default="always"):
        """Règle de cumul d'un type de bonus (``default`` si inconnu)."""
        if key in self:
            return self[key]
        return self._normalized().get(str(key).strip().lower(), default)

    def __missing__(self, key):
        return self.get(key)


@dataclass
class Data:
    """Données DDO Builder chargées depuis le cache (un dict par nom exact, cf. contrat §1)."""

    bonustypes: dict = field(default_factory=BonusTypeTable)
    feats: dict = field(default_factory=dict)
    trees: dict = field(default_factory=dict)
    classes: dict = field(default_factory=dict)
    races: dict = field(default_factory=dict)
    items: dict = field(default_factory=dict)
    itembuffs: dict = field(default_factory=dict)
    augments: dict = field(default_factory=dict)
    sets: dict = field(default_factory=dict)
    filigrees: dict = field(default_factory=dict)
    spells: dict = field(default_factory=dict)
    stances: dict = field(default_factory=dict)
    self_party_buffs: dict = field(default_factory=dict)
    guild_buffs: dict = field(default_factory=dict)
    attackrates: dict = field(default_factory=dict)
    weapon_groups: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)

    def bonus_rule(self, name: str) -> str:
        """Règle de cumul (``"always"`` ou ``"highest"``) d'un type de bonus ; inconnu -> ``"always"``."""
        return self.bonustypes.get(name, "always")

    def attack_rates_for(self, style: str) -> dict:
        """Cadences ``{bab: attaques/min}`` d'un style (comparaison sans espaces ni casse : « Single WeaponFighting »)."""
        norm = re.sub(r"\s+", "", style).lower()
        for name, rates in self.attackrates.items():
            if re.sub(r"\s+", "", name).lower() == norm:
                return rates
        return {}


def _load_from_disk(dest: Path) -> Data:
    """Relit les JSON du cache dans un objet :class:`Data`."""
    kwargs = {attr: _read_json(dest / f"{attr}.json") for attr in ATTRIBUTES}
    kwargs["bonustypes"] = BonusTypeTable(kwargs["bonustypes"])
    kwargs["attackrates"] = {style: {int(b): v for b, v in rates.items()} for style, rates in kwargs["attackrates"].items()}
    kwargs["meta"] = _read_json(dest / "meta.json")
    return Data(**kwargs)


_DATA: Data | None = None
_LOAD_LOCK = threading.RLock()      # engine loop 73: one first load at a time; others wait and get the finished, corrected object


def reset_memo() -> None:
    """Oublie l'objet :class:`Data` mémoïsé (utile après un ``build``)."""
    global _DATA
    _DATA = None


def _apply_local_corrections(data) -> None:
    """Apply ``data/data-corrections.json`` (``ddoengine/corrections.py``) once to the memoised object, so every reader of
    ``cache.load()`` (gear, procs, legal, damage, leveling...) sees the same corrected data whatever runs first. Never raises:
    a broken file or a stand-in object leaves the data as it is. ``gear._apply_local_corrections`` stays as an idempotent
    fallback for ``Data`` objects built elsewhere (``_load_from_disk``, hand-made)."""
    try:
        from . import corrections
        corrections.apply_corrections(data)
    except Exception:  # noqa: BLE001 - applying local corrections must never break loading the data
        pass


SNAPSHOT_DIR = "snapshot"         # sub-folder of the cache folder: the digest hashes the files directly under data/cache, not these
SNAPSHOT_PREFIX = "loaded-"       # derived binary snapshot of the corrected Data, data/cache/snapshot/loaded-<key>.pkl (local, gitignored)
SNAPSHOT_KEEP_S = 86400           # [D] snapshots of a stale key older than a day are pruned by the next writer, 2026-12-08


def _snapshot_source_files() -> list[Path]:
    """Source files of ``cache.py`` and ``corrections.py`` (a package form is globbed): the same set ``ddoengine/_sources.py`` hashes
    for these two modules, read directly here so that ``cache`` gains no import of another engine module."""
    here = Path(__file__).resolve().parent
    files = [Path(__file__).resolve()]
    single = here / "corrections.py"
    files += [single] if single.exists() else sorted((here / "corrections").rglob("*.py"))
    return files


def _snapshot_key(dest: Path) -> str | None:
    """Key of the corrected, loaded Data: the bytes of every cache JSON read (``meta.json`` carries the source ``fingerprint``),
    the corrections file, the sources of ``cache.py`` and ``corrections.py``, the cache version and the Python version.
    ``None`` when something cannot be read (the caller then takes the JSON path)."""
    import hashlib
    import pickle
    h = hashlib.sha256()
    h.update(repr((CACHE_VERSION, sys.version_info[:3], pickle.HIGHEST_PROTOCOL)).encode())
    mod = sys.modules.get(__package__ + ".corrections") if __package__ else None
    corr_path = Path(getattr(mod, "CORRECTIONS_PATH", ROOT / "data" / "data-corrections.json"))
    files = _snapshot_source_files()
    files += _cache_files(dest) + [corr_path]
    for f in files:
        h.update(f.name.encode() + b"\0")
        try:
            h.update(f.read_bytes())
        except FileNotFoundError:
            if f != corr_path:          # an absent corrections file is a valid state (no corrections)
                return None
            h.update(b"<absent>")
        except OSError:
            return None
        h.update(b"\0")
    return h.hexdigest()[:32]


def _snapshot_path(dest: Path, key: str) -> Path:
    """Where the snapshot of ``key`` lives."""
    return dest / SNAPSHOT_DIR / f"{SNAPSHOT_PREFIX}{key}.pkl"


def _read_snapshot(path: Path):
    """Unpickle a snapshot written by :func:`_write_snapshot`; ``None`` on any problem."""
    import gc
    import pickle
    was = gc.isenabled()
    gc.disable()                 # a cyclic-GC pass over ~1 M fresh objects costs more than the unpickling itself
    obj = None
    try:
        with open(path, "rb") as fh:
            obj = pickle.load(fh)
    except Exception:  # noqa: BLE001 - a missing, partial or foreign snapshot falls back to the JSON path
        obj = None
    finally:
        if was:
            if obj is not None:
                gc.freeze()      # the memoised Data lives for the whole process and holds no cycle: keep it out of the GC passes
            gc.enable()
    return obj if type(obj) is Data and isinstance(getattr(obj, "meta", None), dict) else None


def _write_snapshot(data: Data, dest: Path, key: str) -> None:
    """Write the snapshot atomically (private temporary file, then ``os.replace``); never raises, never touches other files
    except stale snapshots of this kind."""
    import pickle
    path = _snapshot_path(dest, key)
    tmp = path.with_name(f"{SNAPSHOT_PREFIX}{key}.{os.getpid()}-{threading.get_ident()}.tmp")
    table = data.bonustypes
    norm = table.__dict__.pop("_norm", None)       # lazy lookup index: rebuilt on demand, kept out so the object equals a fresh load
    try:
        path.parent.mkdir(exist_ok=True)
        blob = pickle.dumps(data, protocol=pickle.HIGHEST_PROTOCOL)
        with open(tmp, "wb") as fh:
            fh.write(blob)
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 - the snapshot is an optimisation only
        with contextlib.suppress(OSError):
            tmp.unlink()
        return
    finally:
        if norm is not None:
            table.__dict__["_norm"] = norm
    with contextlib.suppress(OSError):
        now = time.time()
        for pattern in ("*.pkl", "*.tmp"):          # a writer killed between open and os.replace leaves a .tmp for good
            for old in path.parent.glob(f"{SNAPSHOT_PREFIX}{pattern}"):
                if old != path and now - old.stat().st_mtime > SNAPSHOT_KEEP_S:
                    old.unlink()


def load(verbose: bool = False) -> Data:
    """Charge le cache (le construit s'il manque ou si l'empreinte a changé) ; mémoïsé dans le processus.

    A derived snapshot of the corrected Data (``data/cache/snapshot/loaded-<key>.pkl``) skips the JSON parse and the corrections when its
    key matches (:func:`_snapshot_key`); it is written after the first JSON-path load and ignored on any error."""
    global _DATA
    if _DATA is not None:
        return _DATA
    with _LOAD_LOCK:
        if _DATA is not None:
            return _DATA
        build(force=False, verbose=verbose)
        key = _snapshot_key(CACHE_DIR)
        if key is not None:
            snap = _snapshot_path(CACHE_DIR, key)
            data = _read_snapshot(snap)
            if data is not None:
                with contextlib.suppress(OSError):
                    os.utime(snap)
                _DATA = data
                return _DATA
        data = _load_from_disk(CACHE_DIR)
        _apply_local_corrections(data)
        status = getattr(data, "_local_corrections", None)
        # the key is read again: a file rewritten by another process between the two reads must not be stored under the old key
        if key is not None and isinstance(status, dict) and status.get("error") is None and _snapshot_key(CACHE_DIR) == key:
            _write_snapshot(data, CACHE_DIR, key)
        _DATA = data
        return _DATA


def main(argv=None) -> int:
    """CLI : ``python -m ddoengine.cache [--force] [--verbose]`` construit puis résume le cache."""
    import argparse
    parser = argparse.ArgumentParser(description="Construit le cache JSON des données DDO Builder")
    parser.add_argument("--force", action="store_true", help="reconstruit même si le cache est à jour")
    parser.add_argument("--verbose", "-v", action="store_true", help="progression sur stderr")
    args = parser.parse_args(argv)
    path = build(force=args.force, verbose=args.verbose)
    meta = _read_json(path / "meta.json")
    print(f"cache : {path}")
    for name, count in meta["counts"].items():
        print(f"  {name:<18} {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
