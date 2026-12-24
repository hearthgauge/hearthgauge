"""``check_declared``: the one legality answer for a build file, shared by ``python -m ddoengine.legal``, ``ddodata.py check`` and
``service.rules.rules_block``. Depends on ``access``, ``checker`` and ``gear_check``.

The composition: lenient access built from what the file declares (``Access.from_build``), the Reaper budget of a file taken as
unknowable (a file does not say how many Reaper points were earned), the build rules judged at the build's own level, and the
worn-gear rules when the file carries gear. Findings are merged and de-duplicated. Same file, same findings, whichever door is used.
"""
from __future__ import annotations

from .access import Access
from .checker import check
from .gear_check import check_gear

REAPER_POINTS_MAX = 147     # [D] the "max" Reaper points profile of the report (service/report.py, REAPER_POINTS): a file does not say how many it earned


def declared_access(build) -> Access:
    """Lenient access of ``build``: what it declares, with the Reaper budget left open and the destiny budget by DDO Builder's own formula."""
    return Access.from_build(build).replace(reaper_points=REAPER_POINTS_MAX, dp_rule="builder")


def check_declared(build, data=None, gear_filigrees: bool = False) -> dict:
    """Check ``build`` as its file declares it. Returns ``{"violations", "errors", "warnings", "ok"}``: ``violations`` is the merged,
    de-duplicated list of the build and gear checks (each row as ``legal.check`` makes it), ``errors`` / ``warnings`` its message
    lists (errors first-class: ``ok`` is ``not errors``). ``meta.*`` rows are assumptions, not findings: they stay in ``violations``
    with severity ``warning`` and are not counted in ``errors`` / ``warnings``. ``gear_filigrees`` adds the opt-in filigree carrier rules."""
    acc = declared_access(build)
    found = list(check(build, data, acc, at_level=int(build.level or 36), detail="full")["violations"])
    if (build.gear_text or "").strip():
        found += check_gear(build, None, acc, data, filigrees=gear_filigrees)["violations"]
    seen, out = set(), []
    for v in found:
        sig = (v["code"], v.get("subject"), v.get("message"))
        if sig not in seen:
            seen.add(sig)
            out.append(v)
    real = [v for v in out if not v["code"].startswith("meta.")]
    errors = [v["message"] for v in real if v["severity"] == "error"]
    warnings = [v["message"] for v in real if v["severity"] != "error"]
    return {"violations": out, "errors": errors, "warnings": warnings, "ok": not errors}
