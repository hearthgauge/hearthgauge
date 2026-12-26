"""Readable character sheet and per-level score table of a ``.DDOBuild`` (commands ``sheet`` and ``levels`` of ``python -m service``).

Both are thin views: the figures come from ``ddoengine.stats.compute`` (sheet) and from ``service.report`` (levels), nothing is recomputed here.
"""
from __future__ import annotations

from . import ServiceError
from .importer import load_build

SHEET_SCENARIO = "P_reaper"      # same default scenario as ``report``; ``--scenario`` changes it
ABILITIES = ("str", "dex", "con", "int", "wis", "cha")
MAX_GROUPS = 8        # lines of warnings in the text view; ``--json`` keeps every warning


def _num(x):
    """Round a sheet value for display (whole numbers stay whole)."""
    if isinstance(x, float):
        return int(x) if x == int(x) else round(x, 1)
    return x


def sheet(raw: bytes, scenario: str = SHEET_SCENARIO) -> dict:
    """Headline figures of the build in ``raw`` (bytes of a ``.DDOBuild``) as a plain dict.

    Keys: ``build`` (name, race, level, classes), ``scenario``, ``abilities``, ``hit_points``, ``saves``, ``armor_class``, ``prr``, ``mrr``,
    ``melee_power``, ``ranged_power``, ``spell_power`` (universal and the five highest elements), ``warnings`` (every one, in order) and
    ``warnings_total``. Raises :class:`ServiceError` for an unreadable file or an unknown scenario.
    """
    from ddoengine import scenario as scenario_mod
    from ddoengine import ddobuild_import
    if scenario not in scenario_mod.names():
        raise ServiceError("bad_request", f"unknown scenario {scenario!r}", f"use one of {scenario_mod.names()}")
    build = load_build(raw)
    sc = ddobuild_import.file_scenario(build, scenario_mod.get(scenario))
    res = ddobuild_import.compute(build, sc)
    v = res["values"]
    elems = sorted(((k, x) for k, x in (v.get("spell_power") or {}).items() if x), key=lambda kv: -kv[1])[:5]
    warns = []
    for w in list(build.warnings) + list(res["warnings"]):
        text = str(getattr(w, "message", w))
        if text not in warns:
            warns.append(text)
    classes = {c: n for c, n in sorted(build.class_levels.items(), key=lambda kv: -kv[1])}
    return {
        "build": {"name": build.name, "race": build.race, "level": build.level, "classes": classes},
        "scenario": scenario,
        "guild_buffs": {"source": sc.get("guild_level_source") or "scenario", "level": sc.get("guild_level")},
        "abilities": {a: _num(v.get(a)) for a in ABILITIES},
        "hit_points": _num(v.get("hp")),
        "saves": {"fortitude": _num(v.get("save_fort")), "reflex": _num(v.get("save_ref")), "will": _num(v.get("save_will"))},
        "armor_class": _num(v.get("ac")),
        "prr": _num(v.get("prr")),
        "mrr": _num(v.get("mrr")),
        "melee_power": _num(v.get("melee_power")),
        "ranged_power": _num(v.get("ranged_power")),
        "spell_power": {"universal": _num(v.get("universal_spell_power")), "top_elements": {k: _num(x) for k, x in elems}},
        "warnings": warns, "warnings_total": len(warns),
    }


def _warning_lines(warns: list) -> list:
    """One line per warning kind (the ``[kind]`` prefix): a single warning is kept whole, a repeated kind becomes ``[kind] N warnings, first: ...``.
    Single warnings come first, so a rare, useful one is not buried under a repeated one."""
    groups: dict = {}
    for w in warns:
        kind = w[:w.index("]") + 1] if w.startswith("[") and "]" in w else "[other]"
        groups.setdefault(kind, []).append(w)
    singles = [g[0] for g in groups.values() if len(g) == 1]
    many = [f"{k} {len(g)} warnings of this kind, first: {g[0][len(k):].strip()}" for k, g in groups.items() if len(g) > 1]
    return singles + many


def _guild_line(g: dict) -> str:
    """What the sheet assumes about guild ship buffs: the file's own setting, unlike ``report``, which gives every build the same full ship."""
    if g["source"] != "file":
        return "guild buffs: full guild ship assumed (the file does not say)"
    if not g["level"]:
        return "guild buffs: none, as set in the file (the report assumes a full guild ship for every build, so its sheet is a little higher)"
    return f"guild buffs: up to guild level {g['level']}, as set in the file (the report assumes a full guild ship for every build)"


def format_sheet(s: dict) -> str:
    """Text form of :func:`sheet`."""
    b = s["build"]
    out = [f'{b["name"]}: {b["race"]}, level {b["level"]} ({", ".join(f"{c} {n}" for c, n in b["classes"].items())})',
           f'scenario {s["scenario"]} (stances and gear assumptions of that scenario; the file itself is not changed)', _guild_line(s["guild_buffs"]), "",
           "Abilities      " + "  ".join(f"{a.upper()} {s['abilities'][a]}" for a in ABILITIES),
           f"Hit points     {s['hit_points']}",
           "Saves          " + "  ".join(f"{k} {x}" for k, x in s["saves"].items()),
           f"Armor class    {s['armor_class']}",
           f"PRR / MRR      {s['prr']} / {s['mrr']}",
           f"Melee power    {s['melee_power']}    Ranged power {s['ranged_power']}",
           f"Spell power    universal {s['spell_power']['universal']}; highest " +
           ", ".join(f"{k} {x}" for k, x in s["spell_power"]["top_elements"].items())]
    lines = _warning_lines(s["warnings"])
    if lines:
        out += ["", f'Warnings ({s["warnings_total"]}; same kind grouped, --json lists each one):']
        out += [f"  - {w}" for w in lines[:MAX_GROUPS]]
        if len(lines) > MAX_GROUPS:
            out.append(f"  - ... {len(lines) - MAX_GROUPS} more kinds in --json")
    return "\n".join(out)


def levels(raw: bytes, engine: str | None = None, role: str | None = None, leveling_reaper: bool = False, reaper_points: str = "none") -> dict:
    """Per-level leveling score of the build in ``raw``: ``report(..., leveling=True)["leveling"]`` plus the build header.

    It is a score by level (index, evidence D), not a quest route. Returns ``{"build", "role", "engine", "leveling", "leveling_reaper"}``;
    ``leveling["status"]`` is ``computed`` for melee and caster builds, otherwise ``not_rated`` with a reason. ``leveling_reaper`` is the solo Reaper reach
    per level band (melee, caster and ranged, about 30 s more) when asked, with ``reaper_points`` none, some or max.
    """
    from . import report
    rep = report(raw, engine=engine, role=role, leveling=True, leveling_reaper=leveling_reaper, reaper_points=reaper_points)
    b = rep["build"]
    return {"build": {"name": b["name"], "race": b["race"], "level": b["level"]},
            "role": rep["role"], "engine": rep["engine"], "leveling": rep["leveling"], "leveling_reaper": rep.get("leveling_reaper") if leveling_reaper else None}


#: What each leveling criterion measures, in plain words (the ``driver`` of a row is the criterion that costs the build the most points at that level).
CRITERION_WORDS = {
    "K1": "kill speed on one tough monster", "K2": "clearing a pack of monsters", "K3": "staying alive (hit points, armor, resistances, self-heals)",
    "K4": "saving throws against monster effects", "K5": "healing itself between pulls", "K6": "spell points lasting through the pulls",
    "K7": "moving fast between fights", "K8": "traps and locks", "K9": "crowd control", "KT": "holding the monsters' attention (tank)",
    "KH": "healing others", "K10": "independence from special gear",
}
_MASKED_NOTE = "hidden: the model shows an unexplained dip at levels 10-11, so the value is not shown"


def _zone_of(level: int, zones: list):
    for z in zones:
        if z["levels"][0] <= level <= z["levels"][1]:
            return z
    return None


def _why(driver: str | None) -> str:
    return CRITERION_WORDS.get(driver or "", "") or ""


def format_levels(r: dict) -> str:
    """Text table of :func:`levels`: one row per level with its score and what limits it, one line on the weakest levels, nothing internal."""
    b, lv = r["build"], r["leveling"]
    out = [f'{b["name"]} ({b["race"]}, level {b["level"]})  role {r["role"]["value"]} [{r["role"]["label"]}]  engine {r["engine"]["value"]}']
    if lv["status"] != "computed":
        out.append(f'No leveling score: {lv.get("reason") or lv["status"]}')
    else:
        g = lv["G"]
        out += [f'Leveling score by level, played alone on {"Reaper " + lv["difficulty"][1:] if str(lv["difficulty"]).startswith("R") else lv["difficulty"]}; overall G {g["value"]:.1f} ({g["lo"]:.1f}..{g["hi"]:.1f}) [{g["evidence"]}].',
                "Score 0 to 100, higher is better; it is an index, not a quest route or a time. 'Limited by' is what costs the build the most points at that level.", "",
                "Level  Score          Limited by"]
        for x in lv["levels"]:
            if x.get("masked"):
                out.append(f'{x["level"]:>5}  (hidden)       {_MASKED_NOTE}')
                continue
            s = x["S_final"]
            weak = _zone_of(x["level"], lv["dead_zones"]) is not None
            note = _why(x["driver"]) + ("  (estimated from neighbouring levels)" if x.get("interpolated") else "") + ("  <- weak level" if weak else "")
            out.append(f'{x["level"]:>5}  {s["value"]:>5.1f} ({s["lo"]:.0f}..{s["hi"]:.0f})'.ljust(22) + note.strip())
        shown = [x for x in lv["levels"] if not x.get("masked")]
        zones = [z for z in lv["dead_zones"] if not z.get("masked")]
        if zones:
            out += ["", "Weakest levels: " + "; ".join((str(z["levels"][0]) if z["levels"][0] == z["levels"][1] else f'{z["levels"][0]}-{z["levels"][1]}') + (f', mostly limited by {_why(z.get("driver"))}' if _why(z.get("driver")) else "")
                                                        for z in zones) + " (score under 45)."]
        elif shown:
            w = min(shown, key=lambda x: x["S_final"]["value"])
            out += ["", f'No level scores under 45. Lowest: level {w["level"]} at {w["S_final"]["value"]:.0f}' + (f', limited by {_why(w["driver"])}' if _why(w["driver"]) else "") + "."]
        out += ["", *(n for n in lv.get("notes", []) if isinstance(n, str))]
    lr = r.get("leveling_reaper")
    if lr and lr["status"] == "computed":
        out += ["", f'Reaper solo reach by level band (points profile {lr["points_profile"]}; evidence D, not calibrated; "below Elite" = not even Elite difficulty):']
        out += [f'  levels {x["levels"][0]}-{x["levels"][1]}: {x["label"]}' for x in lr["bands"]]
    elif lr:
        out += ["", f'No Reaper reach: {lr.get("reason") or lr["status"]}']
    return "\n".join(out)
