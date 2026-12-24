"""Équipement : champ ``gear`` de ddobuildhub vers des Effect (contrat §4).

Pipeline :

1. :func:`parse` lit le texte (export DDO Builder : ``[Jeu]``, ``{Objet}``, augments
   indentés, ``<Filigree>`` / ``<ArtifactFiligree>``) ;
2. :func:`resolve` apparie chaque ligne aux données (cascade exacte -> normalisée ->
   choix internes de l'objet -> alias -> flou gardé), place les objets dans les
   emplacements, affecte les augments aux slots, résout les ``Buff`` d'objets via
   ``ItemBuffs`` (Value1, BonusType, Item, Ignore, ApplyToWeaponOnly, valeurs
   négatives), recompte les sets par pièces et applique les filigranes ;
3. :func:`coverage_report` / :func:`format_report` mesurent la couverture par build.

Règles du Builder reprises (``src#maint-ddobuilder-moteur`` §6, ``src#maint-equipement-parsing``) :
tous les effets sont d'origine ``item`` ; la source d'un effet d'objet est le nom de
l'objet (suffixe espace pour ``Ring2``/``Weapon2``, afin que deux exemplaires
identiques ne fusionnent pas) ; un augment est nommé ``objet : type de slot : augment`` ;
un set applique tous ses paliers dont ``count`` <= pièces portées.

Un appariement flou n'est jamais accepté s'il change un chiffre (``+16`` contre ``+6``),
un qualificatif (Legendary, Lesser, Lamordia Dolorous/Woeful...) ou un mot entier.
Aucun print hors CLI.
"""
from __future__ import annotations

import copy
import difflib
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Emplacements physiques d'un type d'objet (EquipmentSlot du .item -> emplacements du build).
PHYSICAL_SLOTS = {"Ring": ["Ring1", "Ring2"]}
# Emplacements dont l'effet d'objet porte un suffixe espace (Builder : évite la fusion de deux exemplaires).
SPACED_SLOTS = {"Ring2", "Weapon2"}
# Slots d'augments que le Builder ajoute lui-même à chaque objet (equipement-parsing §5).
REAPER_SLOT = {"Helmet": "Reaper Helmet", "Necklace": "Reaper Necklace", "Trinket": "Reaper Trinket",
               "Cloak": "Reaper Cloak", "Belt": "Reaper Belt", "Goggles": "Reaper Goggles",
               "Gloves": "Reaper Gloves", "Boots": "Reaper Boot", "Bracers": "Reaper Bracers",
               "Armor": "Reaper Armor", "Ring": "Reaper Ring"}
DYNAMIC_SLOTS = ("Mythic", "Deck Curse")
MAX_FILIGREE, MAX_ARTIFACT_FILIGREE = 20, 10          # [E] src#maint-ddobuilder-moteur §6.4
FUZZY_CUTOFF = 0.90                                    # [D] seuil de similarité du flou (equipement-parsing §7)
TYPO_TOKEN_RATIO = 0.85                                # [D] un mot remplacé doit ressembler à l'original (faute de frappe)
SHIELD_TYPES = ("Buckler", "Small Shield", "Large Shield", "Tower Shield", "Orb", "Rune Arm", "RuneArm")   # the cache spells the craftable rune arms "RuneArm" (wear.RUNE_ARM_TYPES lists both)

# Qualificatifs qui changent les chiffres : jamais acceptés dans un écart flou.
_QUALIFIERS = {
    "legendary", "epic", "heroic", "lesser", "greater", "minor", "major", "superior", "improved", "perfect",
    "melancholic", "dolorous", "miserable", "woeful", "quality", "insightful", "exceptional", "deadly",
    "least", "mighty", "supreme", "flawless", "radiant", "ancient", "primal",
}
_ABBREVIATIONS = {"crit": "critical", "dmg": "damage", "dam": "damage", "res": "resistance", "resist": "resistance",
                  "amp": "amplification", "pen": "penetration", "dc": "dcs"}
_ROMAN = re.compile(r"^[ivx]{1,5}$")

_HEADER_RE = re.compile(r"^\s*\[([^\[\]]*)\]\s*$")
_ITEM_RE = re.compile(r"^\{([^{}]*)\}")
_AUG_RE = re.compile(r"^(?: {2,}|\t+)\{([^{}]*)\}(?:[ \t]*\[level (\d+)\])?(?:[ \t]*\[slot ([^\[\]{}]+?)\])?")
_FIL_RE = re.compile(r"^<(Artifact)?Filigree>\s*\{([^{}]*)\}")
_RARE_RE = re.compile(r"(?:\s*[\(\[]\s*rare\s*[\)\]]\s*$)|(?:^\s*rare\s*:\s*)", re.I)
# "Slot: Item -> where it drops" lines (second layout seen on ddobuildhub, build 134f9a8f) and unbraced filigree lines.
_SLOT_WORDS = ("Helmet", "Necklace", "Trinket", "Cloak", "Belt", "Goggles", "Gloves", "Boots", "Bracers", "Armor",
               "MainHand", "OffHand", "Ring1", "Ring2", "Quiver", "Weapon1", "Weapon2")
_SLOTLINE_RE = re.compile(r"^(" + "|".join(_SLOT_WORDS) + r")\s*:\s*(.+?)\s*(?:->.*)?$")
SLOTLINE_MIN = 3        # [D] distinct slot words needed before "Slot: Item" lines are read as a gear list
_PLAIN_FIL_RE = re.compile(r"^(Artifact)?Filigree\s*:\s*(\S.*?)\s*$")


# --------------------------------------------------------------------------- Parsing

def parse(text: str) -> list[dict]:
    """Texte du champ gear -> entrées ``{slot_header, item, augments, filigrees, artifact_filigrees, line}``.

    ``slot_header`` est le nom du jeu d'équipement (``[Standard]``), pas un emplacement. Les filigranes
    suivent les objets dans le texte : ils sont rattachés à la dernière entrée du jeu en cours (ils
    appartiennent en fait au jeu entier, :func:`resolve` les regroupe par jeu). Les lignes de prose sont ignorées.
    """
    entries: list[dict] = []
    header = None
    current = None
    lines = (text or "").splitlines()
    # "Slot: Item -> source" lines count as a gear list only from SLOTLINE_MIN distinct slots on (prose also says "Boots: ...").
    slot_lines = len({m.group(1) for m in map(_SLOTLINE_RE.match, lines) if m}) >= SLOTLINE_MIN
    for number, raw_line in enumerate(lines, start=1):
        line = raw_line.rstrip("\r\n")
        m = _HEADER_RE.match(line)
        if m:
            header, current = m.group(1).strip(), None
            continue
        m = _FIL_RE.match(line)
        if m:
            if current is None:
                current = _new_entry(header, "", number)
                entries.append(current)
            _add_filigree(current, bool(m.group(1)), m.group(2))
            continue
        m = _ITEM_RE.match(line)
        if m:
            current = _new_entry(header, m.group(1).strip(), number)
            entries.append(current)
            continue
        m = _PLAIN_FIL_RE.match(line)
        if m and slot_lines:
            if current is None:
                current = _new_entry(header, "", number)
                entries.append(current)
            _add_filigree(current, bool(m.group(1)), m.group(2))
            continue
        m = _SLOTLINE_RE.match(line) if slot_lines else None
        if m:
            current = _new_entry(header, m.group(2).strip(), number)
            current["declared_slot"] = m.group(1)
            entries.append(current)
            continue
        m = _AUG_RE.match(line)
        if m and current is not None and current["item"]:
            current["augments"].append(m.group(1).strip())
            # "[level N]" after the brace: the stored SelectedLevelIndex of a level-chosen augment (written by the .DDOBuild importer)
            levels = current.get("augment_levels")
            if m.group(2) is not None and levels is None:
                levels = current["augment_levels"] = [None] * (len(current["augments"]) - 1)
            if levels is not None:
                levels.append(int(m.group(2)) if m.group(2) is not None else None)
            # "[slot Colorless]" after the brace: the slot type the file put the augment in (written by the .DDOBuild importer)
            slot_types = current.get("augment_slot_types")
            if m.group(3) is not None and slot_types is None:
                slot_types = current["augment_slot_types"] = [None] * (len(current["augments"]) - 1)
            if slot_types is not None:
                slot_types.append(m.group(3).strip() if m.group(3) is not None else None)
    return entries


def _new_entry(header, item: str, line: int) -> dict:
    """Entrée vide au format du contrat (+ ``rare_filigrees``, extension)."""
    return {"slot_header": header, "item": item, "augments": [], "filigrees": [],
            "artifact_filigrees": [], "rare_filigrees": [],
            "rare_flags": {"filigrees": [], "artifact_filigrees": []}, "line": line}


def _add_filigree(entry: dict, artifact: bool, text: str) -> None:
    """Ajoute un filigrane (marque « rare » si le texte l'indique : ``(Rare)``, ``[Rare]``, ``Rare:``)."""
    name = text.strip()
    rare = bool(_RARE_RE.search(name))
    if rare:
        name = _RARE_RE.sub("", name).strip()
        entry["rare_filigrees"].append(name)
    key = "artifact_filigrees" if artifact else "filigrees"
    entry[key].append(name)
    entry.setdefault("rare_flags", {"filigrees": [], "artifact_filigrees": []})[key].append(rare)


def gear_sets(entries: list[dict]) -> list:
    """Noms des jeux d'équipement dans l'ordre d'apparition (``None`` = texte sans en-tête)."""
    seen: list = []
    for e in entries:
        if e["slot_header"] not in seen:
            seen.append(e["slot_header"])
    return seen


# --------------------------------------------------------------------------- Normalisation et appariement

def _strip_accents(text: str) -> str:
    """Retire les accents (NFKD). An ASCII text has none and NFKD leaves it as is (engine loop 36: the name indexes call this once per item name)."""
    if text.isascii():
        return text
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def norm(text: str, abbreviations: bool = False) -> str:
    """Forme normalisée d'un nom : minuscules, apostrophes ôtées, ponctuation -> espace (``+`` et ``%`` gardés)."""
    s = _strip_accents(text.replace("’", "'").replace("‘", "'").replace("`", "'")).lower()
    s = s.replace("'", "")
    s = re.sub(r"[^a-z0-9+%]+", " ", s).strip()
    if abbreviations:
        s = " ".join(_ABBREVIATIONS.get(tok, tok) for tok in s.split())
    return s


def _numeric_tokens(tokens: list[str]) -> Counter:
    """Mots contenant un chiffre ou un chiffre romain : ils doivent être identiques dans un appariement flou."""
    return Counter(t for t in tokens if any(c.isdigit() for c in t) or _ROMAN.match(t))


def safe_variant(a: str, b: str) -> bool:
    """Vrai si deux noms normalisés ne diffèrent que par une faute de frappe, sans changer de chiffre ni de qualificatif.

    Refuse : chiffres ou chiffres romains différents (+16/+6), qualificatif en jeu (Legendary, Dolorous/Woeful...),
    mot inséré ou supprimé, mot remplacé par un mot trop différent (Dreadful/Woeful).
    """
    ta, tb = a.split(), b.split()
    if _numeric_tokens(ta) != _numeric_tokens(tb):
        return False
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        da, db = ta[i1:i2], tb[j1:j2]
        if tag != "replace" or len(da) != len(db):
            return False
        if any(w in _QUALIFIERS for w in da + db):
            return False
        for x, y in zip(da, db):
            if difflib.SequenceMatcher(None, x, y).ratio() < TYPO_TOKEN_RATIO:
                return False
    return True


#: Hand-curated name aliases (data/gear-aliases.json): ``{kind: [{"from", "to", "evidence", "source"}]}``.
ALIAS_PATH = ROOT / "data" / "gear-aliases.json"
#: Methods that are guesses rather than exact reads: every one is listed in ``coverage["review"]``.
GUESS_METHODS = ("table", "alias", "prefix", "suffix", "nonum", "fuzzy", "guess", "ambiguous")
#: Confidence attached to a method when it is not a similarity score [D] (own judgement, see src#maint-notes-gear).
METHOD_CONFIDENCE = {"exact": 1.0, "norm": 1.0, "choice": 1.0, "table": 0.95, "alias": 0.95, "prefix": 0.90,
                     "suffix": 0.85, "nonum": 0.90}
_ALIAS_CACHE: dict = {}
LOOKUP_MEMO_MAX = 20_000        # [D] entries of a _NameIndex memo before it is cleared, 2026-12-08
#: In-game tooltips print the rolled value after a crafted gem or a mythic bonus ("Sapphire of Dodge +14",
#: "+4 Mythic Power Boost"); the data files only know the base name.
#: A bare trailing "15%" (no "+") is also a written value ("Topaz of Swiftness 15%", I19, game tooltip frame 2026-11 round).
_VALUE_SUFFIX_RE = re.compile(r"(?:\s*(?:\+\d+(?:\.\d+)?%?|\d+(?:\.\d+)?%)\s*$)|(?:^\s*\+\d+(?:\.\d+)?%?\s+)")
#: Filigree names carry their value ("Dreadbringer: +3 Melee Power"); the tooltip prints the name without it (I19).
_NUM_TOKEN_RE = re.compile(r"\+\d+(?:\.\d+)?%?")
#: Tier suffix of the Lamordia / Sun-Moon augment names, lowest tier first (I01).
_TIER_RE = re.compile(r"\s*\((Heroic|Epic|Legendary)\)\s*$")
_TIER_RANK = {"Heroic": 0, "Epic": 1, "Legendary": 2}


def load_aliases(path: Path | None = None) -> dict:
    """Alias table -> ``{kind: {norm(from): entry}}`` (kinds: items, augments, filigrees); empty when the file is absent."""
    path = Path(path) if path else ALIAS_PATH
    key = (str(path), path.stat().st_mtime_ns if path.exists() else 0)
    hit = _ALIAS_CACHE.get(key)
    if hit is None:
        out: dict = {"items": {}, "augments": {}, "filigrees": {}}
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            for kind in out:
                for e in raw.get(kind, []):
                    out[kind][norm(e["from"])] = e
        _ALIAS_CACHE.clear()
        _ALIAS_CACHE[key] = hit = out
    return hit


class _NameIndex:
    """Index d'un dict de noms : exact, normalisé, table d'alias, abréviations, préfixe « nom ( », flou gardé."""

    def __init__(self, names, aliases: dict | None = None, nonum: bool = False):
        self.names = list(names)
        self.exact = {n.strip(): n for n in self.names}
        self.by_norm: dict[str, list[str]] = defaultdict(list)
        self.by_abbrev: dict[str, list[str]] = defaultdict(list)
        self.by_base: dict[str, list[str]] = defaultdict(list)
        for n in self.names:
            self.by_norm[norm(n)].append(n)
            self.by_abbrev[norm(n, True)].append(n)
            base = re.match(r"^(.*?)\s*\([^()]*\)\s*$", n.strip())
            if base:
                self.by_base[norm(base.group(1))].append(n)
        self._norm_keys = list(self.by_norm)
        # filigrees only: name without its "+N" tokens -> names; used only when the key is unique (I19)
        self.by_nonum: dict[str, list[str]] | None = None
        if nonum:
            self.by_nonum = defaultdict(list)
            for n in self.names:
                self.by_nonum[norm(_NUM_TOKEN_RE.sub("", n))].append(n)
        # alias table: only entries whose target exists in the data are live (a stale target is reported by alias_problems)
        self.alias_entries = {k: e for k, e in (aliases or {}).items() if e["to"].strip() in self.exact}
        self.guess: float | None = None
        self._memo: dict = {}                # (text, allow_fuzzy, allow_suffix, guess) -> (names, method); engine loop 14 (a fuzzy miss costs about 25 ms)

    def lookup(self, text: str, allow_fuzzy: bool = True, allow_suffix: bool = False) -> tuple[list[str], str]:
        """Candidats ``(noms, méthode)`` ; méthode ∈ exact | norm | table | alias | prefix | fuzzy | guess | ``""`` (rien).
        Memoised per text and options (the answer is a pure function of them, of the names and aliases of the index, and of ``guess``,
        which is part of the key because ``Index.with_guess`` shares the memo with its copy); the list is a fresh one on every call."""
        key = (text, allow_fuzzy, allow_suffix, self.guess)
        hit = self._memo.get(key)
        if hit is None:
            found, how = self._lookup(text, allow_fuzzy, allow_suffix)
            if len(self._memo) >= LOOKUP_MEMO_MAX:
                self._memo.clear()
            hit = self._memo[key] = (tuple(found), how)
        return list(hit[0]), hit[1]

    def _lookup(self, text: str, allow_fuzzy: bool, allow_suffix: bool) -> tuple[list[str], str]:
        """The unmemoised :meth:`lookup`."""
        t = text.strip()
        if t in self.exact:
            return [self.exact[t]], "exact"
        n = norm(t)
        if len(self.by_norm.get(n, ())) == 1:
            return list(self.by_norm[n]), "norm"
        if n in self.alias_entries:
            return [self.exact[self.alias_entries[n]["to"].strip()]], "table"
        if len(self.by_abbrev.get(norm(t, True), ())) == 1:
            return list(self.by_abbrev[norm(t, True)]), "alias"
        if n in self.by_base:
            return list(self.by_base[n]), "prefix"
        if self.by_nonum is not None:
            # only a text WITHOUT a +N token: a different written number is another (or an obsolete) entry, never silently re-valued
            nn = self.by_nonum.get(norm(t), ()) if not _NUM_TOKEN_RE.search(t) else ()
            if len(nn) == 1:
                return list(nn), "nonum"          # [M] game tooltip omits the +N token; unique over all names (I19)
        stripped = _VALUE_SUFFIX_RE.sub("", t).strip() if allow_suffix else ""
        if stripped and stripped != t:
            if stripped in self.exact:
                return [self.exact[stripped]], "suffix"
            if len(self.by_norm.get(norm(stripped), ())) == 1:
                return list(self.by_norm[norm(stripped)]), "suffix"
            if norm(stripped) in self.alias_entries:      # alias table after the value strip ("Topaz of Damage +11", I19)
                return [self.exact[self.alias_entries[norm(stripped)]["to"].strip()]], "suffix"
            if norm(stripped) in self.by_base:            # tier-less name with a written value ("Melancholic False Life +57", I01)
                return list(self.by_base[norm(stripped)]), "suffix"
        if allow_fuzzy:
            for close in difflib.get_close_matches(n, self._norm_keys, n=3, cutoff=FUZZY_CUTOFF):
                if safe_variant(n, close) and len(self.by_norm[close]) == 1:
                    return list(self.by_norm[close]), "fuzzy"
            if self.guess is not None and self.guess < FUZZY_CUTOFF:
                # opt-in lower cutoff: same safety test, so only a typo-sized change is ever accepted
                for close in difflib.get_close_matches(n, self._norm_keys, n=3, cutoff=self.guess):
                    if safe_variant(n, close) and len(self.by_norm[close]) == 1:
                        return list(self.by_norm[close]), "guess"
        return [], ""

    def suggest(self, text: str, limit: int = 3) -> list[dict]:
        """Closest names for a text that did not resolve: ``[{name, score, safe}]`` (``safe`` = would pass safe_variant)."""
        n = norm(text)
        out = []
        for close in difflib.get_close_matches(n, self._norm_keys, n=limit, cutoff=0.6):
            out.append({"name": self.by_norm[close][0], "score": round(difflib.SequenceMatcher(None, n, close).ratio(), 3),
                        "safe": safe_variant(n, close) and len(self.by_norm[close]) == 1})
        return out


class _Index:
    """Index d'un objet ``Data`` pour l'appariement (construit une fois par ``Data``)."""

    def __init__(self, data):
        self.data = data
        aliases = load_aliases()
        self.items = _NameIndex(data.items, aliases["items"])
        self.augments = _NameIndex(data.augments, aliases["augments"])
        self.filigrees = _NameIndex(data.filigrees, aliases["filigrees"], nonum=True)
        self.match_memo: dict = {}           # ``_match_entry`` templates (engine loop 48); shared by the ``with_guess`` copies, dies with the index

    def with_guess(self, guess: float | None) -> "_Index":
        """Shallow copy whose three name indexes accept typo-sized matches down to similarity ``guess`` (``None`` = off)."""
        if guess is None:
            return self
        clone = copy.copy(self)
        for kind in ("items", "augments", "filigrees"):
            sub = copy.copy(getattr(self, kind))
            sub.guess = guess
            setattr(clone, kind, sub)
        return clone


_INDEX_CACHE: dict = {}


def _index_for(data) -> _Index:
    """Index mémoïsé pour ``data`` (la référence à ``data`` est gardée pour éviter la réutilisation d'un ``id``)."""
    _merge_extra_items(data)
    hit = _INDEX_CACHE.get(id(data))
    if hit is None or hit[0] is not data:
        hit = (data, _Index(data))
        _INDEX_CACHE.clear()
        _INDEX_CACHE[id(data)] = hit
    return hit[1]


def _load_data(data):
    """``data`` ou le cache chargé, with the extra items of ``itemsources.extra_items()`` merged in (round 7, design 4.2).

    The merge is done once per ``Data`` object (never overrides an item of the cache, so the 8887 cache items are unchanged); the
    extra items must carry the cache item schema (``name``, ``min_level``, ``slots``, ``buffs``, ``aug_slots``, ``sets``,
    ``requirements``). ``itemsources`` is imported behind a guard: the module is produced by another package and may be absent, or may
    raise while loading its files; in both cases the data is returned as it is and ``extra_items_status(data)`` says why."""
    if data is None:
        from ddoengine import cache
        data = cache.load()
    _merge_extra_items(data)
    return data


EXTRA_ATTR = "_r7_extra_items"


def _apply_local_corrections(data) -> None:
    """Fallback for ``Data`` objects not built by ``cache.load()`` (which applies ``ddoengine/corrections.py`` itself): sourced local
    corrections of upstream data, applied once per ``Data`` object and idempotent."""
    try:
        from . import corrections
        if getattr(data, corrections.APPLIED_ATTR, None) is not None:
            return                                    # already applied to this object: keep the memoised index (perf, 2026-11-20)
        if corrections.apply_corrections(data).get("applied"):
            _INDEX_CACHE.clear()                      # a name index built before a slot/set correction would be stale
    except Exception:  # noqa: BLE001 - a broken corrections file must not break every gear lookup
        pass


def _merge_extra_items(data) -> None:
    """Merge ``itemsources.extra_items()`` into ``data.items`` once; the outcome is kept on ``data`` (``extra_items_status``)."""
    _apply_local_corrections(data)                    # video round 2026-11-20: data/data-corrections.json, once per Data object
    if getattr(data, EXTRA_ATTR, None) is not None:
        return
    status = {"merged": [], "skipped": [], "error": None}
    try:
        setattr(data, EXTRA_ATTR, status)             # set first: an import cycle or a re-entrant call never merges twice
    except AttributeError:                            # a frozen or slotted stand-in: nothing to merge into
        return
    try:
        from . import itemsources
        extra = itemsources.extra_items()
    except Exception as exc:  # noqa: BLE001 - a broken data file must not break every gear lookup
        status["error"] = f"itemsources.extra_items failed: {exc!r}"
        return
    if not isinstance(getattr(data, "items", None), dict):
        status["error"] = "data has no items dict"            # a test stand-in: nothing to merge into
        return
    if isinstance(extra, list):
        extra = {e.get("name"): e for e in extra if isinstance(e, dict) and e.get("name")}
    for name, item in sorted((extra or {}).items()):
        if not isinstance(item, dict):
            continue
        if name in data.items:
            status["skipped"].append(name)            # the cache wins: an extra item never overrides a parsed one
            continue
        row = dict(item)
        row.setdefault("name", name)
        row.setdefault("slots", [])
        row.setdefault("buffs", [])
        row.setdefault("effects", [])
        row.setdefault("set_bonuses", list(row.get("sets") or []))   # the cache keys its set membership ``set_bonuses``
        row.setdefault("augment_slots", list(row.get("aug_slots") or []))
        row["extra"] = True
        data.items[name] = row
        status["merged"].append(name)
    if status["merged"]:
        _INDEX_CACHE.clear()                          # a name index built before the merge would not know the new items


def extra_items_status(data=None) -> dict:
    """What the merge of ``itemsources.extra_items()`` did on ``data``: ``{merged: [names], skipped: [names], error: str | None}``."""
    data = _load_data(data)
    return dict(getattr(data, EXTRA_ATTR, None) or {"merged": [], "skipped": [], "error": "not merged"})


def _pick(found: list[str], how: str) -> tuple[str | None, str]:
    """Choix du candidat : un préfixe commun à plusieurs niveaux d'objet est ``ambiguous`` (jamais silencieux)."""
    if not found:
        return None, ""
    if how == "prefix" and len(found) > 1:
        return found[0], "ambiguous"
    return found[0], how


def match_item(name: str, data=None) -> tuple[str | None, str]:
    """Nom de lecture d'un objet -> ``(nom exact dans data.items, méthode)`` ; ``(None, "")`` si introuvable.

    Méthode ``ambiguous`` : le nom sans suffixe « (...) » correspond à plusieurs variantes (niveaux) ; la
    première est renvoyée, mais l'appariement est compté « flou » et signalé par :func:`resolve`.
    """
    found, how = _index_for(_load_data(data)).items.lookup(name)
    return _pick(found, how)


def match_filigree(name: str, data=None) -> tuple[str | None, str]:
    """Nom de lecture d'un filigrane -> ``(nom exact dans data.filigrees, méthode)``."""
    found, how = _index_for(_load_data(data)).filigrees.lookup(name)
    return (found[0], how) if found else (None, "")


# --------------------------------------------------------------------------- Résolution des Buff d'objets

def _slot_number(slot: str | None) -> int | None:
    """1 / 2 pour ``Weapon1`` / ``Weapon2`` ; ``None`` sinon."""
    return {"Weapon1": 1, "Weapon2": 2}.get(slot)


# [E] weapon enchantments whose ItemBuffs template lacks ApplyToWeaponOnly but which belong to the weapon carrying them: Keen and Impact ("the base
# critical threat range of this weapon is doubled"), Righteous ("this weapon is imbued"), Elasticity ("this bow is strung"), Seeker and Deadly (weapon
# enchantments, critical / damage bonus of the weapon). Without the binding the effect hit the other hand too. ItemBuffs text, 2026-12-16
# Loop 133 adds Greater Chimera's Ferocity (+7) and Mark of Sentinel (+10), both Weapon_Enchantment bonuses carried only by Epic Chimera's Fang, and
# SerratedDwarvenAxe / SerratedDagger (+1 19-20 critical multiplier, "this weapon's edge is jagged"). ItemBuffs text, 2026-12-16
_WEAPON_BOUND_BUFFS = frozenset({"Keen", "Impact", "Seeker", "Deadly", "Righteous", "Elasticity", "Greater Chimera's Ferocity", "Mark of Sentinel",
                                 "SerratedDwarvenAxe", "SerratedDagger"})


def _pick_variant(variants: list[dict], buff: dict, occurrence: int, occurrences: int) -> dict:
    """Choisit la variante d'un ``Type`` d'ItemBuffs dupliqué (5 noms) : ordre d'occurrence, puis cohérence."""
    if len(variants) == 1:
        return variants[0]
    if occurrences == len(variants):
        return variants[occurrence]
    wants_placeholder = "value1" in buff

    def score(variant: dict) -> int:
        placeholder = any(_is_placeholder(e) for e in variant["effects"])
        bonus_ok = any(e["bonus"] == buff.get("bonus_type") for e in variant["effects"])
        return 2 * (placeholder == wants_placeholder) + bonus_ok

    return max(variants, key=score)


def _is_placeholder(effect: dict) -> bool:
    """Montant 0 d'un gabarit ``Simple`` à un seul montant : la valeur vient de l'objet (Value1)."""
    return (effect["atype"] in ("", "Simple") and len(effect["amount"]) == 1 and effect["amount"][0] == 0)


def _single_amount(effect: dict) -> bool:
    """Effet ``Simple`` à un seul montant (le seul que ``Value1`` / ``Value2`` peut remplacer)."""
    return effect["atype"] in ("", "Simple") and len(effect["amount"]) == 1


def _uses_value(variant: dict, number: int) -> bool:
    """Le texte du gabarit affiche la valeur de l'objet (``%v1`` / ``%v2``) : elle remplace le montant fixe."""
    return f"%v{number}" in (variant.get("display_text") or "")


def _plain_copy(x):
    """``copy.deepcopy`` for the plain JSON-like values of the cache (exact ``dict`` / ``list`` / ``tuple`` of scalars, nested), without the
    memo bookkeeping of ``deepcopy``; any other type goes through ``copy.deepcopy``. Same result as long as the value shares no sub-object
    with itself (the effect templates, requirements and augment effects of the cache do not; ``tests/engine/test_perf_cache.py``)."""
    t = type(x)
    if x is None or t is bool or t is int or t is float or t is str:
        return x
    if t is dict:
        return {k: _plain_copy(v) for k, v in x.items()}
    if t is list:
        return [_plain_copy(v) for v in x]
    if t is tuple:
        y = [_plain_copy(v) for v in x]
        return x if all(a is b for a, b in zip(x, y)) else tuple(y)
    return copy.deepcopy(x)


def _merge_reqs(first, second):
    """ET de deux ``Req`` (``None`` accepté)."""
    if not first:
        return _plain_copy(second) if second else None
    if not second:
        return first
    return {"all": first["all"] + _plain_copy(second["all"]),
            "one_of": first["one_of"] + _plain_copy(second["one_of"]),
            "none_of": first["none_of"] + _plain_copy(second["none_of"])}


_NUMERAL_ITEM_RE = re.compile(r"[IVX]+")


def canonical_bonus(name: str, table) -> str:
    """Nom exact de ``BonusTypes.xml`` pour ``name`` (casse et espaces de bord tolérés) ; ``name`` si inconnu."""
    if not name or not table or name in table:
        return name
    key = str(name).strip().lower()
    for known in table:
        if str(known).strip().lower() == key:
            return known
    return name


def resolve_buff(buff: dict, variants: list[dict] | None, slot: str | None = None,
                 occurrence: int = 0, occurrences: int = 1, bonustypes=None) -> tuple[list[dict], bool]:
    """Un ``<Buff>`` d'objet + son gabarit ItemBuffs -> ``(effets, chiffré)``.

    Précédence (equipement-parsing §4, ddobuilder-moteur §6) : ``Value1`` remplace un ``Amount`` à 0 ou un
    montant fixe que le texte du gabarit affiche en ``%v1`` (``Value2`` pour le 2e effet à remplir), négatif si
    ``NegativeValues`` ; le ``BonusType`` de l'objet l'emporte sur le ``Bonus`` du gabarit, puis ``Ignore`` ;
    ``Item`` remplace les ``Item`` du gabarit (``Item2`` est ajouté) ; ``ApplyToWeaponOnly`` pose ``weapon`` = 1/2
    selon l'emplacement. ``chiffré`` est faux si le gabarit n'a aucun effet ou garde un montant à remplir.
    """
    if not variants:
        return [], False
    variant = _pick_variant(variants, buff, occurrence, occurrences)
    templates = variant["effects"]
    if not templates:
        return [], False
    weapon_only = bool(variant.get("apply_to_weapon_only", buff.get("apply_to_weapon_only"))) or buff.get("name") in _WEAPON_BOUND_BUFFS
    negative = bool(variant.get("negative_values"))
    out: list[dict] = []
    quantified = True
    filled = 0
    # un gabarit avec un montant à 0 le remplit seul ; sinon le texte %v1 désigne les montants fixes à remplacer
    uses_v1 = _uses_value(variant, 1) and not any(_is_placeholder(t) for t in templates)
    for template in templates:
        effect = _plain_copy(template)
        placeholder = _is_placeholder(effect)
        has_value = "value1" in buff or "value2" in buff
        # [E] Value1 est injectée (Buff::UpdatedEffects) : montant à 0, ou montant fixe dont le texte affiche %v1
        # [M] a Penalty effect that is not the first to fill and has no Value2 (Command without Value2: the Hide penalty) is not filled from Value1: the
        # Builder copies Value1 there, which turns the penalty into a positive bonus; the template text prints it through %v2, 2026-12-16
        penalty_no_v2 = effect["bonus"] == "Penalty" and filled >= 1 and "value2" not in buff
        if has_value and not penalty_no_v2 and (placeholder or (uses_v1 and _single_amount(effect))):
            value = buff.get("value2", buff.get("value1")) if filled >= 1 and "value2" in buff else buff.get("value1", 0.0)
            effect["amount"] = [-abs(value) if negative else value]
            filled += 1
        elif placeholder:
            quantified = False
        # type de bonus : BonusType de l'objet, sinon Bonus du gabarit, sinon Ignore
        if buff.get("bonus_type"):
            # [E] one canonical key per bonus type: stacking compares names exactly (Epic Glimpse of the Soul writes "resistance"), 2026-12-16
            effect["bonus"] = canonical_bonus(buff["bonus_type"], bonustypes)
        elif effect["bonus"] in ("", "Not Set"):
            effect["bonus"] = variant.get("ignore") or ""
        item = buff.get("item")
        # [M] a Roman numeral Item is a display tier printed through %i1 ("Parrying VIII"), not a target: it never replaces an Item. The Builder
        # replaces blindly, which leaves the Parrying save bonus on ['VIII'], matched by no save; 2026-12-16
        if item and _NUMERAL_ITEM_RE.fullmatch(item):
            item = None
        # [M] Item "All" does not replace a specific Item of the template effect (Finesse: Dexterity, Weapon Finesse; Eversight: Blindness). Departs from the
        # Builder (Buff::UpdatedEffects replaces every Item) because the item text names one target ("enhancement bonus to the wielder's Dexterity"); 2026-12-16
        if item == "All" and any(i not in ("All", "Unknown") for i in effect["items"]):
            item = None
        if effect["items"] and item:
            effect["items"] = [item]
        if effect["items"] and buff.get("item2"):
            effect["items"] = effect["items"] + [buff["item2"]]
        # [M] local correction (data/data-corrections.json, I21): an item whose game tooltip lists fewer elements than the generic template
        if buff.get("exclude_items"):
            effect["items"] = [i for i in effect["items"] if i not in buff["exclude_items"]]
        # [E] a spell critical chance buff with no Item (Arcane Lore: "All spells gain a +6% chance to critical hit") reaches every element; its
        # sibling critical damage effect carries Item "All". ItemBuffs text, 2026-12-16
        if not effect["items"] and "SpellLore" in (effect.get("types") or ()):
            effect["items"] = ["All"]
        effect["reqs"] = _merge_reqs(_merge_reqs(effect["reqs"], variant.get("requirements")), buff.get("requirements"))
        if weapon_only and effect["weapon"] is None and _slot_number(slot):
            effect["weapon"] = _slot_number(slot)
        effect["as_item"] = True
        out.append(effect)
    return out, quantified


# --------------------------------------------------------------------------- Augments

def _augment_value_index(adef: dict, item: dict | None, level: int) -> int | None:
    """Indice dans ``level_values`` : palier ``levels`` <= niveau, sinon niveau d'objet (1..N) ; ``None`` si sans objet."""
    values = adef.get("level_values") or []
    if not values:
        return None
    levels = adef.get("levels") or []
    if levels:
        below = [i for i, lv in enumerate(levels) if lv <= level]
        return min(max(below) if below else 0, len(values) - 1)
    item_level = level
    if item and not item.get("user_sets_level") and item.get("min_level"):
        item_level = item["min_level"]
    return max(0, min(item_level - 1, len(values) - 1))


def _is_dice_effect(effect: dict) -> bool:
    """A level-chosen elemental damage gem effect (Ruby of Fire Damage): no amount, a dice block whose count ``level_values`` sets.
    [E] the augment text reads "an extra [value]d6 fire damage" and the Builder (Build.cpp ChooseLevel) sets each effect's Amount from LevelValue."""
    return effect.get("atype") == "NotNeeded" and not effect.get("amount") and bool((effect.get("dice") or {}).get("n"))


def augment_effects(adef: dict, item: dict | None, level: int, stored_index: int | None = None) -> tuple[list[dict], bool, bool]:
    """Effets d'un augment au niveau choisi -> ``(effets, niveau_supposé, non_chiffré)``.

    Le ``Amount`` du XML est le maximum : pour un augment à ``ChooseLevel`` il est remplacé par
    ``level_values`` (``level_values2`` pour les effets suivants si présent). Le niveau n'est pas dans le
    texte : on suppose le niveau du build (équivalent au palier le plus haut atteignable), d'où ``niveau_supposé``.
    ``stored_index`` (``SelectedLevelIndex`` d'un fichier .DDOBuild, ligne ``{Nom} [level N]``) remplace ce palier supposé ; le niveau
    n'est alors plus supposé.
    """
    effects = _plain_copy(adef.get("effects", []))
    assumed = False
    if adef.get("choose_level") and adef.get("level_values"):
        assumed = stored_index is None
        idx = _augment_value_index(adef, item, level) if stored_index is None else max(0, min(stored_index, len(adef["level_values"]) - 1))
        second = adef.get("level_values2")
        for k, effect in enumerate(effects):
            if effect["atype"] in ("", "Simple") and len(effect["amount"]) == 1:
                values = second if (k >= 1 and second) else adef["level_values"]
                effect["amount"] = [float(values[min(idx, len(values) - 1)])]
            elif _is_dice_effect(effect):
                effect["dice"]["n"] = int(adef["level_values"][min(idx, len(adef["level_values"]) - 1)])
    for effect in effects:
        effect["as_item"] = True
    unquantified = bool(adef.get("enter_value")) or not (effects or adef.get("set_bonuses") or adef.get("grant_augment")
                                                         or adef.get("add_augment"))
    return effects, assumed, unquantified


def _is_lamordia(adef: dict) -> bool:
    return str(adef.get("file", "")).startswith("Lamordia")


def _pick_tier(found: list[str], index: _Index, item: dict | None, text: str, how: str) -> list[str]:
    """A tier-less Lamordia augment name matches its Heroic / Epic / Legendary siblings: keep the one the item carries (I01).

    [E] DDO Builder Augments/Lamordia_Heroic.Augments.xml (MinLevel 8) and Lamordia_Legendary.Augments.xml (MinLevel 34) are the same
    augments by tier; a Lamordia slot sits on an ML 8 or ML 34 item and the game tooltip shows the Legendary value on the ML 34 helm
    (Melancholic False Life +57, 7EYI947Hgnk gear/f_00673). A written value ("+57") picks the tier whose first amount equals it;
    else the highest MinLevel <= the item's min_level, a tie going to the higher tier; if no tier qualifies the first (Heroic) stays.
    Restricted to the Lamordia files: Sun/Moon tiers have no tooltip source for this rule."""
    defs = [index.data.augments[n] for n in found]
    if len(found) < 2 or not all(_is_lamordia(d) and _TIER_RE.search(d["name"]) for d in defs):
        return found
    m = _WRITTEN_VALUE_RE.search(text) if how == "suffix" else None
    if m:
        value = float(m.group(1) or m.group(2))
        hit = [n for n, d in zip(found, defs) if d.get("effects") and d["effects"][0].get("amount") == [value]]
        if len(hit) == 1:
            return hit
    ml = int((item or {}).get("min_level") or 0)
    ok = [(d.get("min_level") or 0, _TIER_RANK[_TIER_RE.search(d["name"]).group(1)], n)
          for n, d in zip(found, defs) if (d.get("min_level") or 0) <= ml]
    return [max(ok)[2]] if ok else found


def _augment_defs(name: str, index: _Index, suffix: bool = False, item: dict | None = None) -> tuple[list[tuple[dict, str]], str]:
    """Définitions globales d'un augment (première + variantes) -> ``([(def, nom)], méthode)``.

    ``suffix`` : accepte aussi le nom sans la valeur écrite (« Sapphire of Dodge +14 »), à n'essayer qu'après les
    choix internes de l'objet (« +8 Charisma » est un augment propre à certains objets, pas « Charisma »)."""
    found, how = index.augments.lookup(name, allow_suffix=suffix)
    if how in ("prefix", "suffix") and len(found) > 1:
        found = _pick_tier(found, index, item, name, how)
    defs: list[tuple[dict, str]] = []
    for n in found:
        base = index.data.augments[n]
        defs.append((base, n))
        defs.extend((v, n) for v in base.get("variants", []))
    return defs, how


def _inline_defs(item: dict | None, name: str) -> list[tuple[dict, int, str]]:
    """Augments propres à l'objet portant ce nom (exact, puis normalisé) -> ``[(def, indice de slot déclaré, méthode)]``."""
    out: list[tuple[dict, int, str]] = []
    if not item:
        return out
    target, target_norm = name.strip(), norm(name)
    for i, slot in enumerate(item.get("augment_slots", [])):
        for a in slot.get("augments", []):
            if a["name"].strip() == target:
                out.append((a, i, "choice"))
            elif norm(a["name"]) == target_norm:
                out.append((a, i, "choice"))
    return out


def _item_slot_group(item: dict | None) -> str | None:
    """Clé ``REAPER_SLOT`` ou arme/bouclier de l'objet (slot d'augment « Reaper » correspondant)."""
    if not item:
        return None
    for s in item.get("slots", []):
        if s in REAPER_SLOT:
            return REAPER_SLOT[s]
    if any(s.startswith("Weapon") for s in item.get("slots", [])):
        weapon_type = (item.get("weapon") or {}).get("type", "")
        shield = bool((item.get("armor") or {}).get("shield_bonus")) or weapon_type in SHIELD_TYPES
        return "Reaper Shield" if shield else "Reaper Weapon"
    return None


def _item_aug_slots(item: dict | None) -> list[dict]:
    """Slots d'augments d'un objet : déclarés, puis ajoutés par le Builder (Reaper, Mythic, Deck Curse)."""
    if not item:
        return []
    slots = [{"type": s["type"].strip(), "declared": i} for i, s in enumerate(item.get("augment_slots", []))]
    declared = {s["type"].lower() for s in slots}
    extras = list(DYNAMIC_SLOTS)
    reaper = _item_slot_group(item)
    if reaper:
        extras.insert(0, reaper)
    for extra in extras:
        if extra.lower() not in declared:
            slots.append({"type": extra, "declared": None})
    return slots


def _grants(adef: dict) -> list[str]:
    """Types de slots qu'un augment ajoute (``GrantAugment``, ``AddAugment``, conditionnels)."""
    out: list[str] = []
    for key in ("grant_augment", "add_augment", "grant_conditional_augment"):
        out.extend(t.strip() for t in adef.get(key, []) if t)
    return out


def _assign(options: list[list[int]]) -> list[int | None]:
    """Appariement biparti maximum (Kuhn). ``options[i]`` = slots acceptables de i, par ordre de préférence."""
    owner: dict[int, int] = {}

    def attempt(i: int, seen: set) -> bool:
        for s in options[i]:                  # d'abord un slot libre : évite de déplacer un objet déjà placé
            if s not in owner:
                owner[s] = i
                return True
        for s in options[i]:
            if s in seen:
                continue
            seen.add(s)
            if s not in owner or attempt(owner[s], seen):
                owner[s] = i
                return True
        return False

    for i in sorted(range(len(options)), key=lambda k: (len(options[k]), k)):
        attempt(i, set())
    result: list[int | None] = [None] * len(options)
    for s, i in owner.items():
        result[i] = s
    return result


def _item_groups(item: dict | None) -> set | None:
    """Weapon groups (and type) of an item, or ``None`` when there is no item to check an augment's ``WeaponClass`` against."""
    if item is None:
        return None
    weapon = item.get("weapon") or {}
    groups = set(weapon.get("groups", []))
    if weapon.get("type"):
        groups.add(weapon["type"])
    return groups


_COLOURED_SLOTS = frozenset({"colorless", "blue", "green", "orange", "purple", "red", "yellow"})


def _fits(cand: tuple, slot: dict, groups: set | None = None) -> bool:
    """Un candidat ``(def, indice déclaré ou None)`` est-il compatible avec ce slot ?

    ``groups`` (weapon groups of the item, ``None`` = unchecked): an augment with a ``WeaponClass`` (Thunderforged Tier 2 ``Two Handed``)
    fits only a weapon of that class [E, Builder Augments.xml WeaponClass; engine loop 116]."""
    adef, declared = cand
    wclass = adef.get("weapon_class")
    if wclass and groups is not None and not (set(wclass) & groups):
        return False
    if declared is not None:
        return slot["declared"] == declared
    kinds = {t.strip().lower() for t in adef.get("type", [])}
    if slot["type"].lower().startswith("add augment"):
        # [D] the "Add Augment N" slots of the Cannith Crafted items take a coloured augment (the cache names no colour for them), 2026-12-16
        return bool(kinds & _COLOURED_SLOTS)
    return slot["type"].lower() in kinds


def resolve_augments(texts: list[str], item: dict | None, index: _Index, level: int, levels: list | None = None,
                     slot_types: list | None = None) -> list[dict]:
    """Apparie les augments d'un objet (cascade, slots, slots accordés) -> un dict par ligne.

    Clés : ``text``, ``method`` (exact | norm | choice | alias | prefix | fuzzy | ``None``), ``name`` (nom exact),
    ``def``, ``slot`` (type du slot ou ``None`` = hors slot connu), ``effects``, ``assumed_level``, ``unquantified``.
    ``levels`` : ``SelectedLevelIndex`` stocké par ligne (ou ``None``), parallèle à ``texts``.
    ``slot_types`` : type du slot où le fichier .DDOBuild a mis chaque augment (ou ``None``), parallèle à ``texts`` : essayé en premier,
    la compatibilité reste le repli quand il est absent ou ne convient pas.
    """
    records: list[dict] = []
    cands: list[list[tuple]] = []
    for text in texts:
        defs, how = _augment_defs(text, index, item=item)
        inline = _inline_defs(item, text)
        if not defs and not inline:
            defs, how = _augment_defs(text, index, suffix=True, item=item)
        # candidates are built after the value-suffix retry: built before it, a name read only without its written value
        # ("Topaz of Melee Power +12") had no candidate, so no slot and no effect, silently (fixed 2026-11-20)
        candidates = [(d, None) for d, _ in defs]
        candidates += [(a, decl) for a, decl, _ in inline]
        method = how if defs else ("choice" if inline else "")
        name = defs[0][1] if defs else (inline[0][0]["name"] if inline else None)
        records.append({"text": text, "method": method or None, "name": name, "def": None, "slot": None,
                        "effects": [], "assumed_level": False, "unquantified": False, "sets": [], "suppress": False})
        cands.append(candidates)
    slots = _item_aug_slots(item)
    groups = _item_groups(item)
    assigned = _match_slots(cands, slots, groups, slot_types)
    while True:                             # slots accordés par des augments déjà placés, jusqu'au point fixe (la chaîne alchimique légendaire fait 4 sauts)
        added = False
        for i, s in enumerate(assigned):
            if s is None:
                continue
            chosen = next((c for c in cands[i] if _fits(c, slots[s], groups)), cands[i][0])
            for t in _grants(chosen[0]):
                if not any(x.get("granted_by") == i and x["type"].lower() == t.lower() for x in slots):
                    slots.append({"type": t, "declared": None, "granted_by": i})
                    added = True
        if not added:
            break
        assigned = _match_slots(cands, slots, groups, slot_types)
    for i, rec in enumerate(records):
        if not cands[i]:
            continue
        s = assigned[i]
        chosen = next((c for c in cands[i] if s is not None and _fits(c, slots[s], groups)), cands[i][0])
        adef = chosen[0]
        rec["def"], rec["slot"] = adef, (slots[s]["type"] if s is not None else None)
        stored = levels[i] if levels is not None and i < len(levels) else None
        rec["effects"], rec["assumed_level"], rec["unquantified"] = augment_effects(adef, item, level, stored)
        if rec["method"] == "suffix":
            _apply_written_value(rec, adef)
        rec["sets"] = list(adef.get("set_bonuses", []))
        rec["suppress"] = bool(adef.get("suppress_set_bonus"))
    return records


_WRITTEN_VALUE_RE = re.compile(r"\+(\d+(?:\.\d+)?)%?|\b(\d+(?:\.\d+)?)%")


def _apply_written_value(rec: dict, adef: dict) -> None:
    """A level-chosen augment written with its rolled value (``Topaz of Melee Power +12``): use that value instead of the
    assumed tier when it is one of the augment's ``level_values`` [E: the value is printed in game]; otherwise keep the
    assumed tier. Only single-amount Simple effects of the first value table are changed, as in ``augment_effects``.
    A dual-value augment (``Topaz of Swiftness 15%``) is matched on ``level_values2`` too: the tier index of that match drives
    both tables (I19, Builder ``LevelValue2``)."""
    m = _WRITTEN_VALUE_RE.search(rec["text"])
    values = [float(v) for v in (adef.get("level_values") or [])]
    values2 = [float(v) for v in (adef.get("level_values2") or [])]
    if not m or not adef.get("choose_level"):
        return
    value = float(m.group(1) or m.group(2))
    simple = lambda e: e.get("atype") in ("", "Simple") and len(e.get("amount", [])) == 1
    if adef.get("dual_values") and value in values2 and value not in values:
        idx = values2.index(value)
        for k, effect in enumerate(rec["effects"]):
            table = values2 if (k >= 1 and values2) else values
            if simple(effect) and table:
                effect["amount"] = [table[min(idx, len(table) - 1)]]
        rec["assumed_level"] = False
        return
    if value not in values:
        return
    idx = values.index(value)  # first tier of a plateau value
    for k, effect in enumerate(rec["effects"]):
        if _is_dice_effect(effect):
            effect["dice"]["n"] = int(value)
            continue
        if not simple(effect):
            continue
        # Later effects of a non-dual augment read the second table at the same tier index (as the unwritten tier does).
        effect["amount"] = [values2[min(idx, len(values2) - 1)]] if (k >= 1 and values2) else [value]
    rec["assumed_level"] = False


def _match_slots(cands: list[list[tuple]], slots: list[dict], groups: set | None = None,
                 slot_types: list | None = None) -> list[int | None]:
    """Indice de slot pour chaque augment (``None`` si aucun slot compatible ou aucun candidat).

    ``slot_types`` (type de slot écrit par le fichier, par augment) : les slots de ce type passent en tête des options, sans en exclure d'autres."""
    options = [[j for j, slot in enumerate(slots) if any(_fits(c, slot, groups) for c in cs)] for cs in cands]
    if slot_types:
        for i, opts in enumerate(options):
            want = (slot_types[i] or "").strip().lower() if i < len(slot_types) else ""
            if want:
                opts.sort(key=lambda j: slots[j]["type"].lower() != want)      # stable: ties keep the declared order
    return _assign(options)


# --------------------------------------------------------------------------- Résultat

@dataclass
class GearResult:
    """Resolved equipment (contract section 4) + extensions (``warnings``, ``details``, ``filigree_counts``)."""

    effects: list = field(default_factory=list)            # [(Effect, source)] tous origin "item"
    set_counts: dict = field(default_factory=dict)         # set -> pièces
    slots: dict = field(default_factory=dict)              # slot -> {"item": nom, "data": dict de l'objet}
    weapon_main: dict | None = None
    weapon_off: dict | None = None
    armor: dict | None = None
    shield: dict | None = None
    coverage: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    details: list = field(default_factory=list)            # une ligne par entrée : appariements, slot, augments
    gear_set: str | None = None                            # jeu d'équipement retenu
    source_slots: dict = field(default_factory=dict)       # source d'un effet d'objet -> emplacement (pour ItemSlot)
    gated: dict = field(default_factory=dict)              # round 7: item name -> its ``Requirements`` (effects are gated by them, see unwearable)
    dropped: list = field(default_factory=list)            # round 7: items left out by ``max_ml`` (``{"item", "min_level", "slot"?}``)


def _empty_stats() -> dict:
    """Compteurs de couverture vierges."""
    return {"lines": 0, "resolved": 0, "fuzzy": 0, "assumed_level": 0, "unquantified": 0, "unresolved": [],
            "methods": {"item": Counter(), "augment": Counter(), "filigree": Counter()},
            "lines_by_kind": Counter(), "resolved_by_kind": Counter()}


def _count(stats: dict, kind: str, label: str, method: str | None) -> None:
    """Enregistre une ligne : résolue (méthode) ou non."""
    stats["lines"] += 1
    stats["lines_by_kind"][kind] += 1
    if method:
        stats["resolved"] += 1
        stats["resolved_by_kind"][kind] += 1
        stats["methods"][kind][method] += 1
        if method in ("fuzzy", "ambiguous"):
            stats["fuzzy"] += 1
    else:
        stats["unresolved"].append(f"{kind}: {label}")


def _finish(stats: dict) -> dict:
    """Ajoute ``ratio`` et convertit les Counter en dict."""
    out = dict(stats)
    out["empty"] = stats["lines"] == 0          # aucun équipement lu : ne sert pas de référence de calibrage
    out["ratio"] = stats["resolved"] / stats["lines"] if stats["lines"] else 0.0
    out["methods"] = {k: dict(v) for k, v in stats["methods"].items()}
    out["lines_by_kind"] = dict(stats["lines_by_kind"])
    out["resolved_by_kind"] = dict(stats["resolved_by_kind"])
    return out


# --------------------------------------------------------------------------- Appariement des entrées

#: [D] engine loop 48, 2026-12-08: entries kept per index in ``_Index.match_memo`` (a generator run meets about 600-800 distinct item lines, 10 times fewer than its resolves); cleared when full.
_MATCH_MEMO_CAP = 16384


def _match_entry(entry: dict, index: _Index, level: int) -> dict:
    """Appariement d'une entrée : objet, augments, filigranes (indépendant des emplacements).

    Engine loop 48: the match reads only the item name, the augment, filigree and rare-filigree texts, the level and the index (names, aliases, ``guess``), so the
    same line of another gear text (the generator resolves near-identical kits hundreds of times) is matched once per index. The stored record is never handed out:
    each call gets its own record, augment and filigree rows (``entry`` is the caller's); the effect dicts of an augment row are shared and read only (``_apply_item``
    copies them with ``_plain_copy`` before ``_gate`` edits them)."""
    memo = index.match_memo
    key = (entry["item"], tuple(entry["augments"]), tuple(entry.get("augment_levels") or ()), tuple(entry.get("augment_slot_types") or ()), tuple(entry["filigrees"]), tuple(entry["artifact_filigrees"]), tuple(entry.get("rare_filigrees") or ()),
           tuple(tuple(v) for v in (entry.get("rare_flags") or {}).values()), level, index.items.guess)
    tpl = memo.get(key)
    if tpl is None:
        tpl = _match_entry_new(entry, index, level)
        if len(memo) >= _MATCH_MEMO_CAP:
            memo.clear()
        memo[key] = tpl
    return _own_record(tpl, entry)


def _own_record(tpl: dict, entry: dict) -> dict:
    """A private copy of a stored match record: its own rows and lists, the caller's ``entry``, the shared (read only) item and augment definitions."""
    rec = dict(tpl)
    rec["entry"] = entry
    rec["candidates"] = list(tpl["candidates"])
    rec["augments"] = [dict(a, effects=list(a["effects"]), sets=list(a["sets"])) for a in tpl["augments"]]
    rec["filigrees"] = [dict(f) for f in tpl["filigrees"]]
    rec["artifact_filigrees"] = [dict(f) for f in tpl["artifact_filigrees"]]
    return rec


def _match_entry_new(entry: dict, index: _Index, level: int) -> dict:
    """The match of :func:`_match_entry`, computed."""
    data = index.data
    found, how = index.items.lookup(entry["item"]) if entry["item"] else ([], "")
    name, how = _pick(found, how)
    item = data.items[name] if name else None
    rec = {"entry": entry, "item_name": name, "item_method": how or None, "item": item,
           "candidates": list(found) if how == "ambiguous" else [],
           "augments": resolve_augments(entry["augments"], item, index, level, entry.get("augment_levels"), entry.get("augment_slot_types")) if entry["augments"] else [],
           "filigrees": [], "artifact_filigrees": []}
    flags = entry.get("rare_flags") or {}
    for key in ("filigrees", "artifact_filigrees"):
        per_slot = flags.get(key)
        for i, text in enumerate(entry[key]):
            fname, fhow = match_filigree(text, data)
            # A repeated filigree is rare per occurrence (the flag of its own entry), not per text; entries built without flags fall back to the text.
            rare = bool(per_slot[i]) if per_slot is not None and i < len(per_slot) else text in entry["rare_filigrees"]
            rec[key].append({"text": text, "name": fname, "method": fhow or None, "rare": rare})
    return rec


def _coverage(records: list[dict]) -> dict:
    """Couverture d'appariement d'une liste d'enregistrements (lignes, résolu, flou, non résolus)."""
    stats = _empty_stats()
    for rec in records:
        entry = rec["entry"]
        if entry["item"]:
            _count(stats, "item", entry["item"], rec["item_method"])
        for a in rec["augments"]:
            _count(stats, "augment", f"{a['text']} [{entry['item']}]", a["method"])
            stats["assumed_level"] += bool(a["assumed_level"])
            stats["unquantified"] += bool(a["unquantified"] and a["method"])
        for key in ("filigrees", "artifact_filigrees"):
            for f in rec[key]:
                _count(stats, "filigree", f["text"], f["method"])
    return stats


# --------------------------------------------------------------------------- Placement dans les emplacements

def _physical(item: dict) -> list[str]:
    """Emplacements physiques possibles d'un objet (cosmétiques exclus)."""
    out: list[str] = []
    for s in item.get("slots", []):
        if s.startswith("Cosmetic"):
            continue
        for p in PHYSICAL_SLOTS.get(s, [s]):
            if p not in out:
                out.append(p)
    return out


_DECLARED_SLOT = {"MainHand": "Weapon1", "OffHand": "Weapon2"}


def place_items(records: list[dict]) -> tuple[dict, list[dict]]:
    """Affecte les objets aux emplacements (appariement maximum) -> ``({emplacement: enregistrement}, non placés)``.

    Ordre de préférence : emplacements du ``.item`` dans l'ordre ; à égalité le premier objet du texte prend
    ``Weapon1`` puis le suivant ``Weapon2`` ; un bouclier (``Weapon2`` seul) est placé en premier. Un emplacement écrit
    (``MainHand: X``, ``Ring2: Y``) passe avant le reste de la préférence quand l'objet peut l'occuper.
    """
    placeable = [r for r in records if r["item"] and _physical(r["item"])]
    names = sorted({p for r in placeable for p in _physical(r["item"])})
    pos = {n: i for i, n in enumerate(names)}
    options = [[pos[p] for p in _physical(r["item"])] for r in placeable]
    for r, opt in zip(placeable, options):          # the slot written on a "Slot: Item" line goes first when the item can wear it (engine loop 116)
        want = _DECLARED_SLOT.get((r.get("entry") or {}).get("declared_slot"), (r.get("entry") or {}).get("declared_slot"))
        if want in pos and pos[want] in opt:
            opt.remove(pos[want])
            opt.insert(0, pos[want])
    result = _assign(options)
    placed = {names[s]: r for r, s in zip(placeable, result) if s is not None}
    dropped = [r for r, s in zip(placeable, result) if s is None]
    return placed, dropped


# --------------------------------------------------------------------------- Résolution complète

def add_item(result, slot: str, item: dict, data) -> None:
    """Put a synthetic item (one that is not in the 8887-item index, e.g. a leveling Cannith weapon) into an already resolved
    ``GearResult``: effects, slot view, weapon views. Round 6 W-F: public form of what ``leveling_gear.add_item`` did with the private helpers."""
    rec = {"item": item, "item_name": item["name"], "augments": [], "entry": {"slot_header": result.gear_set, "item": item["name"]}}
    old = result.slots.get(slot)
    if old is not None:
        _remove_item(result, slot, old, data)
    _apply_item(result, slot, rec, data, {"buffs": 0, "names": Counter()})
    # Round 7 (audit-gear-sets 6.5): the item's set membership was counted but its tiers never applied, so a kit built through
    # ``add_item`` silently lost its set bonuses. Recompute the tiers from the new counts (the old ones are stripped first).
    _strip_set_effects(result)
    _apply_set_tiers(result, data)
    _fill_views(result)


def _remove_item(result: GearResult, slot: str, entry: dict, data=None) -> None:
    """Take the item worn in ``slot`` out of ``result`` (its effects, its set counts, its slot view); used when ``add_item`` replaces it.

    Effects are matched by ``result.source_slots`` (source label -> slot), not by name prefix, so two worn copies of one item name (Ring1 and
    Ring2) never take each other's effects. The set counts undone are exactly the names ``_count_sets`` added for this slot (``entry["sets"]``:
    the item's own sets unless an augment suppressed them, plus the augments' sets)."""
    name, item = entry["item"], entry["data"]
    source = _source(name, slot)
    if any(v == slot for v in result.source_slots.values()):
        keep = lambda src: result.source_slots.get(src) != slot
    else:                                                  # a result built without source_slots: the historic name match
        keep = lambda src: not (str(src) == source or str(src).startswith(source.rstrip() + ": "))
    result.effects = [(e, src) for e, src in result.effects if keep(src)]
    result.source_slots = {k: v for k, v in result.source_slots.items() if v != slot}
    added = entry["sets"] if "sets" in entry else list((item or {}).get("set_bonuses", []))
    removed = Counter(added)
    if data is not None:
        removed = Counter(_canonical_set_counts(dict(removed), data, result.set_counts))
    for n, count in removed.items():
        left = result.set_counts.get(n, 0) - count
        if left > 0:
            result.set_counts[n] = left
        else:
            result.set_counts.pop(n, None)
    result.gated.pop(name, None)
    result.slots.pop(slot, None)
    for attr, slots in (("weapon_main", ("Weapon1",)), ("weapon_off", ("Weapon2",)), ("shield", ("Weapon2",)), ("armor", ("Armor",))):
        if slot in slots:
            setattr(result, attr, None)


def _no_slot_warning(record: dict, placed: dict) -> str:
    """Warning of an item left out for lack of a slot. The historic prefix ``item ignored, no free slot: <item>`` is kept (legal.py reads it); the
    tail names the worn item(s) that hold the slot(s) the dropped one could take. A build text often lists ALTERNATIVES for one slot (two bows,
    two rings), so the item that was worn is not lost: f8fb8a5e lists ``Void, the Endless Cold`` then ``Dinosaur Bone Longbow`` as two options for Weapon1
    and the first is worn (audit 2026-11 read the warning as a dropped launcher) [E, gear text of the build]."""
    slots = set(_physical(record["item"]))
    holders = [f"{slot}: {rec['item_name']}" for slot, rec in placed.items() if slot in slots]
    tail = f" (the slot is held by {'; '.join(holders)}: the text lists an alternative)" if holders else ""
    return f"item ignored, no free slot: {record['item_name']}{tail}"


def _drop_above_max_ml(result: GearResult, mine: list, max_ml: int) -> list:
    """Records of the chosen set whose item is not above ``max_ml``; the others go to ``result.dropped`` with a warning."""
    too_high = [r for r in mine if r["item"] and int(r["item"].get("min_level") or 0) > int(max_ml)]
    for r in too_high:
        result.dropped.append({"item": r["item_name"], "min_level": int(r["item"].get("min_level") or 0)})
        result.warnings.append(f"[gear] {r['item_name']!r} (ML {int(r['item'].get('min_level') or 0)}) is above max_ml {int(max_ml)}: not worn")
    bad = {id(r) for r in too_high}
    kept = [r for r in mine if id(r) not in bad]
    # The filigrees of a text hang on its last item line but belong to the whole set and have no minimum level: hand them to
    # the last kept record instead of losing them with the dropped item [E, gear.parse layout, 2026-12-08].
    carried = {key: [f for r in too_high for f in r[key]] for key in ("filigrees", "artifact_filigrees")}
    host = next((r for r in reversed(kept) if r["item"]), None)
    if host is not None and (carried["filigrees"] or carried["artifact_filigrees"]):
        for r in too_high:
            r["filigrees"], r["artifact_filigrees"] = [], []
        for key, rows in carried.items():
            host[key] = list(host[key]) + rows
    return kept


def _warn_auto_switch(result: GearResult, auto: dict, names: list, chosen) -> None:
    first = auto["sizes"][names[0]]
    new = auto["sizes"][chosen]
    result.warnings.append(f"[gear] first gear set {names[0]!r} is incomplete ({first['slots']} slots, "
                           f"{first['lines']} lines): using {chosen!r} ({new['slots']} slots, {new['lines']} lines) [D]; "
                           "gear_set='first' restores the first set")


def _attach_review(result: GearResult, records: list, index, chosen) -> None:
    """Put the review list and the profile in ``result.coverage`` and warn about the guesses of the chosen set."""
    review = review_list(records, index)
    result.coverage["review"] = review
    result.coverage["profile"] = gear_profile(result)
    result.warnings += [f"[gear-guess] {r['kind']} {r['text']!r} -> {r['resolved_to']!r} ({r['method']}, confidence "
                        f"{r['confidence']:.2f})" for r in review
                        if r["set"] == chosen and r["method"] in ("fuzzy", "guess", "table", "suffix", "ambiguous")]


def resolve(entries: list[dict], level: int = 36, data=None, gear_set=None, rare=False,
            guess: float | None = None, *, max_ml: int | None = None) -> GearResult:
    """Entrées de :func:`parse` -> :class:`GearResult` (effets, sets, emplacements, couverture).

    ``gear_set`` : nom ou indice du jeu d'équipement à appliquer (défaut : le premier). ``rare`` : ``False``
    (aucun filigrane rare : le texte ne le dit pas), ``True`` (tous rares) ou ensemble de noms de filigranes
    rares ; un nom marqué rare dans le texte (``(Rare)``) l'est toujours. ``level`` : niveau du build, utilisé
    pour les augments à ``ChooseLevel``. La couverture porte sur le jeu retenu ; ``coverage["all_sets"]`` sur tous.

    ``gear_set=None`` ou ``"first"`` : le premier jeu. ``"auto"`` : le premier jeu, SAUF s'il est nettement incomplet
    face à un autre jeu du même build (voir :func:`auto_gear_set`, signalé par un avertissement et
    ``coverage["gear_set_auto"]``) ; stats.py le demande quand le scénario ne nomme aucun jeu.
    ``guess`` : seuil de similarité (0.8 à 0.9) sous lequel un nom presque identique est accepté (faute de frappe
    seulement, même test que le flou) ; ``None`` = désactivé. Chaque appariement non exact est listé dans
    ``coverage["review"]`` avec sa confiance et sa source.

    ``max_ml`` (round 7, keyword-only, ``None`` = the old behaviour, nothing is gated): an item whose ``min_level`` exceeds it is NOT
    worn (it is left out together with its augments and filigrees), listed in ``result.dropped`` and ``coverage["max_ml"]`` and
    announced in ``warnings``. Without it ``resolve`` ignores ``min_level`` (a level-8 sheet resolved with an ML-35 kit gets all of it,
    audit-gear-sets 6.3).
    """
    data = _load_data(data)
    index = _index_for(data).with_guess(guess)
    records = [_match_entry(e, index, level) for e in entries]
    names = gear_sets(entries)
    auto = None
    if gear_set == "auto" and len(names) > 1:
        auto = auto_gear_set(records, names)
        gear_set = auto["chosen"] if auto["switched"] else None
    chosen = _choose_set(names, gear_set)
    mine = [r for r in records if r["entry"]["slot_header"] == chosen]
    result = GearResult(gear_set=chosen)
    if max_ml is not None:
        mine = _drop_above_max_ml(result, mine, max_ml)
    if auto and auto["switched"]:
        _warn_auto_switch(result, auto, names, chosen)
    placed, dropped = place_items(mine)
    result.warnings += [_no_slot_warning(r, placed) for r in dropped]
    result.warnings += [f"appariement ambigu : {r['entry']['item']!r} -> {r['item_name']!r} parmi "
                        f"{len(r['candidates'])} variantes ({', '.join(r['candidates'][:4])}...)" for r in mine
                        if r["candidates"]]
    acc = {"buffs": 0, "names": Counter()}
    for slot, rec in placed.items():
        _apply_item(result, slot, rec, data, acc)
    _apply_sets(result, placed, mine, data, rare)
    _fill_views(result)
    cov = _coverage(mine)
    cov["unquantified"] += acc["buffs"]
    cov["unquantified_buffs"] = acc["buffs"]
    cov["unquantified_names"] = dict(acc["names"])
    cov["unresolved"] += [f"set: {s}" for s in result.set_counts if s not in data.sets]
    result.coverage = _finish(cov)
    result.coverage["gear_sets"] = names
    if max_ml is not None:
        result.coverage["max_ml"] = {"limit": int(max_ml), "dropped": [dict(d) for d in result.dropped]}
    if auto:
        result.coverage["gear_set_auto"] = auto
    result.coverage["all_sets"] = _finish(_coverage(records))
    _attach_review(result, records, index, chosen)
    result.details = [_detail(r, s) for s, r in placed.items()]
    return result


#: [D] engine loop 51, 2026-12-15: results kept by :func:`resolve_shared` (the two resolves of one candidate text meet within a few calls of each other).
_SHARED_MAX = 8
_SHARED: dict = {}


def resolve_shared(text: str, entries: list[dict], level: int = 36, data=None, gear_set=None, rare=False, guess: float | None = None) -> GearResult:
    """``resolve(entries, level, data, gear_set, rare, guess)`` of ``entries = parse(text)``, kept for the last few texts (engine loop 51).

    ``legal.check_gear`` (no gear set, no rare filigree, no guess) and the sheet's gear cache (set "auto", scenario rare / guess) resolve the same
    text one after the other; for a text with a single gear set those calls are the same resolve (``None``, "first" and "auto" all choose the first set), so the
    second one gets the first one's result. The result is shared, not copied: both callers only read it, like every cached ``GearResult``. A ``rare`` that is
    not a bool is resolved without the store. Results hold the data object they were made from."""
    data = _load_data(data)
    if not isinstance(rare, bool) or not isinstance(text, str):
        return resolve(entries, level, data, gear_set=gear_set, rare=rare, guess=guess)
    if gear_set in (None, "first", "auto") and len(gear_sets(entries)) <= 1:
        gear_set = None
    key = (text, int(level), gear_set, rare, guess)
    hit = _SHARED.get(key)
    if hit is not None and hit[0] is data:
        return hit[1]
    res = resolve(entries, level, data, gear_set=gear_set, rare=rare, guess=guess)
    if len(_SHARED) >= _SHARED_MAX:
        _SHARED.pop(next(iter(_SHARED)))
    _SHARED[key] = (data, res)
    return res


# --------------------------------------------------------------------------- Choix du jeu, revue des appariements, profil

#: A first gear set is replaced by another one only when it has fewer than this share of the other set's lines, or of its slots [D].
AUTO_SET_LINES, AUTO_SET_SLOTS = 0.5, 0.7


def auto_gear_set(records: list[dict], names: list) -> dict:
    """Which gear set to apply when the caller asks for ``gear_set="auto"``: the first, unless it is clearly incomplete [D].

    Seen in the KB: 2bc5ea30 lists a two-weapon ``[Standard]`` set before its real 14-slot set, 6f1904fd a 29-line set
    before a 100-line one. Rule: take the set with the most resolved lines (tie: most slots, then first) when the first
    set has less than 50 % of its lines or less than 70 % of its slots. Returns ``{chosen, switched, sizes}``.
    """
    sizes = {}
    for n in names:
        mine = [r for r in records if r["entry"]["slot_header"] == n]
        placed, _ = place_items(mine)
        sizes[n] = {"slots": len(placed), "lines": _coverage(mine)["resolved"]}
    best = max(names, key=lambda n: (sizes[n]["lines"], sizes[n]["slots"], -names.index(n)))
    first = names[0]
    weak = (sizes[first]["lines"] < AUTO_SET_LINES * sizes[best]["lines"]
            or sizes[first]["slots"] < AUTO_SET_SLOTS * sizes[best]["slots"])
    chosen = best if weak and best != first else first
    return {"chosen": chosen, "switched": chosen != first, "sizes": sizes}


def _similarity(a: str, b: str) -> float:
    """Similarity of two names after normalisation (difflib ratio)."""
    return round(difflib.SequenceMatcher(None, norm(a), norm(b)).ratio(), 3)


def review_list(records: list[dict], index: _Index) -> list[dict]:
    """Every line read by a guess, or not read at all, with confidence and source (nothing is silent).

    One dict per line: ``kind`` (item | augment | filigree), ``text`` (as written), ``on`` (the item it sits on),
    ``set`` (its gear set), ``method``, ``applied`` (False = not resolved: ``suggestions`` lists the closest names
    and is never applied), ``resolved_to``, ``confidence`` (table 0.95, abbreviation 0.95, prefix 0.90, value suffix
    0.85 [D]; difflib ratio for fuzzy and guess; 1/n for an ambiguous level), ``source`` (alias-table source or rule).
    """
    out: list[dict] = []
    tables = {"item": index.items, "augment": index.augments, "filigree": index.filigrees}

    def add(kind, text, on, method, resolved, set_name, candidates=0):
        sub = tables[kind]
        row = {"kind": kind, "text": text, "on": on, "method": method or "unresolved", "applied": bool(method),
               "resolved_to": resolved, "set": set_name, "suggestions": [], "source": ""}
        if not method:
            row["confidence"] = 0.0
            row["suggestions"] = sub.suggest(text)
            row["source"] = "no match; suggestions are never applied"
        elif method in ("fuzzy", "guess"):
            row["confidence"] = _similarity(text, resolved or "")
            row["source"] = "difflib similarity with the safe_variant test"
        elif method == "ambiguous":
            row["confidence"] = round(1 / max(candidates, 1), 3)
            row["source"] = "name without level suffix matches several variants; first taken"
        else:
            row["confidence"] = METHOD_CONFIDENCE.get(method, 1.0)
            if method == "table":
                e = sub.alias_entries.get(norm(text), {})
                row["source"] = f"alias table [{e.get('evidence', '?')}] {e.get('source', '')}"
            elif method == "suffix":
                row["source"] = "rolled value after the name dropped (the sheet uses the data file's own value)"
            elif method == "alias":
                row["source"] = "abbreviation expansion (crit, dmg, res, amp, pen)"
            elif method == "prefix":
                row["source"] = ("name + ' (' prefix, e.g. '+16 Constitution (Catalyst Crafting)'; a tier-less Lamordia name takes the "
                                 "tier of the item's min_level (I01)")
            elif method == "nonum":
                row["source"] = "filigree name without its +N token (unique over all names; the game tooltip omits it)"
        out.append(row)

    for rec in records:
        entry = rec["entry"]
        set_name = entry["slot_header"]
        if entry["item"] and (rec["item_method"] in GUESS_METHODS or not rec["item_method"]):
            add("item", entry["item"], entry["item"], rec["item_method"], rec["item_name"], set_name, len(rec["candidates"]))
        for a in rec["augments"]:
            if a["method"] in GUESS_METHODS or not a["method"]:
                add("augment", a["text"], entry["item"], a["method"], a["name"], set_name)
        for key in ("filigrees", "artifact_filigrees"):
            for f in rec[key]:
                if f["method"] in GUESS_METHODS or not f["method"]:
                    add("filigree", f["text"], entry["item"], f["method"], f["name"], set_name)
    return out


#: Physical slots of the Builder that carry gear [E] ddobuilder-moteur.md section 6 (Quiver is optional and not counted).
PROFILE_SLOTS = ("Weapon1", "Weapon2", "Armor", "Ring1", "Ring2", "Helmet", "Necklace", "Trinket", "Cloak", "Belt",
                 "Goggles", "Gloves", "Boots", "Bracers")
#: Median item level under which a gear set is leveling-grade (epic and legendary drops start at level 26+) [D].
ENDGAME_MIN_LEVEL = 26
#: Share of augment slots filled under which a gear set is called bare [D].
BARE_AUG_FILL = 0.10
#: A gear set of fewer placed items than this is sparse [D].
SPARSE_ITEMS = 8


def gear_profile(result: GearResult) -> dict:
    """Quality of the applied gear set: empty slots, augment fill, item level, grade.

    ``grade``: none (no item), sparse (< 8 placed items), leveling (median item level below 26), bare (endgame items
    but under 10 % of the augment slots filled), endgame. Items of level 0 (minor artifacts, user-set level) count as
    endgame. Thresholds are level D (own judgement, src#maint-notes-gear).
    """
    placed = result.slots
    levels = [(s["data"].get("min_level") or 0) for s in placed.values()]
    levels = [lv if lv > 0 else ENDGAME_MIN_LEVEL for lv in levels]
    aug_slots = sum(len(_item_aug_slots(s["data"])) for s in placed.values())
    cov = result.coverage
    aug_lines = (cov.get("lines_by_kind") or {}).get("augment", 0)
    fil_lines = (cov.get("lines_by_kind") or {}).get("filigree", 0)
    fill = aug_lines / aug_slots if aug_slots else 0.0
    median = sorted(levels)[len(levels) // 2] if levels else 0
    if not placed:
        grade = "none"
    elif len(placed) < SPARSE_ITEMS:
        grade = "sparse"
    elif median < ENDGAME_MIN_LEVEL:
        grade = "leveling"
    elif fill < BARE_AUG_FILL:
        grade = "bare"
    else:
        grade = "endgame"
    return {"slots_filled": len(placed), "slots_total": len(PROFILE_SLOTS),
            "empty_slots": [s for s in PROFILE_SLOTS if s not in placed], "median_item_level": median,
            "augment_slots": aug_slots, "augment_lines": aug_lines, "augment_fill": round(fill, 3),
            "filigree_lines": fil_lines, "grade": grade}


def gear_adequate(coverage: dict) -> bool:
    """True when the coverage describes gear a verdict can rest on: score.py's rule (ratio >= 0.8, >= 15 lines)
    plus an endgame grade. A coverage without ``profile`` (hand-built) is judged on the ratio and lines alone."""
    ratio, lines = coverage.get("ratio"), coverage.get("lines")
    if ratio is None or lines is None or ratio < 0.8 or lines < 15:
        return False
    return gear_grade_ok(coverage)


def gear_grade_ok(coverage: dict) -> bool:
    """True when the coverage carries no profile (hand-built) or its profile grade is endgame; ratio and lines are the caller's."""
    prof = coverage.get("profile")
    return prof is None or prof.get("grade") == "endgame"


def _choose_set(names: list, gear_set):
    """Jeu d'équipement retenu : nom exact, indice, ou premier."""
    if not names:
        return None
    if gear_set in ("first", "auto"):
        return names[0]
    if isinstance(gear_set, int) and not isinstance(gear_set, bool):
        return names[gear_set] if 0 <= gear_set < len(names) else names[0]
    if isinstance(gear_set, str):
        for n in names:
            if n is not None and n.lower() == gear_set.lower():
                return n
    return names[0]


def _source(item_name: str, slot: str) -> str:
    """Source d'un effet d'objet : ``Item: nom`` (+ espace pour Ring2 et Weapon2)."""
    return f"Item: {item_name}" + (" " if slot in SPACED_SLOTS else "")


def _apply_item(result: GearResult, slot: str, rec: dict, data, acc: dict) -> None:
    """Ajoute les effets d'un objet placé : Buff résolus, effets directs, augments ; enregistre l'emplacement."""
    item, name = rec["item"], rec["item_name"]
    result.slots[slot] = {"item": name, "data": item}
    source = _source(name, slot)
    result.source_slots[source] = slot
    seen: Counter = Counter()
    totals = Counter(b["name"] for b in item.get("buffs", []))
    item_reqs = _item_requirements(item)
    if item_reqs:
        result.gated[name] = item_reqs
    for buff in item.get("buffs", []):
        occ = seen[buff["name"]]
        seen[buff["name"]] += 1
        effects, ok = resolve_buff(buff, data.itembuffs.get(buff["name"]), slot, occ, totals[buff["name"]],
                                    getattr(data, "bonustypes", None))
        if not ok:
            acc["buffs"] += 1
            acc["names"][buff["name"]] += 1
        result.effects.extend((_gate(e, item_reqs), source) for e in effects)
    for effect in item.get("effects", []):
        result.effects.append((_gate(_item_effect(effect), item_reqs), source))
    suppress = False
    for aug in rec["augments"]:
        if not aug["def"]:
            continue
        if aug["slot"] is None:
            # [M] an augment with no compatible slot is not socketed: it gives no effect, set piece or set suppression, 2026-12-16
            result.warnings.append(f"augment with no compatible slot: {aug['text']} on {name}")
            continue
        label = f"{source.rstrip()}: {aug['slot'] or '?'}: {aug['name']}" + (" " if slot in SPACED_SLOTS else "")
        result.effects.extend((_gate(_plain_copy(e), item_reqs), label) for e in aug["effects"])
        result.source_slots[label] = slot
        suppress = suppress or aug["suppress"]
    result.slots[slot]["sets"] = _count_sets(result, item, rec, suppress)


def _item_requirements(item: dict) -> dict | None:
    """The ``Requirements`` block of a cache item (race, construct, feat from any source), or ``None`` when it has none."""
    reqs = (item or {}).get("requirements")
    if reqs and (reqs.get("all") or reqs.get("one_of") or reqs.get("none_of")):
        return {"all": list(reqs.get("all") or ()), "one_of": list(reqs.get("one_of") or ()), "none_of": list(reqs.get("none_of") or ())}
    return None


def _gate(effect: dict, item_reqs: dict | None) -> dict:
    """AND the item's requirements into an effect's own ``reqs``: a build that cannot wear the item gets none of its effects.

    The requirements are judged by the stats engine on the stabilised context (race, feats from any source), so a feat granted late
    by an enhancement still counts [E, item ``Requirements`` of the cache; the Builder shows such items but the game refuses them;
    review finding F4, 2026-11-06]."""
    if item_reqs:
        effect["reqs"] = _merge_reqs(effect.get("reqs"), item_reqs)
    return effect


def unwearable(result: GearResult, race: str | None = None, feats: dict | None = None, data=None) -> list[dict]:
    """Items of ``result`` whose requirements a character of ``race`` owning the feat multiset ``feats`` does not meet.

    ``_gate`` keeps such an item in its slot and silently drops its effects (an inert item); this lists them so that a search or a
    report never counts them as worn: ``[{"slot", "item", "unmet": [text, ...]}]``. ``race=None`` / ``feats=None`` leave the matching
    requirement types unevaluated (see ``objectives.item_requirements_unmet``). Items with no requirements are never listed."""
    from . import objectives
    data = _load_data(data)
    out = []
    for slot, entry in sorted(result.slots.items()):
        item = entry.get("data") or {}
        if not result.gated.get(entry.get("item")) and not item.get("requirements"):
            continue
        unmet = objectives.item_requirements_unmet(item, race, dict(feats) if feats is not None else None, data)
        if unmet:
            out.append({"slot": slot, "item": entry["item"], "unmet": unmet})
    return out


def _item_effect(effect: dict) -> dict:
    """Copie d'un effet direct d'objet, marqué effet d'objet."""
    e = _plain_copy(effect)
    e["as_item"] = True
    return e


def _count_sets(result: GearResult, item: dict, rec: dict, suppress: bool) -> list:
    """Compte les sets d'un objet (sauf suppression par un augment) et de ses augments; rend les noms comptés (pour ``_remove_item``)."""
    names = [] if suppress else list(item.get("set_bonuses", []))
    for aug in rec["augments"]:
        if aug["slot"] is not None:         # an augment with no compatible slot is not socketed (see _apply_item)
            names.extend(aug["sets"])
    for n in names:
        result.set_counts[n] = result.set_counts.get(n, 0) + 1
    return names


_CONFLUX_RE = re.compile(r"^(.+?) / Planar Conflux Set Bonus$")


def _canonical_set_counts(counts: dict, data, worn: dict | None = None) -> dict:
    """Set counts keyed by the cache's own set names: a name that differs only by case or spacing from a known set is merged into it.

    The DDO Builder data spells one filigree's set "The City's BEacon" next to "The City's Beacon" on its siblings (typo in the source
    XML); without this the set never resolved, its tiers were lost and ``legal.check_gear`` refused the gear [E, review finding F11,
    2026-11-06]. Unknown names are kept as they are (reported as unresolved)."""
    known = {" ".join(str(n).split()).casefold(): n for n in data.sets}
    out: dict = {}
    focus = worn if worn is not None else counts          # the sets whose Planar Focus piece is worn
    for name, count in counts.items():
        m = _CONFLUX_RE.match(str(name))
        if m and name not in data.sets:
            # The inline "Planar Conflux" augment names its set "<X> / Planar Conflux Set Bonus", which no set carries; its text gives the
            # bonus of the Planar Focus worn at the same time, so it adds one piece to "Planar Focus: <X>" only when that Focus is worn and
            # the phantom name is dropped otherwise [M] augment text and set icon names, 2026-12-16.
            target = f"Planar Focus: {m.group(1)}"
            if target in data.sets and focus.get(target, 0) > 0:
                out[target] = out.get(target, 0) + count
            continue
        key = name if name in data.sets else known.get(" ".join(str(name).split()).casefold(), name)
        out[key] = out.get(key, 0) + count
    return out


def _apply_sets(result: GearResult, placed: dict, mine: list[dict], data, rare) -> None:
    """Filigranes du jeu retenu, puis paliers de sets (objets/augments et filigranes)."""
    for key, label, limit in (("filigrees", "Filigree", MAX_FILIGREE),
                              ("artifact_filigrees", "Artifact Filigree", MAX_ARTIFACT_FILIGREE)):
        fils = [f for rec in mine for f in rec[key]]
        if len(fils) > limit:
            result.warnings.append(f"{len(fils)} {label.lower()}s for a maximum of {limit}")
        counts: Counter = Counter()
        seen_names: set = set()
        rare_copy = {f["name"] for f in fils[:limit] if f["name"] and f["rare"]}      # a rare mark on any copy of a name marks the one that counts
        for n, f in enumerate(fils[:limit], start=1):
            if not f["name"]:
                continue
            if f["name"] in seen_names:
                # [M] a filigree goes once per carrier (rule gear.filigree_duplicate): a second copy gives no effect and no set piece, 2026-12-16
                result.warnings.append(f"gear.filigree_duplicate: {label.lower()} {f['name']!r} is listed more than once on one carrier: "
                                       "the extra copy is ignored. Fix: remove the duplicate line.")
                continue
            seen_names.add(f["name"])
            fdef = data.filigrees[f["name"]]
            is_rare = f["name"] in rare_copy or rare is True or (not isinstance(rare, bool) and rare and f["name"] in rare)
            effects = list(fdef.get("effects", [])) + (list(fdef.get("rare_effects", [])) if is_rare else [])
            result.effects.extend((_item_effect(e), f"{label} {n}: {f['name']}") for e in effects)
            counts.update(fdef.get("sets") or ([fdef["set"]] if fdef.get("set") else []))
        # [E] Build.cpp:5252-5340 (ApplyFiligree -> ApplySetBonus -> AddSetBonusStack) : les filigranes de l'arme sentiente
        # et ceux de l'artefact, comme les objets et les augments, incrémentent le MÊME compteur par nom de set.
        for set_name, count in counts.items():
            result.set_counts[set_name] = result.set_counts.get(set_name, 0) + count
    _apply_set_tiers(result, data)


def _apply_set_tiers(result: GearResult, data) -> None:
    """Canonicalise ``result.set_counts`` and append the effects of every reached set tier (labelled ``Set: name (count)``).
    Idempotent for a result whose set effects were stripped first (see :func:`_strip_set_effects`)."""
    result.set_counts = _canonical_set_counts(result.set_counts, data)
    for set_name, count in sorted(result.set_counts.items()):
        sdef = data.sets.get(set_name)
        if not sdef:
            msg = f"unknown set: {set_name}"
            if msg not in result.warnings:
                result.warnings.append(msg)
            continue
        for tier in sdef["tiers"]:
            if tier["count"] <= count:
                label = f"Set: {set_name} ({tier['count']})"
                result.effects.extend((_item_effect(e), label) for e in tier["effects"])


def _strip_set_effects(result: GearResult) -> None:
    """Remove the set-tier effects already in ``result`` (so that they can be recomputed after a count changed)."""
    result.effects = [(e, src) for e, src in result.effects if not str(src).startswith("Set: ")]


def _view(slot: str, entry: dict) -> dict:
    """Vue d'un objet porté : bloc ``weapon``/``armor`` du .item + nom, emplacement, groupes, ``data``."""
    item = entry["data"]
    view = {"name": entry["item"], "slot": slot, "data": item}
    view.update(item.get("weapon") or {})
    if item.get("armor"):
        view["armor"] = item["armor"]
        view.update({k: v for k, v in item["armor"].items() if k not in view})
        if item["armor"].get("type"):
            view["type"] = item["armor"]["type"]
    groups = set((item.get("weapon") or {}).get("groups", []))
    if (item.get("weapon") or {}).get("type"):
        groups.add(item["weapon"]["type"])
    if view.get("type") == "RuneArm":
        view["type"] = "Rune Arm"          # engine loop 96: the cache spells the craftable rune arms "RuneArm", the requirement handlers and stances "Rune Arm"
        groups.add("Rune Arm")
    view["groups"] = groups
    return view


def _is_shield(item: dict) -> bool:
    """Bouclier ou orbe : bloc ``armor`` avec ``shield_bonus``, ou type d'arme de bouclier."""
    weapon_type = (item.get("weapon") or {}).get("type", "")
    return bool((item.get("armor") or {}).get("shield_bonus")) or weapon_type in SHIELD_TYPES


def _fill_views(result: GearResult) -> None:
    """Renseigne ``weapon_main``, ``weapon_off``, ``armor``, ``shield`` depuis les emplacements."""
    w1, w2, armor = (result.slots.get(s) for s in ("Weapon1", "Weapon2", "Armor"))
    if w1:
        result.weapon_main = _view("Weapon1", w1)
    if w2 and _is_shield(w2["data"]):
        result.shield = _view("Weapon2", w2)
    elif w2:
        result.weapon_off = _view("Weapon2", w2)
    if armor:
        result.armor = _view("Armor", armor)


def _detail(rec: dict, slot: str) -> dict:
    """Ligne de détail d'une entrée placée (pour les rapports et le débogage)."""
    return {"slot": slot, "item": rec["item_name"], "item_method": rec["item_method"],
            "augments": [(a["text"], a["name"], a["method"], a["slot"]) for a in rec["augments"]]}


# --------------------------------------------------------------------------- Reference endgame kits (opt-in, level D)

#: Typical endgame gear per engine, derived from the KB (data/gear-reference-kits.json). NEVER applied unless a
#: scenario asks for it (``reference_kit``), and every application is announced in the warnings and in
#: ``coverage["reference_kit"]``.
KITS_PATH = ROOT / "data" / "gear-reference-kits.json"
#: A KB build feeds a kit when its gear is endgame-grade with at least this many lines and this resolved share
#: (the same bar as score.KB_MIN_LINES / KB_MIN_RATIO) [D].
KIT_MIN_LINES, KIT_MIN_RATIO = 30, 0.95
KIT_MAX_FILIGREE, KIT_MAX_ARTIFACT = 10, 5       # [E] legal slots: a sentient weapon holds 10 filigrees, a minor artifact 5 (15 in total); the old 15 mixed the total with the sentient count, 2026-12-16
_KIT_CACHE: dict = {}


def load_kits(path: Path | None = None) -> dict:
    """``{engine: kit}`` from data/gear-reference-kits.json (empty dict when the file is absent)."""
    path = Path(path) if path else KITS_PATH
    key = (str(path), path.stat().st_mtime_ns if path.exists() else 0)
    hit = _KIT_CACHE.get(key)
    if hit is None:
        doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        engines = doc.get("engines", {})
        for kit in engines.values():                     # the file may predate the legal limits: apply them on load
            if isinstance(kit, dict):
                if len(kit.get("filigrees") or []) > KIT_MAX_FILIGREE:
                    kit["filigrees"] = list(kit["filigrees"])[:KIT_MAX_FILIGREE]
                if len(kit.get("artifact_filigrees") or []) > KIT_MAX_ARTIFACT:
                    kit["artifact_filigrees"] = list(kit["artifact_filigrees"])[:KIT_MAX_ARTIFACT]
        _KIT_CACHE.clear()
        _KIT_CACHE[key] = hit = engines
    return hit


def kit_text(kit: dict, engine: str = "") -> str:
    """Kit -> text in the DDO Builder export layout read by :func:`parse` (filigrees hang on the last item)."""
    lines = [f"[Reference kit {engine}]"]
    for slot in PROFILE_SLOTS:
        spec = (kit.get("slots") or {}).get(slot)
        if not spec:
            continue
        lines.append("{" + spec["item"] + "}")
        lines += ["    {" + a + "}" for a in spec.get("augments", [])]
    lines += ["<Filigree> {" + f + "}" for f in kit.get("filigrees", [])]
    lines += ["<ArtifactFiligree> {" + f + "}" for f in kit.get("artifact_filigrees", [])]
    return "\n".join(lines) + "\n"


def _kit_slot_items(rec_by_slot: dict) -> dict:
    """``{slot: (item name, [augment names that found a slot])}`` of one resolved gear set."""
    out = {}
    for slot, rec in rec_by_slot.items():
        out[slot] = (rec["item_name"], [a["name"] for a in rec["augments"] if a["name"] and a["slot"]])
    return out


def _kit_pools(builds_dir: Path | None, scenario: str, data, only: list[str] | None) -> dict:
    """``{engine: [{"id", "slots", "filigrees", "artifact"}]}``: the resolved gear of every complete level-36 KB build, by engine."""
    from . import buildmodel, damage, scenario as scenario_mod, stats
    index = _index_for(data)
    sc = scenario_mod.get(scenario)
    pools: dict[str, list] = defaultdict(list)
    for path in sorted((builds_dir or buildmodel.BUILDS_DIR).glob("*.json")):
        b = buildmodel.load(str(path))
        if b.level != 36 or (only and path.stem[:8] not in only):
            continue
        sheet = stats.compute(b, sc)
        cov = sheet["coverage"]["gear"]
        if not gear_adequate(cov) or cov.get("lines", 0) < KIT_MIN_LINES or cov.get("ratio", 0) < KIT_MIN_RATIO:
            continue
        engine, _ = damage.detect_engine(b, sheet)
        if engine is None:          # round 8: no evidence of an engine: the build feeds no kit pool
            continue
        entries = parse(b.gear_text or "")
        names = gear_sets(entries)
        records = [_match_entry(e, index, 36) for e in entries]
        chosen = auto_gear_set(records, names)["chosen"] if len(names) > 1 else (names[0] if names else None)
        mine = [r for r in records if r["entry"]["slot_header"] == chosen]
        placed, _ = place_items(mine)
        pools[engine].append({"id": path.stem[:8], "slots": _kit_slot_items(placed),
                              "filigrees": [f["name"] for r in mine for f in r["filigrees"] if f["name"]],
                              "artifact": [f["name"] for r in mine for f in r["artifact_filigrees"] if f["name"]]})
    return pools


def _kit_from_pool(pool: list[dict], data) -> dict:
    """The kit of one engine from its pool of resolved KB gear sets (the rule of :func:`derive_kits`)."""
    index = _index_for(data)
    kit: dict = {"pool": len(pool), "builds": [p["id"] for p in pool], "slots": {}}
    if len(pool) == 1:
        kit["single_build_kit"] = True            # round 7 (audit gap 3): the kit is one build's gear, not a mode over builds
    for slot in PROFILE_SLOTS:
        worn = [(p["id"], p["slots"][slot]) for p in pool if slot in p["slots"]]
        if not worn:
            continue
        count = Counter(w[1][0] for w in worn)
        aug_n = {n: sum(len(w[1][1]) for w in worn if w[1][0] == n) for n in count}
        level = lambda n: data.items[n].get("min_level") or 0
        top = sorted(count, key=lambda n: (-count[n], -aug_n[n], -level(n), n))[0]
        rows = [w[1][1] for w in worn if w[1][0] == top]
        sizes = sorted(len(r) for r in rows)
        take = sizes[len(sizes) // 2]
        freq = Counter(a for r in rows for a in dict.fromkeys(r))
        augs: list[str] = []
        for cand, _ in sorted(freq.items(), key=lambda kv: (-kv[1], kv[0])):
            if len(augs) >= take:
                break
            trial = resolve_augments(augs + [cand], data.items[top], index, 36)
            if all(r["slot"] for r in trial):          # keep only what still fits the item's slots together
                augs.append(cand)
        kit["slots"][slot] = {"item": top, "support": f"{count[top]}/{len(worn)}", "augments": augs}
    fil = Counter(f for p in pool for f in p["filigrees"])
    art = Counter(f for p in pool for f in p["artifact"])
    kit["filigrees"] = [f for f, _ in sorted(fil.items(), key=lambda kv: (-kv[1], kv[0]))][:KIT_MAX_FILIGREE]
    kit["artifact_filigrees"] = [f for f, _ in sorted(art.items(), key=lambda kv: (-kv[1], kv[0]))][:KIT_MAX_ARTIFACT]
    return kit


def derive_kits(builds_dir: Path | None = None, scenario: str = "P0", data=None, only: list[str] | None = None, *,
                leave_out: list[str] | None = None, leave_one_out: bool = False) -> dict:
    """Derive the kit of every engine from the complete endgame KB builds of that engine (slow: loads the whole KB).

    Rule [D]: per slot the item most often worn by the pool (tie: the one carrying more augments, then the higher item
    level, then alphabetical); its augments are the names most often found on it in the pool, as many as the median
    count of augments on it; filigrees are the most frequent 15 (sentient) and 5 (artifact). The kit is an average
    published build, not a meta ceiling. Pool = level 36, ``gear_adequate`` coverage and >= KIT_MIN_LINES lines.

    Round 7 options (keyword-only, defaults reproduce the old result exactly): ``leave_out`` lists 8-character build ids kept out of the
    pools (so a kit can be compared with a build it was not derived from); ``leave_one_out=True`` returns instead
    ``{engine: {build_id: kit derived without that build, or None when it was the only build}}`` (an engine with one build has no
    honest held-out kit, which is the ``single_build_kit`` situation). A kit carries ``single_build_kit: true`` when its pool is one build.
    """
    data = _load_data(data)
    pools = _kit_pools(builds_dir, scenario, data, only)
    skip = set(leave_out or ())
    out: dict = {}
    for engine, pool in sorted(pools.items()):
        if leave_one_out:
            out[engine] = {p["id"]: (_kit_from_pool([q for q in pool if q["id"] != p["id"] and q["id"] not in skip], data)
                                     if any(q["id"] != p["id"] and q["id"] not in skip for q in pool) else None) for p in pool}
            continue
        pool = [p for p in pool if p["id"] not in skip]
        if pool:
            out[engine] = _kit_from_pool(pool, data)
    return out


def write_kits(kits: dict, path: Path | None = None) -> Path:
    """Write the kit file with its provenance header (evidence level D)."""
    path = Path(path) if path else KITS_PATH
    doc = {"_comment": "Reference endgame kits per engine, derived from the KB by ddoengine.gear.derive_kits (python -m "
                       "ddoengine.gear --derive-kits --write). Evidence level D: the modal published gear of the engine, "
                       "NOT a meta ceiling and NOT any player's gear. Applied only when a scenario sets 'reference_kit'.",
           "level": "D", "derived_with": {"rule": " ".join(derive_kits.__doc__.strip().split("\n\n")[1].split())},
           "engines": kits}
    path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    _KIT_CACHE.clear()
    return path


def melee_style_from_feats(feat_names) -> str | None:
    """Melee engine implied by the weapon-style feats of a build, for a build with no weapon to look at [D].

    ``Shield Mastery`` / ``Improved Shield Bash`` -> melee-snb; else ``Single Weapon Fighting`` -> melee-swf; else
    ``Two Weapon Fighting`` -> melee-twf; else ``Two Handed Fighting`` -> melee-thf; else ``None``. Checked against
    the 24 melee/handwraps KB builds that have real gear: matches every melee-* engine detected from the real weapon
    (20/20); the four handwraps builds also carry Two Weapon Fighting, so keep an engine already detected as handwraps.
    """
    names = " | ".join(feat_names or ())
    if "Shield Mastery" in names or "Improved Shield Bash" in names:
        return "melee-snb"
    if "Single Weapon Fighting" in names:
        return "melee-swf"
    if "Two Weapon Fighting" in names:
        return "melee-twf"
    if "Two Handed Fighting" in names:
        return "melee-thf"
    return None


def _downgrade_class(item: dict) -> tuple:
    """The part of an item that stays the same when a kit item above ``max_ml`` is downgraded (a bow never becomes a sword, a heavy
    armour never becomes a robe): ``(weapon type, armour type)``. [D] own judgement, round 7."""
    return ((item.get("weapon") or {}).get("type"), (item.get("armor") or {}).get("type") if item.get("armor") else None)


def _has_real_gate(req) -> bool:
    """True when an item's requirements gate it for some wearers. Empty ones and a lone ``NotConstruct`` (any non-construct meets it,
    and every armour carries it) are not gates; RaceConstruct, Race, Feat, FeatAnySource and any one_of / none_of list are. [D] 2026-12-16."""
    if not req:
        return False
    if not isinstance(req, dict):
        return True
    if req.get("one_of") or req.get("none_of"):
        return True
    return any((r or {}).get("type") != "NotConstruct" for r in (req.get("all") or [])) or \
        any(k not in ("all", "one_of", "none_of") and req.get(k) for k in req)


def downgrade_item(slot: str, item_name: str, max_ml: int, data=None, exclude: frozenset | set = frozenset()) -> str | None:
    """The best replacement for ``item_name`` in ``slot`` when it is above ``max_ml``, or ``None`` when no item qualifies.

    Rule [D, round 7, own judgement; the choice is only a level-legal stand-in for the kit item, so the rule is simple and printed]:
    same slot, same weapon type and armour type, ``min_level <= max_ml``, no race / construct / feat requirement, a lone NotConstruct excepted (a stand-in must be
    wearable by anyone), not a Minor Artifact, then the highest ``min_level``, then the most buffs and effects, then the name.
    ``exclude``: names that cannot be chosen (the ring already worn in the other ring slot, engine loop 116)."""
    data = _load_data(data)
    src = data.items.get(item_name) or {}
    cls = _downgrade_class(src)
    best = None
    for name, it in data.items.items():
        if name == item_name or name in exclude or slot not in _physical(it) or _has_real_gate(it.get("requirements")) or it.get("minor_artifact"):
            continue
        ml = int(it.get("min_level") or 0)
        if ml > int(max_ml) or _downgrade_class(it) != cls:
            continue
        if not (it.get("buffs") or it.get("effects") or it.get("weapon") or it.get("armor")):
            continue
        key = (-ml, -(len(it.get("buffs") or []) + len(it.get("effects") or [])), name)
        if best is None or key < best[0]:
            best = (key, name)
    return best[1] if best else None


def level_legal_kit(kit: dict, max_ml: int, data=None) -> tuple[dict, list[dict]]:
    """``(kit', changes)``: the kit with every item above ``max_ml`` replaced (:func:`downgrade_item`) or dropped.

    ``changes`` is ``[{"slot", "item", "min_level", "action": "downgraded" | "dropped" | "augment_dropped", "to"}]``. The augments of a replaced item are
    dropped with it (they were chosen for another item); an augment of a kept item whose ``min_level`` is above ``max_ml`` is dropped
    too (``augment_dropped``, ``item`` is the augment name); sentient filigrees need ML 20+ (``src#maint-equipement``) [M], so they are
    dropped from a kit when ``max_ml < SENTIENT_MIN_ML``. The input kit is not modified."""
    data = _load_data(data)
    out = copy.deepcopy(kit)
    changes: list[dict] = []
    worn_rings = {sp["item"] for sl, sp in (out.get("slots") or {}).items() if sl in ("Ring1", "Ring2")
                  and int((data.items.get(sp["item"]) or {}).get("min_level") or 0) <= int(max_ml)}
    for slot in list(out.get("slots") or {}):
        spec = out["slots"][slot]
        it = data.items.get(spec["item"])
        if it is None:
            continue
        ml = int(it.get("min_level") or 0)
        if ml <= int(max_ml):
            kept_aug = []
            for aug in spec.get("augments") or []:
                aml = int((data.augments.get(aug) or {}).get("min_level") or 0)
                if aml > int(max_ml):
                    changes.append({"slot": slot, "item": aug, "min_level": aml, "action": "augment_dropped", "to": None})
                else:
                    kept_aug.append(aug)
            if len(kept_aug) != len(spec.get("augments") or []):
                spec["augments"] = kept_aug
            continue
        repl = downgrade_item(slot, spec["item"], max_ml, data, exclude=worn_rings if slot in ("Ring1", "Ring2") else frozenset())
        if repl is not None and slot in ("Ring1", "Ring2"):
            worn_rings.add(repl)              # the other ring slot must not take the same stand-in
        if repl is None:
            del out["slots"][slot]
            changes.append({"slot": slot, "item": spec["item"], "min_level": ml, "action": "dropped", "to": None})
        else:
            out["slots"][slot] = {"item": repl, "support": "downgrade", "augments": []}
            changes.append({"slot": slot, "item": spec["item"], "min_level": ml, "action": "downgraded", "to": repl})
    if int(max_ml) < SENTIENT_MIN_ML and (out.get("filigrees") or out.get("artifact_filigrees")):
        changes.append({"slot": "Filigree", "item": f"{len(out.get('filigrees') or [])} sentient + "
                                                    f"{len(out.get('artifact_filigrees') or [])} artifact", "min_level": SENTIENT_MIN_ML,
                        "action": "dropped", "to": None})
        out["filigrees"], out["artifact_filigrees"] = [], []
    items = data.items
    w1 = (out.get("slots") or {}).get("Weapon1")
    if out.get("filigrees") and not (w1 and (items.get(w1["item"]) or {}).get("accepts_sentience")):
        changes.append({"slot": "Filigree", "item": f"{len(out['filigrees'])} sentient", "min_level": SENTIENT_MIN_ML,
                        "action": "dropped", "to": None})         # no sentient weapon to carry them
        out["filigrees"] = []
    if out.get("artifact_filigrees") and not any((items.get(sp["item"]) or {}).get("minor_artifact") for sp in (out.get("slots") or {}).values()):
        changes.append({"slot": "ArtifactFiligree", "item": f"{len(out['artifact_filigrees'])} artifact", "min_level": SENTIENT_MIN_ML,
                        "action": "dropped", "to": None})         # no worn minor artifact to carry them
        out["artifact_filigrees"] = []
    return out, changes


SENTIENT_MIN_ML = 20            # [M] src#maint-equipement line 71 (audit-gear-sets 6.7): sentient weapons need ML 20+

#: Round 7 constants with evidence letters (design 1.3.1); every D entry has a ``PARAM_RANGES`` entry.
PARAMS = {
    "sentient_min_ml": {"value": SENTIENT_MIN_ML, "evidence": "M", "source": "src#maint-equipement line 71: sentient weapons need ML 20+"},
    "item_ml_cap": {"value": 36, "evidence": "E", "source": "level cap, update 81.4 (catalog.ITEM_ML_CAP)"},
    "downgrade_rule": {"value": "same slot, weapon type and armour type; highest min_level <= max_ml; no requirement; most buffs; name",
                       "evidence": "D", "source": "own judgement, round 7 (a level-legal stand-in for a kit item above max_ml)"},
}
PARAM_RANGES = {"downgrade_rule": "a rule (judgement, not swept); the downgraded items are listed in coverage['reference_kit']['level_gate']"}


def resolve_reference_kit(engine: str, level: int = 36, data=None, kits: dict | None = None, *,
                          max_ml: int | None = None) -> GearResult | None:
    """Resolve the reference kit of an engine into a :class:`GearResult` (``coverage["reference_kit"]`` says what it is).

    ``max_ml`` (round 7, keyword-only, ``None`` = the old behaviour: the whole ML 28-35 kit at any ``level``): the kit is made
    level-legal first (:func:`level_legal_kit`): every item above ``max_ml`` is replaced by the best wearable item of its slot and
    weapon / armour type or dropped, and the changes are listed in ``coverage["reference_kit"]["level_gate"]``. Pass ``max_ml=level``
    when pricing a sheet at a level below 36 (audit-gear-sets 6.3: the ungated kit gave 1640 DPS at L8 against 236 for the best real
    ML <= 8 gear)."""
    kits = kits if kits is not None else load_kits()
    kit = kits.get(engine)
    if not kit:
        return None
    changes: list[dict] = []
    if max_ml is not None:
        kit, changes = level_legal_kit(kit, max_ml, data)
    res = resolve(parse(kit_text(kit, engine)), level, data)
    res.coverage["reference_kit"] = {"engine": engine, "level": "D", "pool": kit.get("pool"), "builds": kit.get("builds"),
                                     "hypothetical": True}
    if max_ml is not None:
        res.coverage["reference_kit"]["level_gate"] = {"max_ml": int(max_ml), "changes": changes}
        res.warnings += [f"[gear] reference kit {c['action']}: {c['item']!r} (ML {c['min_level']}) -> {c['to']!r} at max_ml {int(max_ml)}"
                         for c in changes]
    return res


# --------------------------------------------------------------------------- Audit of the whole KB (measure before fixing)

def gear_format(text: str) -> str:
    """Layout of a gear field: ``empty`` (nothing but set headers), ``export`` (``{Item}`` lines), ``slot-lines``
    (``Slot: Item -> source``), ``prose`` (free text, never read as gear)."""
    body = [l for l in (text or "").splitlines() if l.strip() and not _HEADER_RE.match(l) and not re.match(r"^\s*\w[\w ]*:\s*$", l)]
    if not body:
        return "empty"
    if not parse(text):
        return "prose"
    return "export" if any(_ITEM_RE.match(l) for l in (text or "").splitlines()) else "slot-lines"


_PROSE_MIN_CHARS = 12


def scan_prose(text: str, data=None) -> list[dict]:
    """Exact item names mentioned in free text (``[{name, variants}]``); REVIEW ONLY, never applied as gear.

    A prose mention is leveling advice, a wish list or a story about a past life as often as worn gear, so it is
    reported and left out of the sheet. Matching: normalised full item name on word boundaries, names of at least
    12 characters; the legendary variant of a mentioned name is not guessed.
    """
    data = _load_data(data)
    index = _index_for(data)
    keys = getattr(index, "_prose_keys", None)
    if keys is None:
        keys = {}
        for name in data.items:
            if len(name) >= _PROSE_MIN_CHARS:
                keys.setdefault(norm(name), []).append(name)
        index._prose_keys = keys
    padded = " " + norm(text or "") + " "
    return [{"name": names[0], "variants": len(names)} for key, names in sorted(keys.items()) if f" {key} " in padded]


def audit_kb(paths: list[Path] | None = None, data=None, guess: float | None = None) -> list[dict]:
    """One row per KB build (all of them, not only the export layout): layout, resolution by kind and method,
    profile (empty slots, augment fill, grade), review lines, prose mentions."""
    data = _load_data(data)
    rows = []
    for path in paths if paths is not None else sorted((ROOT / "data" / "builds").glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        text = doc.get("gear") or ""
        fmt = gear_format(text)
        row = {"id": path.stem[:8], "name": doc.get("name", ""), "format": fmt, "chars": len(text)}
        extra = " ".join([doc.get("description") or "", doc.get("other_notes") or ""] +
                         [c.get("text", "") for c in doc.get("comments") or []])
        if fmt in ("export", "slot-lines"):
            res = resolve(parse(text), _level_of(doc), data, gear_set="auto", guess=guess)
            cov = res.coverage
            row.update(lines=cov["all_sets"]["lines"], resolved=cov["all_sets"]["resolved"],
                       by_kind=cov["all_sets"]["lines_by_kind"], resolved_by_kind=cov["all_sets"]["resolved_by_kind"],
                       methods=cov["all_sets"]["methods"], unresolved=cov["all_sets"]["unresolved"],
                       profile=cov["profile"], review=cov["review"], gear_set=res.gear_set,
                       gear_set_auto=bool(cov.get("gear_set_auto", {}).get("switched")), gear_sets=cov["gear_sets"])
        else:
            row.update(lines=0, resolved=0, by_kind={}, resolved_by_kind={}, methods={}, unresolved=[],
                       profile={"grade": "none", "slots_filled": 0, "slots_total": len(PROFILE_SLOTS),
                                "empty_slots": list(PROFILE_SLOTS), "augment_fill": 0.0, "augment_slots": 0,
                                "augment_lines": 0, "filigree_lines": 0, "median_item_level": 0},
                       review=[], gear_set=None, gear_set_auto=False, gear_sets=[])
        row["mentions"] = [m["name"] for m in scan_prose(text if fmt == "prose" else "", data)]
        row["mentions_elsewhere"] = [m["name"] for m in scan_prose(extra, data)] if fmt not in ("export", "slot-lines") else []
        row["kit_recommended"] = not (fmt in ("export", "slot-lines") and row["profile"]["grade"] == "endgame")
        rows.append(row)
    return rows


def format_audit(rows: list[dict]) -> str:
    """Text summary of :func:`audit_kb`: layouts, grades, resolution, causes of non-resolution, review lines."""
    total = len(rows)
    by_fmt = Counter(r["format"] for r in rows)
    by_grade = Counter(r["profile"]["grade"] for r in rows)
    lines = [f"KB gear audit: {total} builds", "",
             "layouts: " + ", ".join(f"{k} {v}" for k, v in sorted(by_fmt.items())),
             "grades: " + ", ".join(f"{k} {v}" for k, v in sorted(by_grade.items())),
             f"kit recommended (no endgame-grade readable gear): {sum(r['kit_recommended'] for r in rows)}/{total}", ""]
    kinds = ("item", "augment", "filigree")
    tot = {k: [0, 0] for k in kinds}
    meth: dict = {k: Counter() for k in kinds}
    for r in rows:
        for k in kinds:
            tot[k][0] += r["resolved_by_kind"].get(k, 0)
            tot[k][1] += r["by_kind"].get(k, 0)
            meth[k].update(r["methods"].get(k, {}))
    for k in kinds:
        a, n = tot[k]
        lines.append(f"{k}: {a}/{n}" + (f" ({a / n:.1%})" if n else "") + "  " + ", ".join(f"{m} {c}" for m, c in meth[k].most_common()))
    read = [r for r in rows if r["format"] in ("export", "slot-lines")]
    slots = sum(r["profile"]["slots_filled"] for r in read)
    aug_l = sum(r["profile"]["augment_lines"] for r in read)
    aug_s = sum(r["profile"]["augment_slots"] for r in read)
    lines.append(f"slots filled (read builds): {slots}/{len(read) * len(PROFILE_SLOTS)}; "
                 f"augment slots filled: {aug_l}/{aug_s}" + (f" ({aug_l / aug_s:.1%})" if aug_s else ""))
    unresolved = [(r["id"], u) for r in rows for u in r["unresolved"]]
    lines += ["", f"unresolved lines: {len(unresolved)}"] + [f"  {i} {u}" for i, u in unresolved]
    guesses = Counter(x["method"] for r in rows for x in r["review"] if x["applied"])
    lines.append("review lines by method (applied): " + ", ".join(f"{m} {c}" for m, c in guesses.most_common()))
    auto = [r["id"] for r in rows if r["gear_set_auto"]]
    lines.append(f"gear set switched automatically: {', '.join(auto) or 'none'}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- Rapport de couverture

def build_paths(root: Path | None = None) -> list[Path]:
    """Fichiers the KB build files (*.json) dont le champ gear est lisible (format export ou lignes ``Emplacement: Objet``)."""
    root = root or ROOT / "data" / "builds"
    out = []
    for path in sorted(root.glob("*.json")):
        try:
            gear = json.loads(path.read_text(encoding="utf-8")).get("gear") or ""
        except (OSError, ValueError):
            continue
        if parse(gear):
            out.append(path)
    return out


def coverage_report(paths: list[Path] | None = None, data=None) -> list[dict]:
    """Une ligne par build au format export : lignes, résolu par catégorie, flou, niveau supposé, non chiffré."""
    data = _load_data(data)
    rows = []
    for path in paths if paths is not None else build_paths():
        doc = json.loads(path.read_text(encoding="utf-8"))
        level = _level_of(doc)
        result = resolve(parse(doc.get("gear") or ""), level, data)
        alls, sel = result.coverage["all_sets"], result.coverage
        rows.append({"id": path.stem[:8], "name": doc.get("name", ""), "level": level, "sets": len(sel["gear_sets"]),
                     "lines": alls["lines"], "resolved": alls["resolved"], "fuzzy": alls["fuzzy"],
                     "by_kind": alls["lines_by_kind"], "resolved_by_kind": alls["resolved_by_kind"],
                     "methods": alls["methods"], "unresolved": alls["unresolved"], "ratio": alls["ratio"],
                     "assumed_level": sel["assumed_level"], "unquantified": sel["unquantified"],
                     "warnings": len(result.warnings)})
    return rows


def _level_of(doc: dict) -> int:
    """Niveau du build (``level_cap``) ou 36."""
    m = re.search(r"\d+", str(doc.get("level_cap") or ""))
    return int(m.group()) if m and 1 <= int(m.group()) <= 40 else 36


def format_report(rows: list[dict]) -> str:
    """Tableau Markdown de couverture par build + totaux par catégorie et par méthode."""
    kinds = ("item", "augment", "filigree")
    lines = ["| Build | Lignes | Objets | Augments | Filigranes | Flou | Niveau supposé | Non chiffré | Non résolus | Taux |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    tot = {"lines": 0, "resolved": 0, "fuzzy": 0, "assumed_level": 0, "unquantified": 0,
           "by_kind": Counter(), "resolved_by_kind": Counter(), "methods": {k: Counter() for k in kinds}}
    for r in rows:
        cells = [f"{r['resolved_by_kind'].get(k, 0)}/{r['by_kind'].get(k, 0)}" for k in kinds]
        lines.append(f"| {r['id']} | {r['lines']} | {cells[0]} | {cells[1]} | {cells[2]} | {r['fuzzy']} | "
                     f"{r['assumed_level']} | {r['unquantified']} | {len(r['unresolved'])} | {r['ratio']:.1%} |")
        for key in ("lines", "resolved", "fuzzy", "assumed_level", "unquantified"):
            tot[key] += r[key]
        tot["by_kind"].update(r["by_kind"])
        tot["resolved_by_kind"].update(r["resolved_by_kind"])
        for k in kinds:
            tot["methods"][k].update(r["methods"].get(k, {}))
    cells = [f"{tot['resolved_by_kind'][k]}/{tot['by_kind'][k]}" for k in kinds]
    ratio = tot["resolved"] / tot["lines"] if tot["lines"] else 1.0
    lines.append(f"| **Total ({len(rows)})** | {tot['lines']} | {cells[0]} | {cells[1]} | {cells[2]} | {tot['fuzzy']} | "
                 f"{tot['assumed_level']} | {tot['unquantified']} | {tot['lines'] - tot['resolved']} | {ratio:.1%} |")
    lines.append("")
    for k in kinds:
        n = tot["by_kind"][k]
        share = ", ".join(f"{m} {c} ({c / n:.1%})" for m, c in sorted(tot["methods"][k].items(), key=lambda x: -x[1]))
        lines.append(f"- {k} : {tot['resolved_by_kind'][k]}/{n} ({tot['resolved_by_kind'][k] / n:.1%}) : {share}" if n else f"- {k} : 0")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """CLI : couverture des builds lisibles ; ``--audit`` (tout le KB), ``--review`` (appariements non exacts),
    ``--derive-kits [--write]`` (kits d'équipement de référence), ``--unresolved``."""
    args = argv if argv is not None else sys.argv[1:]
    if "--derive-kits" in args:
        kits = derive_kits()
        for engine, kit in kits.items():
            sys.stdout.write(f"{engine}: pool {kit['pool']} ({', '.join(kit['builds'])}), {len(kit['slots'])} slots, "
                             f"{len(kit['filigrees'])} filigrees, {len(kit['artifact_filigrees'])} artifact filigrees\n")
        if "--write" in args:
            sys.stdout.write(f"written: {write_kits(kits)}\n")
        return 0
    if "--audit" in args or "--review" in args:
        rows = audit_kb(guess=0.8 if "--guess" in args else None)
        if "--audit" in args:
            sys.stdout.write(format_audit(rows) + "\n")
        if "--review" in args:
            for r in rows:
                for x in r["review"]:
                    sys.stdout.write(f"{r['id']} {x['kind']} {x['text']!r} -> {x['resolved_to']!r} {x['method']} "
                                     f"{x['confidence']:.2f} [{x['source'][:90]}]\n")
        return 0
    rows = coverage_report()
    sys.stdout.write(format_report(rows) + "\n")
    if "--unresolved" in args:
        for r in rows:
            for u in r["unresolved"]:
                sys.stdout.write(f"{r['id']} {u}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
