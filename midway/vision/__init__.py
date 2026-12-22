"""Midway Advisor vision dataset manifest and annotation schema package."""
from __future__ import annotations

import importlib
from typing import Any

__all__ = [
    "MANIFEST_SCHEMA_VERSION",
    "NON_NEGATIVE_INT_FIELDS",
    "REQUIRED_SCENARIOS",
    "VALID_SCENES",
    "VALID_SOURCE_TYPES",
    "VALID_SPLITS",
    "AnnotationRecord",
    "BBox",
    "ManifestEntry",
    "load_annotations_jsonl",
    "load_manifest",
    "save_annotations_jsonl",
    "save_manifest",
    "split_by_run",
    "summarize_coverage",
    "validate_dataset",
]

_MANIFEST_EXPORTS = frozenset(__all__)


def __getattr__(name: str) -> Any:
    if name in _MANIFEST_EXPORTS:
        module = importlib.import_module("midway.vision.manifest")
        return getattr(module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | _MANIFEST_EXPORTS)
