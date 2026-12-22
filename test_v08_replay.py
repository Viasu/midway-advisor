"""Tests for v0.8 T27: 31-hero primary & deviation replay, gap reporting, and engine exports."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest

import midway.engine as engine_pkg
from midway.engine.build import build_hero_catalog
from midway.engine.endgame import BRANCH_HIDDEN, BRANCH_REGULAR
from midway.engine.recipes import RecipeGraph
from midway.engine.replay_v08 import (
    AllHeroesReplaySummary,
    HeroReplayReport,
    ReplayStepReport,
    assert_no_unfounded_damage_pct,
    replay_all_heroes,
    replay_hero,
)

ROOT = Path(__file__).resolve().parent


class TestV08EngineExports(unittest.TestCase):
    def test_lazy_exports_include_v07_and_v08_modules(self) -> None:
        for mod_name in ("recipes", "sockets", "budget", "build", "npc", "endgame", "replay_v08"):
            self.assertIn(mod_name, engine_pkg.__all__)
            mod = getattr(engine_pkg, mod_name)
            self.assertIsNotNone(mod)

        with self.assertRaises(AttributeError):
            _ = getattr(engine_pkg, "nonexistent_engine_submodule")


class TestV08ReplayAllHeroes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = build_hero_catalog()
        cls.summary: AllHeroesReplaySummary = replay_all_heroes()

    def test_all_31_heroes_both_routes_pass(self) -> None:
        self.assertEqual(self.summary.hero_count, 31)
        self.assertEqual(self.summary.total_replays, 62)
        self.assertEqual(self.summary.passed_replays, 62)
        self.assertEqual(len(self.summary.reports), 62)
        for report in self.summary.reports:
            self.assertIsInstance(report, HeroReplayReport)
            self.assertTrue(report.passed, f"{report.hero_id} ({report.mode}) failed replay")
            self.assertGreaterEqual(len(report.steps), 8)
            for step in report.steps:
                self.assertIsInstance(step, ReplayStepReport)

    def test_primary_stays_primary_and_deviation_pivots_after_two_shop_misses(self) -> None:
        by_key = {(r.hero_id, r.mode): r for r in self.summary.reports}
        self.assertEqual(len(by_key), 62)

        for hero_id, profile in self.catalog.items():
            primary = by_key[(hero_id, "primary")]
            deviation = by_key[(hero_id, "deviation")]

            self.assertEqual(primary.final_route_id, profile.primary_route.route_id)
            self.assertEqual(primary.endgame_branch, BRANCH_REGULAR)
            self.assertTrue(all(not s.switched_to_backup for s in primary.steps))

            self.assertEqual(deviation.final_route_id, profile.backup_route.route_id)
            self.assertEqual(deviation.endgame_branch, BRANCH_HIDDEN)
            r1_dev = next(s for s in deviation.steps if s.room == 1)
            r6_dev = next(s for s in deviation.steps if s.room == 6)
            self.assertFalse(r1_dev.switched_to_backup)
            self.assertEqual(r1_dev.active_route_id, profile.primary_route.route_id)
            self.assertTrue(r6_dev.switched_to_backup)
            self.assertEqual(r6_dev.active_route_id, profile.backup_route.route_id)
            self.assertIn("route_locked=True", r6_dev.advice_summary)

    def test_combat_always_hides_overlay_and_r4_post_boss_closes_shop_card(self) -> None:
        for report in self.summary.reports:
            combat_steps = [s for s in report.steps if s.stage == "combat"]
            self.assertTrue(combat_steps, f"{report.hero_id} ({report.mode}) missing combat step")
            for step in combat_steps:
                self.assertTrue(step.hide_overlay)
                self.assertTrue(step.close_shop_card)

            r4_steps = [s for s in report.steps if s.room == 4 and s.stage == "post_battle"]
            self.assertEqual(len(r4_steps), 1)
            self.assertTrue(r4_steps[0].close_shop_card)
            self.assertFalse(r4_steps[0].hide_overlay)

    def test_zero_unfounded_damage_percentages_across_all_62_replays(self) -> None:
        all_texts: list[str] = []
        for report in self.summary.reports:
            for step in report.steps:
                all_texts.append(step.advice_summary)
                all_texts.extend(step.npc_results)
                all_texts.extend(step.gaps)
            all_texts.extend(report.gaps)
            all_texts.extend(report.degradation_notes)
        # Should not raise
        assert_no_unfounded_damage_pct(all_texts)


class TestV08ReplayGapsAndEdgeCases(unittest.TestCase):
    def test_guard_rejects_fabricated_damage_percentages(self) -> None:
        bad_samples = (
            "建议买入代达罗斯，预计 +35% 伤害",
            "该路线可提升 20% DPS",
            "强化后伤害提高 15%",
            "装备后输出增加 12.5%",
            "This item gives +25% damage in boss fights",
        )
        for sample in bad_samples:
            with self.subTest(sample=sample):
                with self.assertRaises(ValueError):
                    assert_no_unfounded_damage_pct([sample])

        # Non-damage percentages (e.g. win rate or discount rate) are allowed
        assert_no_unfounded_damage_pct(
            [
                "当前 20% 折扣已生效，不重复折算",
                "历史样本胜率 58.4% 仅供参考",
            ]
        )

    def test_patch_conflict_and_missing_recipes_and_low_sample_surface_explicit_gaps(self) -> None:
        seed = json.loads((ROOT / "seed.json").read_text("utf8"))
        low_sample_snapshot = copy.deepcopy(seed)
        low_sample_snapshot["heroes"]["sniper"]["ms"]["sample"] = 350
        low_sample_snapshot["heroes"]["sniper"]["dp"]["sample"] = 420

        empty_graph = RecipeGraph()
        report = replay_hero(
            "sniper",
            "deviation",
            snapshot=low_sample_snapshot,
            recipe_graph=empty_graph,
            patch_conflict=True,
        )
        self.assertTrue(report.passed)
        joined_gaps = " | ".join(report.gaps)
        joined_notes = " | ".join(report.degradation_notes)
        self.assertIn("缺配方", joined_gaps)
        self.assertIn("低样本", joined_gaps)
        self.assertIn("补丁冲突", joined_gaps)
        self.assertIn("缺配方", joined_notes)
        self.assertIn("低样本", joined_notes)
        self.assertIn("补丁冲突", joined_notes)

    def test_deviation_delivery_failed_falls_back_to_regular_r14_r15(self) -> None:
        report = replay_hero("legion-commander", "deviation", delivery_failed=True)
        self.assertTrue(report.passed)
        self.assertEqual(report.endgame_branch, BRANCH_REGULAR)
        self.assertEqual(report.steps[-1].room, 14)
        self.assertIn("交书失败", report.steps[-1].advice_summary)

    def test_invalid_mode_and_unknown_hero_raise(self) -> None:
        with self.assertRaises(ValueError):
            replay_hero("sniper", "invalid_mode")
        with self.assertRaises(KeyError):
            replay_hero("nonexistent-hero", "primary")

    def test_cli_summary_outputs_valid_json(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "midway.engine.replay_v08", "--summary"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["hero_count"], 31)
        self.assertEqual(data["total_replays"], 62)
        self.assertEqual(data["passed_replays"], 62)
        self.assertTrue(data["all_passed"])
        self.assertIn("gap_counts", data)
        self.assertIn("缺配方", data["gap_counts"])


if __name__ == "__main__":
    unittest.main()
