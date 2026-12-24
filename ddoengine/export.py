"""Build -> build.txt (the inverse of ``buildmodel.load_buildtxt``) and the structured gear view (``GearPlan``).

Public API (GENERATOR-DESIGN.md section 5):

* ``to_buildtxt(build, *, gear=None, provenance=None, intent=None, access=None, notes=None)`` -> text in the
  ``templates/build-template.txt`` grammar: header keys, ``## Feats`` (one ``N | {Feat} (slot), ...`` line per level),
  ``## Enhancements`` / ``## Destinies`` / ``## Reaper`` (``[Tree]`` blocks with ``Core:`` / ``Tier n:`` lines of
  ``{Element}{Selection}(ranks)``), ``## Gear`` and a ``## Notes`` provenance block that the loader keeps out of the build.
* ``write_buildtxt(path, build, **kw)``, ``to_gear_text``, ``from_gear_text``, ``provenance_block``, ``roundtrip_report``.
* ``GearPlan`` / ``GearSlotEntry`` (frozen), ``ExportError`` (message ends with ``Fix: ...``).
* CLI: ``python -m ddoengine.export --roundtrip-kb [--limit N] [--ddodata] [--json FILE]``,
  ``python -m ddoengine.export <ref> [-o FILE]``.

Design choices that matter (details in ``src#maint-notes-export``):

* Section order is header, ``## Notes``, ``## Gear``, ``## Reaper``, ``## Feats``, ``## Enhancements``, ``## Destinies``.
  ``buildmodel`` does not care, but ``ddodata.parse_build_file`` only knows feats / enhancements / destinies and keeps
  appending every later line to the last section it recognised, so anything placed after ``## Destinies`` would be read
  by the independent checker as destiny trees.
* Element names are verified against the loader's own matcher (``buildmodel.match_element``) before they are written;
  when the display name is ambiguous (the same name twice in a tree) the internal id is written instead, so the same
  cache element comes back.
* ``Racial AP`` can be written twice: the loader keeps the FIRST line (tome part, its meaning) and ``ddodata.py check``
  keeps the LAST one (tomes plus race past lives, its meaning). Both readings are then exact.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import io
import json
import re
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPORT_VERSION = 1
REL_TOL = 1e-9                  # [E] round-trip contract (GENERATOR-DESIGN section 5, M4-3)
ABBR = {"Strength": "STR", "Dexterity": "DEX", "Constitution": "CON", "Intelligence": "INT", "Wisdom": "WIS",
        "Charisma": "CHA"}
ABILITIES = tuple(ABBR)
PAST_LIFE_ORDER = ("class", "race", "iconic", "epic")
DEFAULT_GEAR_HEADER = "Generated"


class ExportError(Exception):
    """A field cannot be expressed in build.txt (or would not read back as written); the message ends with ``Fix: ...``."""


def _fail(problem: str, fix: str) -> ExportError:
    """``ExportError`` with the project's ``Fix:`` ending."""
    return ExportError(f"{problem}. Fix: {fix}")


# --------------------------------------------------------------------------- shared helpers (lazy imports)

def _clean(text) -> str:
    """Text on one line: surrounding blanks removed, inner blank runs reduced to one space."""
    return re.sub(r"\s+", " ", str(text if text is not None else "")).strip()


def _bm():
    from . import buildmodel
    return buildmodel


def _gear():
    from . import gear
    return gear


def _data(data=None):
    if data is not None:
        return data
    from . import cache
    return cache.load()


_RESOLVERS: dict = {}


def _resolver(data):
    """``buildmodel.Resolver`` of ``data`` (memoised by identity: building the key indexes costs a few ms)."""
    hit = _RESOLVERS.get(id(data))
    if hit is None or hit[0] is not data:
        hit = (data, _bm().Resolver(data))
        _RESOLVERS.clear()
        _RESOLVERS[id(data)] = hit
    return hit[1]


# --------------------------------------------------------------------------- gear: text canonicalisation and GearPlan

def _canonical_text(text) -> str:
    """Gear text as the loader will hand it back: ``\\n`` line ends, right-stripped lines, no blank edges."""
    if text is None:
        return ""
    lines = [ln.rstrip() for ln in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return "\n".join(lines).strip()


def _brace_safe(value: str, what: str) -> str:
    if not value or any(c in value for c in "{}\r\n"):
        raise _fail(f"{what} {value!r} cannot be written between braces", "use a name without braces or line breaks")
    return value


@dataclass(frozen=True)
class GearSlotEntry:
    """One worn item: physical slot, item name as written, augment names (in socket order)."""
    slot: str
    item: str
    augments: tuple = ()
    augment_levels: tuple = ()      # per augment: stored level index (``[level N]`` mark) or None; empty = no marks


@dataclass(frozen=True)
class GearPlan:
    """Structured view of ONE gear set. ``text()`` is the canonical ``Build.gear_text`` (``gear.kit_text`` layout, no
    trailing newline so that it survives the loader's ``strip()`` unchanged).

    ``header`` (set name, default ``Generated``) and ``unplaced`` (item lines of the source text that found no slot or no
    item; never rendered) are optional additions to the frozen interface.
    """
    slots: tuple = ()
    filigrees: tuple = ()
    artifact_filigrees: tuple = ()
    header: str = DEFAULT_GEAR_HEADER
    unplaced: tuple = ()

    def ordered_slots(self) -> tuple:
        """Entries in ``gear.PROFILE_SLOTS`` order, then any other slot by name."""
        order = {s: i for i, s in enumerate(_gear().PROFILE_SLOTS)}
        return tuple(sorted(self.slots, key=lambda e: (order.get(e.slot, len(order)), e.slot)))

    def entry(self, slot: str):
        """The ``GearSlotEntry`` of ``slot`` or ``None``."""
        return next((e for e in self.slots if e.slot == slot), None)

    def text(self) -> str:
        """Canonical gear text: ``[header]``, ``{Item}`` lines with indented ``{Augment}`` lines, then filigrees."""
        lines = []
        for e in self.ordered_slots():
            lines.append("{" + _brace_safe(e.item, "item") + "}")
            for i, a in enumerate(e.augments):
                lv = e.augment_levels[i] if i < len(e.augment_levels) else None
                lines.append("    {" + _brace_safe(a, "augment") + "}" + (f" [level {int(lv)}]" if lv is not None else ""))
        lines += ["<Filigree> {" + _brace_safe(f, "filigree") + "}" for f in self.filigrees]
        lines += ["<ArtifactFiligree> {" + _brace_safe(f, "artifact filigree") + "}" for f in self.artifact_filigrees]
        if not lines:
            return ""
        return "\n".join(([f"[{self.header}]"] if self.header else []) + lines)

    @classmethod
    def from_text(cls, text, *, gear_set="auto", data=None, level: int = 36) -> "GearPlan":
        """Plan of one gear set of ``text`` (parsed by ``gear.parse``; slots assigned like ``gear.resolve`` does).

        With several sets the one ``stats.compute`` would use (``gear_set="auto"``) is taken; the others are not part of a
        plan. Lines that find no item or no slot go to ``unplaced``.
        """
        g = _gear()
        entries = g.parse(_canonical_text(text))
        if not entries:
            return cls()
        names = g.gear_sets(entries)
        chosen = names[0]
        if len(names) > 1:
            chosen = g.resolve(entries, level, _data(data), gear_set=gear_set).gear_set
        mine = [e for e in entries if e["slot_header"] == chosen]
        data = _data(data)
        index = g._index_for(data).with_guess(None)
        records = [g._match_entry(e, index, level) for e in mine]
        placed, dropped = g.place_items(records)
        slot_of = {id(rec): slot for slot, rec in placed.items()}
        slots, unplaced = [], []
        for rec in records:
            item = rec["entry"]["item"]
            if not item:
                continue
            slot = slot_of.get(id(rec))
            if slot is None:
                unplaced.append(item)
                continue
            slots.append(GearSlotEntry(slot, item, tuple(rec["entry"]["augments"]),
                                  tuple(rec["entry"].get("augment_levels") or ())))
        fil, art = [], []
        for e in mine:
            flags = e.get("rare_flags") or {}
            for key, out in (("filigrees", fil), ("artifact_filigrees", art)):
                per = flags.get(key)
                for i, f in enumerate(e[key]):      # a repeated filigree is rare per occurrence, as gear._match_entry_new reads it
                    rare = bool(per[i]) if per is not None and i < len(per) else f in (e.get("rare_filigrees") or ())
                    out.append(f + (" (Rare)" if rare else ""))
        return cls(tuple(slots), tuple(fil), tuple(art), chosen or "", tuple(unplaced))

    def replace_slot(self, slot: str, item, augments=()) -> "GearPlan":
        """New plan with ``slot`` set to ``item`` (+ augments); a falsy ``item`` empties the slot."""
        rest = tuple(e for e in self.slots if e.slot != slot)
        if item:
            rest += (GearSlotEntry(slot, item, tuple(augments)),)
        return dataclasses.replace(self, slots=rest)


def to_gear_text(gear_or_text) -> str:
    """``GearPlan`` or text (or ``None``) -> canonical gear text (``GearPlan.text()`` layout; a string keeps its content)."""
    if gear_or_text is None:
        return ""
    if isinstance(gear_or_text, GearPlan):
        return gear_or_text.text()
    return _canonical_text(gear_or_text)


def from_gear_text(text) -> GearPlan:
    """Text -> ``GearPlan`` (see ``GearPlan.from_text``)."""
    return GearPlan.from_text(text)


# --------------------------------------------------------------------------- header

def _classes_header(build) -> tuple[str, str]:
    """(``Classes`` value, ``Level order`` value) from ``classes_by_level``; checks the counts against ``class_levels``."""
    cbl = list(build.classes_by_level or ())
    if not cbl:
        raise _fail("classes_by_level is empty", "give the class taken at each heroic level")
    counts = Counter(cbl)
    declared = {c: n for c, n in (build.class_levels or {}).items() if n}
    if declared != dict(counts):
        raise _fail(f"class_levels {declared} disagrees with classes_by_level {dict(counts)}",
                    "rebuild class_levels from classes_by_level")
    for name in counts:
        if re.search(r"[/,|;]", name):
            raise _fail(f"class name {name!r} contains a separator", "rename the class")
    order = list(dict.fromkeys(cbl))
    split = " / ".join(f"{counts[c]} {c}" for c in order)
    runs, start = [], 1
    for i in range(1, len(cbl) + 1):
        if i == len(cbl) or cbl[i] != cbl[start - 1]:
            runs.append(f"{start}-{i} {cbl[start - 1]}" if i > start else f"{start} {cbl[start - 1]}")
            start = i + 1
    return split, " | ".join(runs)


def _level_ups_header(ups: dict) -> str:
    """``STR 4, 8, 12; CON 16`` from ``{level: ability}``."""
    by_ab: dict = {}
    for lv, ab in sorted((int(k), v) for k, v in (ups or {}).items()):
        if lv % 4 or not 4 <= lv <= 40:
            raise _fail(f"ability level-up at level {lv}", "level-ups are only possible at multiples of 4 from 4 to 40")
        if ab not in ABBR:
            raise _fail(f"unknown ability {ab!r} at level {lv}", "use Strength ... Charisma")
        by_ab.setdefault(ab, []).append(lv)
    return "; ".join(f"{ABBR[ab]} " + ", ".join(map(str, lvls)) for ab, lvls in by_ab.items())


def _effective_declarations(build, access) -> dict:
    """Tomes / AP counters to write: the build's own, completed from ``access`` where the build declares nothing."""
    tomes = dict(build.tomes or {})
    if access is not None:
        acc_tomes = getattr(access, "tomes", None)
        if not any(a in tomes for a in ABILITIES) and acc_tomes:
            tomes.update({a: int(acc_tomes.get(a, 0)) for a in ABILITIES})
        for key, attr in (("racial_ap", "racial_ap_tomes"), ("universal_ap", "universal_ap_tomes"),
                          ("destiny_points", "destiny_bonus")):
            if key not in tomes and getattr(access, attr, None) is not None:
                tomes[key] = int(getattr(access, attr))
    return tomes


def _past_lives_of(build, access) -> dict:
    lives = build.past_lives or {}
    acc = getattr(access, "past_lives", None) if access is not None else None
    if acc and not any(lives.get(k) for k in PAST_LIFE_ORDER):
        return acc
    return lives


def _past_lives_header(lives: dict, data) -> str:
    pairs = []
    for cat in PAST_LIFE_ORDER:
        for name, n in (lives.get(cat) or {}).items():
            n = int(n)
            if n <= 0:
                continue
            if n > 3:
                raise _fail(f"past life {name} x{n}", "past lives go from 1 to 3")
            if not re.fullmatch(r"[A-Za-z][A-Za-z' :\-]*", name):
                raise _fail(f"past life name {name!r}", "use letters, spaces, apostrophes, colons or hyphens only")
            pairs.append((cat, name, n))
    if not pairs:
        return "none"
    text = ", ".join(f"{name} x{n}" for _, name, n in pairs)
    # The loader classifies by name (header form carries no category): make sure the categories survive.
    back = _bm().normalise_past_lives([(name, n) for _, name, n in pairs], _resolver(data), _bm().Warnings())
    want = {c: {nm: n for cc, nm, n in pairs if cc == c} for c in PAST_LIFE_ORDER}
    got = {c: back.get(c, {}) for c in PAST_LIFE_ORDER}
    if want != got:
        bad = [(c, nm) for c in PAST_LIFE_ORDER for nm in want[c] if got[c].get(nm) != want[c][nm]]
        raise _fail(f"past lives would read back differently: {bad[:4]}", "use the canonical names of the cache")
    return text


def _check_tome_keys(tomes: dict) -> None:
    """Refuse a non-zero tome key that build.txt has no field for."""
    extra = sorted(k for k in tomes if k not in ABILITIES and k not in
                   ("racial_ap", "racial_ap_total", "universal_ap", "destiny_points"))
    for key in extra:
        if tomes[key]:
            raise _fail(f"tomes[{key!r}] = {tomes[key]} has no build.txt field", f"remove tomes[{key!r}] or add a loader key")


def _racial_ap_lines(build, tomes: dict, lives, lines: list, notes: list) -> None:
    """Append the ``Racial AP:`` line(s) (and their note) to ``lines`` / ``notes``."""
    # Racial AP: loader = tome part (first line wins), ddodata = total (last line wins).
    if "racial_ap_total" in tomes:
        lines.append(f"Racial AP: {int(tomes['racial_ap_total'])}")
    else:
        tome = tomes.get("racial_ap")
        probe = dataclasses.replace(build, tomes={**tomes}, past_lives=lives)
        total = _bm().racial_ap_total(probe)
        if tome is not None or total:
            # An undeclared tome part is written as the non-numeric word "undeclared": the loader reads no number (stays
            # undeclared) and ddodata, which keeps the last line, still gets the total with the race past lives.
            first = "undeclared" if tome is None else str(int(tome))
            lines.append(f"Racial AP: {first}")
            if total != int(tome or 0) or tome is None:
                lines.append(f"Racial AP: {total}")
                notes.append(f"Racial AP appears twice: {first} is the tome part (read first by ddoengine.buildmodel), "
                             f"{total} adds the race past lives (read last by ddodata.py check).")


def _header_lines(build, access, data) -> tuple[list[str], list[str]]:
    """(header lines, notes about the header encoding)."""
    notes: list[str] = []
    if not build.race:
        raise _fail("build has no race", "set Build.race")
    split, order = _classes_header(build)
    lines = [f"Name: {_clean(build.name) or 'build'}", f"Race: {_clean(build.race)}"]
    if build.alignment:
        lines.append(f"Alignment: {_clean(build.alignment)}")
    lines += [f"Classes: {split}", f"Level order: {order}", f"Level: {int(build.level)}"]
    if build.point_buy is not None:
        lines.append(f"Point buy: {int(build.point_buy)}")
    if build.base_stats:
        missing = [a for a in ABILITIES if a not in build.base_stats]
        if missing:
            raise _fail(f"base_stats lacks {missing}", "give all six abilities")
        lines.append("Base stats: " + ", ".join(f"{ABBR[a]} {int(build.base_stats[a])}" for a in ABILITIES))
    if build.ability_level_ups:
        lines.append("Ability increases: " + _level_ups_header(build.ability_level_ups))
    tomes = _effective_declarations(build, access)
    _check_tome_keys(tomes)
    if any(a in tomes for a in ABILITIES):
        lines.append("Tomes: " + ", ".join(f"{ABBR[a]} {int(tomes.get(a, 0))}" for a in ABILITIES))
    lives = _past_lives_of(build, access)
    past = _past_lives_header(lives, data)
    # "none" is a declaration; a build whose loader said "not declared" (buildmodel warning) keeps saying nothing, so that
    # an audit-mode legality check still assumes the permissive envelope for it after the round trip.
    if past != "none" or not any("[past_lives]" in w and "non déclarées" in w for w in build.warnings or ()):
        lines.append("Past lives: " + past)
    _racial_ap_lines(build, tomes, lives, lines, notes)
    if "universal_ap" in tomes:
        lines.append(f"Universal AP: {int(tomes['universal_ap'])}")
    if "destiny_points" in tomes:
        lines.append(f"Destiny Points Bonus: {int(tomes['destiny_points'])}")
    if build.stances:
        lines.append("Stances: " + ", ".join(_clean(s) for s in build.stances))
    raw = build.raw or {}
    if isinstance(raw.get("guild_level"), int) and not isinstance(raw.get("guild_level"), bool):     # the guild settings of an imported .DDOBuild (engine loop 127)
        lines.append(f"Guild Level: {raw['guild_level']}")
    if isinstance(raw.get("apply_guild_buffs"), bool):
        lines.append("Apply Guild Buffs: " + ("yes" if raw["apply_guild_buffs"] else "no"))
    counters = _counter_feat_counts(build)
    if counters:
        lines.append("Counter feats: " + ", ".join(f"{k} {v}" for k, v in counters.items()))
    for label, value in (("URL", build.url), ("Date", build.date), ("Game update", build.game_update)):
        if value:
            lines.append(f"{label}: {_clean(value)}")
    return lines, notes


def describe_build(build, *, classes: bool = True) -> str:
    """Short description of a build from its OWN fields (race and class split), for the ``Name:`` of a generated file.

    ``classes=False`` gives the race only. A name inherited from a seed says what the seed was (``Duergar ... Barb Ravager``), not
    what the exported build is (finding F12)."""
    race = _clean(build.race) or "Unknown race"
    if not classes:
        return f"{race} build"
    cbl = list(build.classes_by_level or ())
    counts = Counter(cbl) if cbl else Counter({c: n for c, n in (build.class_levels or {}).items() if n})
    order = list(dict.fromkeys(cbl)) if cbl else sorted(counts)
    split = " / ".join(f"{c} {counts[c]}" for c in order if counts[c])
    return f"{race} {split}" if split else f"{race} build"


# --------------------------------------------------------------------------- feats

#: The seven Dark Gifts. The Shrine to the Mists version (slot "Alter Dark Gift") is spelled with a trailing blank in a build file, the level-1
#: Dark Bargainer slot without; "Enhanced X" has no blank. [E] src#maint-complements-dark-gifts section 0 rule 1 and 7 (DarkBargainer.race.xml
#: has the two versions; 12 + 32 + 5 + ... of the 107 KB builds spell the Shrine feats that way), round 3 2026-11-07
DARK_GIFTS = frozenset({"Echoing Soul", "Form of Pain", "Living Shadow", "Mist Walker", "Minion of the Eldritch", "Touch of Death", "Webtouched Wretch"})


#: Level-0 granted feats the loader rebuilds from the AP / destiny-point counters of the header (``Racial AP``, ``Universal AP``,
#: ``Destiny Points Bonus``): not written. Every other level-0 granted feat (unlocks, inherent power / resistance tomes) is.
COUNTER_FEATS = frozenset({"Inherent Racial Action Point", "Inherent Universal Action Point", "Tome of Destiny"})


def _counter_feat_counts(build) -> dict:
    """``{name: n}`` of the level-0 counter feats (``COUNTER_FEATS``) a build carries (an imported .DDOBuild does; a build.txt does not)."""
    n = Counter(f.get("name") for f in build.feats or () if f.get("special") and f.get("level") == 0 and f.get("name") in COUNTER_FEATS)
    return {k: n[k] for k in sorted(n)}


def _feat_lines(build, data) -> list[str]:
    rs = _resolver(data)
    by_level: dict = {}
    for f in build.feats or ():
        lv = f.get("level")
        unlock = bool(f.get("special")) and lv == 0 and f.get("name") not in COUNTER_FEATS
        if f.get("special") and lv == 0 and not unlock:
            continue                       # granted feat of an imported .DDOBuild that the loader re-derives (AP and destiny-point counters)
        if not (unlock or (isinstance(lv, int) and 1 <= lv <= 99)):
            raise _fail(f"feat {f.get('name')!r} has level {lv!r}", "every exported feat needs a level from 1 to 99")
        name = _clean(f.get("name"))
        if any(c in name for c in "{}"):
            raise _fail(f"feat name {name!r}", "remove braces")
        if not f.get("unresolved"):
            canon, how = rs.feat(name)
            if canon != name or how != "exact":
                raise _fail(f"feat {name!r} is not a cache feat name (matches {canon!r})", "use the exact cache name")
        slot = _clean(f.get("slot"))
        label = f" ({slot})" if slot and not re.search(r"[()]", slot) else ""
        shown = name + " " if slot == "Alter Dark Gift" and name in DARK_GIFTS else name         # the Shrine version of the gift (round 3, finding 13)
        by_level.setdefault(lv, []).append("{" + shown + "}" + label)
    return [f"{lv} | " + ", ".join(items) for lv, items in sorted(by_level.items())]


# --------------------------------------------------------------------------- trees

def _short(name: str) -> str:
    return name.split(": ", 1)[1] if ": " in name else name


def _target_item(tree: dict, entry: dict, claimed: set):
    """Cache element an entry stands for (internal id first, as ``stats.tree_item`` does, then the display name)."""
    items = tree.get("items") or []
    internal = entry.get("internal")
    if internal:
        for it in items:
            if it["internal"] == internal and it["name"] == entry.get("item"):
                return it
        for it in items:
            if it["internal"] == internal:
                return it
    same = [it for it in items if it["name"] == entry.get("item")]
    return next((it for it in same if it["internal"] not in claimed), same[0] if same else None)


def _tier_label(tier) -> str | None:
    return None if tier is None else ("Core" if tier == 0 else f"Tier {tier}")


def _unresolved_row(i: int, e: dict) -> tuple:
    return (None, i, _clean(e["item"]), _clean(e.get("selection")) or None, int(e.get("ranks") or 0))


def _stage_entries(tree: dict, tree_name: str, entries: list, where: str) -> list:
    """``(tier, index, entry, item)`` per entry, unresolved first then Core, Tier 1.. (the order the loader will see)."""
    claimed: set = set()
    staged = []
    for i, e in enumerate(entries):
        if e.get("unresolved"):
            staged.append((None, i, e, None))
            continue
        item = _target_item(tree, e, claimed)
        if item is None:
            raise _fail(f"{where}: element {e.get('item')!r} is not in tree {tree_name!r}", "use a cache element name")
        if item["internal"] in claimed:
            raise _fail(f"{where}: element {item['name']!r} is listed twice in [{tree_name}]", "merge the ranks into one entry")
        claimed.add(item["internal"])
        staged.append((item["tier"], i, e, item))
    # unresolved first (no tier marker), then Core, Tier 1.. in order: this is also the order the loader will see.
    staged.sort(key=lambda s: (-1 if s[0] is None else s[0], s[1]))
    return staged


def _checked_selection_ranks(item: dict, e: dict, where: str) -> tuple:
    """``(selection, ranks)`` of an entry, checked against the cache element."""
    sel = _clean(e.get("selection")) or None
    names = {_clean(s["name"]): s["name"] for s in item.get("selections") or ()}
    if sel and sel not in names:
        raise _fail(f"{where}: {item['name']!r} has no selection {sel!r}", "use a cache selection name")
    if sel:
        sel = names[sel]          # the cache's own spelling: the read-back match compares it exactly
    ranks = int(e.get("ranks") or 0)
    cap = _bm()._selection_max_ranks(item, sel)
    if ranks > cap or ranks < 0:
        raise _fail(f"{where}: {item['name']!r} has {ranks} rank(s), maximum {cap}", "clamp the ranks")
    declared = e.get("declared_ranks")
    if isinstance(declared, int) and declared > ranks and min(declared, cap) == ranks:
        ranks = declared          # legacy ranks above the maximum: keep what the author declared (clamped on read)
    return sel, ranks


def _readback_name(bm, tree: dict, item: dict, sel, ranks: int, used: set, where: str) -> str:
    """The element name to write so that the loader's matcher reads back the same element and selection."""
    text = None
    for cand in dict.fromkeys([_short(item["name"]), item["name"], item["internal"]]):
        got, got_sel, _ = bm.match_element(tree, {"name": cand, "choice": sel, "ranks": ranks, "tier": item["tier"]}, set(used))
        if got is item and ((got_sel or {}).get("name") == sel):
            text = cand
            break
    if text is None:
        raise _fail(f"{where}: {item['name']!r}{' / ' + sel if sel else ''} would not read back as the same element",
                    "pick a different element or selection name")
    return text


def _tree_rows(bm, tree, tree_name: str, entries: list, where: str) -> list:
    """Rows ``(tier, order, text_name, selection, ranks)`` of one tree block; the tree is None when unknown to the cache."""
    rows = []
    if tree is None:
        for i, e in enumerate(entries):
            rows.append(_unresolved_row(i, e))
        return rows
    used: set = set()
    for tier, i, e, item in _stage_entries(tree, tree_name, entries, where):
        if item is None:
            rows.append(_unresolved_row(i, e))
            continue
        sel, ranks = _checked_selection_ranks(item, e, where)
        text = _readback_name(bm, tree, item, sel, ranks, used, where)
        used.add(item["internal"])
        rows.append((item["tier"], i, text, sel, ranks))
    return rows


def _tree_lines(tree_name: str, rows: list, where: str) -> tuple[list[str], list]:
    """``(lines, intended)`` of a tree block from its rows."""
    lines = [f"[{tree_name}]"]
    intended = []
    by_tier: dict = {}
    for tier, _, text, sel, ranks in rows:
        for ch in (text, sel or ""):
            if any(c in ch for c in "{}\r\n"):
                raise _fail(f"{where}: name {ch!r}", "remove braces and line breaks")
        piece = "{" + text + "}" + ("{" + sel + "}" if sel else "") + f"({ranks})"
        by_tier.setdefault(tier, []).append(piece)
        intended.append((text, sel, ranks, tier))
    for tier in sorted(by_tier, key=lambda t: -1 if t is None else t):
        label = _tier_label(tier)
        pieces = by_tier[tier]
        head = "" if label is None else ((("Cores" if len(pieces) > 1 else "Core") if tier == 0 else label) + ": ")
        lines.append(head + ", ".join(pieces))
    return lines, intended


def _tree_block(tree_name: str, entries: list, data, where: str) -> list[str]:
    """Lines of one ``[Tree]`` block; every element name is verified against the loader's matcher."""
    bm = _bm()
    parse_tree_text = bm._ddodata().parse_tree_text     # puts the repo root on sys.path
    tree = data.trees.get(tree_name)
    rows = _tree_rows(bm, tree, tree_name, entries, where)
    lines, intended = _tree_lines(tree_name, rows, where)
    # independent parse of the lines we are about to write (ddodata's reader, which the checker uses)
    blocks = parse_tree_text("\n".join(lines))
    if len(blocks) != 1:
        raise _fail(f"{where}: tree block [{tree_name}] does not parse", "check the tree name")
    got = [(e["name"], e["choice"], e["ranks"], e["tier"]) for e in blocks[0]["entries"]]
    want = [(t, s, r, tr) for t, s, r, tr in intended]
    if sorted(map(str, got)) != sorted(map(str, want)):
        raise _fail(f"{where}: [{tree_name}] does not parse back as written", "check names for brackets or parentheses")
    return lines


def _tree_section(entries: list, data, where: str, expect_kinds: tuple) -> list[str]:
    """``[Tree]`` blocks for the entries of one Build list, in order of first appearance of each tree."""
    groups: dict = {}
    for e in entries or ():
        tree = e.get("tree")
        if not tree:
            raise _fail(f"{where}: an entry has no tree", "set entry['tree']")
        groups.setdefault(tree, []).append(e)
    lines: list[str] = []
    for tree_name, es in groups.items():
        tree = data.trees.get(tree_name)
        if tree is not None and tree.get("kind") not in expect_kinds:
            raise _fail(f"{where}: tree {tree_name!r} is a {tree.get('kind')} tree", f"move it to the {tree.get('kind')} list")
        if re.search(r"[\[\]\r\n]", tree_name):
            raise _fail(f"{where}: tree name {tree_name!r}", "remove brackets and line breaks")
        lines += _tree_block(tree_name, es, data, where)
    return lines


# --------------------------------------------------------------------------- provenance

def _fmt(value) -> str:
    if isinstance(value, (set, frozenset)):
        return "{" + ", ".join(sorted(map(str, value))) + "}"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {_fmt(v)}" for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_fmt(v) for v in value) + "]"
    if isinstance(value, float):
        return f"{value:.4g}"
    return "None" if value is None else _clean(value)


def _as_dict(obj) -> dict:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "to_dict"):
        with contextlib.suppress(Exception):
            return dict(obj.to_dict())
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: getattr(obj, f.name) for f in dataclasses.fields(obj)}
    return dict(vars(obj))


def _record_line(rec) -> str:
    d = _as_dict(rec)
    keys = ("component", "subject", "origin", "op")
    parts = [f"{k}={_fmt(d.get(k))}" for k in keys if d.get(k) not in (None, "")]
    for key in ("parents", "evidence", "evidence_basis"):
        if d.get(key):
            parts.append(f"{key}={_fmt(d[key])}")
    if d.get("detail"):
        parts.append(f"detail={_fmt(d['detail'])}")
    if d.get("ablation"):
        parts.append(f"ablation={_fmt(d['ablation'])}")
    return "  " + "; ".join(parts)


def provenance_block(records, intent=None, access=None) -> str:
    """Lines of the ``## Notes`` section (every line starts with ``- ``, so no reader mistakes one for a header).

    ``records`` = list of provenance records (dicts or ``moves.Prov``-like objects) or a dict with ``records`` and optional
    ``origin_share``, ``seed_id``, ``seed_name``, ``requires`` (past lives, tomes and destiny points the build needs: a dict with a
    ``line``), ``limitations``. No timestamp: the output is a pure function of its inputs.
    """
    meta = records if isinstance(records, dict) else {"records": records}
    out = [f"- Written by ddoengine.export v{EXPORT_VERSION}. Evidence levels: E exact, M modelled, C calibrated, D default."]
    if intent is not None:
        out.append("- Intent: " + "; ".join(f"{k}={_fmt(v)}" for k, v in sorted(_as_dict(intent).items())))
    if access is not None:
        out.append("- Access: " + "; ".join(f"{k}={_fmt(v)}" for k, v in sorted(_as_dict(access).items())))
    if meta.get("seed_id"):
        out.append(f"- Seed: {_clean(meta['seed_id'])}" + (f" ({_clean(meta['seed_name'])})" if meta.get("seed_name") else ""))
    req = meta.get("requires")
    if isinstance(req, dict) and req.get("line"):
        out.append(f"- Requires: {_clean(req['line'])}")
        if req.get("note"):
            out.append(f"- Requires (note): {_clean(req['note'])}")
        for extra in req.get("extras") or ():
            out.append(f"- Requires (extra): {_clean(extra)}")
    if meta.get("origin_share"):
        out.append("- Origin share: " + _fmt(meta["origin_share"]))
    recs = list(meta.get("records") or ())
    if recs:
        out.append("- Provenance (one record per component):")
        out += ["-" + _record_line(r) for r in recs]
    for lim in meta.get("limitations") or ():
        out.append(f"- Limitation: {_clean(lim)}")
    return "\n".join(out)


LIMITATIONS = (
    "leveling_order_not_generated: legality is judged on the final state at level 36 plus the feat timeline; "
    "no order of action point purchases is given (GENERATOR-DESIGN L1).",
)


LEVELING_LIMITATION = ("leveling_order_derived: the leveling plan below is derived by rule (nested purchase order), not searched (D); "
                       "report-only at trust rung T0, no monster or timing reference (round 6, design leveling-qol.md).")
NOTES_MAX_LINES = 40            # [D] design 5.4: the leveling block of ``## Notes`` is at most 40 lines, 2026-11-07


def _plan_line(row: dict) -> str:
    """``L4: Cleric | feat X | AP: Tree/Item r1, ... | Cannith 4`` (design 5.4)."""
    parts = [f"L{row['level']}: {row['class']}"]
    feats = [f.get("name") for f in row.get("feats") or [] if f.get("name")]
    if feats:
        parts.append("feat " + ", ".join(feats))
    if row.get("ability_raise"):
        parts.append(f"raise {row['ability_raise']}")
    ap = row.get("ap") or []
    if ap:
        agg = {}
        for a in ap:
            k = f"{a.get('tree')}/{a.get('selection') or a.get('element')}"
            agg[k] = max(agg.get(k, 0), int(a.get("rank") or 1))
        parts.append("AP: " + ", ".join(f"{k} r{v}" for k, v in agg.items()))
    g = (row.get("gear") or {})
    if g.get("cannith_crafting_level"):
        parts.append(f"Cannith {g['cannith_crafting_level']}")
    return " | ".join(parts)


def leveling_notes(result: dict, plan: list | None = None, *, max_lines: int = NOTES_MAX_LINES) -> list:
    """Lines (without the leading ``- ``) of the leveling block of ``## Notes``: one summary line per band, dead zones, ``online_level``,
    milestones, flags, then the compact derived plan. At most ``max_lines`` lines (LQ-14); the sidecar holds the rest. Parse-neutral (Notes)."""
    sp = result.get("spec") or {}
    out = [f"Leveling (report only, trust rung {result.get('trust_rung')}; spec {sp.get('profile')} [{result.get('spec_key')}]; life "
           f"{(result.get('cell') or {}).get('life')}; gear {result.get('gear_policy')}; flags {', '.join(result.get('flags') or [])})"]
    for b in result.get("bands") or []:
        t = (b.get("target") or {})
        out.append(f"Leveling band {b['lo']}-{b['hi']} target {t.get('name')}: mean Comfort lo {b.get('mean_lo')}, min {b.get('min_lo')}, "
                   f"{'pass' if b.get('pass') else 'fail'} ({b.get('reason') or 'ok'}); online level {b.get('online_level')}; weakest {result.get('weakest_dimension')}")
        for z in (b.get("dead_zones") or [])[:2]:
            out.append(f"Leveling dead zone {z['lo']}-{z['hi']} (weakest {z.get('weakest_dimension')}, ends with {', '.join(z.get('ends_with') or []) or 'n/a'})")
    ms = result.get("milestones") or {}
    def milestone_level(kv):
        return (kv[1] or {}).get("level", 99) if isinstance(kv[1], dict) else 99

    seen = [f"{k.replace('first_', '').replace('_', ' ')} L{m['level']}" for k, m in sorted(ms.items(), key=milestone_level)
            if isinstance(m, dict) and m.get("level") and k.startswith("first_")][:6]
    if seen:
        out.append("Leveling milestones (evidence D unless stated): " + "; ".join(seen))
    out.append("Leveling plan: suggested order, derived by rule, not searched (D); full plan in the .leveling.json sidecar")
    room = max_lines - len(out) - 1
    rows = [_plan_line(r) for r in (plan or [])]
    if len(rows) > room:
        out += rows[:max(0, room - 1)]
        out.append(f"... {len(rows) - max(0, room - 1)} more levels in the sidecar")
    else:
        out += rows
    return out[:max_lines]


# --------------------------------------------------------------------------- skills grid and source id (outside the loader)

def _num(x) -> str:
    return str(int(x)) if float(x) == int(x) else repr(float(x))


def _skills_lines(grid) -> list[str]:
    """``Skill: p1, p2, ...`` lines (points per heroic level) of ``Build.raw["skills_grid"]``.

    ``stats.compute`` reads the grid from ``Build.raw``; both ``buildmodel.load_buildtxt`` (since 2026-12-06, ``buildmodel.txt_skills``) and
    ``load_exported`` read the section back. Without it the skills (and the spell powers that depend on them) come out different.
    """
    if not isinstance(grid, dict):
        return []
    out = []
    for skill, points in grid.items():
        if re.search(r"[:\r\n]", str(skill)):
            raise _fail(f"skill name {skill!r}", "remove ':' and line breaks")
        try:
            out.append(f"{_clean(skill)}: " + ", ".join(_num(p) for p in (points or ())))
        except (TypeError, ValueError):
            raise _fail(f"skills_grid[{skill!r}] = {points!r}", "use a list of numbers (points per level)") from None
    return out


def read_skills(text: str) -> dict | None:
    """Skills grid of the ``## Skills`` section of an exported text (``None`` when the section is absent); the parser is ``buildmodel.txt_skills``."""
    bm = _bm()
    return bm.txt_skills(bm.split_buildtxt(text)[1].get("skills"))


def read_source_id(text: str) -> str | None:
    """Value of the ``Id:`` header of an exported text (header lines only), or ``None``."""
    for line in text.splitlines():
        if re.match(r"^\s*##", line):
            break
        m = re.match(r"^\s*Id\s*:\s*(\S.*?)\s*$", line)
        if m:
            return m.group(1)
    return None


def _read_header(text: str, label: str) -> str | None:
    """Value of the ``<label>:`` header line of an exported text (header lines only), or ``None``."""
    for line in text.splitlines():
        if re.match(r"^\s*##", line):
            break
        m = re.match(rf"^\s*{re.escape(label)}\s*:\s*(\S.*?)\s*$", line, re.I)
        if m:
            return m.group(1)
    return None


def _skill_tomes_of(raw) -> dict:
    """Non-zero ``raw["skill_tomes"]`` of a build as ``{skill: int}`` (the imported inherent skill tomes)."""
    tomes = (raw or {}).get("skill_tomes")
    if not isinstance(tomes, dict):
        return {}
    return {str(k): int(v) for k, v in tomes.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and int(v)}


def _selected_gear_set(build, gear_text) -> str | None:
    """Name of the imported gear set that ``stats`` applies, when the gear text really holds a ``[name]`` block for it."""
    chosen = (build.raw or {}).get("gear_set")
    if isinstance(chosen, str) and chosen and any(ln.strip() == f"[{chosen}]" for ln in str(gear_text or "").splitlines()):
        return chosen
    return None


def load_exported(text, data=None):
    """``buildmodel.load_buildtxt`` plus what the loader leaves out: ``raw["skills_grid"]``, ``raw["id"]``, ``raw["skill_tomes"]`` and ``raw["gear_set"]``.

    Use it (not ``load_buildtxt``) to re-evaluate an exported file; stats then equal those of the exported build.
    """
    path = Path(str(text)) if "\n" not in str(text) and len(str(text)) < 400 else None
    body = path.read_text(encoding="utf-8") if path is not None and path.is_file() else str(text)
    build = _bm().load_buildtxt(body, data)
    grid, bid = read_skills(body), read_source_id(body)
    if grid is not None:
        build.raw["skills_grid"] = grid
    if bid:
        build.raw["id"] = bid
    tomes = _read_header(body, "Skill tomes")
    if tomes:
        build.raw["skill_tomes"] = {m.group(1).strip(): int(m.group(2)) for m in re.finditer(r"([^,]+?)\s+(-?\d+)\s*(?:,|$)", tomes)}
    chosen = _read_header(body, "Gear set")
    if chosen:
        build.raw["gear_set"] = chosen
    counters = _read_header(body, "Counter feats")
    if counters:                       # the level-0 counter feats of the exported build, rebuilt as the .DDOBuild importer made them (engine loop 127)
        back = [{"level": 0, "name": m.group(1).strip(), "slot": "Special", "class": None, "special": True}
                for m in re.finditer(r"([^,]+?)\s+(\d+)\s*(?:,|$)", counters) if m.group(1).strip() in COUNTER_FEATS for _ in range(int(m.group(2)))]
        build.feats = back + list(build.feats)
    return build


# --------------------------------------------------------------------------- to_buildtxt

def _check_gear_text(text: str) -> None:
    for ln in text.splitlines():
        if re.match(r"^\s*##", ln):
            raise _fail(f"gear line {ln.strip()[:40]!r} starts with '##' and would open a section", "remove or reword the line")


def to_buildtxt(build, *, gear=None, provenance=None, intent=None, access=None, notes=None, data=None,
                verify: bool = False) -> str:
    """Build -> build.txt text (see the module docstring for the grammar and section order).

    ``gear``: ``GearPlan`` or text that replaces ``build.gear_text``. ``provenance`` / ``intent`` / ``access`` / ``notes`` go to
    ``## Notes`` only. ``access`` also completes tomes and AP counters the build leaves undeclared. ``verify=True`` re-reads the
    text with the loader and raises ``ExportError`` unless it matches the build (structure, not stats).
    Raises ``ExportError`` for anything that cannot be written or would not read back.
    """
    data = _data(data)
    header, header_notes = _header_lines(build, access, data)
    gear_text = to_gear_text(gear if gear is not None else build.gear_text)
    _check_gear_text(gear_text)
    skill_tomes = _skill_tomes_of(build.raw)
    for skill in skill_tomes:
        if re.search(r"[,\r\n]", skill) or skill != skill.strip() or not skill:
            raise _fail(f"skill tome name {skill!r}", "remove commas and line breaks from the skill name")
    if skill_tomes:
        header.append("Skill tomes: " + ", ".join(f"{k} {v}" for k, v in skill_tomes.items()))
    chosen_set = _selected_gear_set(build, gear_text)
    if chosen_set:
        header.append(f"Gear set: {chosen_set}")

    feat_lines = _feat_lines(build, data)
    enh = _tree_section(build.enhancements, data, "enhancements", ("class", "racial", "universal"))
    des = _tree_section(build.destinies, data, "destinies", ("destiny",))
    rea = _tree_section(build.reaper, data, "reaper", ("reaper",))

    note_lines = [provenance_block(provenance if provenance is not None else [], intent, access)]
    if build.source != "buildtxt":       # the author's own notes of an imported build; a build.txt's notes already hold the exporter block
        src_notes = [ln.strip() for ln in str((build.raw or {}).get("notes") or "").replace("\r\n", "\n").split("\n") if ln.strip()]
        note_lines = [f"- {_clean(ln)}" for ln in src_notes] + note_lines
    note_lines += [f"- {n}" for n in header_notes]
    leveled = getattr(intent, "leveling", None) is not None
    note_lines += [f"- Limitation: {lim}" for lim in ((LEVELING_LIMITATION,) if leveled else LIMITATIONS)]
    if not build.reaper:
        note_lines.append("- Reaper: no Reaper trees in this build; survival under P_reaper uses the scenario template [D].")
    if any(e.get("unresolved") for e in list(build.feats) + list(build.enhancements) + list(build.destinies)):
        note_lines.append("- Unresolved: some feats or elements are not in the current data and are written as the author named them.")
    if notes:
        note_lines += [f"- {_clean(n)}" for n in ([notes] if isinstance(notes, str) else notes)]

    out = list(header)
    bid = (build.raw or {}).get("id")
    if bid:
        out.append(f"Id: {_clean(bid)}")
    out += ["", "## Notes", *note_lines]
    skills = _skills_lines((build.raw or {}).get("skills_grid"))
    if skills or isinstance((build.raw or {}).get("skills_grid"), dict):    # an empty known grid is written as an empty section (0 ranks, not the assumed maximum)
        out += ["", "## Skills", *skills]
    if gear_text:
        out += ["", "## Gear", gear_text]
    if rea:
        out += ["", "## Reaper", *rea]
    raw = build.raw or {}
    for title, key in (("Spells", "spells_text"), ("Rotation", "rotation_text")):    # the author's spell list and rotation: spells.known_spells / build_rotation read them
        body = "\n".join(ln.rstrip() for ln in str(raw.get(key) or "").replace("\r\n", "\n").split("\n")).strip()
        if body:
            for ln in body.split("\n"):
                if re.match(r"^\s*##", ln):
                    raise _fail(f"{title.lower()} line {ln.strip()[:40]!r} starts with '##' and would open a section", "remove or reword the line")
            out += ["", f"## {title}", body]
    out += ["", "## Feats", *feat_lines, "", "## Enhancements", *enh, "", "## Destinies", *des]
    text = "\n".join(out).rstrip("\n") + "\n"
    if verify:
        diffs = structural_diffs(build, load_exported(text, data))
        if diffs:
            raise _fail("exported text does not read back as the build: " + "; ".join(d["field"] for d in diffs[:6]),
                        "see ExportError.args / roundtrip_report for the fields")
    return text


def write_buildtxt(path, build, *, verify: bool = True, **kw) -> Path:
    """Write ``to_buildtxt(build, **kw)`` to ``path`` (utf-8, ``\\n``, parent folders created); verified by default."""
    text = to_buildtxt(build, verify=verify, **kw)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


# --------------------------------------------------------------------------- round trip

def _norm_slot(slot):
    s = _clean(slot)
    return None if not s or re.search(r"[()]", s) else s


def _tree_multiset(entries) -> Counter:
    return Counter((e.get("tree"), e.get("item"), e.get("selection"), e.get("ranks")) for e in entries or ())


def _ap_decl(build) -> dict:
    t = build.tomes or {}
    return {k: t.get(k) for k in ("racial_ap", "racial_ap_total", "universal_ap", "destiny_points")}


def _signature(build) -> dict:
    """The fields the round trip must preserve (design section 5)."""
    t = build.tomes or {}
    feats = list(build.feats)
    raw = build.raw or {}
    return {
        "race": build.race, "alignment": build.alignment, "level": build.level,
        "classes_by_level": list(build.classes_by_level), "class_levels": dict(build.class_levels),
        "point_buy": build.point_buy, "base_stats": dict(build.base_stats) if build.base_stats else None,
        "ability_level_ups": {int(k): v for k, v in (build.ability_level_ups or {}).items()},
        "tomes": {a: t[a] for a in ABILITIES if a in t},
        "declared_ap": _ap_decl(build),
        "guild": (raw.get("guild_level"), raw.get("apply_guild_buffs")),
        "racial_ap_total": _bm().racial_ap_total(build),
        "past_lives": {c: dict(build.past_lives.get(c) or {}) for c in PAST_LIFE_ORDER},
        "feats": Counter((f.get("level"), f.get("name")) for f in feats),
        "feat_slots": Counter((f.get("level"), f.get("name"), _norm_slot(f.get("slot"))) for f in feats),
        "enhancements": _tree_multiset(build.enhancements), "destinies": _tree_multiset(build.destinies),
        "reaper": _tree_multiset(build.reaper),
        "gear": _canonical_text(build.gear_text), "gear_set": _selected_gear_set(build, build.gear_text),
        "skill_tomes": _skill_tomes_of(build.raw) or None, "stances": [_clean(s) for s in build.stances or ()],
        "spells_text": _canonical_text((build.raw or {}).get("spells_text")) or None,
        "rotation_text": _canonical_text((build.raw or {}).get("rotation_text")) or None,
        "skills_grid": g if isinstance(g := (build.raw or {}).get("skills_grid"), dict) else None, "source_id": str((build.raw or {}).get("id") or "") or None,
        "name": _clean(build.name) or "build", "url": build.url or None, "date": build.date or None,
        "game_update": build.game_update or None,
    }


def structural_diffs(a, b) -> list[dict]:
    """Differences ``[{field, original, reloaded}]`` between two Builds on the round-trip fields (empty list = identical)."""
    sa, sb = _signature(a), _signature(b)
    out = []
    for key in sa:
        if sa[key] != sb[key]:
            va, vb = sa[key], sb[key]
            if isinstance(va, Counter):
                va, vb = dict((va - vb)), dict((vb - va))      # only what is missing on each side
            out.append({"field": key, "original": va, "reloaded": vb})
    return out


def _flatten(prefix, value, out):
    if isinstance(value, dict):
        for k, v in value.items():
            _flatten(f"{prefix}.{k}" if prefix else str(k), v, out)
    elif isinstance(value, bool) or not isinstance(value, (int, float)):
        out[prefix] = value
    else:
        out[prefix] = float(value)


def stat_diffs(sheet_a: dict, sheet_b: dict, tol: float = REL_TOL) -> tuple[list[dict], float]:
    """(differing keys of ``values``, max relative difference) between two StatSheets."""
    fa, fb = {}, {}
    _flatten("", sheet_a.get("values", {}), fa)
    _flatten("", sheet_b.get("values", {}), fb)
    diffs, worst = [], 0.0
    for key in sorted(set(fa) | set(fb)):
        x, y = fa.get(key), fb.get(key)
        if isinstance(x, float) and isinstance(y, float):
            rel = abs(x - y) / max(abs(x), abs(y), 1e-300) if x != y else 0.0
            worst = max(worst, rel)
            if rel > tol:
                diffs.append({"key": key, "original": x, "reloaded": y, "rel": rel})
        elif x != y:
            diffs.append({"key": key, "original": x, "reloaded": y, "rel": None})
    return diffs, worst


def roundtrip_report(build, data=None, *, scenario: str = "P0", with_stats: bool = True) -> dict:
    """Export ``build``, reload it and compare. ``{"identical", "diffs", "stats_equal", "max_rel_diff", ...}``.

    ``diffs`` = structural differences (see ``structural_diffs``); ``stat_diffs`` = differing ``values`` keys of
    ``stats.compute`` under ``scenario`` (default P0), compared within 1e-9 relative. ``identical`` = no structural
    difference, equal stats and no ``embedded_items_lost`` (names of .DDOBuild items absent from the cache, which the text cannot carry).
    An ``ExportError`` is reported in ``error`` instead of raised.
    """
    data = _data(data)
    rep = {"identical": False, "diffs": [], "stats_equal": None, "max_rel_diff": None, "stat_diffs": [], "error": None,
           "fingerprint_equal": None, "embedded_items_lost": []}
    try:
        text = to_buildtxt(build, data=data)
    except ExportError as exc:
        rep["error"] = str(exc)
        return rep
    back = load_exported(text, data)
    rep["text"] = text
    cached = getattr(data, "items", None) or {}
    rep["embedded_items_lost"] = sorted(n for n in ((build.raw or {}).get("embedded_items") or {}) if n not in cached)
    rep["diffs"] = structural_diffs(build, back)
    rep["reload_warnings"] = list(back.warnings)
    try:                                           # fingerprint of the sibling module, when it exists
        from . import objectives
        rep["fingerprint_equal"] = objectives.fingerprint(build) == objectives.fingerprint(back)
    except Exception:                              # noqa: BLE001 (module missing or not ready: not part of this contract)
        rep["fingerprint_equal"] = None
    if with_stats:
        from . import scenario as scenario_mod, stats

        def _sheet(bd):         # the guild settings of an imported .DDOBuild count (same rule as ddobuild_import.file_scenario; engine loop 127)
            raw = bd.raw or {}
            kw = {"guild_level": int(raw["guild_level"]) if raw["apply_guild_buffs"] else 0} \
                if raw.get("guild_level") is not None and raw.get("apply_guild_buffs") is not None else {}
            return stats.compute(bd, scenario_mod.get(scenario, **kw))
        sheet_a, sheet_b = _sheet(build), _sheet(back)
        rep["stat_diffs"], rep["max_rel_diff"] = stat_diffs(sheet_a, sheet_b)
        rep["stats_equal"] = not rep["stat_diffs"]
    rep["identical"] = not rep["diffs"] and not rep["embedded_items_lost"] and bool(rep["stats_equal"] if with_stats else True)
    return rep


# --------------------------------------------------------------------------- ddodata check (independent legality checker)

def _structural_errors(report: str, data=None) -> list[str]:
    """Errors for a file the legacy checker could not read at all: it prints a header and an empty report instead of failing, so
    ``Race: Nope / Classes: garbage`` came back with zero errors (finding F11h). Derived from its own header line."""
    m = re.search(r"^Race : (.*?) \| Alignement : (.*?) \| Split : (\{.*\})\s*$", report, re.M)
    if m is None:
        return ["the legacy checker's report header was not recognised (its output format changed?)"]
    race, _al, split = (g.strip() for g in m.groups())
    out = []
    if not race or race == "None":
        out.append("no race was read")
    else:
        races = getattr(_data(data), "races", None)
        if races and race.lower() not in {str(k).lower() for k in races}:
            out.append(f"unknown race {race!r}")
    if split in ("{}", ""):
        out.append("no class split was read (the Classes line is missing or unreadable)")
    if "(aucun arbre lu)" in report:
        out.append("no enhancement or destiny tree was read")
    return [f"structure: {e}" for e in out]


def ddodata_check(path, *, racial_ap=None, universal_ap=None, data=None) -> dict:
    """Run ``ddodata.cmd_check`` on a build.txt in this process (same code as ``python ddodata.py check``).

    Returns ``{"errors": [...], "warnings": [...], "notes": [...]}`` parsed from its report. A file whose race, class split or trees
    the checker could not read at all gets ``structure: ...`` errors of its own (the checker itself reports nothing for it).
    """
    buildmodel = _bm()
    buildmodel._ddodata()
    import ddodata
    buf = io.StringIO()
    args = argparse_ns(build=str(path), racial_ap=racial_ap, universal_ap=universal_ap)
    try:
        with contextlib.redirect_stdout(buf):
            ddodata.cmd_check(args)
    except SystemExit as exc:
        return {"errors": [f"ddodata exited: {exc}"], "warnings": [], "notes": []}
    out = {"errors": [], "warnings": [], "notes": []}
    key = None
    out["errors"] += _structural_errors(buf.getvalue(), data)
    for line in buf.getvalue().splitlines():
        m = re.match(r"^## (Erreurs|Avertissements|Notes) \(\d+\)", line)
        if m:
            key = {"Erreurs": "errors", "Avertissements": "warnings", "Notes": "notes"}[m.group(1)]
            continue
        if key and line.startswith("  ") and line.strip() and not line.startswith("Non recompt"):
            out[key].append(line.strip().lstrip("❌⚠️ℹ️ ").strip())
    return out


def argparse_ns(**kw):
    """Namespace as ``ddodata.py check`` builds it."""
    return argparse.Namespace(**kw)


def classify_diff(diff: dict) -> str:
    """Short cause for a structural difference (used by the CLI report)."""
    f = diff["field"]
    if f in ("feats", "feat_slots"):
        return "feat not read back (name or level)" if f == "feats" else "feat slot label"
    if f in ("enhancements", "destinies", "reaper"):
        return "tree element not read back"
    if f in ("declared_ap", "racial_ap_total", "tomes"):
        return "tomes / AP declaration"
    return f


def roundtrip_kb(limit: int | None = None, *, ddodata: bool = False, data=None, builds_dir=None, access_envelope: bool = False,
                 log=None) -> dict:
    """Round trip of every KB build (the KB build files (*.json)): identical-stats share, diffs, ddodata error distribution."""
    bm = _bm()
    data = _data(data)
    files = sorted((Path(builds_dir) if builds_dir else bm.BUILDS_DIR).glob("*.json"))[:limit]
    rows = []
    with tempfile.TemporaryDirectory(prefix="ddo-export-") as tmp:
        for f in files:
            build = bm.load(str(f), data)
            rep = roundtrip_report(build, data)
            row = {"id": f.stem[:8], "identical": rep["identical"], "stats_equal": rep["stats_equal"],
                   "max_rel_diff": rep["max_rel_diff"], "error": rep["error"], "diffs": rep["diffs"],
                   "stat_diffs": rep["stat_diffs"][:8], "n_stat_diffs": len(rep["stat_diffs"]),
                   "fingerprint_equal": rep["fingerprint_equal"]}
            if ddodata and rep.get("text"):
                p = Path(tmp) / f"{f.stem[:8]}.build.txt"
                p.write_bytes(rep["text"].encode("utf-8"))
                chk = ddodata_check(p)
                row["ddodata"] = {"errors": chk["errors"], "n_errors": len(chk["errors"]), "n_warnings": len(chk["warnings"])}
                try:                      # same file under the permissive endgame declarations (design D10)
                    pe = Path(tmp) / f"{f.stem[:8]}.envelope.build.txt"
                    pe.write_bytes(to_buildtxt(build, data=data, access=_ENVELOPE).encode("utf-8"))
                    che = ddodata_check(pe)
                    row["ddodata_envelope"] = {"errors": che["errors"], "n_errors": len(che["errors"])}
                except ExportError as exc:
                    row["ddodata_envelope"] = {"errors": [str(exc)], "n_errors": None}
                base = ddodata_check(f.stem[:8])          # ddodata's own reading of the ddobuildhub record (no export)
                row["ddodata_hub"] = {"errors": base["errors"], "n_errors": len(base["errors"])}
            rows.append(row)
            if log:
                log(row)
    n = len(rows)
    ident = sum(r["identical"] for r in rows)
    summary = {"n": n, "identical": ident, "identical_share": ident / n if n else None,
               "stats_equal": sum(bool(r["stats_equal"]) for r in rows),
               "structural_diff_builds": sum(bool(r["diffs"]) for r in rows),
               "errors": sum(bool(r["error"]) for r in rows), "rows": rows}
    if ddodata:
        for key in ("ddodata", "ddodata_envelope", "ddodata_hub"):
            summary[key + "_error_histogram"] = dict(sorted(Counter(r[key]["n_errors"] for r in rows if key in r).items(),
                                                            key=lambda kv: (kv[0] is None, kv[0] or 0)))
        summary["ddodata_export_vs_hub"] = {
            "same_count": sum(r["ddodata"]["n_errors"] == r["ddodata_hub"]["n_errors"] for r in rows if "ddodata" in r),
            "export_more": [r["id"] for r in rows if "ddodata" in r and r["ddodata"]["n_errors"] > r["ddodata_hub"]["n_errors"]],
            "export_fewer": [r["id"] for r in rows if "ddodata" in r and r["ddodata"]["n_errors"] < r["ddodata_hub"]["n_errors"]]}
    return summary


class _Envelope:
    """Declarations of the permissive endgame envelope (design D10: tomes +8, racial AP 3, universal AP 4, destiny bonus 15)."""
    tomes = {a: 8 for a in ABILITIES}
    racial_ap_tomes, universal_ap_tomes, destiny_bonus = 3, 4, 15
    past_lives = None


_ENVELOPE = _Envelope()


# --------------------------------------------------------------------------- CLI

def _print_summary(summary: dict, out=None) -> None:
    out = out or sys.stdout
    n = summary["n"]
    print(f"round trip, scenario P0: {summary['identical']}/{n} builds identical "
          f"({100 * summary['identical_share']:.1f} %); stats equal on {summary['stats_equal']}/{n}; "
          f"structural diffs on {summary['structural_diff_builds']}; export errors {summary['errors']}", file=out)
    for r in summary["rows"]:
        if r["identical"]:
            continue
        causes = sorted({classify_diff(d) for d in r["diffs"]}) or (["export error"] if r["error"] else ["stats differ"])
        print(f"  {r['id']}: {', '.join(causes)}; max rel diff {r['max_rel_diff']}; {r['n_stat_diffs']} stat key(s)", file=out)
        for d in r["diffs"]:
            print(f"      {d['field']}: original {str(d['original'])[:160]} | reloaded {str(d['reloaded'])[:160]}", file=out)
        if r["error"]:
            print(f"      error: {r['error'][:300]}", file=out)
        for d in r["stat_diffs"][:4]:
            print(f"      stat {d['key']}: {d['original']} -> {d['reloaded']}", file=out)
    for key, label in (("ddodata", "exported file, declarations as the build has them"),
                       ("ddodata_envelope", "exported file, permissive endgame declarations (access envelope)"),
                       ("ddodata_hub", "baseline: ddodata reading the ddobuildhub record directly, no export")):
        if key + "_error_histogram" in summary:
            print(f"ddodata.py check errors, {label} (errors: files): "
                  + ", ".join(f"{k}: {v}" for k, v in summary[key + "_error_histogram"].items()), file=out)
    if "ddodata_export_vs_hub" in summary:
        c = summary["ddodata_export_vs_hub"]
        print(f"export vs baseline error count: same on {c['same_count']}/{n}; export has more on {c['export_more']}; "
              f"fewer on {c['export_fewer']}", file=out)


def main(argv=None) -> int:
    """CLI: ``--roundtrip-kb [--limit N] [--ddodata] [--envelope] [--json FILE]`` or ``<ref> [-o FILE]``."""
    ap = argparse.ArgumentParser(prog="python -m ddoengine.export", description="Build -> build.txt")
    ap.add_argument("ref", nargs="?", help="build id, json path or build.txt to export")
    ap.add_argument("-o", "--out", help="output file (default: stdout)")
    ap.add_argument("--roundtrip-kb", action="store_true", help="round trip every KB build")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--ddodata", action="store_true", help="also run ddodata check on each exported file")
    ap.add_argument("--envelope", action="store_true", help="with --ddodata: declare the permissive endgame envelope")
    ap.add_argument("--json", help="write the full round-trip summary here")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.roundtrip_kb:
        summary = roundtrip_kb(args.limit, ddodata=args.ddodata, access_envelope=args.envelope)
        _print_summary(summary)
        if args.json:
            Path(args.json).write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
        return 0 if summary["identical"] == summary["n"] else 1
    if not args.ref:
        ap.error("give a build reference or --roundtrip-kb")
    try:
        build = _bm().load(args.ref)
        text = to_buildtxt(build, verify=True)
    except ExportError as exc:
        print(f"ExportError: {exc}", file=sys.stderr)
        return 2
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
