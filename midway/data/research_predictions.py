"""Deterministic offline predictions. No network, current-cache or outcome access at test time."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
from math import sqrt

from .providers.base import parse_provider_date
from .research import _check_selected
from .research_evaluation import _date, split_report
from ..engine.budget import BudgetContext, BudgetOffer, ReserveRequirement, plan_budget
from ..engine.endgame import HiddenRouteProgress
from ..engine.recipes import default_recipe_graph
from ..state.events import state_from_dict


def snapshot_identity(snapshot):
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()[:16]


def _site_priority(snapshot, record, entity):
    if snapshot_identity(snapshot) != record["pre_action"]["snapshot_id"]:
        raise ValueError("snapshot identity mismatch")
    timestamp = _date(record["recorded_at"])
    checked = snapshot.get("checked", 0)
    if type(checked) not in (int, float) or checked < 0 or (checked > 0 and datetime.fromtimestamp(checked, timezone.utc) > timestamp):
        raise ValueError("snapshot checked after observation")
    hero = snapshot["heroes"][record["pre_action"]["hero"]]
    signals = []
    for source in ("ms", "dp"):
        feed = hero[source]
        dated = parse_provider_date(source, feed["date"])
        if source == "dp":
            dated += timedelta(days=1)  # Date-only source; exclude the entire publication day.
        if dated > timestamp:
            raise ValueError("provider data dated after observation")
        item = feed["items"].get(entity)
        if item is not None:
            signals.append(float(item[1]) - float(feed["base"]))
    # Bounded directional support, not an estimated treatment effect.
    return 1 if len(signals) == 2 and min(signals) > 0 else 0


def _budget(record, graph, snapshot=None):
    state = state_from_dict(record["pre_action"])
    data = record.get("observed_context", {})
    if state.phase != "shop" or type(data.get("free_slots")) is not int or record.get("candidates_complete") is not True:
        raise ValueError("incomplete shop or inventory capacity")
    if any(offer.price is None for offer in state.offers):
        raise ValueError("unknown offer price")
    if state.difficulty >= 6 and type(data.get("hidden")) is not bool:
        raise ValueError("hidden route unconfirmed")
    if state.room == 13 and state.difficulty >= 4 and type(data.get("missing")) is not bool:
        raise ValueError("respawn need unconfirmed")
    if state.difficulty >= 6 and data.get("hidden") and type(data.get("key")) is not bool:
        raise ValueError("hidden book status unconfirmed")
    if "curses" not in data or not isinstance(data["curses"], list):
        raise ValueError("curse status unconfirmed")
    reserve = []
    hidden = HiddenRouteProgress(intent=bool(data.get("hidden")), has_book=bool(data.get("key")),
                                 book_delivered=bool(data.get("book_delivered")),
                                 delivery_failed=bool(data.get("delivery_failed")),
                                 teleported_hidden=bool(data.get("teleported_hidden")))
    if hidden.needs_book_reserve(state.room, state.difficulty):
        reserve.append(ReserveRequirement("book", "拉比克的书", data.get("book"), True))
    if state.room == 13 and state.difficulty >= 4 and data.get("missing"):
        reserve.append(ReserveRequirement("buy_life", "复活次数", data.get("life"), True))
    for curse in data["curses"]:
        if curse.get("cleansable", True):
            reserve.append(ReserveRequirement("cleanse", curse["name"], curse.get("price", data.get("cleanse_price")), True))
    if any(item.cost is None for item in reserve):
        raise ValueError("unknown mandatory cost")
    recorded_catalog = record.get("recommendation", {}).get("recipe_catalog_id")
    if recorded_catalog is not None and recorded_catalog != graph.fingerprint:
        raise ValueError("recipe evidence profile differs from the recorded catalog")
    scrolls = defaultdict(set)
    sourced_scrolls = set()
    for recipe in graph.recipes:
        if recipe.scroll_id:
            scroll_id = graph.resolve_id(recipe.scroll_id)
            scrolls[scroll_id].add(graph.resolve_id(recipe.target_id))
            if recipe.source is not None:
                sourced_scrolls.add(scroll_id)
    offers = []
    for offer in state.offers:
        if "buy" not in offer.actions:
            continue
        key = graph.resolve_id(offer.entity_id)
        targets = scrolls[key]
        if len(targets) > 1:
            raise ValueError("ambiguous scroll target")
        target = next(iter(targets), None)
        points = _site_priority(snapshot, record, offer.entity_id) if snapshot is not None else 0
        offers.append(BudgetOffer(offer.slot_id, offer.entity_id, offer.price, points,
                                 is_target_scroll=target is not None, craft_target=target,
                                 already_discounted=True, pinned=offer.pinned is True,
                                 can_pin=data.get("pin_cost") is not None and "pin" in offer.actions,
                                 consumes_slot=target is None, requires_craft=key in sourced_scrolls))
    if snapshot is not None and not offers:
        _site_priority(snapshot, record, "")  # Still validate provenance for a skip.
    return plan_budget(BudgetContext(room=state.room, gold=state.gold, free_slots=data["free_slots"],
                                     offers=tuple(offers), reserves=tuple(reserve),
                                     refresh_cost=data.get("refresh_cost"), pin_cost=data.get("pin_cost") or 0,
                                     owned_inventory=state.inventory), recipe_graph=graph)


def _selection(plan, offers):
    if not plan.steps:
        return None
    step = plan.steps[0]
    # Score the first actionable step, never infer completion of later steps.
    slots = [step.slot_id] if step.slot_id is not None else []
    if step.kind == "craft" and step.slot_id is not None:
        known = {offer["slot_id"] for offer in offers}
        if step.slot_id not in known:
            if any("," in slot for slot in known):
                return None
            slots = step.slot_id.split(",")
    try:
        return _check_selected(step.kind, slots, offers)
    except (KeyError, TypeError, ValueError):
        return None


def _context_key(record, patch):
    state = dict(record["pre_action"])
    for field in ("run_id", "revision", "shop_revision"):
        state.pop(field, None)
    state["offers"] = [{k: v for k, v in offer.items() if k != "shop_revision"} for offer in state["offers"]]
    state["inventory"] = [{k: v for k, v in item.items() if k != "uid"} for item in state.get("inventory", [])]
    return json.dumps([patch, state, record.get("observed_context", {})], sort_keys=True)


def _action_key(action):
    return action["action"], tuple(sorted(action["slot_ids"]))


def _wilson(wins, total):
    z = 1.96
    p = wins / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    margin = z * sqrt((p * (1 - p) + z * z / (4 * total)) / total) / denominator
    return center - margin, center + margin


def generate_predictions(report, cutoff, snapshots, *, minimum_matches=40, recipe_graph=None):
    """Compare feasible rules, archived data signal and exact-context historical reranking.

    History uses outcome-supported choices from distinct training matches, only
    where outcomes were associated before the cutoff and the Wilson intervals
    of both feasible actions are separated. This is descriptive, not causal.
    """
    if type(minimum_matches) is not int or minimum_matches < 2:
        raise ValueError("minimum_matches must be at least 2")
    graph = default_recipe_graph() if recipe_graph is None else recipe_graph
    archives = {snapshot_identity(s): s for s in snapshots}
    patches = {row["record_id"]: group.get("patch") for group in report["matched"] for row in group["records"]}
    partitions = split_report(report, cutoff)
    boundary = _date(cutoff)
    history = defaultdict(lambda: defaultdict(set))
    for group in partitions["train"]:
        for record in group["records"]:
            try:
                patch = patches[record["record_id"]]
                if (patch is None or not record.get("associated_at")
                        or not _date(record["recorded_at"]) <= _date(record["associated_at"]) < boundary):
                    continue
                _budget(record, graph)
                history[_context_key(record, patch)][group["match_id"]].add((_action_key(record["selected"]), group["won"]))
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
    predictions = {name: {} for name in ("rules", "rules_sites", "rules_sites_history")}
    for group in partitions["test"]:
        for record in group["records"]:
            rid = record["record_id"]
            offers = record["pre_action"]["offers"]
            try:
                base = _budget(record, graph)
                selection = _selection(base.primary, offers)
                if selection:
                    predictions["rules"][rid] = selection
                snapshot = archives.get(record["pre_action"]["snapshot_id"])
                if snapshot is None:
                    continue
                combined = _budget(record, graph, snapshot)
                selection = _selection(combined.primary, offers)
                if not selection:
                    continue
                predictions["rules_sites"][rid] = selection
                prediction = selection
                feasible = {_action_key(candidate): candidate for plan in (combined.primary, *combined.alternatives)
                            if (candidate := _selection(plan, offers)) is not None}
                tallies = defaultdict(list)
                patch = patches[rid]
                if patch is not None:
                    for choices in history[_context_key(record, patch)].values():
                        if len(choices) == 1:
                            action, won = next(iter(choices))
                            if action in feasible:
                                tallies[action].append(won)
                current = _action_key(selection)
                if len(tallies[current]) >= minimum_matches:
                    _, upper = _wilson(sum(tallies[current]), len(tallies[current]))
                    better = []
                    for action, outcomes in tallies.items():
                        if action != current and len(outcomes) >= minimum_matches:
                            lower, _ = _wilson(sum(outcomes), len(outcomes))
                            if lower > upper:
                                better.append((lower, action))
                    if better:
                        prediction = feasible[max(better)[1]]
                predictions["rules_sites_history"][rid] = prediction
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
    return predictions
