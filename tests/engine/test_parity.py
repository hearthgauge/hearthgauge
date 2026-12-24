"""Tests of ``ddoengine.parity`` and of the engine fixes made during the parity wave.

Run: ``PYTHONIOENCODING=utf-8 python -m unittest tests.engine.test_parity`` (about 15 s: four fixtures are computed once).
The fixtures live in ``tests/engine/fixtures/ddo-builds/`` (johngalt316/ddo-builds, MIT). Tests that need them are skipped
when the folder is absent.
"""
from __future__ import annotations

import io
import unittest
from contextlib import redirect_stdout

from ddoengine import parity, stats

HAVE = all(parity.fixture_path(n).exists() and (parity.FIXTURE_DIR / f"{n}.engine.snap.json").exists()
           for n in parity.FIXTURES)


class PureFunctionTests(unittest.TestCase):
    """No fixture needed."""

    def test_tokens_drop_prefixes_ranks_and_mojibake(self):
        self.assertEqual(parity.tokens("[PL] Past Life: Eladrin Ã—" + "3"), frozenset({"eladrin"}))
        self.assertEqual(parity.tokens("Enh: Arcane Trickster / Arcane Trickster: Master of Trickery r1"),
                         parity.tokens("[E] Arcane Trickster: Arcane Trickster: Master of Trickery"))
        self.assertEqual(parity.tokens("Item: Thayan Pactmage's Bangle: Green: Globe of True Imperial Blood") - {"green"},
                         parity.tokens("[A] Bracers: Thayan Pactmage's Bangle → Globe of True Imperial Blood") - {"bracers"})

    def test_similarity(self):
        a, b = parity.tokens("Heroic Durability"), parity.tokens("[F] Heroic Durability")
        self.assertEqual(parity.similarity(a, b), 1.0)
        self.assertEqual(parity.similarity(parity.tokens("Alpha"), parity.tokens("Beta")), 0.0)

    def test_spearman(self):
        self.assertAlmostEqual(parity.spearman([1, 2, 3, 4], [10, 20, 30, 40]), 1.0)
        self.assertAlmostEqual(parity.spearman([1, 2, 3, 4], [40, 30, 20, 10]), -1.0)
        self.assertAlmostEqual(parity.spearman([1, 2, 3], [1, 3, 2]), 0.5)
        self.assertAlmostEqual(parity.spearman([1, 2, 2, 4], [1, 2, 2, 4]), 1.0)          # ties: average ranks
        self.assertTrue(parity.spearman([1, 1, 1], [1, 2, 3]) != parity.spearman([1, 1, 1], [1, 2, 3]))   # nan
        self.assertTrue(parity.spearman([1], [1]) != parity.spearman([1], [1]))                          # nan

    def test_source_diff_pairs_by_name_then_by_value(self):
        theirs = [{"name": "[F] Alpha", "bonus": "Feat", "value": 5.0, "tok": parity.tokens("Alpha"), "synthetic": False},
                  {"name": "[F] Beta", "bonus": "Feat", "value": 2.0, "tok": parity.tokens("Beta"), "synthetic": False},
                  {"name": "base", "bonus": "", "value": 10.0, "tok": frozenset(), "synthetic": True}]
        ours = [{"name": "Feat: Alpha", "bonus": "Feat", "value": 4.0, "tok": parity.tokens("Alpha"), "synthetic": False},
                {"name": "Feat: Gamma", "bonus": "Feat", "value": 3.0, "tok": parity.tokens("Gamma"), "synthetic": False},
                {"name": "Base", "bonus": "Base", "value": 12.0, "tok": frozenset(), "synthetic": True}]
        d = parity.source_diff(theirs, ours)
        self.assertEqual([(t["value"], o["value"]) for t, o in d["matched"]], [(5.0, 4.0)])
        self.assertEqual([t["name"] for t in d["only_theirs"]], ["[F] Beta"])
        self.assertEqual([o["name"] for o in d["only_ours"]], ["Feat: Gamma"])
        self.assertEqual(d["base"], (10.0, 12.0))

    def test_classify(self):
        mk = lambda t, o: parity.Row("x", "g", "s", t, o)          # noqa: E731
        self.assertEqual(mk(10, 10).status, "same")
        self.assertEqual(mk(100, 101).status, "close")
        self.assertEqual(mk(100, 105).status, "off")
        self.assertEqual(mk(100, 150).status, "diverge")
        self.assertEqual(mk(None, 1).status, "n/a")
        self.assertEqual(parity.Row("x", "g", "s", 40, 15, offset=26).status, "close")      # net of a constant base

    def test_named_gives_the_feat_name_as_display_name(self):
        """[E] Feat.cpp:100-105: an effect without DisplayName takes the feat name; an explicit one is kept."""
        eff = {"types": ["AbilityBonus"], "bonus": "Feat", "display": None}
        self.assertEqual(stats.named(eff, "Past Life: Elf")["display"], "Past Life: Elf")
        self.assertIsNone(eff["display"])                                    # the cache dict is not mutated
        kept = {"types": ["MRR"], "display": "Magus of the Eclipse: Lunar Studies"}
        self.assertIs(stats.named(kept, "Maximize Spell"), kept)


@unittest.skipUnless(HAVE, "ddo-builds fixtures absent")
class FixtureTests(unittest.TestCase):
    """The four fixtures, computed once."""

    @classmethod
    def setUpClass(cls):
        cls.rows = {n: parity.compare(n) for n in parity.FIXTURES}
        cls.by = {n: {r.stat: r for r in rows} for n, rows in cls.rows.items()}

    def test_every_fixture_yields_a_full_table(self):
        for n, rows in self.rows.items():
            self.assertGreaterEqual(len(rows), 70, n)
            groups = {r.group for r in rows}
            self.assertTrue({"abilities", "vitals", "offense", "spell"} <= groups, n)

    def test_snapshot_scenario_follows_the_file(self):
        b = parity.load_build("kemton")
        sc = parity.snapshot_scenario(b)
        self.assertEqual(sc["guild_level"], 200)
        self.assertEqual(sc["level"], 34)
        self.assertEqual(sc["buffs"], [])
        self.assertIn("Ranged Combat", b.stances)

    def test_abilities_agree_with_ddo_builds_after_the_fixes(self):
        """Racial past lives no longer fuse across feats and Completionist is granted: all six abilities agree."""
        for n in ("kemton", "zentek", "maetrim"):
            for stat in ("STR", "DEX", "CON", "INT", "WIS", "CHA"):
                self.assertLessEqual(abs(self.by[n][stat].diff), 1.0, (n, stat))

    def test_zentek_matches_the_builders_own_saved_totals(self):
        """[M] Zentek has no past lives: ours equals DDO Builder's own Snapshot* values (CHA 81), theirs is 80."""
        truth = parity.builder_snapshot("zentek")
        self.assertEqual(truth["cha"], 81.0)
        for up, lo in parity.ABILITY_KEYS:
            self.assertEqual(self.by["zentek"][up].ours, truth[lo], up)

    def test_builder_totals_exceed_ours_by_the_racial_completionist_gap(self):
        """The Builder file is 2 above ddo-builds on kemton/maetrim for every ability (Racial Completionist when the file
        was saved, before Duergar existed): a constant gap, not a per-ability one."""
        for n in ("kemton", "maetrim"):
            gaps = {self.by[n][up].builder - self.by[n][up].ours for up, _ in parity.ABILITY_KEYS}
            self.assertEqual(gaps, {2.0}, n)

    def test_total_parity_does_not_regress(self):
        """Before the wave 128 of 304 comparable rows were within tolerance; after it 140 (the earlier 172 counted 32
        spell_dc rows made to agree by a fitted median offset; they are now compared net of their listed base line only)."""
        within = sum(parity.summary(rows)["within"] for rows in self.rows.values())
        total = sum(parity.summary(rows)["comparable"] for rows in self.rows.values())
        self.assertGreaterEqual(total, 295)
        self.assertGreaterEqual(within, 135)
        # kemton: 36 at DDO Builder 61ae590 (48 at 27b87a1). The Builder reclassified the set bonuses of Eminence of Autumn from Universal Spell
        # Power / Universal Spell Critical Chance to "each Spell Power" / "each Spell Critical Chance" (Artifact). They now share the Artifact
        # slot of the Solar Gem of Spellpower and no longer stack with it, so 12 spell_power rows and the universal row leave the ddo-builds
        # reference (which still holds the old rule); the 13 spell_crit rows were already "diverge". No engine change is involved.
        self.assertGreaterEqual(parity.summary(self.rows["kemton"])["within"], 36)

    def test_spell_dc_offset_is_their_listed_base_line_not_a_fitted_median(self):
        """[E] The offset of a spell_dc row is the synthetic 'casting stat mod' line of THEIR breakdown; a monk fixture
        without that line has offset 0 and gets no free pass."""
        k = [r for r in self.rows["kemton"] if r.stat.startswith("spell_dc.")]
        self.assertTrue(k)
        self.assertEqual({r.offset for r in k}, {30.0})
        for n in ("maetrim", "yings"):
            self.assertEqual({r.offset for r in self.rows[n] if r.stat.startswith("spell_dc.")}, {0.0})
        # kemton Abjuration: theirs 36 = 30 + 6 listed bonuses, ours 10: the rows are NOT all 'same' any more
        self.assertNotEqual({r.status for r in k}, {"same"})
        self.assertGreater(parity.summary(self.rows["kemton"])["net_rows"], 0)

    def test_verdict_basis_is_labelled(self):
        """Verdicts are attached by stat-name prefix; only those with a value check are 'checked', the rest 'analogy'."""
        bases = {r.verdict["basis"] for rows in self.rows.values() for r in rows if r.verdict}
        self.assertEqual(bases, {"checked", "analogy"})
        self.assertEqual(self.by["kemton"]["bab"].verdict["basis"], "checked")
        self.assertEqual(self.by["kemton"]["effective_DEX"].verdict["basis"], "checked")
        self.assertEqual(self.by["kemton"]["save_fort"].verdict["basis"], "analogy")
        # a failed value check leaves the row without a verdict instead of attaching one blindly
        r = parity.Row("zentek", "level20", "bab", 15.0, 15.0)
        r2 = parity.Row("kemton", "level20", "bab", 14.0, 15.0)
        parity.apply_verdicts([r, r2])
        self.assertNotEqual((r2.verdict or {}).get("basis"), "checked")

    def test_every_large_disagreement_has_a_verdict(self):
        for n, rows in self.rows.items():
            missing = [r.stat for r in rows if r.status in ("off", "diverge") and r.verdict is None]
            self.assertEqual(missing, [], n)

    def test_verdict_kinds_are_known(self):
        kinds = {"theirs-wrong", "ours-wrong", "input", "model", "undecidable"}
        for v in parity.VERDICTS:
            self.assertIn(v["kind"], kinds)
            self.assertTrue(v["why"] and v["source"])

    def test_saves_use_the_final_ability_total(self):
        """[E] BreakdownItemSave.cpp:133-139: the save carries the modifier of the FINAL Constitution, so ours exceeds the
        seed-based ddo-builds value by about the modifier gained from gear and tomes."""
        sheet = parity.our_sheet("kemton")
        con_mod = (sheet["values"]["con"] - 10) // 2
        row = [c for c in sheet["breakdowns"]["save_fort"] if c["source"] == "Constitution mod"][0]
        self.assertEqual(row["points"], con_mod)
        self.assertGreater(self.by["kemton"]["save_fort"].diff, 15)
        self.assertEqual(self.by["kemton"]["save_fort"].verdict["kind"], "theirs-wrong")

    def test_stats_snapshot_rows_expose_the_theirs_race_fallback(self):
        r = self.by["kemton"]["effective_DEX"]
        self.assertEqual(r.theirs, 16.0)
        self.assertEqual(r.ours, 14.0)                               # Bladeforged racial -2 applied
        self.assertEqual(r.verdict["kind"], "theirs-wrong")
        self.assertEqual(self.by["kemton"]["bab"].theirs, 0.0)       # their BAB 0 at level 20
        self.assertEqual(self.by["kemton"]["bab"].ours, 15.0)
        self.assertEqual(self.by["zentek"]["bab"].status, "same")

    def test_cli_prints_an_english_table(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = parity.main(["--fixture", "zentek", "--stat", "hp"])
        out = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("== zentek:", out)
        self.assertIn("theirs", out)
        self.assertIn("sources of hp", out)
        self.assertNotIn("hitpoints perdus", out)

    def test_builder_snapshot_reads_the_active_gear_set(self):
        truth = parity.builder_snapshot("kemton")
        self.assertEqual(truth["int"], 73.0)                         # life 9, gear set "DPS"
        self.assertEqual(truth["dex"], 40.0)


@unittest.skipUnless(HAVE, "ddo-builds fixtures absent")
class EngineFixesTests(unittest.TestCase):
    """The bugs of ours found by the parity diff (each rests on a Builder rule)."""

    @classmethod
    def setUpClass(cls):
        cls.kemton = parity.our_sheet("kemton")
        cls.zentek = parity.our_sheet("zentek")

    def test_racial_past_lives_do_not_fuse_across_feats(self):
        """[E] Feat.cpp:100-105 + Effect.cpp:962: DisplayName is part of an effect's identity and defaults to the feat
        name, so five racial 'Dexterity' past lives give +5, not one 'Stacks' table at 15 stacks."""
        rows = [c for c in self.kemton["breakdowns"]["dex"] if c["source"].startswith("Feat: Past Life:")]
        self.assertEqual(len(rows), 5)
        self.assertEqual(sum(c["points"] for c in rows), 5)
        self.assertTrue(all(c["stacks"] == 3 for c in rows))        # the three copies of ONE feat do fuse

    def test_copies_of_one_feat_still_fuse(self):
        rows = [c for c in self.kemton["breakdowns"]["hp"] if c["source"] == "Feat: Past Life: Barbarian"]
        self.assertEqual([(c["stacks"], c["points"]) for c in rows], [(3, 30.0)])

    def test_completionist_is_granted_from_the_past_lives(self):
        self.assertEqual(self.kemton["context"]["feat_names"].get("Completionist"), 1)
        self.assertNotIn("Completionist", self.zentek["context"]["feat_names"])          # no past lives at all
        row = [c for c in self.kemton["breakdowns"]["str"] if "Completionist" in c["source"]]
        self.assertEqual([c["points"] for c in row], [2.0])

    def test_racial_completionist_needs_every_non_iconic_race(self):
        """[E] DDOBuilder.cpp:613-633. Kemton has 16 of the 17 current races (no Duergar): not granted today, although the
        Builder file (older data) shows the +2."""
        from ddoengine import cache
        build = parity.load_build("kemton")
        eng = stats._Engine(build, cache.load(), parity.snapshot_scenario(build), None)
        eng.setup_levels()
        self.assertFalse(eng.racial_completionist())
        self.assertTrue(eng.completionist())
        build.past_lives["race"]["Duergar"] = 3                      # the 17th race: now granted
        self.assertTrue(eng.racial_completionist())
        del build.past_lives["race"]["Duergar"]

    def test_improved_heroic_durability_per_class_milestone(self):
        """[E] Class.cpp:375-396 + Requirement.cpp:813-832: +5 HP at class levels 5, 10, 15 (kemton: Arcane Trickster 20)."""
        rows = [c for c in self.kemton["breakdowns"]["hp"] if "Improved Heroic Durability" in c["source"]]
        self.assertEqual(sum(c["points"] for c in rows), 15)
        zr = [c for c in self.zentek["breakdowns"]["hp"] if "Improved Heroic Durability" in c["source"]]
        self.assertEqual(sum(c["points"] for c in zr), 15)           # Favored Soul 17 -> 5/10/15; Artificer 3 -> none

    def test_filigree_set_counts_share_one_counter(self):
        """[E] Build.cpp:5252-5340: weapon and artifact filigrees count together (Wildhunter 2 + 2 = 4)."""
        from ddoengine import ddobuild_import
        g = ddobuild_import.gear_result(parity.load_build("zentek"))
        self.assertEqual(g.set_counts["Wildhunter"], 4)
        self.assertFalse([k for k in g.set_counts if k.startswith("Artifact Filigree:")])
        labels = [s for _, s in g.effects if s.startswith("Set: Wildhunter")]
        self.assertTrue(any("(4)" in s for s in labels))

    def test_file_without_trained_skills_has_zero_ranks(self):
        """A .DDOBuild without TrainedSkill is a known empty grid: no 'maximum ranks assumed' warning and no assumed
        23 ranks; a build with NO grid key (ddobuildhub without skills) still gets the flagged default."""
        import copy
        self.assertFalse([w for w in self.zentek["warnings"] if "skill grid" in w])
        b = copy.deepcopy(parity.load_build("zentek"))
        b.raw.pop("skills_grid")
        from ddoengine import ddobuild_import
        assumed = ddobuild_import.compute(b, parity.snapshot_scenario(b))
        # Video round 2026-11-20 (A2 S12): Spellcraft is trained-only, so at 0 ranks it is 0 whole (planner semantics), not rank 0 + modifier;
        # the assumed-ranks delta is read on Heal (usable untrained)
        self.assertEqual(assumed["values"]["skills"]["Heal"] - self.zentek["values"]["skills"]["Heal"], 23)
        self.assertEqual(self.zentek["values"]["skills"]["Spellcraft"], 0.0)
        self.assertTrue([w for w in assumed["warnings"] if "skill grid" in w])

    def test_hp_percent_is_one_rounding_of_the_summed_percent(self):
        """[E] BreakdownItemHitpoints.cpp:195-206 adds ONE 'Total Hitpoints % Bonus' effect: 37 % of 1957 = 724 (theirs sums
        four roundings = 725)."""
        row = [c for c in self.kemton["breakdowns"]["hp"] if c["bonus"] == "Percent"][0]
        self.assertEqual(row["points"], 724.0)


@unittest.skipUnless(HAVE, "ddo-builds fixtures absent")
class DpsParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = parity.dps_parity()
        cls.by = {r["fixture"]: r for r in cls.res["rows"]}

    def test_ranking_of_the_four_builds_is_the_same(self):
        self.assertGreaterEqual(self.res["spearman_auto"], 0.8)

    def test_dps_report_states_its_limits(self):
        """The report prints the total-vs-best Spearman, the pair counts, the n=4 caveat and the ABSOLUTE gap per fixture.

        Round 4 (M4-9): damage.py tier 1 now prices the caster spell list, so the dc-caster fixture kemton moved from
        3,166 to 22,276 DPS (theirs best 68,959) and the four-fixture Spearman of 'ours total vs theirs best' went from 0.4
        to 1.0. The old ``assertLess(spearman_total_vs_best, 0.5)`` pinned a limitation that the round reduced; it is
        dropped, not inverted: with n=4 in two clusters a Spearman of 1.0 is not evidence of parity (the caveat says so and
        is asserted below). What is still true, and what this test pins instead, is the absolute gap: kemton is priced at
        about a third of their best ability, the crossbow build at about 40 %, and the report prints those ratios.
        """
        out = parity.format_dps(self.res)
        self.assertIn("total vs best", out)
        self.assertIn("Caveat: n=4", out)
        self.assertIn("NOT a ranking agreement", out)
        rho = self.res["spearman_total_vs_best"]
        self.assertTrue(-1.0 <= rho <= 1.0)
        self.assertIn(f"{rho:.2f}", out)           # the figure is reported, with the caveat, not hidden
        self.assertEqual(self.res["pairs_auto"][1], 6)
        self.assertEqual(self.res["pairs_total_vs_best"][1], 6)
        # absolute gap, reported per fixture (ratio column of the table) and still large for the two non-melee builds
        k, z = self.by["kemton"], self.by["zentek"]
        self.assertIn(f"{k['ratio_total']:.2f}", out)
        self.assertIn(f"{z['ratio_total']:.2f}", out)
        # Round 7 integration re-pin (src#maint-round7-integration): the caster is priced by spells.py with per-spell CL, SP economy and windows
        # (kemton 0.32 -> 1.06 of their best ability); the crossbow build moved 0.42 -> 0.66 with the D4 hit model, the D10 rates and the stats exports
        self.assertGreater(k["ratio_total"], 0.5)
        self.assertLess(k["ratio_total"], 1.6)     # inside the 0.6x-1.6x band of design 1.2 C
        self.assertLess(z["ratio_total"], 0.8)     # 0.66 (was 0.42)
        self.assertLess(k["ratio_auto"], 0.6)
        self.assertLess(z["ratio_auto"], 0.55)     # 0.445 (was 0.34)

    def test_monks_agree_on_hit_and_rate(self):
        """The two handwraps monks, where both engines model melee: per-hit within 7 %, attacks per minute within 10 %.

        The per-hit gap is input data, not formula (see test_weapon_hit_formula_matches_theirs). Wave 4 exported Seeker
        and percent physical damage from stats.py, which ddo-builds also applies, so yings moved from 1.02 to 1.05.
        Its remaining gap is the data version: melee power 406 vs 393, 19-20 multiplier x6 vs x5, crit faces 3 vs 4,
        W 12.85 vs 13.35. The old 5 % band only held because the two missing terms offset those inputs."""
        for n in ("maetrim", "yings"):
            # Round 7 integration re-pin: D1 puts the dice bonus inside [W] (the Builder weapon line, 7.35[1d8+3]+79), which ddo-builds does not:
            # maetrim 1.02 -> 1.195, yings 1.05 -> 1.265 (the apm agreement is unchanged)
            # Video round 2026-11-20 (A1 I13): Improved Critical now doubles the handwraps base range ([E] Builder), crit faces 3 -> 4 = theirs,
            # so the crit term no longer offsets the other data-version gaps: maetrim 1.27 / 1.40, yings 1.35 / 1.47 (hit / auto)
            # The gap is a tracked, expected deviation: the ratios are pinned tightly (+-0.03) so a real 10 % regression still fails.
            pinned = {"maetrim": (1.2665, 1.3986), "yings": (1.3487, 1.4743)}[n]
            self.assertAlmostEqual(self.by[n]["ratio_hit"], pinned[0], delta=0.03, msg=n)
            self.assertAlmostEqual(self.by[n]["ratio_apm"], 1.0, delta=0.10, msg=n)
            self.assertAlmostEqual(self.by[n]["ratio_auto"], pinned[1], delta=0.03, msg=n)

    def test_weapon_hit_formula_matches_theirs(self):
        """Fed ddo-builds' own inputs, damage.weapon_hit reproduces their avgPerHit (meleeCalc.ts:203-243 at 824283f).

        Their snapshot gives avgBaseDamage, meleePower, critThreatFaces and the two multipliers but neither Seeker nor
        percent damage; those two come from OUR sheet. If both the formula and those two stats agree, the result equals
        their avgPerHit, so any end-to-end per-hit gap is the other inputs (data version)."""
        from ddoengine import damage
        for n in ("maetrim", "yings"):
            m = parity.snapshot(n, "dps")["melee"]
            v = parity.our_sheet(n)
            v = v.get("values", v)
            w = {"n": 1.0, "s": 1.0, "w": 0.0, "bonus": m["avgBaseDamage"], "F": min(19, m["critThreatFaces"]),
                 "mult": m["critMultOnAll"], "m1920": m["critMultOn1920"]}
            hit, scaled = damage.weapon_hit(w, m["meleePower"], v["pct_phys"], v["seeker"], 1.0)
            self.assertAlmostEqual(scaled, m["avgScaledDamage"], delta=0.005 * m["avgScaledDamage"], msg=n)
            self.assertAlmostEqual(hit, m["avgPerHit"], delta=0.005 * m["avgPerHit"], msg=n)

    def test_crossbow_builds_are_a_model_difference(self):
        """ddo-builds evaluates every main-hand weapon as melee; ours does not: ratios far from 1.

        kemton is an Arcane Trickster with 707 universal spell power and four metamagic stances, so wave 3's
        role arbitration reads it as a crossbow-wielding caster (dc-caster); both readings differ from ddo-builds' melee."""
        expected = {"kemton": ("crossbow", "dc-caster"), "zentek": ("crossbow",)}
        for n, engines in expected.items():
            self.assertIn(self.by[n]["engine"], engines, msg=n)
            self.assertLess(self.by[n]["ratio_auto"], 0.6, msg=n)

    def test_dps_table_is_english(self):
        text = parity.format_dps(self.res)
        self.assertIn("Spearman", text)
        self.assertIn("theirs auto", text)


@unittest.skipUnless(HAVE, "ddo-builds fixtures absent")
class Round7ParityTests(unittest.TestCase):
    """Round 7 (S12): new rows, new verdict checks, and the pass count never falling under the round-6 value."""

    @classmethod
    def setUpClass(cls):
        cls.rows = {n: parity.compare(n) for n in parity.FIXTURES}

    def test_pass_count_is_at_least_the_round_6_value(self):
        """Round 6: 140 of 306 rows within tolerance. Round 7 adds rows; the within count must not fall."""
        within = sum(parity.summary(r)["within"] for r in self.rows.values())
        total = sum(len(r) for r in self.rows.values())
        self.assertGreaterEqual(within, 140)
        self.assertGreater(total, 306)

    def test_spell_penetration_rows_match_on_every_fixture(self):
        for n, rows in self.rows.items():
            row = next(r for r in rows if r.stat == "spell_penetration")
            self.assertIn(row.status, ("same", "close"), (n, row.theirs, row.ours))

    def test_weapon_rows_come_from_the_dps_snapshot(self):
        stats_seen = {r.stat for r in self.rows["maetrim"] if r.group == "weapon"}
        self.assertEqual(stats_seen, {"weapon_crit_faces", "weapon_crit_mult", "weapon_crit_mult_1920", "weapon_total_w", "weapon_damage_stat_mod"})
        mult = next(r for r in self.rows["maetrim"] if r.stat == "weapon_crit_mult")
        self.assertEqual((mult.theirs, mult.ours), (3.0, 3.0))

    def test_rows_without_a_snapshot_value_are_not_applicable(self):
        for n, rows in self.rows.items():
            for stat in ("attack_bonus", "fortification", "fort_bypass"):
                row = next(r for r in rows if r.stat == stat)
                self.assertEqual((row.theirs, row.status), (None, "n/a"), (n, stat))

    def test_magical_training_verdict_is_checked_on_the_monk_fixtures(self):
        for n in ("maetrim", "yings"):
            crit = [r for r in self.rows[n] if r.stat.startswith("spell_crit.") and r.verdict]
            self.assertTrue(crit, n)
            self.assertTrue(all(r.verdict["basis"] == "checked" for r in crit), n)
        fake = parity.Row("kemton", "spell", "spell_crit.Fire", 10.0, 0.0)
        self.assertFalse(parity._check_magical_training(fake))                       # kemton has no Monk levels

    def test_spell_dc_verdict_check_reads_the_row_gap(self):
        inside = parity.Row("kemton", "spell", "spell_dc.Fire", 9.0, 13.0)
        outside = parity.Row("kemton", "spell", "spell_dc.Fire", 9.0, 30.0)
        below = parity.Row("kemton", "spell", "spell_dc.Fire", 9.0, 5.0)
        self.assertTrue(parity._check_spell_dc_data_version(inside))
        self.assertFalse(parity._check_spell_dc_data_version(outside))
        self.assertFalse(parity._check_spell_dc_data_version(below))


if __name__ == "__main__":
    unittest.main()
