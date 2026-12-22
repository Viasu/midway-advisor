from history import SHOPS
from .domain import Offer, ItemInstance, RunState, Advice


def parse_offers(raw, generation):
    if isinstance(raw, dict):
        raw = [dict(entity_id=k, price=v, slot_id=f"s{i}") for i, (k,v) in enumerate(raw.items(), 1)]
    if not isinstance(raw, list):
        raise ValueError("商店格式无效")
    seen = set()
    result = []
    for row in raw:
        slot, name, price = row["slot_id"], row["entity_id"], row.get("price")
        if not isinstance(slot, str) or not slot.strip() or slot in seen:
            raise ValueError("货位编号为空或重复")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("商品名称不能为空")
        if price is not None and (type(price) is not int or price < 0):
            raise ValueError("商品价格需为非负整数")
        seen.add(slot)
        result.append(Offer(generation, slot, name.strip(), price))
    return tuple(result)


def from_manual(data, run_id, revision, snapshot_id, generation):
    room, difficulty = data.get("room", 0), data.get("difficulty", 5)
    if type(room) is not int or type(difficulty) is not int:
        raise ValueError("请填写房间和难度")
    offers = parse_offers(data.get("offers", {}), generation)
    stage = data.get("stage")
    observed_shop = room in (4, 9) and bool(offers) and (
        stage == "shop" or (stage in (None, "", "rest") and data.get("shop_complete") is True)
    )
    phase = "hero" if room == 0 else "shop" if room in SHOPS or observed_shop else "prep"
    team = tuple(data.get("team", []))
    if len(set((data["hero"], *team))) != len(team)+1:
        raise ValueError("英雄与队友不能重复")
    items = tuple(ItemInstance(f"i{i}", x) for i,x in enumerate(data.get("owned", []), 1))
    return RunState(run_id, revision, snapshot_id, generation, data["hero"], team,
                    difficulty, room, phase, data.get("gold"), items,
                    offers,
                    route="hidden" if data.get("hidden") else None)


def first_advice(state, result, data, expires):
    action, target, cost, balance = "查看路线", None, None, None
    reason = result["messages"][0] if result["messages"] else result["hero"]
    if state.phase == "hero":
        action = "开局纪念品"
        reason = "、".join(result["souvenir"][:3]) or "暂无推荐"
    elif state.phase == "shop":
        if state.room == 1 and state.difficulty >= 6 and data.get("hidden") and not data.get("key"):
            cost = result["reserve"]
            if cost is None or state.gold is None:
                action = "确认拉比克的书预算"
            elif state.gold < cost:
                action = f"留书钱还差 {cost - state.gold} 金"
            else:
                action = "先留书钱"
                balance = state.gold - cost
            if result["picks"]:
                reason = " · ".join(result["picks"][0][:2])
        elif state.room == 13 and state.difficulty >= 4 and data.get("missing"):
            cost = result["reserve"]
            action = "先补一命"
            if cost is None or state.gold is None:
                action = "确认复活预算"
            elif state.gold < cost:
                action = f"补命还差 {cost-state.gold} 金"
            else:
                balance = state.gold-cost
            if result["picks"]:
                reason = " · ".join(result["picks"][0][:2])
        elif result["choices"]:
            choice = result["choices"][0]
            target, cost = choice["slot_id"], choice["price"]
            action, reason = choice["decision"], choice["reason"]
            balance = choice["balance"]
        else:
            action = "等待商店报价"
    return Advice(state.run_id, state.revision, state.shop_revision, state.phase,
                  action, target, cost, balance, reason, expires)
