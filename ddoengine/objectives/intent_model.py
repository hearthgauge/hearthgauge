"""``Intent`` (the frozen description of what a run optimises) with its validators and the past-life name table, plus the content access
rules (which adventure packs a content tier owns, what a build uses, what it misses). Depends on ``base`` and ``sheets``.
"""
from __future__ import annotations

import dataclasses
import functools
import hashlib
import json
import re

from .base import BUDGET_PROFILES, CONTENTS, D_POLICIES, PAST_LIFE_KINDS, PAST_LIVES, QUESTS_XML, ROLES, TOMES, VERDICT_RANK
from .sheets import _gear_result, _gear_with_embedded


# --------------------------------------------------------------------------- Intent
def _fix(msg: str, fix: str) -> ValueError:
    return ValueError(f"{msg} Fix: {fix}")


def _tuple(x):
    if x is None or isinstance(x, tuple):
        return x
    if isinstance(x, (list, set, frozenset)):
        return tuple(sorted(x)) if isinstance(x, (set, frozenset)) else tuple(x)
    return (x,)


def _close(name, universe) -> str:
    import difflib
    near = difflib.get_close_matches(str(name), sorted(universe), n=3, cutoff=0.6)
    return f" Did you mean {', '.join(repr(x) for x in near)}?" if near else ""


def _validate_names(intent) -> None:
    """Review F07: a mistyped race / class / pack must fail loudly with the right advice, not become a run with no seed.

    ``races``, ``must_classes``, ``ban_classes`` and ``packs`` are checked against the data cache (heroic classes, races,
    adventure packs, paid universal trees). Nothing is loaded when none of them is given."""
    if not (intent.races or intent.must_classes or intent.ban_classes or intent.packs):
        return
    from .. import cache
    data = cache.load()
    classes = {c for c in data.classes if c not in ("Epic", "Legendary", "Unknown")}
    for field, universe, what in (("races", set(data.races), "race"), ("must_classes", classes, "class"), ("ban_classes", classes, "class"),
                                  ("packs", known_packs(data), "pack, paid universal tree or destiny")):
        for name in getattr(intent, field) or ():
            if name not in universe:
                raise _fix(f"unknown {what} {name!r} in {field}.{_close(name, universe)}",
                           f"pass an existing {what} name (case-sensitive, as in the data cache: {len(universe)} known).")
    both = sorted(set(intent.must_classes) & set(intent.ban_classes))
    if both:
        raise _fix(f"class {both[0]!r} is both required (must_classes) and banned (ban_classes).", "remove it from one of the two lists.")


def _lives_spec(spec) -> tuple:
    """Canonical ``past_lives_spec``: a sorted tuple of ``(kind, name, count)``. Accepts that tuple / list form or ``{kind: {name: count}}``."""
    if not spec:
        return ()
    rows = []
    if isinstance(spec, dict):
        for kind, names in spec.items():
            if not isinstance(names, dict):
                raise _fix(f"past_lives_spec[{kind!r}] must be an object {{name: count}}.", "pass {kind: {name: count}} with kind in class, race, epic, iconic.")
            rows += [(kind, n, c) for n, c in names.items()]
    else:
        for r in spec:
            if not isinstance(r, (list, tuple)) or len(r) != 3:
                raise _fix(f"past_lives_spec entry {r!r} is not (kind, name, count).", "pass (kind, name, count) triples.")
            rows.append(tuple(r))
    out: dict = {}
    for kind, name, count in rows:
        if kind not in PAST_LIFE_KINDS:
            raise _fix(f"unknown past life kind {kind!r}.", "use one of " + ", ".join(PAST_LIFE_KINDS) + ".")
        if not isinstance(name, str) or not name:
            raise _fix(f"past life name {name!r} must be a non-empty string.", "use the name of the cache feat without the 'Past Life: ' prefix.")
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 3:
            raise _fix(f"past life count {count!r} of {name!r} is out of range.", "use an integer from 1 to 3 (omit a life the player does not have).")
        out[(kind, name)] = count
    return tuple(sorted((k, n, c) for (k, n), c in out.items()))


def past_life_names() -> dict:
    """``{kind: frozenset(names)}`` of the past lives a player can have, in the canonical spelling ``Build.past_lives`` uses (the names
    ``catalog.past_lives_for`` emits for ``max`` at the premium tier: 'Doublestrike', not 'Martial Sphere: Doublestrike')."""
    global _PAST_LIFE_NAMES
    if _PAST_LIFE_NAMES is None:
        import types
        from .. import catalog
        from .. import cache
        lives = catalog.past_lives_for(types.SimpleNamespace(past_lives="max", content="premium"))
        races = cache.load().races
        lives["race"] = {n: 3 for n, r in races.items() if not r.get("iconic_classes")}
        lives["iconic"] = {n: 3 for n, r in races.items() if r.get("iconic_classes")}      # iconic lives are named after the iconic race
        _PAST_LIFE_NAMES = {k: frozenset(v) for k, v in lives.items()}
    return _PAST_LIFE_NAMES


_PAST_LIFE_NAMES = None


def _validate_life(self) -> None:
    """Rules of the life fields (app M4 lot B): a first life has 28 points and no past lives; ``custom`` and the spec go together;
    names of the spec are checked against the lives the cache knows (closest matches in the message)."""
    if not isinstance(self.point_buy, int) or isinstance(self.point_buy, bool) or not 28 <= self.point_buy <= 36:
        raise _fix(f"point_buy must be an integer 28..36, got {self.point_buy!r}.", "pass point_buy=28 for a first life, up to 36 for a completionist.")
    if not isinstance(self.reincarnated, bool):
        raise _fix(f"reincarnated must be true or false, got {self.reincarnated!r}.", "pass reincarnated=False for a first life.")
    if self.past_lives == "custom" and not self.past_lives_spec:
        raise _fix("past_lives='custom' needs a past_lives_spec.", "pass past_lives_spec={'class': {'Fighter': 3}} or use past_lives='none' or 'keep-seed'.")
    if self.past_lives != "custom" and self.past_lives_spec:
        raise _fix(f"past_lives_spec is only read with past_lives='custom', got {self.past_lives!r}.", "set past_lives='custom'.")
    if not self.reincarnated:
        if self.past_lives != "none":
            raise _fix(f"a first life has no past lives (past_lives={self.past_lives!r}).", "pass past_lives='none' with reincarnated=False.")
        if self.point_buy == 36:                                   # the default pool: a first life has 28 (legal.Access.first_life)
            object.__setattr__(self, "point_buy", 28)
        elif self.point_buy != 28:
            raise _fix(f"a first life has 28 points, got point_buy={self.point_buy}.", "pass point_buy=28 or omit it.")
    if self.past_lives_spec:
        known = past_life_names()
        for kind, name, _c in self.past_lives_spec:
            if name not in known[kind]:
                raise _fix(f"unknown {kind} past life {name!r}.{_close(name, set(known[kind]))}",
                           f"use a name of the {kind} past lives of the cache ({len(known[kind])} known).")


def _coerce_leveling(self) -> None:
    """``Intent.leveling``: a preset name or a dict becomes a ``LevelingSpec``; anything else but a spec or None is refused."""
    if self.leveling is not None:
        from .. import leveling as _lv
        if isinstance(self.leveling, str):
            if self.leveling not in _lv.PRESETS:
                raise _fix(f"unknown leveling preset {self.leveling!r}.", "use one of " + ", ".join(sorted(_lv.PRESETS)) + ".")
            object.__setattr__(self, "leveling", _lv.LevelingSpec.make(self.leveling))
        elif isinstance(self.leveling, dict):
            object.__setattr__(self, "leveling", _lv.LevelingSpec.from_dict(self.leveling))
        if not isinstance(self.leveling, _lv.LevelingSpec):
            raise _fix(f"leveling must be a LevelingSpec, a preset name or a dict, got {type(self.leveling).__name__}.", "pass leveling=None or a spec.")


def _validate_engine_scenario_skull(self, damage, scenario) -> None:
    """Engine, level, role, scenario and skull of an Intent (``damage`` and ``scenario`` are the late-imported engine modules)."""
    if self.engine not in damage.ENGINES:
        raise _fix(f"unknown engine {self.engine!r}.", "use one of " + ", ".join(sorted(damage.ENGINES)) + ".")
    if self.level != 36:
        raise _fix(f"unsupported level {self.level} (only level 36 is supported in M4).", "pass level=36.")
    if self.role not in ROLES:
        raise _fix(f"unknown role {self.role!r}.", "use dps, tank or healer.")
    if self.scenario not in scenario.names():
        raise _fix(f"unknown scenario {self.scenario!r}.", "use one of " + ", ".join(scenario.names()) + ".")
    if not isinstance(self.skull, int) or isinstance(self.skull, bool) or not 0 <= self.skull <= 10:   # 0 = Elite without Reaper (questionnaire)
        raise _fix(f"skull must be an integer 0..10, got {self.skull!r}.", "pass skull=6 for Reaper 6.")


def _validate_alignment(self) -> None:
    if self.alignment is not None:
        from .. import legal
        if self.alignment not in legal.PLAYABLE_ALIGNMENTS:
            raise _fix(f"unknown alignment {self.alignment!r}.", "use one of " + ", ".join(legal.PLAYABLE_ALIGNMENTS) + " (no Evil alignment is playable).")


def _validate_numbers(self) -> None:
    """The numeric fields of an Intent: min_skull, n_proposals, weights, budget, boss_forts, workers."""
    if self.min_skull is not None and (isinstance(self.min_skull, bool) or not isinstance(self.min_skull, (int, float)) or not 0 <= self.min_skull <= 10):
        raise _fix(f"min_skull must be a number 0..10 or None, got {self.min_skull!r}.", "pass min_skull=3.0 for a floor of Reaper 3.")
    if not 3 <= self.n_proposals <= 5:
        raise _fix(f"n_proposals must be 3..5, got {self.n_proposals!r}.", "pass n_proposals=4.")
    if len(self.weights) != 3 or any((not isinstance(w, (int, float))) or w < 0 for w in self.weights):
        raise _fix(f"weights must be three non-negative numbers, got {self.weights!r}.", "pass weights=(1.0, 0.5, 0.25).")
    b = self.budget
    if not ((isinstance(b, str) and b in BUDGET_PROFILES) or (isinstance(b, int) and not isinstance(b, bool) and b > 0)):
        raise _fix(f"unknown budget {b!r}.", "use fast, standard, deep or a positive integer of evaluations.")
    if any(not isinstance(f, (int, float)) or f < 0 for f in self.boss_forts):
        raise _fix(f"boss_forts must be non-negative numbers, got {self.boss_forts!r}.", "pass boss_forts=(175.0,).")
    if self.workers is not None and (not isinstance(self.workers, int) or self.workers < 1):
        raise _fix(f"workers must be a positive integer or None, got {self.workers!r}.", "pass workers=None for the default.")


@dataclasses.dataclass(frozen=True)
class Intent:
    """What the user wants from a run (design 2.1). Frozen; ``key()`` identifies a run, ``eval_key()`` an evaluation."""
    engine: str
    role: str = "dps"                        # "dps" | "tank" | "healer": selects the objective order, never mixed
    scenario: str = "P_reaper"
    skull: int = 6
    level: int = 36
    races: tuple | None = None
    must_classes: tuple = ()
    ban_classes: tuple = ()
    alignment: str | None = None
    content: str = "vip"
    past_lives: str = "keep-seed"
    tomes: str = "endgame"
    point_buy: int = 36
    weights: tuple = (1.0, 0.5, 0.25)        # (w_dps, w_ehp, w_gear) of the scalar W [D]
    min_verdict: str = "viable"
    min_skull: float | None = None
    n_proposals: int = 4
    d_policy: str = "cap"
    boss_forts: tuple = (175.0,)
    allow_engines: tuple = ()
    gear_search: bool = True
    seeds: tuple = ()
    rng_seed: int = 1
    budget: str | int = "standard"
    workers: int | None = None
    packs: tuple = ()                        # paid content the account owns beyond its tier (review F7): adventure pack / expansion names,
                                             # paid universal trees, "Machrotechnic"; level D, see ``owned_packs``
    leveling: object = None                  # round 6 W-F: a ``leveling.LevelingSpec`` (report-only, trust rung T0) or None; omitted from to_dict when None
    final: bool = False                      # round 7 (design 3.5): also compute ``scoring.final_score`` at tier "full" (``res["final"]``, ``res["scalar_final"]``);
                                             # omitted from to_dict when False, so legacy keys are unchanged. The W scalar stays the search signal.
    reincarnated: bool = True                # app M4 lot B: False = a first life (28 points, no past lives, an iconic race starts in its iconic class);
                                             # omitted from to_dict when True, so legacy keys are unchanged. See ``legal.access_from_intent``.
    past_lives_spec: tuple = ()              # app M4 lot B: ((kind, name, count), ...) of the lives the player really has, kind in PAST_LIFE_KINDS,
                                             # count 1..3; required by ``past_lives="custom"`` and only then; omitted from to_dict when empty.

    def __post_init__(self):
        from .. import damage, scenario
        for name in ("races", "must_classes", "ban_classes", "weights", "boss_forts", "allow_engines", "seeds", "packs"):
            object.__setattr__(self, name, _tuple(getattr(self, name)))
        _coerce_leveling(self)
        object.__setattr__(self, "past_lives_spec", _lives_spec(self.past_lives_spec))
        _validate_names(self)
        _validate_engine_scenario_skull(self, damage, scenario)
        for field, allowed in (("content", CONTENTS), ("past_lives", PAST_LIVES), ("tomes", TOMES), ("d_policy", D_POLICIES),
                               ("min_verdict", tuple(VERDICT_RANK))):
            if getattr(self, field) not in allowed:
                raise _fix(f"unknown {field} {getattr(self, field)!r}.", f"use one of {', '.join(allowed)}.")
        _validate_life(self)
        _validate_alignment(self)
        _validate_numbers(self)

    def to_dict(self) -> dict:
        """JSON-safe dict of every field (tuples become lists)."""
        spec = self.leveling
        d = dataclasses.asdict(dataclasses.replace(self, leveling=None)) if spec is not None else dataclasses.asdict(self)
        d = {k: (list(v) if isinstance(v, tuple) else v) for k, v in d.items() if k not in ("leveling", "final", "reincarnated", "past_lives_spec")}
        if self.final:
            d["final"] = True
        if not self.reincarnated:
            d["reincarnated"] = False
        if self.past_lives_spec:
            d["past_lives_spec"] = [list(t) for t in self.past_lives_spec]
        if spec is not None:
            d["leveling"] = spec.to_dict()          # legacy intents (None) keep the exact legacy dict, so Intent.key() is unchanged (LQ-13)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Intent":
        """Inverse of ``to_dict``; unknown keys are ignored, lists become tuples."""
        names = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: (tuple(v) if isinstance(v, list) else v) for k, v in dict(d).items() if k in names})

    def key(self) -> str:
        """sha1 of the canonical json of ALL fields (identifies a run)."""
        return hashlib.sha1(json.dumps(self.to_dict(), sort_keys=True).encode()).hexdigest()

    def eval_key(self) -> str:
        """sha1 of the fields that change an evaluation (design 2.1)."""
        d = self.to_dict()
        keep = {k: d[k] for k in ("engine", "role", "scenario", "skull", "level", "d_policy", "boss_forts", "allow_engines")}
        if self.leveling is not None:
            keep["leveling"] = self.leveling.key()      # only when set: a legacy eval_key is unchanged
        if self.final:
            keep["final"] = True
        return hashlib.sha1(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16]


def _intent(x) -> Intent:
    return x if isinstance(x, Intent) else Intent.from_dict(x)




# --------------------------------------------------------------------------- content access (review F7)


FREE_PACK = "Free to Play"
#: Paid expansions: "Expansions must be purchased separately for all users, regardless of VIP status" (ddo.com/vip); the 11 of
#: src#maint-complements-acces-vip-f2p section 6.3, named as in Quests.xml <AdventurePack>. [D] 2026-10-23 (store status changes).
EXPANSION_PACKS = frozenset({"Menace of the Underdark", "Shadowfell Conspiracy", "Mists of Ravenloft", "Masterminds of Sharn",
                             "Fables of the Feywild", "Sinister Secret of Saltmarsh", "The Isle of Dread", "Vecna Unleashed",
                             "Magic of Myth Drannor", "Chill of Ravenloft", "Terror of Demogorgon"})
PACK_ALIASES = {"Isle of Dread": "The Isle of Dread"}      # the zone entry of Quests.xml spells the pack without "The"
#: Universal / paid destiny trees: tokens that unlock them. A tree is open when its own name is owned (VIP grant, DP purchase or
#: favor path, declared in ``Intent.packs``) or one of its packs is owned. acces-vip-f2p.md section 4 (VIP gives Harper Agent, and
#: Horizon Walker according to the Compendium only [NON VERIFIE]; the other four are favor or DP purchases, not VIP perks). [D] 2026-10-23.
TREE_UNLOCK_PACKS = {"Harper Agent": (), "Horizon Walker": ("Sinister Secret of Saltmarsh",), "Falconry": (),
                     "Inquisitive": ("Masterminds of Sharn",), "Vistani Knife Fighter": ("Mists of Ravenloft",),
                     "Feydark Illusionist": ("Fables of the Feywild",), "Machrotechnic": ("Vecna Unleashed",)}
VIP_TREES = ("Harper Agent", "Horizon Walker")
#: The Alter Dark Gift (Shrine to the Mists) needs the Offering to the Dark Powers, a reward of the Chill of Ravenloft saga
#: (src#maint-complements-dark-gifts rule 5: paid extension, not before about level 8). [D] 2026-10-23.
ALTER_GIFT_PACK = "Chill of Ravenloft"
ALTER_GIFT_SLOTS = ("Alter Dark Gift", "Dark Gift Upgrade")
DARK_GIFTS = ("Echoing Soul", "Form of Pain", "Living Shadow", "Mist Walker", "Minion of the Eldritch", "Touch of Death", "Webtouched Wretch")


@functools.lru_cache(maxsize=1)
def _quest_table() -> tuple:
    """(regex over quest and pack names, {token: frozenset(packs)}) from Quests.xml (E: quest -> <AdventurePack>) or ``(None, {})``."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.parse(QUESTS_XML).getroot()
    except (OSError, ET.ParseError):
        return None, {}
    tok: dict = {}
    for q in root.findall("Quest"):
        raw = (q.findtext("AdventurePack") or "").strip()
        pack = PACK_ALIASES.get(raw, raw)
        if not pack:
            continue
        for name in ((q.findtext("Name") or "").strip(), (q.findtext("EpicName") or "").strip(), pack):
            if len(name) >= 4:
                tok.setdefault(name, set()).add(pack)
                if name.startswith("The "):
                    tok.setdefault(name[4:], set()).add(pack)            # drop locations often omit the article
    names = sorted(tok, key=lambda n: -len(n))
    rx = re.compile(r"(?<![\w'])(" + "|".join(re.escape(n) for n in names) + r")(?![\w])") if names else None
    return rx, {k: frozenset(v) for k, v in tok.items()}


def known_packs(data=None) -> set:
    """Names accepted in ``Intent.packs``: every adventure pack of Quests.xml, the universal trees and Machrotechnic."""
    out = {FREE_PACK}
    for tok_packs in _quest_table()[1].values():
        out |= set(tok_packs)
    out |= set(TREE_UNLOCK_PACKS)
    return out


_ITEM_PACKS: dict = {}


def item_packs(item_name: str, data=None) -> frozenset:
    """Adventure packs that drop the item (empty = unknown or not a quest source).

    ``itemsources.source_of`` (WP13: the curated join of ``drop_location`` with Quests.xml, article-less pack names, ingredient text filtered) decides
    for every item it knows; an item it does not know (a test stand-in, an item added after the table was built) falls back to
    :func:`item_packs_text`."""
    hit = _ITEM_PACKS.get(item_name)
    if hit is not None:
        return hit
    from .. import itemsources
    rec = itemsources.source_of(item_name)
    if rec.get("source") != "unknown":
        out = frozenset(rec.get("packs") or ())
        _ITEM_PACKS[item_name] = out
        return out
    return item_packs_text(item_name, data)


_ITEM_PACKS_TEXT: dict = {}


def item_packs_text(item_name: str, data=None) -> frozenset:
    """The pre-round-7 reading of an item's packs: every quest or pack name found in its ``drop_location`` text (Quests.xml, word-boundary match)
    contributes its pack, the packs of all the drop sources are united (level D: the text is free form; about 57% of the 8887 items map to a pack,
    the rest come from events, crafting, shops or text with no quest name). It over-matches ingredient text ("Turn in ... obtained in ...") and
    lacks the article-less pack names, which is why :func:`item_packs` prefers ``itemsources``; kept as the fallback and as the "before" of
    ``itemsources.coverage``."""
    hit = _ITEM_PACKS_TEXT.get(item_name)
    if hit is not None:
        return hit
    if data is None:
        from .. import cache
        data = cache.load()
    loc = ((getattr(data, "items", {}) or {}).get(item_name) or {}).get("drop_location") or ""
    rx, tok = _quest_table()
    packs: set = set()
    if rx is not None and loc:
        for m in rx.finditer(loc):
            packs |= tok[m.group(1)]
    out = frozenset(packs)
    _ITEM_PACKS_TEXT[item_name] = out
    return out


_OWNED_PACKS: dict = {}     # [D] memo of owned_packs by (content, extra packs): pure function of the quest table, round 3 2026-11-07


def owned_packs(intent) -> frozenset | None:
    """What the account owns, as a set of tokens (pack names, paid tree names); ``None`` = everything (premium tier).

    f2p owns the Free to Play pack; vip owns every non-expansion pack of Quests.xml plus the trees VIP gives (``VIP_TREES``);
    ``intent.packs`` adds what the account bought. Level D (acces-vip-f2p.md, 2026-10-23)."""
    get = (lambda n, d=None: intent.get(n, d)) if isinstance(intent, dict) else (lambda n, d=None: getattr(intent, n, d))
    content = get("content", "vip") or "vip"
    extra = frozenset(get("packs", ()) or ())
    if content == "premium":
        return None
    got = _OWNED_PACKS.get((content, extra))
    if got is None:                                   # memo: the set is built from the whole quest table (about 1 ms) and the catalog asks for it per item
        packs = {FREE_PACK}
        if content == "vip":
            for tok_packs in _quest_table()[1].values():
                packs |= {x for x in tok_packs if x not in EXPANSION_PACKS}
            packs |= set(VIP_TREES)
        got = _OWNED_PACKS[(content, extra)] = frozenset(packs) | extra
    return got


def tree_unlocked(tree: str, owned) -> bool:
    """True when a universal / paid destiny tree is open for an ``owned_packs`` set (trees outside ``TREE_UNLOCK_PACKS`` are open)."""
    if owned is None or tree not in TREE_UNLOCK_PACKS:
        return True
    return tree in owned or any(p in owned for p in TREE_UNLOCK_PACKS[tree])


def item_accessible(item_name: str, owned, data=None) -> bool:
    """True when the item has no known pack or one of its packs is owned (``owned=None``: everything)."""
    if owned is None:
        return True
    packs = item_packs(item_name, data)             # itemsources.accessible has the same rule (False only when every pack alternative is unowned)
    return not packs or bool(packs & owned)


def is_alter_gift_feat(f: dict) -> bool:
    """True for a feat entry in the Alter Dark Gift / Dark Gift Upgrade slots (or the trailing-space spelling of a gift)."""
    name = str(f.get("name") or "")
    return f.get("slot") in ALTER_GIFT_SLOTS or (name.endswith(" ") and name.strip() in DARK_GIFTS)


def alter_gift_feats(build) -> list:
    """Names of the feats a build holds in the Alter Dark Gift / Dark Gift Upgrade slots (or their trailing-space spelling)."""
    return [str(f.get("name") or "") for f in build.feats or [] if is_alter_gift_feat(f)]


def content_use(build, sc, data) -> dict:
    """Paid content a build leans on, independent of any intent: ``{"items": {item: [packs]}, "trees": [..], "alter_gift": [..]}``.

    ``items``: worn items with a known pack; ``trees``: universal / paid destiny trees with AP in them; ``alter_gift``: the
    Shrine Dark Gift feats. ``_violations`` compares it with the Intent's ``owned_packs`` (review F7)."""
    items: dict = {}
    gr, data = _gear_with_embedded(build, sc, data)
    if gr is not None:
        for _slot, rec in gr.slots.items():
            ps = item_packs(rec["item"], data)
            if ps:
                items[rec["item"]] = sorted(ps)
    trees = sorted({e.get("tree") for g in (build.enhancements or [], build.destinies or []) for e in g
                    if e.get("tree") in TREE_UNLOCK_PACKS and (e.get("ranks") or e.get("ap"))})
    return {"items": items, "trees": trees, "alter_gift": alter_gift_feats(build)}


def content_missing(use: dict, owned) -> dict:
    """The part of a :func:`content_use` an ``owned_packs`` set does not cover: ``{"items": {item: [packs]}, "trees": [..], "alter_gift": [..]}``."""
    if owned is None or not use:
        return {"items": {}, "trees": [], "alter_gift": []}
    return {"items": {i: ps for i, ps in (use.get("items") or {}).items() if not set(ps) & owned},
            "trees": [t for t in use.get("trees") or [] if not tree_unlocked(t, owned)],
            "alter_gift": list(use.get("alter_gift") or []) if (use.get("alter_gift") and ALTER_GIFT_PACK not in owned) else []}
