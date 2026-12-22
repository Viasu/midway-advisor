"""Difficulty rules, dual endgame branches, and round trigger matrix (v0.8 T26).

Pure Python standard-library module. Tracks the four hidden-route milestones
(``intent``, ``has_book``, ``book_delivered``, ``teleported_hidden``) plus
explicit ``has_scroll_only`` and ``delivery_failed`` guards, treats ``R16`` as
an independent branch label (not requiring R14–R15 completion first), hides the
overlay completely during ``combat``, and requires confirmation of an open
shop at the R4 and R9 boss nodes.
"""
from __future__ import annotations

from dataclasses import dataclass

VALID_STAGES: frozenset[str] = frozenset(
    {"hero_select", "pre_battle", "combat", "post_battle", "rest", "shop", "summary"}
)

BRANCH_REGULAR: str = "regular_r14_r15"
BRANCH_HIDDEN: str = "hidden_r16"


def _validate_bool(value: object, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} must be a bool")
    return value


def _validate_room(value: object, field_name: str = "room") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (0 <= value <= 16):
        raise ValueError(f"{field_name} must be an integer between 0 and 16")
    return value


def _validate_positive_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _validate_non_negative_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


@dataclass(frozen=True)
class HiddenRouteProgress:
    """Four-stage tracker for the Difficulty 6+ hidden boss branch (R16).

    Milestones:
    1. ``intent``: player intends to pursue the hidden boss on difficulty >= 6.
    2. ``has_book``: team holds Rubick's actual Book (``has_scroll_only`` does
       NOT satisfy this!).
    3. ``book_delivered``: book was delivered at R13.
    4. ``teleported_hidden``: team successfully teleported to the R16 hidden boss.

    ``delivery_failed`` records a failed R13 delivery and preserves regular
    R14–R15 boss preparation advice even when ``intent`` is ``True``.
    """

    intent: bool = False
    has_book: bool = False
    has_scroll_only: bool = False
    book_delivered: bool = False
    delivery_failed: bool = False
    teleported_hidden: bool = False

    def __post_init__(self) -> None:
        for fname in (
            "intent",
            "has_book",
            "has_scroll_only",
            "book_delivered",
            "delivery_failed",
            "teleported_hidden",
        ):
            _validate_bool(getattr(self, fname), fname)

        if self.delivery_failed and self.book_delivered:
            raise ValueError("delivery_failed and book_delivered cannot both be True")
        if self.delivery_failed and self.teleported_hidden:
            raise ValueError("delivery_failed and teleported_hidden cannot both be True")

    @property
    def ticket_confirmed(self) -> bool:
        """True only when the actual Book (or later stage) is held; never for scroll-only."""
        return self.has_book or self.book_delivered or self.teleported_hidden

    def needs_book_reserve(self, room: int, difficulty: int) -> bool:
        """Return True ONLY when gold must still be reserved for Rubick's Book.

        Having the book (``has_book=True``), having delivered it, failing
        delivery, or already teleporting immediately stops duplicate reserve.
        """
        _validate_room(room, "room")
        _validate_positive_int(difficulty, "difficulty")
        if room < 1 or room > 13:
            return False
        return (
            difficulty >= 6
            and self.intent
            and not self.has_book
            and not self.book_delivered
            and not self.delivery_failed
            and not self.teleported_hidden
        )

    def active_endgame_branch(self, room: int, difficulty: int) -> str:
        """Return ``'hidden_r16'`` or ``'regular_r14_r15'``.

        ``room == 16`` is an independent branch label and does NOT require
        passing R14–R15 first. ``delivery_failed=True`` always keeps the
        regular R14–R15 branch even when ``intent=True``.
        """
        _validate_room(room, "room")
        _validate_positive_int(difficulty, "difficulty")
        if self.delivery_failed:
            return BRANCH_REGULAR
        if self.teleported_hidden or room == 16:
            return BRANCH_HIDDEN
        return BRANCH_REGULAR

    def status_label(self, difficulty: int = 6) -> str:
        """Return a concise machine-readable status label for UI/reporting."""
        _validate_positive_int(difficulty, "difficulty")
        if self.teleported_hidden:
            return "teleported_hidden"
        if self.delivery_failed:
            return "delivery_failed"
        if self.book_delivered:
            return "book_delivered"
        if self.has_book:
            return "has_book"
        if self.intent:
            if difficulty < 6:
                return "ineligible_difficulty"
            if self.has_scroll_only:
                return "intent_scroll_only"
            return "intent_seeking_book"
        return "inactive"

    def status_zh(self, difficulty: int = 6) -> str:
        """Return a human-readable Chinese description of the hidden-route state."""
        label = self.status_label(difficulty)
        mapping = {
            "teleported_hidden": "已成功传送至 R16 隐藏首领线",
            "delivery_failed": "交书失败，保留常规 R14–R15 首领建议",
            "book_delivered": "已完成 R13 交书，等待核对隐藏传送结果",
            "has_book": "已持有拉比克的书，停止重复留钱",
            "intent_scroll_only": "仅有卷轴（卷轴不算门票），仍需核对拉比克的书",
            "intent_seeking_book": "难 6+ 隐藏线意向，尚未持有拉比克的书",
            "ineligible_difficulty": "当前难度低于 6，不触发隐藏线",
            "inactive": "未开启隐藏线",
        }
        return mapping[label]


@dataclass(frozen=True)
class RoundTriggerAdvice:
    """Round-and-stage trigger output for overlay visibility and checklist cards."""

    room: int
    stage: str
    difficulty: int
    endgame_branch: str
    hide_overlay: bool
    close_shop_card: bool
    checklist: tuple[str, ...]
    warnings: tuple[str, ...]
    hidden_status: str

    def __post_init__(self) -> None:
        _validate_room(self.room, "room")
        if self.stage not in VALID_STAGES:
            raise ValueError(
                f"stage must be one of {sorted(VALID_STAGES)}, got {self.stage!r}"
            )
        _validate_positive_int(self.difficulty, "difficulty")
        if self.endgame_branch not in (BRANCH_REGULAR, BRANCH_HIDDEN):
            raise ValueError(f"Invalid endgame_branch: {self.endgame_branch!r}")
        _validate_bool(self.hide_overlay, "hide_overlay")
        _validate_bool(self.close_shop_card, "close_shop_card")
        object.__setattr__(self, "checklist", tuple(self.checklist))
        object.__setattr__(self, "warnings", tuple(self.warnings))


def evaluate_round_trigger(
    *,
    room: int,
    stage: str,
    difficulty: int = 5,
    hidden: HiddenRouteProgress | None = None,
    has_unique_save_or_boots: bool = False,
    frog_used: bool = False,
    empty_sockets: int | None = None,
    pending_stash_return: bool = False,
    missing_lives: int = 0,
) -> RoundTriggerAdvice:
    """Evaluate the §4 round trigger matrix for ``(room, stage, difficulty)``."""
    _validate_room(room, "room")
    if stage not in VALID_STAGES:
        raise ValueError(
            f"stage must be one of {sorted(VALID_STAGES)}, got {stage!r}"
        )
    _validate_positive_int(difficulty, "difficulty")
    _validate_bool(has_unique_save_or_boots, "has_unique_save_or_boots")
    _validate_bool(frog_used, "frog_used")
    if empty_sockets is not None:
        _validate_non_negative_int(empty_sockets, "empty_sockets")
    _validate_bool(pending_stash_return, "pending_stash_return")
    _validate_non_negative_int(missing_lives, "missing_lives")

    if hidden is None:
        progress = HiddenRouteProgress()
    elif isinstance(hidden, HiddenRouteProgress):
        progress = hidden
    else:
        raise TypeError(
            f"hidden must be HiddenRouteProgress or None, got {type(hidden).__name__}"
        )

    branch = progress.active_endgame_branch(room, difficulty)
    hidden_status = progress.status_label(difficulty)

    if stage == "combat":
        return RoundTriggerAdvice(
            room=room,
            stage=stage,
            difficulty=difficulty,
            endgame_branch=branch,
            hide_overlay=True,
            close_shop_card=True,
            checklist=(),
            warnings=(),
            hidden_status=hidden_status,
        )

    if stage == "summary":
        return RoundTriggerAdvice(
            room=room,
            stage=stage,
            difficulty=difficulty,
            endgame_branch=branch,
            hide_overlay=True,
            close_shop_card=True,
            checklist=("对局结算阶段：核对复盘记录与数据缺口，停止局内操作建议",),
            warnings=(),
            hidden_status=hidden_status,
        )

    checklist: list[str] = []
    warnings: list[str] = []
    close_shop_card = False

    if room == 0 or stage == "hero_select":
        close_shop_card = True
        checklist.extend(
            [
                "核对队伍缺口（前排承伤、清杂、单体输出、回复/救援）",
                "核对局外天赋配置",
                "确认首件开局纪念品与一级技能",
                "提供主路线与备选路线（主备 Build）",
            ]
        )
        if difficulty >= 6 and progress.intent:
            checklist.append("已开启难 6+ 隐藏线意向，进入 R1 后优先核对拉比克的书（卷轴不算）")

    elif 1 <= room <= 3:
        checklist.extend(
            [
                "优先评估过渡件与折扣件，暂不建议付费刷新",
                "按实机货架价格与余额核对消费，不臆测未见标价",
            ]
        )
        if difficulty >= 6 and progress.intent:
            if progress.delivery_failed:
                warnings.append("隐藏线交书已失败，停止门票留钱并按常规路线规划")
            elif progress.ticket_confirmed:
                checklist.append("已持有拉比克的书，已有门票不重复留钱")
            elif progress.has_scroll_only:
                checklist.append("隐藏线核对：当前仅持有卷轴，卷轴不算拉比克的书，仍需预留真书预算")
                warnings.append("卷轴不算拉比克的书门票，请勿误判为已持书")
            else:
                checklist.append("隐藏线核对拉比克的书与卷轴，未持真书前预留门票预算")

    elif room == 4:
        close_shop_card = stage != "shop"
        checklist.extend(
            [
                "R4 首领战后：核对炸毛怪纪念品升级或替换",
                "完成护蛋结算并核对主格空位变化",
            ]
        )
        if close_shop_card:
            checklist.append("当前未确认商店开放，关闭普通商店卡")

    elif 5 <= room <= 8:
        checklist.extend(
            [
                "根据当前阶段实际开放商品池更新预算分配",
                "核对主路线关键组件进度与备选转型条件",
            ]
        )
        if progress.needs_book_reserve(room, difficulty):
            checklist.append("难 6+ 隐藏线尚未持书：继续核对拉比克的书并保留门票预算（卷轴不算）")
            if progress.has_scroll_only:
                warnings.append("当前仅持有卷轴，卷轴不算拉比克的书门票")
        elif difficulty >= 6 and progress.intent and progress.ticket_confirmed:
            checklist.append("已持有拉比克的书，不再重复留钱")

        if room in (7, 8):
            ret_room = room + 2
            checklist.append(f"R{room} 若使用老滑头寄存两关（预计 R{ret_room} 归还）将跨越 R9 首领战")
            if has_unique_save_or_boots:
                warnings.append(
                    f"R{room} 寄存两关会跨 R9 首领战（预计 R{ret_room} 归还），警示避免寄存唯一移速鞋或保命防护装备"
                )

    elif room == 9:
        close_shop_card = stage != "shop"
        checklist.extend(
            [
                "R9 首领节点：核对战后纪念品强化与破烂王拆解机会",
                "规划 R10 终局核心载体衔接",
            ]
        )
        warnings.append("避免直接卖掉承载关键强化的过渡件，先评估拆解损失")

    elif 10 <= room <= 11:
        checklist.extend(
            [
                "选定终局载体并集中预算于终局成型件",
                "核对可用净化机会（波戈），将邪异诅咒与普通消费分开处理",
            ]
        )
        if pending_stash_return:
            checklist.append("核对老滑头寄存归还状态：未看见归还前不计入可用战力")
            warnings.append("存在待归还寄存装备，仅提示核对归还，未确认实机归还前勿计入战力")

        if frog_used:
            checklist.append("已使用超绝蛙，不再重复提醒留孔")
        elif empty_sockets is None:
            checklist.append("检查终局载体兼容空孔数，确认是否可为超绝蛙留孔")
        elif empty_sockets > 0:
            checklist.append(f"检测到 {empty_sockets} 个兼容空孔，可为超绝蛙预留孔位")
        else:
            warnings.append("目标载体无兼容空孔（满孔禁止直接镶嵌），先查替代载体或拆解")

    elif 12 <= room <= 13:
        checklist.extend(
            [
                "比较额外充能与同件增幅的收益取舍（以游戏实机面板为准）",
                "检查关键保命技能与终局核心装备冷却",
            ]
        )
        if frog_used:
            checklist.append("已成功使用超绝蛙，R12–R13 不再重复提醒留孔")
        elif empty_sockets is None:
            checklist.append("尚未使用超绝蛙且未核对空孔，请先检查终局载体兼容空孔")
        elif empty_sockets > 0:
            checklist.append(f"尚未使用超绝蛙且当前有 {empty_sockets} 个兼容空孔，及时完成镶嵌评估")
        else:
            warnings.append("目标载体无兼容空孔且未用超绝蛙，满孔禁止直接镶嵌，先查替代件或拆解")

        if pending_stash_return:
            warnings.append("仍有待归还寄存装备，请先实机核对归还再统计终局战力")

        if missing_lives > 0:
            checklist.append(
                f"当前缺 {missing_lives} 命：按商店当前实价逐次补命，补命与净化分别处理"
            )

        if progress.delivery_failed:
            checklist.append("隐藏线交书失败：保留常规 R14–R15 首领战准备建议")
            warnings.append("R13 交书失败，已切回常规 R14–R15 终局备战")
        elif progress.teleported_hidden:
            checklist.append("已确认成功传送隐藏线，按 R16 隐藏首领标准备战")
        elif progress.book_delivered:
            checklist.append("已完成交书，核对是否成功传送至 R16 隐藏分支")
        elif difficulty >= 6 and progress.intent:
            if progress.has_book:
                checklist.append("已持拉比克的书：在 R13 核对交书与隐藏传送结果，不重复留钱")
            elif progress.has_scroll_only:
                warnings.append("仅有卷轴不算拉比克的书，无法交付隐藏门票，请核对真书或准备常规 R14–R15")
            else:
                warnings.append("难 6+ 隐藏线尚未持书：若 R13 前无法获得真书，将保留常规 R14–R15 建议")

    elif room in (14, 15):
        close_shop_card = True
        checklist.extend(
            [
                "已进入常规终局（R14–R15）：停止普通购买建议",
                "常规首领准备：木偶王阶段稳住输出与保命节奏，奇观轮优先走位与驱散",
            ]
        )
        if progress.delivery_failed:
            checklist.append("已按交书失败兜底策略保留常规 R14–R15 首领战准备")
        if progress.teleported_hidden:
            warnings.append("状态冲突：已标记传送隐藏线但当前位于常规 R14–R15，请核对实机房间")

    elif room == 16:
        close_shop_card = True
        if progress.delivery_failed:
            warnings.append(
                "状态冲突：已标记隐藏线交书失败但房间为 R16，已回退至常规 R14–R15 首领准备，请核对实机状态"
            )
            checklist.extend(
                [
                    "已回退为常规终局准备（木偶王/奇观走位与保命），停止普通购买建议",
                    "请核对游戏实机当前所处首领房间与交书结果",
                ]
            )
        else:
            checklist.extend(
                [
                    "已进入隐藏终局分支（R16 为独立分支标号，不要求先通过 R14–R15）：停止普通购买建议",
                    "隐藏首领准备：核对高阶保命装（如黑皇杖/驱散/救援）、关键冷却与团队分工",
                ]
            )
            if difficulty < 6:
                warnings.append(
                    f"当前难度为 {difficulty}（低于 6），请核对 R16 分支标号与实际对局难度是否一致"
                )

    return RoundTriggerAdvice(
        room=room,
        stage=stage,
        difficulty=difficulty,
        endgame_branch=branch,
        hide_overlay=False,
        close_shop_card=close_shop_card,
        checklist=tuple(checklist),
        warnings=tuple(warnings),
        hidden_status=hidden_status,
    )


__all__ = [
    "VALID_STAGES",
    "BRANCH_REGULAR",
    "BRANCH_HIDDEN",
    "HiddenRouteProgress",
    "RoundTriggerAdvice",
    "evaluate_round_trigger",
]
