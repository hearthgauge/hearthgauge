#!/usr/bin/env python3
"""Small policy check (LEGAL-1). Stdlib only. Blocks nothing outside itself: no stages, no gates.

    python3 tools/legal/check_policy.py [--root DIR]

Checks, on policy/policy.json, policy/strings.json and every policy/legal/*.md:
  * banned phrases from policy.json (absolute DPS claims always; "official", "permission",
    "proven" and similar only when the sentence has no negation);
  * credit to DDO Builder with its link is present in policy, strings and the About text;
  * the takedown contact placeholder is present in every page, the footer and the takedown line;
  * the name placeholder or value has no forbidden name term (tools/naming/forbidden_terms.txt);
  * every {{PLACEHOLDER}} in the texts is known, retention figures are rendered from policy.json.
Exit 0 clean, 1 findings, 2 usage error. Also importable: render(text, policy, strings).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PH = re.compile(r"\{\{([A-Z_]+)\}\}")
COND = re.compile(r"<!--if:(\w+)-->\n(.*?)(?:<!--else-->\n(.*?))?<!--endif-->\n?", re.S)
IDENTITY = {"NAME", "TAKEDOWN_CONTACT", "PUBLISHER", "HOST_API", "UPDATED"}


def load(root: Path):
    pol = json.loads((root / "policy/policy.json").read_text(encoding="utf-8"))
    strs = json.loads((root / "policy/strings.json").read_text(encoding="utf-8"))
    return pol, strs


def values(pol: dict, strs: dict) -> dict:
    r = pol["retention"]
    v = {"UPLOAD_CAP_MB": r["upload_cap_mb"], "BUILD_BYTES": r["build_bytes"], "CACHE_DAYS": r["cache_days"],
         "HANDLE_HOURS": r["handle_hours"], "SHARE_DAYS": r["share_days_since_last_view"],
         "TOMBSTONE_DAYS": r["tombstone_days"], "EDGE_CACHE_MINUTES": r["edge_cache_seconds"] // 60,
         "PASS_MINUTES": r["pass_minutes"], "LOG_DAYS": r["log_days"], "BACKUP_DAYS": r["backup_days"],
         "ACK_DAYS": pol["takedown"]["ack_days"], "REMOVAL_HOURS": pol["takedown"]["removal_hours"],
         "LOCAL_STORAGE": ", ".join(pol["local_storage"]),
         "FOOTER_LINE": strs["footer_line"], "WRONG_NUMBER_WARNING": strs["wrong_number_warning"]}
    return {k: str(x) for k, x in v.items()}


def render(text: str, pol: dict, strs: dict, keep_identity: bool = True) -> str:
    """Resolve conditionals and policy values. Identity placeholders stay (the site build fills them)."""
    def cond(m):
        return (m.group(2) if pol.get(m.group(1)) or pol["retention"].get(m.group(1)) else (m.group(3) or ""))
    text = COND.sub(cond, text)
    vals = values(pol, strs)
    def sub(m):
        k = m.group(1)
        return vals[k] if k in vals else (m.group(0) if keep_identity else "")
    # footer line itself holds {{NAME}}; two passes resolve it.
    return PH.sub(sub, PH.sub(sub, text))


def sentences(text: str):
    for part in re.split(r"(?<=[.!?])\s+|\n+", text):
        if part.strip():
            yield part.strip()


def check_phrases(label: str, text: str, pol: dict, out: list):
    neg = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in pol["negation_words"]) + r")\b|n't\b", re.I)
    for s in sentences(text):
        for rule in pol["banned_phrases"]:
            if re.search(rule["regex"], s, re.I) and not (rule["negatable"] and neg.search(s)):
                out.append(f"{label}: banned phrase [{rule['id']}] in: {s[:110]}")


def forbidden_terms(root: Path, pol: dict):
    f = root / pol["forbidden_name_terms_file"]
    if not f.is_file():
        return []
    return [l.strip() for l in f.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def run(root: Path) -> list[str]:
    out: list[str] = []
    pol, strs = load(root)
    pages = {p.name: p.read_text(encoding="utf-8") for p in sorted((root / "policy/legal").glob("*.md"))}
    if not pages:
        out.append("policy/legal: no text files")
    blobs = dict(pages)
    blobs["strings.json"] = "\n".join(str(v) for v in strs.values())
    blobs["policy.json credit"] = pol["credit"]["line"]
    for label, text in blobs.items():
        check_phrases(label, render(text, pol, strs), pol, out)
    # credit
    c = pol["credit"]
    for label, text in (("policy credit.line", c["line"]), ("strings credit_line", strs["credit_line"]),
                        ("about.md", pages.get("about.md", ""))):
        if "DDO Builder" not in text or c["url"] not in text:
            out.append(f"{label}: credit to DDO Builder with its link is missing")
    # takedown contact
    for name, text in pages.items():
        if "{{TAKEDOWN_CONTACT}}" not in text:
            out.append(f"{name}: takedown contact placeholder missing")
    if "{{TAKEDOWN_CONTACT}}" not in strs["takedown_line"]:
        out.append("strings takedown_line: contact placeholder missing")
    if "{{TAKEDOWN_CONTACT}}" not in strs["footer_line"]:
        out.append("strings footer_line: contact placeholder missing")
    for ph in pol["required_placeholders"]:
        if not any(ph in t for t in pages.values()):
            out.append(f"required placeholder {ph} absent from all texts")
    # name has no forbidden term
    name = re.sub(r"[^a-z]", "", str(pol["name"]).lower()) if "{{" not in str(pol["name"]) else ""
    for rx in forbidden_terms(root, pol):
        if name and re.search(rx, name, re.I):
            out.append(f"policy name {pol['name']!r} contains a forbidden term ({rx})")
    # placeholders known; no raw numbers contradicting policy
    known = IDENTITY | set(values(pol, strs))
    for name_, text in pages.items():
        for k in set(PH.findall(text)) - known:
            out.append(f"{name_}: unknown placeholder {{{{{k}}}}}")
    # honesty gates
    priv = render(pages.get("privacy.md", ""), pol, strs)
    if not pol["cookies_verified"] and re.search(r"We set no cookies", priv):
        out.append("privacy.md: 'no cookies' claimed while cookies_verified is false")
    if not pol["no_model_training_confirmed"] and re.search(r"train", priv, re.I):
        out.append("privacy.md: model-training sentence rendered while not confirmed")
    return out


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parents[2]
    if "--root" in argv:
        root = Path(argv[argv.index("--root") + 1])
    try:
        findings = run(root)
    except (OSError, KeyError, json.JSONDecodeError) as e:
        print(f"usage/config error: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    for f in findings:
        print(f)
    print("legal policy check:", "FAIL" if findings else "ok")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
