import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from midway.engine.recipes import default_recipe_graph, load_recipe_profile, recipe_coverage


BUNDLED_PROFILE = Path(__file__).parent / "midway/engine/profiles/7.42a.json"


class RecipeProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "recipes.json"

    def profile(self, **updates):
        data = dict(schema_version=1, verified=True, patch="test-fixture", replace_targets=[], aliases=[], recipes=[
            dict(recipe_id="fixture_recipe", target_id="fixture_item", source="fixture screenshot",
                 parts=[dict(entity_id="fixture_part", quantity=2)])])
        data.update(updates)
        self.path.write_text(json.dumps(data), encoding="utf8")
        return data

    def test_opt_in_profile_provenance_and_coverage(self):
        self.profile(aliases=[dict(alias="测试物品", entity_id="fixture_item", source="fixture")])
        with patch.dict("os.environ", MIDWAY_RECIPE_PROFILE=str(self.path)):
            graph = default_recipe_graph()
        route, = graph.routes_for("测试物品")
        self.assertEqual(route.parts[0].quantity, 2)
        self.assertEqual((route.source, route.patch), ("fixture screenshot", "test-fixture"))
        report = recipe_coverage(graph, ["测试物品", "other_item", "Ballista"])
        self.assertEqual(report["catalog_item_count"], 3)
        self.assertEqual(report["verified_route_count"], 1)
        self.assertEqual(report["no_known_recipe"], ["other_item"])

    def test_requires_verification_quantity_and_no_alias_overwrite(self):
        self.profile(verified=False)
        with self.assertRaises(ValueError):
            load_recipe_profile(self.path)
        self.profile(aliases=[dict(alias="弩炮", entity_id="fixture_item", source="fixture")])
        with self.assertRaises(ValueError):
            load_recipe_profile(self.path)
        data = self.profile()
        del data["recipes"][0]["parts"][0]["quantity"]
        self.path.write_text(json.dumps(data), encoding="utf8")
        with self.assertRaises(ValueError):
            load_recipe_profile(self.path)

    def test_replacement_and_cycle(self):
        data = self.profile()
        data["recipes"][0]["target_id"] = "Ballista"
        self.path.write_text(json.dumps(data), encoding="utf8")
        with self.assertRaises(ValueError):
            load_recipe_profile(self.path)
        data["replace_targets"] = ["弩炮"]
        self.path.write_text(json.dumps(data), encoding="utf8")
        graph = load_recipe_profile(self.path)
        self.assertEqual([route.recipe_id for route in graph.routes_for("ballista")], ["fixture_recipe"])
        data["recipes"][0]["parts"][0]["entity_id"] = "ballista"
        self.path.write_text(json.dumps(data), encoding="utf8")
        with self.assertRaises(ValueError):
            load_recipe_profile(self.path)

    def test_bundled_profile_replaces_unsourced_rules_and_covers_seed(self):
        graph = load_recipe_profile(BUNDLED_PROFILE)
        seed = json.loads(Path(__file__).with_name("seed.json").read_text(encoding="utf8"))
        items = {name for hero in seed["heroes"].values()
                 for provider in hero.values() for name in provider.get("items", {})}
        report = recipe_coverage(graph, items)
        self.assertEqual(report["no_known_recipe"], [])
        self.assertEqual(report["direct_purchases"], ["Aghanim's Shard"])
        self.assertEqual(report["verified_route_count"], report["recipe_route_count"])
        self.assertFalse(graph.routes_for("double_bracer"))
        prism, = graph.routes_for("法术棱镜")
        self.assertEqual({part.entity_id for part in prism.parts}, {"quickening_charm", "ultimate_orb"})
        self.assertEqual(prism.reference_scroll_gold, 600)
        vambrace = graph.routes_for("臂甲")
        self.assertEqual(len(vambrace), 3)
        self.assertTrue(all(route.parts[0].quantity == 2 and route.scroll_id == "vambrace_scroll"
                            for route in vambrace))
        devil, = graph.routes_for("魔鬼意志")
        self.assertEqual(devil.parts[0].entity_id, "dagon_5")
        self.assertNotEqual(graph.resolve_id("Dagon"), "dagon_5")
