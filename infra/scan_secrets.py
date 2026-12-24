#!/usr/bin/env python3
"""Offline secret scan: stdlib regexes over a directory tree (or files). Exit 0 = no hit, 1 = at least one hit, 2 = usage.

    python3 infra/scan_secrets.py [PATH ...]        # default: infra, tests/infra and the tools/ops folders that exist

Prints ``path:line: <rule>`` and never the matched text, so a real secret never lands in a log. A line may carry the marker
``scan-secrets: allow`` to whitelist a documented example. Binary files and ``.git`` are skipped.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

RULES = {
    "anthropic-key": re.compile(r"sk-" r"ant-[A-Za-z0-9_-]{8,}"),  # split so this file does not match itself
    "github-token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github" r"_pat_[A-Za-z0-9_]{20,}"),
    "aws-access-key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "slack-token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "private-key-block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "cloudflare-tunnel-token": re.compile(r"\beyJhIjoi[A-Za-z0-9+/=_-]{40,}"),
    "cloudflare-credentials-json": re.compile(r"\"TunnelSecret\"\s*:\s*\"[A-Za-z0-9+/=]{20,}\""),
    "turnstile-secret": re.compile(r"\b0x4[A-Za-z0-9_-]{30,}\b"),
    "assigned-secret": re.compile(r"(?i)\b(?:api[_-]?key|secret|token|passw(?:or)?d)\b\s*[:=]\s*['\"]?[A-Za-z0-9+/_=-]{24,}['\"]?\s*$"),
    "home-path": re.compile(r"/home/[a-z][a-z0-9_-]*/|[A-Za-z]:[/\\]Users[/\\]"),
}
ALLOW = "scan-secrets: allow"
SKIP_DIRS = {".git", "__pycache__", "node_modules"}
DEFAULT_PATHS = ("infra", "tests/infra", "tools", "ops")


def scan_text(text: str):
    """Yield ``(line_number, rule)`` for every hit in ``text``."""
    for n, line in enumerate(text.splitlines(), 1):
        if ALLOW in line:
            continue
        for name, rx in RULES.items():
            if rx.search(line):
                yield n, name


def iter_files(paths):
    for p in paths:
        p = Path(p)
        if p.is_file():
            yield p
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and not (SKIP_DIRS & set(f.parts)):
                    yield f


def scan_paths(paths):
    hits = []
    for f in iter_files(paths):
        try:
            data = f.read_bytes()
        except OSError:
            continue
        if b"\0" in data[:4096]:
            continue
        for n, rule in scan_text(data.decode("utf-8", "replace")):
            hits.append((str(f), n, rule))
    return hits


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in args):
        print(__doc__)
        return 0
    root = Path(__file__).resolve().parent.parent
    paths = args or [root / p for p in DEFAULT_PATHS if (root / p).exists()]
    hits = scan_paths(paths)
    for path, n, rule in hits:
        print(f"{path}:{n}: {rule}")
    if hits:
        print("Fix: remove the secret, rotate it if it was real, and keep it in /etc/hearthgauge/secrets or the owner's password manager.", file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())
