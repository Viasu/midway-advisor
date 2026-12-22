from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

from midway.domain import Advice, ItemInstance, Offer, PendingCheck, RunState

VALID_SOURCES = frozenset({"vision", "manual", "replay"})


@dataclass(frozen=True, kw_only=True)
class RunEvent:
    event_id: str
    run_id: str
    dedup_key: str
    frame_id: int | None = None
    shop_revision: int | None = None
    timestamp_ms: int = 0
    source: str = "manual"

    def __post_init__(self) -> None:
        if not isinstance(self.event_id, str) or not self.event_id:
            raise ValueError("event_id must be a non-empty string")
        if not isinstance(self.run_id, str) or not self.run_id:
            raise ValueError("run_id must be a non-empty string")
        if not isinstance(self.dedup_key, str) or not self.dedup_key:
            raise ValueError("dedup_key must be a non-empty string")
        if self.source not in VALID_SOURCES:
            raise ValueError(f"invalid event source: {self.source!r}")
        if self.frame_id is not None and (type(self.frame_id) is not int or self.frame_id < 0):
            raise ValueError("frame_id must be None or non-negative int")
        if self.shop_revision is not None and (
            type(self.shop_revision) is not int or self.shop_revision < 0
        ):
            raise ValueError("shop_revision must be None or non-negative int")

    @property
    def event_type(self) -> str:
        return type(self).__name__


@dataclass(frozen=True)
class HeroHovered(RunEvent):
    hero: str | None


@dataclass(frozen=True)
class HeroLocked(RunEvent):
    hero: str
    team: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        super().__post_init__()
        if not isinstance(self.hero, str) or not self.hero.strip():
            raise ValueError("hero must be a non-empty string")
        object.__setattr__(self, "team", tuple(self.team))


@dataclass(frozen=True)
class RoomChanged(RunEvent):
    room: int
    scene: str
    difficulty: int | None = None
    phase: str | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        if type(self.room) is not int or self.room < 0:
            raise ValueError("room must be a non-negative int")
        if self.difficulty is not None and (type(self.difficulty) is not int or self.difficulty < 0):
            raise ValueError("difficulty must be None or non-negative int")


@dataclass(frozen=True)
class GoldUpdated(RunEvent):
    gold: int | None

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.gold is not None and (type(self.gold) is not int or self.gold < 0):
            raise ValueError("gold must be None or non-negative int")


@dataclass(frozen=True)
class LivesUpdated(RunEvent):
    lives: int | None
    cap: int | None = None
    life_price: int | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        for name, val in (("lives", self.lives), ("cap", self.cap), ("life_price", self.life_price)):
            if val is not None and (type(val) is not int or val < 0):
                raise ValueError(f"{name} must be None or non-negative int")


@dataclass(frozen=True)
class OfferSeen(RunEvent):
    offers: tuple[Offer, ...]
    refresh_cost: int | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        object.__setattr__(self, "offers", tuple(self.offers))
        if self.refresh_cost is not None and (
            type(self.refresh_cost) is not int or self.refresh_cost < 0
        ):
            raise ValueError("refresh_cost must be None or non-negative int")


@dataclass(frozen=True)
class OfferDisappeared(RunEvent):
    slot_id: str
    entity_id: str


@dataclass(frozen=True)
class OfferPinned(RunEvent):
    slot_id: str
    pinned: bool


@dataclass(frozen=True)
class ShopRefreshed(RunEvent):
    new_offers: tuple[Offer, ...]
    paid_cost: int | None = None
    refresh_cost: int | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        object.__setattr__(self, "new_offers", tuple(self.new_offers))
        for name, val in (("paid_cost", self.paid_cost), ("refresh_cost", self.refresh_cost)):
            if val is not None and (type(val) is not int or val < 0):
                raise ValueError(f"{name} must be None or non-negative int")


@dataclass(frozen=True)
class AdviceShown(RunEvent):
    advice: Advice


@dataclass(frozen=True)
class ItemBought(RunEvent):
    uid: str
    entity_id: str
    slot_id: str | None = None
    paid_price: int | None = None
    location: str = "main"
    slot: int | None = None
    evidence: str = "manual"
    expected_gold_after: int | None = None
    socket_capacity: int = 0
    augments: tuple = ()
    negative_effects: tuple = ()

    def __post_init__(self) -> None:
        super().__post_init__()
        if not isinstance(self.uid, str) or not self.uid:
            raise ValueError("uid must be a non-empty string")
        if not isinstance(self.entity_id, str) or not self.entity_id:
            raise ValueError("entity_id must be a non-empty string")
        if self.paid_price is not None and (type(self.paid_price) is not int or self.paid_price < 0):
            raise ValueError("paid_price must be None or non-negative int")
        if self.expected_gold_after is not None and (
            type(self.expected_gold_after) is not int or self.expected_gold_after < 0
        ):
            raise ValueError("expected_gold_after must be None or non-negative int")
        object.__setattr__(self, "augments", tuple(self.augments))
        object.__setattr__(self, "negative_effects", tuple(self.negative_effects))


@dataclass(frozen=True)
class ItemEquipped(RunEvent):
    uid: str
    location: str
    slot: int | None = None


@dataclass(frozen=True)
class ItemStashed(RunEvent):
    uid: str
    due_room: int

    def __post_init__(self) -> None:
        super().__post_init__()
        if type(self.due_room) is not int or self.due_room < 0:
            raise ValueError("due_room must be a non-negative int")


@dataclass(frozen=True)
class ItemReturned(RunEvent):
    uid: str
    location: str = "main"
    slot: int | None = None


@dataclass(frozen=True)
class CurseApplied(RunEvent):
    effect_id: str
    target_uid: str | None = None


@dataclass(frozen=True)
class CurseCleansed(RunEvent):
    effect_id: str
    target_uid: str | None = None


@dataclass(frozen=True)
class FrogUsed(RunEvent):
    target_uid: str | None = None


@dataclass(frozen=True)
class ManualOverride(RunEvent):
    fields: dict[str, Any]

    def __post_init__(self) -> None:
        super().__post_init__()
        if not isinstance(self.fields, Mapping):
            raise ValueError("fields must be a mapping")
        object.__setattr__(self, "fields", dict(self.fields))


@dataclass(frozen=True)
class RunRestarted(RunEvent):
    new_run_id: str
    keep_config: bool = True

    def __post_init__(self) -> None:
        super().__post_init__()
        if not isinstance(self.new_run_id, str) or not self.new_run_id.strip():
            raise ValueError("new_run_id must be a non-empty string")


EVENT_TYPES: dict[str, type[RunEvent]] = {
    cls.__name__: cls
    for cls in (
        HeroHovered,
        HeroLocked,
        RoomChanged,
        GoldUpdated,
        LivesUpdated,
        OfferSeen,
        OfferDisappeared,
        OfferPinned,
        ShopRefreshed,
        AdviceShown,
        ItemBought,
        ItemEquipped,
        ItemStashed,
        ItemReturned,
        CurseApplied,
        CurseCleansed,
        FrogUsed,
        ManualOverride,
        RunRestarted,
    )
}


def _offer_from_dict(data: Mapping[str, Any]) -> Offer:
    return Offer(
        shop_revision=data["shop_revision"],
        slot_id=data["slot_id"],
        entity_id=data["entity_id"],
        price=data.get("price"),
        source=data.get("source", "manual"),
        augments=tuple(data.get("augments", ())),
        pinned=data.get("pinned"),
        actions=tuple(data.get("actions", ("buy",))),
        already_discounted=bool(data.get("already_discounted", False)),
    )


def _advice_from_dict(data: Mapping[str, Any]) -> Advice:
    return Advice(
        run_id=data["run_id"],
        revision=data["revision"],
        shop_revision=data["shop_revision"],
        scene=data["scene"],
        action=data["action"],
        target_id=data.get("target_id"),
        cost=data.get("cost"),
        balance=data.get("balance"),
        reason=data["reason"],
        expires_ms=data["expires_ms"],
        evidence_ids=tuple(data.get("evidence_ids", ())),
        alternatives=tuple(data.get("alternatives", ())),
    )


def _item_from_dict(data: Mapping[str, Any]) -> ItemInstance:
    return ItemInstance(
        uid=data["uid"],
        entity_id=data["entity_id"],
        location=data.get("location", "main"),
        slot=data.get("slot"),
        socket_capacity=data.get("socket_capacity", 0),
        augments=tuple(data.get("augments", ())),
        negative_effects=tuple(data.get("negative_effects", ())),
        due_room=data.get("due_room"),
    )


def _pending_from_dict(data: Mapping[str, Any]) -> PendingCheck:
    return PendingCheck(
        kind=data["kind"],
        description=data["description"],
        target_uid=data.get("target_uid"),
        due_room=data.get("due_room"),
        slot_id=data.get("slot_id"),
    )


def state_to_dict(state: RunState) -> dict[str, Any]:
    return asdict(state)


def state_from_dict(data: Mapping[str, Any]) -> RunState:
    pending_raw = data.get("pending", ())
    pending = tuple(
        _pending_from_dict(p) if isinstance(p, Mapping) and "kind" in p and "description" in p else p
        for p in pending_raw
    )
    return RunState(
        run_id=data["run_id"],
        revision=data["revision"],
        snapshot_id=data["snapshot_id"],
        shop_revision=data["shop_revision"],
        hero=data["hero"],
        team=tuple(data.get("team", ())),
        difficulty=data["difficulty"],
        room=data["room"],
        phase=data["phase"],
        gold=data.get("gold"),
        inventory=tuple(_item_from_dict(i) for i in data.get("inventory", ())),
        offers=tuple(_offer_from_dict(o) for o in data.get("offers", ())),
        depth=data.get("depth"),
        route=data.get("route"),
        lives=data.get("lives"),
        cap=data.get("cap"),
        effects=tuple(data.get("effects", ())),
        pending=pending,
        scene=data.get("scene", "hero"),
        hover_hero=data.get("hover_hero"),
        frog_used=bool(data.get("frog_used", False)),
        has_book=bool(data.get("has_book", False)),
        life_price=data.get("life_price"),
        refresh_cost=data.get("refresh_cost"),
    )


def event_to_dict(event: RunEvent) -> dict[str, Any]:
    data = asdict(event)
    data["event_type"] = event.event_type
    return data


def event_from_dict(payload: Mapping[str, Any]) -> RunEvent:
    event_type = payload.get("event_type")
    if event_type not in EVENT_TYPES:
        raise ValueError(f"unknown event_type: {event_type!r}")
    cls = EVENT_TYPES[event_type]
    kwargs = dict(payload)
    kwargs.pop("event_type", None)
    if cls is OfferSeen:
        kwargs["offers"] = tuple(_offer_from_dict(o) for o in kwargs.get("offers", ()))
    elif cls is ShopRefreshed:
        kwargs["new_offers"] = tuple(_offer_from_dict(o) for o in kwargs.get("new_offers", ()))
    elif cls is AdviceShown:
        kwargs["advice"] = _advice_from_dict(kwargs["advice"])
    elif cls is HeroLocked:
        kwargs["team"] = tuple(kwargs.get("team", ()))
    elif cls is ItemBought:
        kwargs["augments"] = tuple(kwargs.get("augments", ()))
        kwargs["negative_effects"] = tuple(kwargs.get("negative_effects", ()))
    elif cls is ManualOverride:
        fields = dict(kwargs.get("fields", {}))
        if "inventory" in fields and isinstance(fields["inventory"], list):
            fields["inventory"] = tuple(
                _item_from_dict(i) if isinstance(i, Mapping) else i for i in fields["inventory"]
            )
        if "offers" in fields and isinstance(fields["offers"], list):
            fields["offers"] = tuple(
                _offer_from_dict(o) if isinstance(o, Mapping) else o for o in fields["offers"]
            )
        if "pending" in fields and isinstance(fields["pending"], list):
            fields["pending"] = tuple(
                _pending_from_dict(p) if isinstance(p, Mapping) and "kind" in p else p
                for p in fields["pending"]
            )
        kwargs["fields"] = fields
    return cls(**kwargs)
