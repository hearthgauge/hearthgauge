"""Input schemas of the agent tools (shared id patterns, the intent properties, the answer object) and ``_spec``, the ``ToolSpec`` builder that the
extension modules also use.

Depends on ``constants`` and ``core``.
"""
from __future__ import annotations

from .constants import (ALLOWED_CONTENT, ALLOWED_LEVELING, ALLOWED_PAST_LIVES, ALLOWED_ROLES, ALLOWED_TOMES, ENGINE_RE, ID_KB, ID_PROPOSAL,
                        ID_RUN, NAME_RE)
from .core import ToolSpec


# --------------------------------------------------------------------------------------------------------------------------
# Schemas and registry
# --------------------------------------------------------------------------------------------------------------------------

_NAME_SCHEMA = {"type": "string", "pattern": NAME_RE.pattern}
_RUN_SCHEMA = {"type": "string", "pattern": ID_RUN.pattern}
_PROP_SCHEMA = {"type": "string", "pattern": ID_PROPOSAL.pattern}
_KB_SCHEMA = {"type": "string", "pattern": ID_KB.pattern}

_INTENT_PROPS = {
    "engine": {"type": "string", "pattern": ENGINE_RE.pattern, "description": "damage engine name from describe_intent_schema"},
    "role": {"enum": list(ALLOWED_ROLES)},
    "races": {"type": "array", "items": _NAME_SCHEMA, "maxItems": 3},
    "must_classes": {"type": "array", "items": _NAME_SCHEMA, "maxItems": 3},
    "ban_classes": {"type": "array", "items": _NAME_SCHEMA, "maxItems": 5},
    "content": {"enum": list(ALLOWED_CONTENT)},
    "past_lives": {"enum": list(ALLOWED_PAST_LIVES)},
    "tomes": {"enum": list(ALLOWED_TOMES)},
    "n_proposals": {"type": "integer", "minimum": 3, "maximum": 5},
    "first_life": {"type": "boolean", "description": "a first life (28 points, no past lives, no tomes by default)"},
    "past_lives_spec": {"type": "object", "description": "the past lives the player really has, {class|race|epic|iconic: {name: 1..3}}; replaces past_lives"},
    "point_buy": {"type": "integer", "minimum": 28, "maximum": 36},
    "skull": {"type": "integer", "minimum": 0, "maximum": 10},
    "min_skull": {"type": "number", "minimum": 0, "maximum": 10},
    "alignment": {"type": "string", "maxLength": 20},
    "packs": {"type": "array", "items": _NAME_SCHEMA, "maxItems": 12},
    "leveling": {"enum": list(ALLOWED_LEVELING), "description": "solo-leveling preset (report-only): comfortable-from-1 (first life, f2p), late-bloomer, tr-train (a reincarnation), hardcore, report. Omit unless the player asks how to level the build."},
}

EXPLANATION_MAX_CHARS = 2600                   # [D] round 6, equal to gate.EXPLANATION_MAX_CHARS (tests assert it)
_ANSWER_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["status", "language", "summary"],
    "properties": {
        "status": {"enum": ["answered", "short", "refused"]},
        "language": {"enum": ["fr", "en"]},
        "intent": {"type": "object"},
        "summary": {"type": "string", "maxLength": 1200},
        "proposals": {"type": "array", "maxItems": 5, "items": {
            "type": "object", "additionalProperties": False, "required": ["run_id", "proposal_id", "title", "explanation"],
            "properties": {"run_id": _RUN_SCHEMA, "proposal_id": _PROP_SCHEMA, "title": {"type": "string", "maxLength": 100},
                           "explanation": {"type": "string", "maxLength": EXPLANATION_MAX_CHARS}, "best_for": {"type": "string", "maxLength": 300},
                           "tradeoffs": {"type": "string", "maxLength": 600},
                           "citations": {"type": "array", "maxItems": 3, "items": _KB_SCHEMA}}}},
        "short_reason": {"type": "string", "maxLength": 600},
        "refusal": {"type": "object", "additionalProperties": False, "required": ["code", "reason"], "properties": {
            "code": {"enum": ["unsupported_level", "unknown_class", "unknown_race", "unsupported_request", "missing_request", "no_viable_build", "budget_exhausted"]},
            "reason": {"type": "string", "maxLength": 1000}}}}}


def _spec(name, description, props, handler, required=(), on_invalid=None) -> ToolSpec:
    schema = {"type": "object", "properties": props, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return ToolSpec(name, description, schema, handler, on_invalid)
