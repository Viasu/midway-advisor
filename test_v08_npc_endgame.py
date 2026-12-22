"""Comprehensive unit tests for v0.8 T25 (18 NPCs x 4 states) & T26 (endgame/round matrix)."""
from __future__ import annotations

import re
import unittest

from midway.engine.endgame import (
    BRANCH_HIDDEN,
    BRANCH_REGULAR,
    VALID_STAGES,
    HiddenRouteProgress,
    RoundTriggerAdvice,
    evaluate_round_trigger,
)
from midway.engine.npc import (
    NPC_STATES,
    NPC_TEMPLATES,
    NpcAdvice,
    NpcContext,
    NpcTemplate,
    evaluate_npc,
    list_npcs_for_room,
)

EXPECTED_NPC_IDS: tuple[str, ...] = (
    "bristleback_shop",
    "furball_opening",
    "furball_post_boss",
    "super_frog",
    "junk_king",
    "slick_stash",
    "copier",
    "iron_reforge",
    "asmodeus",
    "egg_uncle",
    "rubick",
    "shiny",
    "fatty",
    "goofy",
    "slark_mini",
    "slardar_mini",
    "pogo",
    "fortuna",
)

# Guard against fabricated exact damage/DPS percentages anywhere in advice text.
_UNFOUNDED_DAMAGE_PCT_RE = re.compile(
    r"([+-]?\s*\d+(?:\.\d+)?%\s*(?:伤害|DPS|输出)|(?:伤害|DPS|输出)(?:提高|提升|增加|降低)\s*\d+(?:\.\d+)?%)",
    re.IGNORECASE,
)


def _present_context_for(npc_id: str) -> NpcContext:
    """Build a valid 'present' NpcContext satisfying required_fields for any of the 18 NPCs."""
    tpl = NPC_TEMPLATES[npc_id]
    room = tpl.allowed_rooms[0]
    if npc_id == "bristleback_shop":
        return NpcContext(
            room=room,
            gold=2400,
            fields={"offer_price": 1200, "reserve_gold": 500, "discounted": True},
        )
    if npc_id == "furball_opening":
        return NpcContext(
            room=room,
            fields={"offered_souvenirs": ("Training Scope", "Arcane Ring"), "primary_match": True},
        )
    if npc_id == "furball_post_boss":
        return NpcContext(room=room, fields={"core_souvenir_aligned": True})
    if npc_id == "super_frog":
        return NpcContext(room=room, compatible_empty_sockets=1)
    if npc_id == "junk_king":
        return NpcContext(
            room=room,
            free_main_slots=2,
            fields={"has_key_augments": True, "dismantle_preserves_core": True},
        )
    if npc_id == "slick_stash":
        return NpcContext(room=8, has_unique_mobility_or_save=True)
    if npc_id == "copier":
        return NpcContext(room=room, fields={"copy_candidates": ("Ballista",)})
    if npc_id == "iron_reforge":
        return NpcContext(room=room, fields={"target_is_core_or_socketed": False})
    if npc_id == "asmodeus":
        return NpcContext(room=room, difficulty=5, lives=4, life_cap=4)
    if npc_id == "egg_uncle":
        return NpcContext(room=room, free_main_slots=2, fields={"team_has_sustain": True})
    if npc_id == "rubick":
        return NpcContext(room=room, difficulty=6, has_book=True)
    if npc_id == "shiny":
        return NpcContext(room=room, fields={"needs_defense": True})
    if npc_id == "fatty":
        return NpcContext(room=room, fields={"has_mobility_boots": True, "low_hp_pool": True})
    if npc_id == "goofy":
        return NpcContext(room=room, fields={"prefers_cooldown": True})
    if npc_id == "slark_mini":
        return NpcContext(room=room, fields={"can_tolerate_variance": True})
    if npc_id == "slardar_mini":
        return NpcContext(room=room, lives=4, fields={"has_save_item": True})
    if npc_id == "pogo":
        return NpcContext(room=room, difficulty=5, has_eldritch_curse=True)
    if npc_id == "fortuna":
        return NpcContext(room=room, target_threshold_gap=400, fields={"guaranteed_gold": 500})
    raise AssertionError(f"Missing fixture for {npc_id}")


class NpcTemplatesAndFourStateTests(unittest.TestCase):
    def test_all_18_templates_present_and_complete(self) -> None:
        self.assertEqual(len(NPC_TEMPLATES), 18)
        self.assertEqual(tuple(NPC_TEMPLATES.keys()), EXPECTED_NPC_IDS)
        self.assertEqual(
            NPC_STATES, ("present", "absent", "completed", "insufficient_info")
        )

        for npc_id, tpl in NPC_TEMPLATES.items():
            with self.subTest(npc_id=npc_id):
                self.assertIsInstance(tpl, NpcTemplate)
                self.assertEqual(tpl.npc_id, npc_id)
                self.assertTrue(tpl.name_zh)
                self.assertTrue(tpl.key_comparison)
                self.assertTrue(tpl.allowed_rooms)
                self.assertTrue(tpl.visible_cue)
                self.assertTrue(tpl.eligibility)
                self.assertTrue(tpl.cost_desc)
                self.assertTrue(tpl.benefit_desc)
                self.assertTrue(tpl.lost_capability)
                self.assertTrue(tpl.completion_evidence)
                self.assertTrue(tpl.invalidation_triggers)
                self.assertTrue(tpl.required_fields)

        self.assertEqual(NPC_TEMPLATES["slick_stash"].expected_return_offset, 2)
        self.assertEqual(NPC_TEMPLATES["furball_opening"].allowed_rooms, (0,))
        self.assertEqual(NPC_TEMPLATES["furball_post_boss"].allowed_rooms, (4, 9))
        self.assertEqual(NPC_TEMPLATES["super_frog"].allowed_rooms, (11, 12, 13))

    def test_all_18_npcs_across_all_4_states_72_cases(self) -> None:
        tested_cases = 0
        for npc_id in EXPECTED_NPC_IDS:
            tpl = NPC_TEMPLATES[npc_id]
            allowed_room = tpl.allowed_rooms[0]
            disallowed_room = next(r for r in range(17) if r not in tpl.allowed_rooms)

            # 1) present
            present_ctx = _present_context_for(npc_id)
            adv_present = evaluate_npc(npc_id, present_ctx)
            with self.subTest(npc_id=npc_id, state="present"):
                self.assertIsInstance(adv_present, NpcAdvice)
                self.assertEqual(adv_present.status, "present")
                self.assertFalse(adv_present.hide_overlay)
                self.assertEqual(adv_present.missing_fields, ())
                self.assertTrue(adv_present.action)
                self.assertTrue(adv_present.reason)
                self.assertTrue(adv_present.cost_summary)
                self._assert_no_unfounded_damage_pct(adv_present)
            tested_cases += 1

            # 2) absent (both present=False and disallowed room)
            adv_absent_flag = evaluate_npc(
                npc_id, NpcContext(room=allowed_room, present=False)
            )
            adv_absent_room = evaluate_npc(
                npc_id, NpcContext(room=disallowed_room, present=True)
            )
            with self.subTest(npc_id=npc_id, state="absent"):
                for adv in (adv_absent_flag, adv_absent_room):
                    self.assertEqual(adv.status, "absent")
                    self.assertTrue(adv.hide_overlay)
                    self.assertEqual(adv.missing_fields, ())
                    self.assertIsNone(adv.expected_return_room)
                    self._assert_no_unfounded_damage_pct(adv)
            tested_cases += 1

            # 3) completed
            adv_completed = evaluate_npc(
                npc_id, NpcContext(room=allowed_room, present=True, completed=True)
            )
            with self.subTest(npc_id=npc_id, state="completed"):
                self.assertEqual(adv_completed.status, "completed")
                self.assertTrue(adv_completed.hide_overlay)
                self.assertEqual(adv_completed.missing_fields, ())
                self.assertIn(tpl.completion_evidence, adv_completed.reason)
                self._assert_no_unfounded_damage_pct(adv_completed)
            tested_cases += 1

            # 4) insufficient_info
            adv_missing = evaluate_npc(
                npc_id, NpcContext(room=allowed_room, present=True, completed=False)
            )
            with self.subTest(npc_id=npc_id, state="insufficient_info"):
                self.assertEqual(adv_missing.status, "insufficient_info")
                self.assertFalse(adv_missing.hide_overlay)
                self.assertEqual(adv_missing.missing_fields, tpl.required_fields)
                self.assertIn("不臆测", adv_missing.reason)
                self._assert_no_unfounded_damage_pct(adv_missing)
            tested_cases += 1

        self.assertEqual(tested_cases, 72)

    def test_unknown_npc_raises_key_error(self) -> None:
        with self.assertRaises(KeyError):
            evaluate_npc("unknown_npc", NpcContext(room=1))

    def test_list_npcs_for_room(self) -> None:
        r0_ids = {t.npc_id for t in list_npcs_for_room(0)}
        self.assertEqual(r0_ids, {"furball_opening"})

        r4_ids = {t.npc_id for t in list_npcs_for_room(4)}
        self.assertEqual(r4_ids, {"furball_post_boss"})

        r11_ids = {t.npc_id for t in list_npcs_for_room(11)}
        self.assertIn("super_frog", r11_ids)
        self.assertIn("slick_stash", r11_ids)
        self.assertNotIn("furball_opening", r11_ids)

        self.assertEqual(list_npcs_for_room(16), ())

    def test_slick_stash_r8_spanning_r9_warns_and_sets_return_room(self) -> None:
        adv_r8_risk = evaluate_npc(
            "slick_stash",
            NpcContext(room=8, has_unique_mobility_or_save=True),
        )
        self.assertEqual(adv_r8_risk.status, "present")
        self.assertEqual(adv_r8_risk.expected_return_room, 10)
        self.assertIsNotNone(adv_r8_risk.risk_warning)
        assert adv_r8_risk.risk_warning is not None
        self.assertIn("暂缓寄存唯一移速鞋或保命装，预计 R10 归还且跨越 R9 首领战", adv_r8_risk.risk_warning)

        adv_r7_risk = evaluate_npc(
            "slick_stash",
            NpcContext(room=7, has_unique_mobility_or_save=True),
        )
        self.assertEqual(adv_r7_risk.expected_return_room, 9)
        assert adv_r7_risk.risk_warning is not None
        self.assertIn("预计 R9 归还且跨越 R9 首领战", adv_r7_risk.risk_warning)

        adv_r5_safe = evaluate_npc(
            "slick_stash",
            NpcContext(room=5, has_unique_mobility_or_save=False),
        )
        self.assertEqual(adv_r5_safe.expected_return_room, 7)
        self.assertNotIn("暂缓寄存唯一移速鞋或保命装", adv_r5_safe.action)

    def test_super_frog_zero_vs_positive_empty_sockets(self) -> None:
        adv_zero = evaluate_npc(
            "super_frog", NpcContext(room=12, compatible_empty_sockets=0)
        )
        self.assertEqual(adv_zero.status, "present")
        self.assertIn("无兼容空孔，先查替代载体或拆解", adv_zero.action)
        self.assertIsNotNone(adv_zero.risk_warning)

        adv_one = evaluate_npc(
            "super_frog", NpcContext(room=12, compatible_empty_sockets=1)
        )
        self.assertEqual(adv_one.status, "present")
        self.assertIn("兼容空孔", adv_one.action)
        self.assertIn("1", adv_one.reason)

    def test_rubick_scroll_does_not_count_as_book(self) -> None:
        adv_scroll = evaluate_npc(
            "rubick",
            NpcContext(
                room=1,
                difficulty=6,
                has_book=False,
                fields={"has_scroll_only": True},
            ),
        )
        self.assertEqual(adv_scroll.status, "present")
        self.assertIn("卷轴不算", adv_scroll.action)
        self.assertIn("卷轴不算拉比克的书", adv_scroll.reason)

        adv_book = evaluate_npc(
            "rubick", NpcContext(room=1, difficulty=6, has_book=True)
        )
        self.assertIn("停止重复留钱", adv_book.action)

        adv_r13_book = evaluate_npc(
            "rubick", NpcContext(room=13, difficulty=6, has_book=True)
        )
        self.assertIn("交书", adv_r13_book.action)

        adv_low_diff = evaluate_npc(
            "rubick", NpcContext(room=1, difficulty=5, has_book=False)
        )
        self.assertIn("无需准备隐藏门票", adv_low_diff.action)

    def test_pogo_eldritch_curse_priority(self) -> None:
        adv_curse = evaluate_npc(
            "pogo", NpcContext(room=11, difficulty=5, has_eldritch_curse=True)
        )
        self.assertEqual(adv_curse.status, "present")
        self.assertIn("优先净化", adv_curse.action)
        self.assertIn("买命", adv_curse.reason)

        adv_clean = evaluate_npc(
            "pogo", NpcContext(room=11, difficulty=5, has_eldritch_curse=False)
        )
        self.assertIn("优先升级核心强化", adv_clean.action)

    def test_fortuna_threshold_comparison(self) -> None:
        adv_cross = evaluate_npc(
            "fortuna",
            NpcContext(
                room=6,
                target_threshold_gap=500,
                fields={"guaranteed_gold": 600},
            ),
        )
        self.assertIn("优先拿保底", adv_cross.action)

        adv_short = evaluate_npc(
            "fortuna",
            NpcContext(
                room=6,
                target_threshold_gap=800,
                fields={"guaranteed_gold": 500},
            ),
        )
        self.assertIn("保底不足以跨门槛", adv_short.action)
        self.assertIn("300", adv_short.reason)

        adv_zero = evaluate_npc(
            "fortuna", NpcContext(room=6, target_threshold_gap=0)
        )
        self.assertIn("稳选保底", adv_zero.action)

    def test_asmodeus_and_egg_uncle_and_bristleback_edge_cases(self) -> None:
        adv_asmo_reject = evaluate_npc(
            "asmodeus", NpcContext(room=8, difficulty=6, lives=1, life_cap=2)
        )
        self.assertIn("拒绝契约", adv_asmo_reject.action)

        adv_egg_full = evaluate_npc(
            "egg_uncle", NpcContext(room=2, free_main_slots=0)
        )
        self.assertIn("主格已满", adv_egg_full.action)

        adv_shop_hold = evaluate_npc(
            "bristleback_shop",
            NpcContext(
                room=6,
                gold=1000,
                fields={"offer_price": 900, "reserve_gold": 300},
            ),
        )
        self.assertIn("暂缓购买", adv_shop_hold.action)
        self.assertIn("200", adv_shop_hold.reason)

    def test_combat_stage_hides_npc_overlay(self) -> None:
        adv = evaluate_npc(
            "super_frog",
            NpcContext(room=12, stage="combat", compatible_empty_sockets=1),
        )
        self.assertEqual(adv.status, "present")
        self.assertTrue(adv.hide_overlay)

    def test_required_fields_via_ctx_fields_dict_and_validation(self) -> None:
        cases = (
            ("bristleback_shop", NpcContext(room=1, fields={"gold": 1500, "offer_price": 800})),
            ("super_frog", NpcContext(room=11, fields={"compatible_empty_sockets": 1})),
            ("slick_stash", NpcContext(room=8, fields={"has_unique_mobility_or_save": True})),
            ("asmodeus", NpcContext(room=5, fields={"lives": 3, "life_cap": 4})),
            ("egg_uncle", NpcContext(room=2, fields={"free_main_slots": 1})),
            ("rubick", NpcContext(room=1, difficulty=6, fields={"has_book": True})),
            ("slardar_mini", NpcContext(room=6, fields={"has_save_item": True, "lives": 4})),
            ("pogo", NpcContext(room=10, difficulty=5, fields={"has_eldritch_curse": True})),
            ("fortuna", NpcContext(room=6, fields={"target_threshold_gap": 400, "guaranteed_gold": 500})),
        )
        for npc_id, ctx in cases:
            with self.subTest(npc_id=npc_id):
                adv = evaluate_npc(npc_id, ctx)
                self.assertEqual(adv.status, "present")
                self.assertEqual(adv.missing_fields, ())
                self._assert_no_unfounded_damage_pct(adv)

        # Invalid value types/ranges passed through ctx.fields raise ValueError cleanly.
        with self.assertRaises(ValueError):
            evaluate_npc("bristleback_shop", NpcContext(room=1, fields={"gold": -50}))
        with self.assertRaises(ValueError):
            evaluate_npc("slick_stash", NpcContext(room=8, fields={"has_unique_mobility_or_save": "yes"}))

    def test_absent_room_span_wording_is_exact(self) -> None:
        adv_shop = evaluate_npc("bristleback_shop", NpcContext(room=4))
        self.assertEqual(adv_shop.status, "absent")
        self.assertIn("（R1–R3、R5–R8、R10–R13）", adv_shop.reason)
        self.assertNotIn("R1–R13", adv_shop.reason)

        adv_post = evaluate_npc("furball_post_boss", NpcContext(room=5))
        self.assertIn("（R4、R9）", adv_post.reason)
        self.assertNotIn("R4–R9", adv_post.reason)

        adv_open = evaluate_npc("furball_opening", NpcContext(room=1))
        self.assertIn("（R0）", adv_open.reason)
        self.assertNotIn("R0–R0", adv_open.reason)

    def _assert_no_unfounded_damage_pct(self, adv: NpcAdvice) -> None:
        for text in (adv.action, adv.reason, adv.cost_summary, adv.risk_warning or ""):
            self.assertIsNone(
                _UNFOUNDED_DAMAGE_PCT_RE.search(text),
                f"Unfounded damage percentage found in {text!r}",
            )


class HiddenRouteProgressTests(unittest.TestCase):
    def test_four_milestones_and_guards(self) -> None:
        # 1) intent only (seeking book)
        p_intent = HiddenRouteProgress(intent=True)
        self.assertFalse(p_intent.ticket_confirmed)
        self.assertTrue(p_intent.needs_book_reserve(1, 6))
        self.assertFalse(p_intent.needs_book_reserve(1, 5))
        self.assertFalse(p_intent.needs_book_reserve(0, 6))
        self.assertFalse(p_intent.needs_book_reserve(14, 6))
        self.assertEqual(p_intent.status_label(6), "intent_seeking_book")
        self.assertEqual(p_intent.active_endgame_branch(13, 6), BRANCH_REGULAR)

        # Scroll only does NOT satisfy has_book!
        p_scroll = HiddenRouteProgress(intent=True, has_book=False, has_scroll_only=True)
        self.assertFalse(p_scroll.ticket_confirmed)
        self.assertTrue(p_scroll.needs_book_reserve(1, 6))
        self.assertEqual(p_scroll.status_label(6), "intent_scroll_only")
        self.assertIn("卷轴不算门票", p_scroll.status_zh(6))

        # 2) has_book stops duplicate reserve
        p_book = HiddenRouteProgress(intent=True, has_book=True)
        self.assertTrue(p_book.ticket_confirmed)
        self.assertFalse(p_book.needs_book_reserve(1, 6))
        self.assertFalse(p_book.needs_book_reserve(6, 6))
        self.assertEqual(p_book.status_label(6), "has_book")

        # 3) book_delivered
        p_delivered = HiddenRouteProgress(intent=True, has_book=True, book_delivered=True)
        self.assertFalse(p_delivered.needs_book_reserve(13, 6))
        self.assertEqual(p_delivered.status_label(6), "book_delivered")

        # 4) teleported_hidden activates R16 branch
        p_tp = HiddenRouteProgress(
            intent=True, has_book=True, book_delivered=True, teleported_hidden=True
        )
        self.assertFalse(p_tp.needs_book_reserve(13, 6))
        self.assertEqual(p_tp.status_label(6), "teleported_hidden")
        self.assertEqual(p_tp.active_endgame_branch(13, 6), BRANCH_HIDDEN)
        self.assertEqual(p_tp.active_endgame_branch(16, 6), BRANCH_HIDDEN)

    def test_delivery_failed_preserves_regular_r14_r15_branch(self) -> None:
        p_failed = HiddenRouteProgress(intent=True, has_book=True, delivery_failed=True)
        self.assertFalse(p_failed.needs_book_reserve(13, 6))
        self.assertEqual(p_failed.status_label(6), "delivery_failed")
        for room in (13, 14, 15, 16):
            self.assertEqual(p_failed.active_endgame_branch(room, 6), BRANCH_REGULAR)

    def test_r16_is_independent_branch_label_without_r14_r15(self) -> None:
        # Transitioning directly from R13 -> R16 works without ever passing R14-R15.
        p = HiddenRouteProgress(intent=True, has_book=True, book_delivered=True)
        self.assertEqual(p.active_endgame_branch(16, 6), BRANCH_HIDDEN)

        # Even default HiddenRouteProgress recognizes R16 branch label.
        self.assertEqual(HiddenRouteProgress().active_endgame_branch(16, 6), BRANCH_HIDDEN)

    def test_contradictory_hidden_flags_raise_value_error(self) -> None:
        with self.assertRaises(ValueError):
            HiddenRouteProgress(book_delivered=True, delivery_failed=True)
        with self.assertRaises(ValueError):
            HiddenRouteProgress(teleported_hidden=True, delivery_failed=True)


class RoundTriggerMatrixTests(unittest.TestCase):
    def test_combat_stage_hides_overlay_and_closes_shop_for_all_rooms(self) -> None:
        for room in range(17):
            with self.subTest(room=room):
                adv = evaluate_round_trigger(room=room, stage="combat", difficulty=6)
                self.assertIsInstance(adv, RoundTriggerAdvice)
                self.assertTrue(adv.hide_overlay)
                self.assertTrue(adv.close_shop_card)
                self.assertEqual(adv.checklist, ())
                self.assertEqual(adv.warnings, ())

    def test_full_matrix_r0_through_r16(self) -> None:
        # R0 / hero_select
        adv_r0 = evaluate_round_trigger(
            room=0,
            stage="hero_select",
            difficulty=6,
            hidden=HiddenRouteProgress(intent=True),
        )
        self.assertFalse(adv_r0.hide_overlay)
        self.assertTrue(adv_r0.close_shop_card)
        joined_r0 = " ".join(adv_r0.checklist)
        self.assertIn("队伍缺口", joined_r0)
        self.assertIn("局外天赋", joined_r0)
        self.assertIn("纪念品", joined_r0)
        self.assertIn("主备 Build", joined_r0)

        # R1-R3: scroll-only warns vs has_book stops duplicate reserve
        adv_r1_scroll = evaluate_round_trigger(
            room=1,
            stage="rest",
            difficulty=6,
            hidden=HiddenRouteProgress(intent=True, has_scroll_only=True),
        )
        self.assertFalse(adv_r1_scroll.close_shop_card)
        self.assertIn("卷轴不算", " ".join(adv_r1_scroll.checklist))
        self.assertTrue(any("卷轴" in w for w in adv_r1_scroll.warnings))

        adv_r2_book = evaluate_round_trigger(
            room=2,
            stage="rest",
            difficulty=6,
            hidden=HiddenRouteProgress(intent=True, has_book=True),
        )
        self.assertIn("不重复留钱", " ".join(adv_r2_book.checklist))

        # R4 post_battle closes shop card!
        adv_r4 = evaluate_round_trigger(room=4, stage="post_battle", difficulty=5)
        self.assertFalse(adv_r4.hide_overlay)
        self.assertTrue(adv_r4.close_shop_card)
        joined_r4 = " ".join(adv_r4.checklist)
        self.assertIn("纪念品升级", joined_r4)
        self.assertIn("护蛋结算", joined_r4)
        self.assertIn("关闭普通商店卡", joined_r4)

        # R5-R8: R6 budget update, R7 & R8 warn spanning R9 when holding unique save/boots
        adv_r6 = evaluate_round_trigger(room=6, stage="rest", difficulty=5)
        self.assertFalse(adv_r6.close_shop_card)
        self.assertIn("预算", " ".join(adv_r6.checklist))

        for stash_room in (7, 8):
            adv_stash = evaluate_round_trigger(
                room=stash_room,
                stage="rest",
                difficulty=5,
                has_unique_save_or_boots=True,
            )
            self.assertTrue(
                any("R9" in w and "唯一" in w for w in adv_stash.warnings),
                f"Expected R9 unique-item warning for R{stash_room}",
            )

        # R9 boss node warns against selling transition carrier holding key augments
        adv_r9 = evaluate_round_trigger(room=9, stage="post_battle", difficulty=5)
        self.assertTrue(adv_r9.close_shop_card)
        self.assertIn("拆解", " ".join(adv_r9.checklist))
        self.assertTrue(any("关键强化" in w for w in adv_r9.warnings))

        # R10-R11: pending stash return + empty sockets (0 vs 1) + cleanse
        adv_r10 = evaluate_round_trigger(
            room=10,
            stage="rest",
            difficulty=5,
            pending_stash_return=True,
            empty_sockets=0,
        )
        self.assertIn("归还", " ".join(adv_r10.checklist))
        self.assertIn("净化", " ".join(adv_r10.checklist))
        self.assertTrue(any("未确认实机归还前勿计入战力" in w for w in adv_r10.warnings))
        self.assertTrue(any("无兼容空孔" in w for w in adv_r10.warnings))

        adv_r11 = evaluate_round_trigger(
            room=11, stage="rest", difficulty=5, empty_sockets=1
        )
        self.assertIn("预留孔位", " ".join(adv_r11.checklist))

        # R12-R13: extra charges vs same-item amp, missing lives, frog_used stops reminder
        adv_r13 = evaluate_round_trigger(
            room=13,
            stage="pre_battle",
            difficulty=6,
            hidden=HiddenRouteProgress(intent=True, has_book=True),
            frog_used=True,
            missing_lives=1,
        )
        joined_r13 = " ".join(adv_r13.checklist)
        self.assertIn("额外充能", joined_r13)
        self.assertIn("逐次补命", joined_r13)
        self.assertIn("不再重复提醒留孔", joined_r13)
        self.assertIn("交书", joined_r13)

        # R13 delivery failed keeps regular prep
        adv_r13_fail = evaluate_round_trigger(
            room=13,
            stage="rest",
            difficulty=6,
            hidden=HiddenRouteProgress(intent=True, has_book=True, delivery_failed=True),
        )
        self.assertEqual(adv_r13_fail.endgame_branch, BRANCH_REGULAR)
        self.assertIn("保留常规 R14–R15", " ".join(adv_r13_fail.checklist))

        # R14-R15 regular endgame prep
        for reg_room in (14, 15):
            adv_reg = evaluate_round_trigger(
                room=reg_room,
                stage="pre_battle",
                difficulty=6,
                hidden=HiddenRouteProgress(intent=True, has_book=True, delivery_failed=True),
            )
            self.assertEqual(adv_reg.endgame_branch, BRANCH_REGULAR)
            self.assertTrue(adv_reg.close_shop_card)
            self.assertFalse(adv_reg.hide_overlay)
            self.assertIn("木偶王", " ".join(adv_reg.checklist))
            self.assertIn("奇观", " ".join(adv_reg.checklist))

        # R16 hidden endgame directly without passing R14-R15
        adv_r16 = evaluate_round_trigger(
            room=16,
            stage="pre_battle",
            difficulty=6,
            hidden=HiddenRouteProgress(
                intent=True, has_book=True, book_delivered=True, teleported_hidden=True
            ),
        )
        self.assertEqual(adv_r16.endgame_branch, BRANCH_HIDDEN)
        self.assertTrue(adv_r16.close_shop_card)
        self.assertFalse(adv_r16.hide_overlay)
        self.assertIn("不要求先通过 R14–R15", " ".join(adv_r16.checklist))
        self.assertEqual(adv_r16.warnings, ())

        # R16 with delivery_failed=True flags conflict and falls back to regular prep
        adv_r16_conflict = evaluate_round_trigger(
            room=16,
            stage="pre_battle",
            difficulty=6,
            hidden=HiddenRouteProgress(intent=True, has_book=True, delivery_failed=True),
        )
        self.assertEqual(adv_r16_conflict.endgame_branch, BRANCH_REGULAR)
        self.assertTrue(any("状态冲突" in w for w in adv_r16_conflict.warnings))
        self.assertIn("回退为常规终局准备", " ".join(adv_r16_conflict.checklist))

    def test_stage_and_parameter_validation(self) -> None:
        self.assertEqual(
            VALID_STAGES,
            frozenset({"hero_select", "pre_battle", "combat", "post_battle", "rest", "shop", "summary"}),
        )
        with self.assertRaises(ValueError):
            evaluate_round_trigger(room=-1, stage="rest")
        with self.assertRaises(ValueError):
            evaluate_round_trigger(room=17, stage="rest")
        with self.assertRaises(ValueError):
            evaluate_round_trigger(room=1, stage="unknown_stage")
        with self.assertRaises(ValueError):
            evaluate_round_trigger(room=1, stage="rest", difficulty=0)
        with self.assertRaises(ValueError):
            evaluate_round_trigger(room=1, stage="rest", empty_sockets=-1)
        with self.assertRaises(ValueError):
            evaluate_round_trigger(room=1, stage="rest", missing_lives=-1)

    def test_no_unfounded_damage_pct_across_entire_matrix(self) -> None:
        for room in range(17):
            for stage in ("hero_select", "pre_battle", "combat", "post_battle", "rest", "summary"):
                adv = evaluate_round_trigger(
                    room=room,
                    stage=stage,
                    difficulty=6,
                    hidden=HiddenRouteProgress(intent=True, has_scroll_only=True),
                    has_unique_save_or_boots=True,
                    pending_stash_return=True,
                    empty_sockets=0,
                    missing_lives=1,
                )
                for text in (*adv.checklist, *adv.warnings):
                    self.assertIsNone(
                        _UNFOUNDED_DAMAGE_PCT_RE.search(text),
                        f"Unfounded damage percentage found at R{room}/{stage}: {text!r}",
                    )


if __name__ == "__main__":
    unittest.main()
