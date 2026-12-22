"""Score accepted recognition results against annotated offline frames.

Only independently annotated fields contribute to accuracy measurements. An
explicit null means obscured/unknown, whereas absent labels are unscored.
No synthetic fixture is counted as evidence of real-game accuracy by default.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Iterable

from .manifest import AnnotationRecord, ManifestEntry
from .recognition import RecognitionResult


@dataclass(frozen=True)
class TimedRecognition:
    result: RecognitionResult
    elapsed_ms: float | None = None


def _expected(annotation: AnnotationRecord) -> dict[str, object]:
    fields = dict(annotation.visible_fields)
    for entity in annotation.entities:
        slot = entity.get("slot_id")
        if not isinstance(slot, str) or not slot:
            continue
        if annotation.scene == "shop" and entity.get("location") not in {"main", "backpack"}:
            prefix = f"offer.{slot}"
            labels = ("entity_id", "price", "pinned", "augments")
        elif entity.get("location") in {"main", "backpack"}:
            prefix = f"inventory.{entity['location']}.{slot}"
            labels = ("entity_id", "socket_capacity", "augments")
        else:
            continue
        for label in labels:
            if label in entity:
                value = entity[label]
                fields[f"{prefix}.{label}"] = tuple(value) if isinstance(value, list) else value
    return fields


def evaluate_recognition(entries: Iterable[ManifestEntry], annotations: Iterable[AnnotationRecord],
                         predictions: Iterable[TimedRecognition], *, include_synthetic: bool = False) -> dict:
    """Return scene/field counts, precision, recall, refusals and provided latency.

    ``RecognitionResult.stream_id`` must match its annotation clip ID, and IDs
    must correspond to annotated frame ordinals. Missing results count as a
    scene miss and refused fields, ensuring truncated replay cannot inflate recall.
    """
    manifest = {entry.clip_id: entry for entry in entries}
    samples = {}
    for annotation in annotations:
        entry = manifest.get(annotation.clip_id)
        if entry is None:
            raise ValueError(f"未知样本 {annotation.clip_id}")
        if not include_synthetic and (entry.annotation_permission == "synthetic_schema_fixture"
                                      or "synthetic schema fixture" in (entry.notes or "").lower()):
            continue
        key = (annotation.clip_id, annotation.frame_id)
        if key in samples:
            raise ValueError(f"重复标注 {key}")
        samples[key] = annotation
    found = {}
    for prediction in predictions:
        result = prediction.result
        key = (result.stream_id, result.frame_id)
        if key in found:
            raise ValueError(f"重复识别结果 {key}")
        if prediction.elapsed_ms is not None and (not isfinite(prediction.elapsed_ms) or prediction.elapsed_ms < 0):
            raise ValueError("耗时必须为非负有限数值")
        found[key] = prediction
    counts = dict(scene_correct=0, scene_wrong=0, scene_refused=0, field_correct=0,
                  field_wrong=0, field_refused=0, unknown_accepted=0, unknown_refused=0,
                  unannotated_accepted=0)
    timings = []
    for key, annotation in samples.items():
        prediction = found.get(key)
        result = prediction.result if prediction else None
        scene = result.scene if result else "unknown"
        category = ("refused" if result is None else "correct" if scene == annotation.scene
                    else "refused" if scene == "unknown" else "wrong")
        counts[f"scene_{category}"] += 1
        expected = _expected(annotation)
        observations = {obs.field: obs.value for obs in result.observations} if result else {}
        for field, value in expected.items():
            if value is None:
                counts["unknown_accepted" if field in observations else "unknown_refused"] += 1
            elif field not in observations:
                counts["field_refused"] += 1
            elif observations[field] == value and type(observations[field]) is type(value):
                counts["field_correct"] += 1
            else:
                counts["field_wrong"] += 1
        counts["unannotated_accepted"] += len(observations.keys() - expected.keys())
        if prediction and prediction.elapsed_ms is not None:
            timings.append(prediction.elapsed_ms)
    correct = counts["field_correct"]
    accepted = correct + counts["field_wrong"] + counts["unknown_accepted"]
    visible = correct + counts["field_wrong"] + counts["field_refused"]
    timings.sort()
    index = (95 * len(timings) + 99) // 100 - 1
    return dict(sample_count=len(samples), include_synthetic=include_synthetic, **counts,
                precision=correct / accepted if accepted else None,
                recall=correct / visible if visible else None,
                timed_frames=len(timings), p95_ms=timings[index] if timings else None)
