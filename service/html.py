"""Static HTML rendering of a ``report`` or ``comparison`` dict: one file, inline CSS, light/dark, no script, no network.

Every figure carries its evidence letter (a badge) and the page repeats that no figure is an absolute DPS. Everything coming from the
report is escaped. The data version of ``data/DATA-VERSION.json`` is shown in the footer, with an age notice beyond 90 days (the age
is computed at render time, so it is not part of the deterministic report).
"""
from __future__ import annotations

import datetime as _dt
from html import escape as _e

STALE_DAYS = 90
CSS = """
:root{--bg:#fafaf7;--fg:#1c1c1a;--mut:#62625c;--card:#fff;--line:#dcdcd2;--acc:#1f4e8c;--warn:#8a5a00;
--E:#1d6b3a;--M:#1f4e8c;--C:#8a5a00;--D:#8c2f2f}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#15161a;--fg:#e8e8e2;--mut:#a0a09a;--card:#1d1f25;--line:#34363e;
--acc:#8db7ee;--warn:#e0b050;--E:#6fcf93;--M:#8db7ee;--C:#e0b050;--D:#ee8a8a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif}
main{max-width:60rem;margin:0 auto;padding:1rem}h1{font-size:1.5rem;margin:.5rem 0}h2{font-size:1.15rem;margin:1.5rem 0 .5rem}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:.75rem 1rem;margin:.75rem 0}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:.35rem .5rem;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mut);font-weight:600;font-size:.85rem}td.n{font-variant-numeric:tabular-nums;white-space:nowrap}
.ev{display:inline-block;min-width:1.4em;text-align:center;border:1px solid currentColor;border-radius:4px;font-size:.75rem;font-weight:700;margin-left:.4em;padding:0 .2em}
.ev-E{color:var(--E)}.ev-M{color:var(--M)}.ev-C{color:var(--C)}.ev-D{color:var(--D)}
.tag{border:1px solid var(--acc);color:var(--acc);border-radius:4px;padding:0 .35em;font-size:.8rem}
.st{display:inline-block;border-radius:4px;padding:0 .35em;font-size:.8rem;font-weight:600;border:1px solid currentColor}
.st-exists{color:var(--E)}.st-partial{color:var(--C)}.st-not_rated{color:var(--mut)}tr.cur td{background:color-mix(in srgb,var(--acc) 10%,transparent)}
.warn{color:var(--warn)}.mut{color:var(--mut)}.scroll{overflow-x:auto}details summary{cursor:pointer}
@media (max-width:30rem){main{padding:.5rem}}
"""


def _fmt(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ") if abs(x) >= 100 else f"{x:.3g}"


def fig(n: dict) -> str:
    """A Number object as ``value [lo - hi] unit`` followed by its evidence badge."""
    txt = _fmt(n["value"])
    if "lo" in n and "hi" in n:
        txt += f' <span class="mut">({_fmt(n["lo"])} to {_fmt(n["hi"])})</span>'
    unit = f' <span class="mut">{_e(n["unit"])}</span>'
    note = f' <span class="mut">{_e(n["note"])}</span>' if n.get("note") else ""
    return f'{txt}{unit}{note}<span class="ev ev-{_e(n["evidence"])}" title="evidence {_e(n["evidence"])}">{_e(n["evidence"])}</span>'


def _age_notice(dv: dict, today) -> str:
    try:
        d = _dt.date.fromisoformat(dv["refreshed_on"])
    except ValueError:
        return ""
    days = (today - d).days
    if days > STALE_DAYS:
        return f'<p class="warn">Data last refreshed {days} days ago (threshold {STALE_DAYS}): run tools/update_data.py.</p>'
    return ""


def _stamp(rep: dict) -> str:
    """'Computed with data from update X' line from the report's freshness stamp (schema 1.3); a newer ledger entry is named."""
    f = rep.get("freshness")
    if not f:
        return ""
    line = f'Computed with data from game update {_e(f["data_update"])}, refreshed on {_e(f["refreshed_on"])}.'
    if f.get("state") == "behind" and f.get("latest_known_update"):
        line += f' Update {_e(f["latest_known_update"]["number"])} is out ({f["days"]} days): numbers may not match the game yet.'
    elif f.get("state") == "old":
        line += f' Data last refreshed {f["days"]} days ago: numbers may not match the current game update.'
    return f'<p>{line}</p>'


def _footer(rep: dict, today) -> str:
    dv = rep["data_version"]
    legend = "".join(f'<li><span class="ev ev-{k}">{k}</span> {_e(v)}</li>' for k, v in rep.get("evidence_legend", {}).items())
    notes = "".join(f"<li>{_e(n)}</li>" for n in rep["notices"])
    return (f'<h2>How to read this</h2><div class="card"><ul>{notes}</ul><ul style="list-style:none;padding:0">{legend}</ul></div>'
            f'<footer class="mut"><p>Data: DDO Builder {_e(dv["ddobuilder_sha"][:10])}, game update {_e(dv["game_update"])} '
            f'({_e(dv["game_update_date"])}), refreshed on {_e(dv["refreshed_on"])}; engine {_e(rep["engine_version"])}; '
            f'schema {_e(rep["schema_version"])}.</p>{_stamp(rep)}{_age_notice(dv, today)}</footer>')


def _page(title: str, body: str) -> str:
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="color-scheme" content="light dark"><title>{_e(title)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>')


def render_report(rep: dict, today: _dt.date | None = None) -> str:
    today = today or _dt.date.today()
    b, en, ro = rep["build"], rep["engine"], rep["role"]
    classes = ", ".join(f'{_e(c["name"])} {c["levels"]}' for c in b["classes"])
    amb = ' <span class="warn">(the ranking of engine families is ambiguous)</span>' if en["proposal_ambiguous"] else ""
    head = (f'<h1>{_e(b["name"] or "Unnamed build")}</h1><p class="mut">{_e(b["race"])} · level {b["level"]} · {classes}</p>'
            f'<div class="card"><p>Engine: <strong>{_e(en["value"])}</strong> <span class="tag">{_e(en["label"])}</span>{amb}<br>'
            f'Role: <strong>{_e(ro["value"])}</strong> <span class="tag">{_e(ro["label"])}</span></p>'
            f'<p class="mut">Labelled-confidence comparator: no absolute DPS, no percentage.</p></div>')
    if not rep["scored"]:
        body = (head + f'<div class="card"><p><strong>Not rated.</strong> {_e(rep["not_scored"]["reason"])}</p></div>'
                + _rules(rep) + _not_rated(rep) + _matrix(rep))
        return _page(f'Report: {b["name"]}', body + _footer(rep, today))
    rows = "".join(f'<tr><td>{_e(n)}</td><td class="n">{fig(s["dps_rel"])}</td><td class="n">{fig(s["skull_solo_current"])}</td></tr>'
                   for n, s in rep["scenarios"].items())
    scen = (f'<h2>Scenarios</h2><div class="card scroll"><table><tr><th>Scenario</th><th>Relative index (engine {_e(en["value"])})</th>'
            f'<th>Held skull, solo current</th></tr>{rows}</table></div>')
    d = rep["detail"]
    srows = "".join(f'<tr><td class="n">{s["rank"]}</td><td>{_e(s["name"])}<br><span class="mut">{_e(s["note"])}</span></td>'
                    f'<td>{_e(s["element"])}</td><td class="n">{fig(s["value"])}</td></tr>' for s in d["sources"])
    src = (f'<h2>Breakdown by source ({_e(d["scenario"])})</h2><div class="card scroll"><table><tr><th>Rank</th><th>Source</th><th>Element</th>'
           f'<th>Value</th></tr>{srows}</table></div>')
    ehp = "".join(f'<tr><td>{k}</td><td class="n">{fig(v)}</td></tr>' for k, v in d["ehp"].items())
    sk = rep["skull_held"]
    grp = sk["group"]
    group_html = (f'<p>Group context, held skull (D, not checked against in-game sheets): {fig(grp)}</p>' if not grp["hidden_by_default"] else
                  f'<details><summary>Group context (not checked against in-game sheets, hidden by default)</summary><p class="n">{fig(grp)}</p></details>')
    surv = (f'<h2>Survivability</h2><div class="card"><table><tr><th>Effective HP</th><th></th></tr>{ehp}</table>'
            f'{group_html}</div>')
    unm = "".join(f"<li>{_e(u)}</li>" for u in d["unmodelled"]) or "<li>none</li>"
    un = f'<h2>Not modelled</h2><div class="card"><ul>{unm}</ul></div>'
    conf = rep["confidence"]
    reasons = "".join(f"<li>{_e(r)}</li>" for r in conf["reasons"])
    wr = "".join(f"<li>{_e(w)}</li>" for w in rep["warnings"])
    cf = (f'<h2>Confidence</h2><div class="card"><p>Level: <strong>{_e(conf["level"])}</strong></p><ul>{reasons}</ul>'
          + (f'<details><summary>Warnings ({len(rep["warnings"])})</summary><ul>{wr}</ul></details>' if wr else "") + "</div>")
    return _page(f'Report: {b["name"]}', head + scen + _as_played(rep) + src + surv + _leveling(rep) + _leveling_reaper(rep) + _rules(rep) + _not_rated(rep) + _matrix(rep) + un + cf + _footer(rep, today))


def _as_played(rep: dict) -> str:
    """The as-played block (schema 1.4): the headline P_played figure, its confidence flag computed on the upper bounds, the unpriced and
    excluded shares, and the mechanics ledger (hidden by default). Empty when the report has no as-played fields (older reports)."""
    if rep.get("dps_played") is None and rep.get("unpriced_share_high") is None:
        return ""
    conf = rep.get("confidence") or {}
    parts = []
    if rep.get("dps_played"):
        parts.append(f'<p>As played (P_played, model units): {fig(rep["dps_played"])}</p>')
    if conf.get("headline_level"):
        up = conf.get("upper_unsourced_share")
        parts.append(f'<p>Headline confidence: <strong>{_e(conf["headline_level"])}</strong>'
                     + (f' · interval {_e(conf.get("interval_flag") or "")}' if conf.get("interval_flag") else "")
                     + (f' · unsourced part of the upper bound {fig(up)}' if up else "") + "</p>")
    for key, label in (("unpriced_share_low", "Unpriced mechanics, lower bound"), ("unpriced_share_high", "Unpriced mechanics, upper bound"),
                       ("excluded_share", "D-parameter part of the figure")):
        if rep.get(key):
            parts.append(f'<p>{label}: {fig(rep[key])}</p>')
    parts.append(f'<p class="mut">Play: {_e(rep.get("play_source") or "-")} · gear: {_e(rep.get("gear_source") or "-")}'
                 + (" · stale build" if rep.get("stale") else "") + "</p>")
    led = (rep.get("detail") or {}).get("ledger")
    if led:
        rows = "".join(f'<tr><td>{_e(e["name"])}<br><span class="mut">{_e(e.get("reason") or "")}</span></td><td>{_e(e["status"])}</td>'
                       f'<td class="n">{fig(e["share"]) if e.get("share") else "-"}</td></tr>' for e in led["entries"])
        t = led["totals"]
        tot = "".join(f'<tr><td>{_e(k)}</td><td></td><td class="n">{fig(t[k])}</td></tr>'
                      for k in ("figure", "priced_share", "unpriced_share_low", "unpriced_share_high", "excluded_share") if isinstance(t.get(k), dict))
        parts.append(f'<details><summary>Mechanics ledger ({len(led["entries"])} entries)</summary><div class="scroll"><table>'
                     f'<tr><th>Mechanic</th><th>Status</th><th>Share of the figure</th></tr>{rows}{tot}</table></div>'
                     f'<p class="mut">Ledger confidence: {_e(led["confidence"]["level"])} · upper bound {fig(led["confidence"]["upper_unpriced_share"])}</p></details>')
    return f'<h2>As played</h2><div class="card">{"".join(parts)}</div>'


_STATUS = {"exists": "exists", "partial": "partial", "not_rated": "not rated"}
_COLS = {"endgame_reaper_solo": "Endgame Reaper, solo", "endgame_reaper_group": "Endgame Reaper, group",
         "leveling_difficulty": "Leveling, solo on Reaper 1", "leveling_reaper": "Leveling Reaper", "leveling_group": "Group leveling"}


def _matrix(rep: dict) -> str:
    m = rep["rating_matrix"]
    head = "".join(f"<th>{_e(_COLS.get(c, c))}</th>" for c in m["columns"])
    rows = ""
    for role, cells in m["rows"].items():
        tds = ""
        for c in m["columns"]:
            x = cells[c]
            ev = f'<span class="ev ev-{_e(x["evidence"])}" title="evidence {_e(x["evidence"])}">{_e(x["evidence"])}</span>' if x["evidence"] else ""
            tds += f'<td><span class="st st-{_e(x["status"])}">{_STATUS[x["status"]]}</span>{ev}<br><span class="mut">{_e(x["reason"])}</span></td>'
        cur = ' class="cur"' if role == m["role"] else ""
        rows += f"<tr{cur}><th>{_e(role)}</th>{tds}</tr>"
    leg = " · ".join(f'{_STATUS[k]} : {_e(v)}' for k, v in m["legend"].items())
    return (f'<h2>Rating matrix</h2><div class="card scroll"><table><tr><th>Role</th>{head}</tr>{rows}</table>'
            f'<p class="mut">{leg}. The row of the role of this build is highlighted.</p></div>')


def _rules(rep: dict) -> str:
    """Rule check card: findings of ``legal.py``, errors first. Wording: 'no problem found in the rules we check', never 'legal'."""
    r = rep.get("rules")
    if not r:
        return '<h2>Rule check</h2><div class="card"><p class="mut">Rule check: not available in this version.</p></div>'
    if r["status"] == "not_checked":
        return f'<h2>Rule check</h2><div class="card"><p class="mut">Not checked. {_e(r.get("reason", ""))}</p></div>'
    n = r["counts"]["error"] + r["counts"]["warn"]
    head = "No problem found in the rules we check." if n == 0 else (f"{n} problem found." if n == 1 else f"{n} problems found.")
    rows = "".join(f'<li><strong>{_e(c["severity"])}</strong> <span class="ev ev-{_e(c["evidence"])}" title="evidence {_e(c["evidence"])}">{_e(c["evidence"])}</span> '
                   f'{_e(c["text"])}</li>' for c in r["checks"])
    return f'<h2>Rule check</h2><div class="card"><p><strong>{head}</strong></p><ul>{rows}</ul></div>'


def _not_rated(rep: dict) -> str:
    items = "".join(f'<li><strong>{_e(n["label"])}</strong>: not rated. <span class="mut">{_e(n["reason"])}</span></li>' for n in rep["not_rated"])
    return f'<h2>Not rated</h2><div class="card"><ul>{items}</ul></div>'


def _zone_levels(a: int, b: int) -> str:
    return f"level {a}" if a == b else f"levels {a} to {b}"


def _leveling(rep: dict) -> str:
    lv = rep["leveling"]
    if lv["status"] != "computed":
        lab = "Not rated." if lv["status"] == "not_rated" else "Not computed."
        return f'<h2>Leveling</h2><div class="card"><p><strong>{lab}</strong> {_e(lv["reason"])}</p></div>'
    rows = ""
    for x in lv["levels"]:
        cell = f'<span class="mut">{_e(x["reason"])}</span>' if x["masked"] else fig(x["S_final"])
        rows += f'<tr><td class="n">{x["level"]}</td><td>{cell}</td><td>{_e(x["driver"] or "")}</td></tr>'
    zones = "".join(f'<li>{_zone_levels(*z["levels"])}: ' + (_e(z["reason"]) if z["masked"] else f'criterion {_e(z["driver"])}') + "</li>"
                    for z in lv["dead_zones"]) or "<li>none</li>"
    notes = "".join(f"<li>{_e(n)}</li>" for n in lv["notes"])
    return (f'<h2>Leveling ({_e(lv["difficulty"])})</h2><div class="card"><p>G : {fig(lv["G"])}</p><ul>{notes}</ul>'
            f'<details><summary>By level</summary><div class="scroll"><table><tr><th>Level</th><th>Index</th><th>Engine criterion</th></tr>{rows}</table></div></details>'
            f'<p>Dead zones:</p><ul>{zones}</ul></div>')


def _reach_span(lo: float, hi: float) -> str:
    """"R2 to R4" (one label when equal); 0 = none (not even R1), -1 = below Elite."""
    short = lambda v: f"R{v:.0f}" if v > 0 else ("none" if v == 0 else "below Elite")
    return short(lo) if lo == hi else f"{short(lo)} to {short(hi)}"


def _leveling_reaper(rep: dict) -> str:
    """Solo Reaper leveling: level band -> highest solo skull held, with the evidence badge and the ``uncalibrated`` notice."""
    lv = rep.get("leveling_reaper")
    if not lv:
        return ""
    notice = '<p class="warn"><strong>Not fitted.</strong> Evidence D, not checked against in-game sheets: a model assumption, not a measurement. Group: not rated.</p>'
    if lv["status"] != "computed":
        lab = "Not rated." if lv["status"] == "not_rated" else "Not computed."
        return f'<h2>Reaper leveling, solo</h2><div class="card"><p><strong>{lab}</strong> {_e(lv["reason"])}</p></div>'
    rows = ""
    for b in lv["bands"]:
        det = " · ".join(f'L{x["level"]} : {_reach_span(x["reach_lo"]["value"], x["reach_hi"]["value"])}' for x in b["by_level"])
        rows += (f'<tr><td class="n">{b["levels"][0]} to {b["levels"][1]}</td><td class="n">{_e(b["label"])}'
                 f'<span class="ev ev-{_e(b["reach"]["evidence"])}" title="evidence {_e(b["reach"]["evidence"])}">{_e(b["reach"]["evidence"])}</span></td>'
                 f'<td class="n">{b["limiting_level"]}</td><td class="mut">{_e(det)}</td></tr>')
    notes = "".join(f"<li>{_e(n)}</li>" for n in lv["notes"])
    skull = ""
    if lv["skull_scores"]:
        lv_nums = sorted({x["level"] for sk in lv["skull_scores"] for x in sk["levels"]})
        head = "".join(f'<th class="n">L{L}</th>' for L in lv_nums)
        body = ""
        for sk in lv["skull_scores"]:
            by = {x["level"]: x for x in sk["levels"]}
            body += f'<tr><th>{_e(sk["skull"])}</th>' + "".join(
                f'<td class="n">{_fmt(by[L]["S_final"]["value"])}</td>' if L in by else "<td></td>" for L in lv_nums) + "</tr>"
        skull = (f'<details><summary>Scores by skull (model index from 0 to 100, evidence D<span class="ev ev-D">D</span>)</summary>'
                 f'<div class="scroll"><table><tr><th>Skull</th>{head}</tr>{body}</table></div></details>')
    return (f'<h2>Reaper leveling, solo (points {_e(lv["points_profile"])})</h2><div class="card">{notice}'
            f'<p>Highest skull held per level band, from the high to the low damage anchor ("R a to R b", a sensitivity to that one constant, not an uncertainty): <span class="tag">not fitted</span></p>'
            f'<div class="scroll"><table><tr><th>Level band</th><th>Highest skull, solo</th><th>Limiting level</th><th>By level</th></tr>{rows}</table></div>'
            f'<ul>{notes}</ul>{skull}</div>')


_DIR = {"a_higher": "A higher", "b_higher": "B higher", "equal": "equal"}


def _compare_leveling_reaper(cmp: dict) -> str:
    lv = cmp.get("leveling_reaper")
    if not lv:
        return ""
    if lv["status"] != "compared":
        return f'<h2>Reaper leveling, solo</h2><div class="card"><p class="mut">{_e(lv["reason"])}</p></div>'
    rows = "".join(f'<tr><td class="n">{b["levels"][0]} to {b["levels"][1]}</td><td>{_DIR[b["direction"]]}</td>'
                   f'<td class="n">{_e(b["label_a"])} → {_e(b["label_b"])}<span class="ev ev-D">D</span></td></tr>' for b in lv["bands"])
    return (f'<h2>Reaper leveling, solo</h2><div class="card scroll"><p class="warn"><strong>Not fitted.</strong> Direction only, evidence D.</p>'
            f'<table><tr><th>Level band</th><th>Direction</th><th>Highest skull A → B</th></tr>{rows}</table></div>')


def render_comparison(cmp: dict, today: _dt.date | None = None) -> str:
    today = today or _dt.date.today()
    body = f'<h1>Comparison A / B</h1><p class="mut">Scenario {_e(cmp["scenario"])} · engine {_e(cmp["engine"])} · direction and rank only.</p>'
    if not cmp["comparable"]:
        body += f'<div class="card"><p class="warn"><strong>Not comparable.</strong> {_e(cmp["reason"])}</p></div>'
    else:
        o, k = cmp["overall"], cmp["skull_solo_current"]
        ov = "the engine intervals overlap" if o["intervals_overlap"] else "intervals are separate"
        body += (f'<div class="card"><p>Relative index: <strong>{_DIR[o["direction"]]}</strong> ({ov})'
                 f'<span class="ev ev-{o["evidence"]}">{o["evidence"]}</span></p>'
                 f'<p>Held skull: <strong>{_DIR[k["direction"]]}</strong>'
                 f'{" (within the tolerance of ± 3 skulls)" if k["within_tolerance"] else ""}<span class="ev ev-{k["evidence"]}">{k["evidence"]}</span></p></div>')
        rows = "".join(f'<tr><td class="n">{s["delta_rank"]}</td><td>{_e(s["name"])}</td><td>{_DIR[s["direction"]]}</td>'
                       f'<td class="n">{s["rank_a"]} → {s["rank_b"]}<span class="ev ev-{s["evidence"]}">{s["evidence"]}</span></td></tr>'
                       for s in cmp["sources"])
        body += _compare_leveling_reaper(cmp) + (f'<h2>By source</h2><div class="card scroll"><table><tr><th>Change rank</th><th>Source</th><th>Direction</th><th>Rank A → B</th></tr>'
                 f'{rows}</table></div>')
        for key, lab in (("only_in_a", "Only in A"), ("only_in_b", "Only in B")):
            if cmp[key]:
                body += f'<h2>{lab}</h2><div class="card"><ul>{"".join(f"<li>{_e(n)}</li>" for n in cmp[key])}</ul></div>'
    cmp = dict(cmp, evidence_legend={})
    return _page("Comparison", body + _footer(cmp, today))
