import unittest

from engine import ROLES, plan
from midway.data.miluantujian_priors import (
    hero_profile,
    item_prior_score,
    localize_text,
    socket_recommendations,
    souvenir_trigger_bonus,
    synergy_bonus,
    team_synergy_notes,
    zh_item_name,
)
from sync_data import read

DATA = read()


class MiluanTujianPriorsTests(unittest.TestCase):
    def test_all_heroes_covered(self):
        for hero in ROLES:
            prof = hero_profile(hero)
            self.assertIsNotNone(prof, f"missing profile for {hero}")
            self.assertGreater(prof["verified_runs"], 0)
            self.assertTrue(prof["top_items"])

    def test_prior_stage_scaling_and_smoothing(self):
        early, _ = item_prior_score("snapfire", "Daedalus", room=1)
        late, why = item_prior_score("snapfire", "Daedalus", room=9)
        self.assertGreater(late, early)
        self.assertGreater(early, 0)
        self.assertIsNotNone(why)
        self.assertIn("图鉴高难验真热门", why)
        self.assertEqual(item_prior_score("unknown-hero", "Daedalus", room=9), (0.0, None))

    def test_souvenir_trigger_bonus(self):
        bonus, why = souvenir_trigger_bonus("gyrocopter", "Octarine Core", {"僚机徽章"})
        self.assertGreater(bonus, 0.9)
        self.assertIsNotNone(why)
        self.assertIn("僚机徽章", why)

        axe_bonus, axe_why = souvenir_trigger_bonus("axe", "Vermillion Robe", {"血腥战旗"})
        self.assertGreater(axe_bonus, 1.5)
        self.assertIn("血腥战旗", axe_why)

    def test_item_synergy_bonus(self):
        bonus, why = synergy_bonus("snapfire", "Spell Prism", {"Slippers of the Abyss"})
        self.assertGreater(bonus, 0)
        self.assertIn("Slippers of the Abyss", why)

    def test_socket_recommendations(self):
        hints = socket_recommendations("Daedalus", limit=3, hero="void-spirit")
        self.assertTrue(hints)
        self.assertEqual(hints[0]["augment"], "item_stat_bonus")
        # Ensure other heroes' skill augments are filtered out for void-spirit
        for item_name in ("Aghanim's Scepter", "Satanic", "Wind Waker", "Daedalus"):
            for row in socket_recommendations(item_name, limit=5, hero="void-spirit"):
                aug = row["augment"]
                self.assertFalse(aug.startswith("troll_warlord_"), aug)
                self.assertFalse(aug.startswith("snapfire_"), aug)

    def test_team_synergy_notes(self):
        notes = team_synergy_notes("marci", {"snapfire"})
        self.assertTrue(notes)
        self.assertIn("snapfire", notes[0])

    def test_zh_localization(self):
        self.assertEqual(zh_item_name("Aghanim's Shard"), "阿哈利姆魔晶")
        self.assertEqual(zh_item_name("Mithril Hammer"), "秘银锤")
        self.assertEqual(zh_item_name("Ogre Axe"), "食人魔之斧")
        self.assertIn("阿哈利姆魔晶", localize_text("买Aghanim's Shard"))
        self.assertIn("三叉戟", localize_text("Trident / Daedalus"))
        self.assertEqual(localize_text("Khanda / Apex"), "绝刃 / 极")

    def test_assign_badge_anchors(self):
        from midway.vision.ocr_locate import assign_badge_anchors

        sample = [
            {"zh": "秘银锤", "en": "Mithril Hammer", "name_box": {"x": 406, "y": 405, "w": 54, "h": 15}},
            {"zh": "阿哈利姆魔晶", "en": "Aghanim's Shard", "name_box": {"x": 2030, "y": 511, "w": 109, "h": 17}},
        ]
        out = assign_badge_anchors(sample, 2587, 1456)
        self.assertEqual(out[0]["col_idx"], 0)
        self.assertEqual(out[0]["right_x"], 639)
        self.assertEqual(out[1]["col_idx"], 4)
        self.assertEqual(out[1]["right_x"], 2263)
        self.assertEqual(out[1]["badge_y"], 506)

    def test_engine_integration(self):
        out = plan(
            DATA,
            {
                "hero": "gyrocopter",
                "room": 6,
                "gold": 5000,
                "owned": ["僚机徽章"],
                "offers": {"Octarine Core": 3500, "Satanic": 3500},
                "team": ["timbersaw"],
            },
        )
        self.assertIsNotNone(out["miluantujian_profile"])
        self.assertTrue(out["socket_hints"])
        oct_row = next(r for r in out["choices"] if r["entity_id"] == "Octarine Core")
        self.assertIn("僚机徽章", oct_row["reason"])


if __name__ == "__main__":
    unittest.main()
