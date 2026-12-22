"""Unit tests for v0.8 T22 (31-hero multi-role templates), T23 (team/aura eval), T24 (dynamic route rules)."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import unittest

from midway.engine.build import (
    AURA_DUPLICATE_PENALTY,
    TEAM_AURA_ITEMS,
    TEAM_ROLES,
    BuildRoute,
    DynamicRouteDecision,
    HeroProfile,
    TeamAssessment,
    build_hero_catalog,
    evaluate_team,
    get_hero_profile,
    select_route,
)
from midway.engine.recipes import Recipe, RecipeGraph, RecipePart, default_recipe_graph
from sync_data import CAT

ROOT = Path(__file__).resolve().parent
SEED = json.loads((ROOT / "seed.json").read_text("utf8"))

# Guard against fabricated numeric DPS/damage percentage claims
_FABRICATED_PCT_RE = re.compile(
    r"(?:\d+(?:\.\d+)?\s*%|\+\s*\d+\s*%|DPS|增伤\s*\d|伤害提高\s*\d|收益\s*\+?\d)",
    re.IGNORECASE,
)


def _all_route_texts(profile: HeroProfile) -> list[str]:
    texts: list[str] = [profile.name_zh, profile.name_en, *profile.degradation_notes]
    for route in (profile.primary_route, profile.backup_route):
        texts.extend(
            [
                route.name,
                route.archetype,
                *route.souvenir_triggers,
                *route.key_items,
                *route.key_components,
                *route.alternatives,
                *route.skill_focus,
                *route.pivot_conditions,
                *route.evidence_sources,
            ]
        )
    return texts


class TestV08HeroCatalogT22(unittest.TestCase):
    """T22: All 31 heroes multi-role build templates & transparent degradation notes."""

    def setUp(self) -> None:
        self.catalog = build_hero_catalog(SEED)

    def test_covers_exact_31_heroes_from_heroes_json(self) -> None:
        self.assertEqual(len(self.catalog), 31)
        self.assertEqual(set(self.catalog.keys()), set(CAT.keys()))

    def test_every_hero_has_valid_multi_role_profile_and_distinct_routes(self) -> None:
        for hero_id, profile in self.catalog.items():
            with self.subTest(hero=hero_id):
                self.assertIsInstance(profile, HeroProfile)
                self.assertEqual(profile.hero_id, hero_id)
                self.assertEqual(profile.name_zh, CAT[hero_id][0])
                self.assertEqual(profile.name_en, CAT[hero_id][1])

                # Multi-role coverage strictly within TEAM_ROLES
                self.assertGreaterEqual(len(profile.roles), 2)
                self.assertLessEqual(len(profile.roles), len(TEAM_ROLES))
                for role in profile.roles:
                    self.assertIn(role, TEAM_ROLES)

                # Distinct primary and backup routes
                p = profile.primary_route
                b = profile.backup_route
                self.assertIsInstance(p, BuildRoute)
                self.assertIsInstance(b, BuildRoute)
                self.assertNotEqual(p.route_id, b.route_id)
                self.assertNotEqual(p.name, b.name)

                # Souvenir triggers non-empty and strictly disjoint
                self.assertTrue(p.souvenir_triggers)
                self.assertTrue(b.souvenir_triggers)
                self.assertFalse(
                    set(s.lower() for s in p.souvenir_triggers)
                    & set(s.lower() for s in b.souvenir_triggers),
                    f"{hero_id} primary & backup souvenir_triggers overlap",
                )

                # Key items, components, alternatives, skills, pivot conditions, evidence
                for route in (p, b):
                    self.assertTrue(route.key_items)
                    self.assertTrue(route.key_components)
                    self.assertTrue(route.alternatives)
                    self.assertTrue(route.skill_focus)
                    self.assertTrue(route.pivot_conditions)
                    self.assertEqual(len(route.evidence_sources), 2)
                    self.assertTrue(route.evidence_sources[0].startswith("MidwayStats "))
                    self.assertTrue(route.evidence_sources[1].startswith("DotaCounterPick "))

                # Strictly zero fabricated damage/DPS percentage wording
                for text in _all_route_texts(profile):
                    self.assertIsNone(
                        _FABRICATED_PCT_RE.search(text),
                        f"Found fabricated percentage/DPS claim in {hero_id}: {text!r}",
                    )

    def test_expected_multi_role_assignments_for_representative_heroes(self) -> None:
        self.assertEqual(
            set(self.catalog["legion-commander"].roles),
            {"frontline", "single_target"},
        )
        self.assertEqual(
            set(self.catalog["sniper"].roles),
            {"single_target", "waveclear"},
        )
        self.assertEqual(
            set(self.catalog["dazzle"].roles),
            {"sustain_save", "waveclear"},
        )
        self.assertEqual(
            set(self.catalog["timbersaw"].roles),
            {"frontline", "waveclear"},
        )
        # Ensure all 4 TEAM_ROLES are represented across the catalog
        all_roles = {role for profile in self.catalog.values() for role in profile.roles}
        self.assertEqual(all_roles, set(TEAM_ROLES))

    def test_low_sample_and_patch_mismatch_record_degradation_notes(self) -> None:
        # Oracle has <2000 runs on both sites in seed.json
        oracle = self.catalog["oracle"]
        self.assertTrue(
            any("样本偏少" in note for note in oracle.degradation_notes),
            f"Expected low-sample note for oracle, got {oracle.degradation_notes}",
        )

        # Custom snapshot with patch mismatch and very low sample
        custom = copy.deepcopy(SEED)
        custom["heroes"]["sniper"]["ms"]["sample"] = 450
        custom["heroes"]["sniper"]["ms"]["patch"] = "7.38a"
        custom["heroes"]["sniper"]["dp"]["patch"] = "7.38b"
        sniper = get_hero_profile("sniper", snapshot=custom)
        self.assertTrue(any("样本偏少" in note for note in sniper.degradation_notes))
        self.assertTrue(any("补丁版本不一致" in note for note in sniper.degradation_notes))

        # Date skew (>7 days) between sources
        skewed = copy.deepcopy(SEED)
        skewed["heroes"]["lina"]["dp"]["date"] = "01 November 2026"
        lina = get_hero_profile("lina", snapshot=skewed)
        self.assertTrue(any("日期跨度较大" in note for note in lina.degradation_notes))

    def test_missing_snapshot_hero_gracefully_degrades(self) -> None:
        partial_snapshot = {"heroes": {}}
        profile = get_hero_profile("sniper", snapshot=partial_snapshot)
        self.assertEqual(profile.hero_id, "sniper")
        self.assertTrue(any("快照缺少" in note for note in profile.degradation_notes))

    def test_default_snapshot_loading_without_explicit_args(self) -> None:
        default_catalog = build_hero_catalog()
        self.assertEqual(set(default_catalog.keys()), set(CAT.keys()))
        sniper = get_hero_profile("  SNIPER  ")
        self.assertEqual(sniper.hero_id, "sniper")
        self.assertEqual(sniper, default_catalog["sniper"])

    def test_get_hero_profile_unknown_raises_key_error(self) -> None:
        with self.assertRaises(KeyError):
            get_hero_profile("not-a-real-hero")


class TestV08TeamEvaluationT23(unittest.TestCase):
    """T23: 4-role team coverage evaluation & confirmed-only aura penalties."""

    def setUp(self) -> None:
        self.catalog = build_hero_catalog(SEED)

    def test_partial_team_only_gives_role_division_hints_without_aura_assumptions(self) -> None:
        # 1 known member (0 teammates)
        solo = evaluate_team("sniper", teammates=(), catalog=self.catalog)
        self.assertIsInstance(solo, TeamAssessment)
        self.assertFalse(solo.is_full_team)
        self.assertEqual(solo.known_members, ("sniper",))
        self.assertEqual(solo.confirmed_auras, ())
        self.assertEqual(solo.aura_penalties, {})
        self.assertTrue(
            any("队伍未填满（已确认 1/4 人），暂只提示当前分工，不假定缺少团队光环" in g for g in solo.guidance)
        )

        # 3 known members (2 teammates, still incomplete)
        trio = evaluate_team("sniper", teammates=("dazzle", "axe"), catalog=self.catalog)
        self.assertFalse(trio.is_full_team)
        self.assertEqual(trio.known_members, ("sniper", "dazzle", "axe"))
        self.assertEqual(trio.confirmed_auras, ())
        self.assertEqual(trio.aura_penalties, {})
        self.assertTrue(
            any("队伍未填满（已确认 3/4 人），暂只提示当前分工，不假定缺少团队光环" in g for g in trio.guidance)
        )

    def test_full_team_detects_missing_roles_and_full_coverage(self) -> None:
        # All 4 roles covered: legion-commander (frontline, single_target), sniper (single_target, waveclear),
        # dazzle (sustain_save, waveclear), timbersaw (frontline, waveclear)
        balanced = evaluate_team(
            "legion-commander",
            teammates=("sniper", "dazzle", "timbersaw"),
            catalog=self.catalog,
        )
        self.assertTrue(balanced.is_full_team)
        self.assertEqual(balanced.covered_roles, TEAM_ROLES)
        self.assertEqual(balanced.missing_roles, ())
        self.assertTrue(any("已覆盖全部四项分工" in g for g in balanced.guidance))

        # Missing frontline and sustain_save
        glass_cannon = evaluate_team(
            "sniper",
            teammates=("lina", "muerta", "windranger"),
            catalog=self.catalog,
        )
        self.assertTrue(glass_cannon.is_full_team)
        self.assertEqual(glass_cannon.missing_roles, ("frontline", "sustain_save"))
        self.assertTrue(any("缺少分工" in g for g in glass_cannon.guidance))

        # Missing single_target
        no_single = evaluate_team(
            "axe",
            teammates=("timbersaw", "dazzle", "oracle"),
            catalog=self.catalog,
        )
        self.assertTrue(no_single.is_full_team)
        self.assertEqual(no_single.missing_roles, ("single_target",))

    def test_confirmed_auras_penalized_while_unconfirmed_support_is_not(self) -> None:
        # Presence of support teammates alone MUST NOT penalize any aura
        unconfirmed = evaluate_team(
            "legion-commander",
            teammates=("dazzle", "oracle", "largo"),
            allied_auras=(),
            catalog=self.catalog,
        )
        self.assertEqual(unconfirmed.confirmed_auras, ())
        self.assertEqual(unconfirmed.aura_penalties, {})

        # Explicitly confirmed allied auras ARE penalized (including alias / case variants); non-auras ignored
        confirmed = evaluate_team(
            "legion-commander",
            teammates=("dazzle", "oracle", "sniper"),
            allied_auras=("ristul's devotion", "强袭胸甲", "Shiva's Guard", "Daedalus"),
            catalog=self.catalog,
        )
        self.assertEqual(
            set(confirmed.confirmed_auras),
            {"Ristul's Devotion", "Assault Cuirass", "Shiva's Guard"},
        )
        self.assertEqual(
            confirmed.aura_penalties,
            {
                "Ristul's Devotion": AURA_DUPLICATE_PENALTY,
                "Assault Cuirass": AURA_DUPLICATE_PENALTY,
                "Shiva's Guard": AURA_DUPLICATE_PENALTY,
            },
        )
        for aura_item, penalty in confirmed.aura_penalties.items():
            self.assertIn(aura_item, TEAM_AURA_ITEMS)
            self.assertLess(penalty, 0)
        self.assertNotIn("Daedalus", confirmed.aura_penalties)
        self.assertNotIn("Guardian Greaves", confirmed.aura_penalties)

    def test_rejects_more_than_three_teammates(self) -> None:
        with self.assertRaises(ValueError):
            evaluate_team(
                "sniper",
                teammates=("axe", "lina", "dazzle", "mars"),
                catalog=self.catalog,
            )


class TestV08DynamicRouteT24(unittest.TestCase):
    """T24: Souvenir-driven dynamic route adjustments, 2-shop-miss rule, user lock & gaps."""

    def setUp(self) -> None:
        self.catalog = build_hero_catalog(SEED)
        self.sniper = self.catalog["sniper"]
        self.lc = self.catalog["legion-commander"]

    def test_souvenir_trigger_switches_to_backup_and_adjusts_skills_and_targets(self) -> None:
        # Primary souvenir keeps primary route and logs reason
        primary_dec = select_route(
            self.sniper,
            confirmed_souvenir="Training Scope",
        )
        self.assertIsInstance(primary_dec, DynamicRouteDecision)
        self.assertEqual(primary_dec.active_route, self.sniper.primary_route)
        self.assertFalse(primary_dec.switched_to_backup)
        self.assertFalse(primary_dec.pivot_suggested)
        self.assertEqual(primary_dec.adjusted_skills, self.sniper.primary_route.skill_focus)
        self.assertTrue(any("Training Scope" in r for r in primary_dec.reasons))

        # Backup souvenir switches toward backup route and changes skills/targets
        backup_dec = select_route(
            self.sniper,
            confirmed_souvenir="Flak Bombs",
        )
        self.assertEqual(backup_dec.active_route, self.sniper.backup_route)
        self.assertTrue(backup_dec.switched_to_backup)
        self.assertEqual(backup_dec.adjusted_skills, self.sniper.backup_route.skill_focus)
        self.assertNotEqual(backup_dec.adjusted_skills, self.sniper.primary_route.skill_focus)
        self.assertTrue(any("Flak Bombs" in r for r in backup_dec.reasons))

    def test_one_shop_miss_keeps_primary_two_distinct_misses_pivots_to_backup(self) -> None:
        one_miss = select_route(self.sniper, distinct_shop_misses=1)
        self.assertEqual(one_miss.active_route, self.sniper.primary_route)
        self.assertFalse(one_miss.switched_to_backup)
        self.assertFalse(one_miss.pivot_suggested)
        self.assertIn("仅 1 次商店未见核心主件，暂保持主线观察", one_miss.reasons)

        two_misses = select_route(self.sniper, distinct_shop_misses=2)
        self.assertEqual(two_misses.active_route, self.sniper.backup_route)
        self.assertTrue(two_misses.switched_to_backup)
        self.assertTrue(two_misses.pivot_suggested)

    def test_route_locked_never_auto_switches_even_with_misses_and_backup_souvenir(self) -> None:
        locked_primary = select_route(
            self.sniper,
            confirmed_souvenir="Flak Bombs",
            distinct_shop_misses=3,
            route_locked=True,
        )
        self.assertEqual(locked_primary.active_route, self.sniper.primary_route)
        self.assertFalse(locked_primary.switched_to_backup)
        self.assertTrue(locked_primary.route_locked)
        self.assertTrue(locked_primary.pivot_suggested)
        self.assertIn("用户已锁定当前路线，不自动切换", locked_primary.reasons)

        # Explicit lock on backup_route also stays locked even with primary souvenir
        locked_backup = select_route(
            self.sniper,
            confirmed_souvenir="Training Scope",
            distinct_shop_misses=2,
            route_locked=True,
            locked_route_id=self.sniper.backup_route.route_id,
        )
        self.assertEqual(locked_backup.active_route, self.sniper.backup_route)
        self.assertFalse(locked_backup.switched_to_backup)
        self.assertTrue(locked_backup.route_locked)
        self.assertIn("用户已锁定当前路线，不自动切换", locked_backup.reasons)

        with self.assertRaises(ValueError):
            select_route(
                self.sniper,
                route_locked=True,
                locked_route_id="invalid:route",
            )

    def test_owned_items_excluded_and_confirmed_aura_deprioritized(self) -> None:
        team_with_auras = evaluate_team(
            "legion-commander",
            teammates=("dazzle", "sniper", "lina"),
            allied_auras=("Ristul's Devotion", "Assault Cuirass"),
            catalog=self.catalog,
        )
        dec = select_route(
            self.lc,
            owned_items=("Daedalus",),
            team_assessment=team_with_auras,
        )
        # Owned item excluded
        self.assertNotIn("Daedalus", dec.adjusted_targets)
        # Confirmed allied aura items pushed strictly to the end of adjusted_targets
        self.assertIn("Ristul's Devotion", dec.adjusted_targets)
        self.assertIn("Assault Cuirass", dec.adjusted_targets)
        self.assertEqual(
            set(dec.adjusted_targets[-2:]),
            {"Ristul's Devotion", "Assault Cuirass"},
        )
        self.assertTrue(any("已下调对应重复光环装备优先级" in r for r in dec.reasons))

        # Without confirmed auras (even with support dazzle), Ristul's Devotion stays ahead of alternatives
        team_unconfirmed = evaluate_team(
            "legion-commander",
            teammates=("dazzle", "sniper", "lina"),
            allied_auras=(),
            catalog=self.catalog,
        )
        dec_unconfirmed = select_route(
            self.lc,
            owned_items=("Daedalus",),
            team_assessment=team_unconfirmed,
        )
        self.assertLess(
            dec_unconfirmed.adjusted_targets.index("Ristul's Devotion"),
            dec_unconfirmed.adjusted_targets.index("Black King Bar"),
        )

    def test_patch_conflict_and_missing_recipes_surfaced_in_gaps_without_fabricated_pct(self) -> None:
        dec = select_route(
            self.sniper,
            recipe_graph=default_recipe_graph(),
            patch_conflict=True,
        )
        self.assertTrue(any("补丁版本冲突" in g for g in dec.gaps))
        self.assertTrue(any("缺少活跃路线关键成装配方" in g for g in dec.gaps))
        for text in (*dec.reasons, *dec.gaps):
            self.assertIsNone(_FABRICATED_PCT_RE.search(text))

        # When a custom recipe graph covers every key item of the active route, no active-route missing recipe gap is added
        full_graph = RecipeGraph(
            recipes=tuple(
                Recipe(
                    recipe_id=f"r_{idx}",
                    target_id=item,
                    parts=(RecipePart(f"part_{idx}", 1),),
                )
                for idx, item in enumerate(self.sniper.primary_route.key_items)
            )
        )
        dec_covered = select_route(
            self.sniper,
            recipe_graph=full_graph,
            patch_conflict=False,
        )
        self.assertFalse(any("缺少活跃路线关键成装配方" in g for g in dec_covered.gaps))

    def test_all_31_heroes_support_souvenir_switch_miss_pivot_and_lock(self) -> None:
        for hero_id, profile in self.catalog.items():
            with self.subTest(hero=hero_id):
                p_trig = profile.primary_route.souvenir_triggers[0]
                b_trig = profile.backup_route.souvenir_triggers[0]

                d_prim = select_route(profile, confirmed_souvenir=p_trig)
                self.assertEqual(d_prim.active_route, profile.primary_route)
                self.assertFalse(d_prim.switched_to_backup)

                d_back = select_route(profile, confirmed_souvenir=b_trig)
                self.assertEqual(d_back.active_route, profile.backup_route)
                self.assertTrue(d_back.switched_to_backup)

                d_miss1 = select_route(profile, distinct_shop_misses=1)
                self.assertEqual(d_miss1.active_route, profile.primary_route)
                self.assertFalse(d_miss1.pivot_suggested)

                d_miss2 = select_route(profile, distinct_shop_misses=2)
                self.assertEqual(d_miss2.active_route, profile.backup_route)
                self.assertTrue(d_miss2.pivot_suggested)
                self.assertTrue(d_miss2.switched_to_backup)

                d_lock = select_route(
                    profile,
                    confirmed_souvenir=b_trig,
                    distinct_shop_misses=2,
                    route_locked=True,
                )
                self.assertEqual(d_lock.active_route, profile.primary_route)
                self.assertFalse(d_lock.switched_to_backup)
                self.assertIn("用户已锁定当前路线，不自动切换", d_lock.reasons)

        with self.assertRaises(ValueError):
            select_route(self.sniper, distinct_shop_misses=-1)
        with self.assertRaises(ValueError):
            select_route(self.sniper, distinct_shop_misses=True)


if __name__ == "__main__":
    unittest.main()
