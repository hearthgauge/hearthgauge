"""English message catalogue and ``*_key`` helpers of the report (API-14, schema 1.3).

Every sentence the service writes is an entry of ``data/i18n/catalogue.en.json`` (``{"messages": {key: template}}``; templates use
``str.format`` fields). A report field that holds such a sentence carries the English text AND its key:

    {"reason": "Not rated: ...", "reason_key": "not_scored.tank"}                      # no parameters
    {"label": "...", "label_key": "unit.ehp", "label_params": {"skull": 6}}         # templated

so a client can render the key in its own language (the catalogue is the dictionary) and a client that does not care reads the text.
Parameters are JSON scalars only. A list of sentences has a parallel ``<name>_key`` list (the front end reads ``reasons_key``, ``warnings_key``). Strings that come from the game data or
from the user (build name, item names, source names) are data, not messages, and have no key.

Pure stdlib; the catalogue is read once per process from ``data/i18n/``.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOGUE_REL = "data/i18n/catalogue.en.json"
KEY_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_-]+)+$")
_FIELD = re.compile(r"{([a-zA-Z_][a-zA-Z0-9_]*)(?:[!:][^}]*)?}")


@lru_cache(maxsize=4)
def catalogue(root: str | None = None) -> dict:
    """``{key: template}`` of the English catalogue."""
    p = Path(root or ROOT) / CATALOGUE_REL
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        msgs = doc["messages"]
    except (OSError, ValueError, KeyError) as exc:
        raise RuntimeError(f"message catalogue {CATALOGUE_REL} unreadable ({exc.__class__.__name__}). "
                           "Fix: restore data/i18n/catalogue.en.json from git.") from None
    return msgs


class M:
    """A reference to a catalogue message: ``M(key)`` or ``M(key, name=value, ...)`` with the parameters of its template."""
    __slots__ = ("key", "params")

    def __init__(self, key: str, **params):
        self.key = key
        self.params = params

    def text(self) -> str:
        tpl = catalogue().get(self.key)
        if tpl is None:
            raise KeyError(f"message key {self.key!r} is not in {CATALOGUE_REL}. Fix: add it to the catalogue.")
        return tpl.format(**self.params) if self.params or "{" in tpl else tpl

    def __repr__(self) -> str:
        return f"M({self.key!r}, **{self.params!r})"


def text(key: str, **params) -> str:
    return M(key, **params).text()


def put(d: dict, field: str, m: "M | str | None") -> dict:
    """Set ``d[field]`` to the text of ``m`` and add ``<field>_key`` (and ``<field>_params``). A plain string or ``None`` is stored as is."""
    if isinstance(m, M):
        d[field] = m.text()
        d[field + "_key"] = m.key
        if m.params:
            d[field + "_params"] = dict(m.params)
    else:
        d[field] = m
    return d


def put_list(d: dict, field: str, items: list) -> dict:
    """``d[field]`` = the texts, ``d[field + "_key"]`` = the parallel list of keys (``None`` for a plain string)."""
    d[field] = [i.text() if isinstance(i, M) else i for i in items]
    d[field + "_key"] = [i.key if isinstance(i, M) else None for i in items]
    return d


def placeholders(template: str) -> set:
    return set(_FIELD.findall(template))
