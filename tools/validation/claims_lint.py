#!/usr/bin/env python3
"""Lint of the user-facing strings against the claims registry (validation/claims.json). Stdlib only.

    python3 tools/validation/claims_lint.py --strings web/src/i18n/en.json [--strings other.json ...]
                                            [--text FILE ...] [--html DIR_OR_FILE ...] [--render render.json]
                                            [--claims validation/claims.json] [--validation validation/public/validation.json]

What it checks (each finding is `rule  where  message`; exit 1 when any):
  forbidden     a forbidden phrase (accurate, calibrated, validated, ...) outside the text of an allowed claim or registry state
  bare-reaper   a Reaper number ('R10', 'R6 solo') with neither its band ('R4-R8') nor the band template ('R{lo}-R{hi}') around it
  calibrated    the word 'calibrated' or 'validated' while the claim that would allow it is not allowed (same masking as forbidden)
  ratio         a percentage or 'x of y' ratio that does not come from validation.json or from the registry
  caveat        render check: the above-the-fold sentence does not equal the sentence of the registry state
  band-badge    render check: the melee Reaper band badge differs from band_badge[state] ('Estimate' while the state is not S1)
  surv-badge    render check: survivability rendered 'Verified rule' while C-SURV is not allowed
  concierge     the same forbidden-word rules applied to concierge and launch copy given with --text

--render takes a JSON file written by a test of the built front end: {"state", "caveat", "band_badge", "survivability_badge",
"claims_loaded"}. The front end never hard-codes these sentences; this lint is the guard that it does not.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLAIMS = ROOT / "validation" / "claims.json"
VALIDATION = ROOT / "validation" / "public" / "validation.json"
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
RATIO = re.compile(r"\b\d+(?:[.,]\d+)?\s?%|\b\d+\s+(?:of|out of)\s+\d+\b", re.I)
REAPER = re.compile(r"(?<![A-Za-z0-9_])R(?:10|[1-9])(?![A-Za-z0-9_])")
# A band is written "R4-R8" or "R4 to R8"; "below R1" and "above R10" are the two ends of the scale, not a claim about a build.
REAPER_OK = re.compile(r"R(?:10|[1-9]|\{[a-z_]+\})\s*(?:[-–]|\bto\b)\s*R(?:10|[1-9]|\{[a-z_]+\})|R\{[a-z_]+\}|\bbelow R1\b|\babove R10\b")
WORD_RULES = ("calibrated", "validated")


class Finding(tuple):
    __slots__ = ()

    def __new__(cls, rule, where, message):
        return super().__new__(cls, (rule, where, message))

    def __str__(self):
        return f"{self[0]:<12} {self[1]}  {self[2]}"


def load_registry(path: Path = CLAIMS) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def registry_texts(reg: dict) -> list:
    """Every sentence the registry itself owns: allowed claims, state sentences, stamp and band templates. These may use words the
    free text may not (the S0 sentence says 'not yet validated')."""
    out = []
    for c in reg.get("claims", {}).values():
        if c.get("allowed"):
            out += [c.get("text"), c.get("text_template")]
    for s in reg.get("states", {}).values():
        out += [s.get("caveat"), s.get("adds")]
    out += [reg.get("stamp", {}).get("template")]
    out += list(reg.get("band_lines", {}).values())
    return [t for t in out if t]


def _template_regex(template: str) -> re.Pattern:
    parts = [re.escape(p) for p in PLACEHOLDER.split(template)]
    return re.compile(r".*?".join(parts), re.S)


def mask_allowed(text: str, reg: dict) -> str:
    """Blank out the registry sentences found in `text` (exact or as a filled template)."""
    for t in sorted(registry_texts(reg), key=len, reverse=True):      # longest first: a short claim must not eat the front of a longer sentence
        rx = _template_regex(t) if PLACEHOLDER.search(t) else re.compile(re.escape(t))
        text = rx.sub(lambda m: " " * len(m.group(0)), text)
    return text


def forbidden_regexes(reg: dict) -> list:
    out = []
    for ph in reg.get("forbidden_phrases", []):
        out.append((ph, re.compile(r"(?<![A-Za-z])" + re.escape(ph) + r"(?![A-Za-z])", re.I)))
    return out


def validation_numbers(val: dict | None) -> set:
    """Every number (as written, no thousands separator) that appears in validation.json, for the ratio rule."""
    nums = set()

    def walk(x):
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, (int, float)):
            nums.add(_norm(x))
            if isinstance(x, float) and 0 <= x <= 1:
                nums.add(_norm(round(x * 100, 1)))
                nums.add(_norm(round(x * 100)))
        elif isinstance(x, str):
            for m in re.findall(r"\d+(?:\.\d+)?", x):
                nums.add(_norm(float(m)))
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(val or {})
    return nums


def _norm(x) -> str:
    f = float(x)
    return str(int(f)) if f == int(f) else f"{f:g}"


def lint_text(text: str, where: str, reg: dict, val_nums: set, rules: set | None = None) -> list:
    """Findings of one user-facing string. `rules` limits the checks (default all)."""
    rules = rules or {"forbidden", "bare-reaper", "ratio"}
    findings = []
    masked = mask_allowed(text, reg)
    if "forbidden" in rules:
        for ph, rx in forbidden_regexes(reg):
            if rx.search(masked):
                rule = "calibrated" if ph.lower() in WORD_RULES else "forbidden"
                findings.append(Finding(rule, where, f"forbidden phrase {ph!r} outside an allowed claim"))
    if "bare-reaper" in rules:
        covered = [m.span() for m in REAPER_OK.finditer(masked)]
        for m in REAPER.finditer(masked):
            if not any(a <= m.start() and m.end() <= b for a, b in covered):
                findings.append(Finding("bare-reaper", where, f"Reaper number {m.group(0)!r} without its band"))
    if "ratio" in rules:
        for m in RATIO.finditer(masked):
            nums = re.findall(r"\d+(?:[.,]\d+)?", m.group(0))
            if not all(_norm(n.replace(",", ".")) in val_nums for n in nums):
                findings.append(Finding("ratio", where, f"figure {m.group(0)!r} does not come from validation.json"))
    return findings


def lint_strings(strings: dict, reg: dict, val: dict | None, origin: str = "strings", rules: set | None = None) -> list:
    nums = validation_numbers(val)
    out = []
    for key in sorted(strings):
        v = strings[key]
        if isinstance(v, str):
            out += lint_text(v, f"{origin}:{key}", reg, nums, rules)
    return out


def lint_render(render: dict, reg: dict) -> list:
    """Checks on what the built front end actually shows (a JSON snapshot produced by a front-end test)."""
    out = []
    state = render.get("state")
    if state != reg.get("state"):
        out.append(Finding("caveat", "render", f"rendered state {state!r} differs from the registry state {reg.get('state')!r}"))
    want = (reg.get("states", {}).get(reg.get("state"), {}) or {}).get("caveat")
    if render.get("caveat") != want:
        out.append(Finding("caveat", "render", "above-the-fold sentence differs from the sentence of the registry state"))
    expected = reg.get("band_badge", {}).get(reg.get("state"))
    got = (render.get("band_badge") or "").lower()
    if expected is not None and got and got != expected:
        out.append(Finding("band-badge", "render", f"melee band badge is {got!r}, the registry gives {expected!r} for state {reg.get('state')}"))
    surv_allowed = bool(reg.get("claims", {}).get("C-SURV", {}).get("allowed"))
    if (render.get("survivability_badge") or "").lower() == "verified rule" and not surv_allowed:
        out.append(Finding("surv-badge", "render", "survivability rendered 'Verified rule' while C-SURV is not allowed"))
    if render.get("claims_loaded") is False:
        out.append(Finding("caveat", "render", "the registry was not loaded: the safe default must be state S0"))
    return out


def html_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", html)
    html = re.sub(r"(?s)<!--.*?-->", " ", html)
    html = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", html)


def flatten(doc, prefix="") -> dict:
    out = {}
    if isinstance(doc, dict):
        for k, v in doc.items():
            out.update(flatten(v, f"{prefix}{k}."))
    elif isinstance(doc, str):
        out[prefix.rstrip(".")] = doc
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--strings", action="append", default=[], help="JSON string dictionary (flat or nested)")
    ap.add_argument("--text", action="append", default=[], help="plain text or markdown file (concierge and launch copy)")
    ap.add_argument("--html", action="append", default=[], help="built HTML file or folder")
    ap.add_argument("--render", help="front-end render snapshot (JSON)")
    ap.add_argument("--claims", default=str(CLAIMS))
    ap.add_argument("--validation", default=str(VALIDATION))
    a = ap.parse_args(argv)
    reg = load_registry(Path(a.claims))
    vp = Path(a.validation)
    val = json.loads(vp.read_text(encoding="utf-8")) if vp.exists() else None
    findings = []
    for s in a.strings:
        findings += lint_strings(flatten(json.loads(Path(s).read_text(encoding="utf-8"))), reg, val, origin=Path(s).name)
    nums = validation_numbers(val)
    for t in a.text:
        findings += [Finding("concierge" if f[0] in ("calibrated", "forbidden") else f[0], f[1], f[2])
                     for f in lint_text(Path(t).read_text(encoding="utf-8"), Path(t).name, reg, nums)]
    for h in a.html:
        p = Path(h)
        for f in sorted(p.rglob("*.html")) if p.is_dir() else [p]:
            findings += lint_text(html_text(f.read_text(encoding="utf-8")), f.name, reg, nums)
    if a.render:
        findings += lint_render(json.loads(Path(a.render).read_text(encoding="utf-8")), reg)
    for f in findings:
        print(f)
    print(f"{len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
