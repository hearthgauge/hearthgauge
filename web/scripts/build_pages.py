"""Build the static pages of the site and its security headers (LEGAL-3, FRONTEND-14, FRONTEND-16).

  policy/legal/*.md                  -> web/about.html, privacy.html
  policy/updates.md                  -> web/updates.html (the patch notes)
  validation/public/validation.json
                                     -> web/model.html (the short answer on how far the figures were checked)
  web/config/site.json               -> web/_headers (CSP connect-src names the API origin), web/robots.txt, web/sitemap.xml
  THIRD-PARTY-NOTICES.md             -> web/third-party-notices.txt (linked from /about)
  web/{index,r,build,kb,tools,builds,...}.html        -> the hand-written shells, with their dictionary text and footer navigation written in
  policy/legal/{sources,calibration}.md, web/data/model-{checks,formulas}.json -> parts of web/model.html

The UI dictionary is the merge of src/i18n/en.json, en.build.json and en.kb.json (a key in two files is an error; the last
two may be missing or empty).

Placeholders: retention figures and conditionals are rendered by tools/legal/check_policy.py from policy/policy.json.
The identity placeholders ({{NAME}}, {{TAKEDOWN_CONTACT}}, {{PUBLISHER}}, {{HOST_API}}, {{UPDATED}}) are filled from
web/config/site.json, else from policy/policy.json, and stay as written while the owner has not set a value.

The output is committed (a static host needs no build step); a test rebuilds it in memory and compares.
Run from the repo root:  python3 web/scripts/build_pages.py          (write)
                         python3 web/scripts/build_pages.py --check  (exit 1 when a file is out of date)
                         .venv/bin/python web/scripts/build_pages.py --examples   (the example figures of /model; after a model change)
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
LEGAL_PAGES = {"about": "About", "privacy": "Privacy"}
DICTIONARY_FILES = ("en.json", "en.build.json", "en.kb.json", "en.improve.json", "en.bench.json", "en.data.json", "en.tools.json", "en.builds.json")
SHELLS = {"index.html": "", "r.html": "", "build.html": "", "kb.html": "/kb", "improve.html": "/improve", "bench.html": "/bench", "data.html": "/data", "tools.html": "/tools", "model.html": "/model", "builds.html": "/builds"}      # shell -> footer path marked current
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

BRAND_SVG = ('<svg viewBox="0 0 32 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M3 20a13 13 0 0 1 26 0"/>'
             '<path d="M1 21h30"/><path class="n" d="M16 20 23 9"/></svg>')
#: The seven places of the header, the same on every page.
PLACES = (("/bench", "nav.bench"), ("/builds", "nav.builds"), ("/kb", "nav.library"), ("/data", "nav.data"), ("/tools", "nav.tools"), ("/model", "nav.model"), ("/improve", "nav.improve"))


def theme_key(en: dict) -> str:
    """The header key that turns the dark theme on (src/theme.js); shell.css hides it while there is no script."""
    label = html.escape(en["nav.dark"])
    return (f'<button type="button" id="theme-key" class="theme" aria-pressed="false" aria-label="{label}" title="{label}" data-i18n-aria="nav.dark">'
            '<svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><path d="M16.5 12.2A7 7 0 0 1 7.8 3.5a7 7 0 1 0 8.7 8.7z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg></button>')


def header_html(en: dict, name: str, path: str) -> str:
    items = "".join(f'<a href="{h}"{CURRENT if h == path else ""}{place_html(en, k)}</a>' for h, k in PLACES)
    return (f'<header class="top" data-shell>\n  <p class="brand"><a href="/" aria-label="{html.escape(name)}, start page">{BRAND_SVG}'
            f'<span id="site-name">{html.escape(name)}</span></a></p>\n'
            f'  <nav class="places" aria-label="Main" data-i18n-aria="nav.main">{items}</nav>\n  {theme_key(en)}\n</header>')


CURRENT = ' aria-current="page"'


def place_html(en: dict, key: str) -> str:
    """The end of a header link's opening tag and its words; a place with a ``.short`` word shows that one on a phone."""
    short = en.get(key + ".short")
    if not short:
        return f' data-i18n="{key}">{html.escape(en[key])}'
    return (f'><span class="pl-l" data-i18n="{key}">{html.escape(en[key])}</span>'
            f'<span class="pl-s" data-i18n="{key}.short">{html.escape(short)}</span>')


def nav_html(en: dict, path: str = "") -> str:
    items = [("/updates", "nav.updates"), ("/about", "nav.about"), ("/privacy", "nav.privacy")]
    cur = ' aria-current="page"'
    li = "".join(f'<li><a href="{h}"{cur if h == path else ""} data-i18n="{k}">{html.escape(en[k])}</a></li>' for h, k in items)
    return f'<nav aria-label="Site" data-i18n-aria="nav.label"><ul class="foot-nav">{li}</ul></nav>'


def footer_html(ctx: dict, path: str = "") -> str:
    """One quiet line and three links, the same on every page: what the site is, whose data it uses, who to write to. The rest is on /about."""
    site = ctx["site"]
    line = html.escape(fill_identity(ctx["strings"]["footer_line"], ctx["values"]), quote=False)
    name = html.escape(site["creditName"])
    line = line.replace(name, f'<a href="{html.escape(site["creditUrl"])}" rel="noopener noreferrer">{name}</a>', 1)
    return f'<footer class="site">\n  <p id="footer-line">{line}</p>\n  {nav_html(ctx["en"], path)}\n</footer>'


SHARE_IMAGE_ALT = "The Hearthgauge workbench: a DDO build, its Estimated DPS on a gauge and one strip per gear slot"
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
    t, d = html.escape(f"{title} | {name}"), html.escape(description)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{t}</title>
<meta name="description" content="{d}">
<meta name="color-scheme" content="light">
<meta name="referrer" content="no-referrer">
<meta name="theme-color" content="#c9cfd1">
<script src="/src/theme.js"></script>
<meta property="og:type" content="website">
<meta property="og:title" content="{t}">
<meta property="og:description" content="{d}">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="preload" href="/src/fonts/archivo-latin-wdth-normal.woff2" as="font" type="font/woff2" crossorigin>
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
{footer_html(ctx, path)}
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


def updates_page(ctx: dict) -> dict:
    """The patch notes for players (``policy/updates.md``), newest first."""
    text = (ROOT / "policy/updates.md").read_text(encoding="utf-8")
    return {"updates.html": page("What changed", first_paragraph(text), markdown(text), ctx, "/updates")}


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


def _details(summary: str, inner: str) -> str:
    return f"<details><summary>{html.escape(summary)}</summary>{inner}</details>"


#: The one sentence every page uses for a wrong number (the legal texts carry the same words in policy/legal/*.md).
WRONG_NUMBER_HTML = ('To report a wrong number, use the "Something looks wrong?" form on the <a href="/improve">Improve page</a>; '
                     'if you cannot, send a direct message to {{TAKEDOWN_CONTACT}} starting with "Wrong number".')

def method_body(ctx: dict) -> str:
    """The text parts of /model that come from the validation data and the policy: the short answer on trust, how to use a result, where the data comes from."""
    val = ctx["validation"]
    rc, sv, swap = val["rule_check"], val["survivability_match"], val["swap_record"]
    cov = val["rank_agreement"]["band_coverage"]
    ov = sv["overall"]
    untested = ("not_run", "source_missing")
    parts = ['<h2 id="verdict">The short answer</h2>']
    short = ["The Reaper figure is rough: it was checked against very few players.",
             f"The sheet was compared with character sheets from videos and matched {ov['k']} of {ov['m']} values."]
    if rc["status"] in untested:
        short.append("The rule check has not been tested on builds broken on purpose.")
    if swap["status"] in untested:
        short.append("Comparing two versions of a build has not been tested against the game.")
    parts.append("<p>" + " ".join(html.escape(x) for x in short) + "</p>")
    parts.append(source("the published validation results"))

    parts.append('<h2 id="what-it-does">What the tool does and does not do</h2>')
    parts.append("<p>It reads a .DDOBuild file and opens it on the workbench, where you change the gear and the conditions, keep versions and compare them. The Overview answers four questions: how hard the build hits, whether it follows the rules, how it levels and how far it solos in Reaper. "
                 "The workbench writes the damage figure as an Estimated DPS, made to compare versions of one build. In the library and on a shared result, how hard it hits is a relative index, placed among the library builds of the same style: the lower, middle or upper third, "
                 "with the hatched part showing how unsure we are, and never a position number. A style with only two to four library builds is drawn without a verdict, and one with fewer gets no placement. Tank and healer builds are not rated. "
                 "How it levels is a rough estimate: it reads every level as one player alone on Reaper 1, never on Elite or below. "
                 "For a kind of build the model was never compared with player reports for, the Reaper answer is a step of the scale (R1 to R3, R4 to R6, R7 or more), not one skull.</p>")

    parts.append('<h2 id="how-to-export">How to export a build from DDO Builder</h2><ol>'
                 + "".join(f"<li>{html.escape(s)}</li>" for s in export_steps(ctx["policy"]["retention"]["upload_cap_mb"])) + "</ol>")
    parts.append("<p>If a file is refused as unreadable, export it again from DDO Builder and retry. "
                 "The examples on the start page open on the workbench without a file.</p>")

    parts.append('<h2 id="faq">Questions</h2>')
    privacy = ctx["strings"].get("upload_notice", "")
    faq = [
        ("Why a range and not one number?",
         f"The Reaper range carries a tolerance of give or take {cov['tolerance_skulls']} skulls on melee builds, so the tool shows a range."),
        ("Where does the placement among library builds come from?",
         "Every library build is run through the same code that reads an uploaded file, with the same version of the model. If the model has changed since the library was computed, "
         "the page says how your build compares with our reference build of its style and does not place it."),
        ("What happens to my file?",
         (html.escape(privacy) + " " if privacy else "") + 'Details: <a href="/privacy">Privacy</a>.'),
        ("A number looks wrong, what do I do?",
         WRONG_NUMBER_HTML),
    ]
    for q, a in faq:
        a_html = a if "<a " in a else html.escape(a)
        parts.append(_details(q, f"<p>{a_html}</p>"))

    parts.append('<h2 id="data">Where the data comes from</h2>')
    parts.append("<p>Rules data comes from the data files of DDO Builder by Maetrim. This is a credit, not an endorsement: the author of DDO Builder "
                 'has no part in this project. See the <a href="/about#credits">credits</a> for the full list.</p>')
    parts.append("<p>The workbench gives the game update and the date of the data under What these answers rest on, on the Overview tab. "
                 "They only say where the data comes from. They do not mean the numbers match in-game sheets.</p>")
    parts.append(source("the About page"))

    parts.append('<h2 id="wrong-number">Report a wrong number</h2>')
    parts.append(f"<p>If a number does not match the game or your own record: {WRONG_NUMBER_HTML} State the number, the word next to it, and where you read the in-game value.</p>")
    parts.append(source("the Improve page and the About page"))
    # the parts above are already escaped HTML: escape the identity values too (quote=True, a placeholder may land in an attribute)
    return fill_identity("\n".join(parts), {k: html.escape(v, quote=True) for k, v in ctx["values"].items()})


# ---------------------------------------------------------------- How it works (/model): the text parts, written into the shell

#: Formulas of the Estimated DPS walk, in reading order; the others go with Reaper, survival and leveling.
WALK = ("weapon_hit", "attack_rate", "doublestrike", "weapon_dps", "sneak", "imbue", "spell_cast")
#: Symbol and step names of the formula file that read badly on a page, and the word shown instead.
_RENAMED = {("sneak", "gate"): "passes", ("leveling_score", "gate"): "safety", ("leveling_score", "gate_ref"): "safety_full"}
_STEP_WORDS = {("leveling_score", "gate"): "Survival factor"}
#: This page has no target picker: its sample figures are all on the training dummy.
_FROM = {"the situation you picked (the target)": "the target, here the training dummy (Fortification 100, nothing else)"}
_TOKEN = re.compile(r"[A-Za-z_]\w*|\d+(?:\.\d+)?|\*\*|\S")
_OPS = {"*": "×", "/": "÷", "**": "^", "-": "−"}


def _expr_html(formula: str, expr: str, symbols: dict, outs: set) -> str:
    out = []
    for tok in _TOKEN.findall(expr):
        name = html.escape(_RENAMED.get((formula, tok), tok))
        if tok in symbols:
            out.append(f'<a class="sym" href="#s-{formula}-{tok}" data-f="{formula}" data-sym="{tok}">{name}</a>')
        elif tok in outs:
            out.append(f'<var class="res" data-res="{tok}">{name}</var>')
        else:
            out.append(html.escape(_OPS.get(tok, tok)))
    text = " ".join(out)
    return text.replace("( ", "(").replace(" )", ")").replace(" ,", ",").replace("min (", "min(").replace("max (", "max(")


def formula_html(f: dict) -> str:
    key, symbols = f["key"], f["symbols"]
    outs = {s["out"] for s in f["steps"]}
    steps = "".join(
        f'<li data-out="{s["out"]}"><p class="fx-t"><span>{html.escape(_STEP_WORDS.get((key, s["out"]), s["text"]))}</span> <b class="fx-v"></b></p>'
        f'<p class="fx-e"><var class="res" data-res="{s["out"]}">{html.escape(_RENAMED.get((key, s["out"]), s["out"]))}</var> = {_expr_html(key, s["expr"], symbols, outs)}</p></li>'
        for s in f["steps"])
    words = []
    for name, sym in symbols.items():
        more = []
        if sym.get("from"):
            more.append(f'from {html.escape(_FROM.get(sym["from"], sym["from"]))}')
        if sym.get("stat"):
            more.append("a statistic of the build")
        for field, lead in (("param", "the parameter"), ("depends", "shaped by the parameter")):
            if sym.get(field):
                more.append(f'{lead} <a class="link par" href="#parameters" data-param="{html.escape(sym[field])}">{html.escape(sym[field])}</a>')
        tail = f'<span>, {"; ".join(more)}</span>' if more else ""
        words.append(f'<div id="s-{key}-{name}"><dt>{html.escape(_RENAMED.get((key, name), name))}</dt><dd>{html.escape(sym["label"])}{tail}</dd></div>')
    return (f'<article class="fx" id="f-{key}" data-f="{key}"><h3>{html.escape(f["title"])}</h3><p class="fx-about">{html.escape(f["about"])}</p>'
            f'<ol class="fx-steps">{steps}</ol><p class="fx-then" hidden></p>'
            f'<details class="fx-key"><summary>What each letter is</summary><dl>{"".join(words)}</dl></details></article>')


def _demote(block: str) -> str:
    """Headings one level down (h2 to h3, h3 to h4), ids kept."""
    block = re.sub(r"<(/?)h3\b", r"<\1h4", block)
    return re.sub(r"<(/?)h2\b", r"<\1h3", block)


def _legal_text(ctx: dict, stem: str) -> str:
    """One text of policy/legal as part of the page: its title becomes the anchor, its headings one level down."""
    src = (ROOT / "policy/legal" / f"{stem}.md").read_text(encoding="utf-8")
    text = fill_identity(ctx["mod"].render(src, ctx["policy"], ctx["strings"]), ctx["values"])
    return "<div>" + _demote(re.sub(r'<h1 id="[\w-]+">.*?</h1>\n?', "", markdown(text))) + "</div>"


def _checks_data(path: Path) -> str:
    """web/data/model-checks.json as text and tables, weak results included."""
    verdicts = {"weak": "Weak", "limited": "Limited", "mixed": "Mixed", "not done": "Not done"}
    out = []
    for s in jload(path)["sections"]:
        out.append(f'<h3 id="check-{html.escape(s["key"])}">{html.escape(s["title"])} <span class="verdict v-{html.escape(s["verdict"].split()[0])}">'
                   f'{html.escape(verdicts.get(s["verdict"], s["verdict"]))}</span></h3>')
        out += [f"<p>{html.escape(p)}</p>" for p in s["text"]]
        for key in ("table", "table2"):
            t = s.get(key)
            if not t:
                continue
            out.append(f'<div class="scroll" tabindex="0" role="region" aria-label="{html.escape(scroll_label(t["head"]))}"><table><thead><tr>'
                       + "".join(f'<th scope="col">{html.escape(c)}</th>' for c in t["head"]) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>" for r in t["rows"]) + "</tbody></table></div>")
    return "\n".join(out)


def model_blocks(ctx: dict) -> dict:
    """``{marker: html}`` for web/model.html. The parts that come from web/data (not in the public repository) are left as committed when it is absent."""
    method = {m.group(1): part.strip() for part in re.split(r'(?=<h2 id=")', method_body(ctx)) if (m := re.match(r'<h2 id="([\w-]+)"', part))}
    part = lambda *keys: _demote("\n".join(method[k] for k in keys))
    blocks = {
        "sources": _legal_text(ctx, "sources") + "\n" + part("data"),
        "report": part("wrong-number"),
    }
    checks = WEB / "data/model-checks.json"
    if checks.is_file():
        earlier = _legal_text(ctx, "calibration")
        blocks["checks"] = "\n".join([
            _checks_data(checks),
            '<h3 id="library-and-posts">Library builds and posted parses</h3>',
            "<details><summary>An earlier comparison, and how to read a build's place in the library</summary>" + earlier + "</details>",
            '<h3 id="using">Using a result</h3>',
            _demote(part("verdict", "what-it-does", "how-to-export", "faq")),
        ])
    formulas = WEB / "data/model-formulas.json"
    if formulas.is_file():
        rows = jload(formulas)["formulas"]
        order = {k: i for i, k in enumerate(WALK)}
        blocks["formulas"] = "\n".join(formula_html(f) for f in sorted((f for f in rows if f["key"] in order), key=lambda f: order[f["key"]]))
        blocks["formulas-other"] = "\n".join(formula_html(f) for f in rows if f["key"] not in order)
    return blocks


def fill_model(text: str, ctx: dict) -> str:
    for name, block in model_blocks(ctx).items():
        text = re.sub(rf"(<!-- model:{name} -->\n).*?(<!-- /model:{name} -->)", lambda m, block=block: m.group(1) + block + "\n" + m.group(2), text, flags=re.S)
    return text


# ---------------------------------------------------------------- How it works: the example builds (--examples, needs the engine and its data)

MODEL_DIR = WEB / "src/model"
EXAMPLES = (("two-hander", "sample-1", "Two-handed barbarian"), ("caster", "sample-3", "Sorcerer"), ("monk", "sample-2", "Handwraps monk"))
_LEDGER_ROWS = 14
_SPELL_STAT = {"spell_power.Fire": "spell_power.", "spell_crit.Fire": "spell_crit.", "spell_crit_damage.Fire": "spell_crit_damage."}


def _r(x):
    return round(float(x), 6)


def _ledger(stat: dict) -> dict:
    """One statistic of the workbench document, cut to what the page shows."""
    rows = sorted(stat["rows"], key=lambda r: ({"counted": 0, "beaten": 1}.get(r["state"], 2), -abs(r.get("points") or 0)))
    keep = [{k: r[k] for k in ("source", "type", "amount", "points", "state", "by") if r.get(k) not in (None, "")} for r in rows[:_LEDGER_ROWS]]
    rest = rows[_LEDGER_ROWS:]
    return {"label": stat["label"], "value": stat["value"], "unit": stat.get("unit", ""), "evidence": stat["evidence"], "steps": stat.get("steps", []),
            "rows": keep, "more": len(rest), "more_points": _r(sum(r.get("points") or 0 for r in rest if r["state"] == "counted"))}


def _steps(formula: dict, values: dict) -> dict:
    """Every step of a formula of web/data/model-formulas.json, evaluated on ``values`` (our own expressions, as tests/test_model_data.py does)."""
    env, out = dict(values), {}
    for step in formula["steps"]:
        out[step["out"]] = env[step["out"]] = _r(eval(step["expr"], {"__builtins__": {}, "min": min, "max": max}, env))  # noqa: S307
    return out


def _same(what: str, a: float, b: float) -> None:
    if abs(a - b) > 2e-4 * max(1.0, abs(b)):
        raise ValueError(f"{what}: the formula gives {a}, the engine {b}. Fix: update the values of web/scripts/build_pages.py examples().")


def _bridge(sym: str, value: float, stat: float, values: dict) -> str:
    """Why a letter's number is not the number of the statistic it opens. Every figure said is checked here."""
    n = lambda x: f"{x:,.4g}"
    if sym in ("bonus", "crit_bonus"):
        _same(f"{sym} bridge", value + values["bd"], stat)
        where = "added after the multiplier" if sym == "bonus" else "added on a critical hit"
        return f"{n(stat)} on the sheet = {n(value)} {where} + {n(values['bd'])} counted inside the dice (bd)."
    if sym == "confirm":
        _same("confirm bridge", value, 1.0)
        return f"1 = every threat is confirmed. The training dummy has no Armor Class, so the attack bonus of {n(stat)} does not change it."
    if sym == "plain_hits":
        _same("plain_hits bridge", value, 19.0)
        return (f"19 = every face but the natural 1 hits. The training dummy has no Armor Class, so the attack bonus of {n(stat)} does not change it. "
                "The threat faces are then taken out of the 19.")
    if sym == "fort_pass":
        _same("fort_pass bridge", value, stat / 100)
        return (f"{n(value)} = {n(stat)} in 100. The training dummy has Fortification 100 and the sheet removes {n(stat)} of it, "
                f"so {n(stat)} critical threats in 100 get through.")
    if sym == "resist":
        _same("resist bridge", value, 1.0)
        return f"1 = no cast is resisted. The training dummy has no Spell Resistance, so the spell penetration of {n(stat)} does not change it."
    raise ValueError(f"{sym}: the formula has {value}, the sheet {stat}. Fix: say why in web/scripts/build_pages.py _bridge().")


def _example(sample: str, key: str, title: str, formulas: dict) -> tuple:
    """``(example, run)`` for one synthetic sample build."""
    from ddoengine import damage
    from ddoengine.damage import core, weapons
    from service.bench import bench, conditions, source, state
    raw = (WEB / "src/samples" / f"{sample}.DDOBuild").read_bytes()
    request = {"v": 1, "view": "state", "build": {"kind": "example", "id": sample}, "gear": None, "conditions": {}}
    doc = bench(raw, request)
    with damage.stance_memo(), damage.rotation_memo():
        run = state.run(source.load(raw, request["build"]), conditions.normalise({}), None, frozenset())
    trace, ev = run.trace, run.ev
    vals, tgt, P = trace["vals"], trace["target"], trace["params"]
    total = doc["damage"]["total"]
    _same(f"{sample} total", ev["dps_total"], total["value"])
    used, element = [], ""

    def use(name, values, **extra):
        out = _steps(formulas[name], values)
        used.append({"key": name, "values": {k: (_r(v)) for k, v in values.items()}, "out": out, **extra})
        return out

    w = trace.get("weapon")
    if w:
        m = w["main"]
        roll = core.hit_rolls(m, tgt["ac"], P, confirm_bonus=float(vals.get("crit_confirm_bonus") or 0), mode={"const": "const", "ac": "ac"}.get(tgt.get("p_hit_mode")))
        ac = roll["mode"] == "ac"
        hit = use("weapon_hit", dict(n=m["n"], s=m["s"], bd=m["bd"], W=m["w"], bonus=m["bonus"], crit_bonus=m["bonus"] if m["cb"] is None else m["cb"], power=w["power"],
                                     phys=w["pct_phys"], seeker=w["seeker"], faces=max(0.0, min(19.0, m["F"])), mult=m["mult"], mult_top=m["m1920"],
                                     plain_hits=roll["n_nt_hit"] if ac else 19, confirm=roll["p_confirm"] if ac else P["p_confirm"], fort_pass=tgt["p_fort"]))
        _same(f"{sample} swing", hit["hit"], w["hit"])
        speed = core._alacrity(vals, P, damage.ENGINES[run.engine]["style"], [])
        _same(f"{sample} attacks", use("attack_rate", dict(base_rate=w["apm_base"], speed=speed))["apm"], w["apm"])
        _same(f"{sample} hits", use("doublestrike", dict(rating=float(vals["doublestrike"]), apm=w["apm"], shots=w["shots"]))["hits"], w["hits_min"])
        dps = use("weapon_dps", dict(hits=w["hits_min"], hit=w["hit"], off_hits=w["hits_off_min"], off_hit=w["hit_off"], kept=w["k_weapon"], chain=w["cycle"], bash=w["bash_dps"]))
        _same(f"{sample} weapon", dps["dps"], w["weapon_dps"] + w["bash_dps"])
        if ev["terms"]["sneak"]:
            sneak = use("sneak", dict(dice=vals["sneak_dice"], die=P["sneak_die"], flat=vals["sneak_damage"], mp=float(vals.get("melee_power") or 0),
                                      rp=float(vals.get("ranged_power") or 0), active=tgt["sneak_frac"], gate=tgt.get("p_sneak", 1.0),
                                      kept=tgt["glob"] * tgt["prr_f"] * core._dr_factor(tgt, P, "sneak"), total_hits=w["hits_min"] + w["hits_off_min"],
                                      chain=w["cycle"], landed=w["p_hit"]))
            _same(f"{sample} sneak", sneak["dps"], ev["terms"]["sneak"])
        imbues = vals.get("_imbue_candidates") or []
        if ev["terms"]["imbue"] and len(imbues) == 1:
            im = imbues[0]
            per = use("imbue", dict(n=im["n"], s=im["s"], flat=im.get("b") or 0.0, dice=float(vals.get("imbue_dice") or 0), pct=float(im.get("pct") or 100),
                                    power=w["power"], weight=float(im.get("weight") or 1.0)))["per_hit"]
            _same(f"{sample} imbue hit", per, weapons._imbue_hit(im, vals, w["power"]))
            hits, chain, landed = w["hits_min"] + w["hits_off_min"], w["cycle"], w["p_hit"]
            _same(f"{sample} imbue", per * hits * chain * landed / 60, ev["terms"]["imbue"])
            used[-1]["then"] = f"{per:,.2f} per hit × {hits:,.1f} hits a minute × {chain:g} attack chain × {landed:g} of swings land ÷ 60 = {ev['terms']['imbue']:,.0f} a second"
    else:
        rows = [r for r in doc["damage"]["rows"] if r["kind"] == "spell"]
        top = max(rows, key=lambda r: r["value"])
        element = top["element"]
        f = {x["label"]: x["value"] for x in top["factors"]}
        chance, bonus = top["crit_chance"] * 100, (top["crit_mult"] - 2.0) * 100
        save = next((v for k, v in f.items() if "saving throw" in k), 1.0)
        world = next((v for k, v in f.items() if "vulnerable" in k), 1.0)
        out = use("spell_cast", dict(base=f["Base damage per projectile"], hits=f.get("Projectiles per cast", 1.0), sp=f["Spell Power"],
                                     meta=f.get("Spell Power from metamagics", 0.0), chance=chance, bonus=bonus, fort_pass=1.0, defence=tgt["mrr_f"],
                                     world=world, debuff=1.0, save=save, touch=1.0, resist=1.0, extra=1.0),
                  spell=top["name"], then=f"{top['per_use']:,.0f} a cast × {top['per_min']:g} casts a minute ÷ 60 = {top['value']:,.0f} a second")
        _same(f"{sample} cast", out["damage"], top["per_use"])

    stats = {}
    for item in used:
        for name, symbol in formulas[item["key"]]["symbols"].items():
            stat = symbol.get("stat")
            if stat and stat in _SPELL_STAT:
                stat = _SPELL_STAT[stat] + element
            if stat and stat in doc["stats"] and name in item["values"]:
                item.setdefault("stats", {})[name] = stat
                stats[stat] = _ledger(doc["stats"][stat])
                value, sheet = item["values"][name], stats[stat]["value"]
                if abs(value - sheet) > 1e-6:
                    item.setdefault("bridge", {})[name] = _bridge(name, value, sheet, item["values"])
    other = {}                  # statistics of the survival formulas: no worked example, but each letter still opens its ledger
    for name in ("chance_to_be_hit", "effective_hp"):
        for sym, symbol in formulas[name]["symbols"].items():
            if symbol.get("stat") in doc["stats"]:
                other.setdefault(name, {})[sym] = symbol["stat"]
                stats[symbol["stat"]] = _ledger(doc["stats"][symbol["stat"]])
    build = doc["build"]
    terms = {k: _r(v) for k, v in ev["terms"].items() if v}
    slots = doc["gear"]["value"]["slots"]
    weapon = " and ".join(slots[s]["item"] for s in ("Weapon1", "Weapon2") if (slots.get(s) or {}).get("item"))
    example = {"key": key, "title": title, "sample": sample, "weapon": weapon, "level": build["level"], "race": build["race"],
               "classes": " / ".join(f"{c['name']} {c['levels']}" for c in build["classes"]),
               "dps": {k: total[k] for k in ("value", "lo", "hi", "evidence")}, "terms": terms, "formulas": used, "stats": stats, "other": other,
               "rows": [{k: r[k] for k in ("name", "kind", "value", "per_min", "per_use", "evidence")} for r in doc["damage"]["rows"]]}
    _same(f"{sample} terms", sum(terms.values()), total["value"])
    return example, run


def _effects(runs: list) -> dict:
    """``{parameter: {pct, by}}``: how far the two ends of a parameter's range move the Estimated DPS of each example build, the rest unchanged.
    The engine's own table of the parameter is changed for one damage evaluation, then put back. Ranges are the engine's (``tools/model_data.py``)."""
    from ddoengine import actives, damage, procs, timeline
    from ddoengine.spells import params as spell_params
    from tools import model_data
    tables = {"damage": damage.PARAMS, "spells": spell_params.PARAMS, "procs": procs.PARAMS, "timeline": timeline.PARAMS, "actives": actives.DEFAULT_PARAMS}

    def price(run) -> float:
        sheet, sc, extra = run.priced
        with damage.stance_memo(), damage.rotation_memo():
            return damage.evaluate(sheet, run.engine, sc, params=dict(extra), build=run.build)["dps_total"]

    base = {key: price(run) for key, run in runs}
    out, refused = {}, []
    for group, rows in model_data._engine_params().items():
        table = tables.get(group)
        for name, (_, _, _, ends) in rows.items():
            if table is None or name not in table or not ends:
                continue
            old = table[name]
            tupled = isinstance(old, tuple) and len(old) == 3 and isinstance(old[1], str)
            current = old[0] if tupled else old
            by: dict = {}
            for end in ends:
                if end == current:
                    continue
                table[name] = (end, old[1], old[2]) if tupled else end
                try:
                    for key, run in runs:
                        pct = (price(run) / base[key] - 1) * 100
                        if abs(pct) > abs(by.get(key, 0.0)):
                            by[key] = round(pct, 1)
                except Exception as exc:  # noqa: BLE001 - a value the engine refuses is reported, the parameter keeps no figure for that end
                    refused.append(f"{group}.{name} = {end!r}: {type(exc).__name__}")
                finally:
                    table[name] = old
            by = {k: v for k, v in by.items() if abs(v) >= 0.1}
            if by:
                out[f"{group}.{name}"] = {"pct": max(abs(v) for v in by.values()), "by": by}
    if refused:
        print("not priced: " + "; ".join(refused), file=sys.stderr)
    return out


def write_examples() -> int:
    """web/src/model/examples.json and effects.json: stored figures of the three example builds, for the How it works page."""
    sys.path.insert(0, str(ROOT))
    formulas = {f["key"]: f for f in jload(WEB / "data/model-formulas.json")["formulas"]}
    built = [(key, *_example(sample, key, title, formulas)) for key, sample, title in EXAMPLES]
    dump = lambda doc: json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    MODEL_DIR.mkdir(exist_ok=True)
    (MODEL_DIR / "examples.json").write_text(dump({"examples": [e for _, e, _ in built]}), encoding="utf-8")
    listed = jload(WEB / "data/model-params.json")                            # the parameters the page can show
    keys = {r["k"] for d in [listed, *(jload(WEB / "data" / n) for n in listed.get("parts", ()))] for r in d["rows"]}
    effects = {k: v for k, v in _effects([(key, run) for key, _, run in built]).items() if k in keys}
    (MODEL_DIR / "effects.json").write_text(dump({"effects": effects}), encoding="utf-8")
    print("wrote web/src/model/examples.json and effects.json")
    return 0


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
        "en": load_dictionary(),
        "validation": jload(ROOT / "validation/public/validation.json"),
    }


def not_found_page(ctx: dict) -> dict:
    en = ctx["en"]
    body = (f'<div class="nf">'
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


HEADER = re.compile(r'<header class="top" data-shell>.*?</header>', re.S)
FOOTER = re.compile(r'<footer class="site">.*?</footer>', re.S)


def fill_shell(text: str, ctx: dict, path: str = "") -> str:
    """The shells are written by hand; their static text is kept equal to the UI dictionary (no swap on load, and
    the page reads the same without JavaScript), and the policy lines are written in from policy/strings.json."""
    en = ctx["en"]

    def i18n(m):
        key = m.group(3)
        return m.group(1) + html.escape(en[key], quote=False) + m.group(5) if key in en else m.group(0)

    text = I18N_TEXT.sub(i18n, text)
    text = HEADER.sub(lambda m: header_html(en, ctx["values"].get("NAME", "{{NAME}}"), path), text)     # one header for every page that asks for it
    text = FOOTER.sub(lambda m: footer_html(ctx, path), text)      # one footer for every page
    value = html.escape(fill_identity(ctx["strings"]["upload_notice"], ctx["values"]), quote=False)
    text = re.sub(r'(<span id="privacy-line">)[^<]*(</span>)', lambda m, value=value: m.group(1) + value + m.group(2), text)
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


# The pages are written in American English; texts taken from policy/ and from the stored data are respelled in the
# text between tags only, so that no identifier in an attribute changes (the same words as src/spelling.js).
_AMERICAN = [(r"\b([Dd])efence", r"\1efense"), (r"\b([Aa])rmour", r"\1rmor"), (r"\b([Cc])olour", r"\1olor"), (r"\b([Nn])eighbour", r"\1eighbor"),
             (r"\b([Jj])udgement", r"\1udgment"), (r"\b([Mm])odell(ed|ing)", r"\1odel\2"), (r"\b([Ll])icence\b", r"\1icense"), (r"\b([Hh])onoured", r"\1onored")]


def american_text(page: str) -> str:
    parts = re.split(r"(<[^>]*>)", page)
    for i in range(0, len(parts), 2):
        for pattern, repl in _AMERICAN:
            parts[i] = re.sub(pattern, repl, parts[i])
    return "".join(parts)


def render_all(overlay: dict | None = None) -> dict:
    """{relative path under web/: text}"""
    ctx = context(overlay)
    files = {}
    files.update(shell_pages(ctx))
    files.update(legal_pages(ctx))
    files.update(updates_page(ctx))
    files["model.html"] = fill_model(files["model.html"], ctx)
    files.update(not_found_page(ctx))
    files = {rel: fill_address(text, ctx["site"], rel, page_path(rel)) for rel, text in files.items()}
    files = {rel: american_text(text) if rel.endswith(".html") else text for rel, text in files.items()}
    files["_headers"] = headers_file(ctx["site"])
    files["third-party-notices.txt"] = (ROOT / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")      # the browser receives the adapted code: the licences go with it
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
    if argv == ["--examples"]:                  # the stored figures of the How it works page; needs the engine (.venv) and web/data
        return write_examples()
    if set(argv) - {"--check"}:                 # an unknown word must not rewrite the pages
        print("usage: build_pages.py [--check] | --examples | --site FILE --out DIR", file=sys.stderr)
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
