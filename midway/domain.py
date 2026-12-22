from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Offer:
    shop_revision: int
    slot_id: str
    entity_id: str
    price: int | None
    source: str = "manual"
    augments: tuple = ()
    pinned: bool | None = None
    actions: tuple = ("buy",)
    already_discounted: bool = False


@dataclass(frozen=True)
class ItemInstance:
    uid: str
    entity_id: str
    location: str = "main"
    slot: int | None = None
    socket_capacity: int = 0
    augments: tuple = ()
    negative_effects: tuple = ()
    due_room: int | None = None


@dataclass(frozen=True)
class PendingCheck:
    kind: str
    description: str
    target_uid: str | None = None
    due_room: int | None = None
    slot_id: str | None = None


@dataclass(frozen=True)
class Observation:
    frame_id: int
    scene: str
    field: str
    value: Any = None
    bbox: tuple[int, int, int, int] | None = None
    score: float | None = None
    source: str = "vision"
    layout_id: str | None = None


@dataclass(frozen=True)
class RunState:
    run_id: str
    revision: int
    snapshot_id: str
    shop_revision: int
    hero: str
    team: tuple[str, ...]
    difficulty: int
    room: int
    phase: str
    gold: int | None
    inventory: tuple[ItemInstance, ...]
    offers: tuple[Offer, ...]
    depth: int | None = None
    route: str | None = None
    lives: int | None = None
    cap: int | None = None
    effects: tuple = ()
    pending: tuple = ()
    scene: str = "hero"
    hover_hero: str | None = None
    frog_used: bool = False
    has_book: bool = False
    life_price: int | None = None
    refresh_cost: int | None = None


@dataclass(frozen=True)
class Advice:
    run_id: str
    revision: int
    shop_revision: int
    scene: str
    action: str
    target_id: str | None
    cost: int | None
    balance: int | None
    reason: str
    expires_ms: int
    evidence_ids: tuple = ()
    alternatives: tuple = ()
