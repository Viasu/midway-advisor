"""Conservative recognition boundary for future pixel detectors and offline replay.

Detectors supply anchor matches, slot rectangles and typed field candidates.
No pixel classifier or OCR is provided here; thresholds are initial configuration,
not measured game accuracy. Accepted observations describe visible facts only.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite

from midway.domain import Observation
from .manifest import BBox, NON_NEGATIVE_INT_FIELDS, VALID_SCENES

SCENE_FIELDS = {
    "hero": {"hero_hover", "hero_locked", "team"},
    "opening": {"hero_hover", "hero_locked", "team"},
    "shop": {"hero_locked", "life_at_cap"},
    "reward": {"npc_name", "reward_1", "reward_2", "reward_3"},
    "npc": {"npc_name", "npc_option_1", "npc_option_2", "price"},
}

@dataclass(frozen=True)
class AnchorMatch:
    scene: str
    layout_id: str
    anchor_id: str
    bbox: BBox
    score: float


@dataclass(frozen=True)
class SlotRegion:
    slot_id: str
    bbox: BBox


@dataclass(frozen=True)
class FieldCandidate:
    field: str
    value: object
    bbox: BBox
    score: float
    method: str


@dataclass(frozen=True)
class DetectedFrame:
    stream_id: str
    frame_id: int
    width: int
    height: int
    anchors: tuple[AnchorMatch, ...] = ()
    slots: tuple[SlotRegion, ...] = ()
    candidates: tuple[FieldCandidate, ...] = ()


@dataclass(frozen=True)
class RecognitionResult:
    stream_id: str
    frame_id: int
    scene: str
    layout_id: str | None
    observations: tuple[Observation, ...]
    pending: tuple[Observation, ...]
    rejected: tuple[str, ...]
    hide_overlay: bool


def _inside(inner: BBox, outer: BBox) -> bool:
    return (inner.x >= outer.x and inner.y >= outer.y
            and inner.x + inner.width <= outer.x + outer.width
            and inner.y + inner.height <= outer.y + outer.height)


def _overlap(a: BBox, b: BBox) -> bool:
    return (a.x < b.x + b.width and b.x < a.x + a.width
            and a.y < b.y + b.height and b.y < a.y + a.height)


def _valid_score(value: float, threshold: float) -> bool:
    return (type(value) in (int, float) and isfinite(value)
            and threshold <= value <= 1)


def _valid_value(field: str, value: object) -> bool:
    if field in NON_NEGATIVE_INT_FIELDS or field in {"price", "socket_capacity"}:
        return type(value) is int and value >= 0
    if field in {"hero_hover", "hero_locked", "entity_id", "npc_name", "reward_1", "reward_2", "reward_3",
                 "npc_option_1", "npc_option_2"}:
        return isinstance(value, str) and bool(value.strip())
    if field in {"pinned", "life_at_cap"}:
        return type(value) is bool
    if field in {"team", "augments"}:
        return (isinstance(value, tuple)
                and all(isinstance(item, str) and item.strip() for item in value))
    return False


class RecognitionGate:
    """Accept two consecutive distinct frame results within one stream/layout.

    Frame IDs must be increasing, consecutive sample ordinals. Reset the gate
    when seeking or changing capture source. Unverified and occluded fields are
    absent from the output, so callers must not carry their previous values.
    Slot regions are detected per frame and may contain any number of offers.
    Offer observations use ``offer.<slot_id>.<field>``; inventory observations
    use ``inventory.<main|backpack>.<slot_id>.<field>``. Shop column headers
    and displayed group totals use ``shop_group.<slot_id>.<field>`` as evidence.
    Geometry and slot IDs
    must stay stable across the pair before a field can be accepted.
    """

    def __init__(self, *, anchor_threshold: float = .90, field_threshold: float = .95):
        for threshold in (anchor_threshold, field_threshold):
            if not _valid_score(threshold, 0) or threshold == 0:
                raise ValueError("识别置信度阈值必须在 (0, 1] 范围内")
        self.anchor_threshold = anchor_threshold
        self.field_threshold = field_threshold
        self.reset()

    def reset(self) -> None:
        self._previous: DetectedFrame | None = None
        self._layout: tuple[str, str] | None = None
        self._fields: dict[str, Observation] = {}
        self._regions: dict[str, BBox] = {}

    def _scene(self, frame: DetectedFrame, bounds: BBox) -> tuple[str, str] | None:
        groups = defaultdict(list)
        for anchor in frame.anchors:
            if (anchor.scene in VALID_SCENES - {"unknown"} and anchor.layout_id
                    and anchor.anchor_id and _inside(anchor.bbox, bounds)
                    and _valid_score(anchor.score, self.anchor_threshold)):
                groups[(anchor.scene, anchor.layout_id)].append(anchor)
        qualified = [key for key, anchors in groups.items()
                     if any(a.anchor_id != b.anchor_id and not _overlap(a.bbox, b.bbox)
                            for index, a in enumerate(anchors) for b in anchors[index + 1:])]
        return qualified[0] if len(qualified) == 1 else None

    def _candidates(self, frame: DetectedFrame, layout: tuple[str, str],
                    bounds: BBox) -> tuple[dict[str, Observation], dict[str, BBox], tuple[str, ...]]:
        scene, layout_id = layout
        slots: dict[str, BBox] = {}
        invalid_slots: set[str] = set()
        for region in frame.slots:
            if not region.slot_id or not _inside(region.bbox, bounds):
                invalid_slots.add(region.slot_id)
                continue
            for existing, bbox in slots.items():
                if _overlap(region.bbox, bbox):
                    invalid_slots.update((existing, region.slot_id))
            if region.slot_id in slots:
                invalid_slots.add(region.slot_id)
            slots[region.slot_id] = region.bbox
        regions = {slot: bbox for slot, bbox in slots.items() if slot not in invalid_slots}
        candidates = defaultdict(list)
        rejected = set()
        for candidate in frame.candidates:
            parts = candidate.field.split(".")
            field = parts[-1]
            valid = _inside(candidate.bbox, bounds) and _valid_value(field, candidate.value)
            if len(parts) == 1:
                valid = valid and (field in NON_NEGATIVE_INT_FIELDS or field in SCENE_FIELDS.get(scene, ()))
            else:
                valid = valid and ((len(parts) == 3 and parts[0] == "offer" and scene == "shop"
                                    and field in {"entity_id", "price", "pinned", "augments"})
                                   or (len(parts) == 3 and parts[0] == "shop_group" and scene == "shop"
                                       and field in {"entity_id", "price"})
                                   or (len(parts) == 4 and parts[:2] in (["inventory", "main"], ["inventory", "backpack"])
                                       and field in {"entity_id", "socket_capacity", "augments"}))
                region = regions.get(".".join(parts[:-1]))
                valid = valid and region is not None and _inside(candidate.bbox, region)
            if valid and candidate.method and _valid_score(candidate.score, self.field_threshold):
                candidates[candidate.field].append(candidate)
            else:
                rejected.add(candidate.field)
        result = {}
        for name, matches in candidates.items():
            # Conflicting icon and OCR results are rejected, even if one is stronger.
            if any(match.value != matches[0].value for match in matches[1:]):
                rejected.add(name)
                continue
            if name in rejected:
                continue
            match = max(matches, key=lambda item: item.score)
            box = match.bbox
            result[name] = Observation(frame.frame_id, scene, name, match.value,
                                       (box.x, box.y, box.width, box.height), match.score,
                                       "vision", layout_id)
        return result, regions, tuple(sorted(rejected))

    def submit(self, frame: DetectedFrame, *, single_frame: bool = False) -> RecognitionResult:
        if not frame.stream_id or type(frame.frame_id) is not int or frame.frame_id < 0:
            raise ValueError("必须提供有效的流和帧编号")
        bounds = BBox(0, 0, frame.width, frame.height)
        previous = self._previous
        if previous and frame.stream_id == previous.stream_id and frame.frame_id <= previous.frame_id:
            return RecognitionResult(frame.stream_id, frame.frame_id, "unknown", None, (), (),
                                     ("stale_frame",), True)
        layout = self._scene(frame, bounds)
        consecutive = (previous is not None and frame.stream_id == previous.stream_id
                       and frame.frame_id == previous.frame_id + 1
                       and (frame.width, frame.height) == (previous.width, previous.height)
                       and layout == self._layout)
        result, regions, rejected = self._candidates(frame, layout, bounds) if layout else ({}, {}, ("scene_or_anchors",))
        accepted = []
        pending = []
        for name, observation in result.items():
            old = self._fields.get(name) if consecutive else None
            slot = name.rsplit(".", 1)[0]
            if (not single_frame and old is not None and old.value == observation.value
                    and old.bbox == observation.bbox and self._regions.get(slot) == regions.get(slot)):
                accepted.append(observation)
            else:
                pending.append(observation)
        self._previous = frame
        self._layout = layout
        self._fields = {} if single_frame else result
        self._regions = regions
        scene, layout_id = layout or ("unknown", None)
        # A single screenshot is review-only; combat, summary and unknown hide immediately.
        hide = single_frame or not consecutive or scene in {"unknown", "combat", "summary"}
        return RecognitionResult(frame.stream_id, frame.frame_id, scene, layout_id, tuple(accepted),
                                 tuple(pending), rejected, hide)
