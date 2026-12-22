"""Multi-step budget enumerator and structured purchase rationale (v0.7 T20 & T21).

Pure Python standard-library module. Never mutates caller state or deducts gold
when producing advice; every multi-step plan simulates cumulative gold and
inventory slot changes sequentially and terminates before any RNG event.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Any, Iterable, Mapping, Sequence


_ENTITY_ZH: dict[str, str] = {
    "ballista": "弩炮",
    "ballista_scroll": "卷轴",
    "hurricane_pike": "飓风长戟",
    "hurricane_pike_scroll": "飓风长戟卷轴",
    "devils_will": "魔鬼意志",
    "devils_will_scroll": "魔鬼意志卷轴",
    "paladin_sword": "骑士剑",
    "paladin_sword_scroll": "骑士剑卷轴",
    "spell_prism": "法术棱镜",
    "spell_prism_scroll": "法术棱镜卷轴",
    "dragon_lance": "魔龙枪",
    "enchanted_quiver": "附魔箭袋",
    "quickening_charm": "加速护符",
    "force_staff": "原力法杖",
    "black_king_bar": "黑皇杖",
    "bracer": "护腕",
    "rubick_book": "拉比克的书",
}

_TRIGGER_SHELF_REFRESH = "货架刷新"
_TRIGGER_TARGET_GONE = "目标商品消失"
_TRIGGER_FREE_REFRESH = "出现免费刷新"
_TRIGGER_LIFE_OR_GOLD = "完成买命或余额变动"
_TRIGGER_UNKNOWN_PRICE = "未知价格确认后"
_TRIGGER_SLOT_CHANGE = "背包空位变化"
_TRIGGER_CLEANSE_CHANGE = "完成净化或状态变更"


def _is_nonneg_int(value: Any) -> bool:
    return type(value) is int and value >= 0


def _norm_id(entity_id: str) -> str:
    return entity_id.strip().lower().replace(" ", "_").replace("-", "_")


def _prio_bonus(priority: float, scale: float = 4.0) -> float:
    """Bounded strictly-monotonic priority adjustment in (-scale, +scale)."""
    p = float(priority)
    return (p / (abs(p) + 10.0)) * scale


def format_gold(amount: int) -> str:
    """Format an integer gold amount with thousands separators."""
    if type(amount) is not int:
        raise ValueError("金币数额必须为整数")
    return f"{amount:,}"


def effective_price(
    price: int | None,
    discount_rate: float = 0.0,
    already_discounted: bool = False,
) -> int | None:
    """Compute effective price without ever double-discounting already-discounted items."""
    if price is None:
        return None
    if not _is_nonneg_int(price):
        raise ValueError("价格必须为非负整数")
    if isinstance(discount_rate, bool) or not isinstance(discount_rate, (int, float)):
        raise ValueError("折扣率必须为数字")
    rate = float(discount_rate)
    if not 0.0 <= rate <= 1.0:
        raise ValueError("折扣率必须在 0.0 到 1.0 之间")
    if already_discounted or rate <= 0.0:
        return price
    return max(0, int(round(price * (1.0 - rate))))


def _entity_zh(entity_id: str) -> str:
    return _ENTITY_ZH.get(_norm_id(entity_id), entity_id)


def _offer_label(offer: BudgetOffer) -> str:
    if offer.label.strip():
        return offer.label.strip()
    return _entity_zh(offer.entity_id)


def _scroll_gap_label(offer: BudgetOffer) -> str:
    if offer.label.strip():
        return offer.label.strip()
    norm = _norm_id(offer.entity_id)
    if offer.is_target_scroll or "scroll" in norm:
        return "卷轴"
    return _entity_zh(offer.entity_id)


def _reserve_verb(reserve: ReserveRequirement) -> str:
    if reserve.label.strip():
        return reserve.label.strip()
    if reserve.kind == "buy_life":
        return "先补一命"
    if reserve.kind == "cleanse":
        return "先净化负面效果"
    if reserve.kind == "book":
        return "先留书钱"
    return f"预留{reserve.kind}"


def _active_inventory_ids(inventory: Iterable[Any]) -> list[str]:
    """Extract normalized entity IDs of active (non-stashed) inventory items."""
    result: list[str] = []
    for item in inventory:
        if isinstance(item, str):
            result.append(_norm_id(item))
            continue
        if isinstance(item, dict):
            if item.get("location", "main") == "stash":
                continue
            eid = item.get("entity_id")
            if isinstance(eid, str) and eid.strip():
                result.append(_norm_id(eid))
            continue
        location = getattr(item, "location", "main")
        if location == "stash":
            continue
        eid = getattr(item, "entity_id", None)
        if isinstance(eid, str) and eid.strip():
            result.append(_norm_id(eid))
    return result


@dataclass(frozen=True)
class BudgetOffer:
    slot_id: str
    entity_id: str
    price: int | None
    priority: float = 0.0
    is_target_scroll: bool = False
    craft_target: str | None = None
    already_discounted: bool = False
    pinned: bool = False
    can_pin: bool = True
    consumes_slot: bool = True
    label: str = ""
    requires_craft: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.slot_id, str) or not self.slot_id.strip():
            raise ValueError("货位编号不能为空")
        if not isinstance(self.entity_id, str) or not self.entity_id.strip():
            raise ValueError("商品标识不能为空")
        if self.price is not None and not _is_nonneg_int(self.price):
            raise ValueError("商品价格必须为非负整数或 None")
        if isinstance(self.priority, bool) or not isinstance(self.priority, (int, float)):
            raise ValueError("优先级必须为数字")


@dataclass(frozen=True)
class ReserveRequirement:
    kind: str
    label: str
    cost: int | None
    already_discounted: bool = False
    mandatory: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or not self.kind.strip():
            raise ValueError("预留类型不能为空")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("预留标签不能为空")
        if self.cost is not None and not _is_nonneg_int(self.cost):
            raise ValueError("预留费用必须为非负整数或 None")


@dataclass(frozen=True)
class BudgetContext:
    room: int
    gold: int | None
    free_slots: int | None = None
    offers: tuple[BudgetOffer, ...] = ()
    reserves: tuple[ReserveRequirement, ...] = ()
    refresh_cost: int | None = None
    pin_cost: int = 0
    discount_rate: float = 0.0
    owned_inventory: tuple[Any, ...] = ()

    def __post_init__(self) -> None:
        if not _is_nonneg_int(self.room):
            raise ValueError("房间号必须为非负整数")
        if self.gold is not None and not _is_nonneg_int(self.gold):
            raise ValueError("当前金币必须为非负整数或 None")
        if self.free_slots is not None and not _is_nonneg_int(self.free_slots):
            raise ValueError("剩余格子数必须为非负整数或 None")
        if self.refresh_cost is not None and not _is_nonneg_int(self.refresh_cost):
            raise ValueError("刷新费用必须为非负整数或 None")
        if not _is_nonneg_int(self.pin_cost):
            raise ValueError("钉住费用必须为非负整数")
        if isinstance(self.discount_rate, bool) or not isinstance(self.discount_rate, (int, float)):
            raise ValueError("折扣率必须为数字")
        if not 0.0 <= float(self.discount_rate) <= 1.0:
            raise ValueError("折扣率必须在 0.0 到 1.0 之间")
        seen_slots: set[str] = set()
        for offer in self.offers:
            if offer.slot_id in seen_slots:
                raise ValueError(f"重复的货位编号: {offer.slot_id}")
            seen_slots.add(offer.slot_id)


@dataclass(frozen=True)
class ActionStep:
    kind: str
    target_id: str | None
    slot_id: str | None
    cost: int | None
    balance_after: int | None
    label: str
    reason: str


@dataclass(frozen=True)
class ActionPlan:
    plan_id: str
    steps: tuple[ActionStep, ...]
    total_cost: int | None
    remaining_gold: int | None
    remaining_slots: int | None
    score: float
    summary: str
    reason: str
    shortfall: int | None = None
    stops_before_rng: bool = True


@dataclass(frozen=True)
class BudgetDecision:
    """Budget recommendation with primary, secondary, alternatives, gaps & triggers.

    Note: ``alternatives`` contains all evaluated non-primary plans in ranked order,
    with ``secondary = alternatives[0] if alternatives else None``.
    """

    primary: ActionPlan
    secondary: ActionPlan | None
    alternatives: tuple[ActionPlan, ...]
    discretionary_gold: int | None
    shortfalls: dict[str, int]
    blocked_reasons: tuple[str, ...]
    recompute_triggers: tuple[str, ...]
    do_not_sum_balances: bool = True


@dataclass(frozen=True)
class _ShopProxy:
    slot_id: str
    entity_id: str
    price: int | None
    already_discounted: bool = True


@dataclass(frozen=True)
class _CraftCandidate:
    target_id: str
    recipe_id: str
    cost: int
    consumed_inventory_uids: tuple[str, ...]
    consumed_offer_slots: tuple[str, ...]
    slot_delta: int
    priority: float
    from_recipe_graph: bool
    reason: str


def _iter_graph_recipes(recipe_graph: Any) -> list[Any]:
    """Retrieve all recipes from a duck-typed RecipeGraph."""
    if recipe_graph is None:
        return []
    for attr in ("all_recipes", "list_recipes"):
        fn = getattr(recipe_graph, attr, None)
        if callable(fn):
            return list(fn())
    raw = getattr(recipe_graph, "recipes", None)
    if isinstance(raw, dict):
        return list(raw.values())
    if isinstance(raw, (list, tuple, set)):
        return list(raw)
    raw_by_target = getattr(recipe_graph, "_by_target", None)
    if isinstance(raw_by_target, dict):
        collected: list[Any] = []
        for items in raw_by_target.values():
            collected.extend(items)
        return collected
    return []


def _collect_triggers(
    ctx: BudgetContext,
    *,
    has_unknown: bool,
    slot_blocked: bool,
) -> tuple[str, ...]:
    triggers: list[str] = [_TRIGGER_SHELF_REFRESH]
    if ctx.offers:
        triggers.append(_TRIGGER_TARGET_GONE)
    if ctx.refresh_cost is None or ctx.refresh_cost > 0:
        triggers.append(_TRIGGER_FREE_REFRESH)
    if ctx.gold is not None or any(r.kind == "buy_life" for r in ctx.reserves) or ctx.reserves:
        triggers.append(_TRIGGER_LIFE_OR_GOLD)
    if has_unknown:
        triggers.append(_TRIGGER_UNKNOWN_PRICE)
    if slot_blocked:
        triggers.append(_TRIGGER_SLOT_CHANGE)
    if any(r.kind == "cleanse" for r in ctx.reserves):
        triggers.append(_TRIGGER_CLEANSE_CHANGE)
    return tuple(dict.fromkeys(triggers))


def _record_shortfall(shortfalls: dict[str, int], key: str, gap: int, *, alt_key: str | None = None) -> None:
    if gap <= 0:
        return
    if key not in shortfalls:
        shortfalls[key] = gap
    elif gap < shortfalls[key]:
        if alt_key and alt_key != key:
            shortfalls[alt_key] = shortfalls[key]
        shortfalls[key] = gap
    elif alt_key and alt_key != key and gap != shortfalls[key]:
        shortfalls[alt_key] = gap


def _discover_craft_candidates(
    ctx: BudgetContext,
    offer_prices: dict[str, int | None],
    recipe_graph: Any,
    blocked_reasons: list[str],
    target_priorities: Mapping[str, float] | None = None,
) -> tuple[dict[str, _CraftCandidate], dict[str, str]]:
    """Discover craftable targets and map offer slot -> craft_target."""
    candidates: dict[str, _CraftCandidate] = {}
    slot_to_target: dict[str, str] = {}
    offers_by_slot = {o.slot_id: o for o in ctx.offers}
    offer_entity_norms = {_norm_id(o.entity_id) for o in ctx.offers}

    if recipe_graph is not None:
        resolve = getattr(recipe_graph, "resolve_id", _norm_id)
        offer_resolved = {resolve(o.entity_id) for o in ctx.offers}
        shop_proxies = tuple(
            _ShopProxy(
                slot_id=o.slot_id,
                entity_id=o.entity_id,
                price=offer_prices[o.slot_id],
                already_discounted=True,
            )
            for o in ctx.offers
        )
        candidate_targets: list[str] = []
        seen_targets: set[str] = set()
        for o in ctx.offers:
            if o.craft_target:
                resolved_t = resolve(o.craft_target)
                if resolved_t not in seen_targets:
                    candidate_targets.append(o.craft_target)
                    seen_targets.add(resolved_t)
        for rec in _iter_graph_recipes(recipe_graph):
            scroll_id = getattr(rec, "scroll_id", None)
            part_resolved = {resolve(p.entity_id) for p in getattr(rec, "parts", ())}
            scroll_resolved = resolve(scroll_id) if isinstance(scroll_id, str) and scroll_id else None
            if (scroll_resolved and scroll_resolved in offer_resolved) or (part_resolved & offer_resolved):
                tid = rec.target_id
                resolved_tid = resolve(tid)
                if resolved_tid not in seen_targets:
                    candidate_targets.append(tid)
                    seen_targets.add(resolved_tid)

        for target_id in candidate_targets:
            routes = list(recipe_graph.routes_for(target_id))
            best_eval = None
            unknown_seen = False
            for rec in routes:
                ev = recipe_graph.evaluate_route(rec, ctx.owned_inventory, shop_proxies)
                if ev.has_unknown_price:
                    unknown_seen = True
                    continue
                if ev.craftable_now:
                    if best_eval is None or (
                        ev.known_gold_cost,
                        len(ev.consumed_offer_slots),
                    ) < (
                        best_eval.known_gold_cost,
                        len(best_eval.consumed_offer_slots),
                    ):
                        best_eval = ev
            if best_eval is not None:
                consumed_inv = tuple(best_eval.consumed_inventory_uids)
                consumed_slots = tuple(best_eval.consumed_offer_slots)
                if not consumed_slots:
                    continue
                # Combining existing inventory items into 1 crafted item frees slots.
                slot_delta = 1 - len(consumed_inv) if consumed_inv else 1
                slot_priority = max(
                    (offers_by_slot[sid].priority for sid in consumed_slots if sid in offers_by_slot),
                    default=0.0,
                )
                target_prio: float | None = None
                if target_priorities:
                    resolved_tid = resolve(target_id)
                    if resolved_tid in target_priorities:
                        target_prio = float(target_priorities[resolved_tid])
                    elif target_id in target_priorities:
                        target_prio = float(target_priorities[target_id])
                if target_prio is None:
                    priority = slot_priority
                elif target_prio < 0:
                    priority = min(slot_priority, target_prio)
                else:
                    priority = max(slot_priority, target_prio)
                reason = (
                    f"已有组件可配合货位 {'/'.join(consumed_slots)} 合成{_entity_zh(target_id)}"
                    if consumed_inv
                    else f"购齐货位 {'/'.join(consumed_slots)} 可直接合成{_entity_zh(target_id)}"
                )
                candidates[target_id] = _CraftCandidate(
                    target_id=target_id,
                    recipe_id=best_eval.recipe_id,
                    cost=best_eval.known_gold_cost,
                    consumed_inventory_uids=consumed_inv,
                    consumed_offer_slots=consumed_slots,
                    slot_delta=slot_delta,
                    priority=priority,
                    from_recipe_graph=True,
                    reason=reason,
                )
                for sid in consumed_slots:
                    slot_to_target[sid] = target_id
            elif unknown_seen:
                blocked_reasons.append(
                    f"{_entity_zh(target_id)} 合成涉及未知价格商品，暂不给出具体金额合成建议"
                )
        return candidates, slot_to_target

    # Fallback craft detection when no external RecipeGraph is supplied.
    active_ids = _active_inventory_ids(ctx.owned_inventory)
    active_set = set(active_ids)
    for o in ctx.offers:
        price = offer_prices[o.slot_id]
        if price is None:
            continue
        target_id = o.craft_target
        inferred_ballista = (
            target_id is None
            and _norm_id(o.entity_id) == "ballista_scroll"
            and {"enchanted_quiver", "dragon_lance"} <= active_set
        )
        if inferred_ballista:
            target_id = "ballista"
        if target_id is None:
            continue
        is_scroll = o.is_target_scroll or "scroll" in _norm_id(o.entity_id)
        if inferred_ballista:
            consumed_inv = ("enchanted_quiver", "dragon_lance")
            slot_delta = -1
            reason = f"已持有魔龙枪与附魔箭袋，买入{_offer_label(o)}即可合成{_entity_zh(target_id)}"
        elif is_scroll:
            consumed_inv = ()
            slot_delta = 0
            reason = f"买入{_offer_label(o)}即可完成{_entity_zh(target_id)}合成"
        else:
            consumed_inv = ()
            slot_delta = 1 if o.consumes_slot else 0
            reason = f"买入{_offer_label(o)}可合成{_entity_zh(target_id)}"

        cand = _CraftCandidate(
            target_id=target_id,
            recipe_id=f"direct:{target_id}:{o.slot_id}",
            cost=price,
            consumed_inventory_uids=consumed_inv,
            consumed_offer_slots=(o.slot_id,),
            slot_delta=slot_delta,
            priority=o.priority,
            from_recipe_graph=False,
            reason=reason,
        )
        prev = candidates.get(target_id)
        if prev is None or cand.cost < prev.cost:
            candidates[target_id] = cand
            slot_to_target[o.slot_id] = target_id

    return candidates, slot_to_target


def _identify_target_scroll_offers(
    ctx: BudgetContext,
    slot_to_target: dict[str, str],
) -> list[BudgetOffer]:
    explicit = [o for o in ctx.offers if o.is_target_scroll]
    if explicit:
        return explicit
    active_set = set(_active_inventory_ids(ctx.owned_inventory))
    inferred: list[BudgetOffer] = []
    for o in ctx.offers:
        if o.requires_craft:
            continue
        norm = _norm_id(o.entity_id)
        is_scroll_name = "scroll" in norm or "卷轴" in o.entity_id
        if o.slot_id in slot_to_target and is_scroll_name:
            inferred.append(o)
        elif norm == "ballista_scroll" and {"enchanted_quiver", "dragon_lance"} <= active_set:
            inferred.append(o)
    if len(inferred) > 1:
        inferred.sort(key=lambda o: (-o.priority, o.price is None, o.price or 0, o.slot_id))
        return [inferred[0]]
    return inferred


def _compute_target_scroll_reserve(
    target_scrolls: Sequence[BudgetOffer],
    offer_prices: dict[str, int | None],
) -> tuple[int, bool]:
    """Return (reserved_cost_for_target_scrolls, has_unknown_target_scroll_price)."""
    cheapest_by_entity: dict[str, int] = {}
    has_unknown = False
    for o in target_scrolls:
        price = offer_prices[o.slot_id]
        if price is None:
            has_unknown = True
            continue
        key = _norm_id(o.entity_id)
        if key not in cheapest_by_entity or price < cheapest_by_entity[key]:
            cheapest_by_entity[key] = price
    return sum(cheapest_by_entity.values()), has_unknown


def _format_reserve_prefix(steps: Sequence[ActionStep]) -> str:
    if len(steps) == 1:
        return steps[0].label
    return " → ".join(s.label for s in steps)


def _rank_plans(plans: list[ActionPlan]) -> list[ActionPlan]:
    # Deterministic tie-breaking: higher score, lower cost (prefer known), higher remaining_gold, plan_id.
    return sorted(
        plans,
        key=lambda p: (
            -p.score,
            p.total_cost is None,
            p.total_cost if p.total_cost is not None else 0,
            -(p.remaining_gold if p.remaining_gold is not None else -10**9),
            p.plan_id,
        ),
    )


def plan_budget(
    ctx: BudgetContext,
    *,
    recipe_graph: Any = None,
    target_priorities: Mapping[str, float] | None = None,
) -> BudgetDecision:
    """Enumerate valid multi-step budget plans without mutating ``ctx``.

    Evaluates skip, mandatory/optional reserves (buy_life, book, cleanse),
    craft, single buy, buy_two, pin, and refresh. Simulates gold and free_slots
    sequentially at every step and terminates before any RNG event.
    """
    blocked_reasons: list[str] = []
    shortfalls: dict[str, int] = {}
    has_unknown = ctx.gold is None or ctx.refresh_cost is None
    slot_blocked = False

    # 1. Resolve effective costs for reserves & offers (strictly no double-discounting).
    reserve_costs: list[tuple[ReserveRequirement, int | None]] = []
    for r in ctx.reserves:
        if r.already_discounted and ctx.discount_rate > 0.0:
            blocked_reasons.append(f"{r.label}已为折扣价，禁止重复折算")
        eff = effective_price(r.cost, ctx.discount_rate, r.already_discounted)
        if eff is None:
            has_unknown = True
        reserve_costs.append((r, eff))

    offer_prices: dict[str, int | None] = {}
    for o in ctx.offers:
        if o.already_discounted and ctx.discount_rate > 0.0:
            blocked_reasons.append(f"{_offer_label(o)}（{o.slot_id}）已为折扣价，禁止重复折算")
        eff = effective_price(o.price, ctx.discount_rate, o.already_discounted)
        if eff is None:
            has_unknown = True
            blocked_reasons.append(
                f"{_offer_label(o)}（{o.slot_id}）价格未知，暂不给出具体金额购买建议"
            )
        offer_prices[o.slot_id] = eff

    mandatory_reserves = [(r, c) for r, c in reserve_costs if r.mandatory]
    optional_reserves = [(r, c) for r, c in reserve_costs if not r.mandatory]

    unknown_mandatory = [r for r, c in mandatory_reserves if c is None]
    for r, c in optional_reserves:
        if c is None:
            blocked_reasons.append(f"{r.label}费用未知，暂不给出具体金额建议")

    # 2. Halt all concrete gold-spend plans when gold or any mandatory reserve cost is unknown.
    if ctx.gold is None or unknown_mandatory:
        reasons: list[str] = []
        if ctx.gold is None:
            msg = "当前金币未知，暂停具体金额购买与刷新建议，请先确认余额"
            blocked_reasons.append(msg)
            reasons.append(msg)
        for r in unknown_mandatory:
            msg = f"{r.label}费用未知，暂停具体金额建议，请先确认实价"
            blocked_reasons.append(msg)
            reasons.append(msg)
        combined_reason = "；".join(reasons)
        summary = (
            "金币未知，暂不给出具体金额建议，请先确认余额"
            if ctx.gold is None
            else f"{unknown_mandatory[0].label}费用未知，暂不给出具体金额建议"
        )
        verify_step = ActionStep(
            kind="skip",
            target_id=None,
            slot_id=None,
            cost=None,
            balance_after=None,
            label="先核对金币与必留费用",
            reason=combined_reason,
        )
        verify_plan = ActionPlan(
            plan_id="verify_unknown_budget",
            steps=(verify_step,),
            total_cost=None,
            remaining_gold=None,
            remaining_slots=ctx.free_slots,
            score=0.0,
            summary=summary,
            reason=combined_reason,
            shortfall=None,
            stops_before_rng=True,
        )
        return BudgetDecision(
            primary=verify_plan,
            secondary=None,
            alternatives=(),
            discretionary_gold=None,
            shortfalls={},
            blocked_reasons=tuple(dict.fromkeys(blocked_reasons)),
            recompute_triggers=_collect_triggers(
                ctx, has_unknown=True, slot_blocked=False
            ),
            do_not_sum_balances=True,
        )

    # From this point on, ctx.gold is int and all mandatory reserve costs are int.
    gold: int = ctx.gold
    mandatory_pairs: list[tuple[ReserveRequirement, int]] = [
        (r, c) for r, c in mandatory_reserves if c is not None
    ]
    optional_pairs: list[tuple[ReserveRequirement, int]] = [
        (r, c) for r, c in optional_reserves if c is not None
    ]
    mandatory_total = sum(c for _, c in mandatory_pairs)

    # 3. Discover crafts and target scrolls.
    craft_candidates, slot_to_target = _discover_craft_candidates(
        ctx, offer_prices, recipe_graph, blocked_reasons, target_priorities
    )
    target_scrolls = _identify_target_scroll_offers(ctx, slot_to_target)
    target_scroll_slots = {o.slot_id for o in target_scrolls}
    target_scroll_reserve, unknown_target_scroll = _compute_target_scroll_reserve(
        target_scrolls, offer_prices
    )

    # Discretionary gold is never silently clamped to 0.
    discretionary_gold = gold - mandatory_total - target_scroll_reserve

    # Check refresh availability & record shortfall / blocked reason when paid refresh is rejected.
    if ctx.refresh_cost is None:
        blocked_reasons.append("刷新费用未知，暂不建议付费刷新")
    elif ctx.refresh_cost > 0:
        if unknown_target_scroll:
            blocked_reasons.append("目标卷轴价格未知，暂不建议付费刷新")
        elif gold < mandatory_total or discretionary_gold < ctx.refresh_cost:
            blocked_reasons.append(
                f"机动余额 {format_gold(discretionary_gold)} 金低于刷新费用 "
                f"{format_gold(ctx.refresh_cost)} 金，禁止付费刷新"
            )
            _record_shortfall(shortfalls, "refresh", ctx.refresh_cost - discretionary_gold)

    plans: list[ActionPlan] = []
    seen_plan_ids: set[str] = set()

    def add_plan(plan: ActionPlan) -> None:
        if plan.plan_id not in seen_plan_ids:
            seen_plan_ids.add(plan.plan_id)
            plans.append(plan)

    # Always keep a safe skip fallback.
    skip_plan = ActionPlan(
        plan_id="skip",
        steps=(
            ActionStep(
                kind="skip",
                target_id=None,
                slot_id=None,
                cost=0,
                balance_after=gold,
                label="暂缓操作",
                reason="保留当前金币与货架，等待下一次状态变动",
            ),
        ),
        total_cost=0,
        remaining_gold=gold,
        remaining_slots=ctx.free_slots,
        score=0.0,
        summary=f"暂缓购买，保留 {format_gold(gold)} 金",
        reason="不消耗金币与空位，保留全部后续选择",
        shortfall=None,
        stops_before_rng=True,
    )

    # 4. Branch when gold cannot cover ALL mandatory reserves.
    if gold < mandatory_total:
        running = gold
        done_steps: list[ActionStep] = []
        missing_reserves: list[tuple[ReserveRequirement, int, int]] = []
        for idx, (r, c) in enumerate(mandatory_pairs):
            if running >= c:
                bal = running - c
                step_reason = (
                    f"{r.label}（已折扣实价 {format_gold(c)} 金，不重复折算）"
                    if r.already_discounted
                    else f"优先满足必留支出：{r.label}（{format_gold(c)} 金）"
                )
                done_steps.append(
                    ActionStep(
                        kind=r.kind,
                        target_id=r.kind,
                        slot_id=None,
                        cost=c,
                        balance_after=bal,
                        label=_reserve_verb(r),
                        reason=step_reason,
                    )
                )
                running = bal
            else:
                gap = c - running
                missing_reserves.append((r, c, gap))
                alt_k = f"{r.kind}:{r.label}" if sum(1 for x, _ in mandatory_pairs if x.kind == r.kind) > 1 else None
                _record_shortfall(shortfalls, r.kind, gap, alt_key=alt_k)

        blocked_reasons.append(
            f"当前金币不足以覆盖全部必留支出（需 {format_gold(mandatory_total)} 金，还差 {format_gold(mandatory_total - gold)} 金），暂停非必要消费"
        )

        if done_steps:
            first_miss_r, _, first_gap = missing_reserves[0]
            prefix = _format_reserve_prefix(done_steps)
            total_c = sum(s.cost or 0 for s in done_steps)
            add_plan(
                ActionPlan(
                    plan_id="partial_mandatory_reserves",
                    steps=tuple(done_steps),
                    total_cost=total_c,
                    remaining_gold=running,
                    remaining_slots=ctx.free_slots,
                    score=95.0,
                    summary=(
                        f"{prefix}，余 {format_gold(running)} 金，"
                        f"{first_miss_r.label}还差 {format_gold(first_gap)} 金"
                    ),
                    reason="先完成已可承担的必留项，剩余必留项资金不足，禁止额外开销",
                    shortfall=first_gap,
                    stops_before_rng=True,
                )
            )
            # Also evaluate separate single mandatory reserves if multiple exist.
            if len(mandatory_pairs) > 1:
                for idx, (r, c) in enumerate(mandatory_pairs):
                    if gold >= c:
                        rem = gold - c
                        other_need = mandatory_total - c
                        other_gap = max(0, other_need - rem)
                        step = ActionStep(
                            kind=r.kind,
                            target_id=r.kind,
                            slot_id=None,
                            cost=c,
                            balance_after=rem,
                            label=_reserve_verb(r),
                            reason=f"单独执行{r.label}（{format_gold(c)} 金）",
                        )
                        add_plan(
                            ActionPlan(
                                plan_id=f"reserve_only_{idx}_{r.kind}",
                                steps=(step,),
                                total_cost=c,
                                remaining_gold=rem,
                                remaining_slots=ctx.free_slots,
                                score=85.0 - idx * 0.1,
                                summary=(
                                    f"{_reserve_verb(r)}，余 {format_gold(rem)} 金"
                                    + (
                                        f"，其余必留项还差 {format_gold(other_gap)} 金"
                                        if other_gap > 0
                                        else ""
                                    )
                                ),
                                reason="分项评估必留支出，不混算各项余额",
                                shortfall=other_gap or None,
                                stops_before_rng=True,
                            )
                        )
        else:
            first_r, _, first_gap = missing_reserves[0]
            add_plan(
                ActionPlan(
                    plan_id="hold_for_reserve",
                    steps=(
                        ActionStep(
                            kind="skip",
                            target_id=first_r.kind,
                            slot_id=None,
                            cost=0,
                            balance_after=gold,
                            label=f"暂缓消费，凑齐{first_r.label}",
                            reason=f"{first_r.label}还差 {format_gold(first_gap)} 金，禁止非必要支出与付费刷新",
                        ),
                    ),
                    total_cost=0,
                    remaining_gold=gold,
                    remaining_slots=ctx.free_slots,
                    score=90.0,
                    summary=f"{first_r.label}还差 {format_gold(first_gap)} 金，暂缓非必要消费",
                    reason=f"当前 {format_gold(gold)} 金不足以支付 {first_r.label}",
                    shortfall=first_gap,
                    stops_before_rng=True,
                )
            )

        # Free pin (pin_cost == 0) is still valid for target/high-priority offers.
        if ctx.pin_cost == 0:
            for o in ctx.offers:
                if o.can_pin and not o.pinned and (o.slot_id in target_scroll_slots or o.priority > 0):
                    p_step = ActionStep(
                        kind="pin",
                        target_id=o.entity_id,
                        slot_id=o.slot_id,
                        cost=0,
                        balance_after=gold,
                        label=f"免费钉住{_offer_label(o)}",
                        reason="零成本锁定目标货位，不侵占必留资金",
                    )
                    add_plan(
                        ActionPlan(
                            plan_id=f"pin_{o.slot_id}",
                            steps=(p_step,),
                            total_cost=0,
                            remaining_gold=gold,
                            remaining_slots=ctx.free_slots,
                            score=60.0 + _prio_bonus(o.priority),
                            summary=f"钉住{_offer_label(o)}，保留 {format_gold(gold)} 金",
                            reason="先锁定目标商品，凑齐必留资金后再评估购买",
                            shortfall=mandatory_total - gold,
                            stops_before_rng=True,
                        )
                    )

        # Free refresh is allowed even when saving for reserves.
        if ctx.refresh_cost == 0:
            add_plan(
                ActionPlan(
                    plan_id="free_refresh",
                    steps=(
                        ActionStep(
                            kind="refresh",
                            target_id=None,
                            slot_id=None,
                            cost=0,
                            balance_after=gold,
                            label="免费刷新",
                            reason="免费刷新不消耗必留金币，刷新前终止规划",
                        ),
                    ),
                    total_cost=0,
                    remaining_gold=gold,
                    remaining_slots=ctx.free_slots,
                    score=20.0,
                    summary=f"免费刷新货架，保留 {format_gold(gold)} 金",
                    reason="不消耗金币，待新货架出现后重算",
                    shortfall=None,
                    stops_before_rng=True,
                )
            )

        add_plan(skip_plan)
        ranked = _rank_plans(plans)
        primary = ranked[0]
        alternatives = tuple(ranked[1:])
        return BudgetDecision(
            primary=primary,
            secondary=alternatives[0] if alternatives else None,
            alternatives=alternatives,
            discretionary_gold=discretionary_gold,
            shortfalls=shortfalls,
            blocked_reasons=tuple(dict.fromkeys(blocked_reasons)),
            recompute_triggers=_collect_triggers(
                ctx, has_unknown=has_unknown, slot_blocked=slot_blocked
            ),
            do_not_sum_balances=True,
        )

    # 5. All mandatory reserves ARE affordable: build sequential reserve prefix.
    reserve_steps: list[ActionStep] = []
    running_gold = gold
    for r, c in mandatory_pairs:
        running_gold -= c
        step_reason = (
            f"{r.label}（已折扣实价 {format_gold(c)} 金，禁止重复折算）"
            if r.already_discounted
            else f"必留支出：{r.label}（{format_gold(c)} 金）"
        )
        reserve_steps.append(
            ActionStep(
                kind=r.kind,
                target_id=r.kind,
                slot_id=None,
                cost=c,
                balance_after=running_gold,
                label=_reserve_verb(r),
                reason=step_reason,
            )
        )
    reserve_tuple = tuple(reserve_steps)
    spendable_gold = running_gold  # == gold - mandatory_total

    # Record shortfalls for offers exceeding spendable_gold.
    unaffordable_scrolls: list[tuple[BudgetOffer, int]] = []
    for o in ctx.offers:
        price = offer_prices[o.slot_id]
        if price is None:
            continue
        if price > spendable_gold:
            gap = price - spendable_gold
            _record_shortfall(
                shortfalls,
                o.entity_id,
                gap,
                alt_key=f"{o.entity_id}@{o.slot_id}",
            )
            if o.slot_id in target_scroll_slots:
                unaffordable_scrolls.append((o, gap))

    # 5a. Mandatory reserves standalone plan (and separate single-reserve plans when mixed).
    if reserve_tuple:
        prefix = _format_reserve_prefix(reserve_tuple)
        top_scroll_gap: tuple[BudgetOffer, int] | None = None
        if unaffordable_scrolls:
            unaffordable_scrolls.sort(key=lambda pair: (-pair[0].priority, pair[1], pair[0].slot_id))
            top_scroll_gap = unaffordable_scrolls[0]

        if top_scroll_gap is not None:
            scroll_offer, gap = top_scroll_gap
            scroll_name = _scroll_gap_label(scroll_offer)
            summary = (
                f"{prefix}，余 {format_gold(spendable_gold)} 金，"
                f"{scroll_name}还差 {format_gold(gap)} 金"
            )
            reason = (
                f"优先完成{prefix}（共 {format_gold(mandatory_total)} 金），"
                f"剩余 {format_gold(spendable_gold)} 金，距离{_offer_label(scroll_offer)}还差 {format_gold(gap)} 金"
            )
            plan_shortfall: int | None = gap
        else:
            summary = f"{prefix}，余 {format_gold(spendable_gold)} 金"
            reason = f"优先完成{prefix}（共 {format_gold(mandatory_total)} 金），按余款继续评估"
            plan_shortfall = None

        add_plan(
            ActionPlan(
                plan_id="mandatory_reserves",
                steps=reserve_tuple,
                total_cost=mandatory_total,
                remaining_gold=spendable_gold,
                remaining_slots=ctx.free_slots,
                score=100.0,
                summary=summary,
                reason=reason,
                shortfall=plan_shortfall,
                stops_before_rng=True,
            )
        )

        # When multiple distinct mandatory reserves exist (e.g. R13 discounted life + cleanse),
        # also provide separate single-step views so each cost/balance is transparent.
        if len(mandatory_pairs) > 1:
            for idx, (r, c) in enumerate(mandatory_pairs):
                rem = gold - c
                step = ActionStep(
                    kind=r.kind,
                    target_id=r.kind,
                    slot_id=None,
                    cost=c,
                    balance_after=rem,
                    label=_reserve_verb(r),
                    reason=(
                        f"单独执行{r.label}（已折扣实价 {format_gold(c)} 金）"
                        if r.already_discounted
                        else f"单独执行{r.label}（{format_gold(c)} 金）"
                    ),
                )
                add_plan(
                    ActionPlan(
                        plan_id=f"separate_reserve_{idx}_{r.kind}",
                        steps=(step,),
                        total_cost=c,
                        remaining_gold=rem,
                        remaining_slots=ctx.free_slots,
                        score=70.0 - idx * 0.1,
                        summary=f"单独{_reserve_verb(r)}，余 {format_gold(rem)} 金",
                        reason="补命与净化分开核对单步实付及余额，不混算",
                        shortfall=None,
                        stops_before_rng=True,
                    )
                )

    # 5b. Optional reserves (e.g. optional cleanse after mandatory buy_life).
    for idx, (r, c) in enumerate(optional_pairs):
        if c <= spendable_gold:
            bal = spendable_gold - c
            step = ActionStep(
                kind=r.kind,
                target_id=r.kind,
                slot_id=None,
                cost=c,
                balance_after=bal,
                label=_reserve_verb(r),
                reason=(
                    f"可选支出：{r.label}（已折扣实价 {format_gold(c)} 金）"
                    if r.already_discounted
                    else f"可选支出：{r.label}（{format_gold(c)} 金）"
                ),
            )
            steps = (*reserve_tuple, step)
            total_c = mandatory_total + c
            prefix_txt = f"{_format_reserve_prefix(reserve_tuple)}并" if reserve_tuple else ""
            add_plan(
                ActionPlan(
                    plan_id=f"optional_reserve_{idx}_{r.kind}",
                    steps=steps,
                    total_cost=total_c,
                    remaining_gold=bal,
                    remaining_slots=ctx.free_slots,
                    score=(102.0 if reserve_tuple else 55.0) - idx * 0.1,
                    summary=f"{prefix_txt}{_reserve_verb(r)}，余 {format_gold(bal)} 金",
                    reason="独立结算可选净化/预留开销，不与买命混算",
                    shortfall=None,
                    stops_before_rng=True,
                )
            )
        else:
            gap = c - spendable_gold
            alt_k = f"{r.kind}:{r.label}" if sum(1 for x, _ in optional_pairs if x.kind == r.kind) > 1 else None
            _record_shortfall(shortfalls, r.kind, gap, alt_key=alt_k)

    # 6. Craft plans (single-target).
    craft_covered_slots: set[str] = set()
    affordable_crafts: list[_CraftCandidate] = []
    for target_id, cand in craft_candidates.items():
        if cand.cost > spendable_gold:
            _record_shortfall(shortfalls, target_id, cand.cost - spendable_gold)
            continue
        if ctx.free_slots is not None and cand.slot_delta > ctx.free_slots:
            slot_blocked = True
            blocked_reasons.append(
                f"空位不足（剩余 {ctx.free_slots} 格），无法合成{_entity_zh(target_id)}"
            )
            continue
        bal = spendable_gold - cand.cost
        rem_slots = (ctx.free_slots - cand.slot_delta) if ctx.free_slots is not None else None
        slot_ref = cand.consumed_offer_slots[0] if len(cand.consumed_offer_slots) == 1 else ",".join(cand.consumed_offer_slots)
        target_zh = _entity_zh(target_id)
        craft_step = ActionStep(
            kind="craft",
            target_id=target_id,
            slot_id=slot_ref,
            cost=cand.cost,
            balance_after=bal,
            label=f"合{target_zh}",
            reason=cand.reason,
        )
        steps = (*reserve_tuple, craft_step)
        total_c = mandatory_total + cand.cost
        if reserve_tuple:
            summary = f"{_format_reserve_prefix(reserve_tuple)}并合{target_zh}，余 {format_gold(bal)} 金"
            score = (85.0 if cand.priority < 0 else 130.0) + _prio_bonus(cand.priority)
        else:
            summary = f"可合{target_zh}，余 {format_gold(bal)} 金"
            score = (40.0 if cand.priority < 0 else 90.0) + _prio_bonus(cand.priority)
        add_plan(
            ActionPlan(
                plan_id=f"craft_{target_id}",
                steps=steps,
                total_cost=total_c,
                remaining_gold=bal,
                remaining_slots=rem_slots,
                score=score,
                summary=summary,
                reason=cand.reason,
                shortfall=None,
                stops_before_rng=True,
            )
        )
        affordable_crafts.append(cand)
        if len(cand.consumed_offer_slots) == 1:
            craft_covered_slots.add(cand.consumed_offer_slots[0])

    # 7. Single buy plans (for priced offers not already superseded by a single-slot craft).
    priced_offers = [o for o in ctx.offers if offer_prices[o.slot_id] is not None]
    individually_affordable_slots: set[str] = set()
    for o in priced_offers:
        price = offer_prices[o.slot_id]
        assert price is not None
        if price > spendable_gold:
            continue
        slot_cost = 1 if o.consumes_slot else 0
        if ctx.free_slots is not None and slot_cost > ctx.free_slots:
            slot_blocked = True
            blocked_reasons.append(
                f"空位不足（剩余 {ctx.free_slots} 格），无法购买{_offer_label(o)}（{o.slot_id}）"
            )
            continue
        individually_affordable_slots.add(o.slot_id)
        if o.slot_id in craft_covered_slots:
            continue
        if o.requires_craft:
            if o.slot_id not in slot_to_target:
                blocked_reasons.append(f"{_offer_label(o)}缺少可用配件，暂不建议购买卷轴")
            continue

        bal = spendable_gold - price
        rem_slots = (ctx.free_slots - slot_cost) if ctx.free_slots is not None else None
        is_target = o.slot_id in target_scroll_slots
        breaks_target_reserve = (
            not is_target
            and target_scroll_reserve > 0
            and bal < target_scroll_reserve
        )
        buy_reason = (
            f"购买目标{_offer_label(o)}（{format_gold(price)} 金），不与必留支出冲突"
            if is_target
            else (
                f"购买{_offer_label(o)}（{format_gold(price)} 金）会挤占目标卷轴预留资金"
                if breaks_target_reserve
                else f"单买{_offer_label(o)}（{format_gold(price)} 金），余 {format_gold(bal)} 金"
            )
        )
        buy_step = ActionStep(
            kind="buy",
            target_id=o.entity_id,
            slot_id=o.slot_id,
            cost=price,
            balance_after=bal,
            label=f"买{_offer_label(o)}",
            reason=buy_reason,
        )
        steps = (*reserve_tuple, buy_step)
        total_c = mandatory_total + price
        if reserve_tuple:
            summary = f"{_format_reserve_prefix(reserve_tuple)}并买{_offer_label(o)}，余 {format_gold(bal)} 金"
            base_score = 120.0 if is_target else (75.0 if breaks_target_reserve else 106.0)
        else:
            summary = f"购买{_offer_label(o)}，余 {format_gold(bal)} 金"
            base_score = 85.0 if is_target else (30.0 if breaks_target_reserve else 50.0)
        add_plan(
            ActionPlan(
                plan_id=f"buy_{o.slot_id}",
                steps=steps,
                total_cost=total_c,
                remaining_gold=bal,
                remaining_slots=rem_slots,
                score=base_score + _prio_bonus(o.priority),
                summary=summary,
                reason=buy_reason,
                shortfall=(target_scroll_reserve - bal) if breaks_target_reserve else None,
                stops_before_rng=True,
            )
        )

    # 8. Two-step buy_two / joint-craft plans (cumulative gold + cumulative slots + shared component check).
    shop_proxies_all = (
        tuple(
            _ShopProxy(
                slot_id=o.slot_id,
                entity_id=o.entity_id,
                price=offer_prices[o.slot_id],
                already_discounted=True,
            )
            for o in ctx.offers
        )
        if recipe_graph is not None
        else ()
    )

    for o1, o2 in combinations(priced_offers, 2):
        p1 = offer_prices[o1.slot_id]
        p2 = offer_prices[o2.slot_id]
        assert p1 is not None and p2 is not None
        both_individually_affordable = (
            o1.slot_id in individually_affordable_slots
            and o2.slot_id in individually_affordable_slots
        )
        combined_price = p1 + p2
        if combined_price > spendable_gold:
            if both_individually_affordable:
                blocked_reasons.append(
                    f"{_offer_label(o1)}（{o1.slot_id}）与{_offer_label(o2)}（{o2.slot_id}）"
                    f"合计需 {format_gold(combined_price)} 金，超出可用余额 {format_gold(spendable_gold)} 金，"
                    f"不可同时购买（还差 {format_gold(combined_price - spendable_gold)} 金）"
                )
            continue

        raw_t1 = slot_to_target.get(o1.slot_id)
        raw_t2 = slot_to_target.get(o2.slot_id)
        raw_c1 = craft_candidates.get(raw_t1) if raw_t1 else None
        raw_c2 = craft_candidates.get(raw_t2) if raw_t2 else None
        # Only treat a step in buy_two as a single-slot craft when that craft
        # exclusively consumes that one shop slot (never a multi-slot craft).
        c1 = raw_c1 if (raw_c1 is not None and raw_c1.consumed_offer_slots == (o1.slot_id,)) else None
        c2 = raw_c2 if (raw_c2 is not None and raw_c2.consumed_offer_slots == (o2.slot_id,)) else None
        if (o1.requires_craft and c1 is None) or (o2.requires_craft and c2 is None):
            continue
        t1 = c1.target_id if c1 is not None else None
        t2 = c2.target_id if c2 is not None else None

        # Check shared-component single consumption via recipe_graph using ONLY {o1, o2}.
        if c1 is not None and c2 is not None and recipe_graph is not None and t1 != t2:
            assert t1 is not None and t2 is not None
            pair_slots = {o1.slot_id, o2.slot_id}
            shop_proxies_pair = tuple(
                p for p in shop_proxies_all if p.slot_id in pair_slots
            )
            joint_evals = recipe_graph.evaluate_joint_crafts(
                [t1, t2], ctx.owned_inventory, shop_proxies_pair
            )
            if not all(ev.craftable_now for ev in joint_evals):
                blocked_reasons.append(
                    f"共享组件仅可消耗一次，无法同时合成{_entity_zh(t1)}与{_entity_zh(t2)}"
                )
                continue
        elif c1 is not None and c2 is not None and t1 == t2:
            # Same craft target cannot be crafted twice from one recipe candidate unless distinct.
            continue

        # Simulate cumulative slots sequentially, checking both execution orders so a
        # slot-freeing craft in position 2 can unlock a tight-slot buy in position 1.
        s1_delta = c1.slot_delta if c1 is not None else (1 if o1.consumes_slot else 0)
        s2_delta = c2.slot_delta if c2 is not None else (1 if o2.consumes_slot else 0)
        if ctx.free_slots is not None:
            ok_12 = (ctx.free_slots - s1_delta >= 0) and (ctx.free_slots - s1_delta - s2_delta >= 0)
            ok_21 = (ctx.free_slots - s2_delta >= 0) and (ctx.free_slots - s2_delta - s1_delta >= 0)
            if not ok_12 and not ok_21:
                slot_blocked = True
                blocked_reasons.append(
                    f"空位不足（剩余 {ctx.free_slots} 格），无法同时购买"
                    f"{_offer_label(o1)}（{o1.slot_id}）与{_offer_label(o2)}（{o2.slot_id}）"
                )
                continue
            if (not ok_12 and ok_21) or (ok_12 and ok_21 and s2_delta < 0 <= s1_delta):
                o1, o2 = o2, o1
                p1, p2 = p2, p1
                c1, c2 = c2, c1
                t1, t2 = t2, t1
                s1_delta, s2_delta = s2_delta, s1_delta
            rem_slots_two: int | None = ctx.free_slots - s1_delta - s2_delta
        else:
            if s2_delta < 0 <= s1_delta:
                o1, o2 = o2, o1
                p1, p2 = p2, p1
                c1, c2 = c2, c1
                t1, t2 = t2, t1
                s1_delta, s2_delta = s2_delta, s1_delta
            rem_slots_two = None

        # Simulate cumulative gold sequentially.
        bal1 = spendable_gold - p1
        bal2 = bal1 - p2
        step1 = ActionStep(
            kind="craft" if c1 is not None else "buy",
            target_id=t1 if c1 is not None else o1.entity_id,
            slot_id=o1.slot_id,
            cost=p1,
            balance_after=bal1,
            label=f"合{_entity_zh(t1)}" if c1 is not None and t1 else f"买{_offer_label(o1)}",
            reason=f"第一步：{format_gold(p1)} 金，余 {format_gold(bal1)} 金",
        )
        step2 = ActionStep(
            kind="craft" if c2 is not None else "buy",
            target_id=t2 if c2 is not None else o2.entity_id,
            slot_id=o2.slot_id,
            cost=p2,
            balance_after=bal2,
            label=f"合{_entity_zh(t2)}" if c2 is not None and t2 else f"买{_offer_label(o2)}",
            reason=f"第二步：{format_gold(p2)} 金，余 {format_gold(bal2)} 金",
        )
        steps = (*reserve_tuple, step1, step2)
        total_c = mandatory_total + combined_price
        includes_target = o1.slot_id in target_scroll_slots or o2.slot_id in target_scroll_slots
        breaks_target = (
            not includes_target
            and target_scroll_reserve > 0
            and bal2 < target_scroll_reserve
        )
        c1_prio = c1.priority if c1 is not None else o1.priority
        c2_prio = c2.priority if c2 is not None else o2.priority
        has_craft = c1 is not None or c2 is not None
        both_crafts = c1 is not None and c2 is not None
        craft_plus_value = both_crafts or (
            has_craft
            and (
                (c1 is not None and (c2_prio > 0 or o2.slot_id in target_scroll_slots))
                or (c2 is not None and (c1_prio > 0 or o1.slot_id in target_scroll_slots))
            )
        )
        if breaks_target:
            base_two = 70.0 if reserve_tuple else 25.0
        elif both_crafts:
            base_two = 142.0 if reserve_tuple else 106.0
        elif includes_target or craft_plus_value:
            base_two = 136.0 if reserve_tuple else 96.0
        else:
            base_two = 112.0 if reserve_tuple else 65.0
        if c1_prio < 0 or c2_prio < 0:
            base_two = min(base_two - 25.0, 95.0 if reserve_tuple else 40.0)
        prefix_txt = f"{_format_reserve_prefix(reserve_tuple)}并" if reserve_tuple else ""
        summary = f"{prefix_txt}{step1.label}与{step2.label}，余 {format_gold(bal2)} 金"
        add_plan(
            ActionPlan(
                plan_id=f"buy_two_{o1.slot_id}_{o2.slot_id}",
                steps=steps,
                total_cost=total_c,
                remaining_gold=bal2,
                remaining_slots=rem_slots_two,
                score=base_two + _prio_bonus(c1_prio + c2_prio),
                summary=summary,
                reason=(
                    f"双步合计 {format_gold(combined_price)} 金，逐步扣减余额与空位均满足条件"
                ),
                shortfall=(target_scroll_reserve - bal2) if breaks_target else None,
                stops_before_rng=True,
            )
        )

    # 9. Pin plans (compare immediate buy vs pin for target scrolls, or pin unaffordable offers).
    for o in ctx.offers:
        if not o.can_pin or o.pinned:
            continue
        price = offer_prices[o.slot_id]
        is_target = o.slot_id in target_scroll_slots
        is_unaffordable = price is not None and price > spendable_gold
        if not (is_target or is_unaffordable or o.priority > 0):
            continue
        if ctx.pin_cost > spendable_gold:
            _record_shortfall(shortfalls, f"pin:{o.slot_id}", ctx.pin_cost - spendable_gold)
            continue
        bal = spendable_gold - ctx.pin_cost
        gap = (price - bal) if (price is not None and price > bal) else None
        pin_reason = (
            f"目标{_offer_label(o)}已在货架，钉住可保留至下次商店并与立刻购买对比"
            if is_target and not is_unaffordable
            else (
                f"当前余款不足（还差 {format_gold(gap)} 金），钉住{_offer_label(o)}防止刷新丢失"
                if gap is not None
                else f"钉住{_offer_label(o)}保留货位"
            )
        )
        pin_step = ActionStep(
            kind="pin",
            target_id=o.entity_id,
            slot_id=o.slot_id,
            cost=ctx.pin_cost,
            balance_after=bal,
            label=f"钉住{_offer_label(o)}",
            reason=pin_reason,
        )
        steps = (*reserve_tuple, pin_step)
        total_c = mandatory_total + ctx.pin_cost
        prefix_txt = f"{_format_reserve_prefix(reserve_tuple)}并" if reserve_tuple else ""
        if reserve_tuple:
            # If target scroll IS affordable after reserves (e.g. 2,640G example), pin ranks
            # right behind immediate buy/craft (110 vs 120/130) so primary vs secondary compares
            # immediate buy vs pin. If unaffordable (e.g. 1,900G R13 example), reserve-only stays
            # primary (100) and reserve+pin is secondary (~90).
            pin_score = (110.0 if (is_target and not is_unaffordable) else 90.0) + _prio_bonus(o.priority)
        else:
            pin_score = (62.0 if is_target else 40.0) + _prio_bonus(o.priority)
        add_plan(
            ActionPlan(
                plan_id=f"pin_{o.slot_id}",
                steps=steps,
                total_cost=total_c,
                remaining_gold=bal,
                remaining_slots=ctx.free_slots,
                score=pin_score,
                summary=(
                    f"{prefix_txt}钉住{_offer_label(o)}，余 {format_gold(bal)} 金"
                    + (f"，{_scroll_gap_label(o)}还差 {format_gold(gap)} 金" if gap is not None else "")
                ),
                reason=pin_reason,
                shortfall=gap,
                stops_before_rng=True,
            )
        )

    # 10. Refresh plans (always stops before RNG; paid refresh strictly requires discretionary_gold >= refresh_cost).
    if ctx.refresh_cost == 0:
        refresh_step = ActionStep(
            kind="refresh",
            target_id=None,
            slot_id=None,
            cost=0,
            balance_after=spendable_gold,
            label="免费刷新",
            reason="免费刷新不消耗金币，规划在随机货架出现前终止",
        )
        steps = (*reserve_tuple, refresh_step)
        prefix_txt = f"{_format_reserve_prefix(reserve_tuple)}后" if reserve_tuple else ""
        add_plan(
            ActionPlan(
                plan_id="free_refresh",
                steps=steps,
                total_cost=mandatory_total,
                remaining_gold=spendable_gold,
                remaining_slots=ctx.free_slots,
                score=82.0 if reserve_tuple else 15.0,
                summary=f"{prefix_txt}免费刷新，余 {format_gold(spendable_gold)} 金",
                reason="免费刷新零成本，刷新后按新货架重新计算",
                shortfall=None,
                stops_before_rng=True,
            )
        )
    elif (
        ctx.refresh_cost is not None
        and ctx.refresh_cost > 0
        and not unknown_target_scroll
        and discretionary_gold >= ctx.refresh_cost
    ):
        bal = spendable_gold - ctx.refresh_cost
        refresh_step = ActionStep(
            kind="refresh",
            target_id=None,
            slot_id=None,
            cost=ctx.refresh_cost,
            balance_after=bal,
            label=f"付费刷新（{format_gold(ctx.refresh_cost)} 金）",
            reason=(
                f"机动余额 {format_gold(discretionary_gold)} 金足够支付刷新费 "
                f"{format_gold(ctx.refresh_cost)} 金，规划在随机货架出现前终止"
            ),
        )
        steps = (*reserve_tuple, refresh_step)
        total_c = mandatory_total + ctx.refresh_cost
        prefix_txt = f"{_format_reserve_prefix(reserve_tuple)}后" if reserve_tuple else ""
        add_plan(
            ActionPlan(
                plan_id="paid_refresh",
                steps=steps,
                total_cost=total_c,
                remaining_gold=bal,
                remaining_slots=ctx.free_slots,
                score=78.0 if reserve_tuple else 5.0,
                summary=f"{prefix_txt}付费刷新，余 {format_gold(bal)} 金",
                reason="扣减刷新费后仍保留必留与目标预留，待新货架出现后重算",
                shortfall=None,
                stops_before_rng=True,
            )
        )

    add_plan(skip_plan)
    ranked = _rank_plans(plans)
    primary = ranked[0]
    alternatives = tuple(ranked[1:])
    return BudgetDecision(
        primary=primary,
        secondary=alternatives[0] if alternatives else None,
        alternatives=alternatives,
        discretionary_gold=discretionary_gold,
        shortfalls=shortfalls,
        blocked_reasons=tuple(dict.fromkeys(blocked_reasons)),
        recompute_triggers=_collect_triggers(
            ctx, has_unknown=has_unknown, slot_blocked=slot_blocked
        ),
        do_not_sum_balances=True,
    )
