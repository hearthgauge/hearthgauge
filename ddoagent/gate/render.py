"""The delivered record and the Markdown (design 5.6, 5.7): ``_base_record`` / ``_build_record``, ``render_markdown`` (deterministic) and the
KB-origin lookup.  Depends on ``base``, ``metrics``, ``labels``, ``runs``, ``claims``.
"""
from __future__ import annotations

import dataclasses
import re
import time

from .base import _gate_pkg, GATE_VERSION
from .metrics import _dig, _display, METRICS, TABLE_METRICS
from .labels import ALWAYS_LIMITS, FLAG_LABELS, FLAG_LABELS_FR, LIMITATION_LABELS, ROLE_LABELS, STRINGS
from .runs import _Env, _norm_kb, _rel, _sha256, _tools
from .claims import _lv_facts


_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u2190-\u21FF\u2300-\u23FF\u25A0-\u25FF]")


def _no_emoji(text):
    """Published build titles carry emoji; the delivered Markdown does not (M5-13)."""
    if not isinstance(text, str):
        return text
    return re.sub(r"\s{2,}", " ", _EMOJI_RE.sub("", text)).strip()


def _kb_origin(run: dict, seed_id) -> dict | None:
    if not seed_id:
        return None
    name = None
    for row in (run.get("published_pool") or []):
        if str(row.get("id", "")).startswith(str(seed_id)):
            name = row.get("name")
    out = {"kb_id": str(seed_id), "url": None, "author": None, "game_update": None, "name": _no_emoji(name)}
    try:
        import ddobh
        rows = [b for b in ddobh.load_index() if str(b.get("id", "")).startswith(str(seed_id))]
        if rows:
            b = rows[0]
            out.update(kb_id=str(b["id"])[:8], url=b.get("url"), author=_no_emoji(b.get("author")), game_update=b.get("game_update"), name=_no_emoji(b.get("name") or name))
    except Exception:       # noqa: BLE001, S110 - the KB is optional for the renderer; silent on purpose
        pass
    return out


def _base_record(answer, env: _Env, status: str) -> dict:
    return {"gate_version": GATE_VERSION, "versions_key": _gate_pkg()._versions_key(), "answer_id": env.answer_id, "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "status": status, "language": answer["language"], "request": env.request, "access": env.access, "intent": None, "summary": answer["summary"],
            "proposals": [], "short_reason": None, "refusal": None, "runs": {}, "kb_seen": sorted(env.kb_seen), "kb_numbers": sorted(str(x) for x in env.kb_numbers),
            "gate_messages": {"errors": [], "warnings": []}, "gate_attempts": 1, "cold_used": env.cold_used, "cold_budget": env.cold_budget}


def _build_record(answer, env: _Env, loaded, pvalues, rendered, verif, warnings, deep) -> dict:
    rec = _base_record(answer, env, answer["status"])
    try:
        declared = answer.get("intent")
        t = _tools()
        if t is not None and hasattr(t, "parse_agent_intent"):
            ai = t.parse_agent_intent(declared)
            rec["intent"] = dataclasses.asdict(ai) if dataclasses.is_dataclass(ai) else dict(declared)
        else:
            rec["intent"] = dict(declared)
    except Exception:       # noqa: BLE001 - a declared intent the tools parser rejects falls back to the raw dict
        rec["intent"] = dict(answer.get("intent") or {})
    rec["summary"] = rendered["summary"]
    rec["short_reason"] = answer.get("short_reason") if answer["status"] == "short" else None
    props, tmpl = [], []
    for i, (p, ld) in enumerate(zip(answer["proposals"], loaded)):
        v = verif.get((ld.run_id, ld.proposal_id), {})
        vals = pvalues[i]
        r = rendered["proposals"][i]
        build_rel = _rel(ld.build_path)
        props.append({"run_id": ld.run_id, "proposal_id": ld.proposal_id, "fingerprint": ld.pjson.get("fingerprint"), "title": r.get("title", p["title"]),
                      "explanation": r.get("explanation", p["explanation"]), "best_for": r.get("best_for"), "tradeoffs": r.get("tradeoffs"),
                      "citations": sorted({_norm_kb(c) for c in p.get("citations") or []}), "kb_origin": _kb_origin(ld.run, ld.pjson.get("seed_id")),
                      "values": vals, "display": {k: _display(k, x) for k, x in vals.items() if x is not None},
                      "verdict": _dig(ld.pjson, "verdict", "verdict"), "verdict_level": _dig(ld.pjson, "verdict", "level"), "flags": list(ld.pjson.get("flags") or []),
                      "role": ld.pjson.get("role"), "requires_line": _dig(ld.pjson, "requires", "line"), "limitations": list(ld.pjson.get("limitations") or ld.run.get("limitations") or []),
                      "build_file": build_rel, "build_sha256": _sha256(ld.build_bytes),
                      "gate": {"legal": bool(v.get("legal_ok")), "ddodata_errors": v.get("ddodata_errors"), "vector_equal": bool(v.get("vector_equal")) and bool(v.get("fingerprint_equal")),
                               "deep": bool(deep), "tier2_equal": v.get("tier2_equal")}})
        lvf = _lv_facts(ld)
        if lvf is not None:
            from ddoagent import leveling_tool as _lt
            rows, runs = _lt.plan_rows(lvf["_sc"])
            props[-1]["leveling"] = {"profile": lvf["profile"], "trust_rung": lvf["trust_rung"], "online_level": lvf["online_level"], "pass": lvf["pass"],
                                     "dead_zones": [list(z) for z in lvf["dead_zones"]], "class_order": runs, "rows": rows}
        tmpl.append({k: p.get(k) for k in ("title", "explanation", "best_for", "tradeoffs")})
    rec["proposals"] = props
    rec["templates"] = {"summary": answer["summary"], "proposals": tmpl}
    for ld in loaded:
        rec["runs"].setdefault(ld.run_id, {"root": _rel(ld.run_dir.parent), "short": bool(ld.run.get("short")), "n_delivered": ld.n_delivered})
    rec["gate_messages"] = {"errors": [], "warnings": [m.to_dict() for m in warnings]}
    return rec


def _flag_label(flag: str, lang: str) -> str:
    table = FLAG_LABELS_FR if lang == "fr" else FLAG_LABELS
    return table.get(flag) or FLAG_LABELS.get(flag) or flag


def render_markdown(record: dict, runs: dict | None = None) -> str:
    """Deterministic Markdown of a delivered record (design 5.7), in the record's language. ``runs`` is accepted for API compatibility (unused)."""
    lang = record.get("language") if record.get("language") in STRINGS else "en"
    S = STRINGS[lang]
    summary = record.get("summary") or ""
    head = re.split(r"(?<=[.!?])\s", summary.strip(), 1)[0] if summary.strip() else ""
    out = [f"# {head}", ""]
    if record.get("status") == "refused":
        ref = record.get("refusal") or {}
        out += [summary, "", f"**{S['refused']}** ({S['code']}: `{ref.get('code')}`)", "", ref.get("reason") or "", ""]
        return "\n".join(out).rstrip() + "\n"
    out += [summary, ""]
    tier = (record.get("intent") or {}).get("content") or record.get("access")
    if tier in S.get("tier", {}):
        out += [f"*{S['tier'][tier]}*", ""]
    if record.get("status") == "short":
        out += [f"**{S['short_head']}.** {S['short_why']}: {record.get('short_reason') or ''}", ""]
    for k, p in enumerate(record.get("proposals") or [], 1):
        out += _proposal_markdown(k, p, S, lang)
    out += [f"## {S['notes']}", ""] + [f"- {x}" for x in S["notes_body"]] + [""]
    return "\n".join(out).rstrip() + "\n"


def _proposal_markdown(k: int, p: dict, S: dict, lang: str) -> list:
    """The Markdown lines of one delivered proposal."""
    tag = str(p.get("proposal_id", "")).split("-", 1)[-1]
    role = ROLE_LABELS.get(tag, (tag, tag))[1 if lang == "fr" else 0]
    out = [f"## {k}. {p.get('title')} (`{p.get('run_id')}/{p.get('proposal_id')}`, {role})", "", p.get("explanation") or "", ""]
    extra = []
    if p.get("best_for"):
        extra.append(f"**{S['best_for']}:** {p['best_for']}")
    if p.get("tradeoffs"):
        extra.append(f"**{S['tradeoffs']}:** {p['tradeoffs']}")
    if extra:
        out += ["  ".join(extra), ""]
    out += _metric_table_lines(p, S, lang)
    g = p.get("gate") or {}
    gate_txt = S["gate_ok"].format(n=g.get("ddodata_errors") if g.get("ddodata_errors") is not None else 0) if g.get("deep", True) else S["gate_shallow"]
    out += [f"**{S['verdict']}:** {p.get('verdict')} ({S['verdict_of']} {p.get('verdict_level')}). **{S['gate']}:** {gate_txt}.", ""]
    out += _origin_lines(p.get("kb_origin"), S, lang)
    lv = p.get("leveling")
    if lv:
        out += _leveling_lines(lv, S)
    out += _flag_and_limit_lines(p, S, lang)
    return out


def _metric_table_lines(p: dict, S: dict, lang: str) -> list:
    out = [f"| {S['metric']} | {S['value']} |", "|---|---|"]
    disp = p.get("display") or {}
    for name in TABLE_METRICS:
        if name in disp:
            suffix = "%" if METRICS[name].unit == "percent" else ""
            out.append(f"| {METRICS[name].meaning(lang)} (`{name}`) | {disp[name]}{suffix} |")
    out.append("")
    return out


def _origin_lines(ko: dict | None, S: dict, lang: str) -> list:
    """The "derived from" line: the published build the proposal comes from, or the no-origin text."""
    if not ko:
        return [f"**{S['derived']}:** {S['no_origin']}", ""]
    bits = [str(ko.get("name") or ko.get("kb_id"))]
    if ko.get("author"):
        bits.append(f"{'par' if lang == 'fr' else 'by'} {ko['author']}")
    if ko.get("game_update"):
        bits.append(str(ko["game_update"]))
    if ko.get("url"):
        bits.append(str(ko["url"]))
    return [f"**{S['derived']}:** " + ", ".join(bits) + f" (`{ko.get('kb_id')}`)", ""]


def _leveling_lines(lv: dict, S: dict) -> list:
    """The leveling section of a proposal: disclosures, online level, dead zones and the per-level table."""
    zs = ", ".join(f"{a}-{b}" if a != b else str(a) for a, b in lv.get("dead_zones") or []) or S["lv_none"]
    on = f"{S['lv_online']} {lv['online_level']}." if lv.get("online_level") is not None else S["lv_never"]
    out = [f"### {S['lv_head']}", "", f"*{S['lv_no_monster']}*", f"*{S['lv_report']}*", "", f"{on} {S['lv_dead']}: {zs}.", "",
           "| " + " | ".join(S["lv_cols"]) + " |", "|" + "---|" * len(S["lv_cols"])]
    for r in lv.get("rows") or []:
        out.append(f"| {r['level']} | {r['class']} | {r['state']} | {'; '.join(r.get('feats') or [])} | {'; '.join(r.get('ap') or [])} |")
    out.append("")
    return out


def _flag_and_limit_lines(p: dict, S: dict, lang: str) -> list:
    out = [f"**{S['flags']}:**"]
    for f in p.get("flags") or []:
        out.append(f"- `{f}`: {_flag_label(f, lang)}")
    if p.get("requires_line"):
        out.append(f"- {S['requires']}: {p['requires_line']}")
    out.append("")
    out += [f"**{S['limits']}:**"]
    for lim in p.get("limitations") or []:
        lab = LIMITATION_LABELS.get(lim)
        out.append(f"- {lab[1 if lang == 'fr' else 0] if lab else lim}")
    out += [f"- {ALWAYS_LIMITS[1 if lang == 'fr' else 0]}", ""]
    return out
