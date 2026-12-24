"""What a share stores and what it serves (03-api.md 5.1, review round 2). Pure dict functions, no engine import, stdlib only.

* :func:`strip_for_store` removes the Labs-only blocks from the copy kept at ``POST /v1/share``: ``skull_held.group``,
  ``detail.unmodelled``, ``rating_matrix``, ``not_rated`` and the raw ``warnings``. It KEEPS ``detail.sources`` because
  ``service.compare`` reads it for both reports.
* :func:`public_view` is applied every time a share is SERVED (``GET /v1/results``): an allow-list, so a key the list does not name never leaves
  the server (``detail.sources`` among them). The list is ``service/report.share-allowlist.json`` in the release when that file exists (API-14
  generates it from schema 1.3), otherwise :data:`DEFAULT_ALLOWLIST` (the same list, kept in step by a test).

Allow-list format: a JSON object tree. ``true`` keeps the value as it is; an object keeps only the named keys of a dict (or of each dict of a list);
anything not named is dropped.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from typing import Optional

LABS_STRIP = (("skull_held", "group"), ("detail", "unmodelled"), ("rating_matrix",), ("not_rated",), ("warnings",))

DEFAULT_ALLOWLIST = {
    "schema_version": True, "service_version": True, "kind": True, "absolute_reliable": True, "engine_version": True, "data_version": True,
    "request": True, "build": True, "engine": True, "role": True, "scored": True,
    "skull_held": {"solo_current": True},
    "leveling": True, "leveling_reaper": True, "not_scored": True, "scenarios": True,
    "detail": {"scenario": True, "ehp": True},
    "confidence": True, "notices": True, "evidence_legend": True,
    "notices_key": True, "evidence_legend_key": True, "rules": True, "freshness": True,       # schema 1.3
    # as-played wave (2026-12-06): comparability fields; stale_reasons and the detection reasons stay private
    "comparison": True, "detection": {"inferred_engine": True, "used_engine": True, "status": True, "excluded": True, "flags": True},
    "dps_played": True, "dps_best_sourced": True, "dps_best_incl_fallback": True, "excluded_share": True, "gear_source": True,
    "play_source": True, "spell_model_used": True, "stale": True, "unpriced_share_low": True, "unpriced_share_high": True,
}
ALLOWLIST_FILE = os.path.join("service", "report.share-allowlist.json")


def strip_for_store(report: dict) -> dict:
    out = copy.deepcopy(report)
    for path in LABS_STRIP:
        node = out
        for k in path[:-1]:
            node = node.get(k) if isinstance(node, dict) else None
        if isinstance(node, dict):
            node.pop(path[-1], None)
    return out


def apply_allowlist(value, rule):
    if rule is True:
        return copy.deepcopy(value)
    if isinstance(rule, dict):
        if isinstance(value, dict):
            return {k: apply_allowlist(v, rule[k]) for k, v in value.items() if k in rule}
        if isinstance(value, list):
            return [apply_allowlist(v, rule) for v in value]
    return None


def public_view(report: dict, allowlist: Optional[dict] = None) -> dict:
    return apply_allowlist(report, DEFAULT_ALLOWLIST if allowlist is None else allowlist) or {}


def load_allowlist(release_dir: str, log=None) -> dict:
    """The release's allow-list file when present and a JSON object, else the built-in one. A missing or broken file falls back
    (never an empty list) and says so through ``log(**fields)`` (a gateway ``App.log``), or on stderr when no logger is given."""
    path = os.path.join(release_dir, ALLOWLIST_FILE)
    reason = None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and data:
            return data
        reason = "not_a_non_empty_object"
    except OSError:
        reason = "missing"
    except ValueError:
        reason = "not_json"
    msg = (f"share allow-list {ALLOWLIST_FILE} is {reason}: serving shares with the built-in list. "
           "Fix: rebuild the release artifact (python3 tools/make_share_allowlist.py).")
    if log is not None:
        log(event="share_allowlist_fallback", level="error", reason=reason, message=msg)
    else:
        print(msg, file=sys.stderr)
    return DEFAULT_ALLOWLIST
