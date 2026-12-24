"""Minimal JSON-schema validator (stdlib only: the repository forbids third-party packages).

Supported keywords: ``type`` (string or list), ``enum``, ``const``, ``required``, ``properties``, ``additionalProperties``
(bool or schema), ``items``, ``$ref`` (``#/$defs/<name>`` only), ``anyOf``, ``minimum``, ``minLength``, ``pattern``.
Anything else is ignored, so the schemas in this package only use these keywords. ``bool`` is not an ``integer``/``number``.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
}


def load_schema(name: str) -> dict:
    """``name`` is ``report`` or ``compare``: reads ``service/<name>.schema.json``."""
    return json.loads((HERE / f"{name}.schema.json").read_text(encoding="utf-8"))


def validate(instance, schema: dict) -> list[str]:
    """Return the list of violations (empty when the instance conforms)."""
    errors: list[str] = []
    _check(instance, schema, schema, "$", errors)
    return errors


def _check(inst, sch, root, path, errors):
    if "$ref" in sch:
        ref = sch["$ref"]
        if not ref.startswith("#/$defs/"):
            errors.append(f"{path}: unsupported $ref {ref}")
            return
        _check(inst, root["$defs"][ref[len("#/$defs/"):]], root, path, errors)
        return
    if "anyOf" in sch:
        trials = []
        for sub in sch["anyOf"]:
            e: list[str] = []
            _check(inst, sub, root, path, e)
            if not e:
                break
            trials.append(e)
        else:
            errors.append(f"{path}: matches none of the {len(trials)} alternatives ({trials[0][0] if trials and trials[0] else ''})")
        return
    t = sch.get("type")
    if t is not None:
        names = t if isinstance(t, list) else [t]
        if not any(_TYPES[n](inst) for n in names):
            errors.append(f"{path}: expected {t}, got {type(inst).__name__}")
            return
    _check_scalar(inst, sch, path, errors)
    _check_children(inst, sch, root, path, errors)


def _check_scalar(inst, sch, path, errors):
    """const / enum / minimum / string keywords of ``sch`` against ``inst``."""
    if "const" in sch and inst != sch["const"]:
        errors.append(f"{path}: expected constant {sch['const']!r}, got {inst!r}")
    if "enum" in sch and inst not in sch["enum"]:
        errors.append(f"{path}: {inst!r} not in {sch['enum']}")
    if "minimum" in sch and _TYPES["number"](inst) and inst < sch["minimum"]:
        errors.append(f"{path}: {inst} < minimum {sch['minimum']}")
    if isinstance(inst, str):
        if "minLength" in sch and len(inst) < sch["minLength"]:
            errors.append(f"{path}: shorter than {sch['minLength']}")
        if "pattern" in sch and not re.search(sch["pattern"], inst):
            errors.append(f"{path}: {inst!r} does not match {sch['pattern']}")


def _check_children(inst, sch, root, path, errors):
    """object (required / properties / additionalProperties) and array (items) keywords of ``sch`` against ``inst``."""
    if isinstance(inst, dict):
        for k in sch.get("required", ()):
            if k not in inst:
                errors.append(f"{path}: missing required key {k!r}")
        props = sch.get("properties", {})
        extra = sch.get("additionalProperties", True)
        for k, v in inst.items():
            if k in props:
                _check(v, props[k], root, f"{path}.{k}", errors)
            elif extra is False:
                errors.append(f"{path}: unexpected key {k!r}")
            elif isinstance(extra, dict):
                _check(v, extra, root, f"{path}.{k}", errors)
    if isinstance(inst, list) and "items" in sch:
        for i, v in enumerate(inst):
            _check(v, sch["items"], root, f"{path}[{i}]", errors)
