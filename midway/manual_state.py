"""Reconcile authoritative manual snapshots through the v0.7 reducer.

The form reports what the player currently sees. A changed balance, missing
offer or new inventory entry is a correction, not proof of a purchase.
"""
from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import replace

from .domain import ItemInstance, PendingCheck, RunState
from .engine.sockets import coerce_socketed_item
from .state.events import ManualOverride
from .state.reducer import OVERRIDEABLE_FIELDS, RunReducer, make_initial_state


def _optional_count(value, label):
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError(f"{label}必须为非负整数")
    return value


def _confirmed_offers(incoming, data):
    raw = data.get("offers")
    if not isinstance(raw, list):
        return incoming.offers
    by_slot = {row["slot_id"]: row for row in raw}
    offers = []
    for offer in incoming.offers:
        row = by_slot[offer.slot_id]
        pinned = row.get("pinned")
        discounted = row.get("already_discounted", False)
        if pinned is not None and type(pinned) is not bool:
            raise ValueError("钉住状态必须为布尔值或空值")
        if type(discounted) is not bool:
            raise ValueError("已折扣价格标记必须为布尔值")
        actions = row.get("actions", ["buy"])
        if (not isinstance(actions, list) or any(not isinstance(action, str) or not action.strip()
                                                  for action in actions)
                or len(set(actions)) != len(actions)):
            raise ValueError("商品可用动作必须为无重复文本数组")
        augments = row.get("augments", [])
        if (not isinstance(augments, list) or any(not isinstance(augment, (str, Mapping))
                                                  for augment in augments)):
            raise ValueError("商品强化必须为文本或对象数组")
        offers.append(replace(offer, pinned=pinned, already_discounted=discounted,
                              actions=tuple(actions), augments=tuple(augments)))
    return tuple(offers)


def _explicit_inventory(raw):
    if not isinstance(raw, list):
        raise ValueError("详细库存必须为 JSON 数组")
    items = []
    occupied = set()
    for row in raw:
        if not isinstance(row, Mapping):
            raise ValueError("详细库存中的每一项必须为对象")
        uid = row.get("uid", "")
        if not isinstance(uid, str):
            raise ValueError("库存实例编号必须为文本")
        location = row.get("location", "main")
        if location not in ("main", "backpack", "stash"):
            raise ValueError("库存位置必须为 main、backpack 或 stash")
        slot = _optional_count(row.get("slot"), "背包格号")
        capacity = _optional_count(row.get("socket_capacity", 0), "孔位数")
        if capacity is None:
            raise ValueError("详细库存孔位数必须明确填写")
        due = _optional_count(row.get("due_room"), "寄存归还回合")
        if due is not None and location != "stash":
            raise ValueError("只有寄存装备可填写归还回合")
        if slot is not None and (location, slot) in occupied:
            raise ValueError("同一库存格号不能包含多件装备")
        if slot is not None:
            occupied.add((location, slot))
        augments = row.get("augments", [])
        effects = row.get("negative_effects", [])
        if not isinstance(augments, list) or not isinstance(effects, list):
            raise ValueError("强化和负面效果必须为数组")
        if any(not isinstance(effect, str) for effect in effects):
            raise ValueError("负面效果名称必须为文本")
        item = ItemInstance(uid, row.get("entity_id", ""), location, slot,
                            capacity, tuple(augments), tuple(effects), due)
        try:
            coerce_socketed_item(replace(item, uid=uid or "pending"))
        except (TypeError, ValueError) as error:
            raise ValueError(f"详细库存孔位无效：{error}") from error
        items.append(item)
    return tuple(items)


def _reconcile_inventory(previous, incoming, data):
    """Keep identities for unchanged names, including separate duplicates."""
    explicit = "inventory" in data
    reported = _explicit_inventory(data["inventory"]) if explicit else incoming.inventory
    old_by_id = {item.uid: item for item in previous}
    explicit_ids = [item.uid for item in reported if explicit and item.uid]
    if len(set(explicit_ids)) != len(explicit_ids):
        raise ValueError("库存实例编号不能重复")
    reserved = set(explicit_ids)
    by_name = defaultdict(deque)
    for item in previous:
        if item.uid not in reserved:
            by_name[item.entity_id].append(item)
    items = []
    for index, item in enumerate(reported, 1):
        if not isinstance(item.entity_id, str) or not item.entity_id.strip():
            raise ValueError("背包装备名称不能为空")
        name = item.entity_id.strip()
        if explicit and item.uid:
            uid = item.uid
            if uid in old_by_id and old_by_id[uid].entity_id != name:
                raise ValueError("库存实例编号不能用于不同装备")
        elif by_name[name]:
            uid = by_name[name].popleft().uid
        else:
            uid = f"manual-{incoming.revision}-{index}"
            while uid in reserved or uid in old_by_id:
                uid += "-new"
        reserved.add(uid)
        items.append(replace(item, uid=uid, entity_id=name))
    return tuple(items)


def reconcile_manual(
    previous: RunState | None, incoming: RunState, data: Mapping
) -> tuple[RunState, ManualOverride | None]:
    """Apply an explicit form correction atomically, with stable inventory IDs.

    Stale requests return the prior state and no event. The HTTP revision is a
    client sequence number and can skip values (e.g. a paused form); replay
    revisions count only applied domain events. The caller commits the returned
    state and event together after it has checked the request is still current.
    """
    if previous is not None:
        if previous.run_id != incoming.run_id or previous.snapshot_id != incoming.snapshot_id:
            raise ValueError("对局或数据快照不匹配")
        if incoming.revision <= previous.revision or incoming.shop_revision < previous.shop_revision:
            return previous, None
    if not 0 <= incoming.room <= 16 or not 1 <= incoming.difficulty <= 6:
        raise ValueError("检查房间和难度")
    _optional_count(incoming.gold, "金币")
    life_price = _optional_count(data.get("life", incoming.life_price), "复活价格")
    refresh_cost = _optional_count(data.get("refresh_cost", incoming.refresh_cost), "刷新费用")
    lives = _optional_count(data.get("lives", incoming.lives), "复活次数")
    cap = _optional_count(data.get("cap", incoming.cap), "复活次数上限")
    if lives is not None and cap is not None and lives > cap:
        raise ValueError("复活次数不能超过上限")

    base = previous or make_initial_state(incoming.run_id, incoming.snapshot_id)
    old_inventory = base.inventory if base.hero == incoming.hero else ()
    inventory = _reconcile_inventory(old_inventory, incoming, data)
    pending = tuple(PendingCheck("verify_stash_return", f"核对寄存物品归还: {item.entity_id}",
                                 target_uid=item.uid, due_room=item.due_room)
                    for item in inventory if item.location == "stash" and item.due_room is not None
                    and incoming.room >= item.due_room)
    confirmed = replace(incoming, inventory=inventory, offers=_confirmed_offers(incoming, data),
                        scene=incoming.phase,
                        pending=pending,
                        life_price=life_price, refresh_cost=refresh_cost,
                        lives=lives, cap=cap,
                        frog_used=bool(data.get("frog", incoming.frog_used)),
                        has_book=bool(data.get("key", incoming.has_book)))
    fields = {key: getattr(confirmed, key) for key in OVERRIDEABLE_FIELDS}
    event_id = f"manual:{incoming.revision}"
    event = ManualOverride(event_id=event_id, run_id=incoming.run_id,
                           dedup_key=event_id, shop_revision=incoming.shop_revision,
                           fields=fields)
    applied, _ = RunReducer().reduce(base, event)
    if not applied.applied:
        raise ValueError(applied.reason)
    return replace(applied.state, revision=incoming.revision), event
