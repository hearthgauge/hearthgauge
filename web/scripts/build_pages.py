"""Build the static pages of the site and its security headers (LEGAL-3, FRONTEND-14, FRONTEND-16).

  policy/legal/*.md                  -> web/privacy.html, terms.html, takedown.html, credits.html
  validation/claims.json, validation/public/validation.json, validation/public/validation.en.md
                                     -> web/method.html
  web/config/site.json               -> web/_headers (CSP connect-src names the API origin), web/robots.txt, web/sitemap.xml
  web/{index,r,build,kb}.html        -> the hand-written shells, with their dictionary text and footer navigation written in
  policy/legal/{sources,calibration}.md -> web/sources.html, calibration.html

The UI dictionary is the merge of src/i18n/en.json, en.build.json and en.kb.json (a key in two files is an error; the last
two may be missing or empty).

Placeholders: retention figures and conditionals are rendered by tools/legal/check_policy.py from policy/policy.json.
The identity placeholders ({{NAME}}, {{TAKEDOWN_CONTACT}}, {{PUBLISHER}}, {{HOST_API}}, {{UPDATED}}) are filled from
web/config/site.json, else from policy/policy.json, and stay as written while the owner has not set a value.

The output is committed (a static host needs no build step); a test rebuilds it in memory and compares.
Run from the repo root:  python3 web/scripts/build_pages.py          (write)
                         python3 web/scripts/build_pages.py --check  (exit 1 when a file is out of date)
                         python3 web/scripts/build_pages.py --site FILE --out DIR
The last form writes the pages and config/site.json of ONE deployed site into DIR (an assembled copy of web/): FILE is a JSON object whose keys replace
those of web/config/site.json (apiBase, repoUrl, turnstileSiteKey). The repository keeps these values empty.
"""
from __future__ import annotations

import html
import importlib.util
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
PH = re.compile(r"\{\{([A-Z_]+)\}\}")
LEGAL_PAGES = {"privacy": "Privacy", "terms": "Terms", "takedown": "Takedown", "credits": "Credits",
               "sources": "Sources", "calibration": "Calibration"}
DICTIONARY_FILES = ("en.json", "en.build.json", "en.kb.json", "en.improve.json")
SHELLS = {"index.html": "", "r.html": "", "build.html": "", "kb.html": "/kb", "improve.html": "/improve"}      # shell -> footer path marked current
SAFE_HREF = re.compile(r"^(https?://|/|#|mailto:)", re.I)
CSP_SCRIPT_HOST = "https://challenges.cloudflare.com"


def jload(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_dictionary() -> dict:
    """en.json + en.build.json + en.kb.json merged, as web/src/i18n.js does. Raises ValueError on a key in two files."""
    out: dict = {}
    owner: dict = {}
    for name in DICTIONARY_FILES:
        path = WEB / "src/i18n" / name
        if not path.is_file():
            if name == "en.json":
                raise FileNotFoundError(path)
            continue
        text = path.read_text(encoding="utf-8")
        part = json.loads(text) if text.strip() else {}
        for key, value in part.items():
            if key in out:
                raise ValueError(f"dictionary key {key!r} is in both {owner[key]} and {name}")
            out[key], owner[key] = value, name
    return out


def policy_module():
    spec = importlib.util.spec_from_file_location("check_policy", ROOT / "tools/legal/check_policy.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- placeholders

def contact_label(site: dict) -> str:
    """The contact as words: site.contact.label (e.g. "Kmilo06 on Discord"), else the older flat contactEmail."""
    c = site.get("contact") or {}
    if isinstance(c, dict) and c.get("kind") == "discord" and c.get("handle"):
        return str(c.get("label") or f"{c['handle']} on Discord")
    if isinstance(c, dict) and c.get("kind") == "email" and c.get("handle"):
        return str(c.get("label") or c["handle"])
    return str(site.get("contactEmail") or "")


def identity_values(site: dict, pol: dict) -> dict:
    """Real values only. A value that is still a {{PLACEHOLDER}} is left out, so the placeholder stays in the page."""
    host = urlparse(site.get("apiBase") or "").netloc
    cand = {
        "NAME": [site.get("name"), pol.get("name")],
        "TAKEDOWN_CONTACT": [contact_label(site), pol.get("takedown_contact")],
        "PUBLISHER": [site.get("publisher"), pol.get("publisher")],
        "HOST_API": [host, pol.get("host_api")],
        "UPDATED": [site.get("updated"), pol.get("updated")],
    }
    out = {}
    for key, options in cand.items():
        for v in options:
            if v and not PH.search(str(v)):
                out[key] = str(v)
                break
    return out


def fill_identity(text: str, values: dict) -> str:
    return PH.sub(lambda m: values.get(m.group(1), m.group(0)), text)


# ---------------------------------------------------------------- tiny markdown

def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section"


def inline(text: str) -> str:
    """Escape, then links, bare URLs, code and bold. No raw HTML survives."""
    stash: list[str] = []

    def keep(markup: str) -> str:
        stash.append(markup)
        return f"\x00{len(stash) - 1}\x00"

    def code(m):
        return keep(f"<code>{html.escape(m.group(1), quote=False)}</code>")

    def link(m):
        href = m.group(2)
        if not SAFE_HREF.match(href):
            return m.group(0)
        ext = ' rel="noopener noreferrer"' if href.lower().startswith("http") else ""
        return keep(f'<a href="{html.escape(href)}"{ext}>{html.escape(m.group(1), quote=False)}</a>')

    def bare(m):
        url = m.group(0)
        tail = ""
        while url and url[-1] in ".,;:)":
            tail = url[-1] + tail
            url = url[:-1]
        return keep(f'<a href="{html.escape(url)}" rel="noopener noreferrer">{html.escape(url, quote=False)}</a>') + tail

    text = re.sub(r"`([^`]+)`", code, text)
    text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, text)
    text = re.sub(r"https?://[^\s<>\x00]+", bare, text)
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: stash[int(m.group(1))], text)


def scroll_label(head) -> str:
    """Accessible name of a scrollable table region: its column names, without markup."""
    return "Table: " + ", ".join(re.sub(r"[`*]", "", c).strip() for c in head)


def markdown(src: str) -> str:
    out: list[str] = []
    lines = src.splitlines()
    i, para, items, kind = 0, [], [], None

    def flush():
        nonlocal para, items, kind
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>")
        if items:
            out.append(f"<{kind}>" + "".join(f"<li>{inline(x)}</li>" for x in items) + f"</{kind}>")
        para, items, kind = [], [], None

    while i < len(lines):
        line = lines[i].rstrip()
        s = line.strip()
        if not s or re.fullmatch(r"<!--.*-->", s):
            flush()
        elif (m := re.match(r"(#{1,4})\s+(.*)", s)):
            flush()
            n = len(m.group(1))
            out.append(f'<h{n} id="{_slug(m.group(2))}">{inline(m.group(2))}</h{n}>')
        elif s.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            i -= 1
            head, body = rows[0], [r for r in rows[1:] if not all(re.fullmatch(r":?-{3,}:?", c) for c in r)]
            out.append(f'<div class="scroll" tabindex="0" role="region" aria-label="{html.escape(scroll_label(head))}"><table><thead><tr>' + "".join(f'<th scope="col">{inline(c)}</th>' for c in head) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in body) + "</tbody></table></div>")
        elif re.match(r"([-*]|\d+\.)\s+", s):
            k = "ol" if s[0].isdigit() else "ul"
            if items and k != kind:
                flush()
            if para:
                flush()
            kind = k
            items.append(re.sub(r"^([-*]|\d+\.)\s+", "", s))
        elif s == "---":
            flush()
            out.append("<hr>")
        else:
            if items:
                flush()
            para.append(s)
        i += 1
    flush()
    return "\n".join(out)


# ---------------------------------------------------------------- page shell

BRAND_SVG = ('<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round">'
             '<path d="M4 3h16v9c0 5-3.6 8-8 9.5C7.6 20 4 17 4 12z"/><path d="M12 7.5c1.6 1.8 3 3.4 3 5.4a3 3 0 0 1-6 0c0-1.3.7-2.2 1.5-3 '
             '.1 1 .6 1.6 1.2 1.9-.3-1.6-.3-2.8.3-4.3z" fill="currentColor" stroke-width="1"/></svg>')


def header_html(en: dict, name: str, path: str) -> str:
    items = "".join(f'<a href="{h}"{CURRENT if h == path else ""} data-i18n="{k}">{html.escape(en[k])}</a>' for h, k in (("/", "nav.check"), ("/kb", "nav.library"), ("/improve", "nav.improve")))
    return (f'<header class="site">\n  <p class="brand"><a href="/" aria-label="{html.escape(name)}, start page">{BRAND_SVG}'
            f'<span id="site-name">{html.escape(name)}</span></a></p>\n'
            f'  <nav class="top-nav" aria-label="Main" data-i18n-aria="nav.main">{items}</nav>\n</header>')


CURRENT = ' aria-current="page"'


def nav_html(en: dict, path: str = "", pretty: bool = False) -> str:
    items = [("/method", "nav.method"), ("/sources", "nav.sources"), ("/calibration", "nav.calibration"),
             ("/privacy", "nav.privacy"), ("/terms", "nav.terms"), ("/takedown", "nav.takedown"),
             ("/credits", "nav.credits")]
    cur = ' aria-current="page"'
    li = "".join(f'<li><a href="{h}"{cur if h == path else ""} data-i18n="{k}">{html.escape(en[k])}</a></li>' for h, k in items)
    if pretty:       # the hand-written shells keep one link per line
        lines = "\n".join("      " + x for x in li.replace("</li><li>", "</li>\n<li>").split("\n"))
        return f'<nav aria-label="Site" data-i18n-aria="nav.label">\n    <ul class="foot-nav">\n{lines}\n    </ul>\n  </nav>'
    return f'<nav aria-label="Site" data-i18n-aria="nav.label"><ul class="foot-nav">{li}</ul></nav>'


SHARE_IMAGE_ALT = "A build result on Hearthgauge: damage, solo leveling, Reaper reach and rule check"
UNINDEXED = {"r.html", "build.html", "404.html"}       # a shell that serves many addresses has no single canonical one; 404 and shared results are noindex
ADDRESS_META = re.compile(r'(?:<link rel="canonical"[^>]*>|<meta property="og:(?:url|image|image:width|image:height|image:alt)"[^>]*>'
                          r'|<meta name="twitter:card"[^>]*>|<link rel="apple-touch-icon"[^>]*>)\n')


def address_meta(site: dict, path: str, indexed: bool = True) -> str:
    """Canonical address and share image, absolute as crawlers and chat previews need them. Without ``siteUrl`` only the plain card is written."""
    base = (site.get("siteUrl") or "").rstrip("/")
    icon = '<link rel="apple-touch-icon" href="/apple-touch-icon.png">\n'
    if not base:
        return '<meta name="twitter:card" content="summary">\n' + icon
    at = html.escape(base + path)
    own = f'<link rel="canonical" href="{at}">\n<meta property="og:url" content="{at}">\n' if indexed else ""
    return (own + f'<meta property="og:image" content="{html.escape(base)}/share.png">\n<meta property="og:image:width" content="1200">\n<meta property="og:image:height" content="630">\n'
            f'<meta property="og:image:alt" content="{html.escape(SHARE_IMAGE_ALT)}">\n<meta name="twitter:card" content="summary_large_image">\n' + icon)


def fill_address(text: str, site: dict, rel: str, path: str) -> str:
    """Write :func:`address_meta` just before the icon link, in place of an earlier version of it."""
    text = ADDRESS_META.sub("", text)
    mark = '<link rel="icon"'
    return text.replace(mark, address_meta(site, path, rel not in UNINDEXED) + mark, 1)


def page(title: str, description: str, body: str, ctx: dict, path: str) -> str:
    en, name = ctx["en"], ctx["values"].get("NAME", "{{NAME}}")
    footer_line = html.escape(fill_identity(ctx["strings"]["footer_line"], ctx["values"]))
    t, d = html.escape(f"{title} | {name}"), html.escape(description)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{t}</title>
<meta name="description" content="{d}">
<meta name="color-scheme" content="light dark">
<meta name="referrer" content="no-referrer">
<meta name="theme-color" content="#e9e2cf" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#10131a" media="(prefers-color-scheme: dark)">
<meta property="og:type" content="website">
<meta property="og:title" content="{t}">
<meta property="og:description" content="{d}">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="preload" href="/src/fonts/source-serif-4-latin-400-normal.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="/src/fonts/ibm-plex-sans-latin-400-normal.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="/src/fonts/ibm-plex-sans-latin-600-normal.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="/src/fonts/ibm-plex-mono-latin-500-normal.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="/src/styles.css">
<script type="module" src="/src/page.js"></script>
</head>
<body>
<a class="skip" href="#main" data-i18n="a11y.skip">{html.escape(en["a11y.skip"])}</a>
{header_html(en, name, path)}
<main id="main" tabindex="-1" class="doc">
<div class="doc-sheet"><div class="doc-in">
{body}
</div></div>
</main>
<footer class="site">
  <p id="footer-line">{footer_line}</p>
  <p id="credit"></p>
  <p id="takedown"></p>
  <p id="refreshed" class="note"></p>
  {nav_html(en, path)}
</footer>
</body>
</html>
"""


def first_paragraph(md: str) -> str:
    for block in re.split(r"\n\s*\n", md):
        b = block.strip()
        if b and not b.startswith(("#", "<!--", "|", "-")) and not b.lower().startswith("last updated"):
            return re.sub(r"\s+", " ", re.sub(r"[`*]", "", b))[:155]
    return ""


# ---------------------------------------------------------------- legal pages

def legal_pages(ctx: dict) -> dict:
    pol, strs, mod = ctx["policy"], ctx["strings"], ctx["mod"]
    out = {}
    for stem, title in LEGAL_PAGES.items():
        src = (ROOT / "policy/legal" / f"{stem}.md").read_text(encoding="utf-8")
        text = fill_identity(mod.render(src, pol, strs), ctx["values"])
        out[f"{stem}.html"] = page(title, first_paragraph(text) or title, markdown(text), ctx, f"/{stem}")
    return out


# ---------------------------------------------------------------- method page

def export_steps(cap_mb) -> list:
    return [
        "Open your character in DDO Builder.",
        "Choose File, then Save (or Save As). The menu names can differ a little between DDO Builder versions; look for the save command.",
        "Keep the file name ending .DDOBuild. The file is plain text. Do not zip it and do not send a screenshot.",
        f"Drop that file on the start page, or choose it there. Files larger than {cap_mb} MB are refused; a build file is normally far smaller.",
    ]


# The repository is private for now, so a Source line names the public thing (a registry, a file kind), not a repo path.
def source(*refs: str) -> str:
    return '<p class="note source">Source: ' + ", ".join(html.escape(r) for r in refs) + "</p>"


# Internal wording in validation.en.md (task ids, gate names, raw status words) rewritten for readers.
_SCRUB = [
    (r"mutation test \(VALIDATION-9\)", "a rule-check test not yet run"),
    (r"VALIDATION-17 bar", "a larger sheet comparison not yet done"),
    (r"M1 \(rank agreement\)", "test of the skull order against player claims"),
    (r"M2 \(after launch, fresh builds only\)", "test on fresh builds after launch"),
    (r"M3 \(after launch\)", "compare test after launch"),
    (r"Swap record not regenerated \(capture file not found\)", "Direction of the compare not measured yet"),
    (r"rank_agreement\.band_coverage", "the coverage figure in the numbers section"),
    (r"survivability_match", "the sheet match figures in the numbers section"),
    (r"C-[A-Z-]+ stays not allowed until its numbers are filled", "that claim stays off until its numbers exist"),
    (r"C-SURV stays not allowed", "no accuracy claim is made"),
    (r"\bnot_run\b", "not run yet"),
    (r"\bsource_missing\b", "source missing"),
    (r"\bAUC\b", "ranking score"),
    (r"\bSpearman\b", "rank correlation"),
    (r"one MAD", "one typical spread"),
    (r"\(in-sample\)", "(also used to fit the model)"),
    (r"\bgear rho\b", "gear correlation"),
    (r"\bviability labels\b", "skull labels"),
    (r"\bProvenance stamp\b", "Data stamp"),
    (r"DDO Builder \{version\}", "DDO Builder"),
    (r"guard live on four engines", "guard live on four model types"),
    (r"\bReaper solo band\b", "Reaper solo range"),
    (r"\bHidden in v1\b", "Not shown"),
    (r"mutation test runs", "test on deliberately broken builds is run"),
    (r"a rule-check test not yet run", "a test on deliberately broken builds, not yet run"),
    (r"false alarm rate unmeasured", "false alarm rate not measured"),
    (r"\| Gate to upgrade \|", "| What would raise the badge |"),
    (r"\| What the evidence says \|", "| What the checks found |"),
    (r"\| What we can claim \|", "| What the site says |"),
    (r"\| Provenance stamp \|", "| Data origin lines |"),
    (r"\| Data stamp \|", "| Data origin lines |"),
    (r"Verdict: relative index", "Relative index"),
    (r"Overlap wording; ", "Only the overlap sentence is used; "),
    (r"overlap wording only", "only the overlap sentence is used"),
    (r"\| none \|\n", "| none |\n"),
]

_LEVEL_EDITS = [
    ("| Test | What it checks | Verdict | Result |", "| Check | What it checks | Outcome | Result |"),
    ("Rank and sign of the Comfort index, positives against negatives", "Whether the leveling comfort score ranks good builds above bad ones"),
    ("on 6 positives and 3 negatives", "on 6 good and 3 bad builds"),
    ("no threshold", "no pass mark"),
    ("3 of 3 concordant", "3 of 3 in the same order"),
    ("Agreement with one author's power rank", "Agreement with one author's power ranking"),
    ("Mechanics against the multi-snapshot file", "Game rules against a file of builds saved at several levels"),
    ("Milestone ledger against community spike levels", "Power-spike levels against what players report"),
    ("Negative control against random legal builds", "Comparison with random legal builds"),
    ("Reaper-negative, community-positive builds", "Builds players like but Reaper treats badly"),
    ("above the pool median plus one typical spread", "above the median of the pool plus a typical spread"),
    ("Robustness to gear policy and AP order", "Does the result hold when gear choices or the order of ability points change"),
    ("gear correlation 0.964 on 63; order not testable", "gear correlation 0.964 on 63 builds; the ability point order could not be tested"),
    ("Prospective labels after update 81.4", "Skull labels made after update 81.4"),
    ("Adversarial injection of token AoE and token self-heal", "Deliberately adding fake area damage and fake self-healing"),
    ("one injection reaches ok, one is vacuous", "one fake passed as fine, one test was empty"),
    ("Dispersion threshold and the guard", "Spread limit and its safety check"),
    ("guard live on four model types", "safety check active on four model types"),
    ("Rank agreement with timed anchors", "Ranking against timed runs"),
    ("Comfort index", "leveling comfort score"),
]
_LEVEL_WORDS = {"underpowered": "not enough data", "pass": "passed", "fail": "failed", "report-only": "for information", "partial": "partly done", "not-run": "not run yet"}


def level_scrub(text: str) -> str:
    text = scrub(text)
    for quote, rewrite in _LEVEL_EDITS:
        if quote in text and _numbers(rewrite) <= _numbers(quote):
            text = text.replace(quote, rewrite)
    def row(m):
        return f"| {m.group(1)} | {m.group(2)} | {_LEVEL_WORDS.get(m.group(3), m.group(3))} |"
    text = re.sub(r"(?m)^\| V(\d+) \| ([^|]*) \| ([a-z-]+) \|", row, text)
    text = text.replace("Two of them, V2 and V6, are used only as examples for the rule check, on arrival and spike levels.",
                        "Two of them, the arrival level and the spike level checks, are used only as examples for the rule check.")
    return text


# Copy-review rewrites: (text the generator renders, plain rewrite). A rewrite may only reuse numbers its quote already has,
# so every figure still comes from the validation data; a quote that no longer matches is skipped, never forced.
_COPY_EDITS = [
    ("Spell family rank correlation 0.89 on 6 characters; all families 0.24 on 8; physical engines 6x to 40x low; skull labels fitted on 33 builds, test half inspected",
     "For spell builds, the ordering matched player reports on 6 characters (correlation 0.89), too few to rely on. Across all build types on 8 characters it was only 0.24. For non-spell (physical) builds the index came out 6x to 40x low. The skull labels were fitted on 33 builds, so the test half is no longer a fresh check."),
    ("Legacy path 9 of 11 within one band but 7 rows in-sample; absolute path leave-one-unit-out 3 of 9 within one, mean error 2.44; coverage of the displayed band on the clean units is in the coverage figure in the numbers section",
     "Older method: 9 of 11 builds within one skull step of player reports, but 7 of those were also used to fit it. Current method, tested by leaving each build out in turn: 3 of 9 within one step, with an average miss of 2.44 skulls. Coverage of the displayed range is in the numbers section."),
    ("Relative index, not DPS. Not validated against in-game sheets. No cross-engine ordering.",
     "Relative index, not DPS. Not yet validated against in-game sheets. Do not rank builds rated with different model types against each other."),
    ("Checks N listed rules; no accuracy claim",
     "Checks a fixed list of rules. It does not claim to catch every problem."),
    ("Estimate badge; no accuracy claim is made",
     "Estimate badge. We do not claim these figures match the in-game sheet."),
    ("Provenance only; the model was fitted before update 81.4",
     "Only says where the data comes from. The model was fitted on player reports from before update 81.4."),
    ("These tests check the leveling comfort index, which is hidden in v1. None of them supports the verdict, the Reaper band, the compare or the rule check.",
     "These tests check the leveling estimate shown on a result. Some of them fail and one has too little data, so it stays a Rough guess. None of them supports the relative index, the Reaper range, the what if comparison or the rule check."),
    ("Rough guess for every engine family until the registry reaches S1",
     "Rough guess for every kind of build until more checks have been done"),
    ("V2 and V6 are shown only as rule-check exhibits on arrival and spike levels.",
     "Two of them, V2 and V6, are used only as examples for the rule check, on arrival and spike levels."),
]


def _numbers(s: str) -> set:
    return set(re.findall(r"\d+(?:\.\d+)?", s))


def scrub(text: str) -> str:
    for pat, rep in _SCRUB:
        text = re.sub(pat, rep, text)
    for quote, rewrite in _COPY_EDITS:
        if quote in text and _numbers(rewrite) <= _numbers(quote):
            text = text.replace(quote, rewrite)
    text = re.sub(r"\{\w+\}", "a number", text)
    return re.sub(r"\bsrc#[\w-]+", "", text)


_PLACEHOLDER_WORDS = {"builder_version": "a version", "date": "a date", "calibrated_on": "a number", "list_link": "the list of rules",
                      "b": "the first build", "n": "a number", "k": "a number", "m": "a number", "d": "a number", "f": "a number", "u": "a number", "a": "a number",
                      "t": "a number", "y": "a number", "units": "a number"}


def plain_placeholders(text: str) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: _PLACEHOLDER_WORDS.get(m.group(1), "a number"), text)


def _details(summary: str, inner: str) -> str:
    return f"<details><summary>{html.escape(summary)}</summary>{inner}</details>"


def _table_html(md_block: str) -> str:
    return markdown(md_block)


def _status(s: str) -> str:
    if s == "source_missing":
        return "Not measured yet"
    t = s.replace("_", " ")
    return t[:1].upper() + t[1:] + (" yet" if s == "not_run" else "")


#: Claims whose sentence is no longer true of the site, still "allowed" in validation/claims.json. The registry says a claim changes only in an
#: owner-approved commit (field approved_ref), so this script does not flip them: the method page does not print their row until the owner rules.
#: C-PROVENANCE: "the date we copied its facts" (the build page no longer shows the copy date). C-GROUPS: "builds whose estimated ranges overlap share a
#: group" (the library has no groups any more).
STALE_CLAIM_ROWS = frozenset({"C-PROVENANCE", "C-GROUPS"})


#: The one sentence every page uses for a wrong number (the legal texts carry the same words in policy/legal/*.md).
WRONG_NUMBER_HTML = ('To report a wrong number, use the "Something looks wrong?" form on the <a href="/improve">Improve page</a>; '
                     'if you cannot, send a direct message to {{TAKEDOWN_CONTACT}} starting with "Wrong number".')

#: What a claim row says while the claim is off, when "Not shown on this site." would be untrue of the figure it sits next to.
NOT_USED_NOTE = {"C-SURV": "The sentence about matching in-game sheets is not used. Effective hit points are shown under All the figures on a result, "
                           "with the Estimate badge and without this sentence."}


def method_body(ctx: dict) -> str:
    claims, val, cat = ctx["claims"], ctx["validation"], ctx["catalogue"]
    state = claims["state"]
    st = claims["states"][state]
    ra, rc, sv = val["rank_agreement"], val["rule_check"], val["survivability_match"]
    swap = val["swap_record"]
    cov = ra["band_coverage"]["clean_units"]
    ov, grp = sv["overall"], sv["groups"]
    badge_now = claims["band_badge"][state]
    parts = ['<h1 id="method">Method</h1>']
    parts.append("<p>How far to trust a result, and what it is based on.</p>")

    # (1) short answer, every figure read from the data
    untested = [name for name, status in (("The rule check", rc["status"]), ("the compare direction", swap["status"])) if status in ("not_run", "source_missing")]
    untested_txt = (" and ".join(untested) + (" have" if len(untested) > 1 else " has") + " not been tested yet.") if untested else ""
    parts.append('<h2 id="verdict">The short answer</h2>')
    parts.append(f"<p>The Reaper range is a <strong>{html.escape(badge_now)}</strong> today. "
                 f"The sheet match is {ov['k']} of {ov['m']} rows (hit points, armor class, saves). {html.escape(untested_txt)} "
                 "Read a figure like this: the badge says how much to trust it, and the word beside it (exact, modelled, estimate or rough) says what it rests on.</p>")
    parts.append(source("the site's list of allowed claims and the published validation results"))

    parts.append('<h2 id="what-it-does">What the tool does and does not do</h2>')
    parts.append("<p>It reads a .DDOBuild file and answers four questions: how hard the build hits, whether it follows the rules, how it levels and how far it solos in Reaper. "
                 "It can also compare two builds. How hard it hits is a relative index, placed among the library builds of the same style: the lower, middle or upper third, "
                 "with the hatched part showing how unsure we are, and never a position number. A style with only two to four library builds is drawn without a verdict, and one with fewer gets no placement. "
                 "How it levels is an estimate, evidence word rough (letter D): it reads every level as one player alone on Reaper 1, never on Elite or below. "
                 "For a kind of build the model was never compared with player reports for, the Reaper answer is a step of the scale (R1 to R3, R4 to R6, R7 or more), not one skull.</p>")
    parts.append("<p>" + inline(st["caveat"]) + "</p>")
    parts.append(source("the site's list of allowed claims"))

    parts.append('<h2 id="badges">How to read the badges and words</h2>')
    parts.append(f"<p>{html.escape(ctx['en']['detail.legend.how'])} The letters stay in the service, in the local tool and in the legend of each result.</p><ul>")
    for letter in "EMCD":
        word = claims["badge_map"][letter]
        parts.append(f"<li><strong>{html.escape(ctx['en'][f'evidence.word.{letter}'])}</strong> = {html.escape(cat[f'evidence.legend.{letter}'])} Badge: {html.escape(word)}.</li>")
    parts.append("</ul>")
    small = " This is deliberate: the checks done so far are too small to justify a stronger badge." if badge_now == "rough guess" else ""
    parts.append(f"<p>The Reaper range badge is {html.escape(badge_now.capitalize())} today, even when its evidence word is estimate (letter C).{small}</p>")
    parts.append(source("the site's list of allowed claims (badges)"))

    parts.append('<h2 id="how-to-export">How to export a build from DDO Builder</h2><ol>'
                 + "".join(f"<li>{html.escape(s)}</li>" for s in export_steps(ctx["policy"]["retention"]["upload_cap_mb"])) + "</ol>")
    parts.append("<p>If a file is refused as unreadable, export it again from DDO Builder and retry. "
                 "The sample builds on the start page show what a result looks like without a file.</p>")
    parts.append(source("the upload limit in the site policy"))

    # numbers: the single home of every figure
    parts.append('<h2 id="numbers">Current numbers</h2>')
    rows = [
        ("Skull range against player claims", f"{_status(ra['status'])}: {ra['manifest']['primary_units']} clean builds and {ra['manifest']['qualifying_pairs']} qualifying pairs so far; "
                                              f"it needs {ra['constants']['min_clean_units']} builds and {ra['constants']['min_pairs']} pairs"),
        ("Range coverage on clean builds", f"{cov['inside_band']} of {cov['units']} inside give or take {ra['band_coverage']['tolerance_skulls']} skulls"),
        ("Sheet match, HP, AC and saves", f"{ov['k']} of {ov['m']} comparable rows within tolerance"),
        ("Rule check test on deliberately broken builds", _status(rc["status"])),
        ("Compare direction (stat swaps)", _status(swap["status"])),
    ]
    parts.append('<div class="scroll" tabindex="0" role="region" aria-label="Table: Check, Result"><table><thead><tr><th scope="col">Check</th><th scope="col">Result</th></tr></thead><tbody>'
                 + "".join(f"<tr><td>{html.escape(a)}</td><td>{html.escape(b)}</td></tr>" for a, b in rows) + "</tbody></table></div>")
    parts.append(f"<p>We compared hit points, armor class and saves with in-game sheets on {ov['m']} rows from player videos. "
                 f"Only {ov['k']} matched (hit points {grp['hp']['k']} of {grp['hp']['m']}, armor class {grp['ac']['k']} of {grp['ac']['m']}, "
                 f"saves {grp['saves']['k']} of {grp['saves']['m']}), partly because many of those builds lack their real gear. Read survivability as a rough guide.</p>")
    parts.append(f"<p>A range of give or take {ra['band_coverage']['tolerance_skulls']} skulls covers most of the 10-skull scale, so holding the author's claim for "
                 f"{cov['inside_band']} of {cov['units']} clean builds is a weak check.</p>")
    parts.append(source("the published validation results"))

    # what was checked, per screen (validation.en.md through the scrub layer)
    parts.append('<h2 id="what-was-checked">What was checked, per screen</h2>')
    md = (ROOT / "validation/public/validation.en.md").read_text(encoding="utf-8")
    md = re.sub(r"^## What was tested and what was not, per screen\n", "", md, flags=re.M)
    md = re.sub(r"^<!--.*?-->\n", "", md, flags=re.M)
    blocks = re.split(r"(?m)^### ", md)
    screens = blocks[0]
    leveling = next((b for b in blocks[1:] if b.startswith("Leveling tests")), "")
    hidden = [l for l in screens.splitlines() if l.startswith("| Hidden in v1")]
    screens = "\n".join(l for l in screens.splitlines() if not l.startswith("| Hidden in v1"))
    parts.append(_details("The per-screen table, one row each", markdown(scrub(screens))))
    if hidden:
        parts.append("<p>Not shown on this site: Top Gear, group skull, per-source units, a 25-cell matrix and the build-choice questionnaire "
                     "(the one that picks builds for you). None of them backs any figure on a result. The questions on the "
                     '<a href="/improve">Improve</a> page are a different thing: they ask players what they see in game, and they choose no build for you.</p>')
    parts.append(source("the published validation summary"))

    # (5) FAQ
    parts.append('<h2 id="faq">Questions</h2>')
    privacy = ctx["strings"].get("upload_notice", "")
    faq = [
        ("Why a range and not one number?",
         f"The Reaper range carries a tolerance of give or take {ra['band_coverage']['tolerance_skulls']} skulls on melee builds, so the tool shows a range."),
        (f"Why is the Reaper range only {'an' if badge_now[:1].lower() in 'aeiou' else 'a'} {badge_now.capitalize()}?",
         f"The checks so far are small: the skull range was tested on {ra['manifest']['primary_units']} clean builds and the test needs {ra['constants']['min_clean_units']}. "
         "A badge improves only when new checks have been done."),
        ("Where does the placement among library builds come from?",
         "Every library build is run through the same code that answers an upload, with the same version of the model. If the model has changed since the library was computed, "
         "the page says how your build compares with our reference build of its style and does not place it."),
        ("What happens to my file?",
         (html.escape(privacy) + " " if privacy else "") + 'Details: <a href="/privacy">Privacy</a>.'),
        ("A number looks wrong, what do I do?",
         WRONG_NUMBER_HTML),
    ]
    for q, a in faq:
        a_html = a if "<a " in a else html.escape(a)
        parts.append(_details(q, f"<p>{a_html}</p>"))
    parts.append(source("the site's list of allowed claims and the privacy page"))

    # (3)(4) claims registry in a closed details, every row kept
    parts.append('<h2 id="claims">What the page may claim</h2>')
    parts.append(f"<p>Right now every Reaper range carries the {html.escape(badge_now.capitalize())} badge. The site uses one fixed list of sentences and badges, "
                 "and a badge only improves when new checks have been done. Claims marked Not used yet stay off until their evidence exists.</p>")
    parts.append("<p>The first column is the internal id of each sentence, kept so every row can be traced.</p>")
    reg = ['<div class="scroll" tabindex="0" role="region" aria-label="Table: Claim, Status, Sentence"><table><thead><tr><th scope="col">Claim id</th><th scope="col">Status</th><th scope="col">Sentence</th></tr></thead><tbody>']
    for cid, c in claims["claims"].items():
        if cid in STALE_CLAIM_ROWS:
            continue
        if c.get("allowed"):
            status, text = "May be shown", plain_placeholders(c.get("text") or c.get("text_template") or "")
        else:
            status, text = "Not used yet", NOT_USED_NOTE.get(cid, "Not shown on this site.")
        reg.append(f"<tr><td>{html.escape(cid)}</td><td>{status}</td><td>{html.escape(text)}</td></tr>")
    reg.append("</tbody></table></div>")
    parts.append(_details("Every sentence this site may show, one row each", "".join(reg)))
    if leveling:
        lev_md = level_scrub("### " + leveling)
        lev_md = re.sub(r"^### .*\n", "", lev_md, count=1)
        intro, _, table = lev_md.partition("\n| Check")
        parts.append("<h3>Leveling tests</h3>")
        parts.append(markdown(intro.strip()))
        parts.append(_details("The leveling checks, one row each", markdown("| Check" + table)))
    parts.append(source("the site's list of allowed claims"))

    parts.append('<h2 id="data">Where the data comes from</h2>')
    parts.append("<p>Rules data comes from the data files of DDO Builder by Maetrim. This is a credit, not an endorsement: the author of DDO Builder "
                 'has no part in this project. See <a href="/credits">Credits</a> for the full list.</p>')
    parts.append("<p>Each result ends with two lines. They say which DDO Builder version and game update the rules data comes from, when it was refreshed, "
                 "and which game update the Reaper fit is based on. They only say where the data comes from. They do not mean the numbers match in-game sheets.</p>")
    parts.append(source("the credits page and the site's list of allowed claims"))

    parts.append('<h2 id="wrong-number">Report a wrong number</h2>')
    parts.append(f"<p>If a number does not match the game or your own record: {WRONG_NUMBER_HTML} State the number, the letter next to it, and where you read the in-game value.</p>")
    parts.append(source("the Improve page and the takedown page"))
    # the parts above are already escaped HTML: escape the identity values too (quote=True, a placeholder may land in an attribute)
    return fill_identity("\n".join(parts), {k: html.escape(v, quote=True) for k, v in ctx["values"].items()})


def method_page(ctx: dict) -> dict:
    body = method_body(ctx)
    return {"method.html": page("Method", "What the numbers on a result are based on, how far they were checked, and what they do not tell you.", body, ctx, "/method")}


# ---------------------------------------------------------------- headers

def csp(site: dict) -> str:
    api = urlparse(site.get("apiBase") or "")
    api_origin = f"{api.scheme}://{api.netloc}" if api.scheme and api.netloc else ""
    connect = " ".join(filter(None, ["'self'", api_origin, CSP_SCRIPT_HOST]))
    return "; ".join([
        "default-src 'self'",
        f"script-src 'self' {CSP_SCRIPT_HOST}",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        f"connect-src {connect}",
        f"frame-src {CSP_SCRIPT_HOST}",
        "frame-ancestors 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "object-src 'none'",
    ])


def headers_file(site: dict) -> str:
    return f"""# Cloudflare Pages response headers. Written by web/scripts/build_pages.py from config/site.json; do not edit by hand.
/*
  Content-Security-Policy: {csp(site)}
  Strict-Transport-Security: max-age=63072000; includeSubDomains
  X-Content-Type-Options: nosniff
  X-Frame-Options: DENY
  Referrer-Policy: no-referrer
  Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()
  Cross-Origin-Opener-Policy: same-origin

/src/fonts/*
  Cache-Control: public, max-age=31536000, immutable

/r/*
  X-Robots-Tag: noindex

/s/*
  X-Robots-Tag: noindex
"""


# ---------------------------------------------------------------- driver

OVERLAY_KEYS = ("siteUrl", "apiBase", "repoUrl", "turnstileSiteKey", "contactEmail")


def read_overlay(path: Path) -> dict:
    """The values of one deployed site: known keys only, https addresses without a path (the repository address may have one). None of them is a secret."""
    over = jload(path)
    if not isinstance(over, dict) or set(over) - set(OVERLAY_KEYS) or not all(isinstance(v, str) for v in over.values()):
        raise ValueError(f"{path} must be a JSON object of texts with the keys {', '.join(OVERLAY_KEYS)} only. Fix: remove the other keys.")
    for key in ("siteUrl", "apiBase", "repoUrl"):
        u = urlparse(over.get(key) or "https://ok")
        if u.scheme != "https" or not re.fullmatch(r"[a-z0-9.-]+", u.netloc) or u.query or u.fragment or (key != "repoUrl" and u.path):
            raise ValueError(f"{key} in {path} is not a plain https address. Fix: write it like https://example.org, with no slash at the end.")
    return over


def context(overlay: dict | None = None) -> dict:
    pol = jload(ROOT / "policy/policy.json")
    strings = jload(ROOT / "policy/strings.json")
    site = {**jload(WEB / "config/site.json"), **(overlay or {})}
    return {
        "mod": policy_module(), "policy": pol, "strings": strings, "site": site, "values": identity_values(site, pol),
        "en": load_dictionary(), "catalogue": jload(WEB / "src/i18n/catalogue.en.json")["messages"],
        "claims": jload(ROOT / "validation/claims.json"), "validation": jload(ROOT / "validation/public/validation.json"),
    }


def not_found_page(ctx: dict) -> dict:
    en = ctx["en"]
    body = (f'<div class="nf"><p class="cap">{html.escape(en["nf.code"])}</p>'
            f'<h1>{html.escape(en["nf.title"])}</h1>'
            f'<p class="lead">{html.escape(en["nf.text"])}</p>'
            f'<p><a class="btn btn-primary" href="/">{html.escape(en["nf.back"])}</a></p></div>')
    text = page(en["nf.title"], en["nf.text"], body, ctx, "/404")
    text = text.replace('<main id="main" tabindex="-1" class="doc">\n<div class="doc-sheet"><div class="doc-in">\n', '<main id="main" tabindex="-1">\n', 1)
    text = text.replace('\n</div></div>\n</main>', '\n</main>', 1)
    text = text.replace('<meta name="description"', '<meta name="robots" content="noindex">\n<meta name="description"', 1)
    return {"404.html": text}


# ---------------------------------------------------------------- hand-written shells (index.html, r.html)

I18N_TEXT = re.compile(r'(<(\w+)\b[^>]*\sdata-i18n="([\w.]+)"[^>]*>)([^<]*)(</\2>)')


FOOT_NAV = re.compile(r'<nav aria-label="Site" data-i18n-aria="nav\.label">.*?</nav>', re.S)


def fill_shell(text: str, ctx: dict, path: str = "") -> str:
    """The shells are written by hand; their static text is kept equal to the UI dictionary (no swap on load, and
    the page reads the same without JavaScript), and the policy lines are written in from policy/strings.json."""
    en = ctx["en"]

    def i18n(m):
        key = m.group(3)
        return m.group(1) + html.escape(en[key], quote=False) + m.group(5) if key in en else m.group(0)

    text = I18N_TEXT.sub(i18n, text)
    text = FOOT_NAV.sub(lambda m: nav_html(en, path, pretty=True), text)      # one footer navigation for every page, from nav_html
    lines = {"privacy-line": "upload_notice", "footer-line": "footer_line"}
    for el_id, key in lines.items():
        value = html.escape(fill_identity(ctx["strings"][key], ctx["values"]), quote=False)
        text = re.sub(rf'(<p id="{el_id}"[^>]*>)[^<]*(</p>)', lambda m, value=value: m.group(1) + value + m.group(2), text)
    return text


def shell_pages(ctx: dict) -> dict:
    return {rel: fill_shell((WEB / rel).read_text(encoding="utf-8"), ctx, path) for rel, path in SHELLS.items()}


def dictionary_problems(ctx: dict) -> list:
    """Static texts of the shells whose key is missing from the merged dictionary."""
    out = []
    for rel in SHELLS:
        for key in re.findall(r'data-i18n(?:-aria)?="([^"]+)"', (WEB / rel).read_text(encoding="utf-8")):
            if key not in ctx["en"]:
                out.append(f"web/{rel}: data-i18n key {key!r} is not in the dictionary")
    return out


def page_path(rel: str) -> str:
    """Address of a page file: ``index.html`` is ``/``, the others lose their extension (Cloudflare Pages serves them so)."""
    return "/" if rel == "index.html" else "/" + rel.removesuffix(".html")


def crawl_files(site: dict, paths: list) -> tuple:
    """robots.txt and sitemap.xml. Nothing is disallowed: shared results answer ``noindex``, which a crawler must be able to read."""
    base = (site.get("siteUrl") or "").rstrip("/")
    robots = "User-agent: *\nAllow: /\n" + (f"\nSitemap: {base}/sitemap.xml\n" if base else "")
    urls = "".join(f"  <url><loc>{html.escape(base + p)}</loc></url>\n" for p in paths) if base else ""
    return robots, f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}</urlset>\n'


def render_all(overlay: dict | None = None) -> dict:
    """{relative path under web/: text}"""
    ctx = context(overlay)
    files = {}
    files.update(shell_pages(ctx))
    files.update(legal_pages(ctx))
    files.update(method_page(ctx))
    files.update(not_found_page(ctx))
    files = {rel: fill_address(text, ctx["site"], rel, page_path(rel)) for rel, text in files.items()}
    files["_headers"] = headers_file(ctx["site"])
    files["robots.txt"], files["sitemap.xml"] = crawl_files(ctx["site"], sorted(page_path(r) for r in files if r.endswith(".html") and r not in UNINDEXED))
    return files


def write_site(overlay_path: Path, out: Path) -> int:
    """``--site FILE --out DIR``: the pages of one deployed site, written over an assembled copy of web/ (never over web/ itself)."""
    if not (out / "index.html").is_file() or out.resolve() == WEB.resolve():
        print(f"{out} is not an assembled copy of web/. Fix: copy the public files there first (web/scripts/deploy_pages.sh does it).", file=sys.stderr)
        return 2
    overlay = read_overlay(overlay_path)
    files = render_all(overlay)
    files["config/site.json"] = json.dumps({**jload(WEB / "config/site.json"), **overlay}, indent=2, ensure_ascii=False) + "\n"
    for rel, text in files.items():
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text(text, encoding="utf-8")
    print(f"wrote {len(files)} files for {overlay.get('siteUrl') or 'the site'} into {out}")
    return 0


def main(argv: list[str]) -> int:
    if "--site" in argv or "--out" in argv:
        if len(argv) != 4 or {argv[0], argv[2]} != {"--site", "--out"}:
            print("usage: build_pages.py --site FILE --out DIR", file=sys.stderr)
            return 2
        opt = dict(zip(argv[::2], argv[1::2]))
        try:
            return write_site(Path(opt["--site"]), Path(opt["--out"]))
        except (ValueError, OSError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    if set(argv) - {"--check"}:                 # an unknown word must not rewrite the pages
        print("usage: build_pages.py [--check] | --site FILE --out DIR", file=sys.stderr)
        return 2
    try:
        files = render_all()
    except ValueError as exc:
        print(f"dictionary error: {exc}", file=sys.stderr)
        return 2
    problems = dictionary_problems(context())
    for line in problems:
        print(line, file=sys.stderr)
    if problems:
        return 2
    stale = [rel for rel, text in files.items() if not (WEB / rel).is_file() or (WEB / rel).read_text(encoding="utf-8") != text]
    if "--check" in argv:
        for rel in stale:
            print(f"out of date: web/{rel}", file=sys.stderr)
        return 1 if stale else 0
    for rel, text in files.items():
        (WEB / rel).write_text(text, encoding="utf-8")
    print("wrote " + ", ".join(sorted(files)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
