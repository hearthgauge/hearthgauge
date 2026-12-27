"""Static checks of the site shell (FRONTEND-14, 16, 17, 18 and LEGAL-3): generated pages are current, the legal and
method pages say what their sources say, the headers are strict, layout and keyboard basics hold at 375 px, and the
first load stays inside its size budget. The behaviour of the scripts is tested by the node:test files next to this one."""
import contextlib
import gzip
import io
import importlib.util
import json
import re
import unittest
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
PAGES = sorted(WEB.glob("*.html"))
GENERATED = ["model.html", "privacy.html", "about.html", "updates.html",
             "404.html", "index.html", "r.html", "build.html", "kb.html", "improve.html", "bench.html", "data.html", "tools.html", "builds.html"]
IDENTITY = {"NAME", "TAKEDOWN_CONTACT", "PUBLISHER", "HOST_API", "UPDATED"}

# Size budget (FRONTEND-18, 04-frontend FRONTEND-19: first load under 250 KB gzip excluding fonts; the JS+CSS share
# is held much tighter so the budget bites long before the total does). Measured 2026-11-21: JS 35 KB, CSS 2 KB.
BUDGET_FIRST_LOAD_GZIP = 250 * 1024
BUDGET_JS_CSS_GZIP = 86 * 1024          # every module of the site plus styles.css: 83.6 KB measured on 2026-12-24 (a result survives a reload, answers can be taken back); no page loads them all, the first load has its own budget below


def read(p):
    return Path(p).read_text(encoding="utf-8")


def load_build_pages():
    spec = importlib.util.spec_from_file_location("build_pages", WEB / "scripts" / "build_pages.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


BP = load_build_pages()


def gz(path):
    return len(gzip.compress(Path(path).read_bytes(), 9))


def text_of(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


class GeneratedPages(unittest.TestCase):
    def test_generated_files_are_current(self):
        for rel, text in BP.render_all().items():
            self.assertEqual(read(WEB / rel), text, f"web/{rel} is out of date: run python3 web/scripts/build_pages.py")

    def test_every_generated_file_is_listed(self):
        self.assertEqual(sorted(BP.render_all()), sorted(GENERATED + ["_headers", "robots.txt", "sitemap.xml", "third-party-notices.txt"]))

    def test_addresses_for_crawlers_and_chat_previews(self):
        pages = BP.render_all()
        for rel, path in (("index.html", "/"), ("kb.html", "/kb"), ("model.html", "/model")):
            self.assertEqual(re.findall(r'<link rel="canonical" href="([^"]+)"', pages[rel]), ["https://hearthgauge.app" + path], rel)
            self.assertEqual(pages[rel].count('property="og:image"'), 1, rel)
        for rel in ("r.html", "build.html", "404.html"):                    # many addresses behind one shell, or not to be indexed
            self.assertNotIn('rel="canonical"', pages[rel], rel)
            self.assertIn("/share.png", pages[rel], rel)                    # a shared result shows a picture in a chat
        listed = re.findall(r"<loc>https://hearthgauge\.app([^<]*)</loc>", pages["sitemap.xml"])
        self.assertEqual(len(listed), len(set(listed)))
        self.assertTrue({"/", "/kb", "/improve", "/model"} <= set(listed) and not {"/r", "/404", "/build"} & set(listed), listed)
        for name, size in (("share.png", (1200, 630)), ("apple-touch-icon.png", (180, 180))):
            raw = (WEB / name).read_bytes()
            self.assertEqual((int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")), size, name)
            self.assertLess(len(raw), 300 * 1024, name)
        site = {"siteUrl": ""}
        self.assertNotIn("http", BP.address_meta(site, "/"))
        self.assertEqual(BP.crawl_files(site, ["/"])[0], "User-agent: *\nAllow: /\n")

    def test_the_values_of_a_deployed_site_are_written_into_a_copy_only(self):
        import shutil
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            out, values = Path(d) / "out", Path(d) / "values.json"
            out.mkdir()
            shutil.copy(WEB / "index.html", out / "index.html")
            before = read(WEB / "config" / "site.json")
            values.write_text(json.dumps({"apiBase": "https://api.example.org", "repoUrl": "https://github.com/o/r", "turnstileSiteKey": "0xKEY"}))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(BP.main(["--site", str(values), "--out", str(out)]), 0)
                self.assertEqual(BP.main(["--site", str(values), "--out", str(WEB)]), 2)                  # never over web/ itself
                for bad in ({"apiBase": "http://api.example.org"}, {"apiBase": "https://api.example.org/"}, {"siteUrl": "https://a.b; script-src *"}, {"passKey": "x"}, []):
                    values.write_text(json.dumps(bad))
                    self.assertEqual(BP.main(["--site", str(values), "--out", str(out)]), 2, bad)
            self.assertIn("Fix:", err.getvalue())
            self.assertIn("connect-src 'self' https://api.example.org https://challenges", read(out / "_headers"))
            self.assertNotIn("issues/new", read(out / "model.html"))              # the repository form is no route any more: Improve first
            self.assertEqual(json.loads(read(out / "config" / "site.json"))["turnstileSiteKey"], "0xKEY")
            self.assertEqual(read(WEB / "config" / "site.json"), before)

    def test_release0_pages_exist_and_the_shells_are_wired(self):
        # lot S: the sources and comparison texts are rendered from policy/legal (into model.html); build.html and kb.html are shells.
        for stem in ("sources", "calibration"):
            self.assertTrue((ROOT / "policy" / "legal" / f"{stem}.md").is_file(), stem)
            self.assertFalse((WEB / f"{stem}.html").exists(), stem)
        build, kb = read(WEB / "build.html"), read(WEB / "kb.html")
        self.assertIn('src="/src/build_page.js"', build)
        self.assertIn('href="/src/build.css"', build)
        self.assertIn('src="/src/kb.js"', kb)
        self.assertIn('href="/src/kb.css"', kb)
        self.assertIn('aria-current="page"', kb)                       # Browse is the current footer entry on /kb
        redirects = read(WEB / "_redirects")
        self.assertRegex(redirects, r"(?m)^/build/\*\s+/build\s+200$")
        for line in redirects.splitlines():                             # Pages answers 308 to every .html address: such a target loops or loses the id (live, 2026-12-24)
            if line.strip() and not line.startswith("#"):
                self.assertFalse(line.split()[1].endswith(".html"), line)
        self.assertNotRegex(redirects, r"(?m)^/(kb|improve)/?\s")       # Pages serves kb.html and improve.html there by itself
        self.assertNotRegex(redirects, r"(?m)^/kb/\*")                  # /kb/* is the static export, never rewritten

    def test_dictionary_merge_refuses_a_key_in_two_files(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            i18n = Path(d) / "src" / "i18n"
            i18n.mkdir(parents=True)
            (i18n / "en.json").write_text('{"a": "1"}', encoding="utf-8")
            (i18n / "en.build.json").write_text('{"b": "2"}', encoding="utf-8")
            (i18n / "en.kb.json").write_text("", encoding="utf-8")           # an empty file is {}
            old = BP.WEB
            BP.WEB = Path(d)
            try:
                self.assertEqual(BP.load_dictionary(), {"a": "1", "b": "2"})
                (i18n / "en.kb.json").write_text('{"a": "3"}', encoding="utf-8")
                with self.assertRaises(ValueError):
                    BP.load_dictionary()
            finally:
                BP.WEB = old

    def test_markdown_escapes_and_drops_unsafe_links(self):
        out = BP.markdown("a <script>alert(1)</script> [x](javascript:alert(1)) [ok](https://example.invalid/a) **b** `c<d`")
        self.assertNotIn("<script", out)
        self.assertNotIn('href="javascript', out)
        self.assertIn('<a href="https://example.invalid/a" rel="noopener noreferrer">ok</a>', out)
        self.assertIn("<strong>b</strong>", out)
        self.assertIn("<code>c&lt;d</code>", out)
        self.assertIn("<td>1</td>", BP.markdown("| a |\n|---|\n| 1 |"))

    def test_identity_placeholders_stay_until_the_owner_sets_them(self):
        site = json.loads(read(WEB / "config" / "site.json"))
        pol = json.loads(read(ROOT / "policy" / "policy.json"))
        self.assertEqual(BP.identity_values(site, pol), {"NAME": site["name"], "TAKEDOWN_CONTACT": "Kmilo06 on Discord", "PUBLISHER": pol["publisher"], "UPDATED": site["updated"],
                                                         "HOST_API": "api.hearthgauge.app"})   # name, publisher, Discord contact and addresses chosen
        for stem in ("privacy", "about"):
            page = read(WEB / f"{stem}.html")
            self.assertNotIn("{{NAME}}", page)
            self.assertIn(site["name"], page)
            self.assertNotIn("{{TAKEDOWN_CONTACT}}", page)
            self.assertIn("Kmilo06 on Discord", page)
            self.assertNotIn("mailto:", page)
            left = set(re.findall(r"\{\{([A-Z_]+)\}\}", page))
            self.assertLessEqual(left, IDENTITY, f"{stem}: {left - IDENTITY} was not filled from policy.json")

    def test_identity_placeholders_are_filled_from_config(self):
        site = {"name": "Example", "contactEmail": "help@example.invalid", "apiBase": "https://api.example.invalid", "publisher": "Example Org"}
        vals = BP.identity_values(site, json.loads(read(ROOT / "policy" / "policy.json")))
        self.assertEqual(vals, {"NAME": "Example", "TAKEDOWN_CONTACT": "help@example.invalid", "PUBLISHER": "Example Org", "HOST_API": "api.example.invalid"})
        discord = BP.identity_values({"name": "Example", "contact": {"kind": "discord", "handle": "Someone"}, "contactEmail": ""}, {})
        self.assertEqual(discord["TAKEDOWN_CONTACT"], "Someone on Discord")
        self.assertEqual(BP.fill_identity("{{NAME}} / {{UPDATED}}", vals), "Example / {{UPDATED}}")

    def test_legal_pages_render_the_policy_texts(self):
        for stem in ("privacy", "about"):
            page = read(WEB / f"{stem}.html")
            self.assertEqual(len(re.findall(r"<h1[ >]", page)), 1, stem)
            self.assertNotIn("<!--", page)
            self.assertNotRegex(page, r"\{\{(?!NAME|TAKEDOWN_CONTACT|PUBLISHER|HOST_API|UPDATED)")
        priv = text_of(read(WEB / "privacy.html"))
        pol = json.loads(read(ROOT / "policy" / "policy.json"))
        self.assertIn(f"{pol['retention']['upload_cap_mb']} MB", priv)            # figures come from policy.json, not typed
        self.assertIn(f"{pol['retention']['share_days_since_last_view']} days", priv)
        self.assertEqual(pol["no_model_training_confirmed"], False)
        self.assertNotIn("not used to train", priv)                                  # a conditional sentence stays out until confirmed
        self.assertIn("Maetrim", read(WEB / "about.html"))
        self.assertIn("direct message to Kmilo06 on Discord", text_of(read(WEB / "about.html")))

    def test_footer_links_on_every_page(self):
        for p in PAGES:
            h = read(p)
            for href in ("/kb", "/model", "/improve", "/about", "/privacy"):
                self.assertIn(f'href="{href}"', h, f"{p.name}: footer link {href}")
            self.assertIn('id="footer-line"', h)
            # batch 2: one footer line says what the site is; there is no strip of warnings and no seal above it
            self.assertNotIn('class="caveat"', h)
            self.assertNotIn('class="seal"', h)
        # one line, the same on every page, and nothing else under it than the two links
        for p in PAGES:
            foot = text_of(read(p).split('<footer class="site">')[1].split("</footer>")[0])
            self.assertEqual(re.sub(r"\s+", " ", foot).strip(), "Unofficial fan project. Game data from DDO Builder by Maetrim. Contact: Kmilo06 on Discord. What changed About Privacy", p.name)

    def test_old_legal_addresses_lead_to_the_part_that_replaced_them(self):
        rules = dict(l.split()[:2] for l in read(WEB / "_redirects").splitlines() if l and not l.startswith("#"))
        about = read(WEB / "about.html")
        for old in ("/terms", "/takedown", "/credits"):
            page, part = rules[old].split("#")
            self.assertEqual(page, "/about")
            self.assertIn(f'id="{part}"', about)


class MethodPage(unittest.TestCase):
    """The former Method page, now parts of model.html (How it works)."""

    def setUp(self):
        self.html = read(WEB / "model.html")
        self.val = json.loads(read(ROOT / "validation" / "public" / "validation.json"))

    #: the sections the Method page had, by anchor
    METHOD = ("verdict", "what-it-does", "how-to-export", "faq", "data", "wrong-number")

    def sections(self):
        parts = re.split(r'(?=<h[234] id=")|(?=</section>)', self.html.split('<main', 1)[1].split("</main>")[0])
        return [s for s in parts if re.match(r'<h[34] id="([\w-]+)"', s) and re.match(r'<h[34] id="([\w-]+)"', s)[1] in self.METHOD]

    def test_identity_values_are_escaped_in_the_method_body(self):
        """Engine loop 118: method_body filled raw values into already escaped HTML."""
        ctx = BP.context()
        ctx["values"] = {**ctx["values"], "TAKEDOWN_CONTACT": 'Tom & Jerry <b> "x"'}
        body = BP.method_body(ctx)
        self.assertIn("Tom &amp; Jerry &lt;b&gt; &quot;x&quot;", body)
        self.assertNotIn("Tom & Jerry <b>", body)

    def test_one_route_for_a_wrong_number_on_every_page(self):
        """Improve first, a direct message as the fallback, the same words on How it works and About; no GitHub issue."""
        lead = 'use the "Something looks wrong?" form on the'
        for stem in ("model", "about"):
            page = read(WEB / f"{stem}.html")
            self.assertIn(lead, text_of(page), stem)
            self.assertIn('href="/improve"', page, stem)
            self.assertIn('starting with "Wrong number"', text_of(page).replace("&quot;", '"'), stem)
            self.assertNotIn("issues/new", page, stem)
            self.assertNotRegex(text_of(page), r"(?i)open an issue|GitHub issue|issues are public", stem)
        self.assertEqual(self.html.count(lead), 3)                  # the section, the FAQ answer and the comparison text

    def test_method_page_statements_match_the_result_page(self):
        text = text_of(self.html)
        self.assertNotIn("and a questionnaire", text)
        self.assertNotIn("Not shown on this site", text)                 # what the site does not have is not listed
        self.assertNotIn("Not used yet", text)
        self.assertNotRegex(text, r"C-SURV\s+Not used yet\s+Not shown on this site")

    def test_removal_has_one_clock_and_the_delete_code(self):
        text = text_of(read(WEB / "about.html"))
        self.assertEqual(len(re.findall(r"within 24 hours", text)), 1)
        self.assertIn("delete code", text)

    def test_privacy_covers_what_the_improve_forms_send_and_the_tab(self):
        text = text_of(read(WEB / "privacy.html"))
        self.assertIn("for a few seconds", text)
        self.assertNotIn("kept seconds", text)
        self.assertIn("Sent with it", text)
        self.assertIn("engine version", text)
        self.assertIn("before you send an answer or a report", text)
        self.assertIn("session storage", text)
        self.assertIn("the versions you kept", text)

    def test_calibration_explains_its_two_numbers_and_the_replay_date(self):
        text = text_of(self.html)
        self.assertNotIn("3 to 4 times", text)
        self.assertNotRegex(text, r"about \d+(\.\d+)? times")                  # the old ratios are gone: one comparison table holds the figures
        self.assertIn("on the model of 6 December 2026", text)
        self.assertIn("9 December", text)

    def test_cited_sections_say_where_they_come_from(self):
        secs = self.sections()
        self.assertEqual(len(secs), len(self.METHOD))
        for s in secs:
            if re.match(r'<h[34] id="(verdict|data|wrong-number)"', s):
                self.assertRegex(s, r'<p class="note source">Source: [A-Za-z]', s)

    def test_the_internal_validation_dossier_is_not_printed(self):
        text = text_of(self.html)
        for gone in ("What the page may claim", "Current numbers", "What was checked, per screen", "Badge: verified rule", "qualifying pairs", "Leveling tests",
                     "after launch"):
            self.assertNotIn(gone, text, gone)
        self.assertNotIn("data-claim", self.html)

    def test_method_page_has_no_internal_wording(self):
        for bad in ("VALIDATION-", "src#", "capture file", "source_missing", "not_run", "{k}", "{m}", "validation/claims.json", "service/"):
            self.assertNotIn(bad, self.html, bad)

    def test_numbers_come_from_the_validation_file(self):
        ov = self.val["survivability_match"]["overall"]
        self.assertIn(f"matched {ov['k']} of {ov['m']} values", self.html)

    def test_export_instructions(self):
        sec = next(s for s in self.sections() if 'id="how-to-export"' in s)
        for need in ("DDO Builder", "Save", ".DDOBuild", "4 MB"):
            self.assertIn(need, sec)

    def test_no_calibrated_next_to_caster_or_ranged(self):
        for sentence in re.split(r"(?<=[.!?])\s+", text_of(self.html)):
            if re.search(r"(?i)\bcalibrat", sentence):
                self.assertNotRegex(sentence, r"(?i)caster|ranged|spell", sentence)

    def test_banned_phrases_policy(self):
        spec = importlib.util.spec_from_file_location("check_policy", ROOT / "tools" / "legal" / "check_policy.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        pol = json.loads(read(ROOT / "policy" / "policy.json"))
        found = []
        # the registry table prints the claims' own sentences, which that file's own lint governs; the rest is page prose
        method = "".join(s for s in self.sections() if 'id="claims"' not in s)
        mod.check_phrases("model.html", text_of(method.replace("</p>", ".</p>").replace("</li>", ".</li>")), pol, found)
        self.assertEqual(found, [])

    def test_tables_scroll_instead_of_widening_the_page(self):
        for p in PAGES:
            h = read(p)
            # each table sits in a scroll region that is keyboard-focusable and named (axe scrollable-region-focusable)
            self.assertEqual(h.count("<table"), len(re.findall(r'<div class="scroll" tabindex="0" role="region" aria-label="[^"]+"><table', h)), p.name)


class Headers(unittest.TestCase):
    def parse(self, text=None):
        blocks, cur = {}, None
        for line in (text or read(WEB / "_headers")).splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            if not line.startswith(" "):
                cur = blocks.setdefault(line.strip(), {})
            else:
                k, v = line.strip().split(":", 1)
                cur[k] = v.strip()
        return blocks

    def test_security_headers(self):
        h = self.parse()["/*"]
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertEqual(h["X-Frame-Options"], "DENY")
        self.assertEqual(h["Referrer-Policy"], "no-referrer")
        self.assertRegex(h["Strict-Transport-Security"], r"max-age=\d{7,}")
        for feature in ("camera", "microphone", "geolocation"):
            self.assertIn(f"{feature}=()", h["Permissions-Policy"])
        self.assertEqual(h["Cross-Origin-Opener-Policy"], "same-origin")

    def test_csp(self):
        csp = {d.split()[0]: d.split()[1:] for d in self.parse()["/*"]["Content-Security-Policy"].split("; ")}
        self.assertEqual(csp["frame-ancestors"], ["'none'"])
        self.assertEqual(csp["default-src"], ["'self'"])
        self.assertEqual(csp["object-src"], ["'none'"])
        self.assertEqual(csp["base-uri"], ["'none'"])
        for directive, values in csp.items():
            self.assertNotIn("'unsafe-inline'", values, directive)
            self.assertNotIn("'unsafe-eval'", values, directive)
            self.assertNotIn("*", values, directive)
        self.assertEqual(csp["script-src"], ["'self'", "https://challenges.cloudflare.com"])
        self.assertEqual(csp["style-src"], ["'self'"])
        self.assertEqual(csp["frame-src"], ["https://challenges.cloudflare.com"])
        self.assertIn("https://challenges.cloudflare.com", csp["connect-src"])

    def test_csp_names_the_api_origin_once_it_is_configured(self):
        csp = BP.csp({"apiBase": "https://api.example.invalid/v1-ignored"})
        self.assertRegex(csp, r"connect-src 'self' https://api\.example\.invalid https://challenges\.cloudflare\.com")
        self.assertNotIn("v1-ignored", csp)
        self.assertNotRegex(BP.csp({"apiBase": ""}), r"connect-src[^;]*://(?!challenges)")

    def test_permalinks_are_not_indexed_and_are_rewritten_to_one_shell(self):
        blocks = self.parse()
        self.assertEqual(blocks["/r/*"]["X-Robots-Tag"], "noindex")
        self.assertEqual(blocks["/s/*"]["X-Robots-Tag"], "noindex")
        redirects = [l.split() for l in read(WEB / "_redirects").splitlines() if l.strip() and not l.startswith("#")]
        self.assertIn(["/r/*", "/r", "200"], redirects)
        self.assertIn("noindex", read(WEB / "r.html"))


class PageHeads(unittest.TestCase):
    def test_head_and_meta_on_every_page(self):
        for p in PAGES:
            h = read(p)
            for need in ('<html lang="en">', '<meta charset="utf-8">', 'name="viewport"', "<title>", 'name="description"', 'name="color-scheme"',
                         'property="og:title"', 'property="og:description"', 'name="twitter:card"', 'rel="icon"', 'class="skip"', '<main id="main" tabindex="-1"'):
                self.assertIn(need, h, f"{p.name}: {need}")
            self.assertRegex(h, r'content="width=device-width, initial-scale=1"')
            self.assertNotRegex(h, r"user-scalable|maximum-scale")

    def test_one_h1_per_page(self):
        for p in PAGES:
            self.assertEqual(len(re.findall(r"<h1[ >]", read(p))), 1, p.name)

    def test_csp_compatible_markup(self):
        for p in PAGES:
            h = read(p)
            self.assertNotRegex(h, r"<script(?![^>]*\bsrc=)(?![^>]*application/ld\+json)", p.name)     # no inline script
            self.assertNotRegex(h, r"<style|\sstyle=", p.name)
            self.assertNotRegex(h, r"\son[a-z]+=", p.name)                                              # no inline handlers
            for src in re.findall(r'<script[^>]*\ssrc="([^"]+)"', h):
                self.assertTrue(src.startswith(("/src/", "src/")), f"{p.name}: {src}")
            for href in re.findall(r'<link(?! rel="canonical")[^>]*\shref="([^"]+)"', h):       # the canonical address is absolute and loads nothing
                self.assertTrue(href.startswith(("/", "src/")), f"{p.name}: {href}")

    def test_scripts_use_no_inline_html_or_style_or_eval(self):
        for p in (WEB / "src").glob("*.js"):
            code = re.sub(r"//.*$", "", read(p), flags=re.M)
            self.assertNotRegex(code, r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|setAttribute\(\s*['\"]style", p.name)
            self.assertNotRegex(code, r"fetch\(\s*['\"`]https?:", p.name)       # every request goes through api.js with the configured base

    def test_the_only_third_party_script_is_turnstile_and_it_loads_lazily(self):
        pass_js = read(WEB / "src" / "pass.js")
        self.assertIn("https://challenges.cloudflare.com/turnstile/v0/api.js", pass_js)
        for p in PAGES:
            self.assertNotIn("challenges.cloudflare.com", read(p))
        self.assertIn("1x00000000000000000000AA", pass_js)                                   # Cloudflare's always-pass test key
        self.assertEqual(json.loads(read(WEB / "config" / "site.json"))["turnstileSiteKey"], "")   # no real key in the repo


# -- layout at 375 px and keyboard basics (static; the node tests cover behaviour) --------------------------------

def luminance(hexcolor):
    h = hexcolor.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


class Layout375AndKeyboard(unittest.TestCase):
    """The desk's tokens and shell (shell.css), the content pages (styles.css), the drop zone (desk.css)."""
    css = read(WEB / "src" / "styles.css")
    shell = read(WEB / "src" / "shell.css")

    @staticmethod
    def colors(block):
        out = {}
        for name, value in re.findall(r"--([\w-]+):(#[0-9a-fA-F]{3,6})\b", block):
            out[name] = "#" + "".join(c * 2 for c in value[1:]) if len(value) == 4 else value
        return out

    def tokens(self):
        light = self.colors(re.search(r":root\{([^}]*)\}", self.shell).group(1))
        dark_block = re.search(r":root\[data-theme=dark\]\{([^}]*)\}", self.shell).group(1)
        return {"light": light, "dark": {**light, **self.colors(dark_block)}}

    def test_light_is_the_default_and_dark_is_a_choice(self):
        for css in (WEB / "src").rglob("*.css"):
            self.assertNotIn("prefers-color-scheme", read(css), css.name)      # the system's setting decides nothing
        tok = self.tokens()
        js = read(WEB / "src" / "theme.js")
        for theme in ("light", "dark"):
            self.assertIn(f"{theme}: '{tok[theme]['desk']}'", js)
        for p in PAGES:
            h = read(p)
            self.assertIn('<meta name="color-scheme" content="light">', h, p.name)
            self.assertIn(f'<meta name="theme-color" content="{tok["light"]["desk"]}">', h, p.name)
            self.assertLess(h.index('<script src="/src/theme.js"></script>'), h.index('rel="stylesheet"'), p.name)     # before the first paint
            self.assertEqual(h.count('id="theme-key"'), 1, p.name)

    def test_text_contrast_in_both_themes(self):
        # names and figures 7:1 (web/DESIGN-2.md), secondary text and the state colours 4.5:1
        for theme, tok in self.tokens().items():
            for bg in ("desk", "panel", "face", "strip", "sel"):
                self.assertGreaterEqual(contrast(tok["ink"], tok[bg]), 7, f"{theme}: ink on {bg}")
                self.assertGreaterEqual(contrast(tok["mut"], tok[bg]), 4.5, f"{theme}: mut on {bg}")
            for fg in ("up", "down", "amber-t", "blue", "red"):
                for bg in ("panel", "face"):
                    self.assertGreaterEqual(contrast(tok[fg], tok[bg]), 4.5, f"{theme}: {fg} on {bg}")

    def test_no_fixed_width_that_breaks_375_px(self):
        for css in (self.css, self.shell, read(WEB / "src" / "start.css"), read(WEB / "src" / "kb.css")):
            self.assertNotRegex(css, r"(?<![-\w])(?:min-)?width:\s*\d{3,}px")
        self.assertRegex(self.css, r"max-width:30rem")                 # the small-screen rule block exists
        self.assertIn("padding:12px 16px", self.css)                   # 16 px gutters
        self.assertIn(".scroll{overflow-x:auto}", self.css)

    def test_touch_targets_and_focus(self):
        self.assertRegex(self.css, r"\.btn,summary\.btn\{[^}]*min-height:44px")
        self.assertIn(":focus-visible{outline:2px solid var(--blue)", self.shell)
        self.assertRegex(self.shell, r"\.skip:focus\{")
        self.assertRegex(read(WEB / "src" / "desk.css"), r"\.drop:focus-within\{[^}]*outline")

    def test_file_input_stays_keyboard_reachable(self):
        # visually hidden, never display:none or visibility:hidden (that would drop it from the tab order)
        self.assertNotRegex(read(WEB / "src" / "desk.css"), r"\.drop input\{[^}]*(display:none|visibility:hidden)")
        h = read(WEB / "index.html")
        self.assertRegex(h, r'<label id="dropzone" class="drop" for="file-input">')
        self.assertNotRegex(h, r'id="file-input"[^>]*(hidden|tabindex="-1")')

    def test_live_regions_and_focus_targets(self):
        idx, perm = read(WEB / "index.html"), read(WEB / "r.html")
        self.assertRegex(idx, r'id="open-status" role="status"')
        self.assertRegex(idx, r'id="found" aria-live="polite"')
        self.assertRegex(perm, r'id="status" role="status" aria-live="polite"')
        self.assertRegex(perm, r'id="error" class="error" role="alert"')
        for h in (idx, perm):
            self.assertRegex(h, r'id="banner" class="banner" role="status"')
        self.assertIn("verdict-title", read(WEB / "src" / "verdict.js"))
        self.assertIn("tabindex", read(WEB / "src" / "verdict.js"))

    def test_clickable_things_are_buttons_or_links(self):
        for p in (WEB / "src").glob("*.js"):
            self.assertNotRegex(read(p), r"h\('(?:div|span|li|p|td|section)',\s*\{[^}]*onclick", p.name)

    def test_viewport_does_not_block_zoom(self):
        for p in PAGES:
            self.assertNotRegex(read(p), r"user-scalable=no|maximum-scale=1")


class SizeBudget(unittest.TestCase):
    def first_load(self):
        files = [WEB / "index.html", *[WEB / "src" / n for n in ("shell.css", "desk.css", "start.css")], *sorted((WEB / "src").glob("*.js")),
                 *[WEB / "src" / "desk" / n for n in ("address.js", "encode.js", "format.js", "gauge.js", "open.js", "session.js", "strips.js", "ui.js")],
                 WEB / "src" / "i18n" / "en.json", WEB / "src" / "i18n" / "en.bench.json", WEB / "src" / "start_demo.json",
                 WEB / "config" / "site.json", WEB / "config" / "policy.json"]
        return files

    def test_js_and_css_gzip_budget(self):
        total = sum(gz(p) for p in (WEB / "src").glob("*.js")) + gz(WEB / "src" / "styles.css")
        self.assertLessEqual(total, BUDGET_JS_CSS_GZIP, f"JS+CSS is {total} bytes gzip, budget {BUDGET_JS_CSS_GZIP}")

    def test_first_load_gzip_budget(self):
        total = sum(gz(p) for p in self.first_load())
        self.assertLessEqual(total, BUDGET_FIRST_LOAD_GZIP, f"first load is {total} bytes gzip, budget {BUDGET_FIRST_LOAD_GZIP}")

    def test_samples_are_not_part_of_the_first_load(self):
        # sample reports and their source files load on click only
        start = read(WEB / "src" / "start.js")
        self.assertNotRegex(start, r"samples/")

    def test_no_font_or_image_weight_in_the_shell(self):
        self.assertEqual(sorted(p.name for p in WEB.glob("*") if p.suffix in {".png", ".jpg", ".jpeg", ".woff", ".woff2", ".ttf"}), ["apple-touch-icon.png", "share.png"])
        for rel, text in BP.render_all().items():
            if rel.endswith(".html"):                       # both are for crawlers and home screens: no page loads them
                self.assertNotRegex(text, r"<img[^>]*(share|apple-touch-icon)\.png", rel)
        self.assertLess((WEB / "favicon.svg").stat().st_size, 2048)


class LibraryBuilds(unittest.TestCase):
    """The library says "Open on the workbench" for a build from ddobuildhub and for no other: that is the set of files we hold."""

    @unittest.skipUnless((ROOT / "data" / "bench-builds").is_dir() and (WEB / "kb" / "index.json").is_file(), "no library build files in this tree")
    def test_openable_builds_and_their_facts_match_the_files(self):
        rows = json.loads(read(WEB / "kb" / "index.json"))["builds"]
        held = {p.stem for p in (ROOT / "data" / "bench-builds").glob("*.json")}
        self.assertEqual({r["id"] for r in rows if r["source_kind"] == "ddobuildhub"} - held, set())
        self.assertEqual({r["id"] for r in rows if r["source_kind"] != "ddobuildhub"} & held, set())
        spec = importlib.util.spec_from_file_location("make_library_facts", WEB / "scripts" / "make_library_facts.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(read(WEB / "data" / "library-builds.json"), mod.render(), "run python3 web/scripts/make_library_facts.py")
        self.assertEqual(mod.items("[Standard]\n{Helm}\n    {Gem}\n<Filigree> {Set: +1}\n[Other]\n{Spare}"), ["Helm"])


if __name__ == "__main__":
    unittest.main()
