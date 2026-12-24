"""Shared helpers for the offline infra lint tests: unit file parser, paths. No network, no sudo, nothing installed."""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
INFRA = REPO / "infra"
UNITS = sorted((INFRA / "systemd").glob("*.service")) + sorted((INFRA / "systemd").glob("*.timer"))


def parse_unit(path: Path) -> dict:
    """``{section: {key: [values...]}}``; systemd allows a key to repeat, so every value is a list, in file order."""
    out: dict = {}
    section = None
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        m = re.fullmatch(r"\[([A-Za-z]+)\]", line)
        if m:
            section = out.setdefault(m.group(1), {})
            continue
        if section is None or "=" not in line:
            raise ValueError(f"{path.name}:{n}: not a key=value line: {raw!r}")
        k, v = line.split("=", 1)
        section.setdefault(k.strip(), []).append(v.strip())
    return out


def unit(name: str) -> dict:
    return parse_unit(INFRA / "systemd" / name)


def repo_path_for(unit_path: str) -> Path | None:
    """Map a path under ``/srv/hearthgauge/current`` (or a release dir) to the same file in this checkout."""
    m = re.match(r"/srv/hearthgauge/(?:current|releases/%i)/(.+)$", unit_path)
    return REPO / m.group(1) if m else None
