"""Source bytes of engine modules for cache keys, stable when a module is split into a subpackage.

Several caches key their entries on the bytes of engine source files (``objectives.versions_key``, ``leveling_ref.stamp``,
``simparse.extras_version``, ``itemsources``). A module split into a package (``ddoengine/legal.py`` -> ``ddoengine/legal/``) must keep
invalidating those caches when any of its files changes, so every such key reads the sources through this module:

* a file directly in ``ddoengine/`` (or outside it): its bytes, unchanged, so the keys of unsplit modules keep their exact value;
* a file inside a subpackage (``ddoengine/legal/feats.py``, ``ddoengine/legal/__init__.py``): every ``.py`` of that top-level subpackage,
  sorted, each prefixed with its path relative to ``ddoengine/``.
"""
from __future__ import annotations

from pathlib import Path

PKG = Path(__file__).resolve().parent


def source_bytes(path) -> bytes:
    """Bytes standing for the source at ``path`` (see the module docstring). Raises ``OSError`` when nothing is there."""
    p = Path(path).resolve()
    try:
        rel = p.relative_to(PKG)
    except ValueError:
        return p.read_bytes()
    if len(rel.parts) == 1:
        return p.read_bytes()
    top = PKG / rel.parts[0]
    files = sorted(top.rglob("*.py"))
    if not files:
        raise FileNotFoundError(str(top))
    return b"".join(f.relative_to(PKG).as_posix().encode() + b"\0" + f.read_bytes() + b"\0" for f in files)


def module_path(name: str) -> Path:
    """Path of engine module ``name``: ``ddoengine/<name>.py``, or ``ddoengine/<name>/__init__.py`` once it is a package."""
    single = PKG / f"{name}.py"
    return single if single.exists() else PKG / name / "__init__.py"


def module_source(name: str) -> bytes:
    """:func:`source_bytes` of engine module ``name``. Raises ``OSError`` when the module does not exist."""
    return source_bytes(module_path(name))
