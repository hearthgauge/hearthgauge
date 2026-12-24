"""Freshness fields of ``GET /v1/meta`` (API-16). Stdlib only; the gateway never imports the engine, so this loads the pure-stdlib
``service/freshness.py`` of the release tree by path (it reads ``data/DATA-VERSION.json`` and ``data/game-updates.json`` there).

``stamp(release_dir, today)`` returns ``{data_update, refreshed_on, latest_known_update, state, days}``. When the release cannot say
(files missing or unreadable) the fields are ``None`` and the reason is not raised: ``/v1/meta`` must stay up.
"""
from __future__ import annotations

import datetime
import importlib.util
import json
import os
from pathlib import Path

_EMPTY = {"data_update": None, "refreshed_on": None, "latest_known_update": None, "state": None, "days": None}


def _load_module(release_dir: str):
    path = os.path.join(release_dir, "service", "freshness.py")
    spec = importlib.util.spec_from_file_location("_release_freshness", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def stamp(release_dir: str, today: datetime.date) -> dict:
    out = dict(_EMPTY)
    try:
        with open(os.path.join(release_dir, "data", "DATA-VERSION.json"), "r", encoding="utf-8") as fh:
            dv = json.load(fh)
        out["data_update"], out["refreshed_on"] = str(dv["game_update"]), dv["refreshed_on"]
    except (OSError, ValueError, KeyError):
        return out
    try:
        fr = _load_module(release_dir)
        updates = fr.load_updates(Path(release_dir))
        newest = fr.latest_on_or_before(updates, datetime.date.max)
        if newest:
            out["latest_known_update"] = {"number": newest["number"], "date": newest["date"]}
        res = fr.freshness(dv, updates, today)
        out["state"], out["days"] = res["state"], res["days"]
    except Exception:  # noqa: BLE001, S110 - a broken ledger leaves state unknown; the data fields above still answer
        pass
    return out
