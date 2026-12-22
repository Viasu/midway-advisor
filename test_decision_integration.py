import unittest

from engine import plan
from midway.compat import from_manual
from midway.decision import integrated_advice, integrated_decision
from sync_data import read


class IntegratedDecisionTests(unittest.TestCase):
    snapshot = read()

    def calculate(self, previous=None, **fields):
        data = dict(hero="sniper", room=6, gold=1900, offers={"Ballista": 1800}) | fields
        state = from_manual(data, "r", 1, "s", 1)
        result, context = integrated_decision(
            self.snapshot, data, state, plan(self.snapshot, data, run=state), previous
        )
        return result, context, integrated_advice(state, result, data, 30)

    def test_confirmed_capacity_controls_overlay_action(self):
        result, _, advice = self.calculate(free_slots=1)
        self.assertEqual(result["budget"]["primary"]["remaining_gold"], 100)
        self.assertEqual(advice.target_id, "s1")
        result, _, advice = self.calculate(free_slots=0)
        self.assertEqual(advice.action, "暂缓操作")
        self.assertIsNone(advice.target_id)
        result, _, advice = self.calculate()
        self.assertTrue(result["budget"]["conditional_slots"])
        self.assertEqual(advice.balance, 100)

    def test_explicit_npc_presence_and_unknown(self):
        result, _, _ = self.calculate()
        self.assertEqual(result["npcs"], [])
        result, _, _ = self.calculate(npc_observations={"bristleback_shop": {"present": False}})
        self.assertEqual(result["npcs"][0]["status"], "absent")

    def test_confirmed_distinct_shop_visits_and_lock(self):
        _, context, _ = self.calculate()
        # No miss is inferred merely from a partially typed form.
        self.assertEqual(context["shop_misses"], {6: None})
        first, context, _ = self.calculate(context, shop_complete=True)
        self.assertEqual(len(context["shop_misses"]), 1)
        second, context, _ = self.calculate(context, shop_complete=True)
        self.assertEqual(len(context["shop_misses"]), 1)
        self.assertEqual(first["build"]["active_route"], second["build"]["active_route"])
        self.assertFalse(second["build"]["pivot_suggested"])

    def test_unknown_socket_capacity_and_legacy_contract(self):
        result, _, _ = self.calculate()
        self.assertEqual(result["sockets"]["can_direct_socket"], {})
        self.assertEqual(result["choices"][0]["slot_id"], "s1")

    def test_unconfirmed_edits_invalidate_shop_miss(self):
        _, context, _ = self.calculate(shop_complete=True, offers={})
        self.assertTrue(context["shop_misses"][6])
        _, context, _ = self.calculate(context, offers={"Ballista": 1800})
        self.assertIsNone(context["shop_misses"][6])
        result, _, _ = self.calculate(context, room=7, shop_complete=True, offers={})
        self.assertFalse(result["build"]["pivot_suggested"])

    def test_distinct_confirmed_misses_pivot_and_unknown_gap_breaks(self):
        _, context, _ = self.calculate(shop_complete=True, offers={})
        result, _, _ = self.calculate(context, room=7, shop_complete=True, offers={})
        self.assertTrue(result["build"]["pivot_suggested"])
        result, _, _ = self.calculate(context, room=8, shop_complete=True, offers={})
        self.assertFalse(result["build"]["pivot_suggested"])
        result, _, _ = self.calculate(context, room=7, shop_complete=True, offers={}, route_locked=True)
        self.assertTrue(result["build"]["pivot_suggested"])
        self.assertEqual(result["build"]["active_route"]["route_id"], context["active_route_id"])

    def test_delivery_outcome_removes_legacy_book_reserve(self):
        result, _, advice = self.calculate(room=1, difficulty=6, hidden=True, book=800,
                                           book_delivered=True)
        self.assertEqual(result["reserve"], 0)
        self.assertEqual(advice.balance, 100)
        self.assertNotIn("先留书钱", advice.action)

    def test_combat_hides_overlay_and_budget(self):
        result, _, _ = self.calculate(stage="combat", free_slots=1)
        self.assertTrue(result["hide_overlay"])
        self.assertIsNone(result["budget"])
