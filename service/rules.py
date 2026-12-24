"""The ``rules`` block of the report (API-15, schema 1.3): what the legality checker of ``ddoengine/legal/`` found in the build.

    {"status": "ok" | "issues" | "not_checked", "rules_version": "...", "mode": "lenient",
     "counts": {"error": n, "warn": n, "info": n},
     "checks": [{"key": "rule.feat.prereq", "code": "feat.prereq", "severity": "error" | "warn" | "info",
                 "evidence": "E" | "M" | "D", "scope": "feat", "params": {"subject": "...", ...}, "text": "..."}]}

* ``key`` resolves in ``data/i18n/catalogue.en.json`` (``rule.<code>`` = the general statement of the rule, from ``legal.RULES``);
  ``text`` is the checker's own sentence for this build (English, it quotes the build's feat, item or tree names).
* ``evidence`` is the level of the rule in ``legal.RULES``: E read from the game data, M modelled from a cited game rule, D assumed.
* ``info`` is a declared-input assumption (the ``meta.*`` codes: a file that does not say how many tomes it holds), not a finding
  about the build; ``status`` is ``ok`` when there is no ``error`` and no ``warn``. Wording rule of the product: "no problem found in the
  rules we check", never "your build is legal".
* The composition itself is ``legal.check_declared``; this module only formats its findings.
* No rule is checked twice: the build checks (``legal.check``, lenient mode, judged at the build's own level) and the gear checks
  (``legal.check_gear``) are merged and de-duplicated. A checker that cannot run gives ``status: "not_checked"`` and a reason.

Same build, same block (no clock, no path). Not part of the score: a build with findings is still rated.
"""
from __future__ import annotations

from .i18n import M, put

SEVERITY = {"error": "error", "warning": "warn"}
_MAX_TEXT = 400
_MAX_PARAM = 200


def _scalar(v):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        return v[:_MAX_PARAM]
    return None


def _params(v: dict) -> dict:
    """``subject`` plus the scalar (or short list of scalar) fields of the violation detail."""
    out = {"subject": str(v.get("subject", ""))[:_MAX_PARAM]}
    for k, x in sorted((v.get("detail") or {}).items()):
        if not isinstance(k, str) or k == "subject":
            continue
        if isinstance(x, (list, tuple)) and x and len(x) <= 8 and all(_scalar(i) is not None and not isinstance(i, (dict, list)) for i in x):
            out[k] = [_scalar(i) for i in x]
        elif _scalar(x) is not None and not isinstance(x, (dict, list)):
            out[k] = _scalar(x)
    return out


def _check(v: dict) -> dict:
    code = v["code"]
    sev = "info" if code.startswith("meta.") else SEVERITY.get(v["severity"], "warn")
    return {"key": f"rule.{code}", "code": code, "severity": sev, "evidence": v.get("level") or "D", "scope": v.get("scope", ""),
            "params": _params(v), "text": str(v.get("message", ""))[:_MAX_TEXT]}


def rules_block(build) -> dict:
    """The ``rules`` block of ``build`` (a :class:`ddoengine.buildmodel.Build`)."""
    from ddoengine import legal
    try:
        found = legal.check_declared(build)["violations"]       # the one composition shared with the legal CLI and ddodata.py check
    except Exception:  # noqa: BLE001 - a checker bug must not take the report down: the panel says "not checked"
        return put({"status": "not_checked", "rules_version": legal.RULES_VERSION, "mode": "lenient",
                    "counts": {"error": 0, "warn": 0, "info": 0}, "checks": []}, "reason", M("rules.not_checked"))
    checks, seen = [], set()
    for v in found:
        c = _check(v)
        sig = (c["code"], c["params"].get("subject"), c["text"])
        if sig in seen:
            continue
        seen.add(sig)
        checks.append(c)
    order = {"error": 0, "warn": 1, "info": 2}
    checks.sort(key=lambda c: (order[c["severity"]], c["code"], c["params"].get("subject", "")))
    counts = {k: sum(1 for c in checks if c["severity"] == k) for k in order}
    status = "issues" if counts["error"] or counts["warn"] else "ok"
    return {"status": status, "rules_version": legal.RULES_VERSION, "mode": "lenient", "counts": counts, "checks": checks}
