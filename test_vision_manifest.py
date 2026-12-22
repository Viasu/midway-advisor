"""Unit tests for midway.vision.manifest (T09)."""
from __future__ import annotations

import dataclasses
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from midway.vision import (
    MANIFEST_SCHEMA_VERSION,
    NON_NEGATIVE_INT_FIELDS,
    REQUIRED_SCENARIOS,
    VALID_SCENES,
    VALID_SOURCE_TYPES,
    VALID_SPLITS,
    AnnotationRecord,
    BBox,
    ManifestEntry,
    load_annotations_jsonl,
    load_manifest,
    save_annotations_jsonl,
    save_manifest,
    split_by_run,
    summarize_coverage,
    validate_dataset,
)
from midway.vision import manifest as manifest_mod

FIXTURES_DIR = Path(__file__).resolve().parent / "tests" / "fixtures"
SAMPLE_MANIFEST_PATH = FIXTURES_DIR / "sample_manifest.json"
SAMPLE_ANNOTATIONS_PATH = FIXTURES_DIR / "sample_annotations.jsonl"


def _make_entry(**overrides: object) -> ManifestEntry:
    defaults: dict[str, object] = {
        "clip_id": "clip_001",
        "run_id": "run_001",
        "patch": "v0.6-test",
        "language": "zh-CN",
        "width": 1920,
        "height": 1080,
        "dpi_scale": 1.0,
        "source_type": "screenshot",
        "media_path": "clips/run_001/frame0.png",
        "frame_ids": (0,),
        "annotation_permission": "self_recorded_local",
        "redacted": True,
        "source_hash": "sha256:clip_001",
        "scenarios": ("shop_normal",),
        "split": None,
        "notes": "",
    }
    defaults.update(overrides)
    return ManifestEntry(**defaults)


def _make_annotation(**overrides: object) -> AnnotationRecord:
    defaults: dict[str, object] = {
        "clip_id": "clip_001",
        "frame_id": 0,
        "scene": "shop",
        "visible_fields": {"room": 3, "gold": 1800, "life_price": 800, "refresh_cost": 75},
        "bboxes": {"slot_1": BBox(100, 200, 300, 400)},
        "entities": ({"slot_id": "s1", "entity_id": "Ballista", "price": 1800},),
        "expected_event": {"type": "shop_observed"},
        "negative_example": False,
    }
    defaults.update(overrides)
    return AnnotationRecord(**defaults)


class ConstantsAndImportsTests(unittest.TestCase):
    def test_constants_match_spec(self) -> None:
        self.assertEqual(
            VALID_SCENES,
            frozenset({"hero", "opening", "shop", "reward", "npc", "combat", "summary", "unknown"}),
        )
        self.assertEqual(VALID_SOURCE_TYPES, frozenset({"screenshot", "video"}))
        self.assertEqual(VALID_SPLITS, frozenset({"train", "val", "test"}))
        self.assertEqual(
            REQUIRED_SCENARIOS,
            frozenset(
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
            ),
        )
        self.assertGreaterEqual(MANIFEST_SCHEMA_VERSION, 1)
        self.assertTrue({"gold", "room", "life_price", "refresh_cost"}.issubset(NON_NEGATIVE_INT_FIELDS))

    def test_stdlib_only_import(self) -> None:
        cmd = [
            sys.executable,
            "-B",
            "-c",
            (
                "import sys\n"
                "for mod in ('PySide6', 'cv2', 'paddleocr', 'numpy'):\n"
                "    sys.modules[mod] = None\n"
                "import midway.vision\n"
                "assert hasattr(midway.vision, 'split_by_run')\n"
            ),
        ]
        proc = subprocess.run(
            cmd,
            cwd=str(Path(__file__).resolve().parent),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)


class BBoxTests(unittest.TestCase):
    def test_valid_bbox_and_frozen(self) -> None:
        box = BBox(0, 0, 10, 20)
        self.assertEqual(box.to_dict(), {"x": 0, "y": 0, "width": 10, "height": 20})
        self.assertEqual(BBox.from_dict(box.to_dict()), box)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            box.x = 5  # type: ignore[misc]

    def test_invalid_bbox_values_rejected(self) -> None:
        bad_cases = [
            (-1, 0, 10, 10),
            (0, -1, 10, 10),
            (0, 0, 0, 10),
            (0, 0, 10, 0),
            (0, 0, -5, 10),
            (True, 0, 10, 10),
            (0, False, 10, 10),
            (0, 0, True, 10),
            (0, 0, 10, True),
            (1.5, 0, 10, 10),
            (0, 0, 10.0, 10),
            ("0", 0, 10, 10),
        ]
        for args in bad_cases:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    BBox(*args)  # type: ignore[arg-type]

    def test_from_dict_errors(self) -> None:
        for raw in (
            "not-a-dict",
            {"x": 0, "y": 0, "width": 10},
            {"x": 0, "y": 0, "width": 10, "height": 10, "extra": 1},
        ):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    BBox.from_dict(raw)


class ManifestEntryTests(unittest.TestCase):
    def test_valid_entry_and_dpi_int_coerced_to_float(self) -> None:
        entry = _make_entry(dpi_scale=1)
        self.assertIsInstance(entry.dpi_scale, float)
        self.assertEqual(entry.dpi_scale, 1.0)
        round_tripped = ManifestEntry.from_dict(entry.to_dict())
        self.assertEqual(round_tripped, entry)

    def test_invalid_media_paths_rejected(self) -> None:
        bad_paths = [
            "",
            "   ",
            "../secret.png",
            "clips/../secret.png",
            r"clips\..\secret.png",
            "/etc/passwd",
            r"\windows\system32\file.png",
            r"C:\clips\frame.png",
            "C:/clips/frame.png",
            "C:relative_drive.png",
            r"\\server\share\frame.png",
            "clips/bad\x00name.png",
        ]
        for path in bad_paths:
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    _make_entry(media_path=path)

    def test_invalid_fields_rejected(self) -> None:
        bad_overrides: list[dict[str, object]] = [
            {"clip_id": ""},
            {"run_id": "   "},
            {"patch": ""},
            {"language": ""},
            {"width": 0},
            {"height": -1080},
            {"width": True},
            {"dpi_scale": 0},
            {"dpi_scale": -1.25},
            {"dpi_scale": math.nan},
            {"dpi_scale": math.inf},
            {"dpi_scale": True},
            {"source_type": "gif"},
            {"frame_ids": ()},
            {"frame_ids": [0]},
            {"frame_ids": (-1,)},
            {"frame_ids": (True,)},
            {"frame_ids": (5, 5)},
            {"frame_ids": (10, 5)},
            {"annotation_permission": ""},
            {"annotation_permission": "   "},
            {"redacted": 1},
            {"source_hash": ""},
            {"source_hash": "   "},
            {"scenarios": ["shop_normal"]},
            {"scenarios": ("",)},
            {"scenarios": ("shop_normal", "shop_normal")},
            {"split": "dev"},
            {"notes": 123},
        ]
        for overrides in bad_overrides:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    _make_entry(**overrides)


class AnnotationRecordTests(unittest.TestCase):
    def test_none_vs_zero_preserved_strictly(self) -> None:
        rec_none = _make_annotation(
            visible_fields={"gold": None, "room": None, "life_price": None, "refresh_cost": None},
            entities=({"slot_id": "s1", "entity_id": "Scroll", "price": None},),
            expected_event=None,
            negative_example=True,
        )
        self.assertIsNone(rec_none.visible_fields["gold"])
        self.assertIsNone(rec_none.visible_fields["room"])
        self.assertIsNone(rec_none.visible_fields["life_price"])
        self.assertIsNone(rec_none.visible_fields["refresh_cost"])
        self.assertIsNone(rec_none.entities[0]["price"])
        self.assertIsNone(rec_none.expected_event)

        rec_zero = _make_annotation(
            visible_fields={"gold": 0, "room": 0, "life_price": 0, "refresh_cost": 0},
            entities=({"slot_id": "s1", "entity_id": "FreeScroll", "price": 0},),
        )
        self.assertEqual(rec_zero.visible_fields["gold"], 0)
        self.assertIsNotNone(rec_zero.visible_fields["gold"])
        self.assertEqual(rec_zero.visible_fields["refresh_cost"], 0)
        self.assertEqual(rec_zero.entities[0]["price"], 0)

        reloaded = AnnotationRecord.from_dict(rec_none.to_dict())
        self.assertIsNone(reloaded.visible_fields["gold"])
        self.assertIsNone(reloaded.entities[0]["price"])

    def test_invalid_numeric_fields_and_types_rejected(self) -> None:
        bad_cases: list[dict[str, object]] = [
            {"clip_id": ""},
            {"frame_id": -1},
            {"frame_id": True},
            {"scene": "lobby"},
            {"visible_fields": {"gold": -1}},
            {"visible_fields": {"gold": True}},
            {"visible_fields": {"gold": False}},
            {"visible_fields": {"gold": 12.5}},
            {"visible_fields": {"gold": "100"}},
            {"visible_fields": {"room": -1}},
            {"visible_fields": {"life_price": True}},
            {"visible_fields": {"refresh_cost": -5}},
            {"bboxes": {"slot_1": {"x": 0, "y": 0, "width": 10, "height": 10}}},
            {"entities": ({"slot_id": "s1", "price": True},)},
            {"entities": ({"slot_id": "s1", "price": -10},)},
            {"entities": ({"slot_id": "s1", "price": "500"},)},
            {"entities": [{"slot_id": "s1"}]},
            {"expected_event": "not-a-dict"},
            {"negative_example": 1},
        ]
        for overrides in bad_cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    _make_annotation(**overrides)


class ManifestAndAnnotationsIOTests(unittest.TestCase):
    def test_manifest_round_trip_and_bare_list_support(self) -> None:
        entries = (
            _make_entry(clip_id="c1", run_id="r1", frame_ids=(0, 5, 10)),
            _make_entry(clip_id="c2", run_id="r2", dpi_scale=1.25, source_hash=None),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "nested" / "manifest.json"
            saved = save_manifest(entries, path)
            self.assertEqual(saved, path)
            self.assertEqual(load_manifest(path), entries)

            # Bare list format is also accepted by load_manifest
            bare_path = Path(tmpdir) / "bare.json"
            bare_path.write_text(
                json.dumps([e.to_dict() for e in entries], ensure_ascii=False),
                encoding="utf-8",
            )
            self.assertEqual(load_manifest(bare_path), entries)

    def test_manifest_load_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_json = Path(tmpdir) / "bad.json"
            bad_json.write_text("{invalid", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_manifest(bad_json)

            bad_shape = Path(tmpdir) / "shape.json"
            bad_shape.write_text(json.dumps({"not_entries": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_manifest(bad_shape)

            dup = Path(tmpdir) / "dup.json"
            e = _make_entry(clip_id="same_id").to_dict()
            dup.write_text(json.dumps({"entries": [e, e]}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "same_id"):
                load_manifest(dup)

    def test_annotations_jsonl_round_trip_and_line_error_reporting(self) -> None:
        records = (
            _make_annotation(clip_id="c1", frame_id=0, visible_fields={"gold": None, "room": 0}),
            _make_annotation(
                clip_id="c1",
                frame_id=10,
                scene="unknown",
                visible_fields={"gold": 0},
                bboxes={},
                entities=(),
                expected_event=None,
                negative_example=True,
            ),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "ann.jsonl"
            save_annotations_jsonl(records, path)
            loaded = load_annotations_jsonl(path)
            self.assertEqual(loaded, records)
            self.assertIsNone(loaded[0].visible_fields["gold"])
            self.assertEqual(loaded[1].visible_fields["gold"], 0)

            # Empty records round-trip cleanly
            empty_path = Path(tmpdir) / "empty.jsonl"
            save_annotations_jsonl((), empty_path)
            self.assertEqual(load_annotations_jsonl(empty_path), ())

            # Bad JSON on line 3 reports line number 3
            bad_line = Path(tmpdir) / "bad_line.jsonl"
            valid_line = json.dumps(records[0].to_dict(), ensure_ascii=False)
            bad_line.write_text(f"{valid_line}\n\n{{broken_json\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "第 3 行"):
                load_annotations_jsonl(bad_line)

            # Schema error on line 2 reports line number 2
            bad_schema = Path(tmpdir) / "bad_schema.jsonl"
            bad_obj = records[0].to_dict()
            bad_obj["scene"] = "invalid_scene"
            bad_schema.write_text(
                f"{valid_line}\n{json.dumps(bad_obj, ensure_ascii=False)}\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "第 2 行"):
                load_annotations_jsonl(bad_schema)

            # Non-object JSON line reports line number
            non_obj = Path(tmpdir) / "non_obj.jsonl"
            non_obj.write_text("[1, 2, 3]\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "第 1 行"):
                load_annotations_jsonl(non_obj)

    def test_atomic_write_cleans_up_temp_file_on_replace_failure(self) -> None:
        entry = _make_entry()
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "manifest.json"
            save_manifest((entry,), target)
            original = target.read_text(encoding="utf-8")

            with mock.patch.object(manifest_mod.os, "replace", side_effect=OSError("simulated failure")):
                with self.assertRaises(OSError):
                    save_manifest((_make_entry(clip_id="updated"),), target)

            self.assertEqual(target.read_text(encoding="utf-8"), original)
            leftovers = [p for p in Path(tmpdir).iterdir() if p.suffix == ".tmp"]
            self.assertEqual(leftovers, [])


class ValidateDatasetTests(unittest.TestCase):
    def test_clean_dataset_has_no_issues(self) -> None:
        entries = (_make_entry(clip_id="c1", run_id="r1", frame_ids=(0, 5), split="train"),)
        annotations = (
            _make_annotation(clip_id="c1", frame_id=0),
            _make_annotation(clip_id="c1", frame_id=5),
        )
        self.assertEqual(validate_dataset(entries, annotations), [])

    def test_detects_missing_clip_frame_and_duplicates(self) -> None:
        entries = (_make_entry(clip_id="c1", frame_ids=(0, 5)),)
        annotations = (
            _make_annotation(clip_id="c1", frame_id=0),
            _make_annotation(clip_id="c1", frame_id=0),  # duplicate
            _make_annotation(clip_id="c1", frame_id=99),  # undeclared frame
            _make_annotation(clip_id="missing_clip", frame_id=0),  # unknown clip
        )
        issues = validate_dataset(entries, annotations)
        joined = "\n".join(issues)
        self.assertEqual(len(issues), 3)
        self.assertIn("重复标注", joined)
        self.assertIn("frame_id=99", joined)
        self.assertIn("missing_clip", joined)

    def test_detects_privacy_violations(self) -> None:
        unredacted = _make_entry(clip_id="c_unredacted", redacted=False)
        unapproved = _make_entry(clip_id="c_unapproved", annotation_permission="unknown")
        # Also simulate an entry whose annotation_permission was cleared after init
        empty_perm = _make_entry(clip_id="c_empty_perm")
        object.__setattr__(empty_perm, "annotation_permission", "   ")

        issues = validate_dataset((unredacted, unapproved, empty_perm), ())
        joined = "\n".join(issues)
        self.assertEqual(len(issues), 3)
        self.assertIn("c_unredacted", joined)
        self.assertIn("c_unapproved", joined)
        self.assertIn("c_empty_perm", joined)

    def test_detects_run_and_source_hash_split_leakage(self) -> None:
        entries = (
            _make_entry(clip_id="c1", run_id="run_leak", source_hash="sha256:a", split="train"),
            _make_entry(clip_id="c2", run_id="run_leak", source_hash="sha256:b", split="test"),
            _make_entry(clip_id="c3", run_id="run_x", source_hash="sha256:shared", split="train"),
            _make_entry(clip_id="c4", run_id="run_y", source_hash="sha256:shared", split="val"),
        )
        issues = validate_dataset(entries, ())
        joined = "\n".join(issues)
        self.assertEqual(len(issues), 2)
        self.assertIn("run_leak", joined)
        self.assertIn("sha256:shared", joined)


class SplitByRunTests(unittest.TestCase):
    def test_deterministic_and_non_mutating(self) -> None:
        entries = tuple(
            _make_entry(
                clip_id=f"c_{run_idx}_{clip_idx}",
                run_id=f"run_{run_idx:02d}",
                source_hash=f"sha256:{run_idx}_{clip_idx}",
            )
            for run_idx in range(10)
            for clip_idx in range(2)
        )
        split_a = split_by_run(entries, test_ratio=0.2, val_ratio=0.1, seed=42)
        split_b = split_by_run(entries, test_ratio=0.2, val_ratio=0.1, seed=42)
        self.assertEqual(split_a, split_b)

        # Input entries untouched, order preserved
        self.assertTrue(all(e.split is None for e in entries))
        self.assertEqual([e.clip_id for e in split_a], [e.clip_id for e in entries])

        # Clean dataset validation (zero leakage)
        self.assertEqual(validate_dataset(split_a, ()), [])

        # Expected run counts: 10 runs -> 2 test, 1 val, 7 train
        runs_by_split: dict[str, set[str]] = {"train": set(), "val": set(), "test": set()}
        for e in split_a:
            assert e.split is not None
            runs_by_split[e.split].add(e.run_id)
        self.assertEqual(len(runs_by_split["test"]), 2)
        self.assertEqual(len(runs_by_split["val"]), 1)
        self.assertEqual(len(runs_by_split["train"]), 7)
        self.assertEqual(runs_by_split["train"] & runs_by_split["test"], set())
        self.assertEqual(runs_by_split["train"] & runs_by_split["val"], set())
        self.assertEqual(runs_by_split["val"] & runs_by_split["test"], set())

    def test_merges_duplicate_source_hash_transitively_across_runs(self) -> None:
        # Chain: run_a <-> run_b via hash_ab, run_b <-> run_c via hash_bc
        entries = (
            _make_entry(clip_id="c1", run_id="run_a", source_hash="sha256:hash_ab"),
            _make_entry(clip_id="c2", run_id="run_b", source_hash="sha256:hash_ab"),
            _make_entry(clip_id="c3", run_id="run_b", source_hash="sha256:hash_bc"),
            _make_entry(clip_id="c4", run_id="run_c", source_hash="sha256:hash_bc"),
            _make_entry(clip_id="c5", run_id="run_d", source_hash="sha256:hash_d"),
            _make_entry(clip_id="c6", run_id="run_e", source_hash="sha256:hash_e"),
        )
        for seed in (1, 7, 42, 99):
            result = split_by_run(entries, test_ratio=0.34, val_ratio=0.0, seed=seed)
            self.assertEqual(validate_dataset(result, ()), [])
            chained_splits = {e.split for e in result if e.clip_id in {"c1", "c2", "c3", "c4"}}
            self.assertEqual(len(chained_splits), 1)

    def test_small_group_counts_and_ratio_validation(self) -> None:
        self.assertEqual(split_by_run(()), ())

        one = (_make_entry(clip_id="c1", run_id="r1"),)
        self.assertEqual([e.split for e in split_by_run(one)], ["train"])

        two = (
            _make_entry(clip_id="c1", run_id="r1", source_hash="h1"),
            _make_entry(clip_id="c2", run_id="r2", source_hash="h2"),
        )
        two_splits = {e.split for e in split_by_run(two, test_ratio=0.2, val_ratio=0.1, seed=42)}
        self.assertEqual(two_splits, {"train", "test"})

        three = (
            _make_entry(clip_id="c1", run_id="r1", source_hash="h1"),
            _make_entry(clip_id="c2", run_id="r2", source_hash="h2"),
            _make_entry(clip_id="c3", run_id="r3", source_hash="h3"),
        )
        three_splits = {e.split for e in split_by_run(three, test_ratio=0.2, val_ratio=0.1, seed=42)}
        self.assertEqual(three_splits, {"train", "val", "test"})

        for kwargs in (
            {"test_ratio": -0.1},
            {"val_ratio": -0.1},
            {"test_ratio": 1.0, "val_ratio": 0.0},
            {"test_ratio": 0.6, "val_ratio": 0.4},
            {"test_ratio": True},
            {"val_ratio": math.nan},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    split_by_run(three, **kwargs)  # type: ignore[arg-type]


class FixturesCoverageAndCLITests(unittest.TestCase):
    def test_sample_fixtures_valid_and_coverage_accurate(self) -> None:
        entries = load_manifest(SAMPLE_MANIFEST_PATH)
        annotations = load_annotations_jsonl(SAMPLE_ANNOTATIONS_PATH)

        self.assertEqual(validate_dataset(entries, annotations), [])

        # Verify unknown gold stays None while zero refresh_cost stays 0
        by_key = {(a.clip_id, a.frame_id): a for a in annotations}
        self.assertIsNone(by_key[("fixture_run02_shop_occluded", 0)].visible_fields["gold"])
        self.assertEqual(by_key[("fixture_run01_shop", 12)].visible_fields["refresh_cost"], 0)
        self.assertTrue(by_key[("fixture_run03_negative", 0)].negative_example)
        self.assertIsNone(by_key[("fixture_run03_negative", 0)].expected_event)

        cov = summarize_coverage(entries, annotations)
        self.assertEqual(cov["total_runs"], 3)
        self.assertEqual(cov["total_clips"], 5)
        self.assertEqual(cov["total_declared_frames"], 6)
        self.assertEqual(cov["total_annotated_frames"], 6)
        self.assertEqual(cov["negative_examples"], 1)
        self.assertEqual(cov["by_scene"], {"combat": 1, "hero": 1, "shop": 3, "unknown": 1})
        self.assertEqual(cov["by_language"], {"en-US": 1, "zh-CN": 4})
        self.assertEqual(cov["by_resolution"], {"1920x1080": 3, "2560x1440": 2})
        self.assertEqual(cov["by_dpi_scale"], {"1.0": 2, "1.25": 2, "1.5": 1})
        self.assertEqual(cov["by_split"], {"unassigned": 5})

        missing = set(cov["missing_scenarios"])  # type: ignore[arg-type]
        covered = set(cov["covered_scenarios"])  # type: ignore[arg-type]
        self.assertEqual(missing, REQUIRED_SCENARIOS - covered)
        self.assertIn("r0_opening", missing)
        self.assertNotIn("negative_occlusion", missing)

        # Splitting sample fixtures produces 0 leakage and updates by_split
        split_entries = split_by_run(entries, test_ratio=0.2, val_ratio=0.1, seed=42)
        self.assertEqual(validate_dataset(split_entries, annotations), [])
        split_cov = summarize_coverage(split_entries, annotations)
        self.assertNotIn("unassigned", split_cov["by_split"])  # type: ignore[operator]

    def test_cli_check_passes_on_sample_fixtures(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "midway.vision.manifest",
                "--manifest",
                str(SAMPLE_MANIFEST_PATH),
                "--annotations",
                str(SAMPLE_ANNOTATIONS_PATH),
                "--check",
            ],
            cwd=str(Path(__file__).resolve().parent),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        self.assertEqual(proc.stderr, "")
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["valid"])
        self.assertEqual(payload["issues"], [])
        self.assertEqual(payload["coverage"]["total_runs"], 3)

    def test_cli_check_fails_on_invalid_dataset_and_bad_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_manifest = Path(tmpdir) / "bad_manifest.json"
            bad_annotations = Path(tmpdir) / "bad_annotations.jsonl"
            save_manifest((_make_entry(clip_id="c1", redacted=False),), bad_manifest)
            save_annotations_jsonl((_make_annotation(clip_id="unknown_clip", frame_id=0),), bad_annotations)

            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "midway.vision.manifest",
                    "--manifest",
                    str(bad_manifest),
                    "--annotations",
                    str(bad_annotations),
                    "--check",
                ],
                cwd=str(Path(__file__).resolve().parent),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["valid"])
            self.assertGreaterEqual(len(payload["issues"]), 2)

            # Corrupt JSONL also exits non-zero cleanly
            bad_annotations.write_text("{not_json\n", encoding="utf-8")
            proc2 = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "midway.vision.manifest",
                    "--manifest",
                    str(bad_manifest),
                    "--annotations",
                    str(bad_annotations),
                    "--check",
                ],
                cwd=str(Path(__file__).resolve().parent),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertNotEqual(proc2.returncode, 0)
            payload2 = json.loads(proc2.stdout)
            self.assertFalse(payload2["valid"])
            self.assertIn("第 1 行", payload2["issues"][0])


if __name__ == "__main__":
    unittest.main()
