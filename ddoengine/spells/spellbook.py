"""What a build can cast and what a cast costs: owned names, known/owned spells, archetypes, zone/AoE tests, SP cost, cooldown,
target-conditional spells and the documented rotations (resolve_rotation, apply_rotation). Depends on tables.
"""
from __future__ import annotations

import json
import re
import sys
from contextlib import contextmanager
from .tables import DATA, _CACHE, compendium, compendium_cooldown, rules, tables


#: [D] engine loop 91, 2026-12-16: memo of :func:`_owned_names` for the length of one outermost ``spell_rotation`` call (None outside one; mutated, never rebound). A rotation reads the owned names
#: about twelve times per window (options, Eldritch Blast, mantles, procs) and prices up to four windows plus the interval variants of one build: the scan of its enhancements, destinies and
#: Reaper rows is done once per build object (a hit returns a private copy; the build is not edited while a rotation runs).
_NAMES_MEMO: dict = {"d": None}


@contextmanager
def names_scope():
    """Opens the :func:`_owned_names` memo for one outermost ``spell_rotation`` call; a nested call shares the outer memo."""
    outer = _NAMES_MEMO["d"]
    if outer is None:
        _NAMES_MEMO["d"] = {}
    try:
        yield
    finally:
        if outer is None:
            _NAMES_MEMO["d"] = None


def _owned_names(build) -> set:
    """Names of the owned enhancements, destinies and Reaper rows (item, selection and 'Item / Selection'); a fresh set each call."""
    memo = _NAMES_MEMO["d"]
    if memo is None:
        return _scan_owned_names(build)
    hit = memo.get(id(build))
    if hit is None or hit[0] is not build:
        hit = memo[id(build)] = (build, frozenset(_scan_owned_names(build)))
    return set(hit[1])


def _owned_names_ro(build):
    """Read-only twin of :func:`_owned_names` (engine loop 92, no output change): inside a scope the memoised frozenset itself, not a copy, for the callers that only test
    membership or scan it (``_owns``); outside a scope a fresh set. The caller must not edit the result."""
    memo = _NAMES_MEMO["d"]
    if memo is None:
        return _scan_owned_names(build)
    hit = memo.get(id(build))
    if hit is None or hit[0] is not build:
        hit = memo[id(build)] = (build, frozenset(_scan_owned_names(build)))
    return hit[1]


def scope_memo(key: tuple, build, compute):
    """Value of ``compute()`` memoised for the length of the open ``names_scope`` under ``(key, id(build))`` (engine loop 92, no output change): a pure function of the build
    that every window of one rotation call asks again (the build is not edited while a rotation runs). Outside a scope ``compute()`` runs each time. The cached object is
    shared: callers copy what they edit."""
    memo = _NAMES_MEMO["d"]
    if memo is None:
        return compute()
    k = (key, id(build))
    hit = memo.get(k)
    if hit is None or hit[0] is not build:
        hit = memo[k] = (build, compute())
    return hit[1]


def _scan_owned_names(build) -> set:
    out = set()
    for e in list(getattr(build, "enhancements", []) or []) + list(getattr(build, "destinies", []) or []) + list(getattr(build, "reaper", []) or []):
        for k in (e.get("item"), e.get("selection")):
            if k:
                out.add(k)
        if e.get("item") and e.get("selection"):
            out.add(f"{e['item']} / {e['selection']}")          # exact 'Item / Selection' key (tree_mechanics.json ownership)
    return out


def _owns(names: set, frag: str) -> bool:
    return any(frag in x for x in names)


# --------------------------------------------------------------------------- ownership
_KNOWN = re.compile(r"\{([^{}]+)\}")


def known_spells(build) -> list | None:
    """Spells a build lists in its Builder export (``build.raw['spells_text']``, one ``{Name}`` per spell), or None when the build carries no list (design 2.4 Q7).
    Only the spells-known classes (Sorcerer, Bard, Wild Mage, Warlock, Favored Soul, Ranger ...) list a few spells per level; prepared casters list everything."""
    raw = getattr(build, "raw", None)
    txt = raw.get("spells_text") if isinstance(raw, dict) else None
    if not txt:
        return None
    txt = "\n".join(ln for ln in txt.splitlines() if not ln.lstrip().startswith("#"))      # '# ...' comment lines of a build file
    names = [m.strip() for m in _KNOWN.findall(txt)]
    if not names:                                                                       # brace-free list: one name per line or comma separated
        for ln in txt.splitlines():
            ln = re.sub(r"^\s*(?:<\s*\d\s*>|\d\s*\|)", "", ln)                            # '<N>' / 'N |' level markers
            names += [x.strip() for x in ln.split(",") if x.strip() and not x.strip().endswith(":")]
        # prose is not a list: every entry a short name (no sentence), and at least half of them spells of the tables [D thresholds]
        if names and (any(len(n.split()) > 6 or re.search(r"[.!?;>]", n) for n in names)
                      or sum(1 for n in names if canonical_spell(n)) * 2 < len(names)):
            return None
    return names or None


def known_spells_coverage(build, class_levels: dict | None = None) -> tuple:
    """(spell levels the list fills, highest spell level the class levels unlock) of a build's spell list. Levels come from the list's own markers
    (``<N>`` in a Builder export, ``N |`` in a build file); a list without markers counts as complete. The unlock table is rules.json
    unlock_spell_level (sorts-et-ki.md 1.1)."""
    raw = getattr(build, "raw", None)
    txt = raw.get("spells_text") if isinstance(raw, dict) else None
    if not txt:
        return set(), 0
    lv: set = set()
    for ln in txt.splitlines():
        if ln.lstrip().startswith("#") or not (_KNOWN.search(ln) or not _KNOWN.search(txt)):
            continue
        m = re.match(r"\s*<\s*(\d)\s*>", ln) or re.match(r"\s*(\d)\s*\|", ln)
        if m:
            lv.add(int(m.group(1)))
    unlock = rules()["unlock_spell_level"]
    cls = dict(class_levels or getattr(build, "class_levels", {}) or {})
    top = max((sum(1 for u in unlock.get(c, []) if n >= u) for c, n in cls.items()), default=0)
    return lv, top


def build_rotation(build) -> dict | None:
    """The rotation a build file declares in its ``## Rotation`` section (``build.raw['rotation_text']``), as a resolve_rotation spec, or None.
    Format: ``{Spell}`` names, comma separated (a text with no braces at all is read as a plain comma list when most entries are spells of the tables); a line ``Policy: priority`` makes every following line one tier (cast before the next line);
    a line ``Burst: {A}, {B}`` lists burst spells (left out of the sustained rotation); ``Source: ...`` is kept as the source. The author's own
    rotation is the best evidence of how the build is played (level M: the author's statement, not a measurement)."""
    raw = getattr(build, "raw", None)
    txt = raw.get("rotation_text") if isinstance(raw, dict) else None
    if not txt:
        return None
    policy, src, tiers, burst = "set", None, [], []
    lines = []
    for line in txt.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        low = line.lower()
        if low.startswith("policy:"):
            policy = "priority" if "priority" in low else "set"
        elif low.startswith("source:"):
            src = line.split(":", 1)[1].strip()
        else:
            lines.append(line)
    braced = any(_KNOWN.search(ln) for ln in lines)
    if not braced:                                  # engine loop 144: a brace-free list ('Scorching Ray, Fireball') is read as known_spells reads one, not dropped
        flat = []
        for ln in lines:
            body = ln.split(":", 1)[1] if ln.lower().startswith("burst:") else ln
            flat.append((ln.lower().startswith("burst:"), [x.strip() for x in body.split(",") if x.strip() and not x.strip().endswith(":")]))
        allnames = [n for _, ns in flat for n in ns]
        # prose is not a rotation: every entry a short name, and at least half of them spells of the tables [D thresholds, as known_spells]
        if not allnames or any(len(n.split()) > 6 or re.search(r"[.!?;>]", n) for n in allnames) or sum(1 for n in allnames if canonical_spell(n)) * 2 < len(allnames):
            return None
        for is_burst, ns in flat:
            if is_burst:
                burst += ns
            elif ns:
                tiers.append(ns)
    else:
        for line in lines:
            names = [m.strip() for m in _KNOWN.findall(line)]
            if line.lower().startswith("burst:"):
                burst += names
            elif names:
                tiers.append(names)
    if not tiers:
        return None
    spec = {"key": "build-file", "source": src or "build file ## Rotation", "level": "M", "burst": burst}
    if policy == "priority":
        spec["tiers"] = tiers
    else:
        spec["set"] = [n for t in tiers for n in t]
    return {"spec": spec, "policy": policy}


#: Module state of :func:`_class_spells` (mutated, never rebound; engine loop 18): ``ref`` the (spells, rules) pair of the stored results, kept alive so that an id cannot be
#: reused, ``rows`` {sorted class levels: result}. Reset when the loaded tables are another object (``tables._CACHE`` cleared, a test patching ``tables``).
_CLASS_MEMO: dict = {"ref": None, "rows": {}}
_CLASS_MEMO_MAX = 512     # [D] engine loop 18, 2026-12-12: the distinct class-level sets of a search are a few dozen; the memo is cleared past this


def _class_spells(spells: dict, R: dict, cls: dict) -> dict:
    """Class spells unlocked by the class levels ``cls``: {name: {"via": "class", "class", "level"}} (lowest slot level over the classes).
    Memoised on the class levels for the same loaded tables (the scan of every spell cost 2 ms per call, 12,000 calls per leveling proposal; engine loop 18, no output
    change): a hit returns a copy that shares no dict with the stored result."""
    try:
        mk = tuple(sorted(cls.items()))
        hash(mk)
    except TypeError:
        return _class_spells_scan(spells, R, cls)
    ref = _CLASS_MEMO["ref"]
    if ref is None or ref[0] is not spells or ref[1] is not R or ref[2] != len(spells):
        _CLASS_MEMO["rows"].clear()
        _CLASS_MEMO["ref"] = (spells, R, len(spells))
    rows = _CLASS_MEMO["rows"]
    hit = rows.get(mk)
    if hit is None:
        if len(rows) >= _CLASS_MEMO_MAX:
            rows.clear()
        hit = rows[mk] = _class_spells_scan(spells, R, cls)
    return {n: dict(v) for n, v in hit.items()}


def _class_spells_scan(spells: dict, R: dict, cls: dict) -> dict:
    """The scan behind :func:`_class_spells`."""
    out: dict = {}
    for name, e in spells.items():
        for c, lv in e.get("level_by_class", {}).items():
            # a NEGATIVE slot level marks a class whose list holds the spell without a pick (Cleric cures, Dark Apostate inflicts, Druid
            # summons, Artificer repairs): owned all the same, so the absolute value indexes the unlock table [E] (like leveling_plan.owned)
            free = int(lv) < 0
            lv = abs(int(lv))
            unlock = R["unlock_spell_level"].get(c)
            if unlock and 1 <= lv <= len(unlock) and cls.get(c, 0) >= unlock[lv - 1]:
                if name not in out or lv < out[name]["level"]:
                    out[name] = {"via": "class", "class": c, "level": lv, **({"free": True} if free else {})}
    return out


def _enhancement_names(build) -> set:
    """Names (item, selection and "item / selection") of the enhancements, destinies and Reaper picks of the build."""
    enh_names = set()
    for e in list(getattr(build, "enhancements", []) or []) + list(getattr(build, "destinies", []) or []) + list(getattr(build, "reaper", []) or []):
        item, sel = e.get("item"), e.get("selection")
        for k in (item, sel):
            if k:
                enh_names.add(k)
        if item and sel:
            enh_names.add(item + " / " + sel)
    return enh_names


def _add_granted(out: dict, spells: dict, slas: list, R: dict, feats: set, enh_names: set, known=None) -> None:
    """Add in place the SLAs of the enhancements, the Epic Strikes, Ruin / Greater Ruin and Arcane Initiate the build owns."""
    ks = {canonical_spell(k) or k for k in known} if known is not None else None
    for r in slas:
        if r["spell"] in spells and r["enh"] in enh_names:
            if r.get("via") == "class" and ks is not None and r["spell"] not in ks:
                continue                                       # a tree upgrade of a class spell (Poison of the Hydra) needs the spell memorised
            key, row = r["spell"], {"via": r.get("via", "sla"), "class": r["class"], "level": 0, "enh": r["enh"], "sp": r["sp"], "max_cl": r["max_cl"], "cooldown": r["cooldown"]}
            if row["via"] == "sla" and out.get(key, {}).get("via") == "class":
                # an SLA of a spell the class also casts (Arcane Trickster Stolen Spell Magic Missile / Force Missiles / Chain Missile): both are
                # cast, each with its own cost, CL ceiling and cooldown [E tree text; separate timers D]; it used to replace the class spell
                row["peer_class"] = out[key].get("class")     # the class that casts the spell: its cooldown and stack use come first in the shared DoT stack budget (options._option_timing)
                key, row["base"] = f"{key} (SLA)", key
            out[key] = row
    for name in R["epic_strike"]["names"]:
        if name in spells and any(name == x or x.endswith(": " + name) or x.endswith("/ " + name) for x in enh_names):
            out[name] = {"via": "epic", "class": "None", "level": 0, "enh": name}
    for f in ("Ruin", "Greater Ruin", "Epic Feat: Ruin", "Epic Feat: Greater Ruin"):
        nm = f.replace("Epic Feat: ", "")
        if f in feats and nm in spells:
            out[nm] = {"via": "feat", "class": "None", "level": 0}
    if "Past Life: Arcane Initiate" in feats:
        out["Arcane Initiate"] = {"via": "feat", "class": "None", "level": 0}


def _add_declared(out: dict, extra, spells: dict, slas: list, R: dict) -> None:
    """Add in place the spells named by ``extra`` (declared stats without a build) as epic, SLA or declared entries."""
    for nm in extra:
        if nm in out or not (nm in spells or nm == "Arcane Initiate"):
            continue
        row = next((r for r in slas if r["spell"] == nm), None)
        if nm in R["epic_strike"]["names"] and row:
            out[nm] = {"via": "epic", "class": "None", "level": 0, "sp": row["sp"], "max_cl": row["max_cl"], "cooldown": row["cooldown"]}
        elif row and not spells[nm].get("level_by_class"):
            out[nm] = {"via": "sla", "class": row["class"], "level": 0, "sp": row["sp"], "max_cl": row["max_cl"], "cooldown": row["cooldown"]}
        else:
            out[nm] = {"via": "declared", "class": "None", "level": 0}


def owned_spells(build, class_levels: dict | None = None, extra=(), *, known=None) -> dict:
    """Spells and SLAs a build can cast: {name: {"via": "class"|"sla"|"epic"|"feat"|"declared", "class", "level", ...}}.

    Class spells: Spells.xml level_by_class + class level (unlock table, sorts-et-ki.md 1.1); spell slots are NOT modelled (D).
    SLAs: enhancements of build.enhancements/destinies/reaper matched to slas.json. Epic Strikes and the epic feats Ruin / Greater Ruin
    by name. `extra` adds names (declared stats without a build). ``known`` (round 7, Q7): a list of spell names the build knows (Sorcerer / Bard / Wild Mage
    spells-known); class spells outside it are dropped, SLAs, Epic Strikes and feats are kept. None = every unlocked spell (D)."""

    spells, slas = tables()
    R = rules()
    cls = dict(class_levels or getattr(build, "class_levels", {}) or {})
    memo = (_scope_memo() if build is not None and type(build).__name__ != "_SheetBuild" and isinstance(extra, (tuple, list))
            and (known is None or isinstance(known, (tuple, list))) else None)   # spells.sheet builds a new duck per call: keying it by id would only pile up entries (engine loop 73)
    if memo is not None:
        try:
            mk = ("spells.owned_spells", id(build), tuple(cls.items()), tuple(extra), None if known is None else tuple(known), id(spells), id(slas), id(R))
            hash(mk)
        except TypeError:
            memo = None
    if memo is not None:
        hit = memo.get(mk)
        if hit is None or hit[0] is not build:
            hit = (build, {k: dict(v) for k, v in _owned_spells(build, cls, extra, known, spells, slas, R).items()})
            if len(memo) >= _STANCE_MEMO_MAX[0]:
                memo.clear()
            memo[mk] = hit
        return {k: dict(v) for k, v in hit[1].items()}
    return _owned_spells(build, cls, extra, known, spells, slas, R)


#: [D] engine loop 65, 2026-12-15: the open ``damage.stance_memo`` scope's dict and its cap, looked up in ``sys.modules`` (this package imports only itself, see ``options._DAMAGE_MODULE``).
_DAMAGE_MODULE = __package__.rpartition(".")[0] + ".damage"
_STANCE_MEMO_MAX = [4096]


def _scope_memo():
    """The dict of the open ``damage.stance_memo()`` scope, or None outside one (the builds are read only inside a scope: the stance memo relies on that); also refreshes the cap."""
    dm = sys.modules.get(_DAMAGE_MODULE)
    memo = getattr(dm, "_stance_memo", None) if dm is not None else None
    if memo is not None:
        _STANCE_MEMO_MAX[0] = getattr(dm, "_STANCE_MEMO_MAX", 4096)
    return memo


def _owned_spells(build, cls: dict, extra, known, spells: dict, slas: list, R: dict) -> dict:
    """The body of :func:`owned_spells` (engine loop 65: the wrapper memoises it per build inside a stance-memo scope)."""
    out = _class_spells(spells, R, cls)
    if known is not None:
        # the list holds what the build memorises or knows; spells held without a pick (negative slot level: Dark Apostate inflicts,
        # Cleric cures) are cast spontaneously and are never in it, so they stay [E Spells.xml]
        ks = {canonical_spell(k) or k for k in known}
        out = {n: v for n, v in out.items() if n in ks or v.get("free")}
    feats = {f["name"] for f in getattr(build, "feats", []) or []}
    enh_names = _enhancement_names(build)
    _add_granted(out, spells, slas, R, feats, enh_names, known=known)
    _add_declared(out, extra, spells, slas, R)
    return out


def archetypes(build) -> list:
    """Spell families the build's trees point at (reporting only; rules.json archetypes)."""
    lab = rules()["archetypes"]
    seen = []
    for e in list(getattr(build, "enhancements", []) or []) + list(getattr(build, "destinies", []) or []):
        for frag, label in lab.items():
            if frag != "_doc" and frag in (e.get("tree") or "") and label not in seen:
                seen.append(label)
    return seen


# --------------------------------------------------------------------------- options and rotation
_MEMO_ZONE: dict = {}
_MEMO_AOE: dict = {}
_MEMO_AOE_HITS: dict = {}
# 2026-12-08 (engine loop 7): the source held literal backspaces for \b around "zone" (never matched) and the bare "area of effect" matched instant blasts
# (Soundburst, Cometfall, Dragon Breath rows); named lists in rules.json "zone"
_ZONE = re.compile(r"lingering|\bzone\b|cloud|wall of|slow moving|every \d+ seconds to each|storm", re.I)


def _is_zone(e: dict) -> bool:
    """Persistent positional area (Ice Storm, Cloudkill, Wall of Fire...): not a single-target damage source here [D]; the XML dice of several
    zones (Ice Storm) contradict their own description, so they are excluded unless params['include_zones']."""
    desc = e.get("desc", "")
    zr = rules().get("zone") or {}
    if e.get("name") in (zr.get("names") or {}):          # named zones whose text has no zone word (Wall of Fire, Earthquake), rules.json zone.names
        return True
    if e.get("name") in (zr.get("not_names") or {}):      # named instant / single-target spells whose text says storm / zone (Fire Storm, Prey on Fear)
        return False
    hit = _MEMO_ZONE.get(desc)
    if hit is None:
        low = desc.lower()
        # a DoT that follows or is dropped on the target (Creeping Doom "will slowly home on the target", Acid Rain "a single torrent of caustic rain")
        # is a targeted damage-over-time spell, not a positional zone, although its text says "cloud" or "storm" [E text, 2026-12-06]
        targeted_dot = bool(e.get("dot")) and "lingering" not in low and ("home on the target" in low or "single torrent" in low)
        hit = _MEMO_ZONE[desc] = bool(_ZONE.search(desc)) and "stack" not in low and "target's body" not in desc and not targeted_dot
    return hit


def _is_aoe(e: dict, R: dict) -> bool:
    desc = e.get("desc", "")
    hit = _MEMO_AOE.get(desc)
    if hit is None:
        hit = _MEMO_AOE[desc] = bool(re.search(R["aoe_regex"], desc, re.I))
    return hit


def is_cantrip(own: dict, e: dict | None = None) -> bool:
    """Whether an owned spell is a cantrip (spell level 0): the cantrip filler (``via`` "cantrip"), or a class spell whose slot level is 0.
    Level 0 of an SLA / epic / feat / declared row means "no slot level", not a cantrip."""
    if own.get("via") == "cantrip":
        return True
    if own.get("via") == "class":
        return int(own.get("level") or 0) == 0 and not own.get("free")
    return False


def _sp_base(name: str, e: dict, own: dict, R: dict):
    """The SP cost of one cast of a spell before metamagic and the cost reduction, or None for a Sacred Fist ki spell (it costs Ki, no SP: rules.json ki_spells) [E].
    A function of the spell, its owned row and the rules only (engine loop 58: :func:`_sp_cost` reads it once per option, ``options._options_of_spell`` once per spell)."""
    if own.get("sp_fixed") is not None:
        return own["sp_fixed"]
    elif name in (R.get("ki_spells") or {}).get("names", ()):
        return None
    elif own.get("sp"):
        return own["sp"]
    elif name == "Arcane Initiate":
        return 4                                              # [D] Magic Missile cost in Spells.xml classes
    elif name in R["cost_81_4"]["explicit"]:
        return R["cost_81_4"]["explicit"][name]
    elif name in R["epic_strike"]["names"]:
        return R["epic_strike"]["cost"]
    elif own.get("via") in ("class", "declared") and (compendium().get(name) or {}).get("sp_cost") is not None:
        return float(compendium()[name]["sp_cost"])              # ddocompendium.com spell page after U81.4 [E]
    elif e.get("cost_xml"):
        return e["cost_xml"]
    elif e.get("cost_desc") and own.get("via") != "class":
        return e["cost_desc"]
    lv = own.get("level") or 0
    if 1 <= lv <= 8 and not _is_aoe(e, R):                       # U81.4 rule [M]
        return lv + 1
    elif lv == 9 and not _is_aoe(e, R):
        return 20
    return e.get("cost_by_class", {}).get(own.get("class")) or (lv * 5 if lv else 5)


def _sp_cost(name: str, e: dict, own: dict, R: dict, reduction: float, metas, sla: bool, quicken: bool, eff=None, accelerate: bool = False,
             delta: dict | None = None, pre: dict | None = None) -> float:
    """SP of one cast. ``pre`` (engine loop 58, same result): an empty dict a caller that prices several options of the SAME spell and owned row passes each time; the first
    call stores the base cost and the free flag in it, the others read them."""
    if pre:
        base, free = pre["base"], pre["free"]
    else:
        base = _sp_base(name, e, own, R)
        free = base is not None and (sla or is_cantrip(own, e))       # engine loop 57: asked once (it was three times), same conditions
        if pre is not None:
            pre["base"], pre["free"] = base, free
    if base is None:
        return 0.0
    m = R["metamagic"]
    def meta_cost(x):                          # Efficient Metamagic (wiki): -1 SP per magnitude, doubled for Maximize [E]
        c = m[x]["cost"]
        if delta and x in delta:                # sheet ``metamagic_cost``: the character's own extra SP of that metamagic (feat cost + reductions) [E]
            c = max(0.0, float(delta[x]))
        if eff:                                 # the declared magnitude is an extra reduction on top of the sheet figure (engine loop 96: the sheet value used to overwrite it)
            mag = eff.get(x, 0) if isinstance(eff, dict) else eff
            c = max(0, c - mag * (2 if x == "Maximize" else 1))
        return c
    # [M] owner in-game observation, 2026-12-07: metamagic on a cantrip costs 0 SP (and Quicken does not apply to it, see ``options._legal_metamagics``)
    extra = 0 if free else sum(meta_cost(x) for x in metas if x in m and x != "Quicken")
    extra += meta_cost("Quicken") if (quicken and not free) else 0
    extra += max(0.0, float((delta or {}).get("Accelerate", R["cast_time"]["accelerate_sp"]["v"]))) if (accelerate and not free) else 0
    return max(0.0, (base + extra) * (1.0 - reduction))


def _cooldown(name: str, e: dict, own: dict, R: dict, P: dict) -> float:
    if name == "Arcane Initiate":
        return P["arcane_initiate_cooldown_s"]
    if name == "Ruin":
        return P["ruin_cooldown_s"]
    if name == "Greater Ruin":
        return P["greater_ruin_cooldown_s"]
    if name in R["epic_strike"]["names"]:
        return R["epic_strike"]["cooldown_s"]
    if own.get("cooldown"):
        return float(own["cooldown"])
    if own.get("via") in ("class", "declared", None) and not P.get("ignore_compendium_cooldowns"):
        cd = compendium_cooldown(name, own.get("class"))
        if cd is not None:
            return cd
    if name in R["cooldown_s"]:
        return float(R["cooldown_s"][name]["v"])
    cd = float(e.get("cooldown_desc") or 0.0)
    return cd if cd else float(P.get("unsourced_cooldown_s") or 0.0)      # no source anywhere: 0 unless the opt-in guard cost is set (PARAMS unsourced_cooldown_s)


def cooldown_source(name: str, e: dict, own: dict, R: dict, P: dict) -> str | None:
    """Where ``_cooldown`` gets the cooldown of a spell: 'tree' (tree SpellInfo / override), 'compendium', 'rules' (rules.json or a PARAMS guess), 'xml' (Spells.xml
    description) or None when nothing sources one (the spell then casts back to back: missing data is a free action). Mirrors ``_cooldown`` branch by branch."""
    if name in ("Arcane Initiate", "Ruin", "Greater Ruin") or name in R["epic_strike"]["names"]:
        return "rules"
    if own.get("cooldown"):
        return "tree"
    if own.get("via") in ("class", "declared", None) and not P.get("ignore_compendium_cooldowns") and compendium_cooldown(name, own.get("class")) is not None:
        return "compendium"
    if name in R["cooldown_s"]:
        return "rules"
    return "xml" if float(e.get("cooldown_desc") or 0.0) else None


#: Spells whose damage needs a target of a given alignment or type: priced only when the scenario target lists one of these types in
#: ``enemy_types`` (lower case), like the type-conditional procs of procs.py. The default boss targets list no type (unknown), so these spells are
#: NOT a damage source for them [E] Spells.xml descriptions, 2026-11-07: Holy Smite "Deals 1d6+8 holy damage per caster level to Evil
#: creatures/Outsiders ... can only be cast by Good or Neutral casters", Order's Wrath "to a Chaotic creatures/Outsiders" (half to neutral),
#: Unholy Blight "to a Good creatures/Outsiders" (half to neutral), Chaos Hammer "to lawful creatures and lawful outsiders" (half to neutral, none to
#: chaotic). Round 3 priced Holy Smite as 72 % of the Dark Apostate KB build 0430c451 (an Evil caster: "no effect when cast by an Evil caster").
#: The type tokens are D (the scenario vocabulary has no alignment list yet). Word of Balance ("one or two steps from True Neutral", Spells.xml text) needs a target that is not True Neutral: priced only when the scenario
#: target lists an alignment (round 8, audit F9: it was priced as flat bane damage, 4,010 DPS on 2 KB casters).
TARGET_CONDITIONAL = {
    "Holy Smite": ("evil", "outsider"),
    "Chaos Hammer": ("lawful", "outsider"),
    "Order's Wrath": ("chaotic", "outsider"),
    "Unholy Blight": ("good", "outsider"),
    "Word of Balance": ("good", "evil", "lawful", "chaotic"),
}


def target_allows(name: str, scenario: dict | None) -> bool:
    """False when the spell needs a target type (``TARGET_CONDITIONAL``) that the scenario target does not list."""
    need = TARGET_CONDITIONAL.get(name)
    if not need:
        return True
    types = {str(t).lower() for t in (((scenario or {}).get("target") or {}).get("enemy_types") or [])}
    return bool(types & set(need))


# --------------------------------------------------------------------------- documented rotations
def rotations() -> dict:
    """data/spells/rotations.json (memoised): documented player rotations and name aliases."""
    if "rotations" not in _CACHE:
        _CACHE["rotations"] = json.loads((DATA / "rotations.json").read_text(encoding="utf-8"))
    return _CACHE["rotations"]


def documented_rotation(key: str) -> dict | None:
    """The documented rotation registered under `key` (a build id prefix such as 'b7f87373', or a case id), or None."""
    reg = rotations()["rotations"]
    if key in reg:
        return dict(reg[key], key=key)
    for k, v in reg.items():
        if key and (key.startswith(k) or k.startswith(key)):
            return dict(v, key=k)
    return None


#: Module state of :func:`canonical_spell` (mutated, never rebound; engine loop 24): ``ref`` the (spells, slas, len(spells), len(slas)) of the stored index, the tables kept alive
#: so that an id cannot be reused; ``low`` {lower-cased name: first name of ``list(spells) + the SLA rows`` that lowers to it}. Rebuilt when the loaded tables are another object
#: or another size (``tables._CACHE`` cleared, a test patching ``tables``).
_CANON_MEMO: dict = {"ref": None, "low": {}}


def _canon_index(spells: dict, slas: list) -> dict:
    """The case-insensitive index of :func:`canonical_spell`: the first spell (table order, then SLA rows) of each lower-cased name."""
    ref = _CANON_MEMO["ref"]
    if ref is None or ref[0] is not spells or ref[1] is not slas or ref[2] != len(spells) or ref[3] != len(slas):
        low: dict = {}
        for k in list(spells) + [r["spell"] for r in slas]:
            low.setdefault(k.lower(), k)
        _CANON_MEMO["low"] = low
        _CANON_MEMO["ref"] = (spells, slas, len(spells), len(slas))
    return _CANON_MEMO["low"]


def canonical_spell(name: str) -> str | None:
    """Player short name -> Spells.xml name (aliases of rotations.json, then case-insensitive match on the tables).
    The match scan (400 lower-cased names per unknown spelling, 10,000 calls per digest caster) is an index since engine loop 24: same first match, no output change."""
    spells, slas = tables()
    n = (name or "").strip()
    if n in spells or n == "Arcane Initiate":
        return n
    low = n.lower().replace("’", "'")
    al = rotations()["aliases"]
    if low in al:
        return al[low]
    return _canon_index(spells, slas).get(low)


def resolve_rotation(spec, policy: str = "set") -> dict | None:
    """Normalise a rotation spec (registry key, list, or dict {set | tiers, burst}) -> {names, rank, burst, unmatched, key, source, level, policy}.
    A list entry that is itself a list is one tier (priority policy). Unknown names are reported in `unmatched`, never guessed."""
    if spec is None:
        return None
    info = {}
    key = None
    if isinstance(spec, str):
        info = documented_rotation(spec)
        if info is None:
            raise KeyError(f"no documented rotation '{spec}' in data/spells/rotations.json")
        key = info.get("key")
    elif isinstance(spec, dict):
        info = dict(spec)
        key = info.get("key")
    else:
        info = {"set": list(spec)}
    tiers = info.get("tiers") or [[x] if not isinstance(x, (list, tuple)) else list(x) for x in (info.get("set") or [])]
    names, rank, unmatched = [], {}, []
    for i, tier in enumerate(tiers):
        for raw in tier:
            c = canonical_spell(raw)
            if c is None:
                unmatched.append(raw)
            elif c not in rank:
                names.append(c)
                rank[c] = i
    burst = []
    for raw in info.get("burst") or []:
        c = canonical_spell(raw)
        if c:
            burst.append(c)
        else:
            unmatched.append(raw)
    return {"names": names, "rank": rank, "burst": burst, "unmatched": unmatched, "key": key, "source": info.get("source", "caller"),
            "level": info.get("level", "D"), "policy": policy}


def apply_rotation(own: dict, rot: dict | None, P: dict, R: dict) -> tuple:
    """Restrict the owned pool to the documented rotation (or drop rules.json not_in_default_rotation fillers when none is known).
    Returns (pool, report) with report {mode, kept, removed, not_owned, burst_excluded, source}."""
    if rot is None:
        bad = set(R["not_in_default_rotation"]["names"]) - set(P.get("_declared_spells") or ())     # a spell the build memorises is not a guessed filler
        removed = [n for n in own if n in bad]
        pool = {k: v for k, v in own.items() if k not in bad}
        return pool, {"mode": "default", "kept": len(pool), "removed": removed, "not_owned": [], "burst_excluded": [], "unmatched": [],
                      "source": R["not_in_default_rotation"]["src"] if removed else None}
    keep = set(rot["names"]) | (set(rot["burst"]) if P["rotation_include_burst"] else set())
    pool = {}
    for k, v in own.items():
        if k in keep or v.get("base") in keep:
            pool[k] = dict(v, rank=(rot["rank"].get(v.get("base", k)) if rot["policy"] == "priority" else None))
    removed = [k for k in own if k not in pool]
    return pool, {"mode": "documented", "kept": sorted(pool), "removed": removed, "not_owned": [n for n in rot["names"] if n not in own],
                  "burst_excluded": [n for n in rot["burst"] if not P["rotation_include_burst"]], "unmatched": rot["unmatched"],
                  "source": rot["source"], "key": rot["key"], "level": rot["level"], "policy": rot["policy"]}
