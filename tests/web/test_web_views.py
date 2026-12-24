"""Static checks of the report view, compare view, share UI, error states and the credit block
(FRONTEND-3, 4, 6, 7, 8, 9 and SAFE-1). The behaviour is tested by the node:test files next to this one."""
import importlib.util
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
FIX = Path(__file__).parent / "fixtures"


def read(p):
    return Path(p).read_text(encoding="utf-8")


def load_make_samples():
    spec = importlib.util.spec_from_file_location("make_samples", WEB / "scripts" / "make_samples.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class CreditOnEveryPage(unittest.TestCase):
    """SAFE-1: every page carries the credit to DDO Builder with a link, and the takedown contact."""

    def pages(self):
        return sorted(WEB.rglob("*.html"))

    def test_every_html_page_has_the_credit_and_takedown_blocks_and_stamp(self):
        pages = self.pages()
        self.assertTrue(pages)
        for p in pages:
            h = read(p)
            for need in ('id="credit"', 'id="takedown"', 'id="refreshed"'):
                self.assertIn(need, h, f"{p.name}: {need}")

    def test_every_html_page_loads_the_script_that_fills_the_blocks(self):
        # app.js (the start page), permalink.js (shared results), page.js (method and legal pages): all three call
        # bootChrome(), which fills the credit, takedown and stamp blocks through creditNodes.
        for p in self.pages():
            self.assertRegex(read(p), r'<script type="module" src="[^"]*(app|permalink|page|kb|improve)\.js">', p.name)
        for entry in ("app.js", "permalink.js", "page.js", "kb.js", "build_page.js"):
            self.assertIn("bootChrome", read(WEB / "src" / entry), entry)
        self.assertIn("creditNodes", read(WEB / "src" / "chrome.js"))

    def test_credit_and_contact_come_from_site_json(self):
        site = json.loads(read(WEB / "config" / "site.json"))
        self.assertEqual(site["creditName"], "DDO Builder")
        self.assertEqual(site["creditAuthor"], "Maetrim")
        self.assertTrue(site["creditUrl"].startswith("https://"))
        self.assertEqual(site["contact"], {"kind": "discord", "handle": "Kmilo06", "label": "Kmilo06 on Discord"})
        self.assertEqual(site["contactEmail"], "")
        en = json.loads(read(WEB / "src" / "i18n" / "en.json"))
        for token in ("{link}", "{author}"):
            self.assertIn(token, en["footer.credit"])
        self.assertIn("{email}", en["footer.takedown"])
        self.assertIn("{date}", en["footer.refreshed"])


class NoTypedClaimsSentences(unittest.TestCase):
    def test_caveat_sentence_lives_only_in_the_claims_file(self):
        claims = json.loads(read(ROOT / "validation" / "claims.json"))
        sentence = claims["states"]["S0"]["caveat"]
        for p in WEB.rglob("*"):
            if p.name == "method.html":
                continue                     # generated from validation/claims.json by scripts/build_pages.py (test_web_pages checks it is current)
            if p.is_file() and p.suffix in {".js", ".html", ".css"} or p.name == "en.json":
                self.assertNotIn(sentence[:30], read(p), p)
        self.assertEqual(claims["state"], "S0")
        self.assertEqual(claims["band_badge"]["S0"], "rough guess")
        self.assertEqual(claims["band_badge"]["S1"], "estimate")

    def test_user_copy_never_says_calibrated(self):
        # en.json and the keys only the web app defines. The engine's own keys (copied into the web catalogue)
        # are not scanned here: they are engine text, and the page never shows the ones that say "calibrated".
        engine = json.loads(read(ROOT / "data" / "i18n" / "catalogue.en.json"))["messages"]
        web = json.loads(read(WEB / "src" / "i18n" / "catalogue.en.json"))["messages"]
        texts = [v for k, v in json.loads(read(WEB / "src" / "i18n" / "en.json")).items() if k != "nav.calibration"]      # nav.calibration names the page
        for name in ("en.build.json", "en.kb.json"):
            text = read(WEB / "src" / "i18n" / name)
            texts += list(json.loads(text).values()) if text.strip() else []
        texts += [v for k, v in web.items() if k not in engine]
        for v in texts:
            self.assertNotRegex(v, r"(?i)calibrat", v)

    def test_compare_overlap_strings_name_no_winner(self):
        en = json.loads(read(WEB / "src" / "i18n" / "en.json"))
        for k in ("compare.tie", "compare.tie.sub"):
            self.assertNotRegex(en[k], r"(?i)higher|better|ahead|worse|winner")


class ConfigCopiesMatchTheirSources(unittest.TestCase):
    """web/config and the engine catalogue are committed copies (web/scripts/sync_*.py); they must not drift."""

    def test_claims_is_the_public_part_of_the_registry(self):
        # sync_config.py keeps only what web/src/claims.js reads: every value kept is the registry's, and no sentence or note leaves with it
        pub, reg = json.loads(read(WEB / "config" / "claims.json")), json.loads(read(ROOT / "validation" / "claims.json"))
        self.assertEqual(pub["state"], reg["state"])
        self.assertEqual(pub["band_badge"], reg["band_badge"])
        for cid, c in pub["claims"].items():
            self.assertEqual(c["allowed"], reg["claims"][cid]["allowed"], cid)
        self.assertNotIn("caveat", json.dumps(pub))

    def test_policy_strings_are_copied_verbatim(self):
        src = json.loads(read(ROOT / "policy" / "strings.json"))
        pol = json.loads(read(WEB / "config" / "policy.json"))
        for k in ("footer_line", "upload_notice", "share_notice", "wrong_number_warning"):
            self.assertEqual(pol[k], src[k], k)

    def test_catalogue_holds_every_engine_key(self):
        engine = json.loads(read(ROOT / "data" / "i18n" / "catalogue.en.json"))["messages"]
        web = json.loads(read(WEB / "src" / "i18n" / "catalogue.en.json"))["messages"]
        for k, v in engine.items():
            self.assertEqual(web.get(k), v, k)

    def test_catalogue_keys_the_adapter_needs_exist(self):
        web = json.loads(read(WEB / "src" / "i18n" / "catalogue.en.json"))["messages"]
        for k in ("freshness.behind", "freshness.old", "rule.meta.undeclared", "notice.comparator", "not_scored.tank"):
            self.assertIn(k, web)

    def test_samples_carry_the_current_schema_with_keys(self):
        for s in json.loads(read(WEB / "src" / "samples" / "index.json")):
            rep = json.loads(read(WEB / "src" / "samples" / s["report"]))
            self.assertEqual(rep["schema_version"], "1.4")          # a sample is regenerated with the engine of the day, not kept at an old schema
            self.assertIn("freshness", rep)


class FixturesMatchTheService(unittest.TestCase):
    def test_schema_1_3_fixtures_validate(self):
        import sys
        sys.path.insert(0, str(ROOT))
        from service.schema import validate, load_schema
        for name, schema in [("melee_c", "report"), ("caster_d", "report"), ("synth_handwraps", "report"), ("synth_fullgear", "report"), ("tank_unscored", "report"),
                             ("compare_ahead", "compare"), ("compare_overlap", "compare"), ("compare_not", "compare")]:
            doc = json.loads(read(FIX / f"{name}.json"))
            errs = validate(doc, load_schema(schema))
            self.assertEqual(errs, [], f"{name}: {errs[:3]}")

    def test_fixtures_are_neutral_test_data(self):
        for p in FIX.glob("*.json"):
            low = read(p).lower()
            for bad in ("kemton", "ying", "maetrim", "zentek"):
                self.assertNotIn(bad, low, p.name)


class SampleTool(unittest.TestCase):
    XML = (b"<DDOBuilderCharacterData><Character><Life><Name>Old</Name></Life>"
           b"<Tree><TrainedEnhancement><EnhancementName>A</EnhancementName><Ranks>2</Ranks></TrainedEnhancement>"
           b"<TrainedEnhancement><EnhancementName>B</EnhancementName><Ranks>1</Ranks></TrainedEnhancement></Tree>"
           b"</Character></DDOBuilderCharacterData>")

    def test_rename_changes_only_the_name(self):
        ms = load_make_samples()
        out = ms.rename(self.XML, "New Name")
        self.assertIn(b"<Name>New Name</Name>", out)
        self.assertNotIn(b"Old", out)
        self.assertEqual(out.count(b"TrainedEnhancement>"), self.XML.count(b"TrainedEnhancement>"))

    def test_drop_enhancement_removes_one_rank_or_the_entry(self):
        ms = load_make_samples()
        self.assertIn(b"<Ranks>1</Ranks>", ms.drop_enhancement(self.XML, "A"))
        out = ms.drop_enhancement(self.XML, "B")
        self.assertNotIn(b"<EnhancementName>B<", out)
        self.assertIn(b"<EnhancementName>A<", out)
        with self.assertRaises(ValueError):
            ms.drop_enhancement(self.XML, "missing")
        self.assertEqual(ms.first_enhancement(self.XML), "A")

    def test_hostile_xml_is_refused(self):
        ms = load_make_samples()
        with self.assertRaises(ValueError):
            ms.rename(b'<!DOCTYPE x [<!ENTITY a "b">]><x/>', "n")

    def test_refuses_a_folder_without_the_synthetic_marker(self):
        import tempfile
        ms = load_make_samples()
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.DDOBuild").write_bytes(self.XML)
            with self.assertRaises(SystemExit):
                ms.build_set(Path(d), Path(d) / "out")

    def test_shipped_reports_hold_what_a_live_answer_holds(self):
        """Both requests of docs/api.md ("Result page") are in the sample: as-played index with its interval, leveling per level, rules block.
        The leveling block is computed for melee and caster builds and says why it is absent for the rest. Regenerate with ``make_samples.py``."""
        samples = WEB / "src" / "samples"
        for sid, role, status in (("sample-1", "melee", "computed"), ("sample-2", "melee", "computed"), ("sample-3", "caster", "computed"),
                                  ("sample-4", "ranged", "not_rated"), ("whatif-before", "caster", "computed"), ("whatif-after", "caster", "computed")):
            rep = json.loads(read(samples / f"{sid}.json"))
            self.assertEqual((rep["role"]["value"], rep["leveling"]["status"]), (role, status), sid)
            self.assertLess(rep["dps_played"]["lo"], rep["dps_played"]["hi"] + 1e-9, sid)
            self.assertIn(rep["rules"]["status"], ("ok", "issues"), sid)
            self.assertEqual(rep["rules"]["counts"]["error"], 0, sid)             # DDO Builder's own rules find nothing wrong in a generated sample
            if status == "computed":
                self.assertEqual([x["level"] for x in rep["leveling"]["levels"] if x["masked"]], [10, 11], sid)
                self.assertIsNotNone(rep["leveling"]["G"]["value"], sid)
            else:
                self.assertTrue(rep["leveling"]["reason"] and rep["leveling"]["reason_key"], sid)
            self.assertNotRegex(json.dumps(rep), r"src#", sid)

    def test_shipped_samples_are_synthetic_and_listed(self):
        index = json.loads(read(WEB / "src" / "samples" / "index.json"))
        for s in index:
            self.assertIs(s.get("synthetic"), True)
            self.assertTrue(s.get("author") and s.get("licence"))
            self.assertTrue((WEB / "src" / "samples" / s["report"]).is_file())


if __name__ == "__main__":
    unittest.main()
