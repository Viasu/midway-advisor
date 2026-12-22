"""End-to-end 31-hero primary & deviation route replay and gap reporting (v0.8 T27).

Pure Python standard-library module. Integrates v0.7 (recipes, sockets, budget)
and v0.8 (build, npc, endgame) decision modules to replay all 31 heroes across
primary and deviation trajectories, surface explicit data/recipe/patch gaps,
and guard against any unfounded exact damage/DPS percentage claims.
"""
from __future__ import annotations

import argparse
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import json
import re
import sys
from typing import Any

from midway.engine.budget import (
    BudgetContext,
    BudgetOffer,
    ReserveRequirement,
    plan_budget,
)
from midway.engine.build import (
    HeroProfile,
    LOW_SAMPLE_THRESHOLD,
    build_hero_catalog,
    evaluate_team,
    get_hero_profile,
    select_route,
)
from midway.engine.endgame import (
    BRANCH_HIDDEN,
    BRANCH_REGULAR,
    HiddenRouteProgress,
    evaluate_round_trigger,
)
from midway.engine.npc import NpcContext, evaluate_npc
from midway.engine.recipes import RecipeGraph, default_recipe_graph, normalize_entity_id
from midway.engine.sockets import (
    CurseStatus,
    SocketAugment,
    SocketedItem,
    assess_sockets_and_curses,
)

VALID_REPLAY_MODES: frozenset[str] = frozenset({"primary", "deviation"})

_UNFOUNDED_DAMAGE_PCT_PATTERNS: tuple[re.Pattern[str], ...] = (
    # e.g. "+35% 伤害", "20% DPS", "15.5% 额外输出", "+25% more damage"
    re.compile(
        r"[+＋]?\s*\d+(?:\.\d+)?\s*%\s*(?:的|额外|更多|总|more\s+|extra\s+|bonus\s+)?(?:伤害|输出|增伤|秒伤|dps|damage)",
        re.IGNORECASE,
    ),
    # e.g. "伤害提高 15%", "DPS +20%", "输出提升 12.5%", "增伤 30%", "damage +15%"
    re.compile(
        r"(?:伤害|输出|增伤|秒伤|dps|damage)\s*(?:提升|提高|增加|增强|增幅|加成|多打|up|increase|boost|gain|[+＋])?\s*[+＋]?\s*\d+(?:\.\d+)?\s*%",
        re.IGNORECASE,
    ),
    # e.g. "提升 20% DPS", "提高约 15% 的伤害"
    re.compile(
        r"(?:提升|提高|增加|增强|增幅|多打|increase|boost|raise|gain)\s*(?:约|大约|至少|高达)?\s*[+＋]?\s*\d+(?:\.\d+)?\s*%\s*(?:的|额外|总|more\s+|extra\s+)?(?:伤害|输出|增伤|秒伤|dps|damage)",
        re.IGNORECASE,
    ),
    # e.g. "increase damage by 15%", "boost total dps by +20%"
    re.compile(
        r"(?:increase|boost|raise|gain)\s+(?:total\s+)?(?:damage|dps)\s+(?:by\s+)?[+＋]?\d+(?:\.\d+)?\s*%",
        re.IGNORECASE,
    ),
)


@dataclass(frozen=True)
class ReplayStepReport:
    """Single room/stage checkpoint in a hero's end-to-end replay."""

    room: int
    stage: str
    active_route_id: str
    switched_to_backup: bool
    hide_overlay: bool
    advice_summary: str
    npc_results: tuple[str, ...]
    gaps: tuple[str, ...]
    close_shop_card: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.room, bool) or not isinstance(self.room, int) or not (0 <= self.room <= 16):
            raise ValueError(f"room must be an int in 0..16, got {self.room!r}")
        if not isinstance(self.stage, str) or not self.stage.strip():
            raise ValueError("stage must be a non-empty string")
        if not isinstance(self.active_route_id, str) or not self.active_route_id.strip():
            raise ValueError("active_route_id must be a non-empty string")
        if not isinstance(self.switched_to_backup, bool):
            raise ValueError("switched_to_backup must be a bool")
        if not isinstance(self.hide_overlay, bool):
            raise ValueError("hide_overlay must be a bool")
        if not isinstance(self.close_shop_card, bool):
            raise ValueError("close_shop_card must be a bool")
        if not isinstance(self.advice_summary, str) or not self.advice_summary.strip():
            raise ValueError("advice_summary must be a non-empty string")
        object.__setattr__(self, "npc_results", tuple(self.npc_results))
        object.__setattr__(self, "gaps", tuple(self.gaps))


@dataclass(frozen=True)
class HeroReplayReport:
    """Full end-to-end replay result for one hero under primary or deviation mode."""

    hero_id: str
    mode: str
    steps: tuple[ReplayStepReport, ...]
    final_route_id: str
    endgame_branch: str
    gaps: tuple[str, ...]
    degradation_notes: tuple[str, ...]
    passed: bool

    def __post_init__(self) -> None:
        if not isinstance(self.hero_id, str) or not self.hero_id.strip():
            raise ValueError("hero_id must be a non-empty string")
        if self.mode not in VALID_REPLAY_MODES:
            raise ValueError(f"mode must be one of {sorted(VALID_REPLAY_MODES)}, got {self.mode!r}")
        object.__setattr__(self, "steps", tuple(self.steps))
        object.__setattr__(self, "gaps", tuple(self.gaps))
        object.__setattr__(self, "degradation_notes", tuple(self.degradation_notes))


@dataclass(frozen=True)
class AllHeroesReplaySummary:
    """Aggregated replay summary covering all 31 heroes x 2 routes (62 runs)."""

    hero_count: int
    total_replays: int
    passed_replays: int
    reports: tuple[HeroReplayReport, ...]
    all_gaps: dict[str, tuple[str, ...]]

    def __post_init__(self) -> None:
        object.__setattr__(self, "reports", tuple(self.reports))
        object.__setattr__(
            self,
            "all_gaps",
            {hero: tuple(items) for hero, items in dict(self.all_gaps).items()},
        )


def assert_no_unfounded_damage_pct(texts: Iterable[str]) -> None:
    """Verify no output text fabricates exact damage or DPS percentage gains."""
    for text in texts:
        if not isinstance(text, str) or not text:
            continue
        for pattern in _UNFOUNDED_DAMAGE_PCT_PATTERNS:
            match = pattern.search(text)
            if match:
                raise ValueError(
                    f"检测到无依据的精确伤害/DPS 百分比表述 {match.group(0)!r}，原文：{text!r}"
                )


def _format_npc_result(npc_id: str, status: str, action: str, risk_warning: str | None) -> str:
    base = f"{npc_id}[{status}]: {action}"
    if risk_warning:
        return f"{base}（风险：{risk_warning}）"
    return base


def _missing_route_recipes(items: Sequence[str], graph: RecipeGraph) -> tuple[str, ...]:
    missing: list[str] = []
    seen: set[str] = set()
    for item in items:
        norm = normalize_entity_id(item)
        if norm in seen:
            continue
        seen.add(norm)
        if graph.resolve_id(item) not in graph.direct_purchases and not graph.routes_for(item):
            missing.append(item)
    return tuple(missing)


def _collect_hero_gaps(
    profile: HeroProfile,
    *,
    active_items: Sequence[str],
    route_gaps: Sequence[str],
    recipe_graph: RecipeGraph,
    snapshot: Mapping[str, Any] | None,
    patch_conflict: bool,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Collect explicit Chinese gap tags (缺配方 / 低样本 / 补丁冲突) and degradation notes."""
    gaps: list[str] = []
    notes: list[str] = list(profile.degradation_notes)

    missing_items = _missing_route_recipes(active_items, recipe_graph)
    if missing_items:
        preview = "、".join(missing_items[:4])
        suffix = f" 等 {len(missing_items)} 件" if len(missing_items) > 4 else ""
        gap_msg = f"缺配方：当前配方图未覆盖 {preview}{suffix}，合成需结合局内商店核对"
        gaps.append(gap_msg)
        notes.append(gap_msg)

    # Check low sample from snapshot or profile degradation notes
    low_sample_detected = False
    if snapshot is not None and isinstance(snapshot.get("heroes"), Mapping):
        hero_blob = snapshot["heroes"].get(profile.hero_id)
        if not isinstance(hero_blob, Mapping):
            low_sample_detected = True
            msg = f"低样本：快照缺少 {profile.hero_id} 统计数据，已降级为内置模板建议"
            gaps.append(msg)
            notes.append(msg)
        else:
            ms = hero_blob.get("ms") if isinstance(hero_blob.get("ms"), Mapping) else {}
            dp = hero_blob.get("dp") if isinstance(hero_blob.get("dp"), Mapping) else {}
            ms_sample = ms.get("sample")
            dp_sample = dp.get("sample")
            if isinstance(ms_sample, (int, float)) and not isinstance(ms_sample, bool) and ms_sample < LOW_SAMPLE_THRESHOLD:
                low_sample_detected = True
                msg = f"低样本：MidwayStats 样本量 {int(ms_sample)} 低于 {LOW_SAMPLE_THRESHOLD}，主备路线仅作保守参考"
                gaps.append(msg)
                notes.append(msg)
            if isinstance(dp_sample, (int, float)) and not isinstance(dp_sample, bool) and dp_sample < LOW_SAMPLE_THRESHOLD:
                low_sample_detected = True
                msg = f"低样本：DotaCounterPick 样本量 {int(dp_sample)} 低于 {LOW_SAMPLE_THRESHOLD}，备选参考按降级处理"
                gaps.append(msg)
                notes.append(msg)

    if not low_sample_detected:
        for note in profile.degradation_notes:
            if "样本" in note:
                gaps.append(f"低样本：{note}")
                break

    if patch_conflict:
        msg = "补丁冲突：检测到数据与当前版本存在补丁冲突，已降级为保守路线与实机核对提示"
        gaps.append(msg)
        notes.append(msg)
    else:
        for note in profile.degradation_notes:
            if "补丁" in note or "跨度" in note or "冲突" in note:
                gaps.append(f"补丁冲突：{note}")
                break

    for raw_gap in route_gaps:
        if "补丁" in raw_gap and not any("补丁冲突" in g for g in gaps):
            gaps.append(f"补丁冲突：{raw_gap}")
        elif "配方" in raw_gap and not any("缺配方" in g for g in gaps):
            gaps.append(f"缺配方：{raw_gap}")
        elif "样本" in raw_gap and not any("低样本" in g for g in gaps):
            gaps.append(f"低样本：{raw_gap}")

    return tuple(dict.fromkeys(gaps)), tuple(dict.fromkeys(notes))


def _pick_teammates(hero_id: str, catalog: Mapping[str, HeroProfile]) -> tuple[str, ...]:
    """Pick 3 distinct teammates for a full 4-hero team check in primary replay."""
    preferred = ("legion-commander", "sniper", "oracle", "mars", "crystal-maiden", "dazzle")
    chosen: list[str] = []
    for candidate in preferred:
        if candidate != hero_id and candidate in catalog and candidate not in chosen:
            chosen.append(candidate)
        if len(chosen) == 3:
            break
    if len(chosen) < 3:
        for candidate in catalog:
            if candidate != hero_id and candidate not in chosen:
                chosen.append(candidate)
            if len(chosen) == 3:
                break
    return tuple(chosen)


def _collect_report_texts(report: HeroReplayReport) -> list[str]:
    texts: list[str] = []
    for step in report.steps:
        texts.append(step.advice_summary)
        texts.extend(step.npc_results)
        texts.extend(step.gaps)
    texts.extend(report.gaps)
    texts.extend(report.degradation_notes)
    return texts


def _replay_hero_with_catalog(
    hero_id: str,
    mode: str,
    *,
    catalog: Mapping[str, HeroProfile],
    snapshot: Mapping[str, Any] | None,
    recipe_graph: RecipeGraph,
    patch_conflict: bool = False,
    delivery_failed: bool = False,
) -> HeroReplayReport:
    if mode not in VALID_REPLAY_MODES:
        raise ValueError(f"mode must be one of {sorted(VALID_REPLAY_MODES)}, got {mode!r}")

    profile = get_hero_profile(
        hero_id,
        snapshot=snapshot,
        catalog=catalog,
        recipe_graph=recipe_graph,
    )

    steps: list[ReplayStepReport] = []
    all_route_gaps: list[str] = []
    invariants_ok = True

    if mode == "primary":
        difficulty = 5
        hidden = HiddenRouteProgress(intent=False)
        primary_souvenir = profile.primary_route.souvenir_triggers[0]
        teammates = _pick_teammates(profile.hero_id, catalog)
        team_eval = evaluate_team(profile.hero_id, teammates, catalog=catalog)

        # R0: hero_select + furball_opening confirming primary souvenir + team evaluation
        r0_trigger = evaluate_round_trigger(room=0, stage="hero_select", difficulty=difficulty, hidden=hidden)
        r0_npc = evaluate_npc(
            "furball_opening",
            NpcContext(
                room=0,
                stage="hero_select",
                difficulty=difficulty,
                fields={"offered_souvenirs": [primary_souvenir], "primary_match": True},
            ),
        )
        r0_route = select_route(
            profile,
            confirmed_souvenir=primary_souvenir,
            distinct_shop_misses=0,
            team_assessment=team_eval,
            recipe_graph=recipe_graph,
            patch_conflict=patch_conflict,
        )
        all_route_gaps.extend(r0_route.gaps)
        invariants_ok &= (
            r0_route.active_route.route_id == profile.primary_route.route_id
            and not r0_route.switched_to_backup
            and not r0_trigger.hide_overlay
            and r0_npc.status == "present"
        )
        steps.append(
            ReplayStepReport(
                room=0,
                stage="hero_select",
                active_route_id=r0_route.active_route.route_id,
                switched_to_backup=r0_route.switched_to_backup,
                hide_overlay=r0_trigger.hide_overlay,
                advice_summary=(
                    f"R0 选人与开局定线：{profile.name_zh} 确认主线 {r0_route.active_route.name}，"
                    f"首件纪念品 {primary_souvenir}；队伍评估：{'；'.join(team_eval.guidance)}"
                ),
                npc_results=(
                    _format_npc_result(r0_npc.npc_id, r0_npc.status, r0_npc.action, r0_npc.risk_warning),
                ),
                gaps=r0_route.gaps,
                close_shop_card=r0_trigger.close_shop_card,
            )
        )

        # R1: shop / book check
        r1_trigger = evaluate_round_trigger(room=1, stage="rest", difficulty=difficulty, hidden=hidden)
        r1_shop = evaluate_npc("bristleback_shop", NpcContext(room=1, stage="rest", difficulty=difficulty, gold=950))
        r1_rubick = evaluate_npc("rubick", NpcContext(room=1, stage="rest", difficulty=difficulty, has_book=False))
        invariants_ok &= not hidden.needs_book_reserve(1, difficulty) and not r1_trigger.hide_overlay
        steps.append(
            ReplayStepReport(
                room=1,
                stage="rest",
                active_route_id=r0_route.active_route.route_id,
                switched_to_backup=False,
                hide_overlay=r1_trigger.hide_overlay,
                advice_summary=(
                    f"R1 商店与门票核对：常规难 {difficulty} 无需为拉比克的书预留资金，"
                    f"优先补齐过渡件（关键组件：{', '.join(profile.primary_route.key_components[:2])}）"
                ),
                npc_results=(
                    _format_npc_result(r1_shop.npc_id, r1_shop.status, r1_shop.action, r1_shop.risk_warning),
                    _format_npc_result(r1_rubick.npc_id, r1_rubick.status, r1_rubick.action, r1_rubick.risk_warning),
                ),
                gaps=(),
                close_shop_card=r1_trigger.close_shop_card,
            )
        )

        # R4: post_battle closes shop card + furball_post_boss
        r4_trigger = evaluate_round_trigger(room=4, stage="post_battle", difficulty=difficulty, hidden=hidden)
        r4_npc = evaluate_npc(
            "furball_post_boss",
            NpcContext(
                room=4,
                stage="post_battle",
                difficulty=difficulty,
                fields={"core_souvenir_aligned": True},
            ),
        )
        invariants_ok &= r4_trigger.close_shop_card is True and not r4_trigger.hide_overlay
        steps.append(
            ReplayStepReport(
                room=4,
                stage="post_battle",
                active_route_id=r0_route.active_route.route_id,
                switched_to_backup=False,
                hide_overlay=r4_trigger.hide_overlay,
                advice_summary="R4 首领战后：关闭普通商店卡，优先强化已契合的核心纪念品并核对护蛋结算",
                npc_results=(
                    _format_npc_result(r4_npc.npc_id, r4_npc.status, r4_npc.action, r4_npc.risk_warning),
                ),
                gaps=(),
                close_shop_card=r4_trigger.close_shop_card,
            )
        )

        # R6: shop with primary target + budget check
        r6_trigger = evaluate_round_trigger(room=6, stage="rest", difficulty=difficulty, hidden=hidden)
        r6_route = select_route(
            profile,
            confirmed_souvenir=primary_souvenir,
            distinct_shop_misses=0,
            team_assessment=team_eval,
            recipe_graph=recipe_graph,
            patch_conflict=patch_conflict,
        )
        all_route_gaps.extend(r6_route.gaps)
        primary_target = r6_route.adjusted_targets[0] if r6_route.adjusted_targets else profile.primary_route.key_items[0]
        r6_budget = plan_budget(
            BudgetContext(
                room=6,
                gold=2100,
                free_slots=3,
                offers=(
                    BudgetOffer(
                        slot_id="s1",
                        entity_id=normalize_entity_id(primary_target),
                        price=1600,
                        priority=9.0,
                        label=primary_target,
                    ),
                ),
                refresh_cost=100,
            ),
            recipe_graph=recipe_graph,
        )
        r6_shop = evaluate_npc("bristleback_shop", NpcContext(room=6, stage="rest", difficulty=difficulty, gold=2100))
        invariants_ok &= (
            r6_route.active_route.route_id == profile.primary_route.route_id
            and not r6_route.switched_to_backup
            and r6_budget.primary.stops_before_rng
        )
        steps.append(
            ReplayStepReport(
                room=6,
                stage="rest",
                active_route_id=r6_route.active_route.route_id,
                switched_to_backup=r6_route.switched_to_backup,
                hide_overlay=r6_trigger.hide_overlay,
                advice_summary=f"R6 商店与预算决策：保持主线 {r6_route.active_route.name}；预算首选：{r6_budget.primary.summary}",
                npc_results=(
                    _format_npc_result(r6_shop.npc_id, r6_shop.status, r6_shop.action, r6_shop.risk_warning),
                ),
                gaps=r6_route.gaps,
                close_shop_card=r6_trigger.close_shop_card,
            )
        )

        # R8: stash risk check via slick_stash (R8 -> R10 spanning R9 boss)
        r8_trigger = evaluate_round_trigger(
            room=8,
            stage="rest",
            difficulty=difficulty,
            hidden=hidden,
            has_unique_save_or_boots=True,
        )
        r8_stash = evaluate_npc(
            "slick_stash",
            NpcContext(room=8, stage="rest", difficulty=difficulty, has_unique_mobility_or_save=True),
        )
        invariants_ok &= (
            r8_stash.expected_return_room == 10
            and r8_stash.risk_warning is not None
            and "R9" in r8_stash.risk_warning
        )
        steps.append(
            ReplayStepReport(
                room=8,
                stage="rest",
                active_route_id=r6_route.active_route.route_id,
                switched_to_backup=False,
                hide_overlay=r8_trigger.hide_overlay,
                advice_summary="R8 寄存跨首领风险核查：老滑头两关后预计 R10 归还，跨越 R9 首领战，禁止寄存唯一保命或移速装备",
                npc_results=(
                    _format_npc_result(r8_stash.npc_id, r8_stash.status, r8_stash.action, r8_stash.risk_warning),
                ),
                gaps=(),
                close_shop_card=r8_trigger.close_shop_card,
            )
        )

        # R11: super_frog socket check
        r11_items = (
            SocketedItem(
                uid="carrier_1",
                entity_id=normalize_entity_id(primary_target),
                location="main",
                socket_capacity=2,
                augments=(SocketAugment(slot_index=0, augment_id="core_aug_1", rarity="rare"),),
            ),
        )
        r11_sockets = assess_sockets_and_curses(room=11, items=r11_items, frog_used=False)
        r11_trigger = evaluate_round_trigger(
            room=11,
            stage="rest",
            difficulty=difficulty,
            hidden=hidden,
            frog_used=False,
            empty_sockets=1,
        )
        r11_frog = evaluate_npc(
            "super_frog",
            NpcContext(room=11, stage="rest", difficulty=difficulty, compatible_empty_sockets=1),
        )
        invariants_ok &= r11_sockets.remind_reserve_slot_for_frog and r11_frog.status == "present"
        steps.append(
            ReplayStepReport(
                room=11,
                stage="rest",
                active_route_id=r6_route.active_route.route_id,
                switched_to_backup=False,
                hide_overlay=r11_trigger.hide_overlay,
                advice_summary=f"R11 孔位与超绝蛙核对：{r11_sockets.frog_message or r11_frog.action}",
                npc_results=(
                    _format_npc_result(r11_frog.npc_id, r11_frog.status, r11_frog.action, r11_frog.risk_warning),
                ),
                gaps=(),
                close_shop_card=r11_trigger.close_shop_card,
            )
        )

        # R13 pre_battle: life / curse / ticket check
        r13_items = (
            SocketedItem(
                uid="bp_cursed",
                entity_id="transition_item",
                location="backpack",
                socket_capacity=1,
                augments=(SocketAugment(slot_index=0, augment_id="eldritch_drain", eldritch=True),),
            ),
        )
        r13_sockets = assess_sockets_and_curses(
            room=13,
            items=r13_items,
            frog_used=True,
            curses=(CurseStatus(curse_id="clock_curse", name="发条诅咒", location="status_bar"),),
            missing_life=True,
            life_price=800,
            life_discounted=True,
            cleanse_price=500,
        )
        r13_budget = plan_budget(
            BudgetContext(
                room=13,
                gold=1900,
                free_slots=2,
                reserves=(
                    ReserveRequirement(kind="buy_life", label="补命", cost=800, already_discounted=True, mandatory=True),
                    ReserveRequirement(kind="cleanse", label="净化诅咒", cost=500, mandatory=True),
                ),
                refresh_cost=100,
                discount_rate=0.2,
            ),
            recipe_graph=recipe_graph,
        )
        r13_trigger = evaluate_round_trigger(
            room=13,
            stage="pre_battle",
            difficulty=difficulty,
            hidden=hidden,
            frog_used=True,
            missing_lives=1,
        )
        r13_pogo = evaluate_npc(
            "pogo",
            NpcContext(room=13, stage="pre_battle", difficulty=difficulty, has_eldritch_curse=True),
        )
        invariants_ok &= (
            not r13_sockets.remind_reserve_slot_for_frog
            and bool(r13_sockets.curse_actions)
            and r13_sockets.life_action is not None
            and r13_budget.primary.stops_before_rng
        )
        steps.append(
            ReplayStepReport(
                room=13,
                stage="pre_battle",
                active_route_id=r6_route.active_route.route_id,
                switched_to_backup=False,
                hide_overlay=r13_trigger.hide_overlay,
                advice_summary=(
                    f"R13 终局战前核查：补命与净化分项结算（{r13_budget.primary.summary}），"
                    f"已使用超绝蛙不再提醒留孔"
                ),
                npc_results=(
                    _format_npc_result(r13_pogo.npc_id, r13_pogo.status, r13_pogo.action, r13_pogo.risk_warning),
                ),
                gaps=(),
                close_shop_card=r13_trigger.close_shop_card,
            )
        )

        # R13 combat: overlay MUST hide
        r13_combat = evaluate_round_trigger(room=13, stage="combat", difficulty=difficulty, hidden=hidden)
        invariants_ok &= r13_combat.hide_overlay is True and r13_combat.close_shop_card is True
        steps.append(
            ReplayStepReport(
                room=13,
                stage="combat",
                active_route_id=r6_route.active_route.route_id,
                switched_to_backup=False,
                hide_overlay=r13_combat.hide_overlay,
                advice_summary="R13 战斗阶段：覆盖层自动收起，不干扰操作",
                npc_results=(),
                gaps=(),
                close_shop_card=r13_combat.close_shop_card,
            )
        )

        # R14 pre_battle: regular endgame branch
        r14_trigger = evaluate_round_trigger(room=14, stage="pre_battle", difficulty=difficulty, hidden=hidden)
        invariants_ok &= r14_trigger.endgame_branch == BRANCH_REGULAR and not r14_trigger.hide_overlay
        steps.append(
            ReplayStepReport(
                room=14,
                stage="pre_battle",
                active_route_id=r6_route.active_route.route_id,
                switched_to_backup=False,
                hide_overlay=r14_trigger.hide_overlay,
                advice_summary=f"R14 常规终局首领备战：{r14_trigger.checklist[0]}",
                npc_results=(),
                gaps=(),
                close_shop_card=r14_trigger.close_shop_card,
            )
        )

        final_route = r6_route.active_route
        endgame_branch = r14_trigger.endgame_branch

    else:
        # Deviation mode: partial team + 1 miss holds + 2 distinct misses pivot to backup
        # + route_locked=True resistance check + difficulty=6 hidden route (R1 -> R13 rubick -> R16 or fallback R14-15)
        difficulty = 6
        primary_souvenir = profile.primary_route.souvenir_triggers[0]
        team_eval = evaluate_team(
            profile.hero_id,
            teammates=(),
            allied_auras=("Assault Cuirass",),
            catalog=catalog,
        )
        invariants_ok &= (
            not team_eval.is_full_team
            and "Assault Cuirass" in team_eval.aura_penalties
            and team_eval.aura_penalties["Assault Cuirass"] < 0
        )

        # R0: hero_select with incomplete team & confirmed allied aura
        r0_hidden = HiddenRouteProgress(intent=True)
        r0_trigger = evaluate_round_trigger(room=0, stage="hero_select", difficulty=difficulty, hidden=r0_hidden)
        r0_npc = evaluate_npc(
            "furball_opening",
            NpcContext(
                room=0,
                stage="hero_select",
                difficulty=difficulty,
                fields={"offered_souvenirs": [primary_souvenir], "primary_match": True},
            ),
        )
        r0_route = select_route(
            profile,
            confirmed_souvenir=primary_souvenir,
            distinct_shop_misses=0,
            team_assessment=team_eval,
            recipe_graph=recipe_graph,
            patch_conflict=patch_conflict,
        )
        all_route_gaps.extend(r0_route.gaps)
        invariants_ok &= r0_route.active_route.route_id == profile.primary_route.route_id and not r0_route.switched_to_backup
        steps.append(
            ReplayStepReport(
                room=0,
                stage="hero_select",
                active_route_id=r0_route.active_route.route_id,
                switched_to_backup=r0_route.switched_to_backup,
                hide_overlay=r0_trigger.hide_overlay,
                advice_summary=(
                    f"R0 偏离路线开局（难 {difficulty} 隐藏意向）：队伍未填满仅提示分工并记录已确认强袭光环，"
                    f"暂走主线 {r0_route.active_route.name}"
                ),
                npc_results=(
                    _format_npc_result(r0_npc.npc_id, r0_npc.status, r0_npc.action, r0_npc.risk_warning),
                ),
                gaps=r0_route.gaps,
                close_shop_card=r0_trigger.close_shop_card,
            )
        )

        # R1: scroll != book check + 1 shop miss keeps primary
        r1_hidden = HiddenRouteProgress(intent=True, has_scroll_only=True)
        r1_trigger = evaluate_round_trigger(room=1, stage="rest", difficulty=difficulty, hidden=r1_hidden)
        r1_rubick = evaluate_npc(
            "rubick",
            NpcContext(
                room=1,
                stage="rest",
                difficulty=difficulty,
                has_book=False,
                fields={"has_scroll_only": True},
            ),
        )
        r1_route = select_route(
            profile,
            confirmed_souvenir=primary_souvenir,
            distinct_shop_misses=1,
            team_assessment=team_eval,
            recipe_graph=recipe_graph,
            patch_conflict=patch_conflict,
        )
        all_route_gaps.extend(r1_route.gaps)
        invariants_ok &= (
            r1_hidden.needs_book_reserve(1, difficulty) is True
            and not r1_hidden.ticket_confirmed
            and r1_route.active_route.route_id == profile.primary_route.route_id
            and not r1_route.switched_to_backup
        )
        steps.append(
            ReplayStepReport(
                room=1,
                stage="rest",
                active_route_id=r1_route.active_route.route_id,
                switched_to_backup=r1_route.switched_to_backup,
                hide_overlay=r1_trigger.hide_overlay,
                advice_summary="R1 核对：仅持卷轴不算拉比克的书，继续预留书钱；首次商店未出主件暂保持主线观察",
                npc_results=(
                    _format_npc_result(r1_rubick.npc_id, r1_rubick.status, r1_rubick.action, r1_rubick.risk_warning),
                ),
                gaps=r1_route.gaps,
                close_shop_card=r1_trigger.close_shop_card,
            )
        )

        # R4: post_battle closes shop card + misaligned post-boss souvenir
        r4_hidden = HiddenRouteProgress(intent=True, has_book=True)
        r4_trigger = evaluate_round_trigger(room=4, stage="post_battle", difficulty=difficulty, hidden=r4_hidden)
        r4_npc = evaluate_npc(
            "furball_post_boss",
            NpcContext(
                room=4,
                stage="post_battle",
                difficulty=difficulty,
                fields={"core_souvenir_aligned": False},
            ),
        )
        invariants_ok &= r4_trigger.close_shop_card is True and not r4_hidden.needs_book_reserve(4, difficulty)
        steps.append(
            ReplayStepReport(
                room=4,
                stage="post_battle",
                active_route_id=r1_route.active_route.route_id,
                switched_to_backup=False,
                hide_overlay=r4_trigger.hide_overlay,
                advice_summary="R4 首领战后：关闭普通商店卡，已持拉比克的书停止重复留钱，纪念品偏离提示可择机更换",
                npc_results=(
                    _format_npc_result(r4_npc.npc_id, r4_npc.status, r4_npc.action, r4_npc.risk_warning),
                ),
                gaps=(),
                close_shop_card=r4_trigger.close_shop_card,
            )
        )

        # R6: 2 distinct shop misses -> switch to backup_route (+ dedicated route_locked=True resistance check)
        r6_hidden = HiddenRouteProgress(intent=True, has_book=True)
        r6_trigger = evaluate_round_trigger(room=6, stage="rest", difficulty=difficulty, hidden=r6_hidden)
        r6_route = select_route(
            profile,
            confirmed_souvenir=primary_souvenir,
            distinct_shop_misses=2,
            route_locked=False,
            team_assessment=team_eval,
            recipe_graph=recipe_graph,
            patch_conflict=patch_conflict,
        )
        locked_check = select_route(
            profile,
            confirmed_souvenir=primary_souvenir,
            distinct_shop_misses=2,
            route_locked=True,
            locked_route_id=profile.primary_route.route_id,
            team_assessment=team_eval,
            recipe_graph=recipe_graph,
            patch_conflict=patch_conflict,
        )
        all_route_gaps.extend(r6_route.gaps)
        invariants_ok &= (
            r6_route.switched_to_backup is True
            and r6_route.active_route.route_id == profile.backup_route.route_id
            and locked_check.switched_to_backup is False
            and locked_check.active_route.route_id == profile.primary_route.route_id
            and locked_check.pivot_suggested is True
        )
        backup_target = r6_route.adjusted_targets[0] if r6_route.adjusted_targets else profile.backup_route.key_items[0]
        r6_budget = plan_budget(
            BudgetContext(
                room=6,
                gold=1450,
                free_slots=2,
                offers=(
                    BudgetOffer(
                        slot_id="s1",
                        entity_id=normalize_entity_id(backup_target),
                        price=1200,
                        priority=8.0,
                        label=backup_target,
                    ),
                ),
                refresh_cost=100,
            ),
            recipe_graph=recipe_graph,
        )
        steps.append(
            ReplayStepReport(
                room=6,
                stage="rest",
                active_route_id=r6_route.active_route.route_id,
                switched_to_backup=r6_route.switched_to_backup,
                hide_overlay=r6_trigger.hide_overlay,
                advice_summary=(
                    f"R6 连续 2 次不同商店未见主件：切换至备选路线 {r6_route.active_route.name}；"
                    f"锁定校验通过（route_locked=True 保持主线不自动切）；预算首选：{r6_budget.primary.summary}"
                ),
                npc_results=(),
                gaps=r6_route.gaps,
                close_shop_card=r6_trigger.close_shop_card,
            )
        )

        # R8: slick_stash + fortuna threshold check
        r8_trigger = evaluate_round_trigger(
            room=8,
            stage="rest",
            difficulty=difficulty,
            hidden=r6_hidden,
            has_unique_save_or_boots=True,
        )
        r8_stash = evaluate_npc(
            "slick_stash",
            NpcContext(room=8, stage="rest", difficulty=difficulty, has_unique_mobility_or_save=True),
        )
        r8_fortuna = evaluate_npc(
            "fortuna",
            NpcContext(
                room=8,
                stage="rest",
                difficulty=difficulty,
                target_threshold_gap=200,
                fields={"guaranteed_gold": 300},
            ),
        )
        invariants_ok &= r8_stash.expected_return_room == 10 and r8_fortuna.status == "present"
        steps.append(
            ReplayStepReport(
                room=8,
                stage="rest",
                active_route_id=r6_route.active_route.route_id,
                switched_to_backup=True,
                hide_overlay=r8_trigger.hide_overlay,
                advice_summary="R8 偏离中期核对：警示老滑头跨 R9 寄存风险，核对福尔图娜保底是否跨过备选件购买门槛",
                npc_results=(
                    _format_npc_result(r8_stash.npc_id, r8_stash.status, r8_stash.action, r8_stash.risk_warning),
                    _format_npc_result(r8_fortuna.npc_id, r8_fortuna.status, r8_fortuna.action, r8_fortuna.risk_warning),
                ),
                gaps=(),
                close_shop_card=r8_trigger.close_shop_card,
            )
        )

        # R11: super_frog with 0 empty sockets warning
        r11_items = (
            SocketedItem(
                uid="carrier_full",
                entity_id=normalize_entity_id(backup_target),
                location="main",
                socket_capacity=1,
                augments=(SocketAugment(slot_index=0, augment_id="filled_aug_1", rarity="rare"),),
            ),
        )
        r11_sockets = assess_sockets_and_curses(room=11, items=r11_items, frog_used=False)
        r11_trigger = evaluate_round_trigger(
            room=11,
            stage="rest",
            difficulty=difficulty,
            hidden=r6_hidden,
            frog_used=False,
            empty_sockets=0,
        )
        r11_frog = evaluate_npc(
            "super_frog",
            NpcContext(room=11, stage="rest", difficulty=difficulty, compatible_empty_sockets=0),
        )
        invariants_ok &= (
            r11_sockets.remind_reserve_slot_for_frog
            and not r11_sockets.can_direct_socket["carrier_full"]
            and r11_frog.risk_warning is not None
        )
        steps.append(
            ReplayStepReport(
                room=11,
                stage="rest",
                active_route_id=r6_route.active_route.route_id,
                switched_to_backup=True,
                hide_overlay=r11_trigger.hide_overlay,
                advice_summary=f"R11 满孔警示：{r11_sockets.frog_message or r11_frog.action}",
                npc_results=(
                    _format_npc_result(r11_frog.npc_id, r11_frog.status, r11_frog.action, r11_frog.risk_warning),
                ),
                gaps=(),
                close_shop_card=r11_trigger.close_shop_card,
            )
        )

        # R13 pre_battle: Rubick delivery (or delivery_failed fallback)
        if delivery_failed:
            r13_hidden = HiddenRouteProgress(intent=True, has_book=True, delivery_failed=True)
            r13_rubick = evaluate_npc(
                "rubick",
                NpcContext(room=13, stage="pre_battle", difficulty=difficulty, has_book=True, completed=False),
            )
            r13_summary = "R13 拉比克交书失败：保留常规 R14–R15 首领备战建议，不切入 R16 隐藏分支"
        else:
            r13_hidden = HiddenRouteProgress(intent=True, has_book=True, book_delivered=True)
            r13_rubick = evaluate_npc(
                "rubick",
                NpcContext(room=13, stage="pre_battle", difficulty=difficulty, has_book=True, completed=True),
            )
            # Also verify delivery_failed fallback invariant explicitly
            fallback_check = HiddenRouteProgress(intent=True, has_book=True, delivery_failed=True)
            invariants_ok &= fallback_check.active_endgame_branch(14, difficulty) == BRANCH_REGULAR
            r13_summary = "R13 拉比克交书完成：待核对隐藏传送结果（已校验交书失败时回退常规 R14–R15 建议）"

        r13_trigger = evaluate_round_trigger(
            room=13,
            stage="pre_battle",
            difficulty=difficulty,
            hidden=r13_hidden,
            frog_used=True,
        )
        steps.append(
            ReplayStepReport(
                room=13,
                stage="pre_battle",
                active_route_id=r6_route.active_route.route_id,
                switched_to_backup=True,
                hide_overlay=r13_trigger.hide_overlay,
                advice_summary=r13_summary,
                npc_results=(
                    _format_npc_result(r13_rubick.npc_id, r13_rubick.status, r13_rubick.action, r13_rubick.risk_warning),
                ),
                gaps=(),
                close_shop_card=r13_trigger.close_shop_card,
            )
        )

        # R13 combat: overlay MUST hide
        r13_combat = evaluate_round_trigger(room=13, stage="combat", difficulty=difficulty, hidden=r13_hidden)
        invariants_ok &= r13_combat.hide_overlay is True and r13_combat.close_shop_card is True
        steps.append(
            ReplayStepReport(
                room=13,
                stage="combat",
                active_route_id=r6_route.active_route.route_id,
                switched_to_backup=True,
                hide_overlay=r13_combat.hide_overlay,
                advice_summary="R13 战斗阶段：覆盖层自动收起，等待战斗结束核对传送结果",
                npc_results=(),
                gaps=(),
                close_shop_card=r13_combat.close_shop_card,
            )
        )

        # Endgame branch: R16 hidden branch directly (or R14 regular fallback if delivery_failed)
        if delivery_failed:
            end_trigger = evaluate_round_trigger(room=14, stage="pre_battle", difficulty=difficulty, hidden=r13_hidden)
            invariants_ok &= end_trigger.endgame_branch == BRANCH_REGULAR and not end_trigger.hide_overlay
            steps.append(
                ReplayStepReport(
                    room=14,
                    stage="pre_battle",
                    active_route_id=r6_route.active_route.route_id,
                    switched_to_backup=True,
                    hide_overlay=end_trigger.hide_overlay,
                    advice_summary=f"R14 常规终局回退（交书失败）：{end_trigger.checklist[0]}",
                    npc_results=(),
                    gaps=(),
                    close_shop_card=end_trigger.close_shop_card,
                )
            )
        else:
            r16_hidden = HiddenRouteProgress(
                intent=True,
                has_book=True,
                book_delivered=True,
                teleported_hidden=True,
            )
            end_trigger = evaluate_round_trigger(room=16, stage="pre_battle", difficulty=difficulty, hidden=r16_hidden)
            invariants_ok &= end_trigger.endgame_branch == BRANCH_HIDDEN and not end_trigger.hide_overlay
            steps.append(
                ReplayStepReport(
                    room=16,
                    stage="pre_battle",
                    active_route_id=r6_route.active_route.route_id,
                    switched_to_backup=True,
                    hide_overlay=end_trigger.hide_overlay,
                    advice_summary=f"R16 独立隐藏首领分支：{end_trigger.checklist[0]}",
                    npc_results=(),
                    gaps=(),
                    close_shop_card=end_trigger.close_shop_card,
                )
            )

        final_route = r6_route.active_route
        endgame_branch = end_trigger.endgame_branch

    gaps, degradation_notes = _collect_hero_gaps(
        profile,
        active_items=final_route.key_items,
        route_gaps=all_route_gaps,
        recipe_graph=recipe_graph,
        snapshot=snapshot,
        patch_conflict=patch_conflict,
    )

    provisional = HeroReplayReport(
        hero_id=profile.hero_id,
        mode=mode,
        steps=tuple(steps),
        final_route_id=final_route.route_id,
        endgame_branch=endgame_branch,
        gaps=gaps,
        degradation_notes=degradation_notes,
        passed=bool(invariants_ok),
    )
    assert_no_unfounded_damage_pct(_collect_report_texts(provisional))
    return provisional


def replay_hero(
    hero_id: str,
    mode: str,
    *,
    snapshot: Mapping[str, Any] | None = None,
    recipe_graph: RecipeGraph | None = None,
    patch_conflict: bool = False,
    delivery_failed: bool = False,
) -> HeroReplayReport:
    """Replay a full primary or deviation trajectory for a single hero."""
    graph = default_recipe_graph() if recipe_graph is None else recipe_graph
    catalog = build_hero_catalog(snapshot, recipe_graph=graph)
    return _replay_hero_with_catalog(
        hero_id,
        mode,
        catalog=catalog,
        snapshot=snapshot,
        recipe_graph=graph,
        patch_conflict=patch_conflict,
        delivery_failed=delivery_failed,
    )


def replay_all_heroes(
    *,
    snapshot: Mapping[str, Any] | None = None,
    recipe_graph: RecipeGraph | None = None,
    patch_conflict: bool = False,
) -> AllHeroesReplaySummary:
    """Replay BOTH primary and deviation trajectories for all 31 heroes (62 total)."""
    graph = default_recipe_graph() if recipe_graph is None else recipe_graph
    catalog = build_hero_catalog(snapshot, recipe_graph=graph)

    reports: list[HeroReplayReport] = []
    all_gaps: dict[str, tuple[str, ...]] = {}
    all_texts: list[str] = []

    for hero_id in catalog:
        primary_rep = _replay_hero_with_catalog(
            hero_id,
            "primary",
            catalog=catalog,
            snapshot=snapshot,
            recipe_graph=graph,
            patch_conflict=patch_conflict,
        )
        deviation_rep = _replay_hero_with_catalog(
            hero_id,
            "deviation",
            catalog=catalog,
            snapshot=snapshot,
            recipe_graph=graph,
            patch_conflict=patch_conflict,
        )
        reports.append(primary_rep)
        reports.append(deviation_rep)
        all_texts.extend(_collect_report_texts(primary_rep))
        all_texts.extend(_collect_report_texts(deviation_rep))
        merged_gaps = tuple(dict.fromkeys((*primary_rep.gaps, *deviation_rep.gaps)))
        if merged_gaps:
            all_gaps[hero_id] = merged_gaps

    assert_no_unfounded_damage_pct(all_texts)

    passed_replays = sum(1 for rep in reports if rep.passed)
    return AllHeroesReplaySummary(
        hero_count=len(catalog),
        total_replays=len(reports),
        passed_replays=passed_replays,
        reports=tuple(reports),
        all_gaps=all_gaps,
    )


def summarize_to_dict(summary: AllHeroesReplaySummary) -> dict[str, Any]:
    """Convert AllHeroesReplaySummary to a concise JSON-serializable summary dict."""
    gap_counts = {
        "缺配方": 0,
        "低样本": 0,
        "补丁冲突": 0,
    }
    for hero_gaps in summary.all_gaps.values():
        for tag in gap_counts:
            if any(tag in g for g in hero_gaps):
                gap_counts[tag] += 1

    return {
        "hero_count": summary.hero_count,
        "total_replays": summary.total_replays,
        "passed_replays": summary.passed_replays,
        "all_passed": summary.passed_replays == summary.total_replays,
        "heroes_with_gaps": len(summary.all_gaps),
        "gap_counts": gap_counts,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point supporting ``python -m midway.engine.replay_v08 --summary``."""
    parser = argparse.ArgumentParser(
        description="Midway Advisor v0.8 31-hero primary & deviation replay runner"
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="Run all 31 heroes x 2 routes and print concise JSON summary.",
    )
    parser.add_argument(
        "--patch-conflict",
        action="store_true",
        help="Simulate a patch conflict to surface explicit patch-conflict gaps.",
    )
    args = parser.parse_args(argv)
    summary = replay_all_heroes(patch_conflict=args.patch_conflict)
    payload = summarize_to_dict(summary)
    if not args.summary:
        payload["all_gaps"] = {hero: list(items) for hero, items in summary.all_gaps.items()}
    print(json.dumps(payload, ensure_ascii=True, indent=2))
    return 0 if payload["all_passed"] else 1


__all__ = [
    "VALID_REPLAY_MODES",
    "ReplayStepReport",
    "HeroReplayReport",
    "AllHeroesReplaySummary",
    "assert_no_unfounded_damage_pct",
    "replay_hero",
    "replay_all_heroes",
    "summarize_to_dict",
    "main",
]

if __name__ == "__main__":
    sys.exit(main())
