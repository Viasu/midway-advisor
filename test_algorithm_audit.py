"""Regression tests for algorithm audit optimizations across recipes, budget, priors, build, and decision."""
from __future__ import annotations

import json
from pathlib import Path
import unittest

from engine import plan
from midway.compat import from_manual
from midway.data.miluantujian_priors import (
    item_prior_score,
    souvenir_trigger_bonus,
    synergy_bonus,
)
from midway.decision import integrated_decision
from midway.engine.budget import BudgetContext, BudgetOffer, plan_budget
from midway.engine.build import build_hero_catalog, select_route
from midway.engine.recipes import (
    OwnedUnit,
    Recipe,
    RecipeGraph,
    RecipePart,
    ShopUnit,
    default_recipe_graph,
    load_recipe_profile,
)
from midway.service import Run
from sync_data import read

ROOT = Path(__file__).resolve().parent
SEED = read()
GRAPH_742A = load_recipe_profile(ROOT / "midway" / "engine" / "profiles" / "7.42a.json")


class RecipeJointCraftAuditTests(unittest.TestCase):
    def test_multi_route_joint_craft_avoids_greedy_conflict(self) -> None:
        # Apex has 3 routes (agility=eaglesong, intelligence=mystic_staff, strength=reaver).
        # Swift Blink requires eaglesong. Backtracking must pick apex_intelligence + swift_blink.
        inv = [
            OwnedUnit("u1", "vambrace"),
            OwnedUnit("u2", "eaglesong"),
            OwnedUnit("u3", "mystic_staff"),
            OwnedUnit("u4", "blink_dagger"),
        ]
        offers = [
            ShopUnit("s1", "apex_scroll", 3000),
            ShopUnit("s2", "swift_blink_scroll", 1750),
        ]
        evals = GRAPH_742A.evaluate_joint_crafts(["apex", "swift_blink"], inv, offers)
        self.assertEqual(len(evals), 2)
        self.assertTrue(evals[0].craftable_now)
        self.assertTrue(evals[1].craftable_now)
        self.assertEqual(evals[0].route_name, "intelligence")
        self.assertTrue(
            set(evals[0].consumed_inventory_uids).isdisjoint(evals[1].consumed_inventory_uids)
        )
        self.assertTrue(
            set(evals[0].consumed_offer_slots).isdisjoint(evals[1].consumed_offer_slots)
        )

    def test_uncraftable_first_target_does_not_block_craftable_second_target(self) -> None:
        graph = default_recipe_graph()
        inv = [
            OwnedUnit("u1", "dragon_lance"),
            OwnedUnit("u2", "enchanted_quiver"),
            OwnedUnit("u3", "force_staff"),
        ]
        # Ballista scroll is missing, so Ballista is uncraftable; Hurricane Pike IS craftable.
        offers = [ShopUnit("s1", "hurricane_pike_scroll", 350)]
        evals = graph.evaluate_joint_crafts(["ballista", "hurricane_pike"], inv, offers)
        self.assertFalse(evals[0].craftable_now)
        self.assertTrue(evals[1].craftable_now)
        self.assertIn("u1", evals[1].consumed_inventory_uids)
        self.assertTrue(
            set(evals[0].consumed_inventory_uids).isdisjoint(evals[1].consumed_inventory_uids)
        )

    def test_add_alias_rebuilds_target_index_and_cycle_rollback_cleans_index(self) -> None:
        graph = RecipeGraph(
            recipes=(
                Recipe("r1", "alpha", (RecipePart("beta", 1),)),
                Recipe("r2", "beta", (RecipePart("gamma", 1),)),
            )
        )
        graph.add_alias("阿尔法", "alpha")
        self.assertEqual(len(graph.routes_for("阿尔法")), 1)
        with self.assertRaises(ValueError):
            graph.add_recipe(Recipe("r3", "gamma", (RecipePart("alpha", 1),)))
        self.assertEqual(graph.routes_for("gamma"), ())


class BudgetOrderAndScoringAuditTests(unittest.TestCase):
    def test_order_independent_slot_freeing_craft_before_buy_when_full(self) -> None:
        # Offer order has Aghanim's Scepter BEFORE paladin_sword_scroll with free_slots=0.
        # Solver must reorder to craft Paladin Sword first (freeing 1 slot), then buy Scepter.
        inv = (
            OwnedUnit("u1", "sange", "main"),
            OwnedUnit("u2", "vampire_fangs", "main"),
        )
        offers = (
            BudgetOffer("deal2", "Aghanim's Scepter", 3150, priority=8.5, already_discounted=True),
            BudgetOffer(
                "col4-scroll",
                "paladin_sword_scroll",
                1000,
                priority=1.5,
                craft_target="paladin_sword",
                already_discounted=True,
                consumes_slot=False,
                requires_craft=True,
            ),
        )
        decision = plan_budget(
            BudgetContext(room=9, gold=4839, free_slots=0, offers=offers, owned_inventory=inv),
            recipe_graph=GRAPH_742A,
        )
        self.assertEqual([s.kind for s in decision.primary.steps], ["craft", "buy"])
        self.assertEqual(decision.primary.steps[0].target_id, "paladin_sword")
        self.assertEqual(decision.primary.steps[1].target_id, "Aghanim's Scepter")
        self.assertEqual(decision.primary.total_cost, 4150)
        self.assertEqual(decision.primary.remaining_gold, 689)
        self.assertEqual(decision.primary.remaining_slots, 0)

    def test_craft_plus_zero_priority_item_does_not_outrank_single_craft(self) -> None:
        inv = (OwnedUnit("u1", "dagon_5", "main"),)
        offers = (
            BudgetOffer(
                "s1",
                "devils_will_scroll",
                1100,
                priority=1.5,
                craft_target="devils_will",
                consumes_slot=False,
                requires_craft=True,
            ),
            BudgetOffer("s2", "filler_item", 500, priority=0.0),
        )
        decision = plan_budget(
            BudgetContext(room=7, gold=3000, free_slots=2, offers=offers, owned_inventory=inv),
            recipe_graph=GRAPH_742A,
        )
        self.assertEqual(decision.primary.plan_id, "craft_devils_will")

    def test_negative_target_priority_demotes_duplicate_aura_craft(self) -> None:
        inv = (
            OwnedUnit("u1", "buckler", "main"),
            OwnedUnit("u2", "hyperstone", "main"),
            OwnedUnit("u3", "platemail", "main"),
        )
        offers = (
            BudgetOffer(
                "s1",
                "assault_cuirass_scroll",
                1300,
                priority=-4.0,
                craft_target="assault_cuirass",
                consumes_slot=False,
                requires_craft=True,
            ),
            BudgetOffer("s2", "Daedalus", 2000, priority=8.0),
        )
        decision = plan_budget(
            BudgetContext(room=10, gold=4000, free_slots=2, offers=offers, owned_inventory=inv),
            recipe_graph=GRAPH_742A,
            target_priorities={"assault_cuirass": -4.0, "daedalus": 8.0},
        )
        self.assertEqual(decision.primary.plan_id, "buy_s2")


class PriorsAndBilingualAliasAuditTests(unittest.TestCase):
    def test_no_global_prior_leakage_for_unobserved_hero_item(self) -> None:
        # Eul's Scepter is in global_top_items_n5_plus, but has 0 verified runs on void-spirit.
        bonus, why = item_prior_score("void-spirit", "Eul's Scepter of Divinity", room=8)
        self.assertEqual(bonus, 0.0)
        self.assertIsNone(why)

    def test_english_souvenir_and_slug_matching(self) -> None:
        en_bonus, en_why = souvenir_trigger_bonus("gyrocopter", "Octarine Core", {"Wingman's Badge"})
        zh_bonus, _ = souvenir_trigger_bonus("gyrocopter", "Octarine Core", {"僚机徽章"})
        self.assertGreater(en_bonus, 0.9)
        self.assertEqual(en_bonus, zh_bonus)
        self.assertIsNotNone(en_why)

        axe_en, _ = souvenir_trigger_bonus("axe", "Vermillion Robe", {"Bloody Banner"})
        axe_zh, _ = souvenir_trigger_bonus("axe", "Vermillion Robe", {"血腥战旗"})
        self.assertEqual(axe_en, axe_zh)
        self.assertGreater(axe_en, 1.5)

        syn_slug, syn_why = synergy_bonus("snapfire", "spell_prism", {"slippers_of_the_abyss"})
        self.assertGreater(syn_slug, 0.0)
        self.assertIsNotNone(syn_why)

    def test_engine_uses_explicit_souvenir_field_and_normalizes_owned_ids(self) -> None:
        out = plan(
            SEED,
            {
                "hero": "gyrocopter",
                "room": 6,
                "gold": 5000,
                "souvenir": "Wingman's Badge",
                "owned": ["black_king_bar"],
                "offers": {"Octarine Core": 3500, "Black King Bar": 3000},
            },
        )
        oct_row = next(r for r in out["choices"] if r["entity_id"] == "Octarine Core")
        bkb_row = next(r for r in out["choices"] if r["entity_id"] == "Black King Bar")
        self.assertIn("僚机徽章", oct_row["reason"])
        self.assertEqual(bkb_row["decision"], "暂缓")

    def test_build_select_route_supports_chinese_souvenir_names(self) -> None:
        catalog = build_hero_catalog(SEED)
        cm = select_route(catalog["crystal-maiden"], confirmed_souvenir="北极外套")
        self.assertEqual(cm.active_route, catalog["crystal-maiden"].primary_route)
        self.assertTrue(any("契合主线" in r for r in cm.reasons))

        ds = select_route(catalog["dark-seer"], confirmed_souvenir="爆炸靴")
        self.assertEqual(ds.active_route, catalog["dark-seer"].backup_route)
        self.assertTrue(ds.switched_to_backup)


class DecisionIntegrationAuditTests(unittest.TestCase):
    def test_already_owned_single_quantity_component_not_rebought(self) -> None:
        data = dict(
            hero="void-spirit",
            room=8,
            gold=3000,
            free_slots=2,
            stage="shop",
            owned=["Point Booster"],
            offers=[
                dict(slot_id="s1", entity_id="Point Booster", price=900, already_discounted=True),
                dict(slot_id="s2", entity_id="Blade of Alacrity", price=1000, already_discounted=True),
            ],
        )
        state = from_manual(data, "r1", 1, "s1", 1)
        legacy = plan(SEED, data, run=state)
        result, _ = integrated_decision(SEED, data, state, legacy, recipe_graph=GRAPH_742A)
        self.assertEqual(result["budget"]["primary"]["plan_id"], "buy_s2")

    def test_confirmed_allied_aura_not_recommended_in_budget(self) -> None:
        data = dict(
            hero="legion-commander",
            room=10,
            gold=5000,
            free_slots=2,
            stage="shop",
            allied=["Assault Cuirass"],
            offers=[
                dict(slot_id="s1", entity_id="Assault Cuirass", price=3000, already_discounted=True),
                dict(slot_id="s2", entity_id="Daedalus", price=3200, already_discounted=True),
            ],
        )
        state = from_manual(data, "r2", 1, "s2", 1)
        legacy = plan(SEED, data, run=state)
        result, _ = integrated_decision(SEED, data, state, legacy, recipe_graph=GRAPH_742A)
        self.assertEqual(result["budget"]["primary"]["plan_id"], "buy_s2")

    def test_real_shop_replay_craft_plus_buy_and_no_global_leakage(self) -> None:
        fixture = json.loads((ROOT / "tests" / "replays" / "real_shop_void_spirit.json").read_text(encoding="utf-8"))
        by_img = {f["image"]: f for f in fixture["frames"]}

        def run_frame(img: str) -> dict:
            frame = by_img[img]
            offers = [
                dict(slot_id=slot, entity_id=item, price=price, already_discounted=True)
                for slot, item, _, price in frame["offers"]
            ]
            run = Run(SEED)
            run.recipe_graph = GRAPH_742A
            return run.submit(
                dict(
                    revision=1,
                    hero=fixture["hero"],
                    difficulty=fixture["difficulty"],
                    room=frame["room"],
                    gold=frame["gold"],
                    free_slots=frame["free_slots"],
                    stage="shop",
                    shop_complete=False,
                    refresh_cost=0,
                    owned=frame.get("known_inventory", []),
                    offers=offers,
                )
            )

        # Frame 054222: Craft Devil's Will + buy Aghanim's Shard -> remaining 310G.
        r_054222 = run_frame("Screenshot 2026-12-22 054222.png")
        p_054222 = r_054222["budget"]["primary"]
        self.assertEqual([s["kind"] for s in p_054222["steps"]], ["craft", "buy"])
        self.assertEqual(p_054222["remaining_gold"], 310)

        # Frame 054251: Do NOT buy Eul's Scepter; buy Blade of Alacrity -> remaining 2,785G.
        r_054251 = run_frame("Screenshot 2026-12-22 054251.png")
        p_054251 = r_054251["budget"]["primary"]
        self.assertEqual(p_054251["steps"][0]["target_id"], "Blade of Alacrity")
        self.assertEqual(p_054251["remaining_gold"], 2785)

        # Frame 054347: Craft Paladin Sword (frees 1 slot) + buy Aghanim's Scepter -> remaining 689G, 0 slots.
        r_054347 = run_frame("Screenshot 2026-12-22 054347.png")
        p_054347 = r_054347["budget"]["primary"]
        self.assertEqual([s["kind"] for s in p_054347["steps"]], ["craft", "buy"])
        self.assertEqual(p_054347["steps"][0]["target_id"], "paladin_sword")
        self.assertEqual(p_054347["steps"][1]["target_id"], "Aghanim's Scepter")
        self.assertEqual(p_054347["remaining_gold"], 689)
        self.assertEqual(p_054347["remaining_slots"], 0)


if __name__ == "__main__":
    unittest.main()
