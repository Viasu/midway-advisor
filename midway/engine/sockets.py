"""Sockets, augments, dismantle impact analysis, frog-slot & curse/cleanse rules (v0.7 T19)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


def _validate_non_empty_str(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _validate_non_negative_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


def _get_field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


@dataclass(frozen=True)
class SocketAugment:
    """An augment (or eldritch negative effect) placed in a specific item socket."""

    slot_index: int
    augment_id: str
    rarity: str = "common"
    skill_target: str | None = None
    eldritch: bool = False
    cleansed: bool = False

    def __post_init__(self) -> None:
        _validate_non_negative_int(self.slot_index, "slot_index")
        _validate_non_empty_str(self.augment_id, "augment_id")
        _validate_non_empty_str(self.rarity, "rarity")
        if self.skill_target is not None:
            _validate_non_empty_str(self.skill_target, "skill_target")


@dataclass(frozen=True)
class SocketedItem:
    """An inventory item with socket capacity and per-socket augments."""

    uid: str
    entity_id: str
    location: str = "main"
    socket_capacity: int = 0
    augments: tuple[SocketAugment, ...] = ()

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.uid, "uid")
        _validate_non_empty_str(self.entity_id, "entity_id")
        _validate_non_empty_str(self.location, "location")
        _validate_non_negative_int(self.socket_capacity, "socket_capacity")

        coerced = tuple(self.augments)
        active_indices: set[int] = set()
        for aug in coerced:
            if not isinstance(aug, SocketAugment):
                raise TypeError(f"Expected SocketAugment, got {type(aug).__name__}")
            if self.socket_capacity == 0 or aug.slot_index >= self.socket_capacity:
                raise ValueError(
                    f"slot_index {aug.slot_index} out of range for socket_capacity={self.socket_capacity}"
                )
            if not aug.cleansed:
                if aug.slot_index in active_indices:
                    raise ValueError(
                        f"Duplicate active augment at slot_index {aug.slot_index} on item {self.uid!r}"
                    )
                active_indices.add(aug.slot_index)
        object.__setattr__(self, "augments", coerced)


@dataclass(frozen=True)
class CurseStatus:
    """Active curse or negative condition tracked separately from life purchases."""

    curse_id: str
    name: str
    location: str
    severity: str = "high"
    cleansable: bool = True

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.curse_id, "curse_id")
        _validate_non_empty_str(self.name, "name")
        _validate_non_empty_str(self.location, "location")
        _validate_non_empty_str(self.severity, "severity")


@dataclass(frozen=True)
class DismantleReport:
    """Impact breakdown when dismantling a socketed equipment instance."""

    destroyed_uid: str
    destroyed_entity_id: str
    recoverable_augments: tuple[SocketAugment, ...]
    lost_augments: tuple[SocketAugment, ...]
    warning: str


@dataclass(frozen=True)
class SocketDecisionSummary:
    """Combined socket eligibility, frog-slot reminder, curse actions, and life action."""

    can_direct_socket: dict[str, bool]
    remind_reserve_slot_for_frog: bool
    frog_message: str | None
    curse_actions: tuple[str, ...]
    life_action: str | None
    warnings: tuple[str, ...]


def coerce_socketed_item(raw: Any) -> SocketedItem:
    """Convert a SocketedItem, midway.domain.ItemInstance, or duck-typed object to SocketedItem."""
    if isinstance(raw, SocketedItem):
        return raw
    uid = str(_get_field(raw, "uid"))
    entity_id = str(_get_field(raw, "entity_id"))
    location = _get_field(raw, "location", "main")
    if location is None:
        location = "main"
    capacity = _get_field(raw, "socket_capacity", 0)
    if capacity is None:
        capacity = 0
    raw_augments = _get_field(raw, "augments", ()) or ()
    augments: list[SocketAugment] = []
    for idx, raw_aug in enumerate(raw_augments):
        if isinstance(raw_aug, SocketAugment):
            augments.append(raw_aug)
        elif isinstance(raw_aug, str):
            augments.append(SocketAugment(slot_index=idx, augment_id=raw_aug))
        else:
            slot_idx = _get_field(raw_aug, "slot_index", idx)
            aug_id = _get_field(raw_aug, "augment_id")
            rarity = _get_field(raw_aug, "rarity", "common")
            skill_target = _get_field(raw_aug, "skill_target", None)
            eldritch = bool(_get_field(raw_aug, "eldritch", False))
            cleansed = bool(_get_field(raw_aug, "cleansed", False))
            augments.append(
                SocketAugment(
                    slot_index=int(slot_idx),
                    augment_id=str(aug_id),
                    rarity=str(rarity),
                    skill_target=skill_target,
                    eldritch=eldritch,
                    cleansed=cleansed,
                )
            )
    return SocketedItem(
        uid=uid,
        entity_id=entity_id,
        location=str(location),
        socket_capacity=int(capacity),
        augments=tuple(augments),
    )


def active_augments(item: SocketedItem) -> tuple[SocketAugment, ...]:
    """Return non-cleansed augments currently occupying sockets on `item`."""
    coerced = coerce_socketed_item(item)
    return tuple(aug for aug in coerced.augments if not aug.cleansed)


def empty_sockets(item: SocketedItem) -> int:
    """Return the number of free sockets on `item` (cleansed augments free their slot)."""
    coerced = coerce_socketed_item(item)
    occupied = len(active_augments(coerced))
    return max(0, coerced.socket_capacity - occupied)


def can_socket(
    item: SocketedItem,
    *,
    require_skill: str | None = None,
) -> tuple[bool, str]:
    """Check whether an augment can be directly socketed into `item`."""
    coerced = coerce_socketed_item(item)
    if coerced.location.strip().lower() == "stash":
        return (False, "寄存中装备不可直接镶嵌")

    free = empty_sockets(coerced)
    if free == 0:
        return (False, "目标装备已满孔，不建议直接镶嵌，请先查替代载体或拆解")

    if require_skill is not None:
        cleaned_skill = _validate_non_empty_str(require_skill, "require_skill").strip()
        compatible_skills = _get_field(item, "compatible_skills", None)
        if compatible_skills is not None and cleaned_skill not in compatible_skills:
            return (False, f"目标装备不支持技能 {cleaned_skill} 的强化镶嵌")
        return (True, f"可直接镶嵌（目标技能：{cleaned_skill}，剩余 {free} 孔）")

    return (True, f"可直接镶嵌，剩余 {free} 孔")


def analyze_dismantle(item: SocketedItem) -> DismantleReport:
    """Analyze dismantling `item`, explicitly separating destroyed item, recoverable, and lost augments."""
    coerced = coerce_socketed_item(item)
    current_active = active_augments(coerced)
    recoverable = tuple(aug for aug in current_active if not aug.eldritch)
    lost = tuple(aug for aug in current_active if aug.eldritch)

    rec_desc = "、".join(aug.augment_id for aug in recoverable) if recoverable else "无"
    lost_desc = "、".join(aug.augment_id for aug in lost) if lost else "无"
    stash_prefix = "该装备当前处于寄存中，需归还后才可拆解；" if coerced.location.strip().lower() == "stash" else ""
    warning = (
        f"{stash_prefix}拆解将销毁装备 {coerced.entity_id}（{coerced.uid}）；"
        f"可回收词条 {len(recoverable)} 个（{rec_desc}）；"
        f"随拆解清除/损失的邪异负面词条 {len(lost)} 个（{lost_desc}）"
    )
    return DismantleReport(
        destroyed_uid=coerced.uid,
        destroyed_entity_id=coerced.entity_id,
        recoverable_augments=recoverable,
        lost_augments=lost,
        warning=warning,
    )


def assess_sockets_and_curses(
    *,
    room: int,
    items: Sequence[SocketedItem],
    frog_used: bool,
    curses: Sequence[CurseStatus] = (),
    missing_life: bool = False,
    life_price: int | None = None,
    life_discounted: bool = False,
    cleanse_price: int | None = None,
) -> SocketDecisionSummary:
    """Assess direct-socket eligibility, R11-R13 frog-slot rule, and separate curse/life actions."""
    coerced_items = tuple(coerce_socketed_item(it) for it in items)
    can_direct_socket: dict[str, bool] = {}
    warnings: list[str] = []

    for it in coerced_items:
        allowed, _ = can_socket(it)
        can_direct_socket[it.uid] = allowed

    active_items = [it for it in coerced_items if it.location.strip().lower() != "stash"]
    socketable_active = [it for it in active_items if it.socket_capacity > 0]
    total_active_empty = sum(empty_sockets(it) for it in active_items)

    if socketable_active and total_active_empty == 0:
        warnings.append("当前可用装备均已满孔，不建议直接镶嵌，请先查替代载体或拆解")

    # R11-R13 frog slot rule: once frog_used=True, stop reminding to reserve a slot.
    remind_reserve_slot_for_frog = False
    frog_message: str | None = None
    if 11 <= room <= 13 and not frog_used:
        remind_reserve_slot_for_frog = True
        if total_active_empty == 0:
            frog_message = (
                f"R{room} 尚未触发超绝蛙且当前无空孔，切勿继续盲目填孔，请先准备空孔载体或拆解腾孔"
            )
            warnings.append(frog_message)
        elif total_active_empty == 1:
            frog_message = f"R{room} 尚未触发超绝蛙且仅剩 1 个空孔，建议保留该空孔给超绝蛙"
        else:
            frog_message = (
                f"R{room} 尚未触发超绝蛙（当前剩余 {total_active_empty} 个空孔），建议至少预留 1 个空孔给超绝蛙"
            )

    # Separate curse actions (backpack/main eldritch augments + standalone curses like Clockwerk curse).
    curse_actions: list[str] = []
    if cleanse_price is not None:
        _validate_non_negative_int(cleanse_price, "cleanse_price")
        cleanse_note = f"净化参考费用 {cleanse_price:,} 金"
    else:
        cleanse_note = "净化费用未知，请先确认"

    for it in coerced_items:
        loc = it.location.strip().lower()
        eldritch_active = [aug for aug in active_augments(it) if aug.eldritch]
        if not eldritch_active:
            continue
        aug_names = "、".join(aug.augment_id for aug in eldritch_active)
        if loc == "backpack":
            curse_actions.append(
                f"背包邪异负面待处理：{it.entity_id}（{it.uid}）含邪异词条 {aug_names}，"
                f"建议净化或拆解（{cleanse_note}），与补命分别处理"
            )
        elif loc == "stash":
            warnings.append(
                f"寄存装备 {it.entity_id}（{it.uid}）含邪异词条 {aug_names}，归还后请及时核对净化"
            )
        else:
            curse_actions.append(
                f"主格邪异负面待处理：{it.entity_id}（{it.uid}）含邪异词条 {aug_names}，"
                f"建议净化或拆解（{cleanse_note}），与补命分别处理"
            )

    for curse in curses:
        if curse.cleansable:
            curse_actions.append(
                f"诅咒待净化：{curse.name}（{curse.curse_id}，位置：{curse.location}，"
                f"严重度：{curse.severity}），{cleanse_note}，与补命分别处理"
            )
        else:
            curse_actions.append(
                f"不可直接净化诅咒：{curse.name}（{curse.curse_id}，位置：{curse.location}），请按局内机制规避"
            )

    # Separate life action (honoring already-discounted price without double-discounting).
    life_action: str | None = None
    if missing_life:
        if life_price is not None:
            _validate_non_negative_int(life_price, "life_price")
            if life_discounted:
                life_action = (
                    f"补命单独处理：当前买命为已折扣实价 {life_price:,} 金"
                    f"（禁止再次套用折扣），与净化分开结算"
                )
            else:
                life_action = f"补命单独处理：当前买命价格 {life_price:,} 金，与净化分开结算"
        else:
            life_action = "补命单独处理：当前缺命但买命价格未知，请先确认实价后再决策（与净化分开结算）"
            warnings.append("买命价格未知，暂不给出具体补命金额建议")

    if missing_life and curse_actions:
        warnings.append(
            f"R{room} 同时存在补命与 {len(curse_actions)} 项诅咒/邪异负面，已分开列示补命与净化，禁止混算或重复折扣"
        )

    return SocketDecisionSummary(
        can_direct_socket=can_direct_socket,
        remind_reserve_slot_for_frog=remind_reserve_slot_for_frog,
        frog_message=frog_message,
        curse_actions=tuple(curse_actions),
        life_action=life_action,
        warnings=tuple(warnings),
    )
