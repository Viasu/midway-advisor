from dataclasses import dataclass, replace
from typing import Any

from midway.domain import Advice, ItemInstance, Offer, PendingCheck, RunState
from midway.state.events import (
    AdviceShown,
    CurseApplied,
    CurseCleansed,
    FrogUsed,
    GoldUpdated,
    HeroHovered,
    HeroLocked,
    ItemBought,
    ItemEquipped,
    ItemReturned,
    ItemStashed,
    LivesUpdated,
    ManualOverride,
    OfferDisappeared,
    OfferPinned,
    OfferSeen,
    RoomChanged,
    RunEvent,
    RunRestarted,
    ShopRefreshed,
)

VALID_EQUIP_LOCATIONS = frozenset({"main", "backpack"})
VALID_ITEM_LOCATIONS = frozenset({"main", "backpack", "stash"})
VALID_PURCHASE_EVIDENCE = frozenset({"manual", "inventory_and_gold", "corroborated"})

OVERRIDEABLE_FIELDS = frozenset(
    {
        "hero",
        "team",
        "difficulty",
        "depth",
        "route",
        "room",
        "phase",
        "scene",
        "gold",
        "lives",
        "cap",
        "life_price",
        "refresh_cost",
        "effects",
        "inventory",
        "offers",
        "pending",
        "hover_hero",
        "frog_used",
        "has_book",
        "shop_revision",
    }
)
TUPLE_OVERRIDE_FIELDS = frozenset({"team", "effects", "inventory", "offers", "pending"})


@dataclass(frozen=True)
class ApplyResult:
    applied: bool
    status: str  # "applied" | "deduped" | "stale_dropped" | "cross_run_dropped" | "rejected"
    reason: str
    state: RunState
    event: RunEvent


def make_initial_state(
    run_id: str,
    snapshot_id: str = "default",
    *,
    hero: str = "",
    team: tuple[str, ...] = (),
    difficulty: int = 5,
    depth: int | None = None,
    room: int = 0,
    phase: str = "hero",
    scene: str = "hero",
) -> RunState:
    return RunState(
        run_id=run_id,
        revision=0,
        snapshot_id=snapshot_id,
        shop_revision=0,
        hero=hero,
        team=tuple(team),
        difficulty=difficulty,
        room=room,
        phase=phase,
        gold=None,
        inventory=(),
        offers=(),
        depth=depth,
        route=None,
        lives=None,
        cap=None,
        effects=(),
        pending=(),
        scene=scene,
        hover_hero=None,
        frog_used=False,
        has_book=False,
        life_price=None,
        refresh_cost=None,
    )


def active_inventory(state: RunState) -> tuple[ItemInstance, ...]:
    """Return active (non-stashed) inventory items usable for combat and crafting."""
    return tuple(item for item in state.inventory if item.location != "stash")


def stashed_inventory(state: RunState) -> tuple[ItemInstance, ...]:
    """Return currently stashed items awaiting return."""
    return tuple(item for item in state.inventory if item.location == "stash")


def main_inventory(state: RunState) -> tuple[ItemInstance, ...]:
    return tuple(item for item in state.inventory if item.location == "main")


def backpack_inventory(state: RunState) -> tuple[ItemInstance, ...]:
    return tuple(item for item in state.inventory if item.location == "backpack")


def _append_pending_unique(pending: tuple, check: PendingCheck) -> tuple:
    for existing in pending:
        if (
            isinstance(existing, PendingCheck)
            and existing.kind == check.kind
            and existing.target_uid == check.target_uid
            and existing.slot_id == check.slot_id
            and existing.due_room == check.due_room
        ):
            return pending
    return (*pending, check)


def _has_duplicate_slots(offers: tuple[Offer, ...]) -> bool:
    seen: set[str] = set()
    for offer in offers:
        if not offer.slot_id or offer.slot_id in seen:
            return True
        seen.add(offer.slot_id)
    return False


class RunReducer:
    """Pure event reducer for RunState transitions."""

    def reduce(
        self,
        state: RunState,
        event: RunEvent,
        *,
        seen_dedup_keys: frozenset[tuple[str, str]] | set[tuple[str, str]] = frozenset(),
        last_frame_id: int | None = None,
    ) -> tuple[ApplyResult, int | None]:
        # 1. Cross-run isolation
        if event.run_id != state.run_id:
            return (
                ApplyResult(
                    applied=False,
                    status="cross_run_dropped",
                    reason=f"run_id mismatch: event={event.run_id!r}, state={state.run_id!r}",
                    state=state,
                    event=event,
                ),
                last_frame_id,
            )

        # 2. Dedup by (run_id, dedup_key)
        dedup_pair = (event.run_id, event.dedup_key)
        if dedup_pair in seen_dedup_keys:
            return (
                ApplyResult(
                    applied=False,
                    status="deduped",
                    reason=f"duplicate dedup_key={event.dedup_key!r}",
                    state=state,
                    event=event,
                ),
                last_frame_id,
            )

        # 3. Stale-frame / stale-shop-revision drop (for non-manual events)
        if event.source != "manual":
            if (
                event.frame_id is not None
                and last_frame_id is not None
                and event.frame_id < last_frame_id
            ):
                return (
                    ApplyResult(
                        applied=False,
                        status="stale_dropped",
                        reason=f"stale frame_id {event.frame_id} < {last_frame_id}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            if event.shop_revision is not None and event.shop_revision < state.shop_revision:
                return (
                    ApplyResult(
                        applied=False,
                        status="stale_dropped",
                        reason=(
                            f"stale shop_revision {event.shop_revision} < {state.shop_revision}"
                        ),
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            if (
                event.shop_revision is None
                and isinstance(event, OfferSeen)
                and event.offers
                and max(o.shop_revision for o in event.offers) < state.shop_revision
            ):
                max_offer_rev = max(o.shop_revision for o in event.offers)
                return (
                    ApplyResult(
                        applied=False,
                        status="stale_dropped",
                        reason=f"stale offer shop_revision {max_offer_rev} < {state.shop_revision}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )

        # 4. Dispatch by event type
        next_frame_id = last_frame_id
        if event.source != "manual" and event.frame_id is not None:
            next_frame_id = (
                event.frame_id if last_frame_id is None else max(last_frame_id, event.frame_id)
            )

        if isinstance(event, RunRestarted):
            next_state = RunState(
                run_id=event.new_run_id,
                revision=0,
                snapshot_id=state.snapshot_id,
                shop_revision=0,
                hero="",
                team=(),
                difficulty=state.difficulty if event.keep_config else 5,
                room=0,
                phase="hero",
                gold=None,
                inventory=(),
                offers=(),
                depth=state.depth if event.keep_config else None,
                route=None,
                lives=None,
                cap=None,
                effects=(),
                pending=(),
                scene="hero",
                hover_hero=None,
                frog_used=False,
                has_book=False,
                life_price=None,
                refresh_cost=None,
            )
            return (
                ApplyResult(
                    applied=True,
                    status="applied",
                    reason="run_restarted",
                    state=next_state,
                    event=event,
                ),
                None,
            )

        if isinstance(event, AdviceShown):
            # Advice NEVER mutates gold, inventory, or gameplay state.
            return (
                ApplyResult(
                    applied=True,
                    status="applied",
                    reason="advice_recorded",
                    state=state,
                    event=event,
                ),
                next_frame_id,
            )

        if isinstance(event, HeroHovered):
            next_state = replace(
                state,
                revision=state.revision + 1,
                hover_hero=event.hero,
            )
            return (
                ApplyResult(True, "applied", "hero_hovered", next_state, event),
                next_frame_id,
            )

        if isinstance(event, HeroLocked):
            next_team = event.team if event.team else ()
            next_state = replace(
                state,
                revision=state.revision + 1,
                shop_revision=0,
                hero=event.hero.strip(),
                team=next_team,
                hover_hero=None,
                gold=None,
                inventory=(),
                offers=(),
                route=None,
                lives=None,
                cap=None,
                effects=(),
                pending=(),
                frog_used=False,
                has_book=False,
                life_price=None,
                refresh_cost=None,
            )
            return (
                ApplyResult(True, "applied", "hero_locked", next_state, event),
                next_frame_id,
            )

        if isinstance(event, RoomChanged):
            next_pending = state.pending
            for item in state.inventory:
                if (
                    item.location == "stash"
                    and item.due_room is not None
                    and event.room >= item.due_room
                ):
                    check = PendingCheck(
                        kind="verify_stash_return",
                        description=(
                            f"核对寄存物品归还: {item.entity_id} "
                            f"(uid={item.uid}, 预计 R{item.due_room})"
                        ),
                        target_uid=item.uid,
                        due_room=item.due_room,
                    )
                    next_pending = _append_pending_unique(next_pending, check)

            next_state = replace(
                state,
                revision=state.revision + 1,
                room=event.room,
                scene=event.scene,
                phase=event.phase if event.phase is not None else event.scene,
                difficulty=state.difficulty if event.difficulty is None else event.difficulty,
                pending=next_pending,
            )
            return (
                ApplyResult(True, "applied", "room_changed", next_state, event),
                next_frame_id,
            )

        if isinstance(event, GoldUpdated):
            next_state = replace(
                state,
                revision=state.revision + 1,
                gold=event.gold,
            )
            return (
                ApplyResult(True, "applied", "gold_updated", next_state, event),
                next_frame_id,
            )

        if isinstance(event, LivesUpdated):
            next_state = replace(
                state,
                revision=state.revision + 1,
                lives=event.lives,
                cap=state.cap if event.cap is None else event.cap,
                life_price=state.life_price if event.life_price is None else event.life_price,
            )
            return (
                ApplyResult(True, "applied", "lives_updated", next_state, event),
                next_frame_id,
            )

        if isinstance(event, OfferSeen):
            if _has_duplicate_slots(event.offers):
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason="duplicate_or_empty_slot_id",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            offer_max_rev = max((o.shop_revision for o in event.offers), default=state.shop_revision)
            next_shop_rev = (
                max(state.shop_revision, event.shop_revision)
                if event.shop_revision is not None
                else max(state.shop_revision, offer_max_rev)
            )
            normalized_offers = tuple(
                replace(o, shop_revision=next_shop_rev)
                if o.shop_revision < next_shop_rev
                else o
                for o in event.offers
            )
            next_state = replace(
                state,
                revision=state.revision + 1,
                shop_revision=next_shop_rev,
                offers=normalized_offers,
                refresh_cost=(
                    state.refresh_cost if event.refresh_cost is None else event.refresh_cost
                ),
            )
            return (
                ApplyResult(True, "applied", "offer_seen", next_state, event),
                next_frame_id,
            )

        if isinstance(event, OfferDisappeared):
            # Seen != Bought: removes the slot and adds PendingCheck, NEVER deducts gold or adds inventory!
            remaining_offers = tuple(o for o in state.offers if o.slot_id != event.slot_id)
            check = PendingCheck(
                kind="verify_purchase",
                description=(
                    f"货位 {event.slot_id} 商品 {event.entity_id} 消失，待核对是否已购买"
                ),
                slot_id=event.slot_id,
            )
            next_pending = _append_pending_unique(state.pending, check)
            next_state = replace(
                state,
                revision=state.revision + 1,
                offers=remaining_offers,
                pending=next_pending,
            )
            return (
                ApplyResult(True, "applied", "offer_disappeared_pending_check", next_state, event),
                next_frame_id,
            )

        if isinstance(event, OfferPinned):
            found = False
            updated_offers: list[Offer] = []
            for offer in state.offers:
                if offer.slot_id == event.slot_id:
                    updated_offers.append(replace(offer, pinned=event.pinned))
                    found = True
                else:
                    updated_offers.append(offer)
            if not found:
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=f"unknown_slot_id:{event.slot_id}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            next_state = replace(
                state,
                revision=state.revision + 1,
                offers=tuple(updated_offers),
            )
            return (
                ApplyResult(True, "applied", "offer_pinned", next_state, event),
                next_frame_id,
            )

        if isinstance(event, ShopRefreshed):
            if _has_duplicate_slots(event.new_offers):
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason="duplicate_or_empty_slot_id",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            next_gold = state.gold
            if event.paid_cost is not None and event.paid_cost > 0 and state.gold is not None:
                if state.gold < event.paid_cost:
                    return (
                        ApplyResult(
                            applied=False,
                            status="rejected",
                            reason="insufficient_gold_for_refresh",
                            state=state,
                            event=event,
                        ),
                        last_frame_id,
                    )
                next_gold = state.gold - event.paid_cost

            next_shop_rev = (
                event.shop_revision
                if (event.shop_revision is not None and event.shop_revision > state.shop_revision)
                else state.shop_revision + 1
            )
            pinned_offers = [
                replace(o, shop_revision=next_shop_rev)
                for o in state.offers
                if o.pinned is True
            ]
            pinned_slots = {o.slot_id for o in pinned_offers}
            fresh_offers = [
                replace(o, shop_revision=next_shop_rev)
                for o in event.new_offers
                if o.slot_id not in pinned_slots
            ]
            merged_offers = tuple([*pinned_offers, *fresh_offers])
            next_state = replace(
                state,
                revision=state.revision + 1,
                shop_revision=next_shop_rev,
                gold=next_gold,
                offers=merged_offers,
                refresh_cost=(
                    state.refresh_cost if event.refresh_cost is None else event.refresh_cost
                ),
            )
            return (
                ApplyResult(True, "applied", "shop_refreshed", next_state, event),
                next_frame_id,
            )

        if isinstance(event, ItemBought):
            # Validate location
            if event.location not in VALID_EQUIP_LOCATIONS:
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=f"invalid_buy_location:{event.location}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )

            # Reject duplicate uid (zero duplicate buy / zero double deduction)
            if any(item.uid == event.uid for item in state.inventory):
                return (
                    ApplyResult(
                        applied=False,
                        status="deduped",
                        reason=f"duplicate_item_uid:{event.uid}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )

            # Purchase evidence gate: manual OR corroborated inventory+gold change
            if event.source != "manual" and event.evidence not in VALID_PURCHASE_EVIDENCE:
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=f"uncorroborated_purchase_evidence:{event.evidence}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            if event.evidence not in VALID_PURCHASE_EVIDENCE:
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=f"uncorroborated_purchase_evidence:{event.evidence}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )

            # Corroborate gold arithmetic when expected_gold_after is supplied
            if (
                event.expected_gold_after is not None
                and state.gold is not None
                and event.paid_price is not None
                and state.gold - event.paid_price != event.expected_gold_after
            ):
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=(
                            f"gold_corroboration_mismatch:"
                            f"{state.gold}-{event.paid_price}!={event.expected_gold_after}"
                        ),
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )

            next_gold = state.gold
            if event.expected_gold_after is not None:
                next_gold = event.expected_gold_after
            elif state.gold is not None and event.paid_price is not None:
                if state.gold < event.paid_price:
                    return (
                        ApplyResult(
                            applied=False,
                            status="rejected",
                            reason="insufficient_gold_for_purchase",
                            state=state,
                            event=event,
                        ),
                        last_frame_id,
                    )
                next_gold = state.gold - event.paid_price

            new_item = ItemInstance(
                uid=event.uid,
                entity_id=event.entity_id,
                location=event.location,
                slot=event.slot,
                socket_capacity=event.socket_capacity,
                augments=event.augments,
                negative_effects=event.negative_effects,
            )
            remaining_offers = (
                tuple(o for o in state.offers if o.slot_id != event.slot_id)
                if event.slot_id is not None
                else state.offers
            )
            remaining_pending = (
                tuple(
                    p
                    for p in state.pending
                    if not (
                        isinstance(p, PendingCheck)
                        and p.kind == "verify_purchase"
                        and p.slot_id == event.slot_id
                    )
                )
                if event.slot_id is not None
                else state.pending
            )
            next_state = replace(
                state,
                revision=state.revision + 1,
                gold=next_gold,
                inventory=(*state.inventory, new_item),
                offers=remaining_offers,
                pending=remaining_pending,
            )
            return (
                ApplyResult(True, "applied", "item_bought", next_state, event),
                next_frame_id,
            )

        if isinstance(event, ItemEquipped):
            if event.location not in VALID_EQUIP_LOCATIONS:
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=f"invalid_equip_location:{event.location}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            found = False
            updated_inventory: list[ItemInstance] = []
            for item in state.inventory:
                if item.uid == event.uid:
                    if item.location == "stash":
                        return (
                            ApplyResult(
                                applied=False,
                                status="rejected",
                                reason=f"cannot_equip_stashed_item:{event.uid}",
                                state=state,
                                event=event,
                            ),
                            last_frame_id,
                        )
                    updated_inventory.append(
                        replace(item, location=event.location, slot=event.slot)
                    )
                    found = True
                else:
                    updated_inventory.append(item)
            if not found:
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=f"unknown_item_uid:{event.uid}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            next_state = replace(
                state,
                revision=state.revision + 1,
                inventory=tuple(updated_inventory),
            )
            return (
                ApplyResult(True, "applied", "item_equipped", next_state, event),
                next_frame_id,
            )

        if isinstance(event, ItemStashed):
            found = False
            updated_inventory = []
            stashed_item: ItemInstance | None = None
            for item in state.inventory:
                if item.uid == event.uid:
                    stashed_item = replace(
                        item, location="stash", slot=None, due_room=event.due_room
                    )
                    updated_inventory.append(stashed_item)
                    found = True
                else:
                    updated_inventory.append(item)
            if not found or stashed_item is None:
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=f"unknown_item_uid:{event.uid}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            next_pending = state.pending
            if state.room >= event.due_room:
                check = PendingCheck(
                    kind="verify_stash_return",
                    description=(
                        f"核对寄存物品归还: {stashed_item.entity_id} "
                        f"(uid={stashed_item.uid}, 预计 R{event.due_room})"
                    ),
                    target_uid=stashed_item.uid,
                    due_room=event.due_room,
                )
                next_pending = _append_pending_unique(next_pending, check)
            next_state = replace(
                state,
                revision=state.revision + 1,
                inventory=tuple(updated_inventory),
                pending=next_pending,
            )
            return (
                ApplyResult(True, "applied", "item_stashed", next_state, event),
                next_frame_id,
            )

        if isinstance(event, ItemReturned):
            if event.location not in VALID_EQUIP_LOCATIONS:
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=f"invalid_return_location:{event.location}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            found = False
            updated_inventory = []
            for item in state.inventory:
                if item.uid == event.uid:
                    updated_inventory.append(
                        replace(item, location=event.location, slot=event.slot, due_room=None)
                    )
                    found = True
                else:
                    updated_inventory.append(item)
            if not found:
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=f"unknown_item_uid:{event.uid}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            next_pending = tuple(
                p
                for p in state.pending
                if not (
                    isinstance(p, PendingCheck)
                    and p.kind == "verify_stash_return"
                    and p.target_uid == event.uid
                )
            )
            next_state = replace(
                state,
                revision=state.revision + 1,
                inventory=tuple(updated_inventory),
                pending=next_pending,
            )
            return (
                ApplyResult(True, "applied", "item_returned", next_state, event),
                next_frame_id,
            )

        if isinstance(event, CurseApplied):
            if event.target_uid is None:
                next_effects = (
                    state.effects
                    if event.effect_id in state.effects
                    else (*state.effects, event.effect_id)
                )
                next_state = replace(
                    state,
                    revision=state.revision + 1,
                    effects=next_effects,
                )
                return (
                    ApplyResult(True, "applied", "curse_applied", next_state, event),
                    next_frame_id,
                )

            found = False
            updated_inventory = []
            for item in state.inventory:
                if item.uid == event.target_uid:
                    negs = (
                        item.negative_effects
                        if event.effect_id in item.negative_effects
                        else (*item.negative_effects, event.effect_id)
                    )
                    updated_inventory.append(replace(item, negative_effects=negs))
                    found = True
                else:
                    updated_inventory.append(item)
            if not found:
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=f"unknown_item_uid:{event.target_uid}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            next_state = replace(
                state,
                revision=state.revision + 1,
                inventory=tuple(updated_inventory),
            )
            return (
                ApplyResult(True, "applied", "item_curse_applied", next_state, event),
                next_frame_id,
            )

        if isinstance(event, CurseCleansed):
            if event.target_uid is None:
                next_effects = tuple(e for e in state.effects if e != event.effect_id)
                next_state = replace(
                    state,
                    revision=state.revision + 1,
                    effects=next_effects,
                )
                return (
                    ApplyResult(True, "applied", "curse_cleansed", next_state, event),
                    next_frame_id,
                )

            found = False
            updated_inventory = []
            for item in state.inventory:
                if item.uid == event.target_uid:
                    negs = tuple(e for e in item.negative_effects if e != event.effect_id)
                    updated_inventory.append(replace(item, negative_effects=negs))
                    found = True
                else:
                    updated_inventory.append(item)
            if not found:
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=f"unknown_item_uid:{event.target_uid}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            next_state = replace(
                state,
                revision=state.revision + 1,
                inventory=tuple(updated_inventory),
            )
            return (
                ApplyResult(True, "applied", "item_curse_cleansed", next_state, event),
                next_frame_id,
            )

        if isinstance(event, FrogUsed):
            next_state = replace(
                state,
                revision=state.revision + 1,
                frog_used=True,
            )
            return (
                ApplyResult(True, "applied", "frog_used", next_state, event),
                next_frame_id,
            )

        if isinstance(event, ManualOverride):
            invalid_keys = [k for k in event.fields if k not in OVERRIDEABLE_FIELDS]
            if invalid_keys:
                return (
                    ApplyResult(
                        applied=False,
                        status="rejected",
                        reason=f"invalid_override_fields:{','.join(sorted(invalid_keys))}",
                        state=state,
                        event=event,
                    ),
                    last_frame_id,
                )
            updates: dict[str, Any] = {}
            for key, value in event.fields.items():
                if key in TUPLE_OVERRIDE_FIELDS and isinstance(value, list):
                    updates[key] = tuple(value)
                else:
                    updates[key] = value
            next_state = replace(state, revision=state.revision + 1, **updates)
            return (
                ApplyResult(True, "applied", "manual_override", next_state, event),
                next_frame_id,
            )

        return (
            ApplyResult(
                applied=False,
                status="rejected",
                reason=f"unsupported_event:{type(event).__name__}",
                state=state,
                event=event,
            ),
            last_frame_id,
        )


class RunSession:
    """Stateful event-sourced session with dedup, stale-frame guard, undo, and rollback."""

    def __init__(
        self,
        initial_state: RunState,
        *,
        config: dict[str, Any] | None = None,
        reducer: RunReducer | None = None,
    ) -> None:
        self.initial_state: RunState = initial_state
        self.initial_config: dict[str, Any] = dict(config or {})
        self.reducer: RunReducer = reducer or RunReducer()
        self.state: RunState = initial_state
        self.config: dict[str, Any] = dict(self.initial_config)
        self.events: list[RunEvent] = []
        self.audit_log: list[ApplyResult] = []
        self.seen_dedup_keys: set[tuple[str, str]] = set()
        self.last_frame_id: int | None = None
        self.last_advice: Advice | None = None
        self._state_history: list[tuple[RunEvent, RunState]] = []

    def apply(self, event: RunEvent) -> ApplyResult:
        result, next_frame_id = self.reducer.reduce(
            self.state,
            event,
            seen_dedup_keys=self.seen_dedup_keys,
            last_frame_id=self.last_frame_id,
        )
        self.audit_log.append(result)
        if result.applied:
            self.seen_dedup_keys.add((event.run_id, event.dedup_key))
            self.state = result.state
            self.last_frame_id = next_frame_id
            if isinstance(event, AdviceShown):
                self.last_advice = event.advice
            elif isinstance(event, RunRestarted):
                self.last_advice = None
                if not event.keep_config:
                    self.config = {}
            self.events.append(event)
            self._state_history.append((event, result.state))
        return result

    def _rebuild_from_prefix(self, prefix: list[RunEvent]) -> RunState:
        self.state = self.initial_state
        self.config = dict(self.initial_config)
        self.events = []
        self.seen_dedup_keys = set()
        self.last_frame_id = None
        self.last_advice = None
        self._state_history = []
        for ev in prefix:
            res, next_frame_id = self.reducer.reduce(
                self.state,
                ev,
                seen_dedup_keys=self.seen_dedup_keys,
                last_frame_id=self.last_frame_id,
            )
            if not res.applied:
                raise RuntimeError(
                    f"Replay invariant violated while rebuilding prefix at {ev.event_id}: {res.reason}"
                )
            self.seen_dedup_keys.add((ev.run_id, ev.dedup_key))
            self.state = res.state
            self.last_frame_id = next_frame_id
            if isinstance(ev, AdviceShown):
                self.last_advice = ev.advice
            elif isinstance(ev, RunRestarted):
                self.last_advice = None
                if not ev.keep_config:
                    self.config = {}
            self.events.append(ev)
            self._state_history.append((ev, res.state))
        return self.state

    def undo(self) -> RunState:
        """Undo the last applied event by replaying the remaining event prefix."""
        if not self.events:
            return self.state
        return self._rebuild_from_prefix(self.events[:-1])

    def rollback_to(self, revision: int) -> RunState:
        """Roll back to an earlier revision in the current run by replaying the exact prefix."""
        if type(revision) is not int or revision < 0:
            raise ValueError("revision must be a non-negative int")
        current_run_id = self.state.run_id
        # Find the latest point in history matching (current_run_id, revision)
        for idx in range(len(self._state_history) - 1, -1, -1):
            _, hist_state = self._state_history[idx]
            if hist_state.run_id == current_run_id and hist_state.revision == revision:
                return self._rebuild_from_prefix(self.events[: idx + 1])
        if (
            self.initial_state.run_id == current_run_id
            and self.initial_state.revision == revision
        ):
            return self._rebuild_from_prefix([])
        raise ValueError(
            f"revision {revision} not found in history for run_id={current_run_id!r}"
        )

    def active_inventory(self) -> tuple[ItemInstance, ...]:
        return active_inventory(self.state)

    def stashed_inventory(self) -> tuple[ItemInstance, ...]:
        return stashed_inventory(self.state)
