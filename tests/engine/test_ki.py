"""Tests for ddoengine/ki.py (round 7, WP15): ki term contract, interval, windows, claims and the ki contract."""
import json
import unittest
from unittest import mock
from pathlib import Path

from ddoengine import damage, ki
from tests.engine import r7_schema
from tests.engine.markers import requires_kb

ROOT = Path(__file__).resolve().parent.parent.parent
KEYS = ("dps", "per_hit", "hits_per_s", "duty")

REF = damage.ENGINES["ki-caster"]["ref"]["values"]
STRONG = dict(REF, spell_power={"Force": 1500, "Fire": 1400}, melee_power=600, spell_crit={"Force": 45, "Fire": 45}, spell_crit_damage={"Force": 150, "Fire": 150},
              caster_level={"Sacred Fist": 20})
# the shared WP0 contract sheet: scalar spell power, no per-element dicts, alacrity_by_class present
CONTRACT = dict(r7_schema.load("sheet")["values"], caster_level={"Sacred Fist": 20})
FIXTURES = {"reference": REF, "strong": STRONG, "contract_sheet": CONTRACT}


def _ctx(vals, rot=None, scenario=None, params=None):
    rot = rot or damage.ENGINES["ki-caster"]["rotation"]
    P = damage.resolve_params(rot, scenario or {}, params)
    tgt = damage._target(scenario or {}, vals, P, [])
    return vals, rot, tgt, P


class TestContract(unittest.TestCase):
    def test_same_keys_and_headline_as_legacy(self):
        for name, vals in FIXTURES.items():
            with self.subTest(name):
                v, rot, tgt, P = _ctx(vals)
                old = damage._ki_term(v, rot, tgt, P, [], {})
                new = ki.term(v, rot, tgt, P, [], {})
                for k in KEYS:
                    self.assertIn(k, new)
                    self.assertAlmostEqual(new[k], old[k], places=6, msg=k)
                self.assertEqual(set(old), set(KEYS))

    def test_legacy_parity_other_rotations_and_params(self):
        for rot in ({"ki": ["ki_bolt"]}, {"ki": ["incinerating_wave", "ki_bolt"]}, {"ki": ["ki_bolt", "orchid_blossom"]}):
            for params in (None, {"ki": {"ki_per_s": 2.0, "combine": "prod", "mp_pct": 150.0, "sp_pct": 100.0}}, {"ki": {"ki_per_s": 40.0, "combine": "sum", "mp_pct": 150.0, "sp_pct": 100.0}}):
                with self.subTest(rot=rot, params=params):
                    v, r, tgt, P = _ctx(STRONG, rot, None, params)
                    old, new = damage._ki_term(v, r, tgt, P, [], {}), ki.term(v, r, tgt, P, [], {})
                    for k in KEYS:
                        self.assertAlmostEqual(new[k], old[k], places=6)

    def test_target_factors_follow_legacy(self):
        sc = {"skull": 5, "target": {"mrr": 80, "vuln": 0.2}}
        v, rot, tgt, P = _ctx(STRONG, None, sc)
        self.assertAlmostEqual(ki.term(v, rot, tgt, P, [], {})["dps"], damage._ki_term(v, rot, tgt, P, [], {})["dps"], places=6)

    def test_interval_brackets_headline(self):
        for name, vals in FIXTURES.items():
            with self.subTest(name):
                r = ki.term(*_ctx(vals), [], {})
                lo, hi = r["interval"]
                self.assertLessEqual(lo, r["dps"] + 1e-9)
                self.assertGreaterEqual(hi, r["dps"] - 1e-9)
                self.assertLess(lo, hi)

    def test_flag_and_evidence(self):
        r = ki.term(*_ctx(REF), [], {})
        self.assertEqual(r["flags"], ["ki_unvalidated"])
        self.assertEqual(r["evidence"], "D")
        self.assertTrue(r["interval_axes"])

    def test_deterministic(self):
        a = ki.term(*_ctx(STRONG), [], {})
        b = ki.term(*_ctx(STRONG), [], {})
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_without_interval_is_cheap_and_degenerate(self):
        r = ki.term(*_ctx(REF), [], {}, with_interval=False)
        self.assertEqual(r["interval"], [r["dps"], r["dps"]])

    def test_unknown_spell_rejected(self):
        with self.assertRaises(KeyError):
            ki.term(*_ctx(REF, {"ki": ["nope"]}), [], {})

    def test_assumption_line_added(self):
        A = []
        ki.term(*_ctx(REF), A, {})
        self.assertTrue(any("ki" in a and "[D" in a for a in A))


class TestPoolAndWindows(unittest.TestCase):
    def test_window_dps_non_increasing_with_length(self):
        v, rot, tgt, P = _ctx(STRONG)
        series = [ki.window_dps(v, rot, tgt, P, T) for T in (5, 15, 30, 60, 180, 600, 3600)]
        for a, b in zip(series, series[1:]):
            self.assertGreaterEqual(a + 1e-9, b)
        self.assertGreater(series[0], series[-1])           # the pool makes a difference when ki limits

    def test_window_dps_reads_the_dict_rotation_like_term(self):
        rot = {"ki": {"spells": ["incinerating_wave"]}}
        v, rot, tgt, P = _ctx(REF, rot)
        sus = ki.term(v, rot, tgt, P, [], {})["windows"]["sustained"]
        self.assertAlmostEqual(ki.window_dps(v, rot, tgt, P, sus["seconds"]), sus["dps"], places=9)
        lst = _ctx(REF, {"ki": ["incinerating_wave"]})
        self.assertAlmostEqual(ki.window_dps(*lst[:1], lst[1], lst[2], lst[3], sus["seconds"]), sus["dps"], places=9)

    def test_window_dps_monotone_in_pool_and_rate(self):
        v, rot, tgt, P = _ctx(STRONG)
        by_pool = [ki.window_dps(v, rot, tgt, P, 60, pool=p) for p in (0, 50, 100, 200)]
        by_rate = [ki.window_dps(v, rot, tgt, P, 60, rate=r) for r in (0.5, 2, 5, 10, 30)]
        for series in (by_pool, by_rate):
            for a, b in zip(series, series[1:]):
                self.assertLessEqual(a, b + 1e-9)

    def test_long_window_converges_to_headline(self):
        v, rot, tgt, P = _ctx(STRONG)
        head = ki.term(v, rot, tgt, P, [], {})["dps"]
        self.assertAlmostEqual(ki.window_dps(v, rot, tgt, P, 1e7), head, delta=head * 1e-4)

    def test_burst_at_least_sustained_at_most_cooldown_cap(self):
        r = ki.term(*_ctx(STRONG), [], {})
        w = r["windows"]
        self.assertGreaterEqual(w["burst"]["dps"] + 1e-9, w["sustained"]["dps"])
        self.assertGreaterEqual(w["sustained"]["dps"] + 1e-9, r["dps"])
        # with unlimited ki each spell is cooldown limited: that bounds every window
        v, rot, tgt, P = _ctx(STRONG)
        cap = ki.window_dps(v, rot, tgt, P, 30, pool=1e9)
        self.assertLessEqual(w["burst"]["dps"], cap + 1e-9)

    def test_pool_exhaustion(self):
        r = ki.term(*_ctx(STRONG), [], {})
        self.assertIsNotNone(r["pool_exhaustion_s"])         # 5 ki/s income < 5.9 ki/s demand of the default rotation
        self.assertGreater(r["pool_exhaustion_s"], 0)
        v, rot, tgt, P = _ctx(STRONG, None, None, {"ki": {"ki_per_s": 50.0, "combine": "sum", "mp_pct": 150.0, "sp_pct": 100.0}})
        self.assertIsNone(ki.term(v, rot, tgt, P, [], {})["pool_exhaustion_s"])

    def test_more_ki_never_lowers_dps(self):
        prev = -1.0
        for rate in (0.5, 1, 2, 4, 5, 8, 20):
            P_ki = {"ki": {"ki_per_s": rate, "combine": "sum", "mp_pct": 150.0, "sp_pct": 100.0}}
            d = ki.term(*_ctx(STRONG, None, None, P_ki), [], {}, with_interval=False)["dps"]
            self.assertGreaterEqual(d + 1e-9, prev)
            prev = d


class TestGeneration(unittest.TestCase):
    def test_headline_is_flat_by_default(self):
        g = ki.generation(STRONG, ki.resolve())
        self.assertEqual(g["model"], "flat")
        self.assertEqual(g["headline"], 5.0)
        self.assertLessEqual(g["lo"], g["derived"])
        self.assertGreaterEqual(g["hi"], g["derived"])
        self.assertLessEqual(g["lo"], g["headline"])
        self.assertGreaterEqual(g["hi"], g["headline"])

    def test_derived_model_scales_with_alacrity_and_hit_rate(self):
        kp = ki.resolve({"ki_model": "derived"})
        base = ki.generation(dict(STRONG, bab=25, alacrity=0.0), kp)["headline"]
        fast = ki.generation(dict(STRONG, bab=25, alacrity=30.0), kp)["headline"]
        self.assertAlmostEqual(fast / base, 1.3, places=6)
        self.assertGreater(ki.generation(STRONG, ki.resolve({"ki_model": "derived", "ki_per_hit": 2.0}))["headline"], base)

    def test_melee_alacrity_follows_the_engine_rules(self):
        """Loop 91: negative scalar alacrity clamps to 0 and haste_pct is skipped when haste_in_alacrity is off, as in damage._alacrity."""
        kp = ki.resolve({"ki_model": "derived"})
        self.assertEqual(ki.generation(dict(STRONG, bab=25, alacrity=-10.0), kp)["apm"], ki.generation(dict(STRONG, bab=25, alacrity=0.0), kp)["apm"])
        v = dict(STRONG, bab=25, alacrity_by_class={"all": 10.0, "melee": 0.0}, haste_pct={"melee": 15.0})
        P = damage.resolve_params(damage.ENGINES["ki-caster"]["rotation"], {}, {"haste_in_alacrity": False})
        off = ki.generation(v, kp, P)["apm"]
        on = ki.generation(v, kp)["apm"]
        base = ki.generation(dict(v, haste_pct={}), kp)["apm"]
        self.assertAlmostEqual(off, base, places=9)
        self.assertAlmostEqual(on / base, 1.25 / 1.10, places=9)

    def test_alacrity_by_class_read(self):
        v = dict(STRONG, alacrity_by_class={"all": 10.0, "melee": 5.0})
        v0 = dict(STRONG, alacrity_by_class={"all": 0.0, "melee": 0.0})
        kp = ki.resolve({"ki_model": "derived"})
        self.assertAlmostEqual(ki.generation(v, kp)["headline"] / ki.generation(v0, kp)["headline"], 1.15, places=6)

    def test_ki_per_special(self):
        r = ki.term(*_ctx(STRONG, {"ki": ["ki_bolt", "incinerating_wave", "orchid_blossom"]}), [], {})
        s = r["ki_per_special"]
        self.assertEqual((s["ki_bolt"]["ki_cost"], s["incinerating_wave"]["ki_cost"]), (10.0, 18.0))
        self.assertEqual(s["orchid_blossom"]["ki_gain"], 0.0)       # headline keeps the legacy cost 0
        self.assertGreater(s["ki_bolt"]["damage_per_ki"], 0)

    def test_orchid_gain_lifts_interval_only(self):
        rot = {"ki": ["ki_bolt", "incinerating_wave", "orchid_blossom"]}
        base = ki.term(*_ctx(STRONG, rot), [], {})
        self.assertGreaterEqual(base["interval"][1], base["dps"])
        v, r, tgt, P = _ctx(STRONG, rot, None, {"ki": {"ki_per_s": 5.0, "combine": "prod", "mp_pct": 150.0, "sp_pct": 25.0, "orchid_gain_headline": 25.0}})
        gained = ki.term(v, r, tgt, P, [], {})
        self.assertGreaterEqual(gained["dps"], base["dps"])


class TestParams(unittest.TestCase):
    def test_every_param_has_evidence_and_source(self):
        for k, (val, level, src) in ki.PARAMS.items():
            self.assertIn(level, "EMCD", k)
            self.assertTrue(len(src) > 10, k)

    def test_d_params_have_ranges_containing_default(self):
        for k, (val, level, _s) in ki.PARAMS.items():
            if level == "D" and isinstance(val, (int, float)):
                self.assertIn(k, ki.PARAM_RANGES, k)
        for k, (lo, hi) in ki.PARAM_RANGES.items():
            self.assertLess(lo, hi)
            self.assertLessEqual(lo, ki.PARAMS[k][0])
            self.assertGreaterEqual(hi, ki.PARAMS[k][0])

    def test_resolve_rejects_unknown(self):
        with self.assertRaises(ValueError):
            ki.resolve({"bogus": 1})

    def test_spell_table_matches_damage_legacy_table(self):
        tab = ki.spell_table()
        for nm, (parts, cost, rech) in damage._KI_SPELLS.items():
            self.assertEqual(tab[nm]["ki_cost"], cost)
            self.assertEqual(tab[nm]["cooldown_s"], rech)
            legacy = [(round(a / 10.0, 9), tuple(e)) for a, e in parts(10)]
            mine = [(round(a / 10.0, 9), tuple(e)) for a, e in ki._components(nm, 10, "text")]
            self.assertEqual(legacy, mine)

    def test_ki_bolt_variants_agree_since_update_82_2(self):
        # Update 82.2: Ki Bolt is 1d6 Fire + 1d6 Force (the text said 1d4 Force): the Spells.xml tags and the table now agree
        self.assertEqual(sum(a for a, _ in ki._components("ki_bolt", 20, "xml")), sum(a for a, _ in ki._components("ki_bolt", 20, "text")))

    def test_xml_variant_still_differs_for_incinerating_wave(self):
        # Spells.xml tags 1d3+1 per element, description text 1d6+3: still an interval axis
        self.assertGreater(sum(a for a, _ in ki._components("incinerating_wave", 20, "text")), sum(a for a, _ in ki._components("incinerating_wave", 20, "xml")))

    def test_incinerating_wave_text_dice_price_fire_and_force(self):
        # engine loop 135: 1d6+3 Fire AND 1d6+3 Force per caster level (rules.json dice_overrides), two components like Ki Bolt; was one {6.5, [Fire, Force]} = 130 at CL 20
        comps = ki._components("incinerating_wave", 20, "text")
        self.assertEqual(sorted((a, tuple(e)) for a, e in comps), [(130.0, ("Fire",)), (130.0, ("Force",))])


class TestClaimsAndContract(unittest.TestCase):
    def test_zero_scoreable_claims_today(self):
        c = ki.claims()
        self.assertGreaterEqual(c["n_claims"], 9)           # the 9 ki-caster and handwraps entries named by audit-ground-truth, plus oral ones
        self.assertEqual(c["n_scoreable_units"], 0)
        self.assertFalse(ki.validated())

    def test_claims_file_matches_source(self):
        src = ROOT / "research" / "parses-collectes.json"
        if not src.exists():
            self.skipTest("no parses-collectes.json")
        rows = [e for e in json.loads(src.read_text(encoding="utf-8"))["entries"] if (e.get("build") or {}).get("engine") in ki.KI_ENGINES]
        self.assertEqual(ki.claims()["n_claims"], len(rows))

    def test_refresh_claims_unknown_target_is_case_insensitive(self):
        import tempfile
        rows = [{"build": {"engine": "ki-caster", "plan_url": "x/abc", "stats_shown": True}, "target": t, "measurement_class": "measured", "metric": "dps"}
                for t in ("Non précisé", "Inconnu", "Boss")]
        with tempfile.TemporaryDirectory() as d:
            src, out = Path(d) / "src.json", Path(d) / "out.json"
            src.write_text(json.dumps({"entries": rows}), encoding="utf-8")
            c = ki.refresh_claims(src, out)["claims"]
        self.assertEqual([x["reasons"] for x in c], [["no_target_or_duration"], ["no_target_or_duration"], []])

    def test_flags_only_for_ki_engines(self):
        for eng in damage.ENGINES:
            self.assertEqual(bool(ki.flags_for(eng)), eng in ("handwraps", "ki-caster"), eng)
        self.assertEqual(sum(1 for e in damage.ENGINES if ki.is_ki_engine(e)), 2)
        self.assertEqual(len(damage.ENGINES), 16)

    def test_gear_policy_rank_only(self):
        p = ki.gear_set_policy("ki-caster")
        self.assertTrue(p["rank_only"])
        self.assertFalse(p["publish_absolute_dps"])
        self.assertFalse(p["publish_delta_vs_kit_pct"])
        self.assertFalse(p["cross_ranking_with_non_ki"])
        q = ki.gear_set_policy("bow")
        self.assertFalse(q["rank_only"])
        self.assertTrue(q["cross_ranking_with_non_ki"])

    def test_objective_flags(self):
        self.assertEqual(ki.objective_flags("handwraps"), ["ki_unvalidated"])
        self.assertEqual(ki.objective_flags("melee-twf"), [])

    def test_annotate_ki_caster_and_handwraps(self):
        import copy
        for eng in ("ki-caster", "handwraps"):
            res = damage.evaluate(damage.ENGINES[eng]["ref"], eng)       # integration: evaluate already runs ki.annotate
            self.assertEqual(res["flags"], ["ki_unvalidated"])
            self.assertEqual(res["evidence"], "D")
            self.assertTrue(res["rank_only"])
            self.assertLessEqual(res["interval"]["lo"], res["dps_total"] + 1e-9)
            self.assertGreaterEqual(res["interval"]["hi"], res["dps_total"] - 1e-9)
            before = copy.deepcopy(res)
            out = ki.annotate(res, eng)
            self.assertEqual(res, before)                                # the input is not mutated
            self.assertEqual(out["flags"], ["ki_unvalidated"])
            lo, hi = out["interval"]
            self.assertLessEqual(lo, res["dps_total"] + 1e-9)
            self.assertGreaterEqual(hi, res["dps_total"] - 1e-9)
        bow = damage.evaluate(damage.ENGINES["bow"]["ref"], "bow")
        self.assertEqual(bow["flags"], [])
        self.assertNotIn("rank_only", ki.annotate(bow, "bow"))

    def test_annotate_uses_ki_term_interval(self):
        res = damage.evaluate(STRONG, "ki-caster")
        t = ki.term(*_ctx(STRONG), [], {})
        res["ki_term"] = t
        out = ki.annotate(res, "ki-caster")
        self.assertAlmostEqual(out["interval"][1] - out["interval"][0], t["interval"][1] - t["interval"][0], places=6)

    def test_worklist_has_c2_items(self):
        w = ki.worklist()
        self.assertTrue(all(x.startswith("C2.") for x in w))
        self.assertGreaterEqual(len(w), 3)

    def test_cli_json(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(ki.main(["--json"]), 0)
        out = json.loads(buf.getvalue())
        self.assertEqual({r["engine"] for r in out["engines"]}, {"handwraps", "ki-caster"})
        self.assertFalse(out["validated"])


class TestAreaKiSpells(unittest.TestCase):
    """Round 8 (audit F5): Incinerating Wave is an area spell and scales with n_targets (capped); Ki Bolt does not."""

    def term(self, n, rot=None, **params):
        v, r, tgt, P = _ctx(REF, rot, params=dict({"n_targets": n}, **params))
        return ki.term(v, r, tgt, P, [], {}, with_interval=False)

    def test_single_target_numbers_do_not_move(self):
        self.assertAlmostEqual(self.term(1)["dps"], damage._ki_term(*_ctx(REF)[:4], [], {})["dps"], places=6)

    def test_the_wave_scales_with_targets_up_to_the_cap_and_the_bolt_does_not(self):
        wave = {"ki": ["incinerating_wave"]}
        bolt = {"ki": ["ki_bolt"]}
        w1, w5, w50 = (self.term(n, wave)["dps"] for n in (1, 5, 50))
        self.assertAlmostEqual(w5 / w1, 5.0, places=6)
        self.assertAlmostEqual(w50 / w1, ki.PARAMS["aoe_cap"][0], places=6)             # capped
        self.assertAlmostEqual(self.term(5, bolt)["dps"], self.term(1, bolt)["dps"], places=9)

    def test_the_default_rotation_gains_from_a_pack(self):
        self.assertGreater(self.term(5)["dps"], 1.5 * self.term(1)["dps"])
        self.assertEqual(self.term(5)["ki_per_special"]["incinerating_wave"]["targets"], 5.0)
        self.assertEqual(self.term(5)["ki_per_special"]["ki_bolt"]["targets"], 1.0)

    def test_the_cap_is_a_d_parameter_with_a_range(self):
        self.assertEqual(ki.PARAMS["aoe_cap"][1], "D")
        self.assertIn("aoe_cap", ki.PARAM_RANGES)
        capped = {"ki": {"spells": ["incinerating_wave"], "params": {"aoe_cap": 3.0}}}
        self.assertAlmostEqual(self.term(20, capped)["dps"] / self.term(1, capped)["dps"], 3.0, places=6)

    def test_every_ki_spell_declares_its_shape(self):
        for name, spec in ki.spell_table().items():
            self.assertIn(spec.get("hits"), ("single", "area"), name)

    def test_orchid_blossom_is_an_area_spell_engine_loop_142(self):
        self.assertEqual(ki.spell_table()["orchid_blossom"]["hits"], "area")
        orchid = {"ki": ["orchid_blossom"]}
        o1, o5, o50 = (self.term(n, orchid)["dps"] for n in (1, 5, 50))
        self.assertAlmostEqual(o5 / o1, 5.0, places=6)
        self.assertAlmostEqual(o50 / o1, ki.PARAMS["aoe_cap"][0], places=6)
        self.assertEqual(self.term(5, orchid)["ki_per_special"]["orchid_blossom"]["targets"], 5.0)


class TestOwnedOrchidLoop142(unittest.TestCase):
    """The owned-Orchid auto-add was guarded by ``not rot.get('ki')``, dead whenever the rotation is the default ki list."""

    @staticmethod
    def owner():
        b = _B(30)
        b.enhancements = [{"item": "Grandmaster of Flowers: Orchid Blossom"}]
        return b

    def names(self, rot):
        v, r, tgt, P = _ctx(STRONG, rot)
        res = ki.term(v, r, tgt, P, [], {}, with_interval=False, build=self.owner())
        return set(res["ki_per_special"])

    def test_default_rotation_gets_the_owned_orchid(self):
        default = damage.ENGINES["ki-caster"]["rotation"]
        self.assertIn("orchid_blossom", self.names(default))
        self.assertIn("orchid_blossom", self.names({}))

    def test_explicit_choice_is_kept(self):
        self.assertNotIn("orchid_blossom", self.names({"ki": ["ki_bolt"]}))

    def test_window_dps_adds_the_owned_orchid_to_the_default(self):
        v, r, tgt, P = _ctx(STRONG)
        plain = ki.window_dps(v, r, tgt, P, 30.0)
        owned = ki.window_dps(v, r, tgt, P, 30.0, build=self.owner())
        self.assertNotEqual(plain, owned)


class _B:
    """Minimal build: level and feats are all ``ki.master_riders`` reads."""
    def __init__(self, level, *feats):
        self.level, self.feats = level, [{"name": f} for f in feats]


class TestMasterOfX(unittest.TestCase):
    """Master of X riders on ki spells (iteration 9): (1d6+4) x epic levels, once per cast, in the spell's element, at the spell's scaling [M forum, ki notes of the maintainers]."""
    FL, FORCE, STORM = "Master of Fire and Light", "Master of Force", "Master of the Storm"

    def per_special(self, build, spell, n=1, **kp):
        rot = {"ki": {"spells": [spell], "params": kp}}
        v, r, tgt, P = _ctx(REF, rot, params={"n_targets": n})
        return ki.term(v, r, tgt, P, [], {}, with_interval=False, build=build)

    def test_no_build_level_20_or_no_feat_changes_nothing(self):
        base = self.per_special(None, "ki_bolt")["dps"]
        for b in (_B(36), _B(20, self.FL), _B(36, "Toughness")):
            self.assertEqual(self.per_special(b, "ki_bolt")["dps"], base)
        self.assertEqual(ki.master_riders(None), [])

    def test_rider_dice_and_elements(self):
        self.assertEqual(ki.master_riders(_B(30, self.FL, self.FORCE)),
                         [(10 * 7.5, ("Fire", "Light")), (10 * 7.5, ("Force", "Bludgeon", "Pierce", "Slash", "Physical"))])

    def test_ki_bolt_gets_one_rider_per_matching_feat(self):
        v, r, tgt, P = _ctx(REF)
        cfg = dict(P["ki"])
        one = ki._option_damage(v, tgt, P, cfg, "ki_bolt", 20, combine="sum", dice="text", form="v2", fort=False,
                                riders=ki.master_riders(_B(30, self.FL)), riders_only=True)
        both = ki._option_damage(v, tgt, P, cfg, "ki_bolt", 20, combine="sum", dice="text", form="v2", fort=False,
                                 riders=ki.master_riders(_B(30, self.FL, self.FORCE)), riders_only=True)
        self.assertGreater(one, 0)
        self.assertGreater(both, one)
        storm = ki._option_damage(v, tgt, P, cfg, "ki_bolt", 20, combine="sum", dice="text", form="v2", fort=False,
                                  riders=ki.master_riders(_B(30, self.STORM)), riders_only=True)
        self.assertEqual(storm, 0.0)                      # Electric / Sonic / Cold: the bolt deals Fire and Force

    def test_orchid_blossom_is_force_only(self):
        v, r, tgt, P = _ctx(REF)
        cfg = dict(P["ki"])
        kw = dict(combine="sum", dice="text", form="v2", fort=False, riders_only=True)
        fl = ki._option_damage(v, tgt, P, cfg, "orchid_blossom", 20, riders=ki.master_riders(_B(30, self.FL)), **kw)
        force = ki._option_damage(v, tgt, P, cfg, "orchid_blossom", 20, riders=ki.master_riders(_B(30, self.FORCE)), **kw)
        self.assertEqual(fl, 0.0)
        self.assertGreater(force, 0.0)

    def test_master_x_override_through_rotation_params(self):
        b = _B(30, self.FL)
        on = self.per_special(b, "ki_bolt", master_x=True)["dps"]
        off = self.per_special(b, "ki_bolt", master_x=False)["dps"]
        self.assertGreater(on, off)

    def test_interval_lower_bound_reads_no_rider(self):
        rot = {"ki": {"spells": ["ki_bolt"], "params": {"master_x": True}}}
        v, r, tgt, P = _ctx(REF, rot, params={"n_targets": 1})
        b = _B(30, self.FL, self.FORCE)
        res = ki.term(v, r, tgt, P, [], {}, with_interval=True, build=b)
        off = ki.term(v, r, tgt, P, [], {}, with_interval=False, build=_B(30))["dps"]
        self.assertLessEqual(res["interval"][0], off + 1e-6)
        self.assertLess(res["interval"][0], res["dps"])
        self.assertIn("Master of X riders on|off", res["interval_axes"])

    def test_headline_rises_and_is_reported(self):
        base = self.per_special(None, "ki_bolt")
        res = self.per_special(_B(30, self.FL, self.FORCE), "ki_bolt", master_x=True)
        self.assertGreater(res["dps"], base["dps"])
        self.assertEqual(len(res["master_x"]), 2)
        self.assertEqual(base["master_x"], [])

    def test_switch_off_restores_the_old_number(self):
        base = self.per_special(None, "ki_bolt")["dps"]
        self.assertEqual(self.per_special(_B(30, self.FL), "ki_bolt", master_x=False)["dps"], base)

    def test_area_cast_once_per_cast_unless_per_target(self):
        b = _B(30, self.FL)
        gain1 = self.per_special(b, "incinerating_wave", 1, master_x=True)["dps"] - self.per_special(None, "incinerating_wave", 1)["dps"]
        gain5 = self.per_special(b, "incinerating_wave", 5, master_x=True)["dps"] - self.per_special(None, "incinerating_wave", 5)["dps"]
        gain5t = self.per_special(b, "incinerating_wave", 5, master_x=True, master_x_per_target=True)["dps"] - self.per_special(None, "incinerating_wave", 5)["dps"]
        self.assertAlmostEqual(gain5, gain1, places=6)
        self.assertAlmostEqual(gain5t, 5 * gain1, places=6)

    def test_riders_are_opt_in(self):
        b = _B(30, self.FL, self.FORCE)
        self.assertFalse(ki.PARAMS["master_x"][0])
        self.assertEqual(self.per_special(b, "ki_bolt")["dps"], self.per_special(None, "ki_bolt")["dps"])

    def test_parameters_are_leveled(self):
        self.assertEqual(ki.PARAMS["master_x"][1], "M")
        self.assertEqual(ki.PARAMS["master_x_per_target"][1], "D")


class TestMaxCasterLevelLoop49(unittest.TestCase):
    """Update 82.2 (2026-12-08): ki spells have the standard maximum caster level, 25 single target and 20 area (data/ki/ki.json max_cl)."""

    def test_table_values(self):
        t = ki.spell_table()
        self.assertEqual((t["ki_bolt"]["max_cl"], t["incinerating_wave"]["max_cl"], t["orchid_blossom"]["max_cl"]), (25, 20, 20))

    def test_components_scale_to_the_per_spell_ceiling(self):
        bolt = lambda cl: sum(a for a, _e in ki._components("ki_bolt", cl, "text"))
        wave = lambda cl: sum(a for a, _e in ki._components("incinerating_wave", cl, "text"))
        self.assertAlmostEqual(bolt(25) / bolt(20), 25 / 20)
        self.assertEqual(bolt(30), bolt(25))
        self.assertEqual(wave(30), wave(20))
        self.assertEqual(bolt(20), 7.0 * 20)       # 1d6 Fire + 1d6 Force (Update 82.2)

    def test_sheet_caster_level_above_20_lifts_ki_bolt_only(self):
        def dps(cl, name):
            v = dict(STRONG, caster_level={"Sacred Fist": cl}, spell_max_cl={"*": 0})      # no max CL bonus: the bare caps
            rot = {"ki": [name]}
            vals, rot, tgt, P = _ctx(v, rot)
            return ki.term(vals, rot, tgt, P, [], {}, with_interval=False)["dps"]
        self.assertGreater(dps(25, "ki_bolt"), dps(20, "ki_bolt"))
        self.assertAlmostEqual(dps(30, "ki_bolt"), dps(25, "ki_bolt"), places=6)
        self.assertAlmostEqual(dps(30, "incinerating_wave"), dps(20, "incinerating_wave"), places=6)


class TestOneKiModelLoop50(unittest.TestCase):
    """Engine loop 50: damage._ki_term, ki.term and the spells/ rows read one table (ki.spell_table), no constant is repeated."""

    def test_table_reads_the_owner_files(self):
        rules = json.loads((ROOT / "data" / "spells" / "rules.json").read_text(encoding="utf-8"))
        comp = json.loads((ROOT / "data" / "spells" / "compendium.json").read_text(encoding="utf-8"))["spells"]
        raw = json.loads((ROOT / "data" / "ki" / "ki.json").read_text(encoding="utf-8"))["spells"]
        t = ki.spell_table()
        for key, xml in (("ki_bolt", "Ki Bolt"), ("incinerating_wave", "Incinerating Wave")):
            self.assertEqual(t[key]["ki_cost"], float(rules["ki_spells"]["names"][xml]))
            self.assertEqual(t[key]["cooldown_s"], float(comp[xml]["cooldown_s"]))
            self.assertNotIn("ki_cost", raw[key])               # not repeated in ki.json
            self.assertEqual(raw[key]["cooldown_s"], float(comp[xml]["cooldown_s"]))   # fallback for a checkout without compendium.json, must not drift
        self.assertEqual(t["ki_bolt"]["max_cl"], rules["max_cl_u814"]["rows"]["Ki Bolt"]["v"])
        self.assertNotIn("max_cl", raw["ki_bolt"])

    def test_legacy_term_lifts_ki_bolt_to_25(self):
        def legacy(cl, name):
            v = dict(STRONG, caster_level={"Sacred Fist": cl}, spell_max_cl={"*": 0})      # no max CL bonus: the bare caps
            vals, rot, tgt, P = _ctx(v, {"ki": [name]})
            return damage._ki_term(vals, rot, tgt, P, [], {})["dps"]
        self.assertGreater(legacy(25, "ki_bolt"), legacy(20, "ki_bolt"))
        self.assertAlmostEqual(legacy(30, "ki_bolt"), legacy(25, "ki_bolt"), places=6)
        self.assertAlmostEqual(legacy(30, "incinerating_wave"), legacy(20, "incinerating_wave"), places=6)

    def test_legacy_and_ki_term_agree_above_20(self):
        for cl in (20, 25, 28):
            for names in (["ki_bolt"], ["ki_bolt", "incinerating_wave"], ["ki_explosion"]):
                v = dict(STRONG, caster_level={"Sacred Fist": cl})
                vals, rot, tgt, P = _ctx(v, {"ki": names})
                self.assertAlmostEqual(damage._ki_term(vals, rot, tgt, P, [], {})["dps"], ki.term(vals, rot, tgt, P, [], {})["dps"], places=6, msg=(cl, names))

    def test_ki_explosion_row(self):
        t = ki.spell_table()["ki_explosion"]
        self.assertEqual((t["ki_cost"], t["cooldown_s"], t["max_cl"], t["hits"]), (30.0, 4.0, 20, "area"))
        self.assertEqual(sum(a for a, _e in ki._components("ki_explosion", 20, "text")), 6.5 * 20)
        self.assertEqual(ki._components("ki_explosion", 30, "text"), ki._components("ki_explosion", 20, "text"))

    def test_default_rotations_do_not_name_ki_explosion(self):
        self.assertNotIn("ki_explosion", damage.ENGINES["ki-caster"]["rotation"]["ki"])


class TestPublicCheckoutLoop50(unittest.TestCase):
    """A checkout without data/spells/compendium.json (public export) still prices every ki spell."""

    def test_cooldowns_without_compendium(self):
        from unittest import mock
        real = ki._spells_data.__wrapped__
        ki.spell_table.cache_clear()
        try:
            with mock.patch.object(ki, "_spells_data", lambda n: {} if n == "compendium.json" else real(n)):
                t = ki.spell_table()
                self.assertEqual((t["ki_bolt"]["cooldown_s"], t["incinerating_wave"]["cooldown_s"]), (2.0, 4.0))
        finally:
            ki.spell_table.cache_clear()
        t = ki.spell_table()
        self.assertEqual(t["ki_bolt"]["cooldown_s"], 2.0)


class TestMaxCasterLevelBonusLoop52(unittest.TestCase):
    """Engine loop 52 (switch ``ki.KI_MAX_CL_BONUS_APPLIES``, off by default, level D; patched on here): a maximum-caster-level bonus adds to the per-spell cap on the ki path too, through the one rule of spells/ (level C)."""

    def setUp(self):
        patcher = mock.patch.object(ki, "KI_MAX_CL_BONUS_APPLIES", True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def dps(self, cl, name, star, legacy=False):
        v = dict(STRONG, caster_level={"Sacred Fist": cl}, spell_max_cl={"*": star})
        vals, rot, tgt, P = _ctx(v, {"ki": [name]})
        return (damage._ki_term if legacy else ki.term)(vals, rot, tgt, P, [], {}, **({} if legacy else {"with_interval": False}))["dps"]

    def test_bonus_lifts_both_caps(self):
        for legacy in (False, True):
            self.assertAlmostEqual(self.dps(33, "ki_bolt", 8, legacy) / self.dps(25, "ki_bolt", 0, legacy), 33 / 25, places=6)
            self.assertAlmostEqual(self.dps(40, "ki_bolt", 8, legacy), self.dps(33, "ki_bolt", 8, legacy), places=6)
            self.assertAlmostEqual(self.dps(28, "incinerating_wave", 8, legacy) / self.dps(20, "incinerating_wave", 0, legacy), 28 / 20, places=6)
            self.assertAlmostEqual(self.dps(40, "incinerating_wave", 8, legacy), self.dps(28, "incinerating_wave", 8, legacy), places=6)

    def test_ki_reads_the_spells_rule(self):
        from ddoengine import spells
        vals = dict(STRONG, spell_max_cl={"*": 5, "Ki Bolt": 2})
        self.assertEqual(ki.max_cl_bonus(vals, "ki_bolt"), spells._max_cl_bonus(vals, "Ki Bolt", None, {}))
        self.assertEqual(ki.max_cl_bonus(vals, "ki_bolt"), 7.0)
        self.assertEqual(ki.max_cl_bonus(vals, "incinerating_wave"), 5.0)


class TestMaxCasterLevelDefaultLoop52(unittest.TestCase):
    """Engine loop 52: by default the ki caps are hard (no bonus), and every ki spell carries a max_cl so the ceiling is never open."""

    def test_default_is_hard_caps(self):
        self.assertFalse(ki.KI_MAX_CL_BONUS_APPLIES)
        self.assertEqual(ki.max_cl_bonus(dict(STRONG, spell_max_cl={"*": 8}), "ki_bolt"), 0.0)
        self.assertEqual(ki._cl_ceiling(), max(int(t["max_cl"]) for t in ki.spell_table().values()))

    def test_every_ki_spell_has_max_cl(self):
        for name, spec in ki.spell_table().items():
            self.assertTrue(spec.get("max_cl"), name)


class TestRelnotesLoop56(unittest.TestCase):
    """Engine loop 56: the U82.2 sentence (150 % melee power multiplied by 25 % of spell power) is the headline, read as a product (level C); the
    interval spans sum and product at that share; Ki Explosion stays at 20."""

    def test_headline_is_the_u822_product_at_25_percent_spell_power(self):
        self.assertEqual(ki.SP_PCT_U822, 25.0)
        from ddoengine import damage as D
        self.assertEqual((D.PARAMS["ki"][0]["combine"], D.PARAMS["ki"][0]["sp_pct"]), ("prod", 25.0))
        r = ki.term(*_ctx(STRONG), [], {})
        self.assertTrue(any("sum|prod at SP 25 % (U82.2)" in a for a in r["interval_axes"]), r["interval_axes"])
        # the interval brackets the headline and its low end sits below it
        self.assertLess(r["interval"][0], r["dps"])
        self.assertGreaterEqual(r["interval"][1], r["dps"] - 1e-9)

    def test_interval_spans_sum_and_product_at_25_percent_spell_power(self):
        v, rot, tgt, P = _ctx(STRONG, {"ki": ["ki_bolt"]}, params={"n_targets": 1})
        full = ki.term(v, rot, tgt, P, [], {})
        runs = {}
        for combine in ("sum", "prod"):
            for sp in (25.0,):
                Pc = dict(P, ki=dict(P.get("ki") or {}, sp_pct=sp, combine=combine))
                runs[(combine, sp)] = ki.term(v, rot, tgt, Pc, [], {}, with_interval=False)["dps"]
        lo, hi = full["interval"]
        self.assertLessEqual(lo, min(runs.values()) + 1e-6)
        self.assertGreaterEqual(hi, max(runs.values()) - 1e-6)
        self.assertGreaterEqual(hi, full["dps"] - 1e-9)

    def test_ki_explosion_cap_stays_20_after_u822(self):
        t = ki.spell_table()["ki_explosion"]
        self.assertEqual(t["max_cl"], 20)                      # U82.2 'AOE 20'; the older page said 30

    def test_cauldron_of_flame_not_priced_loop62(self):
        """Deliberate tripwire: no source gives the zone duration or tick count, so Cauldron of Flame has no ki row (an unknown name must fail loudly). Whoever adds the row on purpose must delete this test and update the loop 62 evidence table in the ki notes."""
        self.assertNotIn("cauldron_of_flame", ki.spell_table())
        with self.assertRaises(KeyError):
            ki._check_names(["cauldron_of_flame"])


class TestEvaluationMemo(unittest.TestCase):
    """The per-evaluation memo of ``_options`` / ``_option_damage`` returns exactly the floats of the unmemoised path (loop 68)."""

    def test_memo_is_bit_identical(self):
        names = list(damage.ENGINES["ki-caster"]["rotation"]["ki"])
        riders = [(10.5, ("Force",)), (3.0, ("Fire", "Force"))]
        for vals in FIXTURES.values():
            v, rot, tgt, P = _ctx(vals)
            cfg = dict(P.get("ki") or {})
            kp = ki.resolve({k: x for k, x in cfg.items() if k in ki.PARAMS}, {"ki_per_s": cfg.get("ki_per_s", 5.0)})
            memo: dict = {}
            for _ in range(2):                                    # the second pass reads the memo
                for combine in ("sum", "prod"):
                    for dice in ("text", "xml"):
                        for fort in (False, True):
                            for rd in ((), riders):
                                kw = dict(combine=combine, dice=dice, form="v2", fort=fort, gain=25.0, riders=rd)
                                self.assertEqual(ki._options(v, tgt, P, cfg, names, 25, kp, **kw),
                                                 ki._options(v, tgt, P, cfg, names, 25, kp, memo=memo, **kw))

    def test_memo_is_scoped_to_one_term_call(self):
        """Two ``term`` calls on different sheets give what each gives alone: no memo leaks between calls."""
        fx = list(FIXTURES.values())
        alone = []
        for vals in fx:
            v, rot, tgt, P = _ctx(vals)
            alone.append(ki.term(v, rot, tgt, P, [], []))
        for vals, want in zip(reversed(fx), reversed(alone)):
            v, rot, tgt, P = _ctx(vals)
            self.assertEqual(ki.term(v, rot, tgt, P, [], []), want)


class _Log(dict):
    """A dict that records every key read, to prove the term memo key is complete."""

    def __init__(self, src, reads):
        super().__init__(src)
        self.reads = reads

    def get(self, k, default=None):
        self.reads.add(k)
        return dict.get(self, k, default)

    def __getitem__(self, k):
        self.reads.add(k)
        return dict.__getitem__(self, k)

    def __contains__(self, k):
        self.reads.add(k)
        return dict.__contains__(self, k)

    def __iter__(self):
        self.reads.add("*iterated*")
        return dict.__iter__(self)

    def items(self):
        self.reads.add("*iterated*")
        return dict.items(self)

    def values(self):
        self.reads.add("*iterated*")
        return dict.values(self)

    def keys(self):
        self.reads.add("*iterated*")
        return dict.keys(self)


class TestTermMemo(unittest.TestCase):
    """The process-wide ``term`` memo (loop 72): same result, private copies, a key that covers every value ``term`` reads."""

    def setUp(self):
        ki.clear_term_memo()
        self.addCleanup(ki.clear_term_memo)

    def _nomemo(self, v, rot, tgt, P, **kw):
        A: list = []
        return ki._term_compute(v, rot, tgt, P, A, {}, **kw), A

    def test_hit_equals_unmemoised(self):
        for vals in FIXTURES.values():
            v, rot, tgt, P = _ctx(vals)
            for wi in (True, False):
                want, wantA = self._nomemo(v, rot, tgt, P, with_interval=wi)
                for _ in range(2):                                # miss, then hit
                    A: list = []
                    got = ki.term(v, rot, tgt, P, A, {}, with_interval=wi)
                    self.assertEqual(got, want)
                    self.assertEqual(A, wantA)

    def test_result_is_a_private_copy(self):
        v, rot, tgt, P = _ctx(STRONG)
        first = ki.term(v, rot, tgt, P, [], {})
        want = json.dumps(first, sort_keys=True)
        first["windows"]["burst"]["dps"] = -1.0
        first["interval"][0] = -1.0
        first["ki_per_special"].clear()
        second = ki.term(v, rot, tgt, P, [], {})
        self.assertEqual(json.dumps(second, sort_keys=True), want)
        second["per_spell"].clear()
        self.assertEqual(json.dumps(ki.term(v, rot, tgt, P, [], {}), sort_keys=True), want)

    def test_every_read_field_changes_the_key(self):
        """Changing a field ``term`` reads gives that field's own answer, not a stale hit."""
        v, rot, tgt, P = _ctx(STRONG)
        ki.term(v, rot, tgt, P, [], {})
        for field, new in (("melee_power", 700), ("spell_power", {"Force": 1600, "Fire": 1400}), ("spell_crit", {"Force": 50, "Fire": 45}),
                           ("spell_crit_damage", {"Force": 170, "Fire": 150}), ("bab", 10), ("alacrity", 30.0), ("caster_level", {"Sacred Fist": 18})):
            v2 = dict(v, **{field: new})
            got = ki.term(v2, rot, tgt, P, [], {})
            self.assertEqual(got, self._nomemo(v2, rot, tgt, P)[0], field)
        for field, new in (("mrr_f", 0.9), ("glob", 0.8), ("p_fort", 0.5), ("n_targets", 4)):
            t2 = dict(tgt, **{field: new})
            self.assertEqual(ki.term(v, rot, t2, P, [], {}), self._nomemo(v, rot, t2, P)[0], field)
        P2 = dict(P, spell_crit_form="mit", n_targets=5)
        self.assertEqual(ki.term(v, rot, tgt, P2, [], {}), self._nomemo(v, rot, tgt, P2)[0])
        P3 = dict(P, ki=dict(P.get("ki") or {}, sp_pct=100.0, ki_per_s=7.0))
        self.assertEqual(ki.term(v, rot, tgt, P3, [], {}), self._nomemo(v, rot, tgt, P3)[0])
        rot2 = {"ki": ["ki_bolt"]}
        self.assertEqual(ki.term(v, rot2, tgt, P, [], {}), self._nomemo(v, rot2, tgt, P)[0])

    def test_type_and_sign_of_zero_do_not_alias(self):
        v, rot, tgt, P = _ctx(STRONG)
        a = ki.term(dict(v, bab=1), rot, tgt, P, [], {})
        b = ki.term(dict(v, bab=True), rot, tgt, P, [], {})
        self.assertEqual(b, self._nomemo(dict(v, bab=True), rot, tgt, P)[0])
        self.assertEqual(a, self._nomemo(dict(v, bab=1), rot, tgt, P)[0])
        self.assertNotEqual(ki._freeze(0.0), ki._freeze(-0.0))
        self.assertNotEqual(ki._freeze(1), ki._freeze(1.0))

    def test_read_log_is_covered_by_the_key(self):
        """Read-log probe: every sheet, target and parameter key ``term`` reads is part of the memo key."""
        for vals in FIXTURES.values():
            v, rot, tgt, P = _ctx(vals)
            rv, rt, rp = set(), set(), set()
            ki._term_compute(_Log(v, rv), rot, _Log(tgt, rt), _Log(P, rp), [], {})
            self.assertLessEqual(rv - {"caster_level"}, set(ki._TERM_VALS), rv)
            self.assertLessEqual(rt, set(ki._TERM_TGT), rt)
            self.assertLessEqual(rp - {"caster_level_default"}, set(ki._TERM_P), rp)

    def test_memo_is_bounded(self):
        v, rot, tgt, P = _ctx(STRONG)
        with mock.patch.object(ki, "_TERM_MEMO_MAX", 3):
            for i in range(6):
                ki.term(dict(v, melee_power=100 + i), rot, tgt, P, [], {})
            self.assertEqual(len(ki._TERM_MEMO), 3)


if __name__ == "__main__":
    unittest.main()


class TestEngineLoop117(unittest.TestCase):
    """Bug hunt 117: the Ki knob on the spells path, simparse rows from the allocation, unknown rotation keys raise."""

    @requires_kb
    def test_pki_knob_reaches_the_spells_path(self):
        from ddoengine import simparse, stats
        b = simparse.load_build(str(ROOT / "builds" / "test-05-healer-ki.txt"))
        sh = stats.api.compute(b, {})

        def run(kps):
            p = {"ki": {"ki_per_s": kps, "combine": "prod", "mp_pct": 150.0, "sp_pct": 25.0}}
            r = damage.evaluate(sh, "ki-caster", {}, None, build=b, params=p)
            self.assertTrue(r["details"]["spell_model_used"])
            return r["dps_total"]
        self.assertLess(run(1.0), run(100.0))
        self.assertAlmostEqual(run(5.0), run(5.0), places=9)
        # an explicit spells_params value wins over P['ki']
        p = {"ki": {"ki_per_s": 1.0, "combine": "prod", "mp_pct": 150.0, "sp_pct": 25.0}, "spells_params": {"ki_per_s": 100.0}}
        hi = damage.evaluate(sh, "ki-caster", {}, None, build=b, params={"spells_params": {"ki_per_s": 100.0}})["dps_total"]
        self.assertAlmostEqual(damage.evaluate(sh, "ki-caster", {}, None, build=b, params=p)["dps_total"], hi, places=9)

    def test_simparse_rows_follow_the_allocation(self):
        from ddoengine import simparse
        rot = {"ki": ["ki_bolt", "incinerating_wave"]}
        sheet = {"values": REF}
        sc = {"rotation": rot}
        ev = damage.evaluate(sheet, "ki-caster", sc, rot)
        rows, _ = simparse._caster_sources(sheet, "ki-caster", sc, ev)
        by = {r["name"]: r["dps"] for r in rows}
        # engine loop 135: the wave prices Fire AND Force, so the ki-limited allocation now goes mostly to the wave
        # (was all to the bolt: bolt row = spell term, wave row 0); the rows still follow the allocation and add up to the spell term
        self.assertAlmostEqual(by["Ki spell: ki_bolt"] + by["Ki spell: incinerating_wave"], ev["terms"]["spell"], places=6)
        self.assertGreater(by["Ki spell: incinerating_wave"], by["Ki spell: ki_bolt"])

    def test_unknown_ki_keys_raise_in_a_rotation(self):
        v, rot, tgt, P = _ctx(REF)
        bad = {"ki": {"spells": ["ki_bolt"], "ki_params": {"ki_per_sec": 40.0}}}
        with self.assertRaisesRegex(ValueError, "Fix:"):
            ki.term(v, bad, tgt, P, [], {})
        with self.assertRaisesRegex(ValueError, "Fix:"):
            ki.window_dps(v, bad, tgt, P, 30.0)
        bad2 = {"ki": {"spells": ["ki_bolt"], "params": {"ki_per_sec": 40.0}}}
        with self.assertRaisesRegex(ValueError, "unknown ki parameter"):
            ki.term(v, bad2, tgt, P, [], {})
        two = ["ki_bolt", "incinerating_wave"]
        good = {"ki": {"spells": two, "ki_params": {"ki_per_s": 40.0}}}
        self.assertGreater(ki.term(v, good, tgt, P, [], {})["dps"], ki.term(v, {"ki": two}, tgt, P, [], {})["dps"])
