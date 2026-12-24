"""CLI: ``python3 -m service report <file.DDOBuild> [--json | --html out.html]``, ``compare <a> <b>``, ``sheet <file>`` (character sheet), ``levels <file>`` (score by level)
and ``upgrades <file>`` (the few gear changes that help most, from the gear the build wears)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import ServiceError, compare, report
from . import html as html_mod


def _optional(name: str, command: str):
    """Import ``service.<name>`` on first use. The questionnaire, Top Gear and the items catalogue are not part of the public
    tree: their subcommands then stop with one clear error instead of the whole CLI failing at import time."""
    import importlib
    try:
        return importlib.import_module(f"{__package__}.{name}")
    except ModuleNotFoundError as exc:
        if exc.name not in (f"{__package__}.{name}", name):
            raise                                   # a dependency of the module is missing: a real fault, not an absent command
        raise ServiceError("bad_request", f"the '{command}' command is not available in this distribution",
                           "use 'report' or 'compare'; this command ships only with the full private tree") from None


def _read(path: str) -> bytes:
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise ServiceError("bad_request", f"cannot read {path}: {exc.strerror}", "pass the path of a .DDOBuild file (or a build.txt)") from None


def _fmt_ix(d: dict) -> str:
    """``value (lo..hi) [letter]`` of a figure dict."""
    return f'{d["value"]:.3g} ({d["lo"]:.3g}..{d["hi"]:.3g}) [{d["evidence"]}]'


def _summary(rep: dict) -> str:
    """Plain-text report: how strong (index with interval), how sure (confidence reasons), the skull, warnings and what was not scored."""
    b = rep["build"]
    out = [f'{b["name"]} ({b["race"]}, level {b["level"]})',
           f'engine {rep["engine"]["value"]} [{rep["engine"]["label"]}]  role {rep["role"]["value"]} [{rep["role"]["label"]}]  (engine_version {rep["engine_version"]})']
    if not rep["scored"]:
        out.append("NOT SCORED: " + rep["not_scored"]["reason"])
    else:
        out += ["", "How strong: dps_rel is an index against the reference build of this engine, not damage per second. Compare builds of the SAME engine only;",
                "two intervals that overlap do not show a difference. skull is the Reaper difficulty the model expects the build to hold solo (letter C: give its tolerance).",
                "Scenarios: P_played = the build as played (headline); P0 = plain target, no Reaper; P_reaper = Reaper stance, skull 6; P_boss = Legendary Elite target with the engine's rotation."]
        for n, s in rep["scenarios"].items():
            d, k = s["dps_rel"], s["skull_solo_current"]
            out.append(f'  {n:9} dps_rel {_fmt_ix(d)}   skull {k["value"]:.0f} [{k["evidence"]}{" " + k["note"] if k.get("note") else ""}]' + ("   <- headline (build as played)" if s.get("headline") else ""))
    c = rep["confidence"]
    out += ["", f'How sure: confidence {c["level"]}; interval {c["interval_flag"]}; at most {c["upper_unsourced_share"]["value"]:.0%} of the figure comes from things the model cannot price.']
    out += [f"  - {r}" for r in c["reasons"]]
    flags = [*rep["warnings"], *(["data is stale: " + "; ".join(rep["stale_reasons"])] if rep["stale"] else [])]
    if flags:
        out += ["", "Warnings (report these before the figures):"] + [f"  - {w}" for w in flags]
    lr = rep.get("leveling_reaper")
    if lr and lr["status"] == "computed":
        out.append("")
        out.append("Reaper solo reach by level band (evidence D, not calibrated): " + "  ".join(f'{x["levels"][0]}-{x["levels"][1]}: {x["label"]}' for x in lr["bands"]))
    out.append("\nNo absolute DPS; every figure carries its evidence letter (E exact, M modelled, C calibrated, D default guess). --json has every field, --html out.html a page.")
    return "\n".join(out)


_NAME_CAP = 60      # the engine cuts a source name at 60 characters (simparse), without a mark


def _whole_name(name) -> str:
    """A source name the engine cut at its cap, ended at a word boundary with an ellipsis; a shorter name is returned as is."""
    name = str(name)
    if len(name) < _NAME_CAP:
        return name
    head = name[:_NAME_CAP - 3]
    cut = max(head.rfind(" "), head.rfind(","))
    return (head[:cut] if cut > 0 else head).rstrip(" ,(:") + "..."


def _compare_text(c: dict) -> str:
    """Plain-text comparison: comparable or not, the direction, and whether the difference is established (intervals overlap = it is not)."""
    if not c["comparable"]:
        return f'comparable: False  {c["reason"]}'
    o, sk = c["overall"], c["skull_solo_current"]
    side = {"a_higher": "A higher than B", "b_higher": "B higher than A", "equal": "equal"}.get(o["direction"], o["direction"])
    out = [f'comparable: True  (engine {c["engine"]}, scenario {c["scenario"]}, engine_version {c["engine_version"]})',
           f'overall: {side} [{o["evidence"]}]; intervals overlap: {o["intervals_overlap"]} -> ' +
           ("the difference is NOT established" if o["intervals_overlap"] else "the difference is established by the model (still an index)"),
           f'skull held solo: {sk["direction"]}' + (" (within the tolerance)" if sk.get("within_tolerance") else "") + f' [{sk["evidence"]}]']
    if c["sources"]:
        out.append("per source, direction a_higher = A better (--json has the ranks): " + "; ".join(
            f'{_whole_name(x["name"])} {x["direction"]}' for x in c["sources"][:5]) + (" ..." if len(c["sources"]) > 5 else ""))
    for k in ("only_in_a", "only_in_b"):
        if c[k]:
            out.append(f'{k.replace("_", " ")}: ' + ", ".join(_whole_name(n) for n in c[k][:8]))
    return "\n".join(out)


def _topgear_cmd(a) -> int:
    try:
        tg = _optional("topgear_report", "topgear")
    except ServiceError as exc:
        print(f"error [{exc.code}]: {exc}", file=sys.stderr)
        return 2
    topgear, summary = tg.topgear, tg.summary
    budget = int(a.budget) if str(a.budget).isdigit() else a.budget
    last = [0]

    def progress(ev):                       # progress on stderr, about every 10 evaluations and at the end of each pass
        if ev["event"] == "pass" or (ev["event"] == "eval" and ev["evals"] - last[0] >= 10):
            last[0] = ev.get("evals", 0)
            print(f'[topgear] {ev["phase"]}: {ev.get("evals", 0)} evaluations' + (f' of {ev["budget"]}' if "budget" in ev else ""), file=sys.stderr, flush=True)
    try:
        owned = _read(a.owned) if a.owned else None
        res = topgear(_read(a.file), owned, a.lock, budget, level=a.level, gear_set=a.gear_set, engine=a.engine, role=a.role,
                      allow_type_change=a.allow_type_change, augments=a.augments, progress=progress)
    except ServiceError as exc:
        print(f"error [{exc.code}]: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(res, indent=1, ensure_ascii=False) if a.json else summary(res))
    return 0


def _upgrades_cmd(a) -> int:
    from . import upgrades as up
    progress = (lambda m: print(f"[upgrades] {m}", file=sys.stderr, flush=True)) if not a.json else None
    try:
        res = up.upgrades(_read(a.file), top=a.top, role=a.role, content=a.content, level=a.level, workers=a.workers, fast=a.fast,
                          rotation=a.rotation, craft=a.craft, no_raid=a.no_raid, no_rare_chest=a.no_rare_chest, verify=a.verify, progress=progress)
    except ServiceError as exc:
        print(f"error [{exc.code}]: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(res, indent=1, ensure_ascii=False) if a.json else up.summary(res))
    return 0


def _questionnaire_text(res: dict) -> str:
    if not res["complete"]:
        return "questionnaire incomplete: next question " + res["next"]["node"] + " - " + res["next"]["question"]
    out = [f'Moteur : {res["leaf"].removeprefix("leaf-")} ({res["leaf_label"]})', "Intent : " + json.dumps(res["intent"], ensure_ascii=False, sort_keys=True)]
    for n in res["not_rated"]:
        out.append(f'Non noté : {n["label"]} - {n["reason"]}')
    out += [f"Note : {n}" for n in res["notes"]]
    if "shortlist" in res:
        s = res["shortlist"]
        out.append(f'Builds publiés : {s["n_legal"]} légaux sur {s["n_candidates"]} ({s["engine_pool"]["label"]})')
        for b in s["builds"]:
            a = b["adaptation"]
            fid = "profondément modifié" if a["deep"] else a["level"]
            out.append(f'  {b["rank"]:>2}. {b["id"]} {b["name"][:48]} [{b["race"]}, {"/".join(f"{c} {n}" for c, n in b["split"].items())}] '
                       f'{fid} ({a["changes"]} changements) équipement {"complet" if b["gear"]["adequate"] else "partiel"}')
        if not s["builds"]:
            out.append("Aucun build publié ne passe le contrôle strict pour cette demande. Raisons :")
            out += [f'  {r["id"]} {r["name"][:40]}: {(r["reason"] or "")[:110]}' for r in s["rejected"][:6]]
        out.append(s["label"])
    return "\n".join(out)


def _run_questionnaire(a) -> int:
    if a.answers:
        try:
            answers = json.loads(_read(a.answers).decode("utf-8"))
        except ValueError as exc:
            raise ServiceError("bad_request", f"{a.answers} is not valid JSON: {exc}", "pass a JSON object {node id: answer}") from None
    else:
        answers = _optional("questions", "questionnaire").interactive()
    res = _optional("questions", "questionnaire").questionnaire(answers, shortlist=not a.no_shortlist, limit=a.limit)
    print(json.dumps(res, indent=1, ensure_ascii=False) if a.json else _questionnaire_text(res))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m service", description="Relative build comparator with labelled confidence.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--scenario", default="P_reaper")
    common.add_argument("--engine", default=None, help="engine chosen by you (default: proposed, to confirm)")
    common.add_argument("--role", default=None, help="melee, ranged, caster, tank or heal (default: derived from the engine)")
    out = common.add_mutually_exclusive_group()
    out.add_argument("--json", action="store_true", help="print the JSON report")
    out.add_argument("--html", metavar="OUT.html", help="write a single-file static HTML report")
    r = sub.add_parser("report", parents=[common])
    r.add_argument("file")
    r.add_argument("--leveling", action="store_true", help="also compute the leveling G (melee and caster only, about 10 s)")
    r.add_argument("--leveling-reaper", action="store_true",
                   help="also compute the solo Reaper leveling reach per level band (melee, caster, ranged; about 30 s; evidence D, non calibre)")
    r.add_argument("--reaper-points", choices=("none", "some", "max"), default="none",
                   help="Reaper points profile for --leveling-reaper: none (0), some (40, D), max (146)")
    r.add_argument("--reaper-skull-scores", action="store_true", help="with --leveling-reaper: also the level scores of each skull R1..R10 (about 90 s)")
    r.add_argument("--show-group", action="store_true", help="show the group-context skull (always D, not validated; hidden by default)")
    sh = sub.add_parser("sheet", help="readable character sheet of a .DDOBuild (hit points, saves, AC, PRR/MRR, powers, abilities, warnings)")
    sh.add_argument("file")
    sh.add_argument("--scenario", default="P_reaper")
    sh.add_argument("--json", action="store_true", help="print the sheet as JSON")
    lv = sub.add_parser("levels", help="score by level of a .DDOBuild (per-level table and weak levels; melee and caster builds)")
    lv.add_argument("file")
    lv.add_argument("--engine", default=None)
    lv.add_argument("--role", default=None)
    lv.add_argument("--leveling-reaper", action="store_true", help="also the solo Reaper reach per level band (melee, caster, ranged; about 30 s more; evidence D)")
    lv.add_argument("--reaper-points", choices=("none", "some", "max"), default="none", help="Reaper points profile for --leveling-reaper")
    lv.add_argument("--json", action="store_true", help="print the leveling block as JSON")
    c = sub.add_parser("compare", parents=[common])
    c.add_argument("file_a")
    c.add_argument("file_b")
    c.add_argument("--leveling-reaper", action="store_true", help="also compare the solo Reaper leveling reach per level band (non calibre)")
    c.add_argument("--reaper-points", choices=("none", "some", "max"), default="none")
    t = sub.add_parser("topgear", help="rank the items you own for a build (ranks only, hypothesis not validated)")
    t.add_argument("file")
    t.add_argument("--owned", metavar="ITEMS.txt", help="items you own (export format or one name per line); default: every item of every gear set in the file")
    t.add_argument("--lock", action="append", default=[], metavar="SLOT", help="slot to keep as worn (repeatable; Ring locks both)")
    t.add_argument("--budget", default="standard", help="quick, standard, thorough or a number of evaluations")
    t.add_argument("--level", type=int, default=None, help="character level to score at (default: 36 for an endgame build)")
    t.add_argument("--gear-set", default=None, help="name of the gear set to start from (default: the active one)")
    t.add_argument("--engine", default=None); t.add_argument("--role", default=None)
    t.add_argument("--allow-type-change", action="store_true", help="also consider weapons or armour of another type than the worn kit")
    t.add_argument("--augments", choices=("fixed", "search"), default="fixed", help="search: the engine also chooses augments on unlocked slots")
    t.add_argument("--json", action="store_true")
    u = sub.add_parser("upgrades", help="the few gear changes that help a build most, picked one after the other from the gear it wears (evidence D)")
    u.add_argument("file")
    u.add_argument("--top", type=int, default=3, help="changes to pick (default 3)")
    u.add_argument("--role", default=None, help="objective of the search: caster (damage), dc_caster (save DC), melee, ranged, tank... (default: derived from the engine, said in the output)")
    u.add_argument("--content", default=None, help="role floors: leveling, solo_r1_r3, solo_r4_r7, solo_r8_r10, raid (default: leveling below level 36, solo_r4_r7 from 36)")
    u.add_argument("--level", type=int, default=None, help="character level (default: the build's own level; no item above it is proposed)")
    u.add_argument("--workers", type=int, default=None, help="parallel evaluations (default 4); the answer does not depend on it")
    u.add_argument("--fast", action="store_true", help="the sheet DPS model (credits every element, faster) instead of the build's own spells")
    u.add_argument("--rotation", default=None, help="the build's spells, comma-separated (see gearopt --rotation); default: the build's own")
    u.add_argument("--craft", action="store_true", help="also propose Cannith Crafted items (their affixes are not chosen here)")
    u.add_argument("--no-raid", action="store_true", help="leave out items whose every source is a raid")
    u.add_argument("--no-rare-chest", action="store_true", help="leave out items whose every source is a (Rare) chest")
    u.add_argument("--verify", action="store_true", help="also evaluate the build before and after each step through the public report (slower)")
    u.add_argument("--json", action="store_true")
    q = sub.add_parser("questionnaire", help="questions to a ranked list of published builds (no engine, no LLM)")
    q.add_argument("--answers", metavar="FILE.json", help="answers {node id: answer}; without it the questions are asked on the terminal")
    q.add_argument("--limit", type=int, default=10, help="builds to list (default 10)")
    q.add_argument("--no-shortlist", action="store_true", help="only the intent, no filtering of published builds")
    q.add_argument("--json", action="store_true", help="print the JSON result")
    e = sub.add_parser("export-items", help="write the items catalogue (JSON) searched by the static page app/index.html")
    e.add_argument("out", nargs="?", default="-", help="output file (default: standard output)")
    a = ap.parse_args(argv)
    if a.cmd == "export-items":
        try:
            export_items = _optional("items", "export-items").export_items
        except ServiceError as exc:
            print(f"error [{exc.code}]: {exc}", file=sys.stderr)
            return 2
        text = json.dumps(export_items(), ensure_ascii=False, separators=(",", ":"))
        if a.out == "-":
            print(text)
        else:
            Path(a.out).write_text(text, encoding="utf-8")
            print(f"wrote {a.out}")
        return 0
    if a.cmd == "topgear":
        return _topgear_cmd(a)
    if a.cmd == "upgrades":
        return _upgrades_cmd(a)
    if a.cmd in ("sheet", "levels"):
        from . import charsheet
        try:
            if a.cmd == "sheet":
                res = charsheet.sheet(_read(a.file), scenario=a.scenario)
                text = charsheet.format_sheet
            else:
                res = charsheet.levels(_read(a.file), engine=a.engine, role=a.role, leveling_reaper=a.leveling_reaper, reaper_points=a.reaper_points)
                text = charsheet.format_levels
        except ServiceError as exc:
            print(f"error [{exc.code}]: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(res, indent=1, ensure_ascii=False) if a.json else text(res))
        return 0
    try:
        if a.cmd == "questionnaire":
            return _run_questionnaire(a)
        if a.cmd == "report":
            res = report(_read(a.file), scenario=a.scenario, engine=a.engine, role=a.role, show_group=a.show_group, leveling=a.leveling,
                         leveling_reaper=a.leveling_reaper, reaper_points=a.reaper_points, reaper_skull_scores=a.reaper_skull_scores)
            page = lambda: html_mod.render_report(res)
            text = _summary
        else:
            res = compare(_read(a.file_a), _read(a.file_b), scenario=a.scenario, engine=a.engine, role=a.role,
                          leveling_reaper=a.leveling_reaper, reaper_points=a.reaper_points)
            page = lambda: html_mod.render_comparison(res)
            text = _compare_text
    except ServiceError as exc:
        print(f"error [{exc.code}]: {exc}", file=sys.stderr)
        return 2
    except EOFError:
        print("error [bad_request]: the input ended before the questionnaire was complete\nFix: answer every question or pass --answers file.json", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(res, indent=1, ensure_ascii=False, sort_keys=False))
    elif a.html:
        try:
            Path(a.html).parent.mkdir(parents=True, exist_ok=True)
            Path(a.html).write_text(page(), encoding="utf-8")
        except OSError as exc:
            print(f"error [bad_request]: cannot write {a.html}: {exc.strerror}\nFix: give --html a path in a folder you can write to", file=sys.stderr)
            return 2
        print(f"wrote {a.html}")
    else:
        print(text(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
