"""Words about access and refusals: access-log summary, advice on a cheaper or richer content tier, short-run reasons and final
diagnostics. Depends on ``params``, ``runstate`` and ``selection``."""
from __future__ import annotations

import collections
import dataclasses
import re

from .. import catalog, moves, objectives
from .params import MIN_PICK_DISTANCE, ROLES
from .selection import _niche, distinct_by_vector
from .runstate import _Run


# --------------------------------------------------------------------------- a short run in plain words (B2, B10, B11)
CONTENT_ORDER = ("f2p", "vip", "premium")      # objectives.CONTENTS; premium owns everything, so nothing sits above it


PACK_NOT_OWNED = re.compile(r"pack (.+?) not owned")


def summarize_access_log(notes: list) -> dict:
    """What ``catalog.conform`` took from a seed to fit the run's content, as counts and names (B2): Alter Dark Gift feats, trees, worn items
    replaced or dropped, and the adventure packs the items came from. ``n`` = number of changes."""
    feats, trees, packs = [], [], set()
    items = collections.Counter()
    gift = 0
    for n in notes or []:
        scope, op = n.get("scope"), n.get("op")
        reason = str(n.get("reason") or "")
        if scope == "feat":
            feats.append(str(n.get("subject")))
            gift += "Alter Dark Gift" in reason
        elif scope == "tree":
            trees.append(str(n.get("subject")))
        elif scope == "gear":
            items["dropped" if op == "drop" else "replaced"] += 1
            m = PACK_NOT_OWNED.search(reason)
            if m:
                packs.add(m.group(1))
    return {"n": len(notes or []), "feats": feats, "alter_dark_gift_feats": gift, "trees": trees, "items_replaced": items["replaced"],
            "items_dropped": items["dropped"], "packs": sorted(packs)}


def describe_access_changes(ch: dict) -> str:
    """The summary of :func:`summarize_access_log` in words: ``4 Alter Dark Gift feat(s), the tree Vistani Knife Fighter, 11 worn item(s) ...``."""
    parts = []
    if ch.get("alter_dark_gift_feats"):
        parts.append(f"{ch['alter_dark_gift_feats']} Alter Dark Gift feat(s)")
    other = len(ch.get("feats") or []) - (ch.get("alter_dark_gift_feats") or 0)
    if other > 0:
        parts.append(f"{other} other feat(s)")
    if ch.get("trees"):
        parts.append("the tree" + ("s " if len(ch["trees"]) > 1 else " ") + ", ".join(ch["trees"]))
    n_items = (ch.get("items_replaced") or 0) + (ch.get("items_dropped") or 0)
    if n_items:
        parts.append(f"{n_items} worn item(s) ({ch.get('items_replaced') or 0} replaced, {ch.get('items_dropped') or 0} dropped)")
    text = ", ".join(parts) or "nothing"
    if ch.get("packs"):
        text += "; packs not owned: " + ", ".join(ch["packs"])
    return text


def _alt_content_report(run: _Run, content: str, ids: list) -> dict:
    """The searched seeds (and the seeds the run's content refused) re-selected at another content level: how many are usable and what
    conforming still takes from them. Uses the public ``catalog.seed_report`` (no search, no evaluation)."""
    alt = dataclasses.replace(run.intent, content=content, seeds=tuple(ids))
    rep = catalog.seed_report(alt, max(6, len(ids)), data=run.data, cold=False)
    usable = [s for s in rep["seeds"] if s["source"] in ("user", "reference", "kb")]
    changed = {s["id"]: len(s.get("access_log") or []) for s in usable}
    return {"content": content, "asked": len(ids), "usable": [s["id"] for s in usable], "changes_per_seed": changed,
            "intact": sorted(i for i, n in changed.items() if n == 0), "refused": [r["id"] for r in rep.get("rejected") or [] if r["id"] in ids]}


def _seed_effects(seeds: list) -> list:
    """Per searched seed: components removed to fit the content, and its tier-1 DPS_rel as published against as searched."""
    effects = []
    for s in seeds:
        ch = s.get("access_changes") or {}
        pub, run_ = (s.get("published") or {}).get("vector"), (s.get("run") or {}).get("vector")
        effects.append({"id": s["id"], "changes": ch.get("n", 0), "what": describe_access_changes(ch) if ch.get("n") else None,
                        "o1_published": pub[0] if pub else None, "o1_searched": run_[0] if run_ else None})
    return effects


def _best_content_option(options: dict) -> str | None:
    """The lowest content level where every usable seed keeps all its components; failing that, the level that keeps the most intact."""
    pick = None
    for c, o in options.items():
        if not o.get("error") and o["usable"] and len(o["intact"]) == len(o["usable"]):
            pick = c
            break
    if pick is None:      # no level keeps everything: the one that keeps the most seeds intact
        scored = [(len(o["intact"]), c) for c, o in options.items() if not o.get("error") and o["usable"]]
        pick = max(scored)[1] if scored else None
    return pick


def _access_why(cur: str, removed: list, refused_access: list, audit_refused: list) -> list:
    """The sentences that say why the content level limited the result."""
    why = []
    for e in removed[:3]:
        drop = ""
        if e["o1_published"] and e["o1_searched"] is not None:
            change = e["o1_searched"] / e["o1_published"] - 1
            change_text = "unchanged" if abs(change) < 0.005 else format(change, "+.0%")
            drop = f"; its tier-1 DPS_rel went from {e['o1_published']:.2f} as published to {e['o1_searched']:.2f} as searched ({change_text})"
        why.append(f"At --access {cur} the seed {e['id']} had {e['changes']} component(s) removed or replaced to fit ({e['what']}){drop}.")
    if refused_access:
        why.append(f"{len(refused_access)} published build(s) were refused outright for race, class or pack access at --access {cur} "
                   f"(for example {refused_access[0]['id']}: {refused_access[0]['reason'][:70]}).")
    if audit_refused:
        why.append("The audit gate asks a pick to match the median of the engine's published builds in at least 80% of 64 simulated worlds; "
                   "those builds are measured with the gear and trees they were published with, so a build that had to give up content to fit "
                   f"--access {cur} starts below that median ({len(audit_refused)} candidate(s) refused by it).")
    return why


def _access_recommendation(run: _Run, pick: str | None, options: dict) -> str | None:
    """The 'Suggested access' sentence with the command to run (None when no level helps)."""
    rec = None
    if pick:
        o = options[pick]
        rec = (f"Suggested access: --access {pick}. Checked, not re-run: selecting the same {o['asked']} seed(s) at {pick} leaves "
               f"{len(o['intact'])} of {len(o['usable'])} usable seed(s) with all their components"
               + (f" ({', '.join(o['intact'][:4])})" if o["intact"] else "") + ", so the search and the audit compare like with like. "
               f"Command: python -m ddoengine.generate --engine {run.intent.engine} --access {pick} --budget-evals {run.budget} --rng {run.intent.rng_seed}")
    return rec


def access_advice(run: _Run, n_delivered: int, withheld: list) -> dict | None:
    """Why the run's access limited the result, and the access that would help (finding B2, user-facing part).

    Applies when the run delivered fewer proposals than asked AND the content is below premium AND (a searched seed had components removed
    to fit the content, or the catalog refused seeds for race / class / pack access, or the audit gate refused picks). Measured, not
    guessed: per searched seed the number of components removed and its tier-1 DPS_rel as published against as searched; then the same
    seeds are re-selected at each higher content level (``catalog.seed_report``) and the lowest level where every usable seed keeps all
    its components is recommended. It does not re-run the search: the sentence says "checked, not re-run", and gives the command."""
    cur = run.intent.content
    if cur not in CONTENT_ORDER or cur == CONTENT_ORDER[-1] or n_delivered >= run.intent.n_proposals:
        return None
    seeds = [s for s in run.st.get("seed_info") or [] if s.get("searched") and s["source"] in ("user", "reference", "kb")]
    effects = _seed_effects(seeds)
    refused_access = [r for r in getattr(run, "rejected_seeds", []) if "not accessible" in r["reason"] or "not owned" in r["reason"]]
    audit_refused = [w for w in withheld if "audit gate" in str(w.get("reason", ""))]
    removed = [e for e in effects if e["changes"]]
    if not (removed or refused_access or audit_refused):
        return None
    ids = sorted({e["id"] for e in effects if not str(e["id"]).startswith("cold")} | {r["id"] for r in refused_access})[:10]
    options = {}
    if ids:
        for c in CONTENT_ORDER[CONTENT_ORDER.index(cur) + 1:]:
            try:
                options[c] = _alt_content_report(run, c, ids)
            except Exception as exc:      # noqa: BLE001 - the advice is informational; a failure leaves the plain facts
                options[c] = {"content": c, "error": f"{type(exc).__name__}: {exc}"}
    pick = _best_content_option(options)
    why = _access_why(cur, removed, refused_access, audit_refused)
    rec = _access_recommendation(run, pick, options)
    return {"content": cur, "seed_effects": effects, "access_refused_seeds": [r["id"] for r in refused_access], "audit_refused": len(audit_refused),
            "options": options, "suggested": pick, "why": why, "suggestion": rec}


def explain_short(run: _Run, n_delivered: int, ev: dict, advice: dict | None) -> list:
    """Plain-words lines for a run that delivered fewer proposals than asked (findings B2, B10, B11): the access advice first, then what each
    kind of refusal means. ``[]`` for a complete run."""
    n = run.intent.n_proposals
    if n_delivered >= n:
        return []
    lines = [f"Why only {n_delivered} of {n} proposals:"]
    if advice:
        lines += ["  " + x for x in advice["why"]]
        if advice.get("suggestion"):
            lines.append("  " + advice["suggestion"])
        elif advice["content"] != CONTENT_ORDER[-1]:
            lines.append("  No higher access level keeps these seeds intact, so the access alone does not explain the result.")
    w = ev.get("withheld") or []
    kinds = collections.Counter(("seed" if "own seed" in str(x["reason"]) else "audit" if "audit gate" in str(x["reason"]) else
                                 "anchor" if "anchor gate" in str(x["reason"]) else "export" if "export" in str(x["reason"]) else "other") for x in w)
    figs = [x["audit"] for x in w if x.get("audit") and "audit gate" in str(x["reason"])]
    if figs:
        cs, med = [f["candidate"] for f in figs], figs[0]["median"]
        lines.append(f"  The audit figures: the {len(figs)} refused candidate(s) reach a DPS_rel of {min(cs):.2f} to {max(cs):.2f} in the default world against a median of "
                     f"{med:.2f} for the engine's published builds ({'set by ' + str(figs[0]['n_pool']) + ' published build(s)' if figs[0]['n_pool'] else 'pool size not recorded'}, "
                     f"{figs[0]['n_anchors']} of them endgame anchor(s)); a pick must match that median in {objectives.RWP_MIN:.0%} of the simulated worlds.")
    if kinds["audit"] and not advice:
        lines.append(f"  {kinds['audit']} candidate(s) were refused by the audit gate: they did not reach the median DPS of the engine's published "
                     "builds in at least 80% of 64 simulated worlds. This is not an ownership limit (the access already owns what the seeds use): "
                     "the search did not find a build that holds up against the published ones for this engine. Try --seeds <id of the best "
                     "published build> or a larger --budget-evals.")
    if kinds["seed"]:
        lines.append(f"  {kinds['seed']} candidate(s) were withheld because the engine prices them at or below the published seed they came from on every "
                     "objective (DPS, survivability, gear independence): the seed itself is the better build, so the search added nothing. "
                     "--seed-gate flag would deliver them with a review flag instead.")
    if kinds["export"]:
        lines.append(f"  {kinds['export']} candidate(s) failed the export checks (the written file did not re-evaluate to the same build).")
    if not w and n_delivered:
        lines.append("  No candidate was refused by a gate: the search reached too few structurally different builds (picks must be at least "
                     f"{MIN_PICK_DISTANCE} apart in race, class split, trees and destinies; the numbers are in the short reason).")
    return lines


_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w])")      # a number standing alone: not the digits inside an id such as b992d454


def refusal_summary(withheld: list, tried: dict | None = None) -> list:
    """The refusals of a selection, one row per role (finding B10): ``[{"role","tried","refused","delivered","reasons":[{"reason","count"}]}]``.

    ``withheld`` = the refused candidates (``{"fp","role","reason"}``), ``tried`` = candidates handed to the gates per role
    (``select_proposals`` fills it; without it the number tried is the number refused). Reasons that differ only by their numbers
    (an audit gate with RWP 0.00 on one candidate and 0.08 on another) are merged and the numbers become a range
    ("RWP 0.00 to 0.08"), so a role that lost four candidates to the same gate is one line, not four. Roles come in design order."""
    rows = {}
    for w in withheld:
        row = rows.setdefault(w["role"], {"role": w["role"], "refused": 0, "reasons": {}})
        row["refused"] += 1
        text = w.get("reason") or "refused"
        key = _NUMBER.sub("#", text)
        row["reasons"].setdefault(key, []).append(_NUMBER.findall(text))
    out = []
    for role in sorted(rows, key=lambda r: (ROLES.index(r) if r in ROLES else len(ROLES), r)):
        row = rows[role]
        n_tried = max((tried or {}).get(role, 0), row["refused"])
        reasons = []
        for key, nums in sorted(row["reasons"].items(), key=lambda kv: (-len(kv[1]), kv[0])):
            parts = key.split("#")
            text = parts[0]
            for pos in range(len(parts) - 1):
                vals = [n[pos] for n in nums if pos < len(n)]
                lo_, hi_ = min(vals, key=float), max(vals, key=float)
                text += (lo_ if lo_ == hi_ else f"{lo_} to {hi_}") + parts[pos + 1]
            reasons.append({"reason": text, "count": len(nums)})
        out.append({"role": role, "tried": n_tried, "refused": row["refused"], "delivered": n_tried - row["refused"], "reasons": reasons})
    return out


def refusal_text(withheld: list, tried: dict | None = None) -> str:
    """One line per role for ``refusal_summary``: ``peak: 4 candidates tried, all refused: audit gate: RWP 0.00 < 0.8``."""
    lines = []
    for r in refusal_summary(withheld, tried):
        why = "; ".join(x["reason"] + (f" (x{x['count']})" if len(r["reasons"]) > 1 else "") for x in r["reasons"])
        n = f"{r['tried']} candidate{'s' if r['tried'] != 1 else ''} tried"
        lines.append(f"{r['role']}: {n}, " + (f"all refused: {why}" if r["delivered"] <= 0 else f"{r['refused']} refused ({why}), {r['delivered']} delivered"))
    return "; ".join(lines)


def short_reason_text(has_seed: bool, n_finalists: int, n_picks: int, n_wanted: int, withheld: list, tried: dict | None = None,
                      characters: dict | None = None, infeasible: dict | None = None) -> str:
    """Why a run delivered fewer proposals than asked (finding F01, F18, B10): no searched seed, no feasible candidate, picks refused by a
    gate (named once per role with the number of candidates tried), or too few structurally different builds for the distance between
    picks (when no gate refused anything). ``characters`` (round 4) = ``{"feasible": n, "found": n, "finalists": n}``: how many builds the
    search evaluated, how many of them are different characters (``MIN_PICK_DISTANCE`` apart), and how many of those reached the finalists.
    ``infeasible`` (round 4) = ``{"n": evaluated, "reasons": [(text, count), ...], "closest": text}``: why a run with no feasible candidate has none."""
    if not has_seed:
        return ("no seed candidate was searched (no seed of this engine survived the Access, the legality repair or the engine lock); "
                "nothing was generated")
    if not n_finalists:
        base = "no feasible candidate was found (every candidate failed legality, the engine lock or the verdict floor)"
        if infeasible and infeasible.get("n"):
            top = "; ".join(f"{c} x {t}" for t, c in infeasible["reasons"][:3])
            base += (f". Of {infeasible['n']} candidates evaluated: {top}. The closest one fails with: {infeasible['closest']}")
        return base
    seen = ""
    if characters:
        seen = (f" The search evaluated {characters['feasible']} feasible builds; they make {characters['found']} different character(s) "
                f"(builds at least {MIN_PICK_DISTANCE} apart in race, class split, trees and destinies), {characters['finalists']} of them among the "
                f"{n_finalists} finalists.")
    if withheld:
        return f"{n_picks} of {n_wanted} picks passed the gates; refused: " + refusal_text(withheld, tried) + (seen if characters else "")
    if characters:
        return (f"{n_picks} of {n_wanted} picks: the search reached too few different characters.{seen} No pick was refused by a gate; picks must be at "
                f"least {MIN_PICK_DISTANCE} apart structurally.")
    return (f"{n_picks} of {n_wanted} picks: the front is too small (only {n_finalists} finalist(s), and picks must be at least "
            f"{MIN_PICK_DISTANCE} apart structurally); no pick was refused by a gate")


def _structure(e: dict) -> frozenset:
    """The structural identity of an entry for the distance rule: two entries with the same set are variants of one character (distance 0)."""
    return frozenset(moves._features(e["cand"]))


def refusal_kind(reason: str) -> str:
    """Short class of a refusal text, for the diagnostics counts."""
    r = reason or ""
    for key, kind in (("after quarantine", "after_quarantine"), ("audit gate", "audit_gate"), ("anchor gate", "anchor_gate"),
                      ("priced at or below its own seed", "seed_gate"), ("dominated on vector_lo", "dominated_gate"),
                      ("weapon_not_chosen", "weapon"), ("export", "export"), ("tier-2 result infeasible", "tier2_infeasible"),
                      ("too close", "too_close_after_quarantine"), ("legal.check", "legal"), ("gear_ok", "gear_ok")):
        if key in r:
            return kind
    return "other"


def final_diagnostics(r: _Run, entries: list, front1: list, finalists: list, picks: list, ev: dict) -> dict:
    """Round 4 (generator-eval section 6 item 11): where the search and the selection lose proposals, per phase and at the end.

    ``phases``: per phase, candidates attempted / made / lost and the moves' outcome kinds (``run.dg``). ``final``: the sizes along the
    way from the evaluated archive to the picks, the structural identities (``_structure``) at each size, and the refusals by gate. Read
    only: nothing here changes a decision."""
    feas = [e for e in entries if e["res"]["feasible"]]
    dv = distinct_by_vector(front1)
    ns = r.st.get("ns") or {}
    pop = [r.evaluated[fp] for fp in ns.get("pop", []) if fp in r.evaluated]
    groups = collections.Counter(_structure(e) for e in finalists)
    refused = collections.Counter(refusal_kind(w.get("reason", "")) for w in ev.get("withheld") or [])
    final = {"evaluated": len(entries), "feasible": len(feas), "distinct_structures_feasible": len({_structure(e) for e in feas}),
             "tier1_front": len(front1), "tier1_front_structures": len({_structure(e) for e in front1}),
             "front_distinct_vectors": len(dv), "front_distinct_vectors_structures": len({_structure(e) for e in dv}),
             "final_population": len(pop), "final_population_structures": len({_structure(e) for e in pop}),
             "final_population_niches": len({_niche(e["cand"]) for e in pop}),
             "finalists": len(finalists), "finalists_structures": len(groups), "finalists_beyond_front": sum(1 for e in finalists if e.get("front_rank")),
             "finalists_per_structure": sorted(groups.values(), reverse=True), "picks": len(picks), "tried": dict(ev.get("tried") or {}),
             "too_close": ev.get("too_close", 0), "skipped_variants": ev.get("skipped_variants", 0), "refused_by_gate": dict(sorted(refused.items())), "selection_rounds": ev.get("rounds")}
    return {"phases": {k: dict(sorted(v.items())) for k, v in sorted((r.st.get("diag") or {}).items())}, "final": final}
