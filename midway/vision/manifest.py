"""Vision sample manifest, JSONL annotation schema, validation, and run-level splitter."""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import tempfile
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath, PureWindowsPath

MANIFEST_SCHEMA_VERSION = 1

VALID_SCENES: frozenset[str] = frozenset(
    {"hero", "opening", "shop", "reward", "npc", "combat", "summary", "unknown"}
)

VALID_SOURCE_TYPES: frozenset[str] = frozenset({"screenshot", "video"})

VALID_SPLITS: frozenset[str] = frozenset({"train", "val", "test"})

REQUIRED_SCENARIOS: frozenset[str] = frozenset(
    {
        "hero_hover",
        "hero_lock",
        "r0_opening",
        "shop_normal",
        "shop_extended",
        "pin_before_after",
        "refresh_before_after",
        "buy_before_after",
        "stash_return",
        "augment_socket",
        "r13_prep",
        "endgame_regular",
        "endgame_hidden",
        "negative_occlusion",
    }
)

NON_NEGATIVE_INT_FIELDS: frozenset[str] = frozenset(
    {"gold", "room", "life_price", "refresh_cost", "lives", "cap", "difficulty", "free_slots"}
)

_UNAPPROVED_PERMISSIONS: frozenset[str] = frozenset(
    {"none", "null", "unknown", "missing", "unverified", "pending", "denied", "n/a"}
)

_BBOX_KEYS: frozenset[str] = frozenset({"x", "y", "width", "height"})


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_strict_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _require_non_empty_str(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} 必须为非空字符串，收到：{value!r}")
    return value


def _validate_media_path(value: object) -> str:
    path_str = _require_non_empty_str(value, "media_path")
    if "\x00" in path_str:
        raise ValueError("media_path 不能包含空字符")
    if path_str.startswith(("/", "\\")):
        raise ValueError(f"media_path 必须为相对路径，不能以路径分隔符开头：{path_str!r}")
    win_path = PureWindowsPath(path_str)
    posix_path = PurePosixPath(path_str)
    if win_path.is_absolute() or posix_path.is_absolute() or win_path.drive:
        raise ValueError(f"media_path 必须为相对路径，不能包含盘符或根路径：{path_str!r}")
    normalized_parts = path_str.replace("\\", "/").split("/")
    if ".." in normalized_parts or ".." in win_path.parts or ".." in posix_path.parts:
        raise ValueError(f"media_path 禁止包含上级目录跳转 '..'：{path_str!r}")
    return path_str


def _validate_non_negative_int(value: object, field_name: str) -> int:
    if not _is_strict_int(value) or value < 0:
        raise ValueError(f"{field_name} 必须为非负整数，收到：{value!r}")
    return value


def _validate_positive_int(value: object, field_name: str) -> int:
    if not _is_strict_int(value) or value <= 0:
        raise ValueError(f"{field_name} 必须为正整数，收到：{value!r}")
    return value


def _atomic_write_text(path: Path | str, content: str) -> Path:
    """Atomically write UTF-8 text via a sibling temporary file and os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(content)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return target


@dataclass(frozen=True)
class BBox:
    """Axis-aligned pixel bounding box with non-negative origin and positive size."""

    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        _validate_non_negative_int(self.x, "BBox.x")
        _validate_non_negative_int(self.y, "BBox.y")
        _validate_positive_int(self.width, "BBox.width")
        _validate_positive_int(self.height, "BBox.height")

    def to_dict(self) -> dict[str, int]:
        return {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
        }

    @classmethod
    def from_dict(cls, data: object) -> BBox:
        if not isinstance(data, dict):
            raise ValueError(f"BBox 必须为字典对象，收到：{type(data).__name__}")
        missing = _BBOX_KEYS - data.keys()
        if missing:
            raise ValueError(f"BBox 缺少必填字段：{sorted(missing)}")
        extra = data.keys() - _BBOX_KEYS
        if extra:
            raise ValueError(f"BBox 包含未识别字段：{sorted(extra)}")
        return cls(
            x=data["x"],
            y=data["y"],
            width=data["width"],
            height=data["height"],
        )


@dataclass(frozen=True)
class ManifestEntry:
    """Metadata entry describing one screenshot or video clip in the vision dataset."""

    clip_id: str
    run_id: str
    patch: str
    language: str
    width: int
    height: int
    dpi_scale: float
    source_type: str
    media_path: str
    frame_ids: tuple[int, ...]
    annotation_permission: str
    redacted: bool
    source_hash: str | None = None
    scenarios: tuple[str, ...] = ()
    split: str | None = None
    notes: str = ""

    def __post_init__(self) -> None:
        _require_non_empty_str(self.clip_id, "clip_id")
        _require_non_empty_str(self.run_id, "run_id")
        _require_non_empty_str(self.patch, "patch")
        _require_non_empty_str(self.language, "language")
        _validate_positive_int(self.width, "width")
        _validate_positive_int(self.height, "height")

        if not _is_strict_number(self.dpi_scale) or not math.isfinite(self.dpi_scale) or self.dpi_scale <= 0:
            raise ValueError(f"dpi_scale 必须为有限正数，收到：{self.dpi_scale!r}")
        object.__setattr__(self, "dpi_scale", float(self.dpi_scale))

        if not isinstance(self.source_type, str) or self.source_type not in VALID_SOURCE_TYPES:
            raise ValueError(
                f"source_type 必须为 {sorted(VALID_SOURCE_TYPES)} 之一，收到：{self.source_type!r}"
            )

        _validate_media_path(self.media_path)

        if not isinstance(self.frame_ids, tuple) or len(self.frame_ids) == 0:
            raise ValueError("frame_ids 必须为非空整数元组")
        prev: int | None = None
        for idx, fid in enumerate(self.frame_ids):
            _validate_non_negative_int(fid, f"frame_ids[{idx}]")
            if prev is not None and fid <= prev:
                raise ValueError(f"frame_ids 必须严格递增且无重复，收到：{self.frame_ids!r}")
            prev = fid

        _require_non_empty_str(self.annotation_permission, "annotation_permission")

        if not isinstance(self.redacted, bool):
            raise ValueError(f"redacted 必须为布尔值，收到：{self.redacted!r}")

        if self.source_hash is not None:
            _require_non_empty_str(self.source_hash, "source_hash")

        if not isinstance(self.scenarios, tuple):
            raise ValueError("scenarios 必须为字符串元组")
        seen_scenarios: set[str] = set()
        for idx, scenario in enumerate(self.scenarios):
            _require_non_empty_str(scenario, f"scenarios[{idx}]")
            if scenario in seen_scenarios:
                raise ValueError(f"scenarios 包含重复项：{scenario!r}")
            seen_scenarios.add(scenario)

        if self.split is not None:
            if not isinstance(self.split, str) or self.split not in VALID_SPLITS:
                raise ValueError(
                    f"split 必须为 None 或 {sorted(VALID_SPLITS)} 之一，收到：{self.split!r}"
                )

        if not isinstance(self.notes, str):
            raise ValueError(f"notes 必须为字符串，收到：{self.notes!r}")

    def to_dict(self) -> dict[str, object]:
        return {
            "clip_id": self.clip_id,
            "run_id": self.run_id,
            "patch": self.patch,
            "language": self.language,
            "width": self.width,
            "height": self.height,
            "dpi_scale": self.dpi_scale,
            "source_type": self.source_type,
            "media_path": self.media_path,
            "frame_ids": list(self.frame_ids),
            "annotation_permission": self.annotation_permission,
            "redacted": self.redacted,
            "source_hash": self.source_hash,
            "scenarios": list(self.scenarios),
            "split": self.split,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: object) -> ManifestEntry:
        if not isinstance(data, dict):
            raise ValueError(f"ManifestEntry 必须为字典对象，收到：{type(data).__name__}")
        required = (
            "clip_id",
            "run_id",
            "patch",
            "language",
            "width",
            "height",
            "dpi_scale",
            "source_type",
            "media_path",
            "frame_ids",
            "annotation_permission",
            "redacted",
        )
        missing = [key for key in required if key not in data]
        if missing:
            raise ValueError(f"ManifestEntry 缺少必填字段：{missing}")

        raw_frames = data["frame_ids"]
        if not isinstance(raw_frames, (list, tuple)):
            raise ValueError(f"frame_ids 必须为列表或元组，收到：{type(raw_frames).__name__}")
        frame_ids = tuple(raw_frames)

        raw_scenarios = data.get("scenarios", [])
        if not isinstance(raw_scenarios, (list, tuple)):
            raise ValueError(f"scenarios 必须为列表或元组，收到：{type(raw_scenarios).__name__}")
        scenarios = tuple(raw_scenarios)

        return cls(
            clip_id=data["clip_id"],
            run_id=data["run_id"],
            patch=data["patch"],
            language=data["language"],
            width=data["width"],
            height=data["height"],
            dpi_scale=data["dpi_scale"],
            source_type=data["source_type"],
            media_path=data["media_path"],
            frame_ids=frame_ids,
            annotation_permission=data["annotation_permission"],
            redacted=data["redacted"],
            source_hash=data.get("source_hash"),
            scenarios=scenarios,
            split=data.get("split"),
            notes=data.get("notes", ""),
        )


@dataclass(frozen=True)
class AnnotationRecord:
    """Ground-truth annotation for one (clip_id, frame_id) sample."""

    clip_id: str
    frame_id: int
    scene: str
    visible_fields: dict[str, object]
    bboxes: dict[str, BBox]
    entities: tuple[dict[str, object], ...]
    expected_event: dict[str, object] | None = None
    negative_example: bool = False

    def __post_init__(self) -> None:
        _require_non_empty_str(self.clip_id, "clip_id")
        _validate_non_negative_int(self.frame_id, "frame_id")

        if not isinstance(self.scene, str) or self.scene not in VALID_SCENES:
            raise ValueError(f"scene 必须为 {sorted(VALID_SCENES)} 之一，收到：{self.scene!r}")

        if not isinstance(self.visible_fields, dict):
            raise ValueError(f"visible_fields 必须为字典，收到：{type(self.visible_fields).__name__}")
        for key, value in self.visible_fields.items():
            _require_non_empty_str(key, "visible_fields key")
            if key in NON_NEGATIVE_INT_FIELDS and value is not None:
                _validate_non_negative_int(value, f"visible_fields[{key!r}]")

        if not isinstance(self.bboxes, dict):
            raise ValueError(f"bboxes 必须为字典，收到：{type(self.bboxes).__name__}")
        for key, bbox in self.bboxes.items():
            _require_non_empty_str(key, "bboxes key")
            if not isinstance(bbox, BBox):
                raise ValueError(f"bboxes[{key!r}] 必须为 BBox 实例，收到：{type(bbox).__name__}")

        if not isinstance(self.entities, tuple):
            raise ValueError(f"entities 必须为元组，收到：{type(self.entities).__name__}")
        for idx, entity in enumerate(self.entities):
            if not isinstance(entity, dict):
                raise ValueError(f"entities[{idx}] 必须为字典，收到：{type(entity).__name__}")
            for ekey, eval_ in entity.items():
                _require_non_empty_str(ekey, f"entities[{idx}] key")
                if ekey == "price" and eval_ is not None:
                    _validate_non_negative_int(eval_, f"entities[{idx}]['price']")

        if self.expected_event is not None:
            if not isinstance(self.expected_event, dict):
                raise ValueError(
                    f"expected_event 必须为字典或 None，收到：{type(self.expected_event).__name__}"
                )
            for key in self.expected_event:
                _require_non_empty_str(key, "expected_event key")

        if not isinstance(self.negative_example, bool):
            raise ValueError(f"negative_example 必须为布尔值，收到：{self.negative_example!r}")

    def to_dict(self) -> dict[str, object]:
        return {
            "clip_id": self.clip_id,
            "frame_id": self.frame_id,
            "scene": self.scene,
            "visible_fields": dict(self.visible_fields),
            "bboxes": {name: bbox.to_dict() for name, bbox in self.bboxes.items()},
            "entities": [dict(entity) for entity in self.entities],
            "expected_event": dict(self.expected_event) if self.expected_event is not None else None,
            "negative_example": self.negative_example,
        }

    @classmethod
    def from_dict(cls, data: object) -> AnnotationRecord:
        if not isinstance(data, dict):
            raise ValueError(f"AnnotationRecord 必须为字典对象，收到：{type(data).__name__}")
        required = ("clip_id", "frame_id", "scene", "visible_fields", "bboxes", "entities")
        missing = [key for key in required if key not in data]
        if missing:
            raise ValueError(f"AnnotationRecord 缺少必填字段：{missing}")

        raw_visible = data["visible_fields"]
        if not isinstance(raw_visible, dict):
            raise ValueError(f"visible_fields 必须为字典，收到：{type(raw_visible).__name__}")

        raw_bboxes = data["bboxes"]
        if not isinstance(raw_bboxes, dict):
            raise ValueError(f"bboxes 必须为字典，收到：{type(raw_bboxes).__name__}")
        bboxes: dict[str, BBox] = {}
        for name, raw_bbox in raw_bboxes.items():
            _require_non_empty_str(name, "bboxes key")
            bboxes[name] = raw_bbox if isinstance(raw_bbox, BBox) else BBox.from_dict(raw_bbox)

        raw_entities = data["entities"]
        if not isinstance(raw_entities, (list, tuple)):
            raise ValueError(f"entities 必须为列表或元组，收到：{type(raw_entities).__name__}")
        entities = tuple(
            dict(item) if isinstance(item, dict) else item  # validated in __post_init__
            for item in raw_entities
        )

        raw_event = data.get("expected_event")
        expected_event = dict(raw_event) if isinstance(raw_event, dict) else raw_event

        return cls(
            clip_id=data["clip_id"],
            frame_id=data["frame_id"],
            scene=data["scene"],
            visible_fields=dict(raw_visible),
            bboxes=bboxes,
            entities=entities,
            expected_event=expected_event,
            negative_example=data.get("negative_example", False),
        )


def _check_unique_clip_ids(entries: Sequence[ManifestEntry]) -> None:
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, ManifestEntry):
            raise ValueError(f"样本清单项必须为 ManifestEntry，收到：{type(entry).__name__}")
        if entry.clip_id in seen:
            raise ValueError(f"样本清单存在重复的 clip_id：{entry.clip_id!r}")
        seen.add(entry.clip_id)


def load_manifest(path: Path | str) -> tuple[ManifestEntry, ...]:
    """Load and validate a vision sample manifest JSON file."""
    target = Path(path)
    raw_text = target.read_text(encoding="utf-8")
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"样本清单 JSON 解析失败：{exc.msg}") from exc

    if isinstance(payload, list):
        raw_entries = payload
    elif isinstance(payload, dict) and isinstance(payload.get("entries"), list):
        raw_entries = payload["entries"]
    else:
        raise ValueError("样本清单顶层必须为列表或包含 'entries' 列表的对象")

    entries: list[ManifestEntry] = []
    for idx, item in enumerate(raw_entries):
        try:
            entries.append(ManifestEntry.from_dict(item))
        except ValueError as exc:
            raise ValueError(f"样本清单第 {idx} 项校验失败：{exc}") from exc

    _check_unique_clip_ids(entries)
    return tuple(entries)


def save_manifest(entries: Sequence[ManifestEntry], path: Path | str) -> Path:
    """Validate and atomically save a vision sample manifest JSON file."""
    _check_unique_clip_ids(entries)
    payload = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "entries": [entry.to_dict() for entry in entries],
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return _atomic_write_text(path, text)


def load_annotations_jsonl(path: Path | str) -> tuple[AnnotationRecord, ...]:
    """Load and validate a JSONL annotation file, reporting 1-based line numbers on error."""
    target = Path(path)
    raw_text = target.read_text(encoding="utf-8")
    records: list[AnnotationRecord] = []
    for lineno, line in enumerate(raw_text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"标注文件第 {lineno} 行 JSON 解析失败：{exc.msg}") from exc
        if not isinstance(obj, dict):
            raise ValueError(f"标注文件第 {lineno} 行必须为 JSON 对象")
        try:
            records.append(AnnotationRecord.from_dict(obj))
        except ValueError as exc:
            raise ValueError(f"标注文件第 {lineno} 行校验失败：{exc}") from exc
    return tuple(records)


def save_annotations_jsonl(records: Sequence[AnnotationRecord], path: Path | str) -> Path:
    """Validate and atomically save annotation records as UTF-8 JSONL."""
    lines: list[str] = []
    for idx, record in enumerate(records):
        if not isinstance(record, AnnotationRecord):
            raise ValueError(f"标注第 {idx} 项必须为 AnnotationRecord，收到：{type(record).__name__}")
        lines.append(json.dumps(record.to_dict(), ensure_ascii=False))
    text = ("\n".join(lines) + "\n") if lines else ""
    return _atomic_write_text(path, text)


def validate_dataset(
    entries: Sequence[ManifestEntry],
    annotations: Sequence[AnnotationRecord],
) -> list[str]:
    """Cross-validate manifest entries and annotations, returning Chinese issue descriptions."""
    issues: list[str] = []

    clip_frames: dict[str, set[int]] = {}
    duplicate_clips: set[str] = set()
    run_splits: dict[str, set[str]] = {}
    hash_splits: dict[str, set[str]] = {}

    for entry in entries:
        if entry.clip_id in clip_frames:
            if entry.clip_id not in duplicate_clips:
                issues.append(f"样本清单存在重复的 clip_id={entry.clip_id!r}")
                duplicate_clips.add(entry.clip_id)
        else:
            clip_frames[entry.clip_id] = set(entry.frame_ids)

        if not entry.redacted:
            issues.append(
                f"隐私校验失败：样本 clip_id={entry.clip_id!r} 未脱敏（redacted=False），须避开姓名、聊天和账户信息"
            )

        perm = entry.annotation_permission.strip() if isinstance(entry.annotation_permission, str) else ""
        if not perm or perm.lower() in _UNAPPROVED_PERMISSIONS:
            issues.append(
                f"隐私校验失败：样本 clip_id={entry.clip_id!r} 缺少有效的标注权限声明（annotation_permission={entry.annotation_permission!r}）"
            )

        if entry.split is not None:
            run_splits.setdefault(entry.run_id, set()).add(entry.split)
            if entry.source_hash is not None and entry.source_hash.strip():
                hash_splits.setdefault(entry.source_hash, set()).add(entry.split)

    for run_id in sorted(run_splits):
        splits = sorted(run_splits[run_id])
        if len(splits) > 1:
            issues.append(
                f"划分泄漏：对局 run_id={run_id!r} 同时出现在多个划分中（{', '.join(splits)}），须按整局划分"
            )

    for source_hash in sorted(hash_splits):
        splits = sorted(hash_splits[source_hash])
        if len(splits) > 1:
            issues.append(
                f"重复样本泄漏：相同 source_hash={source_hash!r} 出现在多个划分中（{', '.join(splits)}），禁止同一截图跨集重复裁剪"
            )

    seen_keys: set[tuple[str, int]] = set()
    reported_dups: set[tuple[str, int]] = set()
    for record in annotations:
        key = (record.clip_id, record.frame_id)
        if record.clip_id not in clip_frames:
            issues.append(
                f"标注引用了清单中不存在的 clip_id={record.clip_id!r}（frame_id={record.frame_id}）"
            )
        elif record.frame_id not in clip_frames[record.clip_id]:
            issues.append(
                f"标注引用的帧号 (clip_id={record.clip_id!r}, frame_id={record.frame_id}) 未在清单 frame_ids 中声明"
            )

        if key in seen_keys:
            if key not in reported_dups:
                issues.append(
                    f"存在重复标注：(clip_id={record.clip_id!r}, frame_id={record.frame_id})"
                )
                reported_dups.add(key)
        else:
            seen_keys.add(key)

    return issues


def split_by_run(
    entries: Sequence[ManifestEntry],
    *,
    test_ratio: float = 0.2,
    val_ratio: float = 0.1,
    seed: int = 42,
) -> tuple[ManifestEntry, ...]:
    """Deterministically assign train/val/test splits at the run + source_hash group level."""
    if not _is_strict_number(test_ratio) or not math.isfinite(test_ratio) or test_ratio < 0 or test_ratio >= 1:
        raise ValueError(f"test_ratio 必须在 [0, 1) 范围内，收到：{test_ratio!r}")
    if not _is_strict_number(val_ratio) or not math.isfinite(val_ratio) or val_ratio < 0 or val_ratio >= 1:
        raise ValueError(f"val_ratio 必须在 [0, 1) 范围内，收到：{val_ratio!r}")
    if test_ratio + val_ratio >= 1.0:
        raise ValueError(f"test_ratio + val_ratio 必须小于 1.0，收到：{test_ratio + val_ratio!r}")

    _check_unique_clip_ids(entries)
    count = len(entries)
    if count == 0:
        return ()

    parent = list(range(count))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    run_first: dict[str, int] = {}
    hash_first: dict[str, int] = {}
    for idx, entry in enumerate(entries):
        if entry.run_id in run_first:
            union(idx, run_first[entry.run_id])
        else:
            run_first[entry.run_id] = idx

        if entry.source_hash is not None and entry.source_hash.strip():
            if entry.source_hash in hash_first:
                union(idx, hash_first[entry.source_hash])
            else:
                hash_first[entry.source_hash] = idx

    grouped: dict[int, list[int]] = {}
    for idx in range(count):
        grouped.setdefault(find(idx), []).append(idx)

    # Sort groups canonically before shuffling so assignment is deterministic and order-independent.
    groups = sorted(
        grouped.values(),
        key=lambda idxs: (
            min(entries[i].run_id for i in idxs),
            min(entries[i].clip_id for i in idxs),
        ),
    )

    rng = random.Random(seed)
    rng.shuffle(groups)

    num_groups = len(groups)
    if num_groups == 1:
        n_test = 0
        n_val = 0
    else:
        n_test = max(1, round(num_groups * test_ratio)) if test_ratio > 0 else 0
        if n_test >= num_groups:
            n_test = num_groups - 1

        if val_ratio > 0 and (num_groups - n_test) >= 2:
            n_val = max(1, round(num_groups * val_ratio))
            n_val = min(n_val, num_groups - n_test - 1)
        else:
            n_val = 0

    assigned: dict[int, str] = {}
    for group_idx, member_indices in enumerate(groups):
        if group_idx < n_test:
            split_name = "test"
        elif group_idx < n_test + n_val:
            split_name = "val"
        else:
            split_name = "train"
        for member_idx in member_indices:
            assigned[member_idx] = split_name

    return tuple(replace(entry, split=assigned[idx]) for idx, entry in enumerate(entries))


def summarize_coverage(
    entries: Sequence[ManifestEntry],
    annotations: Sequence[AnnotationRecord],
) -> dict[str, object]:
    """Summarize dataset coverage across runs, scenes, languages, resolutions, DPI, and scenarios."""
    runs = {entry.run_id for entry in entries}
    by_scene = Counter(record.scene for record in annotations)
    by_language = Counter(entry.language for entry in entries)
    by_resolution = Counter(f"{entry.width}x{entry.height}" for entry in entries)
    by_dpi_scale = Counter(str(entry.dpi_scale) for entry in entries)
    by_split = Counter(entry.split if entry.split is not None else "unassigned" for entry in entries)

    covered_scenarios: set[str] = set()
    for entry in entries:
        covered_scenarios.update(entry.scenarios)

    return {
        "total_runs": len(runs),
        "total_clips": len(entries),
        "total_declared_frames": sum(len(entry.frame_ids) for entry in entries),
        "total_annotated_frames": len(annotations),
        "negative_examples": sum(1 for record in annotations if record.negative_example),
        "by_scene": dict(sorted(by_scene.items())),
        "by_language": dict(sorted(by_language.items())),
        "by_resolution": dict(sorted(by_resolution.items())),
        "by_dpi_scale": dict(sorted(by_dpi_scale.items())),
        "by_split": dict(sorted(by_split.items())),
        "covered_scenarios": sorted(covered_scenarios),
        "missing_scenarios": sorted(REQUIRED_SCENARIOS - covered_scenarios),
    }


def _configure_utf8_stdout() -> None:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for inspecting and validating vision manifest & annotations."""
    parser = argparse.ArgumentParser(
        prog="python -m midway.vision.manifest",
        description="校验 Midway Advisor 视觉样本清单与 JSONL 标注并输出覆盖率摘要。",
    )
    parser.add_argument("--manifest", required=True, type=Path, help="样本清单 JSON 路径")
    parser.add_argument("--annotations", type=Path, default=None, help="标注 JSONL 路径（可选）")
    parser.add_argument(
        "--check",
        action="store_true",
        help="执行严格校验，若存在任何问题则返回非零退出码",
    )
    args = parser.parse_args(argv)

    _configure_utf8_stdout()

    try:
        entries = load_manifest(args.manifest)
        annotations = load_annotations_jsonl(args.annotations) if args.annotations is not None else ()
    except (OSError, ValueError) as exc:
        error_payload = {
            "valid": False,
            "issues": [str(exc)],
            "coverage": None,
        }
        print(json.dumps(error_payload, ensure_ascii=False, indent=2))
        return 1

    issues = validate_dataset(entries, annotations)
    coverage = summarize_coverage(entries, annotations)
    output = {
        "valid": len(issues) == 0,
        "issues": issues,
        "coverage": coverage,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))

    if args.check and issues:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
