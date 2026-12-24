"""Swap the ``## Gear`` block of a build.txt (the ``--write-build`` option of the gearopt CLI).

Pure text, standard library only. ``replace_gear_block`` keeps every other byte of the build file.
"""
from __future__ import annotations

import re

_HEADER = re.compile(r"^##[ \t]+(.*?)[ \t]*$")
# Sections a new Gear block is placed before when the build has none (the order of ``export.to_buildtxt``).
_BEFORE = ("reaper", "feats", "enhancements", "destinies")


def _headers(lines: list) -> list:
    """``(index, lowercase title)`` of every ``## `` line."""
    out = []
    for i, ln in enumerate(lines):
        m = _HEADER.match(ln.rstrip("\r\n"))
        if m:
            out.append((i, m.group(1).strip().lower()))
    return out


def replace_gear_block(text: str, gear_text: str) -> str:
    """Return ``text`` with the body of its ``## Gear`` section replaced by ``gear_text``.

    The section runs to the next ``## `` header or the end of the file; blank lines that closed the old section are kept, so
    the rest of the file is byte-identical. A build with no ``## Gear`` section gets one before ``## Reaper`` / ``## Feats`` /
    ``## Enhancements`` / ``## Destinies`` (the first present), else at the end. Raises ``ValueError`` (with a ``Fix:`` line) when
    ``gear_text`` is empty.
    """
    body = (gear_text or "").strip()
    if not body:
        raise ValueError("the result has no gear_text to write. Fix: run the optimiser again, or pick a result that carries a set.")
    nl = "\r\n" if "\r\n" in text else "\n"
    body = body.replace("\r\n", "\n").replace("\n", nl)
    lines = text.splitlines(keepends=True)
    heads = _headers(lines)
    gear = next((i for i, (_, t) in enumerate(heads) if t == "gear"), None)
    if gear is not None:
        start = heads[gear][0]
        end = heads[gear + 1][0] if gear + 1 < len(heads) else len(lines)
        tail = []                                   # blank lines that closed the old section survive
        j = end
        while j > start + 1 and not lines[j - 1].strip():
            tail.insert(0, lines[j - 1])
            j -= 1
        if not tail and end < len(lines):
            tail = [nl]
        head = lines[start] if lines[start].endswith(("\n", "\r")) else lines[start] + nl
        return "".join(lines[:start]) + head + body + nl + "".join(tail) + "".join(lines[end:])
    at = next((i for i, t in heads if t in _BEFORE), None)
    if at is None:
        pre = text if not text or text.endswith("\n") else text + nl
        return pre + (nl if pre.strip() else "") + "## Gear" + nl + body + nl
    return "".join(lines[:at]) + "## Gear" + nl + body + nl + nl + "".join(lines[at:])
