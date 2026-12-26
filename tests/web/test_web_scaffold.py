"""Node-free checks of the static web/ scaffold (FRONTEND-1, FRONTEND-2)."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"
TEXT_EXT = {".html", ".css", ".js", ".json"}
FRENCH_WORDS = re.compile(
    r"\b(le|la|les|des|une|est|pour|avec|dans|votre|fichier|moteur|ajouter|déposez|choisir)\b", re.I)


def files():
    # web/kb/** is the public KB export (tools/kb_public.py): data, with links to the sources by design; not site code.
    return [p for p in WEB.rglob("*") if p.is_file() and p.suffix in TEXT_EXT and (WEB / "kb") not in p.parents and (WEB / "data") not in p.parents]


def dictionary():
    """The page dictionary: en.json + en.build.json + en.kb.json + en.improve.json (a key in two files is an error)."""
    out = {}
    for name in ("en.json", "en.build.json", "en.kb.json", "en.improve.json", "en.bench.json", "en.data.json", "en.tools.json", "en.builds.json"):
        path = WEB / "src" / "i18n" / name
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        for k, v in (json.loads(text) if text.strip() else {}).items():
            assert k not in out, f"{k} is in two dictionary files"
            out[k] = v
    return out


def read(rel):
    return (WEB / rel).read_text(encoding="utf-8")


class Scaffold(unittest.TestCase):
    def test_required_files(self):
        for rel in ["index.html", "r.html", "model.html", "privacy.html", "about.html",
                    "_headers", "_redirects", "favicon.svg", "config/site.json", "src/start.js", "src/start.css", "src/shell.css", "src/library_row.js", "src/start_demo.json", "src/api.js", "src/catalogue.js",
                    "src/i18n.js", "src/precheck.js", "src/styles.css", "src/pass.js", "src/transport.js", "src/permalink.js",
                    "src/chrome.js", "src/visit.js", "src/page.js", "src/report_link.js", "src/result.js", "src/myshares.js",
                    "src/i18n/en.json", "src/i18n/en.build.json", "src/i18n/en.kb.json", "src/i18n/catalogue.en.json",
                    "build.html", "kb.html", "improve.html", "src/improve.js", "src/improve.css", "src/i18n/en.improve.json", "src/build_page.js", "src/kb.js",
                    "src/build.css", "src/kb.css", "bench.html", "src/desk.css", "src/desk/app.js", "src/i18n/en.bench.json",
                    "tools.html", "src/tools/app.js", "src/tools/index.js", "src/tools/tools.css", "src/i18n/en.tools.json"]:
            self.assertTrue((WEB / rel).is_file(), rel)

    def test_product_name(self):
        naming = json.loads((WEB.parent / "infra" / "naming.json").read_text(encoding="utf-8"))
        self.assertEqual(json.loads(read("config/site.json"))["name"], naming["name"])
        self.assertNotIn("{{NAME}}", read("index.html"))
        # the start page has its own title (it says what to do); the page title of the naming record is the one of a shared result
        self.assertRegex(read("index.html"), rf"<title>{naming['name']}: [^<]*DDO build[^<]*</title>")
        self.assertIn(f"<title>{naming['page_title']}</title>", read("r.html"))
        for p in files():
            low = p.read_text(encoding="utf-8").lower()
            self.assertNotIn("ddo sim", low, p)
            self.assertNotIn("ddosim", low, p)

    def test_html_basics(self):
        h = read("index.html")
        self.assertTrue(h.lstrip().lower().startswith("<!doctype html>"))
        self.assertIn('<html lang="en">', h)
        self.assertIn('name="viewport"', h)
        self.assertIn("width=device-width", h)

    def test_ids_unique_and_referenced_ids_exist(self):
        h = read("index.html")
        ids = re.findall(r'\bid="([^"]+)"', h)
        self.assertEqual(len(ids), len(set(ids)), "duplicate ids")
        for need in ["dropzone", "file-input", "open-status", "find-input", "found", "demo", "privacy-line", "footer-line"]:
            self.assertIn(need, ids)
        used = set(re.findall(r"getElementById\('([\w-]+)'\)", read("src/start.js")))
        self.assertFalse(used - set(ids), used - set(ids))

    def test_no_external_urls(self):
        # The credit link (site.json), the fan-site link to ddo.com in the footer, the links the legal pages take from
        # policy/legal (credit to DDO Builder, wiki), the JSON-LD context, and the one third-party script (pass.js).
        allowed = {"https://ddobuilder.com/", "https://www.ddo.com/", "https://github.com/Maetrim/DDOBuilderV2", "https://ddowiki.com",
                   "https://www.ddobuildhub.com/", "https://forums.ddo.com/",          # the library page names its sources in its no-script text
                   "https://github.com/hearthgauge/hearthgauge", "https://claude.com/claude-code",    # How it works: the public engine and the tool that drives it
                   "https://creativecommons.org/licenses/by-sa/2.5/",                  # tools: licence of the wiki content
                   "https://schema.org", "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"}
        own = json.loads(read("config/site.json"))["siteUrl"]                      # canonical links, share image, sitemap: the site's own address
        for p in files():
            for url in re.findall(r"https?://[^\s\"'<>)]+", p.read_text(encoding="utf-8")):
                if url == "http://www.w3.org/2000/svg":
                    continue
                url = url.rstrip(",.;:")
                if url == own or url.startswith(own + "/"):
                    continue
                self.assertIn(url, allowed, f"{p}: {url}")
                if "cloudflare" in url:
                    self.assertEqual(p.name, "pass.js")
            if p.suffix == ".html":
                # links to other sites are fine; nothing is loaded from another origin (the one script is added by pass.js)
                self.assertNotRegex(re.sub(r'<link rel="canonical"[^>]*>', "", p.read_text(encoding="utf-8")), r'(<script[^>]+src|<link[^>]+href|<img[^>]+src)="(https?:)?//', p)
        # The only @import is the shell, next to the sheet; the only url() of the shell is the self-hosted font (src/fonts/*.woff2, OFL)
        for sheet in ("src/styles.css", "src/desk.css"):
            self.assertEqual(re.findall(r"@import[^;]*;", read(sheet)), ['@import url("shell.css");'], sheet)
        css = read("src/shell.css")
        urls = re.findall(r"url\(([^)]*)\)", css)
        self.assertTrue(urls)
        for u in urls:
            self.assertRegex(u, r"^fonts/[a-z0-9-]+\.woff2$", u)
            self.assertTrue((WEB / "src" / u).is_file(), u)
        for p in files():
            # localStorage is allowed in storage.js and theme.js only (every access wrapped, listed on the privacy page)
            banned = r"(?i)google-analytics|gtag\(|fonts\.googleapis|document\.cookie" + ("" if p.name in ("storage.js", "theme.js") else r"|localStorage")
            self.assertNotRegex(p.read_text(encoding="utf-8"), banned, p)

    def test_no_french(self):
        for p in files():
            txt = p.read_text(encoding="utf-8")
            self.assertNotRegex(txt, r"[àâçéèêëîïôûùüÿœ]", p)

    def test_no_french_words_in_strings(self):
        vals = list(dictionary().values())
        vals += list(json.loads(read("src/i18n/catalogue.en.json"))["messages"].values())
        for v in vals:
            self.assertIsNone(FRENCH_WORDS.search(v), v)

    def test_data_i18n_keys_exist(self):
        en = dictionary()
        for page in WEB.glob("*.html"):
            for k in re.findall(r'data-i18n(?:-aria)?="([^"]+)"', page.read_text(encoding="utf-8")):
                self.assertIn(k, en, f"{page.name}: {k}")
        for p in (WEB / "src").glob("*.js"):
            for k in re.findall(r"\bt\('([\w.]+)'\s*[,)]", p.read_text(encoding="utf-8")):
                self.assertTrue(k in en, f"{p.name}: {k}")
            for prefix in re.findall(r"\bt\('([\w.]+\.)'\s*\+", p.read_text(encoding="utf-8")):   # dynamic keys: the prefix must have members
                self.assertTrue([k for k in en if k.startswith(prefix)], f"{p.name}: {prefix}")
        # check.* keys come in pairs
        for k in en:
            if k.startswith("check.") and not k.endswith(".fix"):
                self.assertIn(k + ".fix", en)

    def test_catalogue(self):
        cat = json.loads(read("src/i18n/catalogue.en.json"))["messages"]
        for letter in "EMCD":
            self.assertIn(f"evidence.legend.{letter}", cat)
        for v in cat.values():
            self.assertIsInstance(v, str)

    def test_every_report_scenario_has_a_label(self):
        """Engine loop 118: report() lists P_played first; without a key the table showed the raw id."""
        cat = json.loads(read("src/i18n/catalogue.en.json"))["messages"]
        for name in ("P_played", "P0", "P_reaper", "P_boss"):
            self.assertIn(f"scenario.{name}", cat)
        self.assertEqual(cat["scenario.P_played"], "As played")

    def test_loader_isolated(self):
        # Only catalogue.js knows where the catalogue file lives.
        for p in (WEB / "src").glob("*.js"):
            if p.name != "catalogue.js":
                self.assertNotIn("catalogue.en.json", p.read_text(encoding="utf-8"), p)

    def test_api_contract_stub(self):
        a = read("src/api.js")
        self.assertIn("/v1/report", a)
        self.assertIn("application/octet-stream", a)
        self.assertIn("X-Pass", a)
        self.assertEqual(json.loads(read("config/site.json"))["apiBase"], "")

    def test_safeguards_present(self):
        site = json.loads(read("config/site.json"))
        self.assertEqual(site["creditName"], "DDO Builder")
        self.assertTrue(site["contact"]["handle"])

    def test_fonts_are_self_hosted_small_and_licensed(self):
        fonts = sorted((WEB / "src" / "fonts").glob("*.woff2"))
        self.assertTrue(fonts)
        # Design 2 (web/DESIGN-2.md): one variable family on every page.
        self.assertEqual([f.name for f in fonts], ["archivo-latin-wdth-normal.woff2"])
        self.assertLessEqual(fonts[0].stat().st_size, 100 * 1024)
        self.assertTrue((WEB / "src" / "fonts" / "OFL-archivo.txt").is_file())

    def test_phone_layout(self):
        css = read("src/styles.css")
        self.assertIn("padding:12px 16px", css)
        self.assertNotRegex(css, r"min-width:\s*\d{3,}px")


class NodeUnit(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_node_unit_tests(self):
        tests = sorted(str(p) for p in Path(__file__).parent.glob("*.test.mjs"))
        r = subprocess.run(["node", "--test", *tests],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class NoHandTypedPrivacy(unittest.TestCase):
    def test_no_retention_claims(self):
        en = dictionary()
        for k, v in en.items():
            if k in {"stamp.stale", "share.delete_note", "share.copy_delete", "err.forbidden"} or k.startswith(("delete.", "mine.", "builds.")):
                continue                     # data age, the delete action itself and My builds (its storage is on the privacy page), not retention statements
            self.assertNotRegex(v, r"(?i)\bkept\b|\bstored\b|retain|\bdays\b|delete", k)
        self.assertNotRegex(read("index.html"), r"(?i)nothing is kept")

    def test_error_texts_are_single_sentences_keyed_err(self):
        # the 4.4 table: one user text per code (err.*), API message and fix go to the collapsed technical details
        en = json.loads(read("src/i18n/en.json"))
        self.assertFalse([k for k in en if k.startswith("error.code.")])
        for k in ["err.input_rejected", "err.rate_limited", "err.busy", "err.daily_cap", "err.internal", "err.read_only", "err.stopped", "err.unmaintained"]:
            self.assertIn(k, en)


if __name__ == "__main__":
    unittest.main()
