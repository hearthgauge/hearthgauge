"""Presentation rules of the leveling report (app milestone M3): G only for melee and caster, K3 dead zones on levels 10-11 hidden."""
import unittest

from ddoengine import leveling_score as LS


def _rep(role, zones):
    return LS.LevelingReport(build="x", role=role, difficulty="hard", gear="cannith", life="first", per_level=[], G=71.0,
                             G_tiers={"heroic": 70.0, "epic": 71.0, "legendary": 72.0}, G_uniform=70.5, G_min_band=60.0, G_r=65.0,
                             dead_zones=zones, spikes=[], weak_bands=[], flags=[], interval={"G_lo": 60.0, "G_hi": 80.0})


class PresentationTests(unittest.TestCase):
    def test_g_is_not_shown_outside_melee_and_caster(self):
        for role in ("ranged", "healer", "tank", "trapsmith"):
            r = _rep(role, [])
            self.assertFalse(r.presentation()["g_shown"], role)
            t = r.render_text()
            self.assertIn("non noté", t)
            self.assertNotIn("71.0", t)
            self.assertNotIn("headline G_r", t)
        for role in ("melee", "caster"):
            self.assertTrue(_rep(role, []).presentation()["g_shown"])
            self.assertIn("G 71.0", _rep(role, []).render_text())

    def test_k3_dead_zone_on_levels_10_11_is_hidden_others_are_not(self):
        zones = [{"levels": (10, 11), "driver": "K3", "milestone": None}, {"levels": (11, 12), "driver": "K3", "milestone": None},
                 {"levels": (10, 10), "driver": "K1", "milestone": None}, {"levels": (14, 15), "driver": "K3", "milestone": None},
                 {"levels": (8, 9), "driver": "K3", "milestone": None}]
        r = _rep("melee", zones)
        hidden = [z["levels"] for z in r.presentation()["hidden_dead_zones"]]
        self.assertEqual(hidden, [[10, 11], [11, 12]])
        t = r.render_text()
        self.assertNotIn("dead zone L10-11", t)
        self.assertNotIn("dead zone L11-12", t)
        self.assertIn("dead zone L10-10", t)
        self.assertIn("dead zone L14-15", t)
        self.assertIn("dead zone L8-9", t)

    def test_presentation_is_in_the_json(self):
        d = _rep("tank", []).to_dict()
        self.assertFalse(d["presentation"]["g_shown"])


if __name__ == "__main__":
    unittest.main()
