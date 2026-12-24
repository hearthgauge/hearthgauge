"""Référentiel de règles DDO tiré des fichiers XML de DDO Builder (Maetrim).

Les données vivent dans data/ddobuilder (clone partiel du dépôt
github.com/Maetrim/DDOBuilderV2, sans images ni exécutables) ; `update`
fait un git pull. Sert à vérifier qu'un nom existe vraiment et à recompter
un build au lieu de deviner.

Usage :
    python ddodata.py update
    python ddodata.py find <texte>                 # feats, enhancements, arbres, classes, races, objets
    python ddodata.py tree <arbre> [--full]        # arbre par tier : coûts, rangs, prérequis
    python ddodata.py feat <feat>
    python ddodata.py class <classe>
    python ddodata.py item <objet>
    python ddodata.py check <id ddobuildhub | fichier build.txt> [--racial-ap N] [--universal-ap N]
"""
import argparse
import difflib
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT / "data" / "ddobuilder"
DF = REPO / "Output" / "DataFiles"
BUILDS = ROOT / "data" / "builds"

# Règles d'action points (ddowiki, page Enhancements, U81).
HEROIC_AP = 80              # 4 AP par niveau héroïque
MAX_RACIAL_TOME_AP = 3      # Racial Enhancement Point Tomes, arbre racial uniquement
MAX_UNIVERSAL_AP = 4        # Tomes of Universal Enhancement, arbres universels uniquement
MAX_CLASS_UNIVERSAL_TREES = 6
MAX_RACIAL_TREES = 1        # [E] one racial tree per build (legal.MAX_RACIAL_TREES), 2026-12-16
# Destinées au niveau 36 (ddowiki, Epic Destinies) : 76 DP sans bonus, 91 avec tous les bonus.
DESTINY_DP_BASE = 76
DESTINY_DP_MAX = 91
MAX_DESTINY_TREES = 3
# 3 vies dans une race non iconique = +1 AP racial ; Elf et Wood Elf partagent la leur.
NON_ICONIC = {"Dwarf", "Elf", "Halfling", "Human", "Aasimar", "Dragonborn", "Drow", "Gnome", "Half-Elf",
              "Half-Orc", "Warforged", "Tiefling", "Shifter", "Tabaxi", "Eladrin", "Dhampir", "Duergar"}

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def key(s):
    return re.sub(r"[^a-z0-9+]", "", str(s or "").lower())


def short(name):
    """'Vistani: Knife Expertise' -> 'Knife Expertise'"""
    return name.split(": ", 1)[1] if ": " in name else name


def txt(el, tag, default=""):
    e = el.find(tag)
    return (e.text or "").strip() if e is not None and e.text else default


def parse_xml(path):
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    return ET.fromstring(raw)


def reqs_to_text(el):
    """<Requirements> -> liste lisible."""
    if el is None:
        return []
    out = []
    for r in el:
        if r.tag == "Requirement":
            typ = txt(r, "Type")
            items = [i.text for i in r.findall("Item") if i.text]
            val = txt(r, "Value")
            out.append(" ".join(x for x in [typ, " / ".join(items), val] if x))
        elif r.tag in ("RequiresOneOf", "RequiresNoneOf"):
            inner = reqs_to_text(r)
            label = "un parmi" if r.tag == "RequiresOneOf" else "aucun de"
            out.append(f"{label} ({'; '.join(inner)})")
    return out


def costs(item):
    c = item.find("CostPerRank")
    vals = [int(x) for x in (c.text or "1").split()] if c is not None else [1]
    return vals


def ap_for(costs_list, ranks):
    return sum(costs_list[min(i, len(costs_list) - 1)] for i in range(ranks))


# --------------------------------------------------------------------------- Chargement

def _tree_kind(t, reqs):
    """Type d'un arbre (destiny/reaper/universal/racial/class) d'après ses balises et ses prérequis."""
    if t.find("IsEpicDestiny") is not None:
        kind = "destiny"
    elif t.find("IsReaperTree") is not None:
        kind = "reaper"
    elif t.find("IsUniversalTree") is not None:
        kind = "universal"
    elif t.find("IsRacialTree") is not None:
        kind = "racial"
    else:
        kind = "class"
    if kind == "class" and any(r.startswith("Race ") for r in reqs):
        kind = "racial"
    return kind


def _level_req(r):
    return (txt(r, "Item"), int(txt(r, "Value", "0") or 0))


def _enh_req(r):
    return tuple(([i.text for i in r.findall("Item") if i.text] + [None])[:2])


def _item_requirement_groups(item_reqs):
    """(class_min, enh_reqs, exclusive) d'une entrée d'arbre ; chaque groupe = alternatives."""
    class_min = []   # liste de groupes : il suffit qu'une alternative d'un groupe soit remplie
    enh_reqs = []    # idem, alternatives (nom interne, choix éventuel)
    exclusive = []
    if item_reqs is not None:
        level_req = _level_req
        enh_req = _enh_req
        for r in item_reqs.findall("Requirement"):
            if txt(r, "Type") in ("ClassMinLevel", "BaseClassMinLevel", "Class", "BaseClass") and txt(r, "Value"):
                class_min.append([level_req(r)])
            if txt(r, "Type") == "Enhancement":
                enh_reqs.append([enh_req(r)])
            if txt(r, "Type") == "Exclusive":
                exclusive += [i.text for i in r.findall("Item")[1:] if i.text]
        for group in item_reqs.findall("RequiresOneOf"):
            reqs_g = group.findall("Requirement")
            alts = [level_req(r) for r in reqs_g
                    if txt(r, "Type") in ("ClassMinLevel", "BaseClassMinLevel", "BaseClass", "Class")]
            if alts and len(alts) == len(reqs_g):
                class_min.append(alts)
            enh_alts = [enh_req(r) for r in reqs_g if txt(r, "Type") == "Enhancement"]
            if enh_alts and len(enh_alts) == len(reqs_g):
                enh_reqs.append(enh_alts)
    return class_min, enh_reqs, exclusive


def _item_selections(it):
    sels = []
    sel = it.find("Selector")
    if sel is not None:
        for s in sel.findall("EnhancementSelection"):
            sreq = s.find("Requirements")
            sels.append({"name": txt(s, "Name"), "costs": costs(s) if s.find("CostPerRank") is not None else None,
                         "reqs": reqs_to_text(sreq),
                         "exclusive": _item_requirement_groups(sreq)[2],
                         "feat_reqs": [txt(r, "Item") for r in (sreq.findall("Requirement") if sreq is not None else [])
                                       if txt(r, "Type") == "Feat"]})
    return sels


def _tree_item(it):
    item_reqs = it.find("Requirements")
    class_min, enh_reqs, exclusive = _item_requirement_groups(item_reqs)
    sels = _item_selections(it)
    return {
        "name": txt(it, "Name"), "short": short(txt(it, "Name")),
        "internal": txt(it, "InternalName"),
        "x": int(txt(it, "XPosition", "0") or 0), "tier": int(txt(it, "YPosition", "0") or 0),
        "costs": costs(it), "ranks": int(txt(it, "Ranks", "1") or 1),
        "min_spent": int(txt(it, "MinSpent", "0") or 0),
        "reqs": reqs_to_text(item_reqs), "class_min": class_min, "enh_reqs": enh_reqs,
        "feat_reqs": [txt(r, "Item") for r in (item_reqs.findall("Requirement") if item_reqs is not None else [])
                      if txt(r, "Type") == "Feat"],
        "exclusive": exclusive,
        "selections": sels,
        "description": txt(it, "Description"),
    }


@lru_cache(maxsize=None)
def trees():
    out = []
    for f in sorted((DF / "EnhancementTrees").glob("*.xml")):
        try:
            root = parse_xml(f)
        except ET.ParseError as e:
            print(f"(XML illisible ignoré : {f.name} : {e})", file=sys.stderr)
            continue
        for t in root.iter("EnhancementTree"):
            name = txt(t, "Name").strip()
            reqs = reqs_to_text(t.find("Requirements"))
            kind = _tree_kind(t, reqs)
            items = [_tree_item(it) for it in t.findall("EnhancementTreeItem")]
            out.append({"name": name, "file": f.name, "kind": kind, "reqs": reqs, "items": items,
                        "legacy": "Legacy" in f.name or " V1" in name})
    return out


@lru_cache(maxsize=None)
def internal_names():
    """nom interne -> (arbre, nom affiché) pour toutes les entrées d'arbre."""
    return {i["internal"]: (t["name"], i["short"]) for t in trees() for i in t["items"] if i["internal"]}


def _feat_need_groups(req, direct):
    """Prérequis de dons : groupes « un parmi » (liste de listes de noms de dons)."""
    return [[txt(r, "Item") for r in g.findall("Requirement") if txt(r, "Type") == "Feat"]
            for g in (req.findall("RequiresOneOf") if req is not None else [])
            if all(txt(r, "Type") == "Feat" for r in g.findall("Requirement"))]


def _feat_entry(ft, name, source_name):
    req = ft.find("Requirements")
    direct = req.findall("Requirement") if req is not None else []
    return {
        "name": name, "source": source_name,
        "groups": [g.text for g in ft.findall("Group") if g.text],
        "acquire": txt(ft, "Acquire"),
        "max_times": int(txt(ft, "MaxTimesAcquire", "1") or 1),
        "reqs": reqs_to_text(req),
        "none_of": [txt(r, "Item") for n in ft.iter("RequiresNoneOf") for r in n.findall("Requirement")
                    if txt(r, "Type") == "Feat"],
        # prérequis directs (tous obligatoires) et groupes "un parmi"
        "need_feats": [txt(r, "Item") for r in direct if txt(r, "Type") == "Feat"],
        "need_any_feats": _feat_need_groups(req, direct),
        "need_level": max([int(txt(r, "Value", "0") or 0) for r in direct if txt(r, "Type") == "Level"] or [0]),
        "need_race": [i.text for r in direct if txt(r, "Type") == "Race" for i in r.findall("Item") if i.text],
        "need_ability": [(txt(r, "Item"), int(txt(r, "Value", "0") or 0)) for r in direct if txt(r, "Type") == "Ability"],
        "need_bab": max([int(txt(r, "Value", "0") or 0) for r in direct if txt(r, "Type") == "BAB"] or [0]),
        "description": txt(ft, "Description"),
    }


@lru_cache(maxsize=None)
def feats():
    out = {}
    sources = [DF / "Feats.xml"] + sorted((DF / "Classes").glob("*.xml")) + sorted((DF / "Races").glob("*.xml"))
    for f in sources:
        try:
            root = parse_xml(f)
        except ET.ParseError:
            continue
        for ft in root.iter("Feat"):
            name = txt(ft, "Name")
            if not name or name in out:
                continue
            out[name] = _feat_entry(ft, name, f.name)
    return out


@lru_cache(maxsize=None)
def classes():
    out = {}
    for f in sorted((DF / "Classes").glob("*.class.xml")):
        try:
            c = parse_xml(f)
        except ET.ParseError:
            continue
        c = c if c.tag == "Class" else c.find("Class")
        if c is None:
            continue
        name = txt(c, "Name")
        out[name] = {
            "name": name, "file": f.name,
            "alignments": [a.text.strip() for a in c.findall("Alignment") if a.text],
            "base_class": txt(c, "BaseClass"),
            "hit_points": txt(c, "HitPoints"), "skill_points": txt(c, "SkillPoints"),
            "casting_stat": txt(c, "CastingStat"),
            "bab": txt(c, "BAB"),
            "saves": {s: txt(c, s) for s in ("Fortitude", "Reflex", "Will")},
            "auto_feats": {txt(a, "Level"): [x.text for x in a.findall("Feats") if x.text] for a in c.findall("AutomaticFeats")},
            "feat_slots": [(txt(s, "Level"), txt(s, "FeatType")) for s in c.findall("FeatSlot")],
            "class_skills": [s.text for s in c.findall("ClassSkill") if s.text],
        }
    return out


@lru_cache(maxsize=None)
def races():
    out = {}
    for f in sorted((DF / "Races").glob("*.race.xml")):
        try:
            r = parse_xml(f)
        except ET.ParseError:
            continue
        r = r if r.tag == "Race" else r.find("Race")
        if r is not None:
            out[txt(r, "Name")] = {"name": txt(r, "Name"), "file": f.name, "xml": r}
    return out


@lru_cache(maxsize=None)
def item_names():
    return {p.stem: p for p in (DF / "Items").glob("*.item")}


@lru_cache(maxsize=None)
def augments():
    out = {}
    for f in sorted((DF / "Augments").glob("*.xml")):
        try:
            root = parse_xml(f)
        except ET.ParseError:
            continue
        for a in root.iter("Augment"):
            name = txt(a, "Name")
            if name:
                out.setdefault(name, {"name": name, "file": f.name, "slots": [t.text for t in a.findall("Type") if t.text],
                                      "levels": txt(a, "Levels"), "values": txt(a, "LevelValue"),
                                      "description": txt(a, "Description")})
    return out


@lru_cache(maxsize=None)
def spells():
    out = {}
    try:
        root = parse_xml(DF / "Spells.xml")
    except (ET.ParseError, FileNotFoundError):
        return out
    for s in root.iter("Spell"):
        name = txt(s, "Name")
        if name:
            out[name] = {
                "name": name, "school": txt(s, "School"), "description": txt(s, "Description"),
                "metamagic": [m for m in ("Empower", "EmpowerHealing", "Enlarge", "Extend", "Heighten", "Intensify",
                                          "Maximize", "Quicken") if s.find(m) is not None],
                "max_cl": txt(s, "MaxCasterLevel"),
                "damage": sorted({txt(d, "Damage") for d in s.findall("SpellDamage") if txt(d, "Damage")}),
            }
    # niveau, coût et plafond de caster level propres à chaque classe
    for f in sorted((DF / "Classes").glob("*.class.xml")):
        try:
            c = parse_xml(f)
        except ET.ParseError:
            continue
        cname = txt(c if c.tag == "Class" else c.find("Class"), "Name")
        for cs in c.iter("ClassSpell"):
            sp = out.setdefault(txt(cs, "Name"), {"name": txt(cs, "Name"), "school": "", "description": "",
                                                  "metamagic": [], "max_cl": "", "damage": []})
            sp.setdefault("classes", []).append(
                {"class": cname, "level": txt(cs, "Level"), "cost": txt(cs, "Cost"), "max_cl": txt(cs, "MaxCasterLevel")})
    return out


# --------------------------------------------------------------------------- Recherche

def best(name, choices, n=5, cutoff=0.6):
    by_key = {}
    for c in choices:
        by_key.setdefault(key(c), c)
    if key(name) in by_key:
        return [by_key[key(name)]]
    sub = [c for c in choices if key(name) and key(name) in key(c)]
    if sub:
        return sorted(sub, key=len)[:n]
    hits = difflib.get_close_matches(key(name), list(by_key), n=n, cutoff=cutoff)
    return [by_key[h] for h in hits]


def find_tree(name):
    names = [t["name"] for t in trees()]
    hit = best(name, names, n=1)
    if not hit:
        return None
    cands = [t for t in trees() if t["name"] == hit[0]]
    return next((t for t in cands if not t["legacy"]), cands[0])


def cmd_find(args):
    q = " ".join(args.query)
    found = False
    for label, choices in [
        ("Arbres", [f"{t['name']} ({t['kind']})" for t in trees()]),
        ("Classes", list(classes())),
        ("Races", list(races())),
        ("Feats", list(feats())),
        ("Enhancements", [f"{i['name']}  [{t['name']}, tier {i['tier']}]" for t in trees() for i in t["items"]]),
        ("Choix d'enhancement", [f"{s['name']}  [{t['name']} > {i['short']}, tier {i['tier']}]"
                                 for t in trees() for i in t["items"] for s in i["selections"]]),
        ("Sorts", list(spells())),
        ("Augments", list(augments())),
        ("Objets", list(item_names())),
    ]:
        hits = best(q, choices, n=args.limit, cutoff=0.75)
        if hits:
            found = True
            print(f"## {label}")
            for h in hits:
                print(f"  - {h}")
    if not found:
        print("Aucun résultat : ce nom n'existe probablement pas dans les données DDO Builder.")


def fmt_item(i, full=False):
    cost = "/".join(map(str, i["costs"]))
    line = f"  - {i['short']} : {i['ranks']} rang(s), {cost} AP/rang, après {i['min_spent']} AP dans l'arbre"
    if i["class_min"]:
        line += " ; " + ", ".join(" ou ".join(f"{c} niv. {lvl}" for c, lvl in g) for g in i["class_min"])
    if i["selections"]:
        line += " ; choix : " + " | ".join(
            s["name"] + (f" ({'/'.join(map(str, s['costs']))} AP)" if s["costs"] and s["costs"] != i["costs"] else "")
            for s in i["selections"])
    names = internal_names()
    chains = [" ou ".join(names.get(n, (None, n))[1] + (f" > {c}" if c else "") for n, c in g) for g in i["enh_reqs"]]
    # les prérequis d'enhancement autres que le core précédent sont des chaînes à respecter
    chains = [c for c in chains if c]
    if chains:
        line += " ; exige : " + ", ".join(chains)
    if full:
        other = [r for r in i["reqs"] if not r.startswith(("Enhancement ", "ClassMinLevel", "Class ", "un parmi (Enhancement"))]
        line += " ; autres prérequis : " + ("; ".join(other) if other else "aucun")
        if i["description"]:
            line += "\n      " + re.sub(r"\s+", " ", i["description"])[:400]
    return line


def cmd_tree(args):
    t = find_tree(" ".join(args.query))
    if not t:
        sys.exit("Arbre inconnu. Essaie `python ddodata.py find <nom>`.")
    print(f"# {t['name']}  ({t['kind']}, {t['file']})")
    if t["reqs"]:
        print("Accès :", "; ".join(t["reqs"]))
    if args.grid:
        # Même disposition que l'écran du jeu (et que les captures des guides) : Tier 5 en haut, cores en bas.
        width = 22
        for tier in range(5, -1, -1):
            row = {i["x"]: i for i in t["items"] if i["tier"] == tier}
            if not row:
                continue
            cells = []
            for x in range(0, 6):
                i = row.get(x)
                cells.append((f"{i['short'][:width - 6]} (/{i['ranks']})" if i else "").ljust(width))
            print(f"{'Cores ' if tier == 0 else f'Tier {tier}'} | " + "|".join(cells))
        return
    for tier in range(0, 6):
        items = sorted((i for i in t["items"] if i["tier"] == tier), key=lambda i: i["x"])
        if items:
            print(f"\n## {'Cores' if tier == 0 else f'Tier {tier}'}")
            for i in items:
                print(fmt_item(i, args.full))


def cmd_feat(args):
    hit = best(" ".join(args.query), list(feats()), n=8)
    if not hit:
        sys.exit("Feat inconnu.")
    if len(hit) > 1 and key(hit[0]) != key(" ".join(args.query)):
        print("Correspondances :", " | ".join(hit), "\n")
    f = feats()[hit[0]]
    print(f"# {f['name']}  ({f['source']})")
    print("Groupes :", ", ".join(f["groups"]) or "-", "| Acquisition :", f["acquire"] or "-")
    print("Prérequis :", "; ".join(f["reqs"]) or "aucun")
    print(re.sub(r"\s+", " ", f["description"]))


def cmd_class(args):
    hit = best(" ".join(args.query), list(classes()), n=1)
    if not hit:
        sys.exit("Classe inconnue.")
    c = classes()[hit[0]]
    print(f"# {c['name']}  ({c['file']})")
    if c["base_class"]:
        print("Archétype de :", c["base_class"])
    print("Alignements :", ", ".join(c["alignments"]))
    print(f"PV/niveau : {c['hit_points']} | Compétences/niveau : {c['skill_points']} | Stat de lancement : {c['casting_stat'] or '-'}")
    print("BAB :", c["bab"])
    print("Compétences de classe :", ", ".join(c["class_skills"]) or "-",
          "(hors classe : 2 points par rang, rang max réduit de moitié)")
    print("Slots de feats spéciaux :", ", ".join(f"niv. {l} {t}" for l, t in c["feat_slots"]) or "-")
    trees_c = [t["name"] for t in trees() if t["kind"] == "class" and any(c["name"] in r or (c["base_class"] and c["base_class"] in r) for r in t["reqs"])]
    print("Arbres de classe :", ", ".join(trees_c))
    print("Feats automatiques :")
    for lvl, fs in sorted(c["auto_feats"].items(), key=lambda x: int(x[0] or 0)):
        print(f"  {lvl}: {', '.join(fs)}")


def cmd_item(args):
    hit = best(" ".join(args.query), list(item_names()), n=8)
    if not hit:
        sys.exit("Objet inconnu.")
    if len(hit) > 1:
        print("Correspondances :", " | ".join(hit), "\n")
    root = parse_xml(item_names()[hit[0]])
    it = root.find("Item") if root.tag != "Item" else root
    print(f"# {txt(it, 'Name')}")
    print("Niveau min :", txt(it, "MinLevel"), "| Emplacement :", ", ".join(c.tag for s in it.findall("EquipmentSlot") for c in s))
    print("Origine :", txt(it, "DropLocation") or "-")
    for b in it.findall("Buff"):
        vals = " ".join(x for x in [txt(b, "Value1"), txt(b, "BonusType"), txt(b, "Item")] if x)
        print(f"  - {txt(b, 'Type')} {vals}".rstrip())
    for s in it.findall("SetBonus"):
        print("  Set :", s.text)
    augs = [txt(a, "Type") for a in it.findall("ItemAugment")]
    if augs:
        print("  Augments :", ", ".join(augs))


def cmd_spell(args):
    hit = best(" ".join(args.query), list(spells()), n=8)
    if not hit:
        sys.exit("Sort inconnu.")
    if len(hit) > 1 and key(hit[0]) != key(" ".join(args.query)):
        print("Correspondances :", " | ".join(hit), "\n")
    s = spells()[hit[0]]
    print(f"# {s['name']}  ({s['school'] or 'école ?'})")
    print("Métamagies acceptées :", ", ".join(s["metamagic"]) or "aucune")
    print("Caster level max (sort) :", s["max_cl"] or "-", "| Dégâts :", ", ".join(s["damage"]) or "-")
    for c in s.get("classes", []):
        print(f"  {c['class']} : niveau de sort {c['level']}, coût {c['cost'] or '?'} SP, caster level max {c['max_cl'] or '-'}")
    print(re.sub(r"\s+", " ", s["description"]))
    print("\nCoûts : données DDO Builder, à recouper avec les notes U81.4 (coûts réduits) si l'écart compte.")


def cmd_update(args):
    subprocess.run(["git", "-C", str(REPO), "pull", "--ff-only"], check=True)
    out = subprocess.run(["git", "-C", str(REPO), "log", "-1", "--format=%cd %s"], capture_output=True, text=True)
    print("Données DDO Builder :", out.stdout.strip())


# --------------------------------------------------------------------------- Vérification d'un build

ENTRY = re.compile(r"\{([^{}]+)\}(?:\s*:?\s*\{([^{}]+)\})?\s*(?:\((\d+)\))?")
PLAIN_ENTRY = re.compile(r"([A-Za-z][^,(){}:]*?)(?::\s*([^,(){}]+?))?\s*\((\d+)\)")
MARKER = re.compile(r"^\s*(cores?|tier\s*(\d))\s*:?", re.I)
COLON_HEADER = re.compile(r"^\s*([A-Za-z][^{}\[\]:()]{1,60}?)\s*:\s*$")


def parse_tree_text(text):
    """Formats ddobuildhub : '[Arbre]' ou 'Arbre:' en en-tête, puis 'Core: {A}(1), ...' / 'Tier 2: {B}{choix}(3)'.
    Les accolades sont parfois absentes ('Tier 1: A (1), B (3)')."""
    out, cur, tier = [], None, None
    for line in (text or "").splitlines():
        m = re.match(r"^\s*\[([^\]]+)\]", line)
        if not m and not MARKER.match(line):
            m = COLON_HEADER.match(line)
        if m:
            cur, tier = {"tree": m.group(1).strip(), "entries": []}, None
            out.append(cur)
            continue
        if cur is None:
            continue
        # Le marqueur de palier vaut pour sa ligne et les suivantes (il est parfois seul sur sa ligne).
        t = MARKER.match(line)
        if t:
            tier = int(t.group(2)) if t.group(2) else 0
            line = line[t.end():]
        found = ENTRY.findall(line) if "{" in line else PLAIN_ENTRY.findall(line)
        for name, choice, ranks in found:
            cur["entries"].append({"name": name.strip(), "choice": choice.strip() or None,
                                   "ranks": int(ranks) if ranks else 1, "tier": tier})
    return [b for b in out if b["entries"]]


def match_item_ex(tree, entry, used=()):
    """(élément, 'exact' | 'approché') ou (None, None). Le choix départage les homonymes ; parmi plusieurs
    éléments de même nom (ex. trois 'Efficient Metamagic'), on prend d'abord ceux pas encore utilisés."""
    pool = [i for i in tree["items"] if entry["tier"] is None or i["tier"] == entry["tier"]] or tree["items"]
    names = [entry["name"]]
    if entry["choice"]:
        names.append(f"{entry['name']}: {entry['choice']}")   # 'Action Boost: Sprint' découpé à tort
    for name in names:
        for cand_pool in (pool, tree["items"]):
            same = [i for i in cand_pool if key(name) in (key(i["short"]), key(i["name"]), key(i["internal"]))]
            if entry["choice"] and name == entry["name"]:
                same = [i for i in same if any(key(entry["choice"]) in (key(s["name"]), key(short(s["name"]))) for s in i["selections"])] or same
            # pas encore utilisés d'abord, puis l'élément de base d'une chaîne avant ceux qui en dépendent
            same.sort(key=lambda i: (i["internal"] in used, len(i["enh_reqs"])))
            if same:
                return same[0], "exact"
    names = {i["short"]: i for i in pool}
    hit = difflib.get_close_matches(entry["name"], list(names), n=1, cutoff=0.8)
    return (names[hit[0]], "approché") if hit else (None, None)


def match_item(tree, entry):
    return match_item_ex(tree, entry)[0]


def racial_ap_from_lives(lives):
    merged = {}
    for r, n in (lives or {}).items():      # Elf and Wood Elf share one feat: their lives add up
        r = "Elf" if r == "Wood Elf" else r
        merged[r] = merged.get(r, 0) + n
    return len([r for r, n in merged.items() if n >= 3 and r in NON_ICONIC])


def load_build_input(arg):
    p = Path(arg)
    if p.exists():
        return parse_build_file(p.read_text(encoding="utf-8"))
    files = list(BUILDS.glob(f"{arg}*.json")) if re.fullmatch(r"[0-9a-f-]{4,36}", arg) else []
    m = re.search(r"[0-9a-f]{8}-[0-9a-f-]{27}", arg)
    if m:
        files = list(BUILDS.glob(f"{m.group(0)}.json"))
    if len(files) != 1:
        sys.exit("Build introuvable : donne un fichier build.txt ou un id ddobuildhub indexé.")
    b = json.loads(files[0].read_text(encoding="utf-8"))
    req = b.get("unique_requirements") if isinstance(b.get("unique_requirements"), dict) else {}
    lives = (b.get("past_lives") or {}).get("race") or {} if isinstance(b.get("past_lives"), dict) else {}
    racial_pl = racial_ap_from_lives(lives)
    return {
        "name": b["name"], "source": b["url"], "race": b.get("race"), "alignment": b.get("alignment"),
        "split": {c["class"]: c["level"] for c in b.get("class_split") or []},
        "racial_ap": racial_pl + min(req.get("racialAP", 0), MAX_RACIAL_TOME_AP),
        "racial_detail": f"{racial_pl} par vies raciales + {req.get('racialAP', 0)} par tomes",
        "universal_ap": req.get("universalAP", 0),
        "destiny_bonus": req.get("destinyPoints"),
        "point_buy": None, "base_stats": None,
        "feats_text": b.get("feats_text") or "", "enh": b.get("enhancements_text") or "",
        "eds": b.get("epic_destinies_text") or "",
    }


POINT_COST = {8: 0, 9: 1, 10: 2, 11: 3, 12: 4, 13: 5, 14: 6, 15: 8, 16: 10, 17: 13, 18: 16}


def _creation_stats(text, head):
    """(point buy, caractéristiques de création) d'un build.txt : en-têtes et alias de buildmodel (late import)."""
    try:
        from ddoengine import buildmodel as bm            # late: ddodata stays usable without the engine
    except ImportError:
        bm = None
    pb_text = head.get("point buy", "")
    stats_text = head.get("base stats") or head.get("stats (base)") or ""
    if bm:
        found = {}
        for line in re.split(r"(?m)^\s*##", text)[0].splitlines():     # en-têtes seulement, avant la première section
            h = bm._header(line)
            if h and h[0] in ("point_buy", "base_stats"):
                found.setdefault(*h)
        pb_text, stats_text = found.get("point_buy", pb_text), found.get("base_stats", stats_text)
    m = re.match(r"\s*(\d+)", pb_text)
    pb = int(m.group(1)) if m else None
    if bm:
        stats = bm.parse_base_stats(stats_text) or bm.parse_base_stats(pb_text)
        stats = {k[:3].lower(): v for k, v in stats.items()} if stats else {}
    else:
        stats = {k: int(v) for k, v in re.findall(r"\b(str|dex|con|int|wis|cha)\w*\s*(\d+)", (stats_text or pb_text).lower())}
    return pb, stats or None


def parse_build_file(text):
    """Format build.txt : en-têtes 'Clé: valeur' puis sections '## Feats', '## Enhancements', '## Destinies'."""
    head, sections, cur = {}, {"feats": [], "enhancements": [], "destinies": []}, None
    for line in text.splitlines():
        s = re.match(r"^\s*##\s*(feats|enhancements|destinies|epic destinies)", line, re.I)
        if s:
            cur = "destinies" if "destin" in s.group(1).lower() else s.group(1).lower()
            continue
        if cur:
            sections[cur].append(line)
        else:
            m = re.match(r"^\s*([A-Za-zéè ()]+?)\s*:\s*(.+)$", line)
            if m:
                head[m.group(1).strip().lower()] = m.group(2).strip()
    split = {}
    for part in re.split(r"[/,]", head.get("classes", "")):
        m = re.match(r"\s*(\d+)\s+(.+?)\s*$", part)
        if m:
            split[m.group(2)] = int(m.group(1))
    point_buy, base_stats = _creation_stats(text, head)
    return {
        "name": head.get("name", "build"), "source": "fichier", "race": head.get("race"),
        "alignment": head.get("alignment"), "split": split,
        "racial_ap": int(head.get("racial ap", 0) or 0), "racial_detail": "déclaré",
        "universal_ap": int(head.get("universal ap", 0) or 0),
        "destiny_bonus": int(head["destiny points bonus"]) if head.get("destiny points bonus") else None,
        "point_buy": point_buy, "base_stats": base_stats,
        "feats_text": "\n".join(sections["feats"]), "enh": "\n".join(sections["enhancements"]),
        "eds": "\n".join(sections["destinies"]),
    }


def feats_by_level(text):
    """[(niveau ou None, nom)] : '1 | {A}, {B}' ou 'level 1 (Bard): {A}'."""
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"^\s*(?:lvl|level|niv(?:eau)?)?\.?\s*(\d{1,2})\b", line, re.I)
        lvl = int(m.group(1)) if m else None
        out += [(lvl, f.strip()) for f in re.findall(r"\{([^{}]+)\}", line)]
    return out


def auto_feats_for(b):
    """Feats accordés automatiquement par les classes du split et la race (ne prennent pas de slot)."""
    got = set()
    for cname in b["split"]:
        hit = best(cname, list(classes()), n=1)
        if hit:
            for fs in classes()[hit[0]]["auto_feats"].values():
                got |= {key(f) for f in fs}
    hit = best(b.get("race") or "", list(races()), n=1) if b.get("race") else None
    if hit:
        for a in races()[hit[0]]["xml"].iter("Feats"):
            if a.text:
                got.add(key(a.text))
    return got


def _taken_feats(b, known, warns):
    """Dons listés dans le build, rapprochés des noms canoniques : liste de (niveau, nom)."""
    taken = []   # (niveau, nom canonique)
    for lvl, fname in feats_by_level(b["feats_text"]):
        hit = best(fname, list(known), n=3, cutoff=0.85)
        if not hit or key(hit[0]) != key(fname):
            close = f" (proche : {', '.join(hit)})" if hit else ""
            warns.append(f"Feat introuvable dans DDO Builder : {fname}{close}")
        else:
            taken.append((lvl, hit[0]))
    return taken


def _race_words_in(need, race):
    """True si les mots entiers de la race exigée figurent, contigus, dans ceux de la race du build (sous-race ok, 'Elf' != 'Half-Elf')."""
    n, r = [key(w) for w in str(need).split()], [key(w) for w in str(race).split()]
    return bool(n) and any(r[i:i + len(n)] == n for i in range(len(r) - len(n) + 1))


def _check_feat_prereqs(b, lvl, n, f, names, auto, first_level, errors, warns):
    """Incompatibilités, niveau, race et dons prérequis d'un don pris."""
    clash = [x for x in f["none_of"] if x in names and x != n]
    if clash:
        errors.append(f"{n} est incompatible avec {', '.join(clash)}.")
    if lvl is not None and f["need_level"] and lvl < f["need_level"]:
        errors.append(f"{n} pris au niveau {lvl} : niveau {f['need_level']} requis.")
    if f["need_race"] and b.get("race") and not any(_race_words_in(r, b["race"]) for r in f["need_race"]):
        errors.append(f"{n} est réservé à la race {' / '.join(f['need_race'])} (build : {b['race']}).")
    for need in f["need_feats"]:
        if key(need) in auto or need.startswith("Past Life"):
            continue   # les past lives ne sont pas des feats à prendre
        if need not in names:
            warns.append(f"{n} exige {need}, absent des feats listés (sauf s'il est accordé par une classe, "
                         f"un enhancement ou une past life).")
        elif lvl is not None and first_level.get(need, 0) > lvl:
            errors.append(f"{n} pris au niveau {lvl} avant son prérequis {need} (niveau {first_level[need]}).")
    for group in f["need_any_feats"]:
        group = [g for g in group if not g.startswith("Past Life")]
        if group and not any(g in names or key(g) in auto for g in group):
            warns.append(f"{n} exige l'un de : {', '.join(group)} (aucun listé).")


def check_feats(b, errors, warns):
    known = feats()
    taken = _taken_feats(b, known, warns)
    names = [n for _, n in taken]
    auto = auto_feats_for(b)
    first_level = {}
    for lvl, n in taken:
        if lvl is not None:
            first_level[n] = min(first_level.get(n, 99), lvl)
    for n in sorted({n for n in names if names.count(n) > known[n]["max_times"]}):
        errors.append(f"{n} apparaît {names.count(n)} fois dans les feats pour {known[n]['max_times']} au plus.")
    for lvl, n in taken:
        _check_feat_prereqs(b, lvl, n, known[n], names, auto, first_level, errors, warns)


def check_point_buy(b, errors, warns):
    if not b.get("base_stats"):
        return
    stats = b["base_stats"]
    bad = [f"{k.upper()} {v}" for k, v in stats.items() if v not in POINT_COST]
    if bad:
        errors.append(f"Caractéristiques de départ hors de 8-18 (avant bonus racial) : {', '.join(bad)}.")
        return
    cost = sum(POINT_COST[v] for v in stats.values())
    budget = b.get("point_buy")
    if budget and cost > budget:
        errors.append(f"Caractéristiques de départ : {cost} points dépensés pour un point buy de {budget}.")
    elif budget and cost < budget:
        warns.append(f"Caractéristiques de départ : {cost} points sur {budget}, {budget - cost} non dépensés.")


def _check_classes(b, errors, warns):
    """Classes du split : existence, niveaux, alignement, archétypes. Renvoie (class_lv, split_classes)."""
    total_lvl = sum(b["split"].values())
    if b["split"] and total_lvl != 20:
        warns.append(f"Le split héroïque totalise {total_lvl} niveaux (20 attendus).")
    if len(b["split"]) > 3:
        errors.append(f"{len(b['split'])} classes : maximum 3.")
    class_lv, split_classes = {}, set()
    for cname, lvl in b["split"].items():
        hit = best(cname, list(classes()), n=1)
        if not hit:
            errors.append(f"Classe inconnue : {cname}")
            continue
        c = classes()[hit[0]]
        class_lv[c["name"]] = class_lv.get(c["name"], 0) + lvl
        split_classes.add(c["name"])
        if c["base_class"]:
            class_lv[c["base_class"]] = class_lv.get(c["base_class"], 0) + lvl  # pour les prérequis BaseClass
        if c["base_class"] and any(key(c["base_class"]) == key(o) for o in b["split"]):
            errors.append(f"{c['name']} est un archétype de {c['base_class']} : les deux ne se cumulent pas.")
        al = [a for a in c["alignments"] if a != "Any"]
        if b["alignment"] and al and not any(key(a) == key(b["alignment"]) for a in al):
            errors.append(f"Alignement {b['alignment']} interdit pour {c['name']} (autorisés : {', '.join(c['alignments'])}).")
    return class_lv, split_classes


class _TreeScan:
    """Cumuls de la lecture des arbres (AP dépensés, éléments pris, tiers 5, choix exclusifs, lignes du rapport)."""

    def __init__(self):
        self.used_trees = {"class": set(), "universal": set(), "racial": set(), "destiny": set()}
        self.spent = {"class": 0, "racial": 0, "universal": 0, "destiny": 0, "reaper": 0}
        self.tier5, self.destiny_tier5, self.report, self.taken_items = [], [], [], []
        self.exclusive_seen = {}


def _check_tree_entry(t, e, legacy, used, errors, warns):
    """Vérifie une ligne d'arbre. Renvoie (élément trouvé ou None, AP, choix retenu, lecture incertaine)."""
    uncertain = False
    it, how = match_item_ex(t, e, used)
    if it:
        if e["choice"] and key(f"{e['name']}: {e['choice']}") in (key(it["short"]), key(it["name"])):
            e = dict(e, choice=None)   # le « choix » faisait partie du nom
        used.add(it["internal"])
    if not it:
        uncertain = True
        old = next((x for x in legacy if match_item(x, e)), None)
        where = f" (tier {e['tier']})" if e["tier"] is not None else ""
        if old:
            warns.append(f"[{t['name']}] {e['name']} n'existe que dans l'ancienne version de l'arbre "
                         f"({old['name'].strip()}) : build antérieur à la refonte.")
        else:
            errors.append(f"[{t['name']}] élément inconnu : {e['name']}{where}")
        return None, 0, None, uncertain
    if how == "approché":
        warns.append(f"[{t['name']}] « {e['name']} » lu comme « {it['short']} » (nom approché) : "
                     f"corrige l'orthographe ou vérifie le choix.")
    if e["ranks"] > it["ranks"]:
        uncertain = True
        hint = " ; typique d'un build antérieur à U81.4 (actives ramenées à 1 rang)" if it["ranks"] == 1 else ""
        warns.append(f"[{t['name']}] {it['short']} : {e['ranks']} rangs indiqués, {it['ranks']} max "
                     f"selon DDO Builder (compté {it['ranks']}){hint}.")
    cost_list = it["costs"]
    if e["choice"] and it["selections"]:
        sel = next((s for s in it["selections"] if key(e["choice"]) in (key(s["name"]), key(short(s["name"])))), None)
        if sel and sel["costs"]:
            cost_list = sel["costs"]
        if not sel:
            warns.append(f"[{t['name']}] {it['short']} : choix « {e['choice']} » introuvable "
                         f"(options : {', '.join(s['name'] for s in it['selections'])}).")
    ap = ap_for(cost_list, min(e["ranks"], it["ranks"]))
    return it, ap, e["choice"], uncertain


def _chosen_selection(it, choice):
    """Sélection d'un élément correspondant au choix du build, ou None."""
    if not choice:
        return None
    return next((s for s in it["selections"] if key(choice) in (key(s["name"]), key(short(s["name"])))), None)


def _check_taken_item(t, it, class_lv, scan, errors, choice=None):
    """Prérequis de classe, choix exclusifs et tiers 5 d'un élément pris."""
    for group in it["class_min"]:
        if t["kind"] == "class" and not any(class_lv.get(c, 0) >= lvl for c, lvl in group):
            need = " ou ".join(f"{c} niveau {lvl}" for c, lvl in group)
            have = ", ".join(f"{c} {class_lv.get(c, 0)}" for c, _ in group)
            errors.append(f"[{t['name']}] {it['short']} demande {need} (build : {have}).")
    for group in it["exclusive"]:
        scan.exclusive_seen.setdefault(group, []).append(f"{t['name']}: {it['short']}")
    sel = _chosen_selection(it, choice)   # groupes déclarés sur la sélection (ex. « Destiny Evocation »)
    for group in (sel or {}).get("exclusive", ()):
        scan.exclusive_seen.setdefault(group, []).append(f"{t['name']}: {it['short']} > {sel['name']}")
    if it["tier"] == 5 and t["kind"] in ("class", "racial", "universal"):
        scan.tier5.append(t["name"])
    if it["tier"] == 5 and t["kind"] == "destiny":
        scan.destiny_tier5.append(t["name"])


def _check_min_spent(t, rows, uncertain, errors, warns):
    # Seuils : un élément qui exige M AP ne peut être payé qu'avec les éléments de seuil inférieur.
    short_of = []
    for it, ap in rows:
        if it["min_spent"]:
            before = sum(a for i2, a in rows if i2["min_spent"] < it["min_spent"])
            if before < it["min_spent"]:
                short_of.append((it, before))
    if short_of and not uncertain:
        for it, before in short_of:
            errors.append(f"[{t['name']}] {it['short']} exige {it['min_spent']} AP déjà dépensés dans l'arbre ; "
                          f"les éléments achetables avant lui n'en totalisent que {before}.")
    elif short_of:
        # Rangs plafonnés ou noms non reconnus : le total est sous-estimé, un seul avertissement par arbre.
        listed = ", ".join(f"{it['short']} ({before}/{it['min_spent']})" for it, before in short_of)
        warns.append(f"[{t['name']}] seuils non atteints une fois les rangs plafonnés ou les noms inconnus "
                     f"retirés : {listed}. À recompter avec les coûts actuels.")


def _check_racial_tree(race, t, scan, errors):
    """Un arbre racial exige la race du build ; un seul arbre racial par build (legal : MAX_RACIAL_TREES)."""
    needed = [c.strip() for c in re.findall(r"(?<!\w)Race ([^;()]+)", " ".join(t["reqs"]))]
    if needed and race and not any(_race_words_in(r, race) for r in needed):
        errors.append(f"[{t['name']}] arbre racial réservé à {' ou '.join(needed)} (build : {race}).")
    others = scan.used_trees["racial"] - {t["name"]}
    if others:
        errors.append(f"[{t['name']}] second arbre racial ({', '.join(sorted(others))} déjà pris) : "
                      f"{MAX_RACIAL_TREES} au maximum.")


def _check_tree_block(block, kinds, class_lv, split_classes, scan, errors, warns, race=None):
    t = find_tree(block["tree"])
    if not t or key(t["name"]) != key(block["tree"]) and key(block["tree"]) not in key(t["name"]):
        guess = f" (proche : {t['name']})" if t else ""
        errors.append(f"Arbre inconnu : [{block['tree']}]{guess}")
        return
    if t["kind"] not in kinds:
        warns.append(f"[{t['name']}] est un arbre {t['kind']} rangé dans la mauvaise section.")
    needed = [c.strip() for c in re.findall(r"(?<!Base)Class ([^;()]+)", " ".join(t["reqs"]))]
    if t["kind"] == "class" and needed and class_lv and not any(c in split_classes for c in needed):
        errors.append(f"[{t['name']}] réservé à {' ou '.join(needed)} : aucune de ces classes dans le split "
                      f"(un archétype n'a pas accès à tous les arbres de sa classe de base).")
    if t["kind"] == "racial":
        _check_racial_tree(race, t, scan, errors)
    tree_ap, rows, uncertain = 0, [], False
    legacy = [x for x in trees() if x["legacy"] and key(t["name"]) in key(x["name"])]
    used = set()
    for e in block["entries"]:
        it, ap, choice, unsure = _check_tree_entry(t, e, legacy, used, errors, warns)
        if unsure:
            uncertain = True
        if not it:
            continue
        tree_ap += ap
        rows.append((it, ap))
        scan.taken_items.append((t, it, choice))
        _check_taken_item(t, it, class_lv, scan, errors, choice)
    _check_min_spent(t, rows, uncertain, errors, warns)
    scan.spent[t["kind"]] = scan.spent.get(t["kind"], 0) + tree_ap
    if t["kind"] in scan.used_trees and tree_ap:
        scan.used_trees[t["kind"]].add(t["name"])
    scan.report.append(f"  {t['name']} ({t['kind']}) : {tree_ap} AP")


def _check_trees(b, class_lv, split_classes, errors, warns):
    """Enhancements et destinées, section par section. Renvoie le _TreeScan rempli."""
    scan = _TreeScan()
    for section, kinds in ((b["enh"], ("class", "racial", "universal")), (b["eds"], ("destiny",))):
        blocks = parse_tree_text(section)
        if section.strip() and len(section.strip()) > 5 and not blocks:
            label = "Enhancements" if "class" in kinds else "Destinées"
            warns.append(f"{label} en texte libre, sans arbre lisible : non vérifiés.")
        for block in blocks:
            _check_tree_block(block, kinds, class_lv, split_classes, scan, errors, warns, b.get("race"))
    return scan


def _check_enh_chains(taken_items, errors):
    # Prérequis entre enhancements (chaînes), tous arbres confondus
    names = internal_names()
    have_internal = {it["internal"] for _, it, _ in taken_items}
    have_choice = {(it["internal"], key(c)) for _, it, c in taken_items if c}
    for t, it, _ in taken_items:
        for group in it["enh_reqs"]:
            ok = any(n in have_internal and (c is None or (n, key(c)) in have_choice or
                                             not any(i2 == n for i2, _ in have_choice))
                     for n, c in group)
            if not ok:
                need = " ou ".join(names.get(n, (None, n))[1] + (f" > {c}" if c else "") for n, c in group)
                errors.append(f"[{t['name']}] {it['short']} exige {need}, absent du build.")


def _check_enh_feat_reqs(b, taken_items, warns):
    # Feats exigés par un enhancement ou par le choix retenu (ex. Efficient Maximize -> Maximize Spell)
    build_feats = {key(f) for _, f in feats_by_level(b["feats_text"])} | auto_feats_for(b)
    if b["feats_text"].strip():
        for t, it, choice in taken_items:
            needs = list(it["feat_reqs"])
            sel = next((s for s in it["selections"] if choice and key(choice) in (key(s["name"]), key(short(s["name"])))), None)
            if sel:
                needs += sel["feat_reqs"]
            for need in needs:
                if key(need) not in build_feats and not need.endswith(" Tree") and "Favor" not in need:
                    label = it["short"] + (f" > {choice}" if sel else "")
                    warns.append(f"[{t['name']}] {label} exige le feat {need}, absent des feats listés "
                                 f"(et, s'il est pris plus tard, l'enhancement ne peut pas être acheté avant).")


def _check_heroic_budget(b, scan, universal, budget, errors, warns, notes):
    """Budget d'AP héroïques, tiers 5 et choix exclusifs. Renvoie le total héroïque dépensé."""
    spent = scan.spent
    tier5 = sorted(set(scan.tier5))
    if len(tier5) > 1:
        errors.append(f"Tier 5 pris dans plusieurs arbres : {', '.join(tier5)} (un seul autorisé).")
    for group, members in scan.exclusive_seen.items():
        if len(set(members)) > 1:
            errors.append(f"Choix exclusifs « {group} » cumulés : {', '.join(sorted(set(members)))}.")
    heroic = spent["class"] + spent["racial"] + spent["universal"]
    from_heroic = (spent["class"] + max(0, spent["universal"] - universal)
                   + max(0, spent["racial"] - b["racial_ap"]))
    if from_heroic > HEROIC_AP:
        errors.append(f"{heroic} AP dépensés : {from_heroic} doivent venir des {HEROIC_AP} AP héroïques "
                      f"(AP universels {universal} pour les arbres universels ; AP raciaux {b['racial_ap']} pour "
                      f"l'arbre racial, {b.get('racial_detail')}).")
    elif heroic < budget - 3:
        notes.append(f"{budget - heroic} AP non dépensés (budget {budget}).")
    if b["universal_ap"] > MAX_UNIVERSAL_AP:
        warns.append(f"{b['universal_ap']} AP universels déclarés : {MAX_UNIVERSAL_AP} tomes existent au maximum (U81).")
    n_trees = len(scan.used_trees["class"] | scan.used_trees["universal"])
    if n_trees > MAX_CLASS_UNIVERSAL_TREES:
        errors.append(f"{n_trees} arbres de classe/universels utilisés : {MAX_CLASS_UNIVERSAL_TREES} au maximum.")
    return heroic


def _check_destiny_budget(b, scan, errors, warns):
    """Destinées : 3 arbres au plus, Tier 5 dans un seul, budget de DP au niveau 36. Renvoie le budget de DP."""
    if len(scan.used_trees["destiny"]) > MAX_DESTINY_TREES:
        errors.append(f"{len(scan.used_trees['destiny'])} arbres de destinée : {MAX_DESTINY_TREES} au maximum en même temps.")
    if len(set(scan.destiny_tier5)) > 1:
        errors.append(f"Tier 5 de destinée pris dans plusieurs arbres : {', '.join(sorted(set(scan.destiny_tier5)))}.")
    dp = scan.spent["destiny"]
    dp_budget = min(DESTINY_DP_BASE + (b.get("destiny_bonus") or 0), DESTINY_DP_MAX)
    if dp > DESTINY_DP_MAX:
        errors.append(f"{dp} points de destinée dépensés : {DESTINY_DP_MAX} au maximum au niveau 36.")
    elif dp > dp_budget:
        warns.append(f"{dp} points de destinée pour {dp_budget} disponibles ({DESTINY_DP_BASE} de base au niveau 36 "
                     f"+ bonus déclaré {b.get('destiny_bonus') or 0} : tomes, Fate Points, Epic Completionist).")
    return dp_budget


def _print_check_report(b, scan, heroic, budget, universal, dp_budget, errors, warns, notes):
    print("\n## AP par arbre")
    print("\n".join(scan.report) or "  (aucun arbre lu)")
    print(f"  Total héroïque : {heroic} / {budget} ({HEROIC_AP} + {universal} universels + {b['racial_ap']} raciaux : "
          f"{b.get('racial_detail')})")
    print(f"  Destinées : {scan.spent['destiny']} / {dp_budget} DP ({DESTINY_DP_BASE} de base au niveau 36, "
          f"{DESTINY_DP_MAX} au maximum)")
    for title, items, mark in (("Erreurs", errors, "❌"), ("Avertissements", warns, "⚠️"), ("Notes", notes, "ℹ️")):
        print(f"\n## {title} ({len(items)})")
        for x in dict.fromkeys(items):
            print(f"  {mark} {x}")
    print("\nNon recompté : prérequis de caractéristiques et de BAB des feats, slots de feats par niveau, ordre de "
          "prise niveau par niveau, bonus de points de destinée, compétences. À confirmer dans DDO Builder.")


def cmd_check(args):
    if str(args.build).lower().endswith(".ddobuild"):
        # a DDO Builder file goes to the engine checker: the same answer as `python -m ddoengine.legal` and the report
        if args.racial_ap is not None or args.universal_ap is not None:
            sys.exit("--racial-ap / --universal-ap do not apply to a .DDOBuild file (it declares its own tomes and past lives). "
                     "Fix: drop the option, or edit the file's tomes in DDO Builder.")
        from ddoengine.legal import main as legal_main          # late: ddodata stays usable without the engine
        sys.exit(legal_main([args.build] + (["--gear"] if getattr(args, "gear", False) else [])))
    b = load_build_input(args.build)
    if args.racial_ap is not None:
        b["racial_ap"] = args.racial_ap
    if args.universal_ap is not None:
        b["universal_ap"] = args.universal_ap
    errors, warns, notes = [], [], []
    print(f"# Vérification : {b['name']}  ({b['source']})")
    print(f"Race : {b['race']} | Alignement : {b['alignment']} | Split : {b['split']}")

    class_lv, split_classes = _check_classes(b, errors, warns)
    check_point_buy(b, errors, warns)
    check_feats(b, errors, warns)

    # Enhancements et destinées
    universal = min(b["universal_ap"], MAX_UNIVERSAL_AP)
    budget = HEROIC_AP + universal + b["racial_ap"]   # AP universels : arbres universels ; raciaux : arbre racial
    scan = _check_trees(b, class_lv, split_classes, errors, warns)
    _check_enh_chains(scan.taken_items, errors)
    _check_enh_feat_reqs(b, scan.taken_items, warns)
    heroic = _check_heroic_budget(b, scan, universal, budget, errors, warns, notes)
    dp_budget = _check_destiny_budget(b, scan, errors, warns)
    gear_failed = _check_gear_section(args.build, errors, warns) if getattr(args, "gear", False) else False
    _print_check_report(b, scan, heroic, budget, universal, dp_budget, errors, warns, notes)
    if gear_failed:
        sys.exit(1)


def _check_gear_section(ref, errors, warns):
    """Opt-in (--gear): run ``legal.check_gear`` (with the filigree carrier rules) and add its findings to the report lists.
    Returns True when it found errors. Findings go at the head of the lists so no display cap can hide them."""
    from ddoengine import buildmodel, cache, legal            # late: ddodata stays usable without the engine
    D = cache.load()
    if str(ref).lower().endswith(".ddobuild"):
        from ddoengine import ddobuild_import
        build = ddobuild_import.load(ref, data=D)
    else:
        build = buildmodel.load(ref, data=D)
    res = legal.check_gear(build, None, legal.Access.audit(), D, filigrees=True)
    errors[:0] = [f"[équipement] {m}" for m in res["errors"]]     # first: the gear findings are what --gear asked for
    warns[:0] = [f"[équipement] {m}" for m in res["warnings"]]
    return bool(res["errors"])


def tree_entries(text):
    out, seen = {}, {}
    for block in parse_tree_text(text):
        for e in block["entries"]:
            label = e["name"] + (f" > {e['choice']}" if e["choice"] else "")
            base = (key(block["tree"]), key(e["name"]), key(e["choice"] or ""))
            n = seen[base] = seen.get(base, -1) + 1  # occurrence index: repeated entries stay distinct
            out[base + (n,)] = (block["tree"], label, e["ranks"])
    return out


def _diff_feats(a, b):
    fa = {key(f): f for f in re.findall(r"\{([^{}]+)\}", a["feats_text"])}
    fb = {key(f): f for f in re.findall(r"\{([^{}]+)\}", b["feats_text"])}
    print(f"\n## Feats : {len(fa.keys() & fb.keys())} communs")
    for k in sorted(fa.keys() - fb.keys()):
        print(f"  - {fa[k]}")
    for k in sorted(fb.keys() - fa.keys()):
        print(f"  + {fb[k]}")
    # Même feat, niveau différent : une copie doit aussi respecter les niveaux de prise.
    la = {key(f): lvl for lvl, f in feats_by_level(a["feats_text"]) if lvl is not None}
    lb = {key(f): lvl for lvl, f in feats_by_level(b["feats_text"]) if lvl is not None}
    moved = [(fa[k], la[k], lb[k]) for k in fa.keys() & fb.keys() if k in la and k in lb and la[k] != lb[k]]
    for name, x, y in sorted(moved, key=lambda m: m[1]):
        print(f"  ~ {name} : niveau {x} → {y}")


def _diff_tree(t, name, ea, eb):
    ka = {k for k in ea if k[0] == t}
    kb = {k for k in eb if k[0] == t}
    same = [k for k in ka & kb if ea[k][2] == eb[k][2]]
    changed = [k for k in ka & kb if ea[k][2] != eb[k][2]]
    if not kb:
        print(f"  [{name}] retiré ({len(ka)} éléments)")
        return
    if not ka:
        print(f"  [{name}] ajouté ({len(kb)} éléments)")
        return
    status = "identique" if len(same) == len(ka) == len(kb) else f"{len(same)} éléments identiques"
    print(f"  [{name}] {status}")
    for k in sorted(changed):
        print(f"    ~ {ea[k][1]} : {ea[k][2]} → {eb[k][2]} rang(s)")
    for k in sorted(ka - kb):
        print(f"    - {ea[k][1]}")
    for k in sorted(kb - ka):
        print(f"    + {eb[k][1]}")


def _diff_trees(title, ta, tb):
    ea, eb = tree_entries(ta), tree_entries(tb)
    trees_a = {k[0]: v[0] for k, v in ea.items()}
    trees_b = {k[0]: v[0] for k, v in eb.items()}
    print(f"\n## {title}")
    for t in sorted(trees_a.keys() | trees_b.keys()):
        _diff_tree(t, trees_a.get(t) or trees_b.get(t), ea, eb)


def cmd_diff(args):
    """Compare deux builds bloc par bloc, pour prouver ce qui est copié et ce qui change."""
    a, b = load_build_input(args.a), load_build_input(args.b)
    print(f"# Diff : {a['name']}  →  {b['name']}")
    print(f"  A : {a['source']}\n  B : {b['source']}")
    for label, va, vb in (("Race", a["race"], b["race"]), ("Alignement", a["alignment"], b["alignment"]),
                          ("Split", a["split"], b["split"])):
        print(f"{label} : {'identique' if va == vb else f'{va} → {vb}'}")

    _diff_feats(a, b)
    for title, ta, tb in (("Enhancements", a["enh"], b["enh"]), ("Destinées", a["eds"], b["eds"])):
        _diff_trees(title, ta, tb)


def cmd_provenance(args):
    """Pour chaque feat et chaque élément d'arbre d'un build, les builds sources qui le contiennent."""
    b = load_build_input(args.build)
    srcs = []
    for n, s in enumerate(args.sources, 1):
        sb = load_build_input(s)
        srcs.append({
            "label": f"S{n}", "name": sb["name"],
            "feats": {key(f) for _, f in feats_by_level(sb["feats_text"])},
            "entries": tree_entries(sb["enh"] + "\n" + sb["eds"]),
        })
    print(f"# Provenance : {b['name']}")
    for s in srcs:
        print(f"  {s['label']} = {s['name']}")
    total = covered = 0
    print("\n## Feats")
    for lvl, f in feats_by_level(b["feats_text"]):
        hits = [s["label"] for s in srcs if key(f) in s["feats"]]
        total += 1
        covered += bool(hits)
        print(f"  {'' if lvl is None else f'niv. {lvl} '}{f} : {', '.join(hits) or 'AUCUNE SOURCE (improvisé)'}")
    print("\n## Enhancements et destinées")
    for k, (tree, label, ranks) in tree_entries(b["enh"] + "\n" + b["eds"]).items():
        same = [s["label"] for s in srcs if k in s["entries"] and s["entries"][k][2] == ranks]
        other = [f"{s['label']} ({s['entries'][k][2]} rangs)" for s in srcs if k in s["entries"] and s["entries"][k][2] != ranks]
        total += 1
        covered += bool(same or other)
        found = ", ".join(same + other) or "AUCUNE SOURCE (improvisé)"
        print(f"  [{tree}] {label} ({ranks}) : {found}")
    print(f"\n{covered}/{total} éléments présents dans au moins une source ; les autres doivent être étiquetés "
          f"« Improvisé » avec une justification.")
    orphans = [f for _, f in feats_by_level(b["feats_text"]) if not any(key(f) in s["feats"] for s in srcs)]
    orphans += [label for k, (_, label, _) in tree_entries(b["enh"] + "\n" + b["eds"]).items()
                if not any(k in s["entries"] for s in srcs)]
    if orphans:
        print("Sans source : " + ", ".join(orphans))


def main():
    ap = argparse.ArgumentParser(description="Règles DDO (données DDO Builder)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("update"); s.set_defaults(func=cmd_update)
    s = sub.add_parser("find"); s.add_argument("query", nargs="+"); s.add_argument("--limit", type=int, default=6); s.set_defaults(func=cmd_find)
    s = sub.add_parser("tree"); s.add_argument("query", nargs="+"); s.add_argument("--full", action="store_true")
    s.add_argument("--grid", action="store_true", help="disposition de l'écran du jeu, pour lire une capture")
    s.set_defaults(func=cmd_tree)
    s = sub.add_parser("feat"); s.add_argument("query", nargs="+"); s.set_defaults(func=cmd_feat)
    s = sub.add_parser("class"); s.add_argument("query", nargs="+"); s.set_defaults(func=cmd_class)
    s = sub.add_parser("item"); s.add_argument("query", nargs="+"); s.set_defaults(func=cmd_item)
    s = sub.add_parser("check"); s.add_argument("build")
    s.add_argument("--racial-ap", type=int); s.add_argument("--universal-ap", type=int)
    s.add_argument("--gear", action="store_true", help="vérifie aussi l'équipement (2e Minor Artifact, filigranes sans porteur ...)")
    s.set_defaults(func=cmd_check)
    s = sub.add_parser("diff"); s.add_argument("a"); s.add_argument("b"); s.set_defaults(func=cmd_diff)
    s = sub.add_parser("provenance"); s.add_argument("build"); s.add_argument("sources", nargs="+")
    s.set_defaults(func=cmd_provenance)
    s = sub.add_parser("spell"); s.add_argument("query", nargs="+"); s.set_defaults(func=cmd_spell)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
