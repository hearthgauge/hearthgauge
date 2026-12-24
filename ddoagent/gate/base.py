"""Shared foundations of the delivery gate: paths, id patterns, constants, ``GateMessage`` / ``GateResult``, the answer JSON schema and its mini
validator, and tiny text helpers (``_read_json``, ``_words``, ``_sentences``, ``_excerpt``).  Depends on nothing else in the package.
"""
from __future__ import annotations

import sys
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent.parent


GATE_VERSION = "1"


ID_RUN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*-s[0-9]{1,6}-[0-9a-f]{8}$")


ID_PROPOSAL = re.compile(r"^[0-9]{2}-(?:peak|sturdy|lowgear|balanced|wildcard)$")


ID_KB = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?$")


_GENERATED = ROOT / "data" / "generated"


_FALLBACK_CACHE_ROOTS = (_GENERATED / "m5-agent", _GENERATED / "m4-r4-premium", _GENERATED / "m4-r4", _GENERATED / "m4-r4-final",
                         _GENERATED / "m4-r4-extra", _GENERATED / "m4-r4-caster800")


EXTRA_CACHE_ROOTS: list = []          # tests append a temp folder here; never set in production code


INTENT_NUMBERS = (Decimal(6), Decimal(36))      # skull, level / point buy; n_proposals (3..5) is covered by the 1..5 exemption and 3..5 below


TOL_YEARS = range(2020, 2031)


@dataclass(frozen=True)
class GateMessage:
    code: str
    message: str
    where: str = ""

    def to_dict(self) -> dict:
        return {"code": self.code, "where": self.where, "message": self.message}

    def __str__(self) -> str:
        return f"[{self.code}] {self.where + ': ' if self.where else ''}{self.message}"


@dataclass
class GateResult:
    ok: bool
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    record: dict | None = None
    markdown: str | None = None

    def to_dict(self, *, full: bool = False) -> dict:
        d = {"gate_version": GATE_VERSION, "ok": self.ok, "errors": [m.to_dict() for m in self.errors],
             "warnings": [m.to_dict() for m in self.warnings]}
        if self.record is not None:
            d["status"] = self.record.get("status")
            d["n_proposals"] = len(self.record.get("proposals") or [])
        if full:
            d["record"], d["markdown"] = self.record, self.markdown
        return d


def _msg(code: str, message: str, where: str = "") -> GateMessage:
    return GateMessage(code, message, where)


def _gate_pkg():
    """The ``ddoagent.gate`` package module. ``_versions_key`` and ``cache_roots`` are patched by assignment on the package (tests, the selftest), so
    code that calls them looks them up here at call time instead of binding the submodule's copy."""
    return sys.modules[__package__]


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


EXPLANATION_MAX_CHARS = 2600       # [D] round 6: room for trees, rotation and gear highlights (was 1800)


_PROPOSAL_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["run_id", "proposal_id", "title", "explanation"],
                    "properties": {"run_id": {"type": "string", "pattern": ID_RUN.pattern}, "proposal_id": {"type": "string", "pattern": ID_PROPOSAL.pattern},
                                   "title": {"type": "string", "maxLength": 100}, "explanation": {"type": "string", "maxLength": EXPLANATION_MAX_CHARS},
                                   "best_for": {"type": "string", "maxLength": 300}, "tradeoffs": {"type": "string", "maxLength": 600},
                                   "citations": {"type": "array", "maxItems": 3, "items": {"type": "string", "pattern": ID_KB.pattern}}}}


ANSWER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["status", "language", "summary"],
                 "properties": {"status": {"enum": ["answered", "short", "refused"]}, "language": {"enum": ["fr", "en"]},
                                "intent": {"type": "object"}, "summary": {"type": "string", "maxLength": 1200},
                                "proposals": {"type": "array", "maxItems": 5, "items": _PROPOSAL_SCHEMA},
                                "short_reason": {"type": "string", "maxLength": 600},
                                "refusal": {"type": "object", "additionalProperties": False, "required": ["code", "reason"],
                                            "properties": {"code": {"enum": ["unsupported_level", "unknown_class", "unknown_race", "unsupported_request", "missing_request",
                                                                             "no_viable_build", "budget_exhausted"]},
                                                           "reason": {"type": "string", "maxLength": 1000}}}}}


def _validate(schema: dict, value, where: str, out: list) -> None:
    """Mini JSON-Schema validator (type, enum, pattern, maxLength, maxItems, required, additionalProperties=false). Appends (where, problem, fix)."""
    if "enum" in schema:
        if value not in schema["enum"]:
            out.append((where, f"{value!r} is not one of {schema['enum']}", f"use one of {schema['enum']}"))
        return
    t = schema.get("type")
    if t == "object":
        if not isinstance(value, dict):
            out.append((where, f"expected an object, got {type(value).__name__}", "send a JSON object"))
            return
        for k in schema.get("required", ()):
            if k not in value:
                out.append((f"{where}.{k}" if where else k, "required field is missing", f"add the field {k!r}"))
        props = schema.get("properties", {})
        for k, v in value.items():
            if k in props:
                _validate(props[k], v, f"{where}.{k}" if where else k, out)
            elif schema.get("additionalProperties") is False:
                out.append((f"{where}.{k}" if where else k, "unknown field", f"remove the field {k!r}; the answer has no field that can carry a build, a feat or a number"))
    elif t == "array":
        if not isinstance(value, list):
            out.append((where, f"expected an array, got {type(value).__name__}", "send a JSON array"))
            return
        if len(value) > schema.get("maxItems", 10 ** 9):
            out.append((where, f"{len(value)} items, at most {schema['maxItems']} allowed", f"send at most {schema['maxItems']} items"))
        for i, v in enumerate(value):
            _validate(schema.get("items", {}), v, f"{where}[{i}]", out)
    elif t == "string":
        if not isinstance(value, str):
            out.append((where, f"expected a string, got {type(value).__name__}", "send a string"))
            return
        if len(value) > schema.get("maxLength", 10 ** 9):
            out.append((where, f"{len(value)} characters, at most {schema['maxLength']} allowed", f"shorten it to {schema['maxLength']} characters or fewer"))
        if "pattern" in schema and not re.search(schema["pattern"], value):
            shown = value if len(value) <= 60 else value[:57] + "..."
            out.append((where, f"{shown!r} does not match the required id format", "use the id exactly as run_generator returned it (for example 03-peak, melee-twf-s1-032a511b)"))


def _words(text: str) -> list:
    return re.findall(r"[a-z0-9àâçéèêëîïôûùüÿœ']+", (text or "").lower())


def _sentences(text: str) -> list:
    return [x for x in re.split(r"(?<=[.!?;])\s+|\n", text or "") if x.strip()]


def _excerpt(sent: str, n: int = 110) -> str:
    s = re.sub(r"\s+", " ", sent or "").strip().replace('"', "'")
    return s if len(s) <= n else s[:n - 3] + "..."
