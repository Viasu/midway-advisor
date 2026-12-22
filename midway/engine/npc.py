"""All 18 NPC four-state interaction templates and evaluators (v0.8 T25).

Pure Python standard-library module. Evaluates every NPC across four explicit
states (``present``, ``absent``, ``completed``, ``insufficient_info``) without
ever inventing unverified costs, returns, or exact damage percentages.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

NPC_STATES: tuple[str, str, str, str] = (
    "present",
    "absent",
    "completed",
    "insufficient_info",
)

_ALL_SHOP_ROOMS: tuple[int, ...] = (1, 2, 3, 5, 6, 7, 8, 10, 11, 12, 13)
_ALL_MID_LATE_ROOMS: tuple[int, ...] = (5, 6, 7, 8, 9, 10, 11, 12, 13)


def _validate_non_empty_str(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _validate_bool(value: object, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} must be a bool")
    return value


def _validate_room(value: object, field_name: str = "room") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (0 <= value <= 16):
        raise ValueError(f"{field_name} must be an integer between 0 and 16")
    return value


def _validate_non_negative_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


def _validate_positive_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _format_gold(amount: int) -> str:
    return f"{amount:,}"


@dataclass(frozen=True)
class NpcTemplate:
    """Static domain specification for one Midway NPC interaction."""

    npc_id: str
    name_zh: str
    key_comparison: str
    allowed_rooms: tuple[int, ...]
    visible_cue: str
    eligibility: str
    cost_desc: str
    benefit_desc: str
    lost_capability: str
    expected_return_offset: int | None
    completion_evidence: str
    invalidation_triggers: tuple[str, ...]
    required_fields: tuple[str, ...]

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.npc_id, "npc_id")
        _validate_non_empty_str(self.name_zh, "name_zh")
        _validate_non_empty_str(self.key_comparison, "key_comparison")
        _validate_non_empty_str(self.visible_cue, "visible_cue")
        _validate_non_empty_str(self.eligibility, "eligibility")
        _validate_non_empty_str(self.cost_desc, "cost_desc")
        _validate_non_empty_str(self.benefit_desc, "benefit_desc")
        _validate_non_empty_str(self.lost_capability, "lost_capability")
        _validate_non_empty_str(self.completion_evidence, "completion_evidence")

        rooms = tuple(_validate_room(r, "allowed_rooms") for r in self.allowed_rooms)
        if not rooms:
            raise ValueError("allowed_rooms must not be empty")
        object.__setattr__(self, "allowed_rooms", rooms)

        if self.expected_return_offset is not None:
            _validate_non_negative_int(
                self.expected_return_offset, "expected_return_offset"
            )

        triggers = tuple(
            _validate_non_empty_str(t, "invalidation_triggers")
            for t in self.invalidation_triggers
        )
        if not triggers:
            raise ValueError("invalidation_triggers must not be empty")
        object.__setattr__(self, "invalidation_triggers", triggers)

        req_fields = tuple(
            _validate_non_empty_str(f, "required_fields")
            for f in self.required_fields
        )
        object.__setattr__(self, "required_fields", req_fields)


@dataclass(frozen=True)
class NpcContext:
    """Observed run context used to evaluate an NPC interaction."""

    room: int
    present: bool = True
    completed: bool = False
    stage: str = "rest"
    difficulty: int = 5
    gold: int | None = None
    lives: int | None = None
    life_cap: int | None = None
    free_main_slots: int | None = None
    compatible_empty_sockets: int | None = None
    has_unique_mobility_or_save: bool | None = None
    has_book: bool | None = None
    has_eldritch_curse: bool | None = None
    target_threshold_gap: int | None = None
    fields: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _validate_room(self.room, "room")
        _validate_bool(self.present, "present")
        _validate_bool(self.completed, "completed")
        _validate_non_empty_str(self.stage, "stage")
        _validate_positive_int(self.difficulty, "difficulty")

        for int_name in (
            "gold",
            "lives",
            "life_cap",
            "free_main_slots",
            "compatible_empty_sockets",
            "target_threshold_gap",
        ):
            val = getattr(self, int_name)
            if val is not None:
                _validate_non_negative_int(val, int_name)

        for bool_name in (
            "has_unique_mobility_or_save",
            "has_book",
            "has_eldritch_curse",
        ):
            val = getattr(self, bool_name)
            if val is not None:
                _validate_bool(val, bool_name)

        if not isinstance(self.fields, Mapping):
            raise TypeError("fields must be a mapping")
        object.__setattr__(self, "fields", dict(self.fields))


@dataclass(frozen=True)
class NpcAdvice:
    """Structured four-state recommendation returned by ``evaluate_npc``."""

    npc_id: str
    name_zh: str
    status: str
    action: str
    reason: str
    cost_summary: str
    risk_warning: str | None
    expected_return_room: int | None
    missing_fields: tuple[str, ...]
    hide_overlay: bool

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.npc_id, "npc_id")
        _validate_non_empty_str(self.name_zh, "name_zh")
        if self.status not in NPC_STATES:
            raise ValueError(f"status must be one of {NPC_STATES}, got {self.status!r}")
        _validate_non_empty_str(self.action, "action")
        _validate_non_empty_str(self.reason, "reason")
        _validate_non_empty_str(self.cost_summary, "cost_summary")
        if self.risk_warning is not None:
            _validate_non_empty_str(self.risk_warning, "risk_warning")
        if self.expected_return_room is not None:
            _validate_room(self.expected_return_room, "expected_return_room")
        _validate_bool(self.hide_overlay, "hide_overlay")
        object.__setattr__(self, "missing_fields", tuple(self.missing_fields))


_TEMPLATE_LIST: tuple[NpcTemplate, ...] = (
    NpcTemplate(
        npc_id="bristleback_shop",
        name_zh="机关钢背兽",
        key_comparison="实付与留钱",
        allowed_rooms=_ALL_SHOP_ROOMS,
        visible_cue="休息室机关钢背兽货架与标价牌",
        eligibility="常规商店回合且货架存在可见标价或刷新项",
        cost_desc="商品实际标价（区分已折后价与未折价）、买命及刷新支出",
        benefit_desc="在保留关键预留金前提下补齐过渡件或核心合成件",
        lost_capability="过度支出或提前付费刷新会挤占门票、买命与核心卷轴预算",
        expected_return_offset=None,
        completion_evidence="已离开商店进入下一房间或本回合采购与留钱结算完成",
        invalidation_triggers=("货架刷新", "余额变动", "预留目标变更", "离开商店"),
        required_fields=("gold",),
    ),
    NpcTemplate(
        npc_id="furball_opening",
        name_zh="炸毛怪开局",
        key_comparison="首次定路线",
        allowed_rooms=(0,),
        visible_cue="R0 起始房炸毛怪开局纪念品与初始技能选择界面",
        eligibility="R0 开局首次路线确认阶段",
        cost_desc="锁定开局纪念品槽位与初始路线方向，后续偏离存在转型代价",
        benefit_desc="依据实际可选纪念品确认主路线或及时切换备选路线",
        lost_capability="放弃未选开局纪念品分支，若与主路线前置不符将拖慢成型",
        expected_return_offset=None,
        completion_evidence="已领取开局纪念品并确认一级技能与主备路线",
        invalidation_triggers=("开局纪念品变动", "用户锁定路线", "重开对局"),
        required_fields=("offered_souvenirs",),
    ),
    NpcTemplate(
        npc_id="furball_post_boss",
        name_zh="炸毛怪战后",
        key_comparison="强化核心或换纪念品",
        allowed_rooms=(4, 9),
        visible_cue="R4/R9 首领战后炸毛怪纪念品强化与替换界面",
        eligibility="击败 R4 或 R9 首领后的战后结算阶段",
        cost_desc="在升级现有核心纪念品与替换新纪念品之间的机会成本",
        benefit_desc="放大已成型核心机制或及时更换以修正偏离路线",
        lost_capability="替换会失去原纪念品效果；放弃升级则错失核心成长节点",
        expected_return_offset=None,
        completion_evidence="战后炸毛怪选择已确认且 R4 普通商店卡已收起",
        invalidation_triggers=("离开战后房间", "主备路线切换", "核心载体变化"),
        required_fields=("core_souvenir_aligned",),
    ),
    NpcTemplate(
        npc_id="super_frog",
        name_zh="超绝蛙",
        key_comparison="兼容空孔",
        allowed_rooms=(11, 12, 13),
        visible_cue="R11–R13 超绝蛙交互位与目标载体空孔栏",
        eligibility="终局前尚未使用超绝蛙且持有待镶嵌载体",
        cost_desc="消耗本次超绝蛙机会并占用目标载体 1 个兼容空孔",
        benefit_desc="为终局核心载体补足关键强化孔位",
        lost_capability="满孔载体无法直接镶嵌；误用于过渡件会在后续换装或拆解时受损",
        expected_return_offset=None,
        completion_evidence="已成功使用超绝蛙（frog_used=True），后续房间不再提醒留孔",
        invalidation_triggers=("超绝蛙已使用", "目标载体更换或满孔", "拆解改变空孔数"),
        required_fields=("compatible_empty_sockets",),
    ),
    NpcTemplate(
        npc_id="junk_king",
        name_zh="破烂王",
        key_comparison="拆解损失",
        allowed_rooms=_ALL_MID_LATE_ROOMS,
        visible_cue="破烂王拆解台与待拆装备孔位/强化列表",
        eligibility="持有需要回收组件或腾出孔位的已镶嵌/成型装备",
        cost_desc="失去原装备本体属性，并需核对关键强化留存与背包空位",
        benefit_desc="避免整件卖出导致关键强化全损，同时回收可用配件或空位",
        lost_capability="拆解后立即失去原装备提供的即时战力与被动效果",
        expected_return_offset=None,
        completion_evidence="目标装备已完成拆解且背包与组件列表已同步更新",
        invalidation_triggers=("目标装备已更换或卖出", "背包空位变化", "超绝蛙已结算"),
        required_fields=("has_key_augments",),
    ),
    NpcTemplate(
        npc_id="slick_stash",
        name_zh="老滑头",
        key_comparison="寄存跨首领代价",
        allowed_rooms=(1, 2, 3, 5, 6, 7, 8, 10, 11),
        visible_cue="休息室老滑头寄存位及两关后归还提示",
        eligibility="休息室出现老滑头且拥有可暂离主格的装备实例",
        cost_desc="未来 2 关暂时失去该装备战力，未看见归还前不计入可用战力",
        benefit_desc="预计 2 关后取回升级/增值回报",
        lost_capability="R7–R8 寄存会跨越 R9 首领战，寄存唯一移速鞋或保命装风险极高",
        expected_return_offset=2,
        completion_evidence="装备已转入寄存待核对状态，待预计归还房间实机确认",
        invalidation_triggers=("目标装备更换", "进入 R9 首领战", "预计归还房间已核对取回"),
        required_fields=("has_unique_mobility_or_save",),
    ),
    NpcTemplate(
        npc_id="copier",
        name_zh="复印哥",
        key_comparison="复制候选池",
        allowed_rooms=(2, 3, 5, 6, 7, 8, 10, 11, 12, 13),
        visible_cue="休息室复印哥交互位与可复制装备候选池",
        eligibility="背包/主格中存在符合复制条件的装备",
        cost_desc="消耗本次复制机会并受候选池杂件稀释影响",
        benefit_desc="复制高价值核心件或关键合成组件，加速成型",
        lost_capability="候选池杂件过多会稀释命中核心装备的概率并占用空位",
        expected_return_offset=None,
        completion_evidence="复制完成并生成新的装备实例",
        invalidation_triggers=("候选池装备增减", "主格空位变化", "离开休息室"),
        required_fields=("copy_candidates",),
    ),
    NpcTemplate(
        npc_id="iron_reforge",
        name_zh="老铁",
        key_comparison="全件重铸风险",
        allowed_rooms=(3, 5, 6, 7, 8, 10, 11, 12, 13),
        visible_cue="休息室老铁整件重铸台提示",
        eligibility="持有闲置、偏离路线或可承受整件替换风险的成品装备",
        cost_desc="原装备及其附着强化将被整件随机重铸，产出不可提前保证",
        benefit_desc="将冗余或错配装备置换为潜在可用终局装备",
        lost_capability="若投入核心载体或关键保命装，将不可逆丧失战力与镶嵌强化",
        expected_return_offset=None,
        completion_evidence="重铸完成且新装备实例已出现在背包中",
        invalidation_triggers=("目标装备变化", "重铸产出后需重新评估", "离开休息室"),
        required_fields=("target_is_core_or_socketed",),
    ),
    NpcTemplate(
        npc_id="asmodeus",
        name_zh="阿斯摩蒂尔",
        key_comparison="永久复活上限代价",
        allowed_rooms=(2, 3, 5, 6, 7, 8, 10, 11, 12, 13),
        visible_cue="休息室阿斯摩蒂尔契约选项与永久生命上限扣减提示",
        eligibility="当前复活次数与生命上限足以承受永久扣减",
        cost_desc="永久扣减复活上限（life_cap），后续商店买命无法恢复该上限",
        benefit_desc="以永久容错上限换取即时的契约资源或强力补强",
        lost_capability="高难度终局首领战容错永久缩水，低上限时极易直接团灭",
        expected_return_offset=None,
        completion_evidence="契约已生效且面板生命上限已实际降低",
        invalidation_triggers=("余命或生命上限变化", "难度或终局路线变化", "离开休息室"),
        required_fields=("lives", "life_cap"),
    ),
    NpcTemplate(
        npc_id="egg_uncle",
        name_zh="蛋叔",
        key_comparison="主格与治疗代价",
        allowed_rooms=(1, 2, 3, 5, 6, 7, 8, 10, 11),
        visible_cue="休息室蛋叔护蛋交互与主格占用提示",
        eligibility="主格有空位且队伍具备维持护蛋期间生存与续航的能力",
        cost_desc="占用主格位置并承担结算前的保护与治疗压力",
        benefit_desc="完成护蛋结算（如 R4 首领战后）获取额外成长回报",
        lost_capability="主格不足会挤占核心装备位；续航吃紧时易因分心护蛋掉命",
        expected_return_offset=None,
        completion_evidence="已接取护蛋或已完成首领战后护蛋结算",
        invalidation_triggers=("主格空位变化", "队伍续航状态变化", "护蛋结算完成"),
        required_fields=("free_main_slots",),
    ),
    NpcTemplate(
        npc_id="rubick",
        name_zh="拉比克",
        key_comparison="门票核对",
        allowed_rooms=_ALL_SHOP_ROOMS,
        visible_cue="拉比克的书持有标识与 R13 交书/隐藏传送交互位",
        eligibility="难度 6 及以上且计划挑战 R16 隐藏首领线",
        cost_desc="未持真书前需预留门票预算，且卷轴不计为拉比克的书",
        benefit_desc="核对真书并在 R13 完成交付以开启 R16 隐藏分支",
        lost_capability="误将卷轴当作真书或重复留钱，会浪费预算或导致交书失败",
        expected_return_offset=None,
        completion_evidence="已持拉比克的书且在 R13 完成交书与传送结果核对",
        invalidation_triggers=("获得拉比克的书", "交书成功或失败", "放弃隐藏线意向"),
        required_fields=("has_book",),
    ),
    NpcTemplate(
        npc_id="shiny",
        name_zh="闪闪",
        key_comparison="抗性与技能增强",
        allowed_rooms=_ALL_SHOP_ROOMS,
        visible_cue="休息室闪闪抗性与技能增强选择面板",
        eligibility="休息室出现闪闪增益选项",
        cost_desc="抗性防护与技能增强二选一的机会成本",
        benefit_desc="按当前生存缺口或技能定位补齐对应维度收益",
        lost_capability="防护不足时偏向输出会提高高难度首领战暴毙风险",
        expected_return_offset=None,
        completion_evidence="闪闪属性选择已生效并写入状态栏",
        invalidation_triggers=("防护装补齐", "主路线变化", "离开休息室"),
        required_fields=("needs_defense",),
    ),
    NpcTemplate(
        npc_id="fatty",
        name_zh="肥仔",
        key_comparison="生命与移速",
        allowed_rooms=_ALL_SHOP_ROOMS,
        visible_cue="休息室肥仔生命值与移速权衡面板",
        eligibility="休息室出现肥仔交互位",
        cost_desc="生命上限提升与移动速度保持之间的取舍",
        benefit_desc="按英雄身板与首领走位要求补足血量或机动性",
        lost_capability="缺失移速装时继续压低移速，会在奇观轮与高危首领战频繁吃技能",
        expected_return_offset=None,
        completion_evidence="肥仔增益已结算且面板血量/移速已变化",
        invalidation_triggers=("移速装变动", "接近走位型首领房间", "离开休息室"),
        required_fields=("has_mobility_boots",),
    ),
    NpcTemplate(
        npc_id="goofy",
        name_zh="憨包",
        key_comparison="冷却与范围",
        allowed_rooms=_ALL_SHOP_ROOMS,
        visible_cue="休息室憨包冷却缩减与作用范围选项面板",
        eligibility="休息室出现憨包交互位",
        cost_desc="冷却循环与技能覆盖范围之间的机会成本",
        benefit_desc="匹配英雄关键技能循环节奏或扩大安全清杂/控制范围",
        lost_capability="错选与核心技能不匹配的方向会削弱保命循环或安全站位",
        expected_return_offset=None,
        completion_evidence="憨包增益已确认并生效",
        invalidation_triggers=("主路线或核心技能变化", "获得减冷却装", "离开休息室"),
        required_fields=("prefers_cooldown",),
    ),
    NpcTemplate(
        npc_id="slark_mini",
        name_zh="斯小拉",
        key_comparison="当次随机属性增减",
        allowed_rooms=_ALL_SHOP_ROOMS,
        visible_cue="休息室斯小拉随机属性增减选项",
        eligibility="休息室出现斯小拉且当前战力可承受随机波动",
        cost_desc="当次随机属性可能出现负向扣减，结果在结算前不可预测",
        benefit_desc="低成本尝试获取正向属性补强",
        lost_capability="终局前若随机扣减核心保命或机动属性，会破坏首领战稳定性",
        expected_return_offset=None,
        completion_evidence="当次随机增减已在面板显示并结算完毕",
        invalidation_triggers=("随机结算完成后重新评估", "接近终局首领", "离开休息室"),
        required_fields=("can_tolerate_variance",),
    ),
    NpcTemplate(
        npc_id="slardar_mini",
        name_zh="斯小达",
        key_comparison="增伤与承伤",
        allowed_rooms=_ALL_SHOP_ROOMS,
        visible_cue="休息室斯小达增伤与承伤放大契约界面",
        eligibility="休息室出现斯小达且已核对自身保命手段与余命",
        cost_desc="提高自身受到的伤害，放大高难度与首领战失误惩罚",
        benefit_desc="换取输出端增伤方向补强（以游戏实机面板为准）",
        lost_capability="无保命装或余命告急时极易被首领连招秒杀",
        expected_return_offset=None,
        completion_evidence="已确认接受或放弃斯小达效果且状态栏已刷新",
        invalidation_triggers=("保命装状态变化", "余命变动", "进入首领房间"),
        required_fields=("has_save_item", "lives"),
    ),
    NpcTemplate(
        npc_id="pogo",
        name_zh="波戈",
        key_comparison="升级与净化",
        allowed_rooms=_ALL_SHOP_ROOMS,
        visible_cue="休息室波戈强化升级与邪异/诅咒净化界面",
        eligibility="存在待净化邪异状态或可升级强化条目",
        cost_desc="净化与升级的机会成本及对应实机费用，需与买命分别核对",
        benefit_desc="高难度优先净化邪异诅咒止损，无诅咒时升级核心强化",
        lost_capability="忽视邪异诅咒进入首领战会持续削弱战力或触发致命负面效果",
        expected_return_offset=None,
        completion_evidence="邪异诅咒已清除或强化升级已完成",
        invalidation_triggers=("诅咒状态变化", "余额与买命状态变化", "离开休息室"),
        required_fields=("has_eldritch_curse",),
    ),
    NpcTemplate(
        npc_id="fortuna",
        name_zh="福尔图娜",
        key_comparison="保底能否跨过购买门槛",
        allowed_rooms=_ALL_SHOP_ROOMS,
        visible_cue="休息室福尔图娜保底金币与风险收益界面",
        eligibility="存在明确商店目标件、门票或买命的金币门槛缺口",
        cost_desc="在确定性保底金币与高波动风险收益之间的取舍",
        benefit_desc="若保底足以跨过购买门槛则稳妥锁定核心消费，避免随机跌破预算线",
        lost_capability="保底已够跨门槛时仍赌运失败，会直接错失当前回合关键件或买命",
        expected_return_offset=None,
        completion_evidence="福尔图娜奖励已结算且当前余额已更新",
        invalidation_triggers=("金币余额变动", "目标门槛价格变动", "货架刷新"),
        required_fields=("target_threshold_gap",),
    ),
)

NPC_TEMPLATES: dict[str, NpcTemplate] = {tpl.npc_id: tpl for tpl in _TEMPLATE_LIST}
assert len(NPC_TEMPLATES) == 18


def list_npcs_for_room(room: int) -> tuple[NpcTemplate, ...]:
    """Return all NPC templates permitted to appear in ``room`` (0..16)."""
    _validate_room(room, "room")
    return tuple(tpl for tpl in NPC_TEMPLATES.values() if room in tpl.allowed_rooms)


def _read_field(ctx: NpcContext, field_name: str) -> Any:
    if field_name != "fields" and hasattr(ctx, field_name):
        value = getattr(ctx, field_name)
        if value is not None:
            return value
    if field_name in ctx.fields:
        value = ctx.fields[field_name]
        if isinstance(value, str) and not value.strip():
            return None
        return value
    return None


def _read_non_neg_int(ctx: NpcContext, field_name: str) -> int:
    value = _read_field(ctx, field_name)
    return _validate_non_negative_int(value, field_name)


def _read_optional_non_neg_int(ctx: NpcContext, field_name: str) -> int | None:
    value = _read_field(ctx, field_name)
    if value is None:
        return None
    return _validate_non_negative_int(value, field_name)


def _read_required_bool(ctx: NpcContext, field_name: str) -> bool:
    value = _read_field(ctx, field_name)
    return _validate_bool(value, field_name)


def _format_room_spans(rooms: tuple[int, ...]) -> str:
    """Format sorted/arbitrary room numbers as exact contiguous spans (e.g. R1–R3、R5–R8)."""
    ordered = sorted(set(rooms))
    if not ordered:
        return ""
    spans: list[str] = []
    start = prev = ordered[0]
    for r in ordered[1:]:
        if r == prev + 1:
            prev = r
        else:
            spans.append(f"R{start}" if start == prev else f"R{start}–R{prev}")
            start = prev = r
    spans.append(f"R{start}" if start == prev else f"R{start}–R{prev}")
    return "、".join(spans)


def _expected_return_room(template: NpcTemplate, room: int) -> int | None:
    if template.expected_return_offset is None:
        return None
    target = room + template.expected_return_offset
    return target if 0 <= target <= 16 else None


def _evaluate_present_npc(
    template: NpcTemplate, ctx: NpcContext
) -> tuple[str, str, str, str | None, int | None]:
    """Return (action, reason, cost_summary, risk_warning, expected_return_room)."""
    npc_id = template.npc_id
    ret_room = _expected_return_room(template, ctx.room)

    if npc_id == "bristleback_shop":
        gold = _read_non_neg_int(ctx, "gold")
        reserve_opt = _read_optional_non_neg_int(ctx, "reserve_gold")
        reserve_int = reserve_opt if reserve_opt is not None else 0
        offer_price = _read_optional_non_neg_int(ctx, "offer_price")
        discounted = bool(_read_field(ctx, "discounted"))
        spendable = gold - reserve_int

        if offer_price is not None:
            price_tag = "已折后实付" if discounted else "标价实付"
            if spendable >= offer_price:
                rem = spendable - offer_price
                return (
                    "可购入目标件",
                    f"当前持有 {_format_gold(gold)} 金，扣除预留 {_format_gold(reserve_int)} 金后可用 {_format_gold(spendable)} 金；"
                    f"支付{price_tag} {_format_gold(offer_price)} 金后仍余 {_format_gold(rem)} 金。",
                    f"{price_tag} {_format_gold(offer_price)} 金，预留 {_format_gold(reserve_int)} 金",
                    "请勿对已折后标价重复叠加折扣。" if discounted else None,
                    None,
                )
            shortfall = offer_price - spendable
            return (
                "暂缓购买并留钱",
                f"当前持有 {_format_gold(gold)} 金，扣除预留 {_format_gold(reserve_int)} 金后可用 {_format_gold(spendable)} 金，"
                f"距{price_tag} {_format_gold(offer_price)} 金尚差 {_format_gold(shortfall)} 金。",
                f"缺口 {_format_gold(shortfall)} 金（预留 {_format_gold(reserve_int)} 金）",
                "预算不足时暂不建议付费刷新，避免进一步压缩核心件或买命留钱。",
                None,
            )

        stage_hint = (
            "前期（R1–R3）优先过渡件与折扣件，避免付费刷新"
            if ctx.room <= 3
            else "终局前（R12–R13）优先保证买命与门票预留后再消费"
            if ctx.room >= 12
            else "按当前阶段实际开放货架比对核心件与预留金"
        )
        return (
            "按实付价与预留金核对采购",
            f"当前持有 {_format_gold(gold)} 金（预留 {_format_gold(reserve_int)} 金，可用 {_format_gold(spendable)} 金）；{stage_hint}。",
            f"当前余额 {_format_gold(gold)} 金，预留 {_format_gold(reserve_int)} 金",
            "如货架存在未知标价商品，先以界面实价为准再下单。",
            None,
        )

    if npc_id == "furball_opening":
        offered = _read_field(ctx, "offered_souvenirs")
        primary_match = _read_field(ctx, "primary_match")
        if isinstance(offered, Sequence) and not isinstance(offered, (str, bytes)):
            items_text = "、".join(str(x) for x in offered) if offered else "无可见候选"
            count = len(offered)
        else:
            items_text = str(offered)
            count = 1
        if count == 0:
            return (
                "核对开局纪念品选项",
                "当前未读取到具体开局纪念品名称，请根据实际界面三选一确认主路线或备选路线。",
                template.cost_desc,
                "未确认开局纪念品前，暂不提前锁定单一终装方向。",
                None,
            )
        if primary_match is False:
            return (
                "未命中主路线纪念品，切向备选路线",
                f"开局候选（{items_text}）未命中主路线触发前置，建议优先选与备选路线契合的纪念品并同步调整一级技能。",
                template.cost_desc,
                "若用户已手动锁定主路线，请以手动路线为准，不强制切换。",
                None,
            )
        return (
            "按开局纪念品确认主路线",
            f"开局候选（{items_text}）可用，优先选择匹配主路线前置的纪念品，并同步确认一级技能与终装目标。",
            template.cost_desc,
            None,
            None,
        )

    if npc_id == "furball_post_boss":
        aligned = bool(_read_field(ctx, "core_souvenir_aligned"))
        r4_note = "R4 首领战后同步关闭普通商店卡。" if ctx.room == 4 else "R9 战后同步评估拆解与终局载体衔接。"
        if aligned:
            return (
                "优先强化现有核心纪念品",
                f"当前纪念品与激活路线高度契合，优先升级核心纪念品或核心技能强化；{r4_note}",
                template.cost_desc,
                None,
                None,
            )
        return (
            "优先更换更契合路线的纪念品",
            f"当前纪念品与后续路线契合度偏低，优先借战后炸毛怪更换纪念品以稳住中后期节奏；{r4_note}",
            template.cost_desc,
            "更换将失去原纪念品效果，请确认新纪念品与当前主备路线一致。",
            None,
        )

    if npc_id == "super_frog":
        empty_sockets = _read_non_neg_int(ctx, "compatible_empty_sockets")
        if empty_sockets == 0:
            return (
                "无兼容空孔，先查替代载体或拆解",
                "目标终局载体当前兼容空孔为 0，满孔禁止直接镶嵌，请先检查替代载体或评估破烂王拆解方案。",
                "消耗 1 次超绝蛙机会且需至少 1 个兼容空孔",
                "无兼容空孔，先查替代载体或拆解；切勿在无空孔时盲目触发超绝蛙。",
                None,
            )
        return (
            "保留兼容空孔并用于终局载体强化",
            f"当前检测到 {empty_sockets} 个兼容空孔，可为超绝蛙预留并在确认终局载体后完成镶嵌。",
            f"占用目标载体 1 个兼容空孔（当前余 {empty_sockets} 孔）",
            "避免将超绝蛙消耗在即将替换的过渡装备上。",
            None,
        )

    if npc_id == "junk_king":
        has_key_augments = bool(_read_field(ctx, "has_key_augments"))
        preserves_core = _read_field(ctx, "dismantle_preserves_core")
        slots = _read_optional_non_neg_int(ctx, "free_main_slots")
        slot_note = (
            "当前主格无空位，拆解前需确认回收组件存放空间。"
            if slots == 0
            else f"当前主格空位 {slots} 个。"
            if slots is not None
            else "拆解前请确认背包空位充足。"
        )
        if has_key_augments:
            if preserves_core is False:
                return (
                    "暂缓拆解，评估关键强化损失",
                    f"该装备承载关键强化且拆解无法完整保留核心强化，请先对比替代载体后再决定；{slot_note}",
                    template.cost_desc,
                    "切勿直接卖出承载关键强化的过渡件，避免强化全部归零。",
                    None,
                )
            return (
                "优先拆解而非直接卖出",
                f"该装备附着关键强化，直接卖出将造成全损；核对拆解留存规则后再行拆解以衔接终局载体。{slot_note}",
                template.cost_desc,
                "拆解会立即失去原装备本体属性，请确认下一关战力不断档。",
                None,
            )
        return (
            "可按需拆解回收组件或腾位",
            f"该装备未附着关键强化，拆解损失较低，可按配方缺口或空位需求灵活拆解。{slot_note}",
            template.cost_desc,
            None,
            None,
        )

    if npc_id == "slick_stash":
        has_unique = _read_required_bool(ctx, "has_unique_mobility_or_save")
        spans_r9 = ctx.room in (7, 8)
        if spans_r9 and has_unique:
            warning = (
                f"暂缓寄存唯一移速鞋或保命装，预计 R{ret_room} 归还且跨越 R9 首领战"
            )
            return (
                "暂缓寄存唯一移速鞋或保命装",
                f"当前在 R{ctx.room} 寄存预计 R{ret_room} 归还，直接跨越 R9 首领战；未看见归还前不计入可用战力。",
                f"装备离身 2 关（预计 R{ret_room} 归还，跨越 R9 首领战）",
                warning,
                ret_room,
            )
        if spans_r9:
            return (
                "仅可寄存非核心冗余装，R10 核对归还",
                f"当前在 R{ctx.room} 寄存预计 R{ret_room} 归还，将跨越 R9 首领战；确认不影响 R9 防护与机动后再寄存非核心装备。",
                f"装备离身 2 关（预计 R{ret_room} 归还）",
                f"跨越 R9 首领战，未在 R{ret_room} 看见实机归还前不计入可用战力。",
                ret_room,
            )
        if has_unique:
            return (
                "避开唯一移速与保命装后再决定寄存",
                f"预计 R{ret_room} 归还；即便未跨越 R9 首领战，也应避免寄存唯一移速鞋或保命装，优先选择冗余件。",
                f"装备离身 2 关（预计 R{ret_room} 归还）",
                f"寄存期间装备不可用，需在 R{ret_room} 实机核对归还。",
                ret_room,
            )
        return (
            f"可评估寄存闲置装，预计 R{ret_room} 归还",
            f"当前未跨越 R9 首领战且不涉及唯一移速/保命装，可寄存可暂离主格的装备并在 R{ret_room} 核对归还。",
            f"装备离身 2 关（预计 R{ret_room} 归还）",
            f"未在 R{ret_room} 看见归还前，不将该装备计入可用战力。",
            ret_room,
        )

    if npc_id == "copier":
        candidates = _read_field(ctx, "copy_candidates")
        free_slots = _read_optional_non_neg_int(ctx, "free_main_slots")
        if isinstance(candidates, int) and not isinstance(candidates, bool):
            count = candidates
            desc = f"{count} 件候选装备"
        elif isinstance(candidates, Sequence) and not isinstance(candidates, (str, bytes)):
            count = len(candidates)
            desc = "、".join(str(x) for x in candidates) if candidates else "0 件"
        else:
            count = 1
            desc = str(candidates)

        if count <= 0:
            return (
                "无有效复制候选，暂缓操作",
                "当前复制候选池为空，先确认可复制装备位置后再使用复印哥。",
                template.cost_desc,
                "候选池为空时触发无法获得有效收益。",
                None,
            )
        if count == 1:
            return (
                "候选池纯净，适合定向复制",
                f"当前复制候选池仅含 1 项（{desc}），无杂件稀释风险，可直接核对主格空位后执行复制。",
                template.cost_desc,
                "主格已满时注意复制品落入背包不会立即生效。" if free_slots == 0 else None,
                None,
            )
        return (
            "先收缩候选池再考虑复制",
            f"当前复制候选池包含 {count} 项（{desc}），存在杂件稀释风险，建议先清理或隔离低价值过渡件后再复制。",
            template.cost_desc,
            "候选池过多会降低命中核心件概率，不臆测具体随机命中收益。",
            None,
        )

    if npc_id == "iron_reforge":
        is_core = bool(_read_field(ctx, "target_is_core_or_socketed"))
        if is_core:
            return (
                "禁止重铸核心装备或已镶嵌载体",
                "投入核心装备或附着关键强化的载体存在不可逆战力断层风险，建议跳过老铁重铸。",
                template.cost_desc,
                "全件重铸为随机置换，核心装或已插孔载体不可投入。",
                None,
            )
        return (
            "仅可重铸闲置或偏离路线成品",
            "目标装备非核心且无关键强化绑定，可承受整件随机置换风险；重铸落地后再根据实际新装备重新规划。",
            template.cost_desc,
            "随机重铸结果不可提前保证，后续推演须在看到新装备后重新计算。",
            None,
        )

    if npc_id == "asmodeus":
        lives = _read_non_neg_int(ctx, "lives")
        life_cap = _read_non_neg_int(ctx, "life_cap")
        if life_cap <= 2 or lives <= 1:
            return (
                "拒绝契约，保住永久复活上限",
                f"当前余命 {lives}、生命上限 {life_cap} 已接近底线，禁止再永久扣减复活上限。",
                f"永久扣减复活上限（当前 {lives}/{life_cap}）",
                "生命上限过低时接受阿斯摩蒂尔契约会直接危及高难度终局容错。",
                None,
            )
        if ctx.difficulty >= 5 and life_cap <= 3:
            return (
                "高难度谨慎权衡，默认暂缓",
                f"难度 {ctx.difficulty} 下生命上限仅 {life_cap}（余命 {lives}），永久扣减上限对 R13–R16 容错打击大，除非解决致命瓶颈否则不建议签约。",
                f"永久扣减复活上限（当前 {lives}/{life_cap}）",
                "永久上限扣减无法通过 R13 商店买命恢复。",
                None,
            )
        return (
            "按契约回报对比永久上限代价",
            f"当前生命状态 {lives}/{life_cap}（难度 {ctx.difficulty}），具备一定容错余量；仅当契约回报明显补齐关键短板时考虑签约。",
            f"永久扣减复活上限（当前 {lives}/{life_cap}）",
            "签约后复活上限永久下降，需留足终局前保命与买命空间。",
            None,
        )

    if npc_id == "egg_uncle":
        free_slots = _read_non_neg_int(ctx, "free_main_slots")
        team_has_sustain = _read_field(ctx, "team_has_sustain")
        if free_slots <= 0:
            return (
                "主格已满，暂缓接取护蛋",
                "当前主格空位为 0，接取蛋叔护蛋会挤占现有核心装备位，建议先清理冗余过渡件或放弃护蛋。",
                "占用 1 个主格位并承担护蛋治疗/保护压力",
                "主格满时强行接取会直接损失 1 件主格装备的即时战力。",
                None,
            )
        if team_has_sustain is False:
            return (
                "谨慎接取，警惕治疗与续航代价",
                f"当前主格有 {free_slots} 个空位，但队伍续航偏紧，接取护蛋可能放大治疗与掉命压力，请结合下关风险权衡。",
                f"占用 1 个主格位（余 {free_slots} 空位）与护蛋续航压力",
                "队伍缺回复时护蛋容易导致额外掉命，优先保证生存底线。",
                None,
            )
        return (
            "可接取护蛋并留意首领战后结算",
            f"当前主格有 {free_slots} 个空位，可承接护蛋占用，在 R4 等首领战后节点及时核对结算回报。",
            f"占用 1 个主格位（余 {free_slots} 空位）与常规护蛋保护",
            None,
            None,
        )

    if npc_id == "rubick":
        has_book = _read_required_bool(ctx, "has_book")
        has_scroll_only = bool(_read_field(ctx, "has_scroll_only"))
        if ctx.difficulty < 6:
            return (
                "当前难度无需准备隐藏门票",
                f"当前为难度 {ctx.difficulty}（低于 6），不触发隐藏线要求，无需为拉比克的书额外留钱。",
                "无隐藏线留钱需求",
                None,
                None,
            )
        if has_book:
            if ctx.room in (12, 13):
                return (
                    "已持真书，核对 R13 交书与传送结果",
                    "已持有拉比克的书，停止重复留钱；在 R13 交互位核对交付与是否成功传送至 R16 隐藏线。",
                    "门票已齐，无需重复留钱",
                    "若 R13 交书失败，仍保留常规 R14–R15 首领战准备建议。",
                    None,
                )
            return (
                "已持拉比克的书，停止重复留钱",
                "队伍已持有拉比克的书门票，无需再为门票重复预留金币，保留至 R13 完成交付即可。",
                "门票已齐，不再重复留钱",
                None,
                None,
            )
        if has_scroll_only:
            return (
                "卷轴不算门票，继续核对真书",
                "当前仅持有卷轴，卷轴不算拉比克的书！若仍计划走难 6+ 隐藏线，需继续核对真书并保留门票预算。",
                "需为拉比克的书真书预留实际标价预算",
                "切勿将卷轴误判为拉比克的书，否则 R13 无法完成隐藏线交付。",
                None,
            )
        return (
            "尚未持书，核对并预留真书预算",
            "难 6+ 隐藏线尚未获得拉比克的书，请核对商店与事件中的真书（卷轴不算）并保留门票预算。",
            "需预留拉比克的书实际价格预算",
            "卷轴不计为门票；若最终无法获取真书，需及时切回常规 R14–R15 路线。",
            None,
        )

    if npc_id == "shiny":
        needs_defense = bool(_read_field(ctx, "needs_defense"))
        if needs_defense:
            return (
                "优先选择抗性防护端",
                f"当前（难度 {ctx.difficulty}，R{ctx.room}）存在明显生存或抗性缺口，优先选闪闪的抗性侧以提升首领战容错。",
                template.cost_desc,
                "防护未达标前暂不优先追求纯技能输出增益。",
                None,
            )
        return (
            "可选择技能增强端",
            "当前基础抗性与生存条件相对充足，可选择闪闪的技能增强侧补足技能路线体验（具体数值以游戏实机面板为准）。",
            template.cost_desc,
            None,
            None,
        )

    if npc_id == "fatty":
        has_boots = bool(_read_field(ctx, "has_mobility_boots"))
        low_hp = bool(_read_field(ctx, "low_hp_pool"))
        if not has_boots:
            return (
                "优先保证移速，勿牺牲机动性",
                f"当前缺少可靠移速装（R{ctx.room}），建议优先保移速或补移速，避免在首领点名与奇观走位轮次吃满技能。",
                template.cost_desc,
                "缺失移速装时继续扣减移速会显著抬高减员风险。",
                None,
            )
        if low_hp:
            return (
                "移速已达标，优先补足生命容错",
                "已具备移速装支持且当前血量偏薄，可优先借肥仔补足生命上限以扛过首领爆发。",
                template.cost_desc,
                None,
                None,
            )
        return (
            "按终局首领机制微调生命与移速",
            "已具备基础移速装且血量健康，可依据后续首领走位压力或承伤职责在生命与移速间灵活取舍。",
            template.cost_desc,
            None,
            None,
        )

    if npc_id == "goofy":
        prefers_cd = bool(_read_field(ctx, "prefers_cooldown"))
        if prefers_cd:
            return (
                "优先选择冷却缩减方向",
                "当前核心技能与保命循环依赖冷却频率，优先选择憨包冷却侧以加快关键技能周转。",
                template.cost_desc,
                None,
                None,
            )
        return (
            "优先选择技能范围方向",
            "当前路线更依赖清杂覆盖与安全输出/施法距离，优先选择憨包范围侧以改善团战站位容错。",
            template.cost_desc,
            None,
            None,
        )

    if npc_id == "slark_mini":
        can_tolerate = bool(_read_field(ctx, "can_tolerate_variance"))
        if not can_tolerate or (ctx.difficulty >= 5 and ctx.room >= 12):
            return (
                "暂缓随机赌运，稳住当前面板",
                f"当前处于 R{ctx.room}（难度 {ctx.difficulty}）或容错偏紧，不建议承担当次随机属性负向波动风险。",
                template.cost_desc,
                "斯小拉结果完全随机，可能扣减关键属性，终局前以稳为主。",
                None,
            )
        return (
            "可谨慎尝试，结算后重新评估",
            "当前容错尚可承受单次属性波动，可按需尝试斯小拉；后续计划须待实际增减结果落地后再更新。",
            template.cost_desc,
            "随机增减结果不可提前预测，不计入未发生收益。",
            None,
        )

    if npc_id == "slardar_mini":
        has_save = bool(_read_field(ctx, "has_save_item"))
        lives = _read_non_neg_int(ctx, "lives")
        if not has_save or lives <= 1 or (ctx.difficulty >= 5 and lives <= 2):
            return (
                "暂缓接受承伤代价",
                f"当前余命 {lives}（难度 {ctx.difficulty}）且保命条件不足，接受斯小达承伤放大将大幅提高暴毙风险。",
                "换取输出方向增伤但放大自身承伤",
                "缺少保命装或余命告急时切勿叠高承伤风险。",
                None,
            )
        return (
            "已有保命底线，按输出缺口权衡",
            f"当前具备保命装且余命 {lives}，若队伍明显缺输出可权衡接受斯小达增伤侧，仍须密切盯防首领爆发。",
            "获得输出方向补强同时增加所受伤害（具体数值以实机面板为准）",
            "进入高危首领战前请确保保命装冷却就绪。",
            None,
        )

    if npc_id == "pogo":
        has_curse = _read_required_bool(ctx, "has_eldritch_curse")
        if has_curse and ctx.difficulty >= 3:
            return (
                "优先净化邪异/负面诅咒",
                f"当前为难度 {ctx.difficulty} 且检测到邪异/诅咒状态，优先通过波戈执行净化止损，再考虑升级强化；净化与买命须分别核算。",
                "消耗波戈净化机会（与买命分开计费）",
                "切勿带高危邪异诅咒进入首领战，且不可将净化预算与买命混算。",
                None,
            )
        if has_curse:
            return (
                "核对诅咒影响，优先考虑净化",
                f"低难度（难 {ctx.difficulty}）下检测到邪异诅咒，若影响核心格位或续航仍建议优先净化，否则再评估升级强化。",
                "消耗波戈操作机会（净化与升级二选一）",
                "核对背包邪异与发条诅咒状态，避免影响关键装备。",
                None,
            )
        return (
            "无待净化诅咒，优先升级核心强化",
            "当前无邪异诅咒负担，可直接利用波戈升级与主路线高度契合的核心强化条目。",
            "消耗波戈升级机会",
            None,
            None,
        )

    if npc_id == "fortuna":
        gap = _read_non_neg_int(ctx, "target_threshold_gap")
        guaranteed = _read_optional_non_neg_int(ctx, "guaranteed_gold")

        if gap == 0:
            return (
                "已达购买门槛，稳选保底收益",
                "当前距离目标购买门槛缺口为 0 金，无需为凑钱冒险赌运，直接领取保底收益最稳妥。",
                "放弃高波动赌运，锁定保底金币",
                None,
                None,
            )
        if guaranteed is not None:
            if guaranteed >= gap:
                return (
                    "保底足以跨过购买门槛，优先拿保底",
                    f"保底金币（{_format_gold(guaranteed)} 金）已覆盖当前购买门槛缺口（{_format_gold(gap)} 金），稳选保底即可完成本轮目标消费。",
                    f"保底 {_format_gold(guaranteed)} 金 >= 缺口 {_format_gold(gap)} 金",
                    "保底已足够跨门槛时切勿冒险赌运，避免失手跌破购买线。",
                    None,
                )
            rem_gap = gap - guaranteed
            return (
                "保底不足以跨门槛，谨慎权衡留钱或风险项",
                f"保底金币（{_format_gold(guaranteed)} 金）较购买门槛缺口（{_format_gold(gap)} 金）仍差 {_format_gold(rem_gap)} 金；"
                "请对比稳拿保底留钱到下回合与风险选项失败代价，不臆测随机期望回报。",
                f"保底 {_format_gold(guaranteed)} 金 < 缺口 {_format_gold(gap)} 金（仍差 {_format_gold(rem_gap)} 金）",
                "风险选项存在收益低于保底的可能，若关联买命或门票预算请优先保底。",
                None,
            )
        return (
            "核对界面保底金额是否覆盖缺口",
            f"当前距目标购买门槛差 {_format_gold(gap)} 金；请直接对比福尔图娜界面保底金币，若保底 >= {_format_gold(gap)} 金则稳选保底，否则谨慎评估延后购买。",
            f"目标购买门槛缺口 {_format_gold(gap)} 金（保底金额待界面核对）",
            "未核对保底金额前不臆测随机选项回报。",
            None,
        )

    raise AssertionError(f"Unhandled npc_id: {npc_id!r}")


def evaluate_npc(npc_id: str, ctx: NpcContext) -> NpcAdvice:
    """Evaluate one of the 18 Midway NPCs across all four explicit states."""
    if npc_id not in NPC_TEMPLATES:
        raise KeyError(f"Unknown npc_id: {npc_id!r}")
    if not isinstance(ctx, NpcContext):
        raise TypeError(f"ctx must be NpcContext, got {type(ctx).__name__}")

    template = NPC_TEMPLATES[npc_id]
    ret_room = _expected_return_room(template, ctx.room)

    if ctx.completed:
        return NpcAdvice(
            npc_id=template.npc_id,
            name_zh=template.name_zh,
            status="completed",
            action="已完成交互，收起提示",
            reason=f"{template.name_zh}已完成（依据：{template.completion_evidence}），不再重复提醒。",
            cost_summary="已完成，无新增支出",
            risk_warning=None,
            expected_return_room=ret_room,
            missing_fields=(),
            hide_overlay=True,
        )

    if not ctx.present or ctx.room not in template.allowed_rooms:
        if ctx.room not in template.allowed_rooms:
            absent_reason = (
                f"当前房间 R{ctx.room} 不在{template.name_zh}允许出现区间"
                f"（{_format_room_spans(template.allowed_rooms)}），保持隐藏。"
            )
        else:
            absent_reason = (
                f"当前界面未出现{template.name_zh}（可见线索：{template.visible_cue}），保持隐藏。"
            )
        return NpcAdvice(
            npc_id=template.npc_id,
            name_zh=template.name_zh,
            status="absent",
            action="未出现，保持隐藏",
            reason=absent_reason,
            cost_summary="未触发",
            risk_warning=None,
            expected_return_room=None,
            missing_fields=(),
            hide_overlay=True,
        )

    missing = tuple(
        field_name
        for field_name in template.required_fields
        if _read_field(ctx, field_name) is None
    )
    if missing:
        return NpcAdvice(
            npc_id=template.npc_id,
            name_zh=template.name_zh,
            status="insufficient_info",
            action="信息不足，请先核对实际界面",
            reason=(
                f"判断{template.name_zh}（{template.key_comparison}）缺少必要字段："
                f"{', '.join(missing)}。请核对游戏实机面板后再决策，不臆测成本或收益。"
            ),
            cost_summary=f"待核对（参考：{template.cost_desc}）",
            risk_warning=f"注意事项：{template.lost_capability}",
            expected_return_room=ret_room,
            missing_fields=missing,
            hide_overlay=(ctx.stage == "combat"),
        )

    action, reason, cost_summary, risk_warning, present_ret_room = _evaluate_present_npc(
        template, ctx
    )
    return NpcAdvice(
        npc_id=template.npc_id,
        name_zh=template.name_zh,
        status="present",
        action=action,
        reason=reason,
        cost_summary=cost_summary,
        risk_warning=risk_warning,
        expected_return_room=present_ret_room,
        missing_fields=(),
        hide_overlay=(ctx.stage == "combat"),
    )


__all__ = [
    "NPC_STATES",
    "NpcTemplate",
    "NpcContext",
    "NpcAdvice",
    "NPC_TEMPLATES",
    "list_npcs_for_room",
    "evaluate_npc",
]
