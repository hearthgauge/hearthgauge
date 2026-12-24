"""The core check: loads the referenced proposals, runs every G-rule in order (schema, intent, duplicates, verification, count, claims, numbers,
citations, flags, language) and returns a ``GateResult``; ``_check_refused`` handles the refusal status.  Depends on every other submodule
except ``entry`` and ``cli``.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal

from .base import _gate_pkg, ANSWER_SCHEMA, GateResult, ID_PROPOSAL, INTENT_NUMBERS, _msg, _read_json, _validate
from .metrics import _count_proposals, _values_of
from .labels import DISCLOSURE_FLAGS, FLAG_LABELS
from .numbers import _cands_of, _check_text, _derived_cands, extract_numbers, _NumCtx, _render_text, _structural_ints, TOL_YEARS_DEC
from .runs import _dec_set, _Env, _intent_diff, _intent_of_declared, _Loaded, locate_run, _norm_kb, _rel, _shallow_verify, _verify, _verify_messages
from .checks import _language_of, _leak_errors, _request_consistency
from .prose import _prose_name_errors
from .claims import _claim_errors, _comparison_errors, _leveling_errors
from .render import _base_record, _build_record, render_markdown


def _load_proposals(answer: dict, env: _Env, errors: list) -> list:
    """One ``_Loaded | None`` per answer proposal (None = reported as run.unknown)."""
    loaded = []
    vkey = _gate_pkg()._versions_key()
    for i, p in enumerate(answer.get("proposals") or []):
        where = f"proposals[{i}]"
        rid, pid = p.get("run_id"), p.get("proposal_id")
        tag = f"{rid}/{pid}"
        ses = env.runs.get(rid)
        if ses is None:
            errors.append(_msg("run.unknown", f"run {rid!r} was not produced by run_generator in this session. Fix: call run_generator with your intent and reference only the run ids and proposal ids it returned.", where))
            loaded.append(None)
            continue
        run_dir = locate_run(rid, (ses or {}).get("root") if isinstance(ses, dict) else None)
        if run_dir is None:
            errors.append(_msg("run.unknown", f"run {rid!r} has no folder under a generator cache root. Fix: call run_generator again and use the run id it returns.", where))
            loaded.append(None)
            continue
        pj, bt = run_dir / "proposals" / f"{pid}.json", run_dir / "proposals" / f"{pid}.build.txt"
        if not pj.is_file() or not bt.is_file():
            have = sorted(x.stem for x in (run_dir / "proposals").glob("*.json") if ID_PROPOSAL.match(x.stem))
            errors.append(_msg("run.unknown", f"proposal {tag} does not exist; run {rid} delivered {have}. Fix: use one of those proposal ids.", where))
            loaded.append(None)
            continue
        try:
            run, pjson = _read_json(run_dir / "run.json"), _read_json(pj)
        except (ValueError, OSError) as exc:
            errors.append(_msg("run.unknown", f"the files of {tag} cannot be read ({type(exc).__name__}). Fix: pick a proposal of an intact run.", where))
            loaded.append(None)
            continue
        if vkey is not None and run.get("versions_key") != vkey:
            errors.append(_msg("run.unknown", f"run {rid} was produced by another engine version (versions_key {run.get('versions_key')}, current {vkey}). Fix: call run_generator again for a fresh run.", where))
            loaded.append(None)
            continue
        loaded.append(_Loaded(rid, pid, run_dir, run, pjson, bt, bt.read_bytes(), _count_proposals(run_dir)))
    return loaded


def _check_core(answer: dict, env: _Env, *, deep: bool, tier2: bool) -> GateResult:
    errors, warnings = [], []
    sch = []
    _validate(ANSWER_SCHEMA, answer, "", sch)
    if not isinstance(answer, dict):
        return GateResult(False, [_msg("schema", "the answer is not an object. Fix: send the answer object.", "")])
    for where, problem, fix in sch:
        errors.append(_msg("schema", f"{problem}. Fix: {fix}.", where))
    if sch:
        errors += _leak_errors(answer, env) if isinstance(answer.get("summary"), str) else []
        return GateResult(False, errors, warnings)
    status = answer["status"]
    errors += _leak_errors(answer, env)
    if status == "refused":
        return _check_refused(answer, env, errors, warnings)
    return _check_proposals(answer, env, errors, warnings, deep=deep, tier2=tier2)


def _check_proposals(answer: dict, env: _Env, errors: list, warnings: list, *, deep: bool, tier2: bool) -> GateResult:
    status, props = answer["status"], answer.get("proposals") or []
    n = len(props)
    _shape_errors(answer, status, n, errors)
    loaded = _load_proposals(answer, env, errors)

    # G3 intent
    declared = _declared_intent(answer, status, n, errors)
    if declared is not None:
        errors += _request_consistency(answer, env, declared, warnings)
    good = [ld for ld in loaded if ld is not None]
    run_ids = sorted({ld.run_id for ld in good})
    _run_intent_errors(declared, good, run_ids, errors)

    # G4 duplicates
    _duplicate_errors(props, loaded, errors)

    # G5-G7
    verif = {}
    for i, ld in enumerate(loaded):
        if ld is None or (ld.run_id, ld.proposal_id) in verif:
            continue
        v = _verify(ld, tier2) if deep else _shallow_verify(ld)
        verif[(ld.run_id, ld.proposal_id)] = v
        errors += _verify_messages(ld, v, f"proposals[{i}]", deep)

    # G8 count and short rules
    _check_count(answer, good, run_ids, verif, errors, deep, tier2)

    # G9 near duplicates
    _near_duplicate_warnings(loaded, warnings)

    # values for placeholders and numbers
    pvalues = [(_values_of(ld.pjson, ld.run, ld.n_delivered) if ld is not None else None) for ld in loaded]
    derived = _derived_cands(pvalues) if pvalues else []
    errors += _claim_errors(props, pvalues, answer)
    errors += _comparison_errors(props, pvalues, answer, warnings)
    errors += _prose_name_errors(props, loaded, env, answer, warnings)
    lv_errs, lv_facts = _leveling_errors(props, loaded, answer, env, warnings)
    errors += lv_errs
    struct = [(_structural_ints(ld.build_bytes.decode("utf-8", "replace"), ld.pjson) if ld is not None else set()) for ld in loaded]
    _add_leveling_levels(struct, lv_facts)
    rendered = _render_and_check_numbers(answer, props, pvalues, struct, derived, env, errors)

    # G12 citations
    _citation_errors(props, env, errors)

    # G13 flags
    _flag_messages(loaded, errors, warnings)

    # G15 language
    lang = _language_of(answer["summary"])
    if lang and lang != answer["language"]:
        warnings.append(_msg("language.mismatch", f"the summary looks {lang} but language is {answer['language']!r}. Fix: write the answer in the request's language and set `language` to match.", "summary"))

    if errors:
        return GateResult(False, errors, warnings)
    record = _build_record(answer, env, loaded, pvalues, rendered, verif, warnings, deep)
    return GateResult(True, errors, warnings, record, render_markdown(record))


def _shape_errors(answer: dict, status: str, n: int, errors: list) -> None:
    """A refusal object on a non-refused answer, and an answer that carries no proposal."""
    if answer.get("refusal"):
        errors.append(_msg("schema", "a refusal object is present although status is not 'refused'. Fix: remove `refusal`, or set status to 'refused' and send no proposals.", "refusal"))
    if n == 0:
        errors.append(_msg("count", f"status {status!r} needs proposals but none were sent. Fix: " + ("send 3 to 5 proposals, or status 'refused' with a refusal code." if status == "answered"
                                                              else "send the run's delivered proposals (1 or 2). If the run delivered NONE, submit status 'refused', refusal.code 'no_viable_build', and the run's `intent` object copied unchanged in `intent`."), "proposals"))


def _declared_intent(answer: dict, status: str, n: int, errors: list):
    """The ``Intent`` the answer declares (None when it is missing or invalid: the error is appended)."""
    declared = None
    if status in ("answered", "short") and n:
        if not isinstance(answer.get("intent"), dict):
            errors.append(_msg("run.intent", "no intent was declared. Fix: pass the intent object run_generator returned in `intent`.", "intent"))
        else:
            try:
                declared = _intent_of_declared(answer["intent"])
            except Exception as exc:      # noqa: BLE001 - ToolError / ValueError of the mapping
                text = str(getattr(exc, "message", None) or exc)
                errors.append(_msg("run.intent", f"the declared intent is not a valid AgentIntent ({text[:240]}). Fix: pass the intent object run_generator returned.", "intent"))
    return declared


def _run_intent_errors(declared, good: list, run_ids: list, errors: list) -> None:
    """Proposals from several runs, and a declared intent that differs from the intent of the run."""
    if len(run_ids) > 1:
        errors.append(_msg("run.mixed", f"the proposals come from {len(run_ids)} different runs ({', '.join(run_ids)}). Fix: choose all proposals from one run, the one whose intent you declared.", "proposals"))
    if declared is not None:
        for rid in run_ids:
            ld = next(x for x in good if x.run_id == rid)
            diff = _intent_diff(declared, ld.run.get("intent") or {})
            if diff:
                errors.append(_msg("run.intent", f"the declared intent differs from the intent of run {rid} ({'; '.join(diff[:4])}). Fix: declare the intent object that run_generator returned for this run, or use proposals of a run made with the intent you declared.", "intent"))


def _duplicate_errors(props: list, loaded: list, errors: list) -> None:
    """The same proposal sent twice, or two proposals with the same build fingerprint."""
    seen_ref, seen_fp = {}, {}
    for i, (p, ld) in enumerate(zip(props, loaded)):
        ref = (p.get("run_id"), p.get("proposal_id"))
        if ref in seen_ref:
            errors.append(_msg("proposal.duplicate", f"proposals[{i}] repeats {ref[0]}/{ref[1]} (first at proposals[{seen_ref[ref]}]). Fix: send each proposal once.", f"proposals[{i}]"))
        else:
            seen_ref[ref] = i
        if ld is not None:
            fp = ld.pjson.get("fingerprint")
            if fp in seen_fp and ref not in [(props[seen_fp[fp]].get("run_id"), props[seen_fp[fp]].get("proposal_id"))]:
                errors.append(_msg("proposal.duplicate", f"proposals[{i}] has the same build fingerprint as proposals[{seen_fp[fp]}]. Fix: send distinct builds only.", f"proposals[{i}]"))
            seen_fp.setdefault(fp, i)


def _near_duplicate_warnings(loaded: list, warnings: list) -> None:
    by_seed = {}
    for i, ld in enumerate(loaded):
        if ld is not None and ld.pjson.get("seed_id"):
            by_seed.setdefault(ld.pjson["seed_id"], []).append(i)
    for sid, idx in by_seed.items():
        if len(idx) > 1:
            warnings.append(_msg("proposal.near_duplicate", f"proposals {[i + 1 for i in idx]} derive from the same published build ({sid}); they may be variations of one character, say so. Fix: tell the player they are close relatives.", "proposals"))


def _add_leveling_levels(struct: list, lv_facts: dict) -> None:
    """Adds to ``struct`` (in place) the levels the leveling plan of each proposal carries."""
    for _i, _F in lv_facts.items():
        # only the levels the plan itself carries (an event, a class change, a dead zone, the online level) plus 1 and 20: an arbitrary 1..20 is a
        # number the gate cannot trace (review finding R6-18); their use is checked by G18
        _ev = {1, 20} | set(_F["dead_levels"]) | {x for v in _F["feat_levels"].values() for x in v} | {x for v in _F["ap_levels"].values() for x in v}
        _ev |= {x + d for x in _F["class_change_levels"] for d in (-1, 0)} | {x for x in (_F.get("online_level"), _F.get("first_ok_level")) if isinstance(x, int)}
        struct[_i] = set(struct[_i]) | {Decimal(_L) for _L in _ev if 1 <= _L <= 20}


def _render_and_check_numbers(answer: dict, props: list, pvalues: list, struct: list, derived: list, env: _Env, errors: list) -> dict:
    """Resolves the placeholders of the summary and of each proposal text and checks their numerals; returns the rendered texts."""
    rendered = {"summary": _render_text(answer["summary"], "summary", pvalues, errors), "proposals": []}
    # numbers of the summary: union
    all_c = [c for v in pvalues if v is not None for c in _cands_of(v)] + derived
    summary_nc = _NumCtx(all_c, set().union(*struct) if struct else set(), env.kb_numbers, frozenset(env.kb_seen))
    _check_text(answer["summary"], "summary", summary_nc, errors)
    for i, p in enumerate(props):
        out = {}
        for k in ("title", "explanation", "best_for", "tradeoffs"):
            if isinstance(p.get(k), str):
                where = f"proposals[{i}].{k}"
                out[k] = _render_text(p[k], where, pvalues, errors)
                if pvalues[i] is not None:
                    nc = _NumCtx(_cands_of(pvalues[i]) + [c for c in derived if (i + 1) in c.pair], struct[i], env.kb_numbers, frozenset(env.kb_seen))
                    _check_text(p[k], where, nc, errors)
        rendered["proposals"].append(out)
    return rendered


def _citation_errors(props: list, env: _Env, errors: list) -> None:
    for i, p in enumerate(props):
        for c in p.get("citations") or []:
            if _norm_kb(c) not in env.kb_seen:
                errors.append(_msg("citation.unseen", f"citation {c} in proposals[{i}] was not returned by any tool in this session. Fix: cite only build ids that search_kb or show_kb_build returned, or remove the citation.", f"proposals[{i}].citations"))


def _flag_messages(loaded: list, errors: list, warnings: list) -> None:
    for i, ld in enumerate(loaded):
        if ld is None:
            continue
        for f in ld.pjson.get("flags") or []:
            if f not in FLAG_LABELS:
                if f in DISCLOSURE_FLAGS:
                    errors.append(_msg("disclosure.missing", f"flag {f!r} of proposals[{i}] has no disclosure label. Fix: report this to the gate owner; the answer cannot be delivered without it.", f"proposals[{i}]"))
                else:
                    warnings.append(_msg("flag.unknown", f"flag {f!r} of proposals[{i}] is unknown to the gate and will be printed raw. Fix: add it to FLAG_LABELS.", f"proposals[{i}]"))


def _check_count(answer, good, run_ids, verif, errors, deep, tier2):
    status, props = answer["status"], answer.get("proposals") or []
    n = len(props)
    if n == 0 or not good:
        return
    if len(run_ids) != 1:
        return
    ld = next(x for x in good if x.run_id == run_ids[0])
    run, delivered = ld.run, ld.n_delivered
    want = (run.get("intent") or {}).get("n_proposals", 4)
    if status == "answered":
        if not 3 <= n <= 5:
            errors.append(_msg("count", f"{n} proposals sent with status 'answered'; 3 to 5 are required. Fix: " + ("pick 3 to 5 distinct proposals from the run." if delivered >= 3 else
                               f"run {ld.run_id} delivered only {delivered}: submit status 'short' with the generator's reason and every delivered legal proposal.") , "proposals"))
        elif n > delivered:
            errors.append(_msg("count", f"{n} proposals sent but run {ld.run_id} delivered {delivered}. Fix: send at most {delivered}.", "proposals"))
        return
    # short
    if delivered >= 3:
        errors.append(_msg("count.not_short", f"status 'short' although run {ld.run_id} delivered {delivered} proposals (3 or more). Fix: use status 'answered' with 3 to 5 of them.", "status"))
        return
    if not (run.get("short") or delivered < want):
        errors.append(_msg("count.not_short", f"status 'short' but run {ld.run_id} is not short ({delivered} of {want} delivered). Fix: use status 'answered'.", "status"))
    if not 1 <= n < 3:
        errors.append(_msg("count", f"{n} proposals sent with status 'short'; 1 or 2 are expected. Fix: send every delivered legal proposal of the run (1 or 2).", "proposals"))
    _hidden_proposal_errors(ld, props, deep, tier2, errors)
    _short_reason_errors(answer, run, errors)


def _hidden_proposal_errors(ld: _Loaded, props: list, deep: bool, tier2: bool, errors: list) -> None:
    """A short answer must include every delivered proposal that passes every check."""
    run, delivered = ld.run, ld.n_delivered
    sent = {p.get("proposal_id") for p in props if p.get("run_id") == ld.run_id}
    run_dir = ld.run_dir
    for pj in sorted((run_dir / "proposals").glob("*.json")):
        if not ID_PROPOSAL.match(pj.stem) or pj.stem in sent:
            continue
        try:
            other = _Loaded(ld.run_id, pj.stem, run_dir, run, _read_json(pj), run_dir / "proposals" / f"{pj.stem}.build.txt",
                            (run_dir / "proposals" / f"{pj.stem}.build.txt").read_bytes(), delivered)
        except (OSError, ValueError):
            continue
        v = _verify(other, tier2) if deep else _shallow_verify(other)
        if v["legal_ok"] and not v["ddodata_errors"] and v["fingerprint_equal"] and v["vector_equal"] and not v.get("crash"):
            errors.append(_msg("count.hidden", f"run {ld.run_id} delivered {pj.stem}, which passes every check, but the short answer leaves it out. Fix: include every delivered legal proposal of the run.", "proposals"))


def _short_reason_errors(answer: dict, run: dict, errors: list) -> None:
    """``short_reason`` must quote the generator's own reason."""
    reasons = [str(x) for x in (run.get("why_short") or [])] + ([str(run["short_reason"])] if run.get("short_reason") else [])
    sr = (answer.get("short_reason") or "").strip()
    norm = lambda s: re.sub(r"\s+", " ", s.strip().lower())      # noqa: E731
    ok = bool(sr) and any((norm(sr) in norm(r) or norm(r) in norm(sr)) and min(len(sr), len(r)) >= 12 for r in reasons)
    if ok:      # the agent writes no number of its own: every numeral of short_reason must be one of the generator's reason it quotes
        sr_nums = {h.value for h in extract_numbers(sr)}
        ok = any((norm(sr) in norm(r) or norm(r) in norm(sr)) and min(len(sr), len(r)) >= 12 and sr_nums <= {h.value for h in extract_numbers(r)} for r in reasons)
        if not ok:
            errors.append(_msg("number.untraceable", "short_reason carries a numeral that is not in the generator's reason it quotes. Fix: paste the generator's `short_reason` unchanged and put any other figure in the summary through a {{P<k>.<metric>}} placeholder.", "short_reason"))
            return
    if not ok:
        first = reasons[-1] if reasons else "(the run recorded no reason)"
        errors.append(_msg("short.reason", f"short_reason does not quote the generator's reason. Fix: paste this text from run_generator's `short_reason` field unchanged (at least its first 12 characters onward, no paraphrase, no translation, schema limit 600 characters): {first[:420]!r}", "short_reason"))


def _check_refused(answer: dict, env: _Env, errors: list, warnings: list) -> GateResult:
    ref = answer.get("refusal")
    if not isinstance(ref, dict):
        errors.append(_msg("schema", "status 'refused' needs a `refusal` object. Fix: add refusal {code, reason}.", "refusal"))
        return GateResult(False, errors, warnings)
    if answer.get("proposals"):
        errors.append(_msg("count", "a refusal carries no proposals. Fix: send proposals only with status 'answered' or 'short'.", "proposals"))
    if not (ref.get("reason") or "").strip():
        errors.append(_msg("schema", "refusal.reason is empty. Fix: say in one or two sentences why the request cannot be served.", "refusal.reason"))
    code = ref.get("code")
    log = env.tools_log
    _refusal_tool_errors(code, log, errors, warnings)
    matched_runs: dict = {}
    run_numbers: set = {Decimal(0)}
    if code == "no_viable_build":
        matched_runs, run_numbers = _no_viable_runs(answer, env, errors)
    if code == "budget_exhausted":
        _budget_exhausted_errors(env, log, errors)
    _refusal_number_errors(answer, ref, env, run_numbers, errors)
    if errors:
        return GateResult(False, errors, warnings)
    record = _base_record(answer, env, "refused")
    record.update(summary=answer["summary"], refusal={"code": ref["code"], "reason": ref["reason"]}, runs=matched_runs, templates={"summary": answer["summary"]})
    record["intent"] = answer.get("intent") if isinstance(answer.get("intent"), dict) else None
    record["gate_messages"] = {"errors": [], "warnings": [m.to_dict() for m in warnings]}
    return GateResult(True, errors, warnings, record, render_markdown(record))


def _refusal_tool_errors(code, log, errors: list, warnings: list) -> None:
    """A level, class or race refusal must follow a describe_intent_schema call (checked in tools.jsonl when available)."""
    called = {e.get("name") for e in (log or []) if isinstance(e, dict)}
    if code in ("unsupported_level", "unknown_class", "unknown_race"):
        if log is None:
            warnings.append(_msg("refusal.unverified", f"tools.jsonl is not available, so the gate could not check that describe_intent_schema was called before the {code} refusal. Fix: none needed for the agent.", "refusal.code"))
        elif "describe_intent_schema" not in called:
            errors.append(_msg("refusal.unsupported", f"refusal {code!r} without calling describe_intent_schema this session. Fix: call describe_intent_schema, check the engine's own lists, then refuse.", "refusal.code"))


def _no_viable_runs(answer: dict, env: _Env, errors: list) -> tuple:
    """``(matched_runs, run_numbers)`` for a 'no_viable_build' refusal: the session runs of the declared intent that delivered nothing."""
    matched_runs: dict = {}
    run_numbers: set = {Decimal(0)}
    decl = None
    try:
        decl = _intent_of_declared(answer["intent"]) if isinstance(answer.get("intent"), dict) else None
    except Exception:       # noqa: BLE001 - the tools mapping may raise ToolError, ValueError or TypeError: any failure means no usable declared intent
        decl = None
    ok = False
    if decl is not None:
        for rid, ses in env.runs.items():
            rd = locate_run(rid, (ses or {}).get("root") if isinstance(ses, dict) else None)
            if rd is None:
                continue
            try:
                run = _read_json(rd / "run.json")
            except (OSError, ValueError):
                continue
            if not _intent_diff(decl, run.get("intent") or {}) and run.get("short") and _count_proposals(rd) == 0:
                ok = True
                matched_runs[rid] = {"root": _rel(rd.parent), "short": True, "n_delivered": 0}
                for t in [run.get("short_reason")] + list(run.get("why_short") or []):
                    run_numbers |= _dec_set(h.value for h in extract_numbers(str(t or "")))
    if not ok:
        errors.append(_msg("refusal.unsupported", "refusal 'no_viable_build' needs a declared intent and a run of that intent that delivered nothing. Fix: call run_generator with the intent first and declare it, or refuse with another code.", "refusal.code"))
    return matched_runs, run_numbers


def _budget_exhausted_errors(env: _Env, log, errors: list) -> None:
    spent = env.cold_used is not None and env.cold_budget is not None and env.cold_used >= env.cold_budget
    logged = log is not None and any(isinstance(e, dict) and "cold_budget_exhausted" in json.dumps(e) for e in log)
    if not (spent and (logged or log is None)):
        errors.append(_msg("refusal.unsupported", "refusal 'budget_exhausted' without a cold_budget_exhausted tool error and a spent budget. Fix: only use it after run_generator refused a cold run.", "refusal.code"))


def _refusal_number_errors(answer: dict, ref: dict, env: _Env, run_numbers: set, errors: list) -> None:
    """A refusal may quote only numbers the player wrote, the KB gave, the intent fixes, or the empty run reported."""
    allowed = _dec_set(h.value for h in extract_numbers(env.request or "")) | env.kb_numbers | set(INTENT_NUMBERS) | run_numbers
    for where, text in (("summary", answer.get("summary")), ("refusal.reason", ref.get("reason"))):
        for h in extract_numbers(text or "", frozenset(env.kb_seen)):
            v = h.value
            if h.line_start or v in allowed or (h.decimals <= 0 and not h.percent and (v in TOL_YEARS_DEC or 1 <= v <= 5)):
                continue
            errors.append(_msg("number.untraceable", f"`{h.text}` in {where} is not a number of the request or of a tool result. Fix: remove it; a refusal quotes only numbers the player wrote.", where))
