"""Modèle interne d'un build DDO (contrat §3) : loaders ddobuildhub et build.txt vers la dataclass ``Build``.

Chaque loader produit d'abord un *brouillon* (dict de champs bruts, sans résolution), puis ``_finish`` résout les
noms contre le cache (``ddoengine.cache.load()``) : classes, race, dons, arbres d'améliorations et de destinées,
vies passées. Tout ce qui ne se résout pas, tout ce qui est incohérent, va dans ``Build.warnings`` sous la forme
``"[catégorie] message"`` ; rien ne lève d'exception sur des données de build mal formées.

Conventions :
- les caractéristiques portent leur nom complet partout (``"Strength"``..``"Charisma"``), comme ``effects.Context`` ;
- ``base_stats`` = caractéristiques de création (point buy, avant bonus racial, tomes et montées de niveau) ;
- ``tomes`` = bonus d'inhérent par caractéristique, plus ``racial_ap`` (part *tomes* des AP raciaux),
  ``universal_ap`` et ``destiny_points`` quand ils sont déclarés ; les AP raciaux des vies passées se calculent
  avec :func:`racial_ap_total`.

CLI : ``python -m ddoengine.buildmodel <id|fichier> [--json]`` ; ``--audit`` charge tous les builds de data/builds.
"""
from __future__ import annotations

import ast
import copy
import difflib
import importlib
import json
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable
from xml.etree.ElementTree import ParseError

ROOT = Path(__file__).resolve().parent.parent
BUILDS_DIR = ROOT / "data" / "builds"

DEFAULT_LEVEL = 36            # [E] contrat §3 ; BUILD_START_LEVEL du Builder (ddobuilder-moteur §11)
HEROIC_LEVELS = 20
HEROIC_AP = 80                # [E] 4 AP par niveau héroïque (ddodata.HEROIC_AP)
MAX_RACIAL_TOME_AP = 3        # [M] wiki Enhancements U81, repris de ddodata
MAX_UNIVERSAL_AP = 4          # [M] idem
DESTINY_DP_BASE = 76          # [M] points de destinée au niveau 36 sans bonus (ddodata)
DESTINY_DP_MAX = 91           # [M] avec tous les bonus
FUZZY_CUTOFF = 0.9            # [D] seuil d'un appariement flou de nom, refusé si un chiffre ou un romain diffère
FUZZY_CUTOFF_TREE = 0.85      # [D] noms d'arbres et d'éléments d'arbre (plus tolérant : abréviations d'auteur)

ABILITIES = ("Strength", "Dexterity", "Constitution", "Intelligence", "Wisdom", "Charisma")
ABILITY_ABBR = {"str": "Strength", "dex": "Dexterity", "con": "Constitution",
                "int": "Intelligence", "wis": "Wisdom", "cha": "Charisma"}
POINT_COST = {8: 0, 9: 1, 10: 2, 11: 3, 12: 4, 13: 5, 14: 6, 15: 8, 16: 10, 17: 13, 18: 16}   # [E] AbilitySpend
PAST_LIFE_MAX = 3             # [E] max_times des dons « Past Life » du cache


# --------------------------------------------------------------------------- dataclass

@dataclass
class Build:
    """Un build en structure interne (contrat §3). Les champs au-delà du contrat sont facultatifs."""
    name: str
    source: str
    url: str | None = None
    date: str | None = None
    game_update: str | None = None
    race: str = ""
    alignment: str | None = None
    level: int = DEFAULT_LEVEL
    classes_by_level: list[str] = field(default_factory=list)
    class_levels: dict[str, int] = field(default_factory=dict)
    point_buy: int | None = None
    base_stats: dict[str, int] | None = None
    ability_level_ups: dict[int, str] = field(default_factory=dict)
    tomes: dict[str, int] = field(default_factory=dict)
    feats: list[dict] = field(default_factory=list)
    enhancements: list[dict] = field(default_factory=list)
    destinies: list[dict] = field(default_factory=list)
    reaper: list[dict] = field(default_factory=list)
    past_lives: dict = field(default_factory=lambda: {"class": {}, "race": {}, "epic": {}, "iconic": {}})
    gear_text: str | None = None
    stances: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    raw: dict = field(default_factory=dict)

    def __deepcopy__(self, memo: dict):
        """``copy.deepcopy`` of a build without the per-element ``__reduce_ex__`` dispatch (engine loop 55): the fields are plain dicts, lists, tuples
        and atoms, copied by :func:`_fast_copy` with the memo semantics of ``copy.deepcopy`` (shared sub-objects stay shared). A build is
        deep-copied about 500 times by ``catalog.seed_report`` alone."""
        y = self.__class__.__new__(self.__class__)
        memo[id(self)] = y
        y.__dict__.update(_fast_copy(self.__dict__, memo))
        return y

    def to_dict(self) -> dict:
        """Représentation JSON-compatible (clés entières de ``ability_level_ups`` en texte)."""
        d = asdict(self)
        d["ability_level_ups"] = {str(k): v for k, v in self.ability_level_ups.items()}
        return d


_COPY_ATOMS = frozenset({str, int, float, bool, type(None), bytes, complex})


def _fast_copy(x, memo: dict):
    """Same algorithm as ``stats.sources._fast_deepcopy`` (a copy here, not an import, to add no module-level import between engine modules): a fix to one belongs in both.
    ``copy.deepcopy(x, memo)`` for the plain containers of a :class:`Build` (dict, list, tuple), same memo semantics (a memoised object is
    returned as is, a tuple of unchanged members is returned itself); any other type goes to ``copy.deepcopy`` with the same memo."""
    t = type(x)
    if t in _COPY_ATOMS:
        return x
    i = id(x)
    y = memo.get(i, memo)                         # ``memo`` itself is the "missing" marker: it is never a memoised copy
    if y is not memo:
        return y
    if t is dict:
        y = memo[i] = {}
        for k, v in x.items():
            y[_fast_copy(k, memo)] = _fast_copy(v, memo)
        return y
    if t is list:
        y = memo[i] = []
        for v in x:
            y.append(_fast_copy(v, memo))
        return y
    if t is tuple:
        items = [_fast_copy(v, memo) for v in x]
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


# --------------------------------------------------------------------------- utilitaires de texte

def _key(text) -> str:
    """Clé de comparaison : minuscules, sans accents, seulement lettres, chiffres et '+'."""
    s = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9+]", "", s.lower())


def _clean(text) -> str:
    """Texte avec espaces de bord retirés et espaces internes réduits à un seul."""
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _variants(name: str) -> set[str]:
    """Clés d'un nom et de ses suffixes après chaque ': ' ('A: B: C' donne 'A: B: C', 'B: C', 'C')."""
    parts = _clean(name).split(": ")
    return {_key(": ".join(parts[i:])) for i in range(len(parts))}


_ROMAN = {"i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"}


def _numbering(name: str) -> list[str]:
    """Chiffres et numéros romains d'un nom ('Ability II' donne ['ii']) : un flou ne doit pas les changer."""
    toks = re.findall(r"[A-Za-z]+|\d+", name)
    return [t.lower() for t in toks if t.isdigit() or t.lower() in _ROMAN]


def _fuzzy(name: str, candidates, cutoff: float) -> str | None:
    """Meilleur candidat proche de ``name`` (ratio >= cutoff) dont les numéros concordent, sinon None."""
    for hit in difflib.get_close_matches(name, list(candidates), n=3, cutoff=cutoff):
        if _numbering(hit) == _numbering(name):
            return hit
    return None


def _lit(value):
    """Valeur littérale d'un champ qui peut être un repr Python ou du JSON en chaîne (``ast.literal_eval``)."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text or text[0] not in "[{(":
        return value
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return value


def _ability(token) -> str | None:
    """Nom complet d'une caractéristique depuis 'str', 'STR' ou 'Strength' ; None sinon."""
    t = _key(token)
    for abbr, full in ABILITY_ABBR.items():
        if t == abbr or t == _key(full):
            return full
    return None


class Warnings:
    """Collecteur de warnings catégorisés (``"[cat] message"``), sans doublons."""

    def __init__(self):
        self.items: list[str] = []

    def add(self, category: str, message: str) -> None:
        """Ajoute ``[category] message`` s'il n'y est pas déjà."""
        text = f"[{category}] {message}"
        if text not in self.items:
            self.items.append(text)


# --------------------------------------------------------------------------- résolution contre le cache

class Resolver:
    """Index de recherche par nom sur ``Data`` : classes, races, dons, arbres (clés normalisées, flou prudent)."""

    def __init__(self, data):
        self.data = data
        self.feats = getattr(data, "feats", {}) or {}
        self.classes = getattr(data, "classes", {}) or {}
        self.races = getattr(data, "races", {}) or {}
        self.trees = getattr(data, "trees", {}) or {}
        self._idx = {n: {_key(k): k for k in getattr(self, n)} for n in ("feats", "classes", "races", "trees")}

    def _find(self, table: str, name: str, cutoff: float):
        """(nom canonique, 'exact' | 'approx') ou (None, None)."""
        hit = self._idx[table].get(_key(name))
        if hit:
            return hit, "exact"
        near = _fuzzy(_clean(name), getattr(self, table), cutoff) if cutoff <= 1 else None
        return (near, "approx") if near else (None, None)

    def feat(self, name: str):
        """Don du cache : (nom, 'exact' | 'approx') ou (None, None)."""
        return self._find("feats", name, FUZZY_CUTOFF)

    def cls(self, name: str):
        """Classe du cache : (nom, how) ; tolère la casse et les accents, pas le flou."""
        return self._find("classes", name, 1.01)

    def race(self, name: str):
        """Race du cache : (nom, how) ; tolère la casse (« Shadar-kai ») et un flou prudent."""
        return self._find("races", name, FUZZY_CUTOFF)

    def tree(self, name: str):
        """Arbre du cache : (nom, how)."""
        return self._find("trees", name, FUZZY_CUTOFF_TREE)

    def past_life_feat(self, name: str, kinds: tuple[str, ...]) -> str | None:
        """Don « Past Life: ... » d'un nom de vie passée, parmi les ``acquire`` donnés (suffixes de mots acceptés)."""
        words = _clean(name).split(" ")
        for start in range(len(words)):
            want = _key(" ".join(words[start:]))
            for feat_name, feat in self.feats.items():
                if feat.get("acquire") not in kinds or not feat_name.startswith("Past Life: "):
                    continue
                tail = feat_name[len("Past Life: "):]
                if want in {_key(tail), _key(tail.rsplit(" - ", 1)[-1]), _key(tail.rsplit(": ", 1)[-1])}:
                    return feat_name
        return None


def _load_data():
    """``Data`` du cache (import différé : le module reste importable sans cache construit)."""
    from ddoengine import cache
    return cache.load()


def _ddodata():
    """Module ``ddodata`` du dépôt (parseur de texte d'arbres et vies raciales), racine ajoutée à ``sys.path``."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import ddodata
    return ddodata


# --------------------------------------------------------------------------- classes et niveaux

_SEGMENT = re.compile(r"^\s*(\d+)(?:\s*[-–]\s*(\d+))?\s*[:.]?\s+(.+?)\s*$")


def parse_segments(parts) -> list[tuple[int, int, str]]:
    """Segments ``(niveau_min, niveau_max, classe_texte)`` depuis ['1-6 Dark Hunter', '7 Barbarian', ...]."""
    out = []
    for part in parts:
        m = _SEGMENT.match(part)
        if m:
            lo = int(m.group(1))
            out.append((lo, int(m.group(2) or lo), m.group(3)))
    return out


def _class_token(token: str, rs: Resolver, split_names: list[str]) -> str | None:
    """Classe du cache depuis un texte d'auteur : nom exact ou initiales ('DD' = Dragon Disciple parmi le split)."""
    name, _ = rs.cls(token)
    if name:
        return name
    initials = [c for c in split_names if "".join(w[0] for w in c.split()).upper() == token.strip().upper()]
    return initials[0] if len(initials) == 1 else None


def _split_by_blocks(split: list[tuple[str, int]]) -> list[str]:
    """Ordre des niveaux par défaut : blocs consécutifs dans l'ordre du split."""
    seq = []
    for cls, n in split:
        seq += [cls] * n
    return seq


def assemble_classes(segments, split, rs: Resolver, level: int, w: Warnings) -> list[str]:
    """Classe prise à chaque niveau héroïque (longueur min(level, 20)).

    ``segments`` : ordre déclaré (peut être None) ; ``split`` : [(classe, niveaux)] déclaré. Les incohérences
    (trou, chevauchement, total différent du split) donnent un warning et un repli sur les blocs du split.
    """
    split_names = [c for c, _ in split]
    size = min(level, HEROIC_LEVELS)
    seq: list[str | None] = [None] * HEROIC_LEVELS
    problems = []
    for lo, hi, token in segments or []:
        cls = _class_token(token, rs, split_names)
        if cls is None:
            problems.append(f"classe inconnue '{token}' dans l'ordre des niveaux")
            continue
        for lv in range(lo, min(hi, HEROIC_LEVELS) + 1):
            if seq[lv - 1] not in (None, cls):
                problems.append(f"level {lv} assigned to two classes")
            seq[lv - 1] = cls
    head = seq[:size]
    if segments is not None and not problems and None in head:
        problems.append("levels with no class: " + ", ".join(str(i + 1) for i, c in enumerate(head) if c is None))
    counts = {c: head.count(c) for c in sorted(set(head), key=str) if c}
    if segments is not None and not problems and split and counts != dict(split):
        problems.append(f"level order {counts} differs from the split {dict(split)}")
    if segments is None or problems:
        if problems:
            w.add("classes", "; ".join(problems) + " : repli sur des blocs consécutifs dans l'ordre du split")
        else:
            w.add("classes", "ordre des niveaux non déclaré : blocs consécutifs dans l'ordre du split [D]")
        seq = (_split_by_blocks(split) + [None] * HEROIC_LEVELS)[:HEROIC_LEVELS]
    if None in seq[:size]:
        w.add("classes", f"{sum(c is None for c in seq[:size])} niveau(x) héroïque(s) sans classe")
    return [c or "Unknown" for c in seq[:size]]


# --------------------------------------------------------------------------- caractéristiques

_STAT_TOKEN = re.compile(r"\b(str(?:ength)?|dex(?:terity)?|con(?:stitution)?|int(?:elligence)?|wis(?:dom)?|"
                         r"cha(?:risma)?)\b", re.I)
# a number followed by one ability or a '/' or '&' list of them ('+8 STR/DEX/CON'): every listed ability gets the number; ',' still separates numbers
_NUM_FIRST_RE = re.compile(r"\+?(\d+)\s*(" + _STAT_TOKEN.pattern + r"(?:\s*[/&]\s*" + _STAT_TOKEN.pattern + r")*)(?![\w])", re.I)


def parse_base_stats(text: str) -> dict[str, int] | None:
    """Six caractéristiques ('STR 8, DEX 14, ...') : la première série complète sans répétition, sinon None."""
    found: dict[str, int] = {}
    for m in re.finditer(_STAT_TOKEN.pattern + r"\s*[:=]?\s*(\d+)", text or "", re.I):
        ab = _ability(m.group(1))
        if ab in found:
            break
        found[ab] = int(m.group(2))
    return {a: found[a] for a in ABILITIES} if len(found) == 6 else None


def parse_level_ups(text: str) -> dict[int, str]:
    """Montées de caractéristique depuis un texte libre, par propositions séparées par 'puis' / 'then' / ';'.

    Gère 'STR aux niveaux 4, 8, 12', '4 CON, 8 CON', '4-8-12 CON, puis 24-28 CHA'. Dans une proposition, le premier
    jeton décide si les niveaux suivent la caractéristique ou la précèdent. Seuls les multiples de 4 entre 4 et 40
    comptent comme niveaux (les '+1' d'un bonus sont ignorés).
    """
    out: dict[int, str] = {}
    for clause in re.split(r"\bpuis\b|\bthen\b|;", text or "", flags=re.I):
        tokens = []
        for m in re.finditer(_STAT_TOKEN.pattern + r"|(?<![+\d])(\d+)", clause, re.I):
            if m.group(1):
                tokens.append(("stat", _ability(m.group(1))))
            elif int(m.group(2)) % 4 == 0 and 4 <= int(m.group(2)) <= 40:
                tokens.append(("num", int(m.group(2))))
        if not tokens:
            continue
        after = tokens[0][0] == "stat"
        pending, current = [], None
        for kind, val in tokens:
            if kind == "stat":
                out.update({lv: val for lv in pending})
                pending, current = [], val
            elif after and current:
                out[val] = current
            else:
                pending.append(val)
    return dict(sorted(out.items()))


def point_buy_cost(stats: dict[str, int]) -> int | None:
    """Coût en points d'un jeu de caractéristiques de création ; None si une valeur sort de 8-18."""
    try:
        return sum(POINT_COST[v] for v in stats.values())
    except KeyError:
        return None


def _hub_stats(b: dict, w: Warnings):
    """(point_buy, base_stats, options) depuis ``point_buys`` et ``stats`` de ddobuildhub.

    ``stats`` est indexé par point buy ; ses valeurs sont les caractéristiques de création (conclusion dans
    src#maint-notes-buildmodel : le coût recalculé égale la clé pour 118 jeux sur 118). Plusieurs jeux : le plus grand
    point buy est retenu, les autres restent dans ``raw``.
    """
    stats = _lit(b.get("stats"))
    options = {}
    if isinstance(stats, dict):
        for pb, vals in stats.items():
            if isinstance(vals, dict) and pb.isdigit():
                full = {_ability(k): int(v) for k, v in vals.items() if _ability(k)}
                if len(full) == 6:
                    options[int(pb)] = full
    declared = [int(x) for x in _lit(b.get("point_buys")) or [] if str(x).isdigit()]
    if not options:
        w.add("stats", "caractéristiques de création absentes")
        return (max(declared) if declared else None), None, {}
    pb = max(options)
    if len(options) > 1:
        w.add("stats", f"plusieurs point buy déclarés {sorted(options)} : {pb} retenu")
    return pb, options[pb], options


def _check_point_buy(pb, stats, w: Warnings) -> None:
    """Warnings de cohérence entre point buy et caractéristiques de création."""
    if not stats:
        return
    cost = point_buy_cost(stats)
    if cost is None:
        w.add("stats", "caractéristiques de création hors de 8-18")
    elif pb and cost != pb:
        w.add("stats", f"coût des caractéristiques de création {cost} différent du point buy {pb}")


def _normalise_level_ups(raw, level: int, w: Warnings) -> dict[int, str]:
    """{niveau: caractéristique complète} depuis un dict {'4': 'str'} ; ignore ce qui dépasse le niveau du build."""
    out = {}
    for lv, ab in (raw or {}).items():
        full = _ability(ab)
        if str(lv).isdigit() and full:
            out[int(lv)] = full
        else:
            w.add("level_ups", f"montée illisible {lv}: {ab}")
    over = [lv for lv in out if lv > level]
    for lv in over:
        del out[lv]
    expected = level // 4
    if len(out) != expected:
        w.add("level_ups", f"{len(out)} montée(s) déclarée(s) pour {expected} attendue(s) au niveau {level}")
    return dict(sorted(out.items()))


# --------------------------------------------------------------------------- dons

_LEVEL_LINE = re.compile(r"^\s*(?:level|lvl|lv|niv(?:eau)?)\.?\s*<?\s*(\d{1,2})\s*>?\s*(?:\(([^()]*)\))?\s*[:|.\-]?\s*(.*)$",
                         re.I)
_NUM_LINE = re.compile(r"^\s*(\d{1,2})\s*[|.:)]\s*(.*)$")
_BRACED = re.compile(r"\{([^{}]+)\}\s*(?:\(([^()]*)\))?")
#: Texte juste avant une accolade qui la rend SUGGESTION et non don pris : "Feat swap this later to {X} if you can".
#: [C] la seule occurrence des 107 builds du KB est b02b4037 (niveau 9, "Past Life: Arcane Initiate" lu comme don tenu), 08/11/2026.
_SWAP_TO = re.compile(r"\bswap\w*\b[^{}]*\bto\b[^\w{}]*$", re.I)


def _split_plain(rest: str) -> list[tuple[str, str | None]]:
    """Entrées sans accolades 'A (slot), B (slot)' : [(nom, slot)]."""
    out = []
    for piece in re.split(r",(?![^()]*\))", rest):
        m = re.match(r"^\s*(.+?)\s*(?:\(([^()]*)\))?\s*\.?\s*$", piece)
        if m and m.group(1).strip():
            out.append((_clean(m.group(1)), _clean(m.group(2)) or None))
    return out


def _braced_entries(rest: str) -> tuple[list[dict], bool]:
    """Entrées entre accolades d'une ligne : [{name, slot, alt}] ; ``alt`` = nom proposé en alternative ('A or B').

    Une accolade précédée de "swap ... to" (note de l'auteur : "Feat swap this later to {X} if you can") est une
    suggestion, pas un don tenu : l'entrée porte ``suggested`` = True et ``resolve_feats`` ne la compte pas.
    """
    out, matches = [], list(_BRACED.finditer(rest))
    for i, m in enumerate(matches):
        before = rest[matches[i - 1].end() if i else 0:m.start()]
        between = before.strip().lower() if i else ""
        entry = {"name": _clean(m.group(1)), "slot": _clean(m.group(2)) or None, "alt": None}
        if _SWAP_TO.search(before):
            entry["suggested"] = True
        if out and between in ("or", "ou", "/"):
            out[-1]["alt"] = entry["name"]
            continue
        out.append(entry)
    return out, bool(matches)


def parse_feat_lines(text: str) -> list[dict]:
    """Lignes de dons bruts ``{level, class, name, slot, alt, structured}``.

    Formats : 'level <3> (Dragon Lord): {A} (Standard), {B} (Fighter Bonus Feat)', 'Level 3 {A}', '12 | {A}, {B}',
    '1. Maximize', avec ou sans accolades. ``structured`` = la ligne a un libellé de classe, un slot ou des
    accolades ; sinon c'est peut-être de la prose.
    """
    out = []
    for line in (text or "").splitlines():
        m = _LEVEL_LINE.match(line)
        label = None
        if m:
            level, label, rest = int(m.group(1)), _clean(m.group(2)) or None, m.group(3)
        else:
            m = _NUM_LINE.match(line)
            if not m:
                continue
            level, rest = int(m.group(1)), m.group(2)
        entries, braced = _braced_entries(rest)
        if not braced:
            entries = [{"name": n, "slot": s, "alt": None} for n, s in _split_plain(rest)] if rest.strip() else []
        for e in entries:
            row = {"level": level, "class": label, "name": e["name"], "slot": e["slot"], "alt": e["alt"],
                   "structured": braced or bool(label) or bool(e["slot"])}
            if e.get("suggested"):
                row["suggested"] = True
            out.append(row)
    return out


def resolve_feats(raw_feats, rs: Resolver, level: int, w: Warnings) -> list[dict]:
    """Dons résolus contre ``cache.feats`` : ``{level, name, slot, class}`` (+ ``unresolved``, ``alt``)."""
    out, ignored = [], []
    for r in raw_feats:
        if r.get("suggested"):
            w.add("feats", f"suggestion de l'auteur ('swap ... to') non comptée comme don tenu : {r['name']} (niveau {r['level']})")
            continue
        name, how = rs.feat(r["name"])
        if name is None:
            if not r["structured"]:
                ignored.append(r["name"][:40])
            if r["structured"]:
                w.add("feats", f"don introuvable dans le cache : {r['name']} (niveau {r['level']})")
                out.append({"level": r["level"], "name": r["name"], "slot": r["slot"], "class": r["class"],
                            "unresolved": True})
            continue
        if how == "approx":
            w.add("feats", f"don apparié approximativement : {r['name']} -> {name}")
        entry = {"level": r["level"], "name": name, "slot": r["slot"], "class": r["class"]}
        if r["alt"]:
            entry["alt"] = r["alt"]
            w.add("feats", f"alternative proposée au niveau {r['level']} : {name} ou {r['alt']} (premier retenu)")
        if r["level"] and r["level"] > level:
            w.add("feats", f"{name} pris au niveau {r['level']} > niveau du build {level}")
        out.append(entry)
    if ignored:
        w.add("feats", f"{len(ignored)} entrée(s) sans accolades ni libellé non reconnue(s), ignorée(s) : "
                       + ", ".join(ignored[:5]) + ("..." if len(ignored) > 5 else ""))
    return out


# --------------------------------------------------------------------------- arbres d'améliorations et de destinées

def _selection_max_ranks(item: dict, sel) -> int:
    """Rank cap of ``item`` under ``sel`` (a selection dict or name): the selection's own ``ranks`` when set, else the element's (mirrors ``legal_index._item_max_ranks``)."""
    name = sel.get("name") if isinstance(sel, dict) else sel
    own = next((s for s in item.get("selections") or () if name and s.get("name") == name), None) or {}
    return int(own.get("ranks") or item.get("ranks") or 1)


def _ap(costs: list, ranks: int) -> int:
    """AP pour ``ranks`` rangs : coût du rang i = costs[min(i, len-1)] (une seule valeur = coût par rang)."""
    costs = costs or [1]
    return sum(costs[min(i, len(costs) - 1)] for i in range(ranks))


def _selection_match(item: dict, text: str):
    """Sélection de l'élément dont le nom (ou un suffixe) égale ``text``, sinon None."""
    want = _key(text)
    for sel in item.get("selections") or []:
        if want in _variants(sel["name"]):
            return sel
    return None


def _item_names(item: dict) -> set[str]:
    """Clés de nom d'un élément : nom complet, suffixes sans préfixe d'arbre, nom interne."""
    return _variants(item["name"]) | {_key(item.get("internal", ""))}


def _pick_unused(cands, used: set):
    """Premier candidat ``(item, selection)`` dont l'élément n'est pas déjà utilisé (ordre stable)."""
    cands = sorted(cands, key=lambda c: (c[0].get("internal") in used,))
    return cands[0] if cands else None


def _match_in_pool(pool: list, name: str, choice, tier, used: set):
    """Premier appariement d'un ``pool`` d'éléments : ``(item, selection, how)`` ou ``None``."""
    same = [i for i in pool if _key(name) in _item_names(i)]
    if choice:
        with_sel = [(i, _selection_match(i, choice)) for i in same]
        hit = _pick_unused([c for c in with_sel if c[1]], used) or None
        if hit:
            return hit[0], hit[1], "exact"
        joined = [i for i in pool if _key(f"{name}: {choice}") in _item_names(i)]
        if joined:
            hit = _pick_unused([(i, None) for i in joined], used)
            return hit[0], None, "exact"
    if same:
        hit = _pick_unused([(i, None) for i in same], used)
        return hit[0], None, "exact"
    by_sel = [(i, _selection_match(i, name)) for i in pool]
    hit = _pick_unused([c for c in by_sel if c[1]], used)
    if hit:
        return hit[0], hit[1], "exact"
    if choice:   # nom d'élément d'auteur inexact ('Action Boost: Melee/Ranged Power') mais choix valable
        by_choice = [(i, _selection_match(i, choice)) for i in pool]
        only = [c for c in by_choice if c[1] and len(c[0].get("selections") or []) > 1]
        if len(only) == 1 and tier is not None:
            return only[0][0], only[0][1], "approx"
    return None


def match_element(tree: dict, entry: dict, used: set):
    """Élément (et sélection) d'un arbre pour une entrée ``{name, choice, ranks, tier}`` du texte.

    Étapes : nom d'élément (+ sélection demandée) ; « nom: choix » comme élément ; nom pris pour une sélection ;
    flou prudent. Le palier du texte restreint d'abord le choix ; parmi les homonymes on prend le premier non utilisé.
    Renvoie ``(item, selection, how)`` avec how in 'exact' | 'approx', ou ``(None, None, None)``.
    """
    items = tree["items"]
    tier = entry.get("tier")
    pools = [[i for i in items if i.get("tier") == tier], items] if tier is not None else [items]
    name, choice = _clean(entry["name"]), _clean(entry.get("choice"))

    for pool in pools:
        found = _match_in_pool(pool, name, choice, tier, used)
        if found is not None:
            return found
    shorts = {_clean(i["name"]).split(": ", 1)[-1]: i for i in items}
    near = _fuzzy(name, shorts, FUZZY_CUTOFF_TREE)
    if near:
        return shorts[near], None, "approx"
    return None, None, None


def resolve_trees(text: str, section: str, rs: Resolver, w: Warnings):
    """Résout un texte d'arbres. Renvoie ``(enhancements, destinies, reaper)`` (listes d'éléments).

    The same tree written in two blocks is one tree: its entries are merged (ranks added, clamped, warned 'listed twice')."""
    out = {"class": [], "destiny": [], "reaper": []}
    merged: dict[str, tuple] = {}   # resolved tree name -> (block, how), in order of first appearance
    for n, block in enumerate(_ddodata().parse_tree_text(text)):
        tree_name, how = rs.tree(block["tree"])
        if tree_name is None:
            w.add("trees", f"arbre introuvable : {block['tree']} ({len(block['entries'])} élément(s) ignoré(s))")
            for e in block["entries"]:
                out["destiny" if section == "destinies" else "class"].append(
                    {"tree": block["tree"], "item": e["name"], "selection": e["choice"], "ranks": e["ranks"],
                     "unresolved": True})
        elif tree_name in merged:
            merged[tree_name][0]["entries"].extend(dict(e, _block=n) for e in block["entries"])
        else:
            merged[tree_name] = (dict(block, entries=[dict(e, _block=n) for e in block["entries"]]), how)
    for tree_name, (block, how) in merged.items():
        if how == "approx":
            w.add("trees", f"arbre apparié approximativement : {block['tree']} -> {tree_name}")
        tree = rs.trees[tree_name]
        kind = tree.get("kind", "class")
        bucket = out["reaper" if kind == "reaper" else "destiny" if kind == "destiny" else "class"]
        bucket += _resolve_block(tree, block, w)
    return out["class"], out["destiny"], out["reaper"]


def _resolve_block(tree: dict, block: dict, w: Warnings) -> list[dict]:
    """Éléments résolus d'un arbre : rangs bornés par le maximum du cache, coût en AP, avertissements."""
    results: dict[str, dict] = {}
    used: set = set()
    order = []
    for e in block["entries"]:
        item, sel, how = match_element(tree, e, used)
        if item is None:
            w.add("trees", f"{tree['name']} : élément introuvable '{e['name']}'" + (f" ({e['choice']})" if e["choice"] else ""))
            order.append({"tree": tree["name"], "item": e["name"], "selection": e["choice"], "ranks": e["ranks"],
                          "unresolved": True})
            continue
        if how == "approx":
            w.add("trees", f"{tree['name']} : '{e['name']}' apparié approximativement à '{item['name']}'")
        if item.get("selections") and not sel and not e["choice"]:
            w.add("trees", f"{tree['name']} : sélection absente pour '{item['name']}'")
        if e["choice"] and not sel and item.get("selections"):
            w.add("trees", f"{tree['name']} : sélection '{e['choice']}' introuvable pour '{item['name']}'")
        internal = item["internal"]
        if internal in results:
            res = results[internal]
            if e.get("_block") is not None and e["_block"] != res["_block"]:
                res["declared_ranks"] = max(res["declared_ranks"], e["ranks"])   # same element in two blocks of one tree: a repeat, not extra ranks
                w.add("trees", f"{tree['name']} : '{item['name']}' listé deux fois (blocs répétés, rangs max conservés)")
            else:
                res["declared_ranks"] += e["ranks"]
                w.add("trees", f"{tree['name']} : '{item['name']}' listé deux fois (rangs additionnés)")
        else:
            res = {"tree": tree["name"], "item": item["name"], "selection": sel["name"] if sel else None,
                   "ranks": 0, "declared_ranks": e["ranks"], "max_ranks": _selection_max_ranks(item, sel),
                   "tier": item.get("tier"), "internal": internal, "_block": e.get("_block"),
                   "costs": (sel or {}).get("costs") or item.get("costs") or [1]}
            results[internal] = res
            order.append(res)
            used.add(internal)
    for res in results.values():
        mx = res["max_ranks"]
        res["ranks"] = min(res["declared_ranks"], mx)
        if res["declared_ranks"] > mx:
            w.add("rank", f"{res['tree']} / {res['item']} : {res['declared_ranks']} rang(s) déclaré(s) pour {mx} au maximum "
                          f"(min conservé ; rangs d'avant U81.4 ?)")
        res["ap"] = _ap(res["costs"], res["ranks"])
        res.pop("_block", None)
    return order


def ap_spent(entries: list[dict]) -> dict[str, int]:
    """AP (ou points de destinée) dépensés par arbre sur des éléments résolus."""
    out: dict[str, int] = {}
    for e in entries:
        if not e.get("unresolved"):
            out[e["tree"]] = out.get(e["tree"], 0) + e.get("ap", 0)
    return out


# --------------------------------------------------------------------------- vies passées

def normalise_past_lives(raw, rs: Resolver, w: Warnings) -> dict:
    """``{"class", "race", "epic", "iconic"}`` : noms du cache, compteurs bornés à 3.

    ``raw`` = dict ddobuildhub (clés class / race / epic, les vies iconiques étant mêlées aux raciales) ou
    liste de ``(nom, n)`` à classer automatiquement.
    """
    out = {"class": {}, "race": {}, "epic": {}, "iconic": {}}
    pairs = []
    if isinstance(raw, dict):
        for kind, vals in raw.items():
            if isinstance(vals, dict):
                pairs += [(kind, n, c) for n, c in vals.items()]
    else:
        pairs = [(None, n, c) for n, c in raw or []]
    for kind, name, count in pairs:
        try:
            count = int(count)
        except (TypeError, ValueError):
            w.add("past_lives", f"compteur illisible pour {name}: {count}")
            continue
        cat, canon = _classify_past_life(kind, name, rs)
        if cat is None:
            w.add("past_lives", f"vie passée inconnue : {name}")
            continue
        if count > PAST_LIFE_MAX:
            w.add("past_lives", f"{name} x{count} ramené à {PAST_LIFE_MAX}")
            count = PAST_LIFE_MAX
        if count > 0:
            out[cat][canon] = max(out[cat].get(canon, 0), count)
    return out


def race_for_tail(tail: str, races) -> str | None:
    """Unique race of ``races`` whose name equals ``tail`` or ends with ``" " + tail`` (``Dark Bargainer`` -> ``Dhampir Dark Bargainer``); None otherwise."""
    if tail in races:
        return tail
    ends = [r for r in races if r.endswith(" " + tail)]
    return ends[0] if len(ends) == 1 else None


def _classify_past_life(kind, name, rs: Resolver):
    """(catégorie, nom canonique) d'une vie passée ; ``kind`` oriente la recherche quand il est connu."""
    order = {"class": ["class"], "race": ["race", "iconic"], "iconic": ["iconic", "race"], "epic": ["epic"]}.get(
        kind, ["class", "race", "epic"])
    for cat in order:
        if cat == "class":
            canon, _ = rs.cls(name)
            if canon:
                return "class", canon
            tail = rs.past_life_feat(name, ("HeroicPastLife",))
            if tail:
                return "class", tail[len("Past Life: "):].rsplit(" - ", 1)[-1]
        elif cat in ("race", "iconic"):
            canon, _ = rs.race(name)
            if canon:
                iconic = bool((rs.races[canon].get("iconic_classes")))
                return ("iconic" if iconic else "race"), canon
            full = race_for_tail(name, rs.races)            # iconic feat tail: "Dark Bargainer" is "Dhampir Dark Bargainer"
            if full:
                return ("iconic" if rs.races[full].get("iconic_classes") else "race"), full
        elif cat == "epic":
            feat = rs.past_life_feat(name, ("EpicPastLife",))
            if feat:
                return "epic", feat.rsplit(": ", 1)[-1]
    return None, None


_PAST_LIFE_MEMO: dict = {}


def past_life_feats(build: Build, data=None) -> dict[str, int]:
    """Dons « Past Life: ... » du cache correspondant aux vies passées du build : ``{don: n}``.

    Memoised (performance): the result is a function of ``build.past_lives`` and of the cache object only, so the key is the past lives themselves
    (category, name, count) and the identity of the data object, which the entry keeps alive; each call returns a fresh dict."""
    data = data or _load_data()
    key = (id(data), tuple((cat, tuple(lives.items())) for cat, lives in build.past_lives.items()))
    try:
        hit = _PAST_LIFE_MEMO.get(key)
    except TypeError:                               # an unhashable count: no memo, same result
        return _past_life_feats(build, data)
    if hit is not None and hit[0] is data:
        return dict(hit[1])
    out = _past_life_feats(build, data)
    if len(_PAST_LIFE_MEMO) >= 256:
        _PAST_LIFE_MEMO.clear()
    _PAST_LIFE_MEMO[key] = (data, dict(out))
    return out


def _past_life_feats(build: Build, data) -> dict[str, int]:
    rs = Resolver(data)
    out: dict[str, int] = {}
    kinds = {"class": ("HeroicPastLife",), "race": ("RacialPastLife",), "iconic": ("IconicPastLife",),
             "epic": ("EpicPastLife",)}
    for cat, lives in build.past_lives.items():
        for name, n in lives.items():
            feat = rs.past_life_feat(name, kinds.get(cat, ()))
            if feat:
                out[feat] = min(3, out[feat] + n) if feat in out else n   # Elf and Wood Elf share one feat: stacks add up
    return out


def racial_ap_total(build: Build) -> int:
    """AP raciaux : 1 par race non iconique prise 3 fois (vies passées) plus les tomes raciaux (plafonnés à 3).

    Si l'auteur a déclaré un total supérieur à 3 (``tomes["racial_ap_total"]``), ce total fait foi.
    """
    if "racial_ap_total" in build.tomes:
        return build.tomes["racial_ap_total"]
    lives = _ddodata().racial_ap_from_lives(build.past_lives.get("race", {}))
    return lives + min(build.tomes.get("racial_ap", 0), MAX_RACIAL_TOME_AP)


def base_class_levels(build: Build, data=None) -> dict[str, int]:
    """Niveaux héroïques par classe de base (archétypes et prestiges rattachés), d'après ``cache.classes``."""
    classes = (data or _load_data()).classes
    out: dict[str, int] = {}
    for cls, n in build.class_levels.items():
        base = (classes.get(cls) or {}).get("base_class") or cls
        out[base] = out.get(base, 0) + n
    return out


# --------------------------------------------------------------------------- assemblage commun

def _note_gear(text: str | None, raw: dict) -> None:
    """Record how the gear field reads (``raw["gear_format"]``: export | slot-lines | prose | empty) and, for a prose or
    empty field, the exact item names it mentions (``raw["gear_mentions"]``, review only: never applied as gear)."""
    try:
        from . import gear as gearmod
        fmt = gearmod.gear_format(text or "")
        raw["gear_format"] = fmt
        if fmt == "prose":
            raw["gear_mentions"] = [m["name"] for m in gearmod.scan_prose(text)]
    except Exception:  # noqa: BLE001 - the gear note must never stop a build from loading
        raw.setdefault("gear_format", "unknown")


def _resolve_race(d: dict, rs: Resolver, w: Warnings) -> str:
    """Race canonique du brouillon (ou telle quelle si introuvable), avec avertissements."""
    race = d.get("race") or ""
    canon, how = rs.race(race) if race else (None, None)
    if race and not canon:
        w.add("race", f"race introuvable dans le cache : {race}")
    elif canon and how == "approx":
        w.add("race", f"race appariée approximativement : {race} -> {canon}")
    return canon or race


def _resolve_split(d: dict, rs: Resolver, w: Warnings) -> list:
    """Split héroïque ``[(classe canonique, niveaux)]`` du brouillon, avec avertissements."""
    split = []
    for cls, n in d.get("split") or []:
        cname, _ = rs.cls(cls)
        if not cname:
            w.add("classes", f"classe introuvable dans le cache : {cls}")
        split.append((cname or cls, int(n)))
    if split and sum(n for _, n in split) != HEROIC_LEVELS:
        w.add("classes", f"le split totalise {sum(n for _, n in split)} niveaux héroïques (20 attendus)")
    return split


def _resolve_stats(d: dict, level: int, w: Warnings) -> tuple:
    """``(point_buy, base_stats, level_ups)`` du brouillon, avec contrôles et avertissements."""
    pb, stats = d.get("point_buy"), d.get("base_stats")
    _check_point_buy(pb, stats, w)
    if stats is None:
        w.add("stats", "caractéristiques de création inconnues")
    if pb is None:
        w.add("stats", "point buy inconnu")
    ups = _normalise_level_ups(d.get("level_ups"), level, w) if d.get("level_ups") is not None else {}
    if d.get("level_ups") is None:
        w.add("level_ups", "montées de caractéristique non déclarées")
    return pb, stats, ups


def _resolve_all_trees(d: dict, rs: Resolver, w: Warnings) -> tuple[list, list, list]:
    """``(enhancements, destinies, reaper)`` des trois textes d'arbres du brouillon."""
    enh, des, rea = [], [], []
    for text, section in ((d.get("enh_text"), "enhancements"), (d.get("dest_text"), "destinies"),
                          (d.get("reaper_text"), "reaper")):
        if text and text.strip():
            e, de, re_ = resolve_trees(text, section, rs, w)
            enh, des, rea = enh + e, des + de, rea + re_
    if not enh:
        w.add("trees", "aucune amélioration")
    if not des:
        w.add("trees", "aucune destinée")
    return enh, des, rea


def _finish(d: dict, data=None) -> Build:
    """Construit le ``Build`` d'un brouillon (voir les loaders) : résolution, contrôles, warnings."""
    data = data or _load_data()
    rs, w = Resolver(data), Warnings()
    level = d.get("level") or DEFAULT_LEVEL
    raw = dict(d.get("raw") or {})
    if not d.get("level"):
        w.add("level", f"niveau absent : {DEFAULT_LEVEL} par défaut" + (
            f" (dons déclarés jusqu'au niveau {d['feat_max_level']})" if d.get("feat_max_level") else ""))

    race = _resolve_race(d, rs, w)
    split = _resolve_split(d, rs, w)
    cbl = assemble_classes(d.get("segments"), split, rs, level, w)
    class_levels = {}
    for c in cbl:
        class_levels[c] = class_levels.get(c, 0) + 1

    pb, stats, ups = _resolve_stats(d, level, w)

    tomes = _tomes(d, w)
    feats = resolve_feats(d.get("raw_feats") or [], rs, level, w)
    if not feats:
        w.add("feats", "aucun don exploitable")
    _check_feat_classes(feats, cbl, w)

    enh, des, rea = _resolve_all_trees(d, rs, w)

    lives_raw = d.get("past_lives")
    if lives_raw is None:
        w.add("past_lives", "vies passées non déclarées (aucune supposée)")
    past = normalise_past_lives(lives_raw if lives_raw is not None else {}, rs, w)

    _note_gear(d.get("gear_text"), raw)
    build = Build(
        name=d.get("name") or "build", source=d["source"], url=d.get("url"), date=d.get("date"),
        game_update=d.get("game_update"), race=race, alignment=d.get("alignment"), level=level,
        classes_by_level=cbl, class_levels=class_levels, point_buy=pb, base_stats=stats,
        ability_level_ups=ups, tomes=tomes, feats=feats, enhancements=enh, destinies=des, reaper=rea,
        past_lives=past, gear_text=d.get("gear_text"), stances=list(d.get("stances") or []), raw=raw)
    _check_budgets(build, w, raw)
    build.warnings = w.items
    return build


def _tomes(d: dict, w: Warnings) -> dict[str, int]:
    """``Build.tomes`` : bonus d'inhérent par caractéristique + racial_ap / universal_ap / destiny_points déclarés."""
    out: dict[str, int] = {}
    tomes = d.get("tomes")
    if tomes is None:
        w.add("tomes", "tomes non déclarés (aucun supposé)")
    else:
        out = {a: 0 for a in ABILITIES}
        out.update({a: int(v) for a, v in tomes.items() if a in ABILITIES and isinstance(v, (int, float))})
        if any(v > 8 or v < 0 for v in out.values()):
            w.add("tomes", f"valeur de tome hors de 0-8 : {out}")
    for key, field_name, cap in (("racial_ap", "racial_ap", MAX_RACIAL_TOME_AP),
                                 ("universal_ap", "universal_ap", MAX_UNIVERSAL_AP),
                                 ("destiny_points", "destiny_points", DESTINY_DP_MAX - DESTINY_DP_BASE)):
        val = d.get(field_name)
        if val is None:
            continue
        out[key] = int(val)
        if val > cap and key == "racial_ap":
            out["racial_ap"], out["racial_ap_total"] = MAX_RACIAL_TOME_AP, int(val)
            w.add("ap", f"racial_ap déclaré {val} > {cap} : lu comme total (vies passées + tomes) [D]")
        elif val > cap:
            w.add("ap", f"{key} déclaré {val} > maximum plausible {cap}")
    return out


def _check_feat_classes(feats: list[dict], cbl: list[str], w: Warnings) -> None:
    """Le libellé de classe d'une ligne de dons doit être la classe prise à ce niveau (Epic / Legendary exceptés)."""
    for f in feats:
        lv, label = f.get("level"), f.get("class")
        if lv and label and lv <= len(cbl) and cbl[lv - 1] != label and label not in ("Epic", "Legendary"):
            w.add("classes", f"niveau {lv} : dons étiquetés {label} mais classe du niveau {cbl[lv - 1]}")
            return


def _check_budgets(build: Build, w: Warnings, raw: dict) -> None:
    """Compare les AP dépensés à ce que le build peut dépenser (contrôle de l'extraction autant que du build)."""
    spent = ap_spent(build.enhancements)
    total = sum(spent.values())
    budget = HEROIC_AP + racial_ap_total(build) + min(build.tomes.get("universal_ap", 0), MAX_UNIVERSAL_AP)
    dp = sum(ap_spent(build.destinies).values())
    dp_budget = DESTINY_DP_BASE + min(build.tomes.get("destiny_points", DESTINY_DP_MAX - DESTINY_DP_BASE),
                                     DESTINY_DP_MAX - DESTINY_DP_BASE)
    clamped = [{"tree": e["tree"], "item": e["item"], "declared": e["declared_ranks"], "kept": e["ranks"],
                "ap_freed": _ap(e["costs"], e["declared_ranks"]) - e["ap"]}
               for e in build.enhancements + build.destinies + build.reaper
               if not e.get("unresolved") and e["declared_ranks"] > e["ranks"]]
    raw["rank_clamped"] = clamped
    raw["ap_spent"] = {"enhancements": spent, "total": total, "budget": budget,
                       "destinies": ap_spent(build.destinies), "destiny_total": dp, "destiny_budget": dp_budget}
    if total > budget:
        w.add("ap", f"{total} AP dépensés pour {budget} disponibles (80 + raciaux + universels)")
    if dp > dp_budget:
        w.add("ap", f"{dp} points de destinée dépensés pour {dp_budget} disponibles")


# --------------------------------------------------------------------------- loader ddobuildhub

def _hub_path(ref) -> Path:
    """Fichier ``data/builds`` d'un id (préfixe de 8 caractères ou plus), d'une URL ou d'un chemin."""
    p = Path(str(ref))
    if p.is_file():
        return p
    ident = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){0,3}(?:-[0-9a-f]{12})?")
    m = ident.search(p.name.lower()) or ident.search(str(ref).lower())      # the last part first: a parent folder may be named after a uuid
    if not m:
        raise FileNotFoundError(f"build introuvable : {ref}")
    files = sorted(BUILDS_DIR.glob(f"{m.group(0)}*.json"))
    if len(files) != 1:
        raise FileNotFoundError(f"{len(files)} fichier(s) dans {BUILDS_DIR} pour l'id {m.group(0)}")
    return files[0]


def _hub_tomes(req: dict) -> dict | None:
    """Tomes par caractéristique (noms complets) depuis ``unique_requirements['tomes']`` ; None si absent."""
    tomes = _lit((req or {}).get("tomes"))
    if not isinstance(tomes, dict):
        return None
    return {_ability(k): v for k, v in tomes.items() if _ability(k)}


def _hub_draft(b: dict) -> dict:
    """Brouillon d'un JSON ddobuildhub (champs lus, parsés, pas encore résolus)."""
    w = Warnings()
    req = _lit(b.get("unique_requirements"))
    req = req if isinstance(req, dict) else {}
    split = [(c["class"], c["level"]) for c in _lit(b.get("class_split")) or []]
    path = _lit(b.get("leveling_path"))
    segments = parse_segments(path) if path else None
    pb, stats, options = _hub_stats(b, w)
    raw_feats = parse_feat_lines(b.get("feats_text") or "")
    if not raw_feats and _lit(b.get("feats")):
        raw_feats = [{"level": None, "class": None, "name": n, "slot": None, "alt": None, "structured": True}
                     for n in _lit(b["feats"])]
        w.add("feats", "feats_text sans niveaux : liste de noms seule, niveaux inconnus")
    levels = [f["level"] for f in raw_feats if f["level"]]
    raw = {k: b.get(k) for k in ("id", "author", "author_url", "created", "edited", "views", "likes", "tags",
                                 "description", "other_notes", "skills_grid", "skills_text", "spells_text",
                                 "trees", "destiny_trees", "fetched", "split_str", "leveling_path", "class_split")}
    raw.update(unique_requirements=req, point_buy_options=sorted(options), stats_options={str(k): v for k, v in options.items()},
               declared_stats=b.get("stats"), feats_declared=_lit(b.get("feats")))
    return {
        "name": b.get("name"), "source": "ddobuildhub", "url": b.get("url"),
        "date": b.get("edited") or b.get("created"), "game_update": b.get("game_update"),
        "race": b.get("race"), "alignment": b.get("alignment"), "level": b.get("level_cap"),
        "feat_max_level": max(levels) if levels else None,
        "split": split, "segments": segments, "point_buy": pb, "base_stats": stats,
        "level_ups": _lit(b.get("ability_level_ups")) or {},
        "tomes": _hub_tomes(req), "racial_ap": req.get("racialAP"), "universal_ap": req.get("universalAP"),
        "destiny_points": req.get("destinyPoints"),
        "past_lives": _lit(b.get("past_lives")), "raw_feats": raw_feats,
        "enh_text": b.get("enhancements_text"), "dest_text": b.get("epic_destinies_text"),
        "gear_text": b.get("gear"), "stances": [], "raw": raw, "_warnings": w,
    }


def load_ddobuildhub(ref, data=None) -> Build:
    """Charge un build ddobuildhub : id (8+ caractères), URL, chemin d'un JSON de data/builds, ou dict déjà lu."""
    b = ref if isinstance(ref, dict) else json.loads(_hub_path(ref).read_text(encoding="utf-8"))
    draft = _hub_draft(b)
    pre = draft.pop("_warnings")
    build = _finish(draft, data)
    build.warnings = pre.items + build.warnings
    return build


# --------------------------------------------------------------------------- loader build.txt

HEADER_ALIASES = {
    "name": "name", "nom": "name", "race": "race", "alignment": "alignment", "alignement": "alignment",
    "classes": "classes", "point buy": "point_buy", "pointbuy": "point_buy",
    "base stats": "base_stats", "stats de depart": "base_stats", "stats base": "base_stats", "stats": "base_stats",
    "caracteristiques de depart": "base_stats",
    "racial ap": "racial_ap", "universal ap": "universal_ap", "destiny points bonus": "destiny_points",
    "guild level": "guild_level", "apply guild buffs": "apply_guild_buffs",
    "destiny points": "destiny_points", "ability increases": "level_ups", "ability level ups": "level_ups",
    "ability levelups": "level_ups", "level ups": "level_ups", "montees de caracteristiques": "level_ups",
    "level order": "level_order", "ordre des niveaux": "level_order", "leveling": "level_order",
    "leveling path": "level_order", "tomes": "tomes", "past lives": "past_lives", "vies passees": "past_lives",
    "stances": "stances", "game update": "game_update", "update": "game_update", "level": "level",
    "niveau": "level", "source": "source_note", "origine": "source_note", "date": "date", "url": "url",
}
SECTION_ALIASES = {"feats": "feats", "enhancements": "enhancements", "destinies": "destinies",
                   "epic destinies": "destinies", "reaper": "reaper", "reaper trees": "reaper", "gear": "gear",
                   "equipment": "gear", "past lives": "past_lives", "notes": "notes",
                   "spells": "spells", "spell list": "spells", "memorised spells": "spells", "memorized spells": "spells",
                   "rotation": "rotation", "spell rotation": "rotation", "skills": "skills"}


def _ascii(text: str) -> str:
    """Texte sans accents, caractère par caractère (mêmes indices que l'original)."""
    return "".join((unicodedata.normalize("NFKD", c).encode("ascii", "ignore").decode() or c) for c in text)


_WHOLE_WORD_KEYS = frozenset({"stances"})      # headers whose alias must be the whole header word (not name/race/alignment: "Name Bob: the Great" is the colon-less form with a colon in the value)
_ALIASES_LONGEST = sorted(HEADER_ALIASES, key=len, reverse=True)


_HEADER_HINT_WORDS = frozenset({"stance", "stances", "toggle", "toggles"})   # loop 141: words that mark a mistyped declaration header


def _near_header(key: str) -> str | None:
    """The accepted header an unknown ``key`` most likely meant ('' when it only names a stance or toggle word), or None for a
    free prose line (not warned: build files carry notes such as 'Cible: ...' before the first section)."""
    near = difflib.get_close_matches(key, list(HEADER_ALIASES), n=1, cutoff=0.85)
    if near:
        return near[0]
    if _HEADER_HINT_WORDS & set(re.findall(r"[a-z]+", key)):
        return "stances"
    return None


def _header(line: str) -> tuple[str, str] | None:
    """(clé canonique, valeur) d'une ligne d'en-tête 'Clé: valeur', 'Clé valeur' ou '# Clé : valeur' ; None sinon.

    La clé est reconnue par préfixe (alias le plus long d'abord), ce qui accepte 'Point buy 36 : STR 8, ...' et
    'Ordre des niveaux (S1) : 1-6 Dark Hunter'. Les autres lignes 'Clé: valeur' donnent la clé '_clé'.
    """
    text = re.sub(r"^\s*#\s*", "", line).strip()
    low = _ascii(text).lower().replace("-", " ")
    for alias in _ALIASES_LONGEST:
        if low.startswith(alias) and not low[len(alias):len(alias) + 1].isalpha():
            # engine loop 144: 'Stances declared: X' is a header of its own, not 'Stances' with the value 'declared: X' (a word between the alias and the colon)
            mid = low[len(alias):].split(":", 1)
            if len(mid) == 2 and HEADER_ALIASES[alias] in _WHOLE_WORD_KEYS and re.search(r"[a-z]{3,}", mid[0]):
                continue
            return HEADER_ALIASES[alias], re.sub(r"^\s*:?\s*", "", text[len(alias):])
    m = re.match(r"^([^:{}\[\]]{2,40}?)\s*:\s*(.*)$", text)
    return ("_" + _clean(_ascii(m.group(1)).lower()), m.group(2).strip()) if m else None


def _section_key(title: str) -> str | None:
    """Canonical section for a ``##`` title: the exact alias first, else the longest leading words that are an alias
    ('## Feats:', '## Feats (heroic)', '## Notes: how ...'); ``None`` when no alias fits."""
    low = _clean(title).lower()
    if low in SECTION_ALIASES:
        return SECTION_ALIASES[low]
    words = re.findall(r"[^\W_]+", _ascii(low))
    for n in range(len(words), 0, -1):
        key = " ".join(words[:n])
        if key in SECTION_ALIASES:
            return SECTION_ALIASES[key]
    return None


def split_buildtxt(text: str, w: "Warnings | None" = None) -> tuple[dict, dict]:
    """(en-têtes, sections) d'un build.txt : en-têtes avant le premier '##' (lignes '#' acceptées), puis sections.

    A header that is not an alias (even by its leading words) is stored as ``_name``, which nothing reads; when ``w`` is
    given each non-empty one is warned about, with the accepted names."""
    head: dict[str, str] = {}
    sections: dict[str, list[str]] = {}
    cur = None
    for line in text.splitlines():
        s = re.match(r"^\s*##\s*(.+?)\s*$", line)
        if s:
            cur = _section_key(s.group(1)) or "_" + _clean(s.group(1)).lower()
            sections.setdefault(cur, [])
            continue
        if cur:
            sections[cur].append(line)
            continue
        h = _header(line)
        if h:
            head.setdefault(*h)
    if w is not None:
        for k, v in head.items():
            if k.startswith("_") and v.strip() and (near := _near_header(k[1:])) is not None:
                hint = f"did you mean '{near}'? " if near else ""
                w.add("headers", f"header '{k[1:]}' inconnu : ligne ignorée. Fix: {hint}use one of the accepted names: {', '.join(sorted(HEADER_ALIASES))}")
        for k, lines in sections.items():
            if k.startswith("_") and any(x.strip() for x in lines):
                w.add("sections", f"section '## {k[1:]}' inconnue : {sum(1 for x in lines if x.strip())} ligne(s) ignorée(s). "
                                  f"Fix: use one of the accepted names: {', '.join(sorted(SECTION_ALIASES))}")
    return head, sections


def txt_skills(lines) -> dict | None:
    """Skills grid of a ``## Skills`` section (``Skill: p1, p2, ... p20``, skill POINTS per heroic level); ``None`` when the section is absent (``lines`` is None), ``{}`` for a present section with no skill line (a known grid with 0 ranks)."""
    if lines is None:
        return None
    grid = {}
    for line in lines:
        if ":" in line and not line.lstrip().startswith("#"):
            skill, _, pts = line.partition(":")
            if skill.strip():       # a name with no points stays as [] (a known grid with 0 ranks), as the old export.read_skills kept it
                grid[skill.strip()] = [float(x) if "." in x else int(x) for x in re.findall(r"-?\d+(?:\.\d+)?", pts)]
    return grid


_NONE_WORDS = re.compile(r"^\s*(aucun|aucune|none|no|sans|0)\b", re.I)


def _txt_tomes(value: str | None, context: str) -> dict | None:
    """Tomes d'un en-tête : 'aucun' (zéros), 'STR 8, DEX 8', ou un entier pour toutes ; None si non déclaré.

    ``context`` = texte des en-têtes (pour 'sans tome', 'aucun tome' dans une ligne de description).
    """
    if value is not None:
        if _NONE_WORDS.match(value):
            return {a: 0 for a in ABILITIES}
        found = {}
        # a header that opens with a number ('+8 STR +6 DEX') is number-first: read it before the name-first form, which would
        # otherwise take 'STR +6' across the space and shift every number onto the previous ability (engine loop 97)
        num_first = bool(re.match(r"\s*\+?\d", value))
        if num_first:
            for m in _NUM_FIRST_RE.finditer(value):
                for t in _STAT_TOKEN.finditer(m.group(2)):
                    found[_ability(t.group(1))] = int(m.group(1))
        for m in re.finditer(_STAT_TOKEN.pattern + r"\s*[:=+]?\s*\+?(\d+)", value, re.I):
            if num_first:
                found.setdefault(_ability(m.group(1)), int(m.group(2)))
            else:
                found[_ability(m.group(1))] = int(m.group(2))
        # number before the name ('+8 STR, +8 DEX') and one number for a list of names ('STR/DEX/CON 8')
        for m in _NUM_FIRST_RE.finditer(value):
            for t in _STAT_TOKEN.finditer(m.group(2)):
                found.setdefault(_ability(t.group(1)), int(m.group(1)))
        for m in re.finditer(r"((?:" + _STAT_TOKEN.pattern + r"\s*[/,&+]\s*)+" + _STAT_TOKEN.pattern + r")\s*[:=+]?\s*\+?(?P<n>\d+)", value, re.I):
            for t in re.finditer(_STAT_TOKEN.pattern, m.group(1), re.I):
                found[_ability(t.group(1))] = int(m.group("n"))
        if found:
            return found
        if re.search(_STAT_TOKEN.pattern, value, re.I):
            return None
        m = re.search(r"\b(\d+)\b", value)
        return {a: int(m.group(1)) for a in ABILITIES} if m else None
    if re.search(r"\b(aucuns? tomes?|sans (?:past li(?:fe|ves) ni )?tomes?|no tomes?)\b", context, re.I):
        return {a: 0 for a in ABILITIES}
    return None


def _txt_past_lives(value: str | None, section: list[str] | None, context: str):
    """Vies passées d'un en-tête ou d'une section : liste ``[(nom, n)]`` ; ``[]`` = aucune ; None = non déclaré."""
    text = value if value is not None else "\n".join(section or [])
    if value is None and not section:
        if re.search(r"(sans|aucune?|no) past li(?:fe|ves)", context, re.I):
            return []
        # 2026-12-08 loop 8 fix: "past lives?" never matched the singular "1 past life Wizard", and a bare "$" matched only at the end of
        # the whole header text, so a mention ending its line was lost: both forms are real descriptions of a build header.
        found = re.findall(r"(\d)\s+past li(?:fe|ves?)\s+([A-Z][\w' -]+?)(?=\s*[(,;.]|(?m:$))", context)
        return [(n, int(c)) for c, n in found] or None
    if _NONE_WORDS.match(text.strip()) or not text.strip():
        return []
    pairs = []
    for chunk in re.split(r"[,;/|\n]", text):
        count_first = [(m.group(2), m.group(1)) for m in re.finditer(r"(\d)\s*[x ]\s*([A-Za-z][A-Za-z' \-]+?)(?=\s*\d\s*x\s*[A-Za-z]|$)", chunk)] if re.match(r"\s*\d\s*x\s*[A-Za-z]", chunk) else []
        found = count_first or [(m.group(1), m.group(2)) for m in re.finditer(r"([A-Za-z][A-Za-z' :\-]*?)\s*[x(:]?\s*(\d)\)?(?!\w)", chunk)]
        if not found:       # the "N x Name" form
            found = [(m.group(2), m.group(1)) for m in re.finditer(r"(\d)\s*[x ]\s*([A-Za-z][A-Za-z' \-]+)", chunk)]
        for name, n in found:
            name = re.sub(r"^(class|race|epic|iconic)\s*:\s*", "", _clean(name), flags=re.I)
            if name:
                pairs.append((name, int(n)))
    return pairs


def _txt_guild(head: dict) -> dict:
    """``{"guild_level": int, "apply_guild_buffs": bool}`` of the headers that are present and readable (else nothing)."""
    out: dict = {}
    if (m := re.match(r"\s*(\d+)", head.get("guild_level", ""))):
        out["guild_level"] = int(m.group(1))
    flag = head.get("apply_guild_buffs", "").strip().lower()
    if flag:
        out["apply_guild_buffs"] = flag not in ("no", "false", "0", "off", "non")
    return out


def _txt_draft(text: str) -> dict:
    """Brouillon d'un build.txt (format templates/build-template.txt et ses variantes d'auteur)."""
    w = Warnings()
    head, sections = split_buildtxt(text, w)
    context = "\n".join(f"{k}: {v}" for k, v in head.items() if k != "name")    # a title is not a declaration ("no tomes" in a name)
    split = []
    for part in re.split(r"[/,]", head.get("classes", "")):
        m = re.match(r"\s*(\d+)\s+(.+?)\s*$", part)
        if m:
            split.append((m.group(2), int(m.group(1))))
    order = re.sub(r"^\s*\([^)]*\)\s*:?\s*", "", head.get("level_order", ""))
    segments = parse_segments(re.split(r"[|;,]", order)) if order else None
    pb_text = head.get("point_buy", "")
    pb = int(m.group(1)) if (m := re.match(r"\s*(\d+)", pb_text)) else None
    if pb is None:
        desc = "\n".join(v for k, v in head.items() if k != "name")
        m = re.search(r"\b(\d{2})\s*(?:points|pts?)\b", desc, re.I)
        pb = int(m.group(1)) if m else None   # [D] "first life, 32 points" dans une ligne de description
    stats = parse_base_stats(head.get("base_stats", "")) or parse_base_stats(pb_text)
    ups = parse_level_ups(head["level_ups"]) if head.get("level_ups") else None
    if not ups:   # phrase libre dans une ligne de commentaire : "... Montees de caracteristique +1 CHA aux niveaux 4, 8"
        m = re.search(r"(?:montees? de caracteristiques?|ability (?:increases|level[- ]?ups))\s*:?([^\n]*)",
                      _ascii(context), re.I)
        ups = parse_level_ups(m.group(1)) if m else None
    raw_feats = parse_feat_lines("\n".join(sections.get("feats", [])))
    levels = [f["level"] for f in raw_feats if f["level"]]
    num = lambda k: int(m.group(1)) if (m := re.match(r"\s*(\d+)", head.get(k, ""))) else None
    if head.get("level") and num("level") is None:
        w.add("level", f"niveau illisible : '{head['level']}' (pas de chiffre en tête), {DEFAULT_LEVEL} par défaut. "
                       f"Fix: write the level as a number, e.g. 'Level: 30'")
    stances = [_clean(s) for s in re.split(r"[,;]", head["stances"]) if _clean(s)] if head.get("stances") else []
    return {
        "name": head.get("name", "build"), "source": "buildtxt", "url": head.get("url"), "date": head.get("date"),
        "game_update": head.get("game_update"), "race": head.get("race"), "alignment": head.get("alignment"),
        "level": num("level") or DEFAULT_LEVEL, "feat_max_level": max(levels) if levels else None,
        "split": split, "segments": segments, "point_buy": pb, "base_stats": stats, "level_ups": ups,
        "tomes": _txt_tomes(head.get("tomes"), context), "racial_ap": num("racial_ap"),
        "universal_ap": num("universal_ap"), "destiny_points": num("destiny_points"),
        "past_lives": _txt_past_lives(head.get("past_lives"), sections.get("past_lives"), context),
        "raw_feats": raw_feats, "enh_text": "\n".join(sections.get("enhancements", [])),
        "dest_text": "\n".join(sections.get("destinies", [])), "reaper_text": "\n".join(sections.get("reaper", [])),
        "gear_text": "\n".join(sections.get("gear", [])).strip() or None, "stances": stances,
        "raw": {"headers": head, "notes": "\n".join(sections.get("notes", [])).strip() or None,
                # the guild settings of an exported .DDOBuild (``Guild Level:`` / ``Apply Guild Buffs:``): read by ddobuild_import.file_scenario
                **_txt_guild(head),
                # the author's spell list ('## Spells', one {Name} per spell) and rotation ('## Rotation'): read by spells.known_spells / build_rotation
                "spells_text": "\n".join(sections.get("spells", [])).strip() or None,
                "rotation_text": "\n".join(sections.get("rotation", [])).strip() or None,
                # the '## Skills' grid (points per heroic level), as export.load_exported reads it; absent = the stats keep their assumed ranks [D]
                **({"skills_grid": g} if (g := txt_skills(sections.get("skills"))) is not None else {})},
        "_warnings": w,
    }


def load_buildtxt(ref, data=None) -> Build:
    """Charge un build.txt : chemin d'un fichier ou texte déjà lu (voir templates/build-template.txt)."""
    p = Path(str(ref)) if "\n" not in str(ref) else None
    text = p.read_text(encoding="utf-8") if p and p.is_file() else str(ref)
    draft = _txt_draft(text)
    pre = draft.pop("_warnings")
    build = _finish(draft, data)
    build.warnings = pre.items + build.warnings
    if p and p.is_file():
        build.name = build.name or p.stem
        build.raw["file"] = str(p)
    return build


# --------------------------------------------------------------------------- point d'entrée

def _is_hub_ref(ref: str) -> bool:
    """Vrai pour un JSON existant, un id ddobuildhub (8+ caractères hexadécimaux) ou une URL qui en contient un."""
    p = Path(ref) if "\n" not in ref and len(ref) < 400 else None
    if p and p.is_file():
        return p.suffix.lower() == ".json"
    return bool(re.search(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){0,3}", ref.lower())) and "\n" not in ref and not ref.endswith(".txt")


def _is_txt_ref(ref: str) -> bool:
    """Vrai pour un fichier existant non JSON, ou pour un texte contenant des lignes (build.txt déjà lu)."""
    p = Path(ref) if "\n" not in ref and len(ref) < 400 else None
    return bool(p and p.is_file() and p.suffix.lower() not in (".json", ".ddobuild")) or ("\n" in ref and "Race" in ref)


def load_ddobuild(ref, data=None) -> Build:
    """Load a ``.DDOBuild`` file (DDO Builder save). The importer is found by name at call time (``importlib``, not an import statement:
    ``ddobuild_import`` imports this module, so a module-level import would be a cycle and a late import would raise the import debt)."""
    try:
        return importlib.import_module(__package__ + ".ddobuild_import").load(ref, data=data)
    except ParseError as exc:
        raise ValueError(f"{str(ref)[:80]!r} is not a readable DDO Builder file ({exc}). Fix: export the character again from DDO Builder (.DDOBuild).") from exc


def _is_ddobuild_ref(ref: str) -> bool:
    """True for a single-line path that ends in ``.DDOBuild`` (any case)."""
    return "\n" not in ref and len(ref) < 400 and ref.lower().endswith(".ddobuild")


LOADERS: dict[str, Callable] = {"ddobuildhub": load_ddobuildhub, "buildtxt": load_buildtxt, "ddobuild": load_ddobuild}
DETECTORS: dict[str, Callable[[str], bool]] = {"ddobuild": _is_ddobuild_ref, "buildtxt": _is_txt_ref, "ddobuildhub": _is_hub_ref}


def load(ref, data=None, kind: str | None = None) -> Build:
    """Charge un build : id ddobuildhub (8+ caractères), chemin d'un fichier de la KB (*.json), fichier build.txt ou texte.

    ``kind`` force un loader de ``LOADERS`` ; sinon ``DETECTORS`` (dans l'ordre) choisit. ``data`` = ``Data`` du
    cache (par défaut ``cache.load()``).
    """
    if kind:
        return LOADERS[kind](ref, data)
    if isinstance(ref, dict):
        return load_ddobuildhub(ref, data)
    text = str(ref)
    for name, detect in DETECTORS.items():
        if detect(text):
            return LOADERS[name](ref if name != "ddobuildhub" else text, data)
    raise ValueError(f"format de build non reconnu : {text[:80]!r}")


# --------------------------------------------------------------------------- structure completeness

#: Thresholds of :func:`structure_completeness`: (value, evidence letter, source). Evidence letters: E exact, M modelled, C calibrated, D default.
STRUCTURE_PARAMS = {
    "min_feats": (5, "D", "a level-36 sheet owns about 25 feats (class, general, epic, racial, past-life); fewer than 5 resolved feats means the feat list was "
                          "prose or empty on the source page, not a real build (audit 2026-11 over the 125 builds of data/builds: the 4 stub pages parse 0 or 3 feats, one partial "
                          "prose page parses 4, every other build parses 7 or more). Scaled by level / 36 below level 36"),
    "min_enhancement_ap": (40, "D", "half of the 80 AP of the heroic budget (HEROIC_AP): below it the enhancement trees were not parsed (stub pages parse 0; the lowest "
                                    "parsed build of data/builds spends 60). Scaled by level / 36 below level 36"),
}
#: Flag of a build whose feat or enhancement list was not parsed: never ranked, never scored for leveling.
FLAG_UNPARSED_STRUCTURE = "unparsed_structure"


def structure_completeness(build: Build) -> dict:
    """Did the feats and enhancement trees of ``build`` parse into a structure that can be scored? [D: thresholds in ``STRUCTURE_PARAMS``]

    Returns ``{"complete", "flags", "reasons", "feats", "enhancements", "enhancement_ap", "destinies", "destiny_points", "thresholds"}``. A build
    with no resolved feats or no enhancement points is a stub (the source page carries prose only): the engine would price a naked character and
    guess its engine from the ability scores, so callers must exclude it (``flags`` = [``FLAG_UNPARSED_STRUCTURE``]). Destinies are counted but
    never gate: several complete builds declare none.
    """
    scale = min(1.0, max(0.0, float(build.level or DEFAULT_LEVEL) / DEFAULT_LEVEL))
    min_feats = STRUCTURE_PARAMS["min_feats"][0] * scale
    min_ap = STRUCTURE_PARAMS["min_enhancement_ap"][0] * scale
    n_feats = len(build.feats or [])
    ap = sum(ap_spent(build.enhancements or []).values())
    dp = sum(ap_spent(build.destinies or []).values())
    reasons = []
    if n_feats < min_feats:
        reasons.append(f"{n_feats} feat(s) parsed (at least {min_feats:g} expected)")
    if ap < min_ap:
        reasons.append(f"{ap} enhancement AP parsed over {len(build.enhancements or [])} entries (at least {min_ap:g} expected)")
    return {"complete": not reasons, "flags": [FLAG_UNPARSED_STRUCTURE] if reasons else [], "reasons": reasons, "feats": n_feats,
            "enhancements": len(build.enhancements or []), "enhancement_ap": ap, "destinies": len(build.destinies or []),
            "destiny_points": dp, "thresholds": {"min_feats": min_feats, "min_enhancement_ap": min_ap}}


def _summary(b: Build) -> str:
    """Résumé lisible d'un build (CLI)."""
    lines = [f"{b.name} ({b.source}, {b.game_update or 'update ?'})",
             f"  {b.race} / {b.alignment} / niveau {b.level} / {dict(b.class_levels)}",
             f"  point buy {b.point_buy}, base {b.base_stats}, montées {len(b.ability_level_ups)}, tomes {b.tomes}",
             f"  dons {len(b.feats)}, améliorations {len(b.enhancements)}, destinées {len(b.destinies)}, "
             f"reaper {len(b.reaper)}, vies passées { {k: sum(v.values()) for k, v in b.past_lives.items()} }",
             f"  AP {b.raw.get('ap_spent', {}).get('total')}/{b.raw.get('ap_spent', {}).get('budget')}, "
             f"destinée {b.raw.get('ap_spent', {}).get('destiny_total')}/{b.raw.get('ap_spent', {}).get('destiny_budget')}"]
    lines += [f"  ! {x}" for x in b.warnings]
    return "\n".join(lines)


def main(argv=None) -> int:
    """CLI : résumé d'un build (--json pour la structure complète) ou audit de tous les builds (--audit)."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    data = _load_data()
    if "--audit" in argv:
        for f in sorted(BUILDS_DIR.glob("*.json")):
            b = load(str(f), data)
            print(f"{f.stem[:8]}\t{len(b.warnings)}\t{b.name[:60]}")
        return 0
    refs = [a for a in argv if not a.startswith("--")]
    if not refs:
        print(__doc__)
        return 1
    b = load(refs[0], data)
    print(json.dumps(b.to_dict(), ensure_ascii=False, indent=1) if "--json" in argv else _summary(b))
    return 0


if __name__ == "__main__":
    sys.exit(main())
