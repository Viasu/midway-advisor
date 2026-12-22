"""Adapt confirmed manual observations to the v0.7/v0.8 decision engines."""
from collections import Counter
from dataclasses import asdict

from history import SHOPS

from .compat import first_advice
from .domain import Advice
from .engine.budget import BudgetContext, BudgetOffer, ReserveRequirement, plan_budget
from .engine.build import _souvenir_key, build_hero_catalog, evaluate_team, resolve_aura_item, select_route
from .engine.endgame import HiddenRouteProgress, evaluate_round_trigger
from .engine.npc import NpcContext, NPC_TEMPLATES, evaluate_npc, list_npcs_for_room
from .engine.recipes import default_recipe_graph, normalize_entity_id
from .engine.sockets import CurseStatus, SocketedItem, assess_sockets_and_curses, coerce_socketed_item, analyze_dismantle


def _known_bool(data, name):
    value = data.get(name, False)
    if type(value) is not bool:
        raise ValueError(f"{name} 必须为布尔值")
    return value


def _shop_history(previous, state, data, profile, active_ids, graph):
    """Record only explicitly confirmed, distinct shop visits."""
    misses = dict(previous.get("shop_misses", {}))
    previous_room = previous.get("room", state.room)
    if state.room < previous_room:
        misses.clear()
    else:
        for missed_room in sorted(SHOPS):
            if previous_room < missed_room < state.room:
                misses.setdefault(missed_room, None)
    if state.phase == "shop":
        if data.get("shop_complete") is True:
            offered = {graph.resolve_id(o.entity_id) for o in state.offers}
            keys = {graph.resolve_id(x) for x in profile.primary_route.key_items}
            misses[state.room] = not bool(keys & (offered | active_ids))
        else:
            # An edited/incomplete shelf invalidates the old confirmation for this visit.
            misses[state.room] = None
    consecutive = 0
    for missed in reversed(list(misses.values())):
        if missed is not True:
            break
        consecutive += 1
    return misses, consecutive


def _needed_components(graph, route_targets, primary_key_ids, key_components, owned_counts):
    """Compute 1-hop/2-hop needed component sets and progress-aware priority bonuses."""
    direct_req = Counter()
    sub_req = Counter()
    comp_bonus = {}
    for comp in key_components:
        cid = graph.resolve_id(comp)
        if direct_req[cid] < 1:
            direct_req[cid] = 1
        comp_bonus[cid] = max(comp_bonus.get(cid, 0.0), 0.3)
    for target_id in route_targets:
        if owned_counts[target_id] > 0:
            continue
        is_primary = target_id in primary_key_ids
        for rec in graph.routes_for(target_id):
            total_parts = sum(part.quantity for part in rec.parts)
            owned_parts = sum(min(part.quantity, owned_counts[graph.resolve_id(part.entity_id)]) for part in rec.parts)
            progress_bonus = (0.5 if is_primary else 0.0) + (0.6 * owned_parts / total_parts if total_parts else 0.0)
            for part in rec.parts:
                pid = graph.resolve_id(part.entity_id)
                if part.quantity > direct_req[pid]:
                    direct_req[pid] = part.quantity
                if part.quantity > owned_counts[pid]:
                    comp_bonus[pid] = max(comp_bonus.get(pid, 0.0), round(progress_bonus, 3))
                deficit = part.quantity - owned_counts[pid]
                if deficit > 0:
                    for sub_rec in graph.routes_for(pid):
                        for sub_part in sub_rec.parts:
                            sid = graph.resolve_id(sub_part.entity_id)
                            need = sub_part.quantity * deficit
                            if need > sub_req[sid]:
                                sub_req[sid] = need
                            if need > owned_counts[sid]:
                                comp_bonus[sid] = max(comp_bonus.get(sid, 0.0), round(progress_bonus * 0.5, 3))
    needed_direct = {cid for cid, qty in direct_req.items() if qty > owned_counts[cid]}
    needed_sub = {cid for cid, qty in sub_req.items() if qty > owned_counts[cid]} - needed_direct
    return needed_direct, needed_sub, comp_bonus


def _budget(state, data, legacy, route, team, graph, hidden):
    if state.phase != "shop":
        return None
    reserve = []
    if hidden.needs_book_reserve(state.room, state.difficulty):
        reserve.append(ReserveRequirement("book", "拉比克的书", data.get("book"), True))
    if state.room == 13 and state.difficulty >= 4 and data.get("missing"):
        reserve.append(ReserveRequirement("buy_life", "复活次数", data.get("life"), True))
    for raw in data.get("curses") or ():
        if not isinstance(raw, dict):
            raise ValueError("诅咒条目必须为对象")
        if raw.get("cleansable", True) is True:
            reserve.append(ReserveRequirement("cleanse", raw.get("name") or "净化", raw.get("price", data.get("cleanse_price")), True))
    owned_counts = Counter(graph.resolve_id(i.entity_id) for i in state.inventory if i.location != "stash")
    primary_key_ids = {graph.resolve_id(x) for x in route.active_route.key_items}
    legacy_target_ids = {graph.resolve_id(x) for x in legacy["targets"]}
    route_targets = {graph.resolve_id(x) for x in route.adjusted_targets} | legacy_target_ids
    route_rank_bonus = {}
    for idx, name in enumerate(route.adjusted_targets):
        rid = graph.resolve_id(name)
        if rid not in route_rank_bonus:
            route_rank_bonus[rid] = round(max(0.0, 0.6 - idx * 0.08), 3)
    needed_direct, needed_sub, comp_bonus = _needed_components(
        graph, route_targets, primary_key_ids, route.active_route.key_components, owned_counts
    )
    scrolls = {}
    sourced_scrolls = set()
    for r in graph.recipes:
        target_id = graph.resolve_id(r.target_id)
        if r.scroll_id:
            scroll_id = graph.resolve_id(r.scroll_id)
            scrolls.setdefault(scroll_id, set()).add(target_id)
            if r.source is not None:
                sourced_scrolls.add(scroll_id)
    target_priorities = {}
    for tid in route_targets:
        base = 8.0 if tid in primary_key_ids else (7.5 if tid in legacy_target_ids else 6.0)
        target_priorities[tid] = round(base + route_rank_bonus.get(tid, 0.0), 3)
    for aura_name, penalty in team.aura_penalties.items():
        target_priorities[graph.resolve_id(aura_name)] = float(penalty)
    rows = {row["slot_id"]: row for row in legacy["choices"]}
    offers = []
    for offer in state.offers:
        if "buy" not in offer.actions:
            continue
        key = graph.resolve_id(offer.entity_id)
        targets = scrolls.get(key, ())
        if len(targets) > 1:
            continue
        target = next(iter(targets), None)
        if target is not None and owned_counts[target] > 0 and target not in needed_direct and target not in needed_sub:
            continue
        if target not in route_targets and key not in sourced_scrolls:
            target = None
        row = rows.get(offer.slot_id, {})
        eligible = row.get("decision", "").startswith(("可买", "留钱", "确认"))
        is_needed_direct = key in needed_direct
        is_needed_sub = key in needed_sub
        is_needed_comp = is_needed_direct or is_needed_sub
        if key not in route_targets and not is_needed_comp and target is None and not eligible:
            continue
        if row.get("decision") == "暂缓" and target is None and not is_needed_comp:
            continue
        if key in primary_key_ids or target in primary_key_ids:
            priority = 8.0
        elif key in legacy_target_ids or target in legacy_target_ids:
            priority = 7.5
        elif key in route_targets or target in route_targets:
            priority = 6.0
        elif is_needed_direct:
            priority = 4.0 + comp_bonus.get(key, 0.0)
        elif is_needed_sub:
            priority = 2.5 + comp_bonus.get(key, 0.0)
        elif eligible:
            priority = 2.0
        else:
            priority = 1.5
        priority += route_rank_bonus.get(target or key, 0.0)
        row_score = row.get("score")
        if isinstance(row_score, (int, float)) and not isinstance(row_score, bool):
            priority += max(-4.0, min(6.0, (float(row_score) - 50.0) * 0.15))
        aura = resolve_aura_item(offer.entity_id) or (resolve_aura_item(target) if target else None)
        if aura in team.aura_penalties:
            priority = min(priority, 0.0) + team.aura_penalties[aura]
        priority = round(priority, 3)
        pin_cost = data.get("pin_cost")
        offers.append(BudgetOffer(
            offer.slot_id, offer.entity_id, offer.price, priority,
            is_target_scroll=target in route_targets and aura not in team.aura_penalties,
            craft_target=target,
            already_discounted=True, pinned=offer.pinned is True,
            can_pin=pin_cost is not None and "pin" in offer.actions,
            consumes_slot=target is None, label=offer.entity_id, requires_craft=key in sourced_scrolls,
        ))
    free_slots = data.get("free_slots")
    context = BudgetContext(
        room=state.room, gold=state.gold, free_slots=free_slots,
        offers=tuple(offers), reserves=tuple(reserve),
        refresh_cost=data.get("refresh_cost"), pin_cost=data.get("pin_cost") or 0,
        owned_inventory=state.inventory,
    )
    decision = asdict(plan_budget(context, recipe_graph=graph, target_priorities=target_priorities))
    if any("buy" not in offer.actions for offer in state.offers):
        decision["blocked_reasons"] += ("部分货位未确认可购，已排除这些货位的购买计算。",)
    decision["conditional_slots"] = free_slots is None
    if free_slots is None:
        decision["blocked_reasons"] += ("装备空位未确认，多步方案仅供预算核对，确认空位后执行。",)
    return decision


def integrated_decision(snapshot, data, state, legacy, previous_context=None, *, recipe_graph=None):
    """Return an extended legacy-compatible result and immutable-per-request session context.

    Additional fields are optional. NPCs and shop coverage require explicit confirmation;
    editable form snapshots never imply purchases or NPC completion.
    """
    previous = previous_context or {}
    if previous.get("hero") != state.hero or previous.get("run_id") != state.run_id:
        previous = {}
    graph = recipe_graph if recipe_graph is not None else default_recipe_graph()
    catalog = previous.get("catalog")
    if catalog is None:
        catalog = build_hero_catalog(snapshot, recipe_graph=graph)
    profile = catalog[state.hero]
    active = [i for i in state.inventory if i.location != "stash"]
    active_ids = {graph.resolve_id(i.entity_id) for i in active}
    team = evaluate_team(state.hero, state.team, allied_auras=data.get("allied", []), catalog=catalog)
    misses, consecutive = _shop_history(previous, state, data, profile, active_ids, graph)
    souvenir = data.get("souvenir") or None
    if souvenir is None:
        candidates = {_souvenir_key(x): x for x in (*profile.primary_route.souvenir_triggers, *profile.backup_route.souvenir_triggers)}
        active_souvenir_keys = {_souvenir_key(i.entity_id) for i in active}
        owned_souvenirs = active_souvenir_keys & candidates.keys()
        if len(owned_souvenirs) == 1:
            souvenir = candidates[next(iter(owned_souvenirs))]
    locked = _known_bool(data, "route_locked")
    locked_id = data.get("locked_route_id") or previous.get("active_route_id") if locked else None
    route = select_route(
        profile, confirmed_souvenir=souvenir, distinct_shop_misses=consecutive,
        route_locked=locked, locked_route_id=locked_id,
        owned_items=active, team_assessment=team, recipe_graph=graph,
    )
    hidden = HiddenRouteProgress(
        intent=_known_bool(data, "hidden"), has_book=_known_bool(data, "key"),
        has_scroll_only=_known_bool(data, "has_scroll_only"),
        book_delivered=_known_bool(data, "book_delivered"),
        delivery_failed=_known_bool(data, "delivery_failed"),
        teleported_hidden=_known_bool(data, "teleported_hidden"),
    )
    frog_used = _known_bool(data, "frog")
    stage = data.get("stage") or ("hero_select" if state.room == 0 else "rest")
    if state.room in (4, 9) and state.phase == "shop" and stage == "rest":
        stage = "shop"
    round_advice = evaluate_round_trigger(
        room=state.room, stage=stage, difficulty=state.difficulty, hidden=hidden,
        frog_used=frog_used, empty_sockets=data.get("slots"),
        pending_stash_return=any(i.location == "stash" and i.due_room is not None and i.due_room <= state.room for i in state.inventory),
        missing_lives=int(bool(data.get("missing"))),
    )
    # Per-item sockets are only known for explicitly supplied equipment metadata.
    socket_items = [coerce_socketed_item(i) for i in state.inventory if i.socket_capacity or i.augments]
    actual_items = bool(socket_items)
    if not actual_items and data.get("slots") is not None:
        socket_items = [SocketedItem("manual-carrier", "目标装", "main", data["slots"])]
    raw_curses = data.get("curses", [])
    if not isinstance(raw_curses, list) or any(not isinstance(curse, dict)
            or type(curse.get("cleansable", True)) is not bool for curse in raw_curses):
        raise ValueError("诅咒记录必须为 JSON 对象数组，净化标记必须为布尔值")
    curses = tuple(CurseStatus(**{key: value for key, value in curse.items() if key != "price"})
                   for curse in raw_curses)
    socket_summary = asdict(assess_sockets_and_curses(
        room=state.room if socket_items else 0, items=socket_items, frog_used=frog_used,
        curses=curses,
        missing_life=state.room == 13 and bool(data.get("missing")),
        life_price=data.get("life"), cleanse_price=data.get("cleanse_price"), life_discounted=True,
    ))
    if not actual_items:
        socket_summary["can_direct_socket"] = {}
        if not socket_items and 11 <= state.room <= 13 and not frog_used:
            socket_summary["frog_message"] = "目标装空孔未确认，请核对是否需要给超绝蛙留孔。"
            socket_summary["remind_reserve_slot_for_frog"] = True
    socket_summary["dismantle"] = [asdict(analyze_dismantle(i)) for i in socket_items] if actual_items else []
    npc_data = data.get("npc_observations") or {}
    if not isinstance(npc_data, dict):
        raise ValueError("NPC 观察必须为对象")
    npcs = []
    candidates = []
    for template in list_npcs_for_room(state.room):
        candidates.append(dict(npc_id=template.npc_id, name_zh=template.name_zh,
                               required_fields=template.required_fields))
    for npc_id, observation in npc_data.items():
        if npc_id not in NPC_TEMPLATES or not isinstance(observation, dict):
            raise ValueError(f"无效 NPC 观察：{npc_id}")
        if type(observation.get("present")) is not bool:
            raise ValueError(f"{npc_id} 必须明确是否出现")
        ctx = NpcContext(
            room=state.room, stage=stage, difficulty=state.difficulty, gold=state.gold,
            lives=state.lives, life_cap=state.cap, free_main_slots=data.get("free_slots"),
            compatible_empty_sockets=data.get("slots"), has_book=data.get("key"),
            present=observation["present"], completed=observation.get("completed", False),
            has_unique_mobility_or_save=observation.get("has_unique_mobility_or_save"),
            has_eldritch_curse=observation.get("has_eldritch_curse"),
            target_threshold_gap=observation.get("target_threshold_gap"),
            fields=observation.get("fields", {}),
        )
        npcs.append(asdict(evaluate_npc(npc_id, ctx)))
    # Delivery outcomes are confirmed by the player and supersede the legacy
    # R1 reservation logic without modifying original observations.
    effective_data = _legacy_data(data, hidden)
    if effective_data != data:
        from engine import plan
        legacy = plan(snapshot, effective_data, run=state)
    result = dict(legacy)
    result.update(
        build=asdict(route), team=asdict(team), round=asdict(round_advice),
        budget=None if round_advice.hide_overlay or round_advice.close_shop_card else _budget(state, data, legacy, route, team, graph, hidden),
        sockets=socket_summary, npcs=npcs, npc_candidates=candidates,
        hidden_progress=asdict(hidden), hide_overlay=round_advice.hide_overlay, recipe_catalog_id=graph.fingerprint,
    )
    available_slots = {offer.slot_id for offer in state.offers if "buy" in offer.actions}
    if round_advice.hide_overlay or round_advice.close_shop_card:
        result["choices"] = []
        result["picks"] = []
    else:
        result["choices"] = [row for row in result["choices"] if row["slot_id"] in available_slots]
        result["picks"] = [[row["entity_id"], row["decision"], row["reason"]] for row in result["choices"]]
    # Preserve previous summary/choice contracts while making current route and trigger visible.
    result["messages"] = list(dict.fromkeys([
        *legacy["messages"], *route.reasons, *team.guidance,
        *round_advice.checklist, *round_advice.warnings,
        *socket_summary["warnings"],
        *([socket_summary["frog_message"]] if socket_summary["frog_message"] else []),
        *socket_summary["curse_actions"],
        *([socket_summary["life_action"]] if socket_summary["life_action"] else []),
    ]))
    return result, dict(hero=state.hero, run_id=state.run_id, room=state.room,
                        catalog=catalog, shop_misses=misses, active_route_id=route.active_route.route_id)


def _legacy_data(data, hidden):
    if hidden.delivery_failed:
        return dict(data, hidden=False)
    if hidden.book_delivered or hidden.teleported_hidden:
        return dict(data, key=True)
    return data


def integrated_advice(state, result, data, expires):
    """Expose the rich primary plan when confirmed capacity makes it actionable."""
    budget = result.get("budget")
    if result.get("hide_overlay"):
        return Advice(state.run_id, state.revision, state.shop_revision, state.phase,
                      "建议已收起", None, None, None, "当前场景暂停建议", expires)
    hidden = HiddenRouteProgress(**result["hidden_progress"])
    extra_reserve = (state.room != 1 and hidden.needs_book_reserve(state.room, state.difficulty)) or bool(data.get("curses"))
    if state.phase == "shop" and budget is not None and (not budget["conditional_slots"] or extra_reserve):
        plan = budget["primary"]
        step = plan["steps"][0]
        if budget["conditional_slots"]:
            reason = "装备空位未确认。先核对必留支出及当前容量，再决定购买。"
            if step["kind"] not in ("buy_life", "cleanse", "book", "skip"):
                return Advice(state.run_id, state.revision, state.shop_revision, state.phase,
                              "核对预算与空位", None, None, None, reason, expires)
            return Advice(state.run_id, state.revision, state.shop_revision, state.phase,
                          step["label"], None, step["cost"], step["balance_after"],
                          step["reason"] + " · " + reason, expires)
        return Advice(state.run_id, state.revision, state.shop_revision, state.phase,
                      step["label"], step["slot_id"], step["cost"], step["balance_after"],
                      plan["summary"] + " · " + plan["reason"], expires,
                      alternatives=tuple(p["summary"] for p in budget["alternatives"][:3]))
    if state.phase != "shop" and not result.get("hide_overlay"):
        observed = next((npc for npc in result.get("npcs", ())
                         if not npc["hide_overlay"] and npc["status"] in ("present", "insufficient_info")), None)
        if observed:
            return Advice(state.run_id, state.revision, state.shop_revision, state.phase,
                          observed["name_zh"] + " · " + observed["action"], None, None, None,
                          observed["reason"], expires)
        socket_reason = result["sockets"]["frog_message"]
        if socket_reason:
            return Advice(state.run_id, state.revision, state.shop_revision, state.phase,
                          "核对强化空孔", None, None, None, socket_reason, expires)
    legacy_advice = first_advice(state, result, _legacy_data(data, hidden), expires)
    if budget is not None and budget["conditional_slots"] and "free_slots" in data and legacy_advice.action.startswith("可买"):
        return Advice(state.run_id, state.revision, state.shop_revision, state.phase,
                      "确认装备空位", legacy_advice.target_id, None, None,
                      "请填写可用主格后，重新计算购买和合成顺序。", expires)
    return legacy_advice
