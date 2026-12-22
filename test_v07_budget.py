"""Unit and integration tests for v0.7 T20 & T21 budget enumerator & rationale."""

from __future__ import annotations

import subprocess
import sys
import unittest

from midway.domain import ItemInstance
from midway.engine.budget import (
    ActionPlan,
    ActionStep,
    BudgetContext,
    BudgetDecision,
    BudgetOffer,
    ReserveRequirement,
    effective_price,
    format_gold,
    plan_budget,
)
from midway.engine.recipes import OwnedUnit, default_recipe_graph
from midway.engine.sockets import (
    CurseStatus,
    SocketAugment,
    SocketedItem,
    assess_sockets_and_curses,
)
from midway.state import (
    AdviceShown,
    GoldUpdated,
    HeroLocked,
    ItemBought,
    ItemStashed,
    LivesUpdated,
    OfferSeen,
    RoomChanged,
    RunSession,
    active_inventory,
    make_initial_state,
)
from midway.domain import Advice, Offer


def _all_plans(decision: BudgetDecision) -> tuple[ActionPlan, ...]:
    return (decision.primary, *decision.alternatives)


def _all_step_kinds(decision: BudgetDecision) -> set[str]:
    return {step.kind for plan in _all_plans(decision) for step in plan.steps}


class BudgetHelpersTests(unittest.TestCase):
    def test_format_gold_and_effective_price(self) -> None:
        self.assertEqual(format_gold(0), "0")
        self.assertEqual(format_gold(100), "100")
        self.assertEqual(format_gold(1100), "1,100")
        self.assertEqual(format_gold(2640), "2,640")

        self.assertIsNone(effective_price(None, 0.25, False))
        self.assertEqual(effective_price(800, 0.25, False), 600)
        self.assertEqual(effective_price(600, 0.25, True), 600)
        self.assertEqual(effective_price(800, 0.0, False), 800)

        with self.assertRaises(ValueError):
            effective_price(-10, 0.1, False)
        with self.assertRaises(ValueError):
            effective_price(True, 0.1, False)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            effective_price(100, 1.5, False)

    def test_context_validation_rejects_duplicate_slots_and_bad_types(self) -> None:
        with self.assertRaises(ValueError):
            BudgetContext(
                room=13,
                gold=1900,
                offers=(
                    BudgetOffer("s1", "bracer", 500),
                    BudgetOffer("s1", "bracer", 400),
                ),
            )
        with self.assertRaises(ValueError):
            BudgetContext(room=13, gold=-1)
        with self.assertRaises(ValueError):
            BudgetContext(room=13, gold=True)  # type: ignore[arg-type]


class R13AndTwoStepBudgetTests(unittest.TestCase):
    def test_r13_1900g_missing_life_exact_fixture(self) -> None:
        inventory = (
            ItemInstance("a", "enchanted_quiver"),
            ItemInstance("b", "dragon_lance"),
        )
        ctx = BudgetContext(
            room=13,
            gold=1900,
            free_slots=2,
            reserves=(
                ReserveRequirement(
                    kind="buy_life",
                    label="先补一命",
                    cost=800,
                    mandatory=True,
                ),
            ),
            offers=(
                BudgetOffer(
                    slot_id="s2",
                    entity_id="ballista_scroll",
                    price=1800,
                    priority=10.0,
                    is_target_scroll=True,
                    craft_target="ballista",
                ),
            ),
            refresh_cost=75,
            owned_inventory=inventory,
        )
        decision = plan_budget(ctx)

        self.assertEqual(decision.primary.summary, "先补一命，余 1,100 金，卷轴还差 700 金")
        self.assertEqual(decision.primary.total_cost, 800)
        self.assertEqual(decision.primary.remaining_gold, 1100)
        self.assertEqual(decision.primary.shortfall, 700)
        self.assertEqual(decision.primary.steps[0].kind, "buy_life")
        self.assertEqual(decision.primary.steps[0].balance_after, 1100)
        self.assertEqual(decision.shortfalls["ballista_scroll"], 700)
        self.assertEqual(decision.discretionary_gold, -700)
        self.assertNotIn("refresh", _all_step_kinds(decision))
        self.assertTrue(decision.do_not_sum_balances)
        # Never mutate caller state or deduct gold.
        self.assertEqual(ctx.gold, 1900)

        # Also verify identical outcome using RecipeGraph without explicit flags on offer.
        ctx_minimal = BudgetContext(
            room=13,
            gold=1900,
            reserves=(ReserveRequirement("buy_life", "先补一命", 800, mandatory=True),),
            offers=(BudgetOffer("s2", "ballista_scroll", 1800),),
            owned_inventory=inventory,
        )
        decision_graph = plan_budget(ctx_minimal, recipe_graph=default_recipe_graph())
        self.assertEqual(decision_graph.primary.summary, "先补一命，余 1,100 金，卷轴还差 700 金")
        self.assertEqual(decision_graph.primary.remaining_gold, 1100)
        self.assertEqual(decision_graph.primary.shortfall, 700)

    def test_r13_1900g_full_lives_craft_ballista(self) -> None:
        inventory = (
            ItemInstance("a", "enchanted_quiver"),
            ItemInstance("b", "dragon_lance"),
        )
        ctx = BudgetContext(
            room=13,
            gold=1900,
            free_slots=1,
            reserves=(),
            offers=(BudgetOffer("s2", "ballista_scroll", 1800),),
            owned_inventory=inventory,
        )
        for graph in (None, default_recipe_graph()):
            decision = plan_budget(ctx, recipe_graph=graph)
            self.assertEqual(decision.primary.summary, "可合弩炮，余 100 金")
            self.assertEqual(decision.primary.total_cost, 1800)
            self.assertEqual(decision.primary.remaining_gold, 100)
            self.assertEqual(decision.primary.steps[0].kind, "craft")
            self.assertEqual(decision.primary.steps[0].target_id, "ballista")
            self.assertEqual(ctx.gold, 1900)

    def test_two_step_budget_2640g_example(self) -> None:
        ctx = BudgetContext(
            room=13,
            gold=2640,
            free_slots=2,
            reserves=(
                ReserveRequirement(
                    kind="buy_life",
                    label="先补一命",
                    cost=800,
                    mandatory=True,
                ),
            ),
            offers=(
                BudgetOffer(
                    slot_id="s2",
                    entity_id="ballista_scroll",
                    price=1800,
                    priority=10.0,
                    is_target_scroll=True,
                    craft_target="ballista",
                    can_pin=True,
                    pinned=False,
                ),
            ),
            refresh_cost=75,
            pin_cost=0,
            owned_inventory=(
                ItemInstance("a", "enchanted_quiver"),
                ItemInstance("b", "dragon_lance"),
            ),
        )
        decision = plan_budget(ctx, recipe_graph=default_recipe_graph())

        # Discretionary gold is 2640 - 800 - 1800 = 40 < refresh_cost (75).
        self.assertEqual(decision.discretionary_gold, 40)
        self.assertNotIn("refresh", _all_step_kinds(decision))
        self.assertEqual(decision.shortfalls.get("refresh"), 35)
        self.assertTrue(any("禁止付费刷新" in r for r in decision.blocked_reasons))

        # Primary vs secondary directly compares immediate buy/craft vs pin.
        self.assertEqual([s.kind for s in decision.primary.steps], ["buy_life", "craft"])
        self.assertEqual(decision.primary.total_cost, 2600)
        self.assertEqual(decision.primary.remaining_gold, 40)

        self.assertIsNotNone(decision.secondary)
        assert decision.secondary is not None
        self.assertEqual([s.kind for s in decision.secondary.steps], ["buy_life", "pin"])
        self.assertEqual(decision.secondary.total_cost, 800)
        self.assertEqual(decision.secondary.remaining_gold, 1840)

        # Concrete recompute triggers required by §4.
        for trigger in ("货架刷新", "目标商品消失", "出现免费刷新", "完成买命或余额变动"):
            self.assertIn(trigger, decision.recompute_triggers)
        self.assertTrue(all(p.stops_before_rng for p in _all_plans(decision)))
        self.assertEqual(ctx.gold, 2640)

    def test_free_refresh_allowed_and_stops_before_rng(self) -> None:
        ctx_free = BudgetContext(
            room=13,
            gold=2640,
            reserves=(ReserveRequirement("buy_life", "先补一命", 800, mandatory=True),),
            offers=(BudgetOffer("s2", "ballista_scroll", 1800, is_target_scroll=True),),
            refresh_cost=0,
        )
        decision_free = plan_budget(ctx_free)
        refresh_plans = [
            p for p in _all_plans(decision_free) if any(s.kind == "refresh" for s in p.steps)
        ]
        self.assertEqual(len(refresh_plans), 1)
        self.assertEqual(refresh_plans[0].steps[-1].kind, "refresh")
        self.assertEqual(refresh_plans[0].steps[-1].cost, 0)
        self.assertTrue(refresh_plans[0].stops_before_rng)

        # Paid refresh IS allowed when discretionary_gold >= refresh_cost.
        ctx_paid_ok = BudgetContext(
            room=10,
            gold=2700,
            reserves=(ReserveRequirement("buy_life", "先补一命", 800, mandatory=True),),
            offers=(BudgetOffer("s2", "ballista_scroll", 1800, is_target_scroll=True),),
            refresh_cost=75,
        )
        decision_paid = plan_budget(ctx_paid_ok)
        self.assertEqual(decision_paid.discretionary_gold, 100)
        paid_refresh_plans = [
            p for p in _all_plans(decision_paid) if any(s.kind == "refresh" for s in p.steps)
        ]
        self.assertEqual(len(paid_refresh_plans), 1)
        self.assertEqual(paid_refresh_plans[0].steps[-1].kind, "refresh")
        self.assertEqual(paid_refresh_plans[0].steps[-1].cost, 75)
        self.assertTrue(paid_refresh_plans[0].stops_before_rng)


class DoubleBuySlotsDiscountAndUnknownTests(unittest.TestCase):
    def test_double_buy_cumulative_gold_and_slot_simulation(self) -> None:
        offers = (
            BudgetOffer("s1", "item_alpha", 1000, priority=3.0),
            BudgetOffer("s2", "item_beta", 1000, priority=2.0),
        )

        # 1) 1,500G: each individually affordable, NOT simultaneously affordable.
        dec_gold = plan_budget(BudgetContext(room=6, gold=1500, free_slots=4, offers=offers))
        self.assertTrue(dec_gold.do_not_sum_balances)
        buy_two_plans = [p for p in _all_plans(dec_gold) if p.plan_id.startswith("buy_two_")]
        self.assertEqual(buy_two_plans, [])
        single_buys = [p for p in _all_plans(dec_gold) if p.plan_id.startswith("buy_s")]
        self.assertEqual(len(single_buys), 2)
        self.assertTrue(any("不可同时购买" in r for r in dec_gold.blocked_reasons))

        # 2) 2,100G with free_slots=1: gold suffices, but cumulative slots reject buy_two.
        dec_slots = plan_budget(BudgetContext(room=6, gold=2100, free_slots=1, offers=offers))
        self.assertEqual([p for p in _all_plans(dec_slots) if p.plan_id.startswith("buy_two_")], [])
        self.assertTrue(any("空位不足" in r for r in dec_slots.blocked_reasons))
        self.assertIn("背包空位变化", dec_slots.recompute_triggers)

        # 3) 2,100G with free_slots=2: buy_two succeeds with sequential balances & slots.
        dec_ok = plan_budget(BudgetContext(room=6, gold=2100, free_slots=2, offers=offers))
        self.assertTrue(dec_ok.primary.plan_id.startswith("buy_two_"))
        self.assertEqual(len(dec_ok.primary.steps), 2)
        self.assertEqual(dec_ok.primary.steps[0].balance_after, 1100)
        self.assertEqual(dec_ok.primary.steps[1].balance_after, 100)
        self.assertEqual(dec_ok.primary.total_cost, 2000)
        self.assertEqual(dec_ok.primary.remaining_gold, 100)
        self.assertEqual(dec_ok.primary.remaining_slots, 0)

    def test_already_discounted_never_double_discounted(self) -> None:
        ctx = BudgetContext(
            room=13,
            gold=2000,
            discount_rate=0.25,
            reserves=(
                ReserveRequirement(
                    kind="buy_life",
                    label="先补一命",
                    cost=600,
                    already_discounted=True,
                    mandatory=True,
                ),
            ),
            offers=(
                BudgetOffer(
                    slot_id="s1",
                    entity_id="discounted_scroll",
                    price=1000,
                    priority=5.0,
                    already_discounted=True,
                ),
                BudgetOffer(
                    slot_id="s2",
                    entity_id="regular_item",
                    price=1000,
                    priority=1.0,
                    already_discounted=False,
                ),
            ),
        )
        decision = plan_budget(ctx)

        # Buy life stays 600 (NOT 450); s1 stays 1000 (NOT 750); s2 discounts once to 750.
        buy_s1 = next(p for p in _all_plans(decision) if p.plan_id == "buy_s1")
        self.assertEqual(buy_s1.steps[0].cost, 600)
        self.assertEqual(buy_s1.steps[1].cost, 1000)
        self.assertEqual(buy_s1.total_cost, 1600)
        self.assertEqual(buy_s1.remaining_gold, 400)

        buy_s2 = next(p for p in _all_plans(decision) if p.plan_id == "buy_s2")
        self.assertEqual(buy_s2.steps[0].cost, 600)
        self.assertEqual(buy_s2.steps[1].cost, 750)
        self.assertEqual(buy_s2.total_cost, 1350)
        self.assertEqual(buy_s2.remaining_gold, 650)

        self.assertTrue(any("禁止重复折算" in r for r in decision.blocked_reasons))

    def test_unknown_gold_reserve_offer_and_refresh_halt_concrete_spend(self) -> None:
        # 1) Unknown gold halts all concrete spend plans.
        dec_no_gold = plan_budget(
            BudgetContext(
                room=13,
                gold=None,
                reserves=(ReserveRequirement("buy_life", "先补一命", 800, mandatory=True),),
                offers=(BudgetOffer("s1", "ballista_scroll", 1800, is_target_scroll=True),),
                refresh_cost=75,
            )
        )
        self.assertEqual(dec_no_gold.primary.steps[0].kind, "skip")
        self.assertIsNone(dec_no_gold.primary.total_cost)
        self.assertIsNone(dec_no_gold.primary.remaining_gold)
        self.assertIsNone(dec_no_gold.discretionary_gold)
        self.assertIsNone(dec_no_gold.secondary)
        self.assertEqual(dec_no_gold.alternatives, ())
        self.assertIn("未知价格确认后", dec_no_gold.recompute_triggers)

        # 2) Unknown mandatory reserve cost halts concrete spend plans.
        dec_no_reserve = plan_budget(
            BudgetContext(
                room=13,
                gold=1900,
                reserves=(ReserveRequirement("buy_life", "先补一命", None, mandatory=True),),
                offers=(BudgetOffer("s1", "ballista_scroll", 1800),),
            )
        )
        self.assertEqual(dec_no_reserve.primary.steps[0].kind, "skip")
        self.assertIsNone(dec_no_reserve.primary.total_cost)
        self.assertIsNone(dec_no_reserve.discretionary_gold)
        self.assertIn("未知价格确认后", dec_no_reserve.recompute_triggers)

        # 3) Unknown offer price & unknown refresh cost exclude those from concrete spend.
        dec_no_price = plan_budget(
            BudgetContext(
                room=6,
                gold=2000,
                offers=(
                    BudgetOffer("s1", "mystery_item", None, priority=10.0),
                    BudgetOffer("s2", "known_item", 600, priority=2.0),
                ),
                refresh_cost=None,
            )
        )
        self.assertNotIn("refresh", _all_step_kinds(dec_no_price))
        self.assertFalse(
            any(
                s.slot_id == "s1" and s.kind in {"buy", "craft"}
                for p in _all_plans(dec_no_price)
                for s in p.steps
            )
        )
        self.assertTrue(
            any("价格未知，暂不给出具体金额购买建议" in r for r in dec_no_price.blocked_reasons)
        )
        self.assertIn("未知价格确认后", dec_no_price.recompute_triggers)
        self.assertEqual(dec_no_price.primary.plan_id, "buy_s2")

    def test_insufficient_gold_for_mandatory_reserve_blocks_optional_spending(self) -> None:
        ctx = BudgetContext(
            room=13,
            gold=500,
            reserves=(ReserveRequirement("buy_life", "先补一命", 800, mandatory=True),),
            offers=(BudgetOffer("s1", "cheap_item", 300, priority=5.0, can_pin=True),),
            refresh_cost=75,
            pin_cost=0,
        )
        decision = plan_budget(ctx)
        self.assertEqual(decision.primary.plan_id, "hold_for_reserve")
        self.assertEqual(decision.primary.shortfall, 300)
        self.assertEqual(decision.shortfalls["buy_life"], 300)
        self.assertNotIn("buy", _all_step_kinds(decision))
        self.assertNotIn("refresh", _all_step_kinds(decision))
        # Zero-cost pin is still available as a secondary option.
        self.assertIsNotNone(decision.secondary)
        assert decision.secondary is not None
        self.assertEqual(decision.secondary.steps[0].kind, "pin")


class V07CrossTrackIntegrationTests(unittest.TestCase):
    def test_recipe_graph_shared_component_single_consumption_and_stash(self) -> None:
        graph = default_recipe_graph()
        offers = (
            BudgetOffer(
                slot_id="s1",
                entity_id="ballista_scroll",
                price=1000,
                priority=5.0,
                craft_target="ballista",
            ),
            BudgetOffer(
                slot_id="s2",
                entity_id="hurricane_pike_scroll",
                price=1000,
                priority=4.0,
                craft_target="hurricane_pike",
            ),
        )

        # Single Dragon Lance in inventory -> individually craftable, NEVER jointly craftable.
        inv_one_lance = (
            OwnedUnit("u1", "dragon_lance", "main"),
            OwnedUnit("u2", "enchanted_quiver", "main"),
            OwnedUnit("u3", "force_staff", "main"),
        )
        dec_one = plan_budget(
            BudgetContext(room=10, gold=2500, free_slots=2, offers=offers, owned_inventory=inv_one_lance),
            recipe_graph=graph,
        )
        plan_ids_one = {p.plan_id for p in _all_plans(dec_one)}
        self.assertIn("craft_ballista", plan_ids_one)
        self.assertIn("craft_hurricane_pike", plan_ids_one)
        self.assertFalse(any(pid.startswith("buy_two_") for pid in plan_ids_one))
        self.assertTrue(any("共享组件仅可消耗一次" in r for r in dec_one.blocked_reasons))

        # Two Dragon Lances in inventory -> joint two-craft plan IS allowed!
        inv_two_lances = (
            *inv_one_lance,
            OwnedUnit("u4", "dragon_lance", "main"),
        )
        dec_two = plan_budget(
            BudgetContext(room=10, gold=2500, free_slots=2, offers=offers, owned_inventory=inv_two_lances),
            recipe_graph=graph,
        )
        self.assertEqual(dec_two.primary.plan_id, "buy_two_s1_s2")
        self.assertEqual([s.kind for s in dec_two.primary.steps], ["craft", "craft"])
        self.assertEqual(dec_two.primary.total_cost, 2000)
        self.assertEqual(dec_two.primary.remaining_gold, 500)

        # Stashed Dragon Lance MUST NOT count as available for crafting.
        inv_stashed = (
            ItemInstance("u1", "dragon_lance", location="stash", due_room=10),
            ItemInstance("u2", "enchanted_quiver", location="main"),
        )
        dec_stashed = plan_budget(
            BudgetContext(
                room=10,
                gold=1900,
                offers=(BudgetOffer("s2", "ballista_scroll", 1800),),
                owned_inventory=inv_stashed,
            ),
            recipe_graph=graph,
        )
        self.assertNotIn("craft", _all_step_kinds(dec_stashed))

    def test_buy_two_no_phantom_third_slot_and_no_partial_multi_slot_craft(self) -> None:
        graph = default_recipe_graph()

        # Regression 1: 3rd shop slot s3=dragon_lance(1100) MUST NOT be silently consumed
        # to validate buy_two_s1_s2 at total_cost=2000 when inventory has only 1 dragon_lance.
        inv_one_lance = (
            OwnedUnit("u1", "dragon_lance", "main"),
            OwnedUnit("u2", "enchanted_quiver", "main"),
            OwnedUnit("u3", "force_staff", "main"),
        )
        offers_with_s3 = (
            BudgetOffer("s1", "ballista_scroll", 1000, priority=5.0, craft_target="ballista"),
            BudgetOffer("s2", "hurricane_pike_scroll", 1000, priority=4.0, craft_target="hurricane_pike"),
            BudgetOffer("s3", "dragon_lance", 1100, priority=1.0),
        )
        dec_phantom = plan_budget(
            BudgetContext(
                room=10,
                gold=3500,
                free_slots=3,
                offers=offers_with_s3,
                owned_inventory=inv_one_lance,
            ),
            recipe_graph=graph,
        )
        plan_ids = {p.plan_id for p in _all_plans(dec_phantom)}
        self.assertNotIn("buy_two_s1_s2", plan_ids)
        self.assertTrue(any("共享组件仅可消耗一次" in r for r in dec_phantom.blocked_reasons))

        # Regression 2: multi-slot craft (double_bracer needing s1+s2) MUST NOT be emitted as a
        # single-slot craft step inside buy_two_s1_s3 with only one bracer (500G).
        offers_multi_slot = (
            BudgetOffer("s1", "bracer", 500, priority=2.0),
            BudgetOffer("s2", "bracer", 500, priority=2.0),
            BudgetOffer("s3", "force_staff", 1000, priority=3.0),
        )
        dec_multi = plan_budget(
            BudgetContext(
                room=6,
                gold=2500,
                free_slots=3,
                offers=offers_multi_slot,
                owned_inventory=(),
            ),
            recipe_graph=graph,
        )
        plan_s1_s3 = next(p for p in _all_plans(dec_multi) if p.plan_id == "buy_two_s1_s3")
        self.assertEqual([s.kind for s in plan_s1_s3.steps], ["buy", "buy"])
        self.assertEqual([s.target_id for s in plan_s1_s3.steps], ["bracer", "force_staff"])
        self.assertEqual(plan_s1_s3.total_cost, 1500)
        # Full two-slot craft_double_bracer still exists separately at 1000G.
        craft_db = next(p for p in _all_plans(dec_multi) if p.plan_id == "craft_double_bracer")
        self.assertEqual(craft_db.total_cost, 1000)
        self.assertEqual(craft_db.steps[0].slot_id, "s1,s2")

    def test_r13_discounted_life_plus_eldritch_and_clockwerk_cleanse_separation(self) -> None:
        # Cross-check with sockets assessment for R13 combined scenario.
        items = (
            SocketedItem(
                uid="bp1",
                entity_id="bracer",
                location="backpack",
                socket_capacity=1,
                augments=(SocketAugment(0, "eldritch_rot", eldritch=True, cleansed=False),),
            ),
        )
        curses = (
            CurseStatus(curse_id="clockwerk_curse", name="发条诅咒", location="hero"),
        )
        sock_summary = assess_sockets_and_curses(
            room=13,
            items=items,
            frog_used=True,
            curses=curses,
            missing_life=True,
            life_price=600,
            life_discounted=True,
            cleanse_price=300,
        )
        self.assertFalse(sock_summary.remind_reserve_slot_for_frog)
        self.assertIsNotNone(sock_summary.life_action)
        self.assertGreaterEqual(len(sock_summary.curse_actions), 2)

        # Feed separate ReserveRequirements into budget enumerator with global discount_rate=0.20.
        ctx = BudgetContext(
            room=13,
            gold=1500,
            discount_rate=0.20,
            reserves=(
                ReserveRequirement("buy_life", "先补一命", 600, already_discounted=True, mandatory=True),
                ReserveRequirement("cleanse", "净化背包邪异", 300, already_discounted=False, mandatory=True),
                ReserveRequirement("cleanse", "解除发条诅咒", 250, already_discounted=False, mandatory=True),
            ),
        )
        dec = plan_budget(ctx)

        # Primary executes all 3 mandatory steps sequentially with exact per-step costs & balances.
        self.assertEqual(dec.primary.plan_id, "mandatory_reserves")
        self.assertEqual([s.kind for s in dec.primary.steps], ["buy_life", "cleanse", "cleanse"])
        self.assertEqual(dec.primary.steps[0].cost, 600)  # already discounted -> NOT 480!
        self.assertEqual(dec.primary.steps[0].balance_after, 900)
        self.assertEqual(dec.primary.steps[1].cost, 240)  # 300 * 0.8
        self.assertEqual(dec.primary.steps[1].balance_after, 660)
        self.assertEqual(dec.primary.steps[2].cost, 200)  # 250 * 0.8
        self.assertEqual(dec.primary.steps[2].balance_after, 460)
        self.assertEqual(dec.primary.total_cost, 1040)
        self.assertEqual(dec.primary.remaining_gold, 460)

        # Separate single-step views are also available in alternatives.
        alt_ids = {p.plan_id for p in dec.alternatives}
        self.assertIn("separate_reserve_0_buy_life", alt_ids)
        self.assertIn("separate_reserve_1_cleanse", alt_ids)
        self.assertIn("separate_reserve_2_cleanse", alt_ids)
        self.assertIn("完成净化或状态变更", dec.recompute_triggers)

        # Partial gold case: 750G covers discounted life (600G) and reports exact 150G cleanse shortfall.
        dec_partial = plan_budget(
            BudgetContext(
                room=13,
                gold=750,
                reserves=(
                    ReserveRequirement("buy_life", "先补一命", 600, already_discounted=True, mandatory=True),
                    ReserveRequirement("cleanse", "净化背包邪异", 300, mandatory=True),
                ),
            )
        )
        self.assertEqual(dec_partial.primary.plan_id, "partial_mandatory_reserves")
        self.assertEqual(dec_partial.primary.steps[0].kind, "buy_life")
        self.assertEqual(dec_partial.primary.remaining_gold, 150)
        self.assertEqual(dec_partial.primary.shortfall, 150)
        self.assertEqual(dec_partial.shortfalls["cleanse"], 150)

    def test_integration_with_run_session_and_zero_price_scroll(self) -> None:
        session = RunSession(make_initial_state("r-budget-int"))
        session.apply(
            HeroLocked(
                hero="sniper",
                event_id="e1",
                run_id="r-budget-int",
                dedup_key="k1",
                frame_id=1,
                shop_revision=0,
                timestamp_ms=100,
                source="manual",
            )
        )
        session.apply(
            RoomChanged(
                room=13,
                scene="shop",
                event_id="e2",
                run_id="r-budget-int",
                dedup_key="k2",
                frame_id=2,
                shop_revision=1,
                timestamp_ms=200,
                source="manual",
            )
        )
        session.apply(
            GoldUpdated(
                gold=1900,
                event_id="e3",
                run_id="r-budget-int",
                dedup_key="k3",
                frame_id=3,
                shop_revision=1,
                timestamp_ms=300,
                source="manual",
            )
        )
        session.apply(
            LivesUpdated(
                lives=3,
                cap=3,
                life_price=800,
                event_id="e4",
                run_id="r-budget-int",
                dedup_key="k4",
                frame_id=4,
                shop_revision=1,
                timestamp_ms=400,
                source="manual",
            )
        )
        session.apply(
            ItemBought(
                uid="u1",
                entity_id="enchanted_quiver",
                slot_id=None,
                paid_price=0,
                event_id="e5",
                run_id="r-budget-int",
                dedup_key="k5",
                frame_id=5,
                shop_revision=1,
                timestamp_ms=500,
                source="manual",
            )
        )
        session.apply(
            ItemBought(
                uid="u2",
                entity_id="dragon_lance",
                slot_id=None,
                paid_price=0,
                event_id="e6",
                run_id="r-budget-int",
                dedup_key="k6",
                frame_id=6,
                shop_revision=1,
                timestamp_ms=600,
                source="manual",
            )
        )
        session.apply(
            OfferSeen(
                offers=(Offer(2, "s2", "ballista_scroll", 0),),
                event_id="e7",
                run_id="r-budget-int",
                dedup_key="k7",
                frame_id=7,
                shop_revision=2,
                timestamp_ms=700,
                source="vision",
            )
        )
        state = session.state
        ctx = BudgetContext(
            room=state.room,
            gold=state.gold,
            offers=tuple(BudgetOffer(o.slot_id, o.entity_id, o.price) for o in state.offers),
            owned_inventory=active_inventory(state),
        )
        dec = plan_budget(ctx, recipe_graph=default_recipe_graph())
        self.assertEqual(dec.primary.summary, "可合弩炮，余 1,900 金")
        self.assertEqual(dec.primary.total_cost, 0)
        self.assertEqual(dec.primary.remaining_gold, 1900)

        # Emitting AdviceShown into RunSession MUST NOT deduct gold.
        adv = Advice(
            run_id=state.run_id,
            revision=state.revision,
            shop_revision=state.shop_revision,
            scene=state.scene,
            action=dec.primary.summary,
            target_id=dec.primary.steps[0].target_id,
            cost=dec.primary.total_cost,
            balance=dec.primary.remaining_gold,
            reason=dec.primary.reason,
            expires_ms=999999,
        )
        session.apply(
            AdviceShown(
                advice=adv,
                event_id="e8",
                run_id="r-budget-int",
                dedup_key="k8",
                frame_id=8,
                shop_revision=2,
                timestamp_ms=800,
                source="manual",
            )
        )
        self.assertEqual(session.state.gold, 1900)

        # Stashing dragon_lance excludes it from active_inventory and disables crafting.
        session.apply(
            ItemStashed(
                uid="u2",
                due_room=10,
                event_id="e9",
                run_id="r-budget-int",
                dedup_key="k9",
                frame_id=9,
                shop_revision=2,
                timestamp_ms=900,
                source="manual",
            )
        )
        ctx_stashed = BudgetContext(
            room=session.state.room,
            gold=session.state.gold,
            offers=tuple(BudgetOffer(o.slot_id, o.entity_id, o.price) for o in session.state.offers),
            owned_inventory=active_inventory(session.state),
        )
        dec_stashed = plan_budget(ctx_stashed, recipe_graph=default_recipe_graph())
        self.assertNotIn("craft", _all_step_kinds(dec_stashed))

    def test_stdlib_only_isolation(self) -> None:
        code = (
            "import sys\n"
            "for mod in ('PySide6', 'av', 'winrt', 'cv2', 'numpy', 'PIL', 'PyInstaller'):\n"
            "    sys.modules[mod] = None\n"
            "import midway.engine\n"
            "from midway.engine import budget\n"
            "assert hasattr(budget, 'plan_budget')\n"
            "print('BUDGET_STDLIB_OK')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("BUDGET_STDLIB_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
