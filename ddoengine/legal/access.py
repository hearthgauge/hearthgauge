"""``Access`` (what the player owns: mode, content tier, past lives, tomes, point buy) and the helpers that derive one from a build or an
Intent (``access_from_intent``, ``max_past_lives``, destiny-point bonuses of epic past lives). Depends on ``rules`` and ``legal_index``."""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
from dataclasses import dataclass
from dataclasses import field

from .. import buildmodel as bm
from .. import cache
from .rules import ABILITIES, CONTENTS, DESTINY_DP_BONUS_MAX, MAX_RACIAL_TOME_AP, MAX_UNIVERSAL_AP, MODES
from .legal_index import index


# item.choice_link (round 3, 2026-11-07): the KB build 81a202c3 ("Pale Trapper", ddobuildhub) holds Human Adaptability and Greater Adaptability on
# +1 Intelligence, against the element text. The KB is not a legality oracle (decision D8): the rule is an error in strict mode (the generator,
# the exporter, the delivered builds) and a warning in lenient / audit mode, as skill.grid. Without this the KB audit would fall from 102 to 101.


# --------------------------------------------------------------------------- Access

@dataclass(frozen=True, eq=False)
class Access:
    """What the player has: mode, content, tomes, past lives. Frozen; identity by :meth:`key`, not by hash."""

    mode: str = "lenient"                      # strict | lenient | audit (decision D7)
    level_cap: int = 36
    races: frozenset | None = None             # None = every cache race
    allow_iconic: bool = True
    classes: frozenset | None = None           # None = every heroic class
    unlocked_trees: frozenset | None = None    # universal / destiny trees unlocked; None = all
    content: str = "vip"                       # f2p | vip | premium (tables in this module, enforced in strict only)
    point_buy: int = 36
    tomes: dict = field(default_factory=lambda: {a: 8 for a in ABILITIES})     # [D] endgame: +8 inherent on every ability
    racial_ap_tomes: int = 3
    universal_ap_tomes: int = 4
    destiny_bonus: int = 15
    past_lives: dict | None = None             # {"class","race","epic","iconic"} counts; None = use build.past_lives
    reaper_points: int = 0                     # [D] Reaper is not searched (decision D13)
    reincarnated: bool = True                  # [D] False = a first life: an iconic race must start in its iconic class (error in strict), 2026-11-06
    declared: frozenset = frozenset()          # extra: what the originating build declared (``from_build``)
    dp_rule: str = "model"                     # "model" = 76 + bonus (generator, rankings, leveling); "builder" = DDO Builder's own formula (``check_declared``)

    def __post_init__(self):
        if self.mode not in MODES:
            raise ValueError(f"unknown access mode {self.mode!r}. Fix: use one of {MODES}.")
        if self.level_cap != 36:
            raise ValueError(f"unsupported level {self.level_cap}. Fix: only level 36 is supported (decision D11).")
        if self.dp_rule not in ("model", "builder"):
            raise ValueError(f"unknown dp_rule {self.dp_rule!r}. Fix: use 'model' or 'builder'.")
        if self.content not in CONTENTS:
            raise ValueError(f"unknown content {self.content!r}. Fix: use one of {CONTENTS}.")
        for name in ("races", "classes", "unlocked_trees", "declared"):
            v = getattr(self, name)
            if v is not None and not isinstance(v, frozenset):
                object.__setattr__(self, name, frozenset(v))

    def to_dict(self) -> dict:
        """JSON-safe dict (sets sorted)."""
        out = {}
        for f in dataclasses.fields(self):
            v = getattr(self, f.name)
            if f.name == "dp_rule" and v == "model":
                continue                    # the default stays out, so the keys of every older access are unchanged
            if isinstance(v, frozenset):
                v = sorted(v)
            elif isinstance(v, dict):
                v = json.loads(json.dumps(v, sort_keys=True))
            out[f.name] = v
        return out

    def key(self) -> str:
        """sha1 of the canonical JSON of every field."""
        return hashlib.sha1(json.dumps(self.to_dict(), sort_keys=True).encode()).hexdigest()[:16]

    def replace(self, **kw) -> "Access":
        """Copy with some fields changed."""
        return dataclasses.replace(self, **kw)

    @classmethod
    def endgame(cls, **kw) -> "Access":
        """Strict access with the decision-D10 endgame numbers (+8 tomes, 3 racial / 4 universal AP tomes, +15 DP)."""
        base = dict(mode="strict")
        base.update(kw)
        return cls(**base)

    @classmethod
    def first_life(cls, **kw) -> "Access":
        """Strict access with no tomes, no past lives and no destiny bonus."""
        base = dict(mode="strict", tomes={a: 0 for a in ABILITIES}, racial_ap_tomes=0, universal_ap_tomes=0,
                    destiny_bonus=0, point_buy=28, past_lives={"class": {}, "race": {}, "epic": {}, "iconic": {}}, reincarnated=False)
        base.update(kw)
        return cls(**base)

    @classmethod
    def from_build(cls, build) -> "Access":
        """Lenient access built from what the build declares (undeclared = empty); ``declared`` lists what it declared."""
        return cls(mode="lenient", content="premium", **_from_build_fields(build))

    @classmethod
    def audit(cls, **kw) -> "Access":
        """Permissive endgame envelope used by the KB audit: undeclared inputs assume this envelope."""
        base = dict(mode="audit", content="premium")
        base.update(kw)
        return cls(**base)


def declared_inputs(build) -> frozenset:
    """Names of the inputs a build declares: ``tomes`` (ability tomes), ``racial_ap``, ``universal_ap``, ``destiny_points``,
    ``past_lives``, ``point_buy``, ``alignment``."""
    t = build.tomes or {}
    out = set()
    if any(a in t for a in ABILITIES):
        out.add("tomes")
    for k in ("racial_ap", "universal_ap", "destiny_points"):
        if k in t:
            out.add(k)
    lives = build.past_lives or {}
    undeclared_note = any(str(w).startswith("[past_lives]") for w in (build.warnings or ()))
    if any(lives.get(k) for k in lives) or not undeclared_note:
        out.add("past_lives")
    if build.point_buy:
        out.add("point_buy")
    if build.alignment:
        out.add("alignment")
    return frozenset(out)


def _from_build_fields(build) -> dict:
    t = build.tomes or {}
    return dict(
        point_buy=int(build.point_buy or 36),
        tomes={a: int(t.get(a, 0) or 0) for a in ABILITIES},
        racial_ap_tomes=min(int(t.get("racial_ap", 0) or 0), MAX_RACIAL_TOME_AP),
        universal_ap_tomes=min(int(t.get("universal_ap", 0) or 0), MAX_UNIVERSAL_AP),
        destiny_bonus=min(int(t.get("destiny_points", 0) or 0), DESTINY_DP_BONUS_MAX),
        past_lives=copy.deepcopy(build.past_lives) if build.past_lives is not None else None,
        declared=declared_inputs(build))


# [D] acces-vip-f2p.md section 4 and objectives.VIP_TREES, 2026-11-07: the universal trees a VIP account opens without a purchase (Harper Agent
# for certain, Horizon Walker according to the Compendium only). Fallback of :func:`accessible_universal_trees` when objectives cannot be imported.
VIP_UNIVERSAL_TREES = ("Harper Agent", "Horizon Walker")


def accessible_universal_trees(intent, data=None) -> list[str]:
    """Universal trees (kind ``universal`` of the cache, never a legacy one) the Intent's account can open, sorted.

    ``premium`` owns all of them. ``f2p`` owns none (the six are Store purchases at 495 DP or favor rewards, and the free quests give
    no favor patron: acces-vip-f2p.md section 4) and ``vip`` owns the trees VIP gives. ``Intent.packs`` adds what the account bought
    (``objectives.owned_packs`` / ``objectives.tree_unlocked``, imported on call: objectives imports legal lazily, never at load)."""
    D = data if data is not None else cache.load()
    idx = index(D)
    names = sorted(n for n, t in D.trees.items() if t.get("kind") == "universal" and not idx.tree_access_flags.get(n, {}).get("legacy"))
    content = getattr(intent, "content", "vip")
    if content == "premium":
        return names
    try:
        from .. import objectives
        owned = objectives.owned_packs(intent)
        return [n for n in names if objectives.tree_unlocked(n, owned)]
    except Exception:                              # noqa: BLE001 - objectives unavailable: the hand-coded table
        return [n for n in names if content == "vip" and n in VIP_UNIVERSAL_TREES]


def access_from_intent(intent, seed=None) -> Access:
    """Strict :class:`Access` from an Intent (duck-typed on ``content``, ``past_lives``, ``tomes``, ``point_buy``, ``races``,
    ``ban_classes``, ``packs``). ``seed`` (a Build) supplies the past lives / tomes for ``keep-seed`` / ``seed``.

    Universal AP tomes are declared only when the account can open a universal tree (:func:`accessible_universal_trees`): the
    tomes' points go to universal trees only (ddowiki Item:Tome of Universal Enhancement), so with no such tree they would stay
    unspent (round 3 finding N6: 4 AP idle in every f2p build). ``tomes="none"`` and ``"seed"`` follow the same rule."""
    get = lambda n, d=None: getattr(intent, n, d)
    content = get("content", "vip")
    pl_policy, tomes_policy = get("past_lives", "keep-seed"), get("tomes", "endgame")
    seed_t = (seed.tomes if seed is not None else {}) or {}
    if tomes_policy == "none":
        tomes = {a: 0 for a in ABILITIES}
        rat, uat, dp = 0, 0, 0
    elif tomes_policy == "seed" and seed is not None:
        tomes = {a: int(seed_t.get(a, 0) or 0) for a in ABILITIES}
        rat = min(int(seed_t.get("racial_ap", 0) or 0), MAX_RACIAL_TOME_AP)
        uat = min(int(seed_t.get("universal_ap", 0) or 0), MAX_UNIVERSAL_AP)
        dp = min(int(seed_t.get("destiny_points", 0) or 0), DESTINY_DP_BONUS_MAX)
    else:
        tomes = {a: 8 for a in ABILITIES}
        rat, uat, dp = MAX_RACIAL_TOME_AP, MAX_UNIVERSAL_AP, DESTINY_DP_BONUS_MAX
    reincarnated = bool(get("reincarnated", True))
    if not reincarnated or pl_policy == "none":                    # a first life has no past lives whatever the policy says
        lives = {"class": {}, "race": {}, "epic": {}, "iconic": {}}
    elif pl_policy == "custom":                                    # app M4 lot B: the lives the player really has
        lives = {"class": {}, "race": {}, "epic": {}, "iconic": {}}
        for kind, name, count in get("past_lives_spec", ()) or ():
            lives[kind][name] = int(count)
    elif pl_policy == "max":
        lives = max_past_lives()
    else:
        lives = copy.deepcopy(seed.past_lives) if seed is not None and seed.past_lives is not None else None
    if uat and not accessible_universal_trees(intent):
        uat = 0                                    # [M] universal AP tomes feed universal trees only; none is open, 2026-11-07
    races = get("races")
    banned = frozenset(get("ban_classes", ()) or ())
    classes = None
    if banned:
        classes = frozenset(c for c in heroic_classes() if c not in banned)
    point_buy = int(get("point_buy", 36) or 36) if reincarnated else 28     # Access.first_life: 28 points, never the Intent's default 36
    return Access(mode="strict", content=content, point_buy=point_buy, tomes=tomes,
                  racial_ap_tomes=rat, universal_ap_tomes=uat, destiny_bonus=dp, past_lives=lives,
                  races=frozenset(races) if races else None, classes=classes,
                  allow_iconic=True, reincarnated=reincarnated)


def heroic_classes(data=None) -> list[str]:
    """The heroic classes of the cache (no Epic / Legendary / Unknown), sorted."""
    data = data or cache.load()
    return sorted(n for n, c in data.classes.items() if not c.get("not_heroic") and n != "Unknown")


_MAXLIVES: dict = {}


def max_past_lives(data=None) -> dict:
    """Past lives at the maximum (3) for every heroic class, non-iconic race, epic sphere and iconic race [D] decision D10."""
    data = data or cache.load()
    hit = _MAXLIVES.get(id(data))
    if hit is not None and hit[0] is data:
        return copy.deepcopy(hit[1])
    lives = {"class": {}, "race": {}, "epic": {}, "iconic": {}}
    for name, f in data.feats.items():
        a = f.get("acquire")
        if not name.startswith("Past Life: "):
            continue
        short = name[len("Past Life: "):]
        cat = {"HeroicPastLife": "class", "RacialPastLife": "race", "EpicPastLife": "epic", "IconicPastLife": "iconic"}.get(a)
        if cat:
            # the canonical short name builds keep (buildmodel._classify_past_life), not the feat tail: 'Arcane Trickster', 'Doublestrike'
            if cat == "class":
                short = short.rsplit(" - ", 1)[-1]
            elif cat == "epic":
                short = short.rsplit(": ", 1)[-1]
            elif cat == "iconic":
                # the race key is the full cache name ('Dhampir Dark Bargainer'), as buildmodel._classify_past_life and the import keep it
                ends = [r for r in data.races if r.endswith(" " + short)]
                if short not in data.races and len(ends) == 1:
                    short = ends[0]
            lives[cat][short] = bm.PAST_LIFE_MAX
    _MAXLIVES[id(data)] = (data, lives)
    return copy.deepcopy(lives)


# [M] ddowiki Epic Destinies via validite.md B5: Epic past lives -> bonus destiny points (lives, bonus), 2026-10-23
EPIC_LIFE_DP = ((54, 10), (48, 9), (45, 8), (36, 7), (27, 5), (24, 4), (18, 3), (12, 2), (9, 1))


def epic_past_life_dp(epic_lives: dict) -> int:
    """Bonus destiny points from the total number of Epic past lives [M]."""
    n = sum(int(v or 0) for v in (epic_lives or {}).values())
    for need, dp in EPIC_LIFE_DP:
        if n >= need:
            return dp
    return 0


def fate_point_dp(build, epic_lives: dict | None = None) -> int:
    """Bonus destiny points from declared Fate Points: 3 FP = 1 DP [M] ddowiki Epic Destinies (validite.md B5). Fate Points are
    read from the declared 'Inherent Fate Point' feats (1 each) and the Machrotechnic unlock (3 at claim, acces-vip-f2p.md 4).
    With ``epic_lives`` the Fate Points the Epic past lives already give (1 per 3 lives, floored inside ``epic_past_life_dp``) are
    one pool with the declared ones: the result is the extra points the pooled floor adds (engine loop 97)."""
    fp = 0
    for f in build.feats or []:
        if f.get("name") == "Inherent Fate Point":
            fp += 1
        elif f.get("name") == "Machrotechnic" and not f.get("level"):
            fp += 3
    fp += int((build.tomes or {}).get("fate", 0) or 0)
    if epic_lives is None:
        return fp // 3
    epic_fp = sum(int(v or 0) for v in epic_lives.values()) // 3
    return (epic_fp + fp) // 3 - epic_fp // 3


# --------------------------------------------------------------------------- the DDO Builder's destiny point budget

# [E] DDO Builder V2 at commit 27b87a15 (DDOBuilder/stdafx.h, BreakdownItemDestinyAps.cpp, Life.cpp, Effect.cpp, BreakdownItem.cpp):
MAX_CLASS_LEVEL = 20        # stdafx.h MAX_CLASS_LEVEL: the heroic levels; epic levels start above it
MAX_EPIC_LEVEL = 10         # stdafx.h MAX_EPIC_LEVEL: ten epic levels, then the Legendary levels (see :func:`level_dp`)
BUILD_START_LEVEL = 36      # stdafx.h BUILD_START_LEVEL: at this level the Legendary levels count 6, not 7


def level_dp(level: int) -> dict:
    """Destiny points a Builder build gets from its levels, ``{"epic": n, "legendary": n}`` (BreakdownItemDestinyAps.cpp
    ``CreateOtherEffects``). With ``e = level - 20`` (from level 20): Epic Levels give ``4 * min(e + 1, 10)``; from ``e >= 10`` Legendary
    Levels give ``4 * min(e - 10 + 1, 10)``, but exactly 6 levels (24 points) at level 36 (``BUILD_START_LEVEL``). So 4 per level from 20 to 29,
    epic part 40 from level 29, legendary part 4 at 30, 20 at 34, 24 at 35 and 36: 60 at level 34, 64 at 36. [E] source above."""
    e = int(level) - MAX_CLASS_LEVEL
    if e < 0:
        return {"epic": 0, "legendary": 0}
    out = {"epic": 4 * min(e + 1, MAX_EPIC_LEVEL), "legendary": 0}
    if e >= MAX_EPIC_LEVEL:
        n = min(e - MAX_EPIC_LEVEL + 1, 10)
        if int(level) == BUILD_START_LEVEL:
            n = BUILD_START_LEVEL - MAX_CLASS_LEVEL - MAX_EPIC_LEVEL
        out["legendary"] = 4 * n
    return out


def _effect_amounts(data, feat_name: str, effect_type: str) -> list:
    """The ``amount`` vector of the first ``effect_type`` effect of a cache feat (``[]`` when the feat or the effect is missing)."""
    ft = data.feats.get(feat_name) or {}
    for e in ft.get("effects") or ():
        if effect_type in (e.get("types") or ()):
            return [float(x) for x in (e.get("amount") or ())]
    return []


def builder_dp_budget(build, level: int, data=None) -> dict:
    """The destiny point budget DDO Builder computes for ``build`` at ``level`` from what the file declares, evidence E (source above).

    ``total = level points + DestinyAPBonus effects of special feats + floor(Fate Points / 3)``:

    * level points: :func:`level_dp`;
    * ``Tome of Destiny`` (``Effect.cpp`` ``Amount_Stacks``: ``Amount[count - 1]``, 1, 2, 3 points) from ``build.tomes["destiny_points"]``;
    * Epic past lives: every Epic past life feat carries the same two effects (``Epic Completionist`` DestinyAPBonus and ``Epic Past Life``
      FatePoint, both ``Stacks``), and ``BreakdownItem`` merges identical effects into one with one stack per feat taken, so the amount is
      ``Amount[N - 1]`` with N the total of Epic past lives (clamped to the vector): the cache vectors give ``N // 12`` points and ``N // 3`` Fate Points;
    * other Fate Points: ``Simple`` ``FatePoint`` effects of the special feats taken (``Inherent Fate Point`` 1, each destiny unlock feat such as
      ``Machrotechnic`` 3), times their count, plus ``build.tomes["fate"]`` when declared;
    * Fate Points are summed first and divided by 3 once (``int(fatePoints / 3.0)``).

    Returns ``{"total", "level", "tome", "epic_lives", "epic_dp", "fate_points", "fate_dp", "unknown"}``. ``unknown`` lists what a build that is
    not an imported ``.DDOBuild`` does not declare (past lives, Tome of Destiny): the figure is then the known part, a lower bound."""
    D = data if data is not None else cache.load()
    lvl = level_dp(level)
    dec = declared_inputs(build)
    t = build.tomes or {}
    from_file = getattr(build, "source", None) == "ddobuild"       # a .DDOBuild lists every special feat it holds: absent means none
    unknown = []
    if "past_lives" not in dec and not from_file:
        unknown.append("Epic past lives")
    if "destiny_points" not in dec and not from_file:
        unknown.append("Tome of Destiny")
    if not from_file and not any((f.get("name") or "") in D.feats and (D.feats[f["name"]].get("acquire") == "EpicDestinyTree") for f in build.feats or ()):
        unknown.append("Fate Points of the destiny unlock feats")      # 3 each, up to 13 points; a build.txt does not list them
    n_epic = sum(int(v or 0) for v in ((build.past_lives or {}).get("epic") or {}).values())
    epic_name = next((k for k, f in D.feats.items() if f.get("acquire") == "EpicPastLife"), None)
    epic_dp = epic_fp = 0
    if n_epic and epic_name:
        for typ, which in (("DestinyAPBonus", "dp"), ("FatePoint", "fp")):
            amt = _effect_amounts(D, epic_name, typ)
            val = int(amt[min(n_epic, len(amt)) - 1]) if amt else 0
            if which == "dp":
                epic_dp = val
            else:
                epic_fp = val
    tome_amt = _effect_amounts(D, "Tome of Destiny", "DestinyAPBonus")
    n_tome = int(t.get("destiny_points", 0) or 0)
    tome = int(tome_amt[min(n_tome, len(tome_amt)) - 1]) if n_tome and tome_amt else 0
    fp = epic_fp + int(t.get("fate", 0) or 0)
    for f in build.feats or ():
        if f.get("level"):
            continue                                                  # a chosen feat, not a special one
        ft = D.feats.get(f.get("name")) or {}
        if ft.get("acquire") not in ("Special", "EpicDestinyTree"):
            continue
        for e in ft.get("effects") or ():
            if "FatePoint" in (e.get("types") or ()) and e.get("atype") == "Simple" and e.get("amount"):
                fp += int(e["amount"][0])
    fate_dp = fp // 3
    return {"total": lvl["epic"] + lvl["legendary"] + tome + epic_dp + fate_dp, "level": lvl, "tome": tome, "epic_lives": n_epic,
            "epic_dp": epic_dp, "fate_points": fp, "fate_dp": fate_dp, "unknown": unknown}
