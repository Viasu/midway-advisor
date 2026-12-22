"""Unit tests for v0.7 T18 (recipes DAG) & T19 (sockets, dismantle, frog, curses)."""
from __future__ import annotations

from types import SimpleNamespace
import unittest

from midway.domain import ItemInstance, Offer
from midway.engine import (
    CraftEvaluation,
    CurseStatus,
    DismantleReport,
    OwnedUnit,
    Recipe,
    RecipeGraph,
    RecipePart,
    ShopUnit,
    SocketAugment,
    SocketedItem,
    analyze_dismantle,
    assess_sockets_and_curses,
    can_socket,
    default_recipe_graph,
    empty_sockets,
    extract_active_units,
    extract_shop_units,
)


class RecipeGraphTests(unittest.TestCase):
    def test_recipe_part_validation(self) -> None:
        with self.assertRaises(ValueError):
            RecipePart("bracer", 0)
        with self.assertRaises(ValueError):
            RecipePart("bracer", -2)
        with self.assertRaises(ValueError):
            RecipePart("bracer", True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            RecipePart("   ", 1)

    def test_cycle_detection_self_loop_2node_3node(self) -> None:
        # Self-loop A -> A
        with self.assertRaises(ValueError) as ctx_self:
            RecipeGraph(
                recipes=(
                    Recipe("r_self", "item_a", (RecipePart("item_a", 1),)),
                )
            )
        self.assertIn("item_a -> item_a", str(ctx_self.exception))

        # Self-loop via scroll
        with self.assertRaises(ValueError) as ctx_scroll:
            RecipeGraph(
                recipes=(
                    Recipe("r_scroll", "item_a", (RecipePart("item_b", 1),), scroll_id="item_a"),
                )
            )
        self.assertIn("item_a -> item_a", str(ctx_scroll.exception))

        # 2-node cycle A -> B -> A
        with self.assertRaises(ValueError) as ctx_2:
            RecipeGraph(
                recipes=(
                    Recipe("r_ab", "item_a", (RecipePart("item_b", 1),)),
                    Recipe("r_ba", "item_b", (RecipePart("item_a", 1),)),
                )
            )
        self.assertIn("item_a -> item_b -> item_a", str(ctx_2.exception))

        # 3-node cycle A -> B -> C -> A via add_recipe rolls back cleanly
        graph = RecipeGraph(
            recipes=(
                Recipe("r_ab", "item_a", (RecipePart("item_b", 1),)),
                Recipe("r_bc", "item_b", (RecipePart("item_c", 1),)),
            )
        )
        with self.assertRaises(ValueError) as ctx_3:
            graph.add_recipe(Recipe("r_ca", "item_c", (RecipePart("item_a", 1),)))
        self.assertIn("item_a -> item_b -> item_c -> item_a", str(ctx_3.exception))
        # Graph must remain valid and rolled back after rejected add_recipe
        self.assertEqual(len(graph.recipes), 2)
        self.assertEqual(graph.detect_cycles(), [])

    def test_multi_route_alternatives_select_craftable_and_cheaper(self) -> None:
        graph = default_recipe_graph()
        self.assertEqual(len(graph.routes_for("Spell Prism")), 2)
        self.assertEqual(len(graph.routes_for("法术棱镜")), 2)

        # Only kaya route is craftable (kaya in inventory, octarine missing)
        inv = [
            OwnedUnit("u1", "Quickening Charm"),
            OwnedUnit("u2", "Kaya"),
        ]
        offers = [
            ShopUnit("s1", "spell_prism_scroll", 1200),
        ]
        ev = graph.evaluate_target("spell_prism", inv, offers)
        self.assertEqual(ev.route_name, "kaya")
        self.assertTrue(ev.craftable_now)
        self.assertEqual(ev.known_gold_cost, 1200)
        self.assertEqual(ev.consumed_inventory_uids, ("u1", "u2"))
        self.assertEqual(ev.consumed_offer_slots, ("s1",))

        # Both routes craftable via shop -> choose cheaper route
        inv2 = [OwnedUnit("u1", "quickening_charm")]
        offers2 = [
            ShopUnit("s1", "octarine_core", 2400),
            ShopUnit("s2", "kaya", 900),
            ShopUnit("s3", "spell_prism_scroll", 1000),
        ]
        ev2 = graph.evaluate_target("Spell Prism", inv2, offers2)
        self.assertEqual(ev2.route_name, "kaya")
        self.assertTrue(ev2.craftable_now)
        self.assertEqual(ev2.known_gold_cost, 1900)

    def test_duplicate_component_quantities_2x_bracer(self) -> None:
        graph = default_recipe_graph()
        recipe = graph.routes_for("double_bracer")[0]

        # 2 distinct Bracer instances in inventory
        ev_owned = graph.evaluate_route(
            recipe,
            [OwnedUnit("b1", "Bracer"), OwnedUnit("b2", "bracer")],
            [],
        )
        self.assertTrue(ev_owned.craftable_now)
        self.assertEqual(ev_owned.known_gold_cost, 0)
        self.assertEqual(ev_owned.consumed_inventory_uids, ("b1", "b2"))
        self.assertEqual(ev_owned.missing_parts, ())

        # 1 in inventory + 2 in shop -> takes inventory + cheapest shop slot
        ev_mix = graph.evaluate_route(
            recipe,
            [OwnedUnit("b1", "bracer")],
            [ShopUnit("s1", "bracer", 500), ShopUnit("s2", "bracer", 350)],
        )
        self.assertTrue(ev_mix.craftable_now)
        self.assertEqual(ev_mix.known_gold_cost, 350)
        self.assertEqual(ev_mix.consumed_inventory_uids, ("b1",))
        self.assertEqual(ev_mix.consumed_offer_slots, ("s2",))

        # Only 1 in inventory and none in shop -> missing 1 Bracer
        ev_missing = graph.evaluate_route(recipe, [OwnedUnit("b1", "bracer")], [])
        self.assertFalse(ev_missing.craftable_now)
        self.assertEqual(ev_missing.missing_parts, (RecipePart("bracer", 1),))

    def test_zero_price_vs_unknown_price_vs_missing_scroll(self) -> None:
        graph = default_recipe_graph()
        ballista = graph.routes_for("Ballista")[0]
        inv = [
            OwnedUnit("u1", "Dragon Lance"),
            OwnedUnit("u2", "Enchanted Quiver"),
        ]

        # Zero-price scroll is craftable at 0 cost
        ev_zero = graph.evaluate_route(
            ballista, inv, [ShopUnit("s1", "ballista_scroll", 0)]
        )
        self.assertTrue(ev_zero.craftable_now)
        self.assertFalse(ev_zero.has_unknown_price)
        self.assertEqual(ev_zero.known_gold_cost, 0)
        self.assertEqual(ev_zero.missing_parts, ())
        self.assertEqual(ev_zero.consumed_offer_slots, ("s1",))

        # Unknown-price scroll sets has_unknown_price=True and craftable_now=False
        ev_unknown = graph.evaluate_route(
            ballista, inv, [ShopUnit("s2", "ballista_scroll", None)]
        )
        self.assertFalse(ev_unknown.craftable_now)
        self.assertTrue(ev_unknown.has_unknown_price)
        self.assertEqual(ev_unknown.known_gold_cost, 0)
        self.assertEqual(ev_unknown.missing_parts, ())
        self.assertEqual(ev_unknown.consumed_offer_slots, ("s2",))

        # Missing scroll reports true scroll gap in missing_parts
        ev_missing = graph.evaluate_route(ballista, inv, [])
        self.assertFalse(ev_missing.craftable_now)
        self.assertFalse(ev_missing.has_unknown_price)
        self.assertEqual(ev_missing.missing_parts, (RecipePart("ballista_scroll", 1),))
        self.assertTrue(any("卷轴" in n for n in ev_missing.notes))

        # Owned scroll in active inventory is craftable at 0 cost
        ev_owned_scroll = graph.evaluate_route(
            ballista, inv + [OwnedUnit("u3", "ballista_scroll")], []
        )
        self.assertTrue(ev_owned_scroll.craftable_now)
        self.assertEqual(ev_owned_scroll.known_gold_cost, 0)
        self.assertEqual(ev_owned_scroll.consumed_inventory_uids, ("u1", "u2", "u3"))

        # Priced shop offer is preferred over unknown-price shop offer for same scroll
        ev_prefer_priced = graph.evaluate_route(
            ballista,
            inv,
            [
                ShopUnit("s_unknown", "ballista_scroll", None),
                ShopUnit("s_priced", "ballista_scroll", 1800),
            ],
        )
        self.assertTrue(ev_prefer_priced.craftable_now)
        self.assertFalse(ev_prefer_priced.has_unknown_price)
        self.assertEqual(ev_prefer_priced.consumed_offer_slots, ("s_priced",))
        self.assertEqual(ev_prefer_priced.known_gold_cost, 1800)

    def test_shared_component_single_consumption_and_stash_exclusion(self) -> None:
        graph = default_recipe_graph()

        # Only ONE active Dragon Lance; a second Dragon Lance is STASHED (must NOT be counted!)
        inventory = [
            OwnedUnit("dl_main", "dragon_lance", location="main"),
            OwnedUnit("dl_stash", "dragon_lance", location="stash"),
            OwnedUnit("eq_1", "enchanted_quiver", location="main"),
            OwnedUnit("fs_1", "force_staff", location="backpack"),
        ]
        offers = [
            ShopUnit("s1", "ballista_scroll", 1800),
            ShopUnit("s2", "hurricane_pike_scroll", 1000),
        ]

        evals = graph.evaluate_joint_crafts(["Ballista", "Hurricane Pike"], inventory, offers)
        self.assertEqual(len(evals), 2)
        ballista_ev, pike_ev = evals

        # Priority 1 (Ballista) consumes the single active Dragon Lance and is craftable
        self.assertTrue(ballista_ev.craftable_now)
        self.assertIn("dl_main", ballista_ev.consumed_inventory_uids)
        self.assertNotIn("dl_stash", ballista_ev.consumed_inventory_uids)
        self.assertEqual(ballista_ev.known_gold_cost, 1800)

        # Priority 2 (Hurricane Pike) CANNOT reuse dl_main or consume stashed dl_stash
        self.assertFalse(pike_ev.craftable_now)
        self.assertNotIn("dl_main", pike_ev.consumed_inventory_uids)
        self.assertNotIn("dl_stash", pike_ev.consumed_inventory_uids)
        self.assertEqual(pike_ev.missing_parts, (RecipePart("dragon_lance", 1),))
        self.assertTrue(any("寄存" in n for n in pike_ev.notes))

        # Disjointness invariant across joint crafts
        self.assertTrue(
            set(ballista_ev.consumed_inventory_uids).isdisjoint(pike_ev.consumed_inventory_uids)
        )
        self.assertTrue(
            set(ballista_ev.consumed_offer_slots).isdisjoint(pike_ev.consumed_offer_slots)
        )

        # If a second active Dragon Lance exists (or is in shop), BOTH recipes become craftable
        offers_with_dl = offers + [ShopUnit("s3", "dragon_lance", 1100)]
        evals_both = graph.evaluate_joint_crafts(
            ["ballista", "hurricane_pike"], inventory, offers_with_dl
        )
        self.assertTrue(evals_both[0].craftable_now)
        self.assertTrue(evals_both[1].craftable_now)
        self.assertIn("s3", evals_both[1].consumed_offer_slots)
        self.assertEqual(evals_both[1].known_gold_cost, 2100)

    def test_duck_typed_domain_item_instance_and_offer(self) -> None:
        graph = default_recipe_graph()
        # Standard midway.domain.ItemInstance and Offer (plus duck-typed stash item)
        inv = [
            ItemInstance(uid="a", entity_id="enchanted_quiver"),
            ItemInstance(uid="b", entity_id="dragon_lance"),
            SimpleNamespace(uid="c", entity_id="dragon_lance", location="stash"),
        ]
        offers = [
            Offer(shop_revision=3, slot_id="s2", entity_id="ballista_scroll", price=1800),
        ]
        active = extract_active_units(inv)
        self.assertEqual([u.uid for u in active], ["a", "b"])
        shop = extract_shop_units(offers)
        self.assertEqual(shop[0].slot_id, "s2")
        self.assertEqual(shop[0].price, 1800)

        ev = graph.evaluate_target("弩炮", inv, offers)
        self.assertIsInstance(ev, CraftEvaluation)
        self.assertTrue(ev.craftable_now)
        self.assertEqual(ev.known_gold_cost, 1800)


class SocketAndCurseTests(unittest.TestCase):
    def test_socket_validation_and_cleansed_frees_slot(self) -> None:
        # Out-of-range slot_index rejected
        with self.assertRaises(ValueError):
            SocketedItem(
                uid="i1",
                entity_id="ballista",
                socket_capacity=1,
                augments=(SocketAugment(slot_index=1, augment_id="aug_a"),),
            )

        # Duplicate active slot_index rejected
        with self.assertRaises(ValueError):
            SocketedItem(
                uid="i1",
                entity_id="ballista",
                socket_capacity=2,
                augments=(
                    SocketAugment(slot_index=0, augment_id="aug_a"),
                    SocketAugment(slot_index=0, augment_id="aug_b"),
                ),
            )

        # Cleansed augment frees its slot
        item = SocketedItem(
            uid="i1",
            entity_id="ballista",
            socket_capacity=2,
            augments=(
                SocketAugment(slot_index=0, augment_id="eldritch_hex", eldritch=True, cleansed=True),
                SocketAugment(slot_index=1, augment_id="shrapnel_cd", rarity="rare", skill_target="shrapnel"),
            ),
        )
        self.assertEqual(empty_sockets(item), 1)
        ok, msg = can_socket(item, require_skill="take_aim")
        self.assertTrue(ok)
        self.assertIn("take_aim", msg)

    def test_can_socket_rejects_full_and_stashed(self) -> None:
        full_item = SocketedItem(
            uid="full_1",
            entity_id="dragon_lance",
            location="main",
            socket_capacity=2,
            augments=(
                SocketAugment(0, "aug_1", rarity="common"),
                SocketAugment(1, "aug_2", rarity="epic"),
            ),
        )
        ok_full, msg_full = can_socket(full_item)
        self.assertFalse(ok_full)
        self.assertEqual(msg_full, "目标装备已满孔，不建议直接镶嵌，请先查替代载体或拆解")

        stashed_item = SocketedItem(
            uid="stash_1",
            entity_id="dragon_lance",
            location="stash",
            socket_capacity=2,
            augments=(),
        )
        ok_stash, msg_stash = can_socket(stashed_item)
        self.assertFalse(ok_stash)
        self.assertEqual(msg_stash, "寄存中装备不可直接镶嵌")

        # Duck-typed minimal ItemInstance (socket_capacity defaults to 0 -> full)
        plain_domain_item = ItemInstance(uid="plain_1", entity_id="bracer")
        ok_plain, _ = can_socket(plain_domain_item)  # type: ignore[arg-type]
        self.assertFalse(ok_plain)

    def test_analyze_dismantle_separates_destroyed_recoverable_and_eldritch(self) -> None:
        good_aug = SocketAugment(0, "headshot_proc", rarity="epic", skill_target="headshot")
        eldritch_aug = SocketAugment(1, "eldritch_bleed", rarity="cursed", eldritch=True)
        old_cleansed = SocketAugment(2, "old_hex", rarity="cursed", eldritch=True, cleansed=True)
        item = SocketedItem(
            uid="u_dl",
            entity_id="dragon_lance",
            location="main",
            socket_capacity=3,
            augments=(good_aug, eldritch_aug, old_cleansed),
        )

        report = analyze_dismantle(item)
        self.assertIsInstance(report, DismantleReport)
        self.assertEqual(report.destroyed_uid, "u_dl")
        self.assertEqual(report.destroyed_entity_id, "dragon_lance")
        self.assertEqual(report.recoverable_augments, (good_aug,))
        self.assertEqual(report.lost_augments, (eldritch_aug,))
        self.assertIn("dragon_lance", report.warning)
        self.assertIn("headshot_proc", report.warning)
        self.assertIn("eldritch_bleed", report.warning)

    def test_frog_slot_rule_r11_to_r13_regression(self) -> None:
        # R11: 1 empty socket left, frog NOT used -> MUST remind to reserve slot
        one_slot_item = SocketedItem(
            uid="item_1",
            entity_id="ballista",
            location="main",
            socket_capacity=2,
            augments=(SocketAugment(0, "aug_1"),),
        )
        r11 = assess_sockets_and_curses(
            room=11,
            items=[one_slot_item],
            frog_used=False,
        )
        self.assertTrue(r11.can_direct_socket["item_1"])
        self.assertTrue(r11.remind_reserve_slot_for_frog)
        self.assertIsNotNone(r11.frog_message)
        self.assertIn("超绝蛙", r11.frog_message or "")

        # R12: frog used (filling the last slot) -> no reminder, full socket rejected
        full_item = SocketedItem(
            uid="item_1",
            entity_id="ballista",
            location="main",
            socket_capacity=2,
            augments=(
                SocketAugment(0, "aug_1"),
                SocketAugment(1, "frog_transcend", rarity="legendary"),
            ),
        )
        r12 = assess_sockets_and_curses(
            room=12,
            items=[full_item],
            frog_used=True,
        )
        self.assertFalse(r12.can_direct_socket["item_1"])
        self.assertFalse(r12.remind_reserve_slot_for_frog)
        self.assertIsNone(r12.frog_message)

        # R13: frog already used in R12 -> MUST NOT remind to reserve a slot
        r13 = assess_sockets_and_curses(
            room=13,
            items=[full_item],
            frog_used=True,
        )
        self.assertFalse(r13.can_direct_socket["item_1"])
        self.assertFalse(r13.remind_reserve_slot_for_frog)
        self.assertIsNone(r13.frog_message)
        self.assertTrue(any("已满孔" in w for w in r13.warnings))

    def test_r13_discounted_life_backpack_eldritch_and_clockwerk_curse_separate(self) -> None:
        backpack_cursed = SocketedItem(
            uid="bp_1",
            entity_id="ghost_scepter",
            location="backpack",
            socket_capacity=1,
            augments=(
                SocketAugment(0, "eldritch_drain", rarity="cursed", eldritch=True, cleansed=False),
            ),
        )
        main_item = SocketedItem(
            uid="m_1",
            entity_id="ballista",
            location="main",
            socket_capacity=2,
            augments=(SocketAugment(0, "aug_good"),),
        )
        clockwerk_curse = CurseStatus(
            curse_id="clockwerk_curse",
            name="发条诅咒",
            location="hero",
            severity="critical",
            cleansable=True,
        )

        summary = assess_sockets_and_curses(
            room=13,
            items=[main_item, backpack_cursed],
            frog_used=True,
            curses=[clockwerk_curse],
            missing_life=True,
            life_price=600,
            life_discounted=True,
            cleanse_price=400,
        )

        # Direct socket states
        self.assertTrue(summary.can_direct_socket["m_1"])
        self.assertFalse(summary.can_direct_socket["bp_1"])

        # Frog already used -> no frog reminder
        self.assertFalse(summary.remind_reserve_slot_for_frog)
        self.assertIsNone(summary.frog_message)

        # Life action handled separately and explicitly forbids re-discounting
        self.assertIsNotNone(summary.life_action)
        self.assertIn("600", summary.life_action or "")
        self.assertIn("禁止再次套用折扣", summary.life_action or "")

        # Curse actions separately cover BOTH backpack eldritch AND Clockwerk curse
        self.assertEqual(len(summary.curse_actions), 2)
        self.assertTrue(any("背包邪异" in a and "eldritch_drain" in a for a in summary.curse_actions))
        self.assertTrue(any("发条诅咒" in a and "400" in a for a in summary.curse_actions))

        # Warning explicitly reminds not to conflate life purchase with curse cleansing
        self.assertTrue(any("分开列示补命与净化" in w for w in summary.warnings))

        # Cleansed backpack eldritch augment should no longer generate a backpack curse action
        backpack_cleansed = SocketedItem(
            uid="bp_1",
            entity_id="ghost_scepter",
            location="backpack",
            socket_capacity=1,
            augments=(
                SocketAugment(0, "eldritch_drain", rarity="cursed", eldritch=True, cleansed=True),
            ),
        )
        summary_after_cleanse = assess_sockets_and_curses(
            room=13,
            items=[main_item, backpack_cleansed],
            frog_used=True,
            curses=[clockwerk_curse],
            missing_life=True,
            life_price=None,
        )
        self.assertEqual(len(summary_after_cleanse.curse_actions), 1)
        self.assertIn("发条诅咒", summary_after_cleanse.curse_actions[0])
        self.assertIn("未知", summary_after_cleanse.life_action or "")


if __name__ == "__main__":
    unittest.main()
