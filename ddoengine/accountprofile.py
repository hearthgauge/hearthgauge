"""Account profile: what one account may use as gear, and the filter that applies it (opt-in, default off).

The engine's own access check (``itemsources.accessible``, ``objectives.owned_packs``) is lenient: it refuses an item only when every
alternative that names a pack needs an unowned pack, and it says nothing about augments or filigrees. A player who owns most packs but
not all, who does not raid, who farms no rare chests or who plays a low-cost character needs a stricter, per-alternative reading of the
same data. This module holds that reading:

    load(path | dict | None) -> Profile | None     parse and validate (``ProfileError`` with ``Fix:`` lines); None -> None
    validate(dict) -> [error]                      every problem of a profile dict, each ending in a ``Fix:`` line
    Profile                                        frozen settings; ``owned()``, ``access()``, ``summary()``, ``bind(data)``
    ProfileFilter                                  ``item_verdict`` / ``augment_verdict`` / ``filigree_verdict`` -> ``(ok, label, level)``
                                                   and the booleans ``item_ok`` / ``augment_ok`` / ``filigree_ok``
    from_options(base, **opts) -> Profile          command-line shortcuts layered on a profile (``tools/gear_audit.py``, ``gearopt``)

Profile keys (all optional, see ``docs/account-profile.example.json``):

    name, content (f2p | vip | premium; default vip)
    owned_packs   [pack, ...] added to the content's packs, or {"all_except": [pack, ...], "plus": [token, ...]} = every pack of
                  Quests.xml except the listed ones (plus extra tokens such as a paid destiny tree)
    sources       allowed source kinds of an item, from quest raid craft event store exchange (default: all, but ["quest", "raid"] when
                  ``strict_items`` is true or ``filigrees`` is ``by_menu`` and the profile gives no ``sources``: craft / event / store /
                  exchange are then refused, Festival filigrees included; list ``sources`` explicitly to keep them). A level-up reward
                  is always allowed. ``allow_raid: false`` removes raid.
    strict_items  false (default): the lenient rule of the engine, only the ``sources`` exclusions apply. true: an item needs one
                  alternative of an allowed kind that names an owned pack (quest, raid) or, for craft/event/store/exchange, no
                  unowned pack
    no_rare_chest refuse an item whose every usable alternative is a ``(Rare)`` chest, and the augment drops that are
    only_quests / only_packs / extra_quests   low-cost lists: items only from these quests / packs (or level-up rewards);
                  extra_quests are allowed on top of only_packs
    augments      lenient | strict | generic | packs   (see ``ProfileFilter.augment_verdict``)
    filigrees     lenient | by_menu
    dinosaur_bone allow Dinosaur Bone blanks (they also pass the only_* lists) and their augments (strict augments)
    ban_augments / ban_filigrees   case-insensitive regexes on the names to refuse

Evidence levels of a verdict: E the text names a quest or pack of Quests.xml (exact name join), M free-text parse or keyword
class, D inferred (random-loot gems, the filigree menu -> pack mapping, "no (Rare) text means not rare"). Craft, exchange and
store availability depends on levels and ingredients the data does not model; strict mode only checks the pack they name.

Public data only: the owner's real profile is a private file. Python 3.12, stdlib only. Nothing imports this module at load time
(``gearopt.profile_filter`` and the tools do), so the default import graph of the engine does not change.
"""
from __future__ import annotations

import dataclasses
import functools
import json
import re
from pathlib import Path

from . import cache, itemsources, objectives

ALL_KINDS = ("quest", "raid", "craft", "event", "store", "exchange")
AUGMENT_MODES = ("lenient", "strict", "generic", "packs")
FILIGREE_MODES = ("lenient", "by_menu")
IMPLIED_STRICT_SOURCES = ("quest", "raid")                      # ``sources`` when a strict mode is on and the profile does not give any
PACK_ALIASES = {"Isle of Dread": "The Isle of Dread"}          # the zone entry of Quests.xml spells the pack without "The"
KEYS = ("name", "content", "owned_packs", "sources", "allow_raid", "strict_items", "no_rare_chest", "only_quests", "only_packs",
        "extra_quests", "augments", "filigrees", "dinosaur_bone", "ban_augments", "ban_filigrees")


class ProfileError(ValueError):
    """A profile that does not parse or validate; the message ends with a ``Fix:`` line."""


def canon_pack(name: str) -> str:
    """Pack name as the engine spells it (``Isle of Dread`` -> ``The Isle of Dread``)."""
    n = str(name).strip()
    return PACK_ALIASES.get(n, n)


@functools.lru_cache(maxsize=1)
def all_packs() -> frozenset:
    """Every ``AdventurePack`` of Quests.xml, alias applied (empty when the data is absent)."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.parse(itemsources.QUESTS_XML).getroot()
    except (OSError, ET.ParseError):
        return frozenset()
    return frozenset(canon_pack(q.findtext("AdventurePack") or "") for q in root.findall("Quest")) - {""}


@functools.lru_cache(maxsize=1)
def quest_names() -> frozenset:
    """Quest names the source parser can return (``itemsources.quest_table`` tokens)."""
    return frozenset(t["quest"] for t in itemsources.quest_table()[1].values() if t["quest"])


@dataclasses.dataclass(frozen=True)
class Profile:
    """Immutable account profile; see the module docstring for the meaning of each field."""
    name: str = "default"
    content: str = "vip"
    owned_packs: tuple = ()                 # explicit additions (a list form) or the extra tokens (the all_except form)
    all_except: tuple | None = None         # None: not the all_except form
    sources: tuple = ALL_KINDS
    allow_raid: bool = True
    strict_items: bool = False
    no_rare_chest: bool = False
    only_quests: tuple = ()
    only_packs: tuple = ()
    extra_quests: tuple = ()
    augments: str = "lenient"
    filigrees: str = "lenient"
    dinosaur_bone: bool = False
    ban_augments: str | None = None
    ban_filigrees: str | None = None

    def kinds(self) -> frozenset:
        """Allowed item source kinds (``sources`` minus raid when ``allow_raid`` is false)."""
        return frozenset(k for k in self.sources if k != "raid" or self.allow_raid)

    def owned(self) -> frozenset:
        """Owned pack tokens: the all_except form is every Quests.xml pack minus the exclusions, else ``objectives.owned_packs``."""
        if self.all_except is not None:
            return (all_packs() - {canon_pack(p) for p in self.all_except}) | frozenset(self.owned_packs)
        got = objectives.owned_packs({"content": self.content, "packs": tuple(canon_pack(p) for p in self.owned_packs)})
        return all_packs() | frozenset(self.owned_packs) if got is None else got

    def access(self) -> dict:
        """``access`` dict for ``gearsets.make_ctx`` / ``gearopt.optimise`` carrying the owned packs."""
        if self.all_except is not None and self.content in ("premium", "vip"):
            # objectives.owned_packs reads "premium" as "owns everything" and adds every non-expansion pack for "vip", both before the pack list,
            # which would drop (premium) or undo (vip) the exclusions: spell the owned set out in full on the lowest tier instead (f2p owns only the
            # free pack besides the listed ones). The VIP-only trees are not packs of Quests.xml, so a vip profile lists them too [E, 2026-12-16]
            packs = set(self.owned())
            if self.content == "vip":
                packs |= set(objectives.VIP_TREES)
            return {"content": "f2p", "packs": sorted(packs)}
        return {"content": self.content, "packs": sorted(self.owned())}

    def is_default(self) -> bool:
        """True when the profile filters nothing (every field at its default except the name)."""
        return dataclasses.replace(self, name="default") == Profile()

    def summary(self) -> list:
        """Human-readable lines of what this profile filters (notes of a gearopt result, audit header)."""
        out = [f"profile {self.name!r}: content {self.content}"]
        if self.all_except is not None:
            out.append("packs: all of Quests.xml except " + (", ".join(sorted(canon_pack(p) for p in self.all_except)) or "none"))
        elif self.owned_packs:
            out.append("extra packs: " + ", ".join(sorted(self.owned_packs)))
        out.append(f"item kinds: {', '.join(sorted(self.kinds()))}; items {'strict (named owned pack needed)' if self.strict_items else 'lenient'}")
        if self.no_rare_chest:
            out.append("no rare chest")
        for label, vals in (("only quests", self.only_quests), ("only packs", self.only_packs), ("extra quests", self.extra_quests)):
            if vals:
                out.append(f"{label}: {', '.join(vals)}")
        out.append(f"augments {self.augments}{' + Dinosaur Bone' if self.dinosaur_bone else ''}; filigrees {self.filigrees}")
        for label, rx in (("banned augments", self.ban_augments), ("banned filigrees", self.ban_filigrees)):
            if rx:
                out.append(f"{label}: /{rx}/")
        return out

    def to_dict(self) -> dict:
        """The JSON form (``load(p.to_dict()) == p``)."""
        d: dict = {"name": self.name, "content": self.content}
        d["owned_packs"] = list(self.owned_packs) if self.all_except is None else {"all_except": list(self.all_except), "plus": list(self.owned_packs)}
        d.update(sources=list(self.sources), allow_raid=self.allow_raid, strict_items=self.strict_items, no_rare_chest=self.no_rare_chest,
                 only_quests=list(self.only_quests), only_packs=list(self.only_packs), extra_quests=list(self.extra_quests),
                 augments=self.augments, filigrees=self.filigrees, dinosaur_bone=self.dinosaur_bone,
                 ban_augments=self.ban_augments, ban_filigrees=self.ban_filigrees)
        return d

    def bind(self, data=None) -> "ProfileFilter":
        """Filter bound to the item / augment / filigree tables (default ``cache.load()``)."""
        return ProfileFilter(self, data)


# --------------------------------------------------------------------------- parsing and validation
def _names(v, key, errs, *, packs=False, quests=False) -> tuple:
    if not isinstance(v, (list, tuple)) or not all(isinstance(x, str) and x.strip() for x in v):
        errs.append(f"{key}: expected a list of non-empty strings. Fix: write {key} as [\"name\", ...].")
        return ()
    out = tuple(canon_pack(x) if packs else x.strip() for x in v)
    if packs and all_packs():
        bad = [x for x in out if x not in all_packs()]
        if bad:
            errs.append(f"{key}: unknown pack(s) {bad}. Fix: use pack names of Quests.xml (python -m ddoengine.accountprofile --packs lists them).")
    if quests and quest_names():
        bad = [x for x in out if x not in quest_names()]
        if bad:
            errs.append(f"{key}: unknown quest(s) {bad}. Fix: use quest names of Quests.xml, for example 'The Pit' (see --quests).")
    return out


def _parse(d: dict) -> tuple:
    """``(Profile | None, [error])`` of a profile dict."""
    errs: list = []
    if not isinstance(d, dict):
        return None, ["a profile is a JSON object. Fix: start the file with { and list the keys of docs/account-profile.example.json."]
    for k in d:
        if k not in KEYS and not k.startswith("_"):
            errs.append(f"unknown key {k!r}. Fix: use one of {', '.join(KEYS)} (keys starting with _ are comments).")
    kw: dict = {}
    if "name" in d:
        kw["name"] = str(d["name"])
    if "content" in d:
        if d["content"] not in ("f2p", "vip", "premium"):
            errs.append(f"content {d['content']!r} is not f2p, vip or premium. Fix: pick one of them.")
        else:
            kw["content"] = d["content"]
    op = d.get("owned_packs")
    if isinstance(op, dict):
        extra = set(op) - {"all_except", "plus"}
        if extra:
            errs.append(f"owned_packs: unknown key(s) {sorted(extra)}. Fix: use only all_except and plus.")
        kw["all_except"] = _names(op.get("all_except", []), "owned_packs.all_except", errs, packs=True)
        kw["owned_packs"] = _names(op.get("plus", []), "owned_packs.plus", errs)
    elif op is not None:
        kw["owned_packs"] = _names(op, "owned_packs", errs)
    if "sources" in d:
        s = d["sources"]
        if not isinstance(s, list) or any(x not in ALL_KINDS for x in s):
            errs.append(f"sources {s!r} must be a list taken from {list(ALL_KINDS)}. Fix: remove the unknown kind.")
        else:
            kw["sources"] = tuple(s)
    for key in ("allow_raid", "strict_items", "no_rare_chest", "dinosaur_bone"):
        if key in d:
            if not isinstance(d[key], bool):
                errs.append(f"{key} must be true or false. Fix: write {key}: true or false without quotes.")
            else:
                kw[key] = d[key]
    for key, packs, quests in (("only_quests", False, True), ("only_packs", True, False), ("extra_quests", False, True)):
        if key in d:
            kw[key] = _names(d[key], key, errs, packs=packs, quests=quests)
    for key, modes in (("augments", AUGMENT_MODES), ("filigrees", FILIGREE_MODES)):
        if key in d:
            if d[key] not in modes:
                errs.append(f"{key} {d[key]!r} is not one of {list(modes)}. Fix: pick one of them.")
            else:
                kw[key] = d[key]
    for key in ("ban_augments", "ban_filigrees"):
        if d.get(key) is not None:
            try:
                re.compile(str(d[key]))
                kw[key] = str(d[key])
            except re.error as e:
                errs.append(f"{key}: bad regex ({e}). Fix: write a valid Python regular expression.")
    if "sources" not in d and (kw.get("strict_items") or kw.get("filigrees") == "by_menu"):
        kw["sources"] = IMPLIED_STRICT_SOURCES       # a strict mode asks for named, owned sources: craft / event / store / exchange are not modelled
    if kw.get("augments") == "packs" and not (kw.get("only_packs") or kw.get("extra_quests")):
        errs.append("augments 'packs' needs only_packs or extra_quests. Fix: list the packs whose augments are allowed, or use 'strict'.")
    return (None if errs else Profile(**kw)), errs


def validate(d: dict) -> list:
    """Every problem of a profile dict (empty list: valid). Each message ends with a ``Fix:`` sentence."""
    return _parse(d)[1]


def load(src) -> Profile | None:
    """Profile from a path, a JSON string path-like, a dict or a ``Profile``; ``None`` stays ``None`` (no profile, nothing filtered)."""
    if src is None:
        return None
    if isinstance(src, Profile):
        return src
    if not isinstance(src, dict):
        p = Path(src)
        try:
            src = json.loads(p.read_text(encoding="utf-8"))
        except OSError as e:
            raise ProfileError(f"cannot read profile {p}: {e}. Fix: pass the path of a profile JSON (see docs/account-profile.example.json).") from e
        except json.JSONDecodeError as e:
            raise ProfileError(f"profile {p} is not valid JSON ({e}). Fix: correct the syntax.") from e
    prof, errs = _parse(src)
    if errs:
        raise ProfileError("invalid profile:\n- " + "\n- ".join(errs))
    return prof


def from_options(base: Profile | None = None, *, no_raid=False, no_rare_chest=False, only_packs=None, only_quests=None, extra_quests=None,
                 ban_augment=None, ban_filigree=None, augments=None, filigrees=None) -> Profile | None:
    """Layer command-line shortcuts on ``base`` (``|``-separated lists as in ``--only-packs 'A|B'``). No shortcut and no base -> ``None``."""
    d = dict(base.to_dict()) if base is not None else {}
    changed = base is not None
    if no_raid:
        d["allow_raid"], changed = False, True
    if no_rare_chest:
        d["no_rare_chest"], changed = True, True
    for key, val in (("only_packs", only_packs), ("only_quests", only_quests), ("extra_quests", extra_quests)):
        if val:
            d[key], changed = [x.strip() for x in val.split("|") if x.strip()], True
    for key, val in (("ban_augments", ban_augment), ("ban_filigrees", ban_filigree), ("augments", augments), ("filigrees", filigrees)):
        if val:
            d[key], changed = val, True
    if no_raid:
        # lenient augments / filigrees have no source rule, so raid ones would stay usable: --no-raid implies the source-aware modes unless chosen
        if not augments and d.get("augments", "lenient") == "lenient":
            d["augments"] = "strict"
        if not filigrees and d.get("filigrees", "lenient") == "lenient":
            d["filigrees"] = "by_menu"
            filigrees = "by_menu"
    if filigrees == "by_menu" and d.get("sources") == list(ALL_KINDS):
        del d["sources"]                  # the default sources, not an explicit choice: the strict mode implies quest + raid
    return load(d) if changed else None


# --------------------------------------------------------------------------- the filter
_RAID_BLOCK = "raid only"


class ProfileFilter:
    """A ``Profile`` bound to the data tables. Verdicts are ``(ok, label, level)``; ``label`` reads ``solo | quest | pack``,
    ``raid | quest | pack``, ``level-up reward`` or the reason of the refusal; ``level`` is the evidence letter E / M / D."""

    def __init__(self, profile: Profile, data=None):
        self.p = profile
        self.D = data or cache.load()
        self.owned = profile.owned()
        self.kinds = profile.kinds()
        self.only_packs = frozenset(canon_pack(x) for x in profile.only_packs)
        self.only_quests = frozenset(profile.only_quests)
        self.extra_quests = frozenset(profile.extra_quests)
        self.ban_aug = re.compile(profile.ban_augments, re.I) if profile.ban_augments else None
        self.ban_fil = re.compile(profile.ban_filigrees, re.I) if profile.ban_filigrees else None
        self._alts: dict = {}
        self._src: dict = {}

    # ---- items
    def alternatives(self, name: str) -> list:
        """``itemsources.item_alternatives`` memoised; the rare ones are dropped when the profile refuses rare chests."""
        got = self._alts.get(name)
        if got is None:
            alts = itemsources.item_alternatives(name, self.D.items)
            if not alts and name.startswith("Cannith Crafted "):     # crafted only (gearopt.base._is_craft), no drop text: loop 109
                alts = [{"class": "craft", "packs": frozenset(), "raid": False, "quest": None, "rare": False, "level": None,
                         "confidence": "M", "text": "Cannith crafting"}]
            got = self._alts[name] = alts
        return [a for a in got if not (self.p.no_rare_chest and a["rare"])]

    def _kind(self, a: dict) -> str:
        return "raid" if a["raid"] else a["class"]

    def item_verdict(self, name: str) -> tuple:
        """Is the item reachable for this account, by source kind and (strict) pack. Ignores only_* lists and the Dinosaur option."""
        raw = self.alternatives(name)
        full = self._alts[name]
        if self.p.no_rare_chest and full and not raw:
            return False, "rare chest only", "D"
        if not self.p.strict_items:
            kinds = {self._kind(a) for a in raw if a["class"] not in ("unknown", "reward", "derived")}
            if any(a["class"] == "reward" for a in raw):
                return True, "level-up reward", "M"
            excluded = set(ALL_KINDS) - set(self.kinds)
            if kinds and kinds <= excluded:
                return False, f"source kind refused ({', '.join(sorted(kinds))})", "M"
            return True, "lenient", "D"
        best = None
        blocked = None
        for a in raw:
            cls = a["class"]
            kind = self._kind(a)
            if cls == "reward":
                cand = (False, "level-up reward", "M")
            elif cls in ("quest", "raid"):
                got = a["packs"] & self.owned
                if not got:
                    continue
                if kind not in self.kinds:
                    blocked = blocked or (f"{_RAID_BLOCK}: {a['quest'] or '?'}" if kind == "raid" else f"kind {kind} refused")
                    continue
                cand = (kind == "raid", f"{'raid' if kind == 'raid' else 'solo'} | {a['quest'] or '?'} | {sorted(got)[0]}", a["confidence"])
            elif cls in ("craft", "event", "store", "exchange") and cls in self.kinds and (not a["packs"] or a["packs"] & self.owned):
                cand = (False, f"{cls} | {a['text'][:50]} [availability not modelled]", "D")
            else:
                continue
            if best is None or (best[0] and not cand[0]):
                best = cand
        if best is not None:
            return True, best[1], best[2]
        return False, blocked or "no owned-pack quest/raid source", "E" if blocked else "M"

    def item_ok(self, name: str, it: dict | None = None) -> bool:
        """Boolean the optimiser uses: verdict, only_packs / only_quests / extra_quests lists, Dinosaur Bone option."""
        if self.p.dinosaur_bone and name.startswith("Dinosaur Bone "):
            return True                                           # the option wins over the verdict and the only_* lists (loop 109)
        if not self.item_verdict(name)[0]:
            return False
        if self.only_packs:
            if not any(a["class"] == "reward" or (a["class"] == "quest" and a["packs"] & self.only_packs & self.owned)
                       or (a["quest"] in self.extra_quests and a["packs"] & self.owned) for a in self.alternatives(name)):
                return False
        if self.only_quests:
            if not any(a["class"] == "reward" or (a["class"] in ("quest", "raid") and self._kind(a) in self.kinds
                                                  and a["quest"] in self.only_quests and a["packs"] & self.owned)
                       for a in self.alternatives(name)):
                return False
        return True

    # ---- augments
    def source(self, adef: dict) -> dict:
        """``itemsources.augment_source`` memoised by augment name."""
        n = adef.get("name")
        got = self._src.get(n)
        if got is None:
            got = self._src[n] = itemsources.augment_source(adef)
        return got

    def _drop_alts(self, alts: list) -> list:
        return [h for h in alts if not (self.p.no_rare_chest and h["rare"])]

    def _strict_augment(self, adef: dict) -> tuple:
        s = self.source(adef)
        kind = s["kind"]
        if kind == "crafting" and s["file"].startswith("DinosaurBone") and self.p.dinosaur_bone:
            return True, "Dinosaur Bone crafting (Isle of Dread ingredients) [profile option]", "D"
        if kind == "event":
            return False, "event", "M"
        if kind == "drop":
            solo = raid = None
            for h in self._drop_alts(s["alts"]):
                got = h["packs"] & self.owned
                if got:
                    lab = f"{h['quest'] or sorted(h['packs'])[0]} | {sorted(got)[0]}"
                    if h["raid"]:
                        raid = raid or "raid | " + lab
                    else:
                        solo = solo or "solo | " + lab
            if solo:
                return True, solo, "M"
            if raid and "raid" in self.kinds:
                return True, raid, "M"
            return False, "raid only" if raid else "drop lines in unowned pack / raid / unknown", "M"
        if kind == "recipe":
            hits = s["alts"]
            if not hits:
                return False, "recipe with no named quest", "M"
            if any(not (h["packs"] & self.owned) for h in hits):
                return False, "recipe ingredient in unowned pack", "M"
            raids = [h["quest"] or "?" for h in hits if h["raid"]]
            if raids and "raid" not in self.kinds:
                return False, "raid recipe (" + ", ".join(raids) + ")", "M"
            return True, ("raid" if raids else "solo") + " | recipe: " + ", ".join(f"{h['quest']} ({sorted(h['packs'])[0]})" for h in hits), "M"
        if kind == "generic":
            return True, "generic ML0 gem [D: random loot, no drop table in the data]", "D"
        return False, s["note"] or "no source in the data", "D"

    def augment_verdict(self, adef: dict, kind: str = "aug") -> tuple:
        """Verdict of one augment. ``kind`` is gearopt's ``aug`` (a choosable global augment) or ``inline`` (granted by the item): the
        source rules apply to ``aug`` only, the ban regex to both. Modes: lenient (no source rule), strict (a source in an owned pack, or
        a generic gem), generic (strict and the gem is generic), packs (strict and generic, or a drop in only_packs / extra_quests)."""
        if self.ban_aug and self.ban_aug.search(adef.get("name") or ""):
            return False, "banned by the profile", "M"
        mode = self.p.augments
        if kind != "aug" or mode == "lenient":
            return True, "lenient", "D"
        ok, lab, lv = self._strict_augment(adef)
        if not ok or mode == "strict":
            return ok, lab, lv
        s = self.source(adef)
        if mode == "generic":
            return (True, lab, lv) if s["kind"] == "generic" else (False, "not a generic gem", "D")
        if s["kind"] == "generic":
            return True, lab, lv
        for h in self._drop_alts(s["alts"]) if s["kind"] == "drop" else ():
            if h["packs"] & self.owned and (h["packs"] & self.only_packs or h["quest"] in self.extra_quests) and (not h["raid"] or "raid" in self.kinds):
                return True, lab, lv
        return False, "augment outside only_packs / extra_quests", lv

    def augment_ok(self, adef: dict, kind: str = "aug") -> bool:
        """Boolean form of ``augment_verdict``."""
        return self.augment_verdict(adef, kind)[0]

    # ---- filigrees
    def filigree_verdict(self, fdef: dict) -> tuple:
        """Verdict of one filigree from its menu (the data has no drop table): D for the menu -> pack mapping."""
        if self.ban_fil and self.ban_fil.search(fdef.get("name") or ""):
            return False, "banned by the profile", "M"
        if self.p.filigrees == "lenient":
            return True, "lenient", "D"
        s = itemsources.filigree_source(fdef)
        if s["raid"]:
            ok = "raid" in self.kinds
            return ok, "raid filigree" if ok else "raid only", "D"
        if s["event"]:
            ok = "event" in self.kinds
            return ok, "event filigree (Festival)" if ok else "event (Festival)", "D"
        if s["pack"] and s["pack"] in self.owned:
            return True, f"solo | menu {s['menu']} -> {s['pack']} [D: menu name of the data, not a drop table]", "D"
        return False, f"menu {s['menu']} (event or unknown)", "D"

    def filigree_ok(self, fdef: dict) -> bool:
        """Boolean form of ``filigree_verdict``."""
        return self.filigree_verdict(fdef)[0]


def main(argv=None) -> int:
    """``python -m ddoengine.accountprofile FILE`` validates a profile and prints its summary; ``--packs`` lists the pack names."""
    import argparse
    import sys
    ap = argparse.ArgumentParser(prog="python -m ddoengine.accountprofile", description="Validate an account profile JSON.")
    ap.add_argument("profile", nargs="?")
    ap.add_argument("--packs", action="store_true", help="list the pack names of Quests.xml")
    ap.add_argument("--quests", action="store_true", help="list the quest names a profile may use in only_quests / extra_quests")
    a = ap.parse_args(argv)
    if a.packs:
        print("\n".join(sorted(all_packs())))
        return 0
    if a.quests:
        print("\n".join(sorted(quest_names())))
        return 0
    if not a.profile:
        ap.print_help()
        return 0
    try:
        prof = load(a.profile)
    except ProfileError as e:
        print(e, file=sys.stderr)
        return 2
    print("\n".join(prof.summary()))
    print(f"owned tokens: {len(prof.owned())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
