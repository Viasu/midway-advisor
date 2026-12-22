import unittest
from dataclasses import replace
from pathlib import Path

from midway.vision.evaluation import TimedRecognition, evaluate_recognition
from midway.vision.manifest import BBox, load_annotations_jsonl, load_manifest
from midway.vision.recognition import (
    AnchorMatch, DetectedFrame, FieldCandidate, RecognitionGate, SlotRegion,
)


def frame(n, *, scene="shop", layout="fixture", candidates=None, **kwargs):
    anchors = (
        AnchorMatch(scene, layout, "a", BBox(10, 10, 20, 20), .99),
        AnchorMatch(scene, layout, "b", BBox(40, 10, 20, 20), .99),
    )
    base = DetectedFrame("test", n, 1200, 700, anchors, (), (
        FieldCandidate("gold", 1000, BBox(100, 100, 40, 20), .99, "ocr"),
    ) if candidates is None else candidates)
    return replace(base, **kwargs)


class RecognitionTests(unittest.TestCase):
    def test_two_frames_and_occlusion(self):
        gate = RecognitionGate()
        initial = gate.submit(frame(0))
        self.assertTrue(initial.hide_overlay)
        self.assertEqual(len(initial.pending), 1)
        stable = gate.submit(frame(1))
        self.assertFalse(stable.hide_overlay)
        self.assertEqual(stable.observations[0].value, 1000)
        occluded = gate.submit(frame(2, candidates=()))
        self.assertFalse(occluded.observations)
        self.assertFalse(gate.submit(frame(3)).observations)
        self.assertTrue(gate.submit(frame(4)).observations)

    def test_unknown_scene_or_conflicting_scene(self):
        gate = RecognitionGate()
        good = frame(0)
        self.assertTrue(gate.submit(replace(good, anchors=good.anchors[:1])).hide_overlay)
        mixed = replace(frame(1), anchors=good.anchors + frame(1, scene="combat").anchors)
        self.assertEqual(gate.submit(mixed).scene, "unknown")
        self.assertTrue(gate.submit(frame(2, scene="combat")).hide_overlay)
        self.assertTrue(gate.submit(frame(3, scene="combat")).hide_overlay)

    def test_stale_gap_source_or_layout_breaks_consensus(self):
        gate = RecognitionGate()
        gate.submit(frame(2))
        stale = gate.submit(frame(1))
        self.assertIn("stale_frame", stale.rejected)
        self.assertTrue(gate.submit(frame(3)).observations)
        self.assertFalse(gate.submit(frame(5)).observations)
        self.assertFalse(gate.submit(frame(6, layout="other")).observations)
        self.assertFalse(gate.submit(frame(7, layout="other", width=1300)).observations)
        self.assertFalse(gate.submit(frame(0, stream_id="another")).observations)

    def test_single_screenshot_never_auto_commits(self):
        gate = RecognitionGate()
        for n in range(3):
            review = gate.submit(frame(n), single_frame=True)
            self.assertFalse(review.observations)
            self.assertTrue(review.pending)
            self.assertTrue(review.hide_overlay)
        self.assertFalse(gate.submit(frame(3)).observations)

    def test_variable_shop_slots_and_same_item(self):
        slots = tuple(SlotRegion(f"offer.s{i}", BBox(i * 100, 200, 90, 100)) for i in range(1, 6))
        candidates = tuple(FieldCandidate(f"offer.s{i}.entity_id", "Ballista", BBox(i * 100 + 5, 210, 50, 30), .99, "icon")
                           for i in range(1, 6))
        candidates += (FieldCandidate("offer.s1.price", 0, BBox(105, 250, 30, 20), .99, "ocr"),)
        gate = RecognitionGate()
        gate.submit(frame(0, slots=slots, candidates=candidates))
        result = gate.submit(frame(1, slots=slots, candidates=candidates))
        self.assertEqual(len(result.observations), 6)
        self.assertEqual(result.observations[-1].value, 0)
        shifted = (replace(slots[0], bbox=BBox(99, 200, 90, 100)), *slots[1:])
        self.assertFalse(any(x.field.startswith("offer.s1.") for x in gate.submit(frame(2, slots=shifted, candidates=candidates)).observations))

    def test_ocr_icon_conflict_and_invalid_fields(self):
        slots = (SlotRegion("offer.s1", BBox(100, 200, 90, 100)),)
        box = BBox(105, 210, 50, 30)
        candidates = (
            FieldCandidate("offer.s1.entity_id", "Ballista", box, .99, "icon"),
            FieldCandidate("offer.s1.entity_id", "BKB", box, .98, "ocr"),
            FieldCandidate("offer.s1.price", -1, box, .99, "ocr"),
            FieldCandidate("gold", True, box, .99, "ocr"),
            FieldCandidate("room", 3, BBox(1200, 0, 10, 10), .99, "ocr"),
            FieldCandidate("hero_hover", "Sniper", box, .99, "ocr"),
        )
        result = RecognitionGate().submit(frame(0, slots=slots, candidates=candidates))
        self.assertEqual(len(result.rejected), 5)
        self.assertFalse(result.pending)

    def test_shop_group_evidence_requires_a_valid_shop_region(self):
        group = SlotRegion("shop_group.s1", BBox(100, 200, 90, 100))
        candidates = (
            FieldCandidate("shop_group.s1.entity_id", "Devil's Will", BBox(105, 210, 50, 30), .99, "ocr"),
            FieldCandidate("shop_group.s1.price", 1100, BBox(105, 250, 30, 20), .99, "ocr"),
        )
        gate = RecognitionGate()
        gate.submit(frame(0, slots=(group,), candidates=candidates))
        shop = gate.submit(frame(1, slots=(group,), candidates=candidates))
        self.assertEqual([obs.field for obs in shop.observations], [c.field for c in candidates])
        outside_shop = gate.submit(frame(2, scene="reward", slots=(group,), candidates=candidates))
        self.assertEqual(set(outside_shop.rejected), {c.field for c in candidates})
        invalid_price = gate.submit(frame(3, slots=(group,), candidates=(replace(candidates[1], value=True),)))
        self.assertIn(candidates[1].field, invalid_price.rejected)
        overlap = SlotRegion("offer.s1", BBox(110, 205, 90, 100))
        ambiguous = gate.submit(frame(4, slots=(group, overlap), candidates=candidates))
        self.assertEqual(set(ambiguous.rejected), {c.field for c in candidates})

    def test_shop_reward_and_npc_fields_are_scene_specific(self):
        candidates = tuple(FieldCandidate(name, value, BBox(100, 100, 40, 20), .99, "ocr")
                           for name, value in {"hero_locked": "void_spirit", "life_at_cap": True,
                                               "reward_1": "reward", "npc_option_1": "leave",
                                               "price": 1200}.items())
        expected = {
            "shop": {"hero_locked", "life_at_cap"},
            "reward": {"reward_1"},
            "npc": {"npc_option_1", "price"},
        }
        for scene, fields in expected.items():
            with self.subTest(scene=scene):
                gate = RecognitionGate()
                result = gate.submit(frame(0, scene=scene, candidates=candidates), single_frame=True)
                self.assertEqual({obs.field for obs in result.pending}, fields)
                self.assertEqual(set(result.rejected), {c.field for c in candidates} - fields)
                self.assertFalse(result.observations)
                self.assertTrue(result.hide_overlay)

    def test_overlap_is_rejected_and_hover_never_becomes_lock(self):
        gate = RecognitionGate()
        slots = (SlotRegion("offer.s1", BBox(100, 200, 90, 100)),
                 SlotRegion("offer.s2", BBox(110, 200, 90, 100)))
        candidate = FieldCandidate("offer.s1.price", 15, BBox(120, 210, 20, 20), .99, "ocr")
        result = gate.submit(frame(0, slots=slots, candidates=(candidate,)))
        self.assertIn(candidate.field, result.rejected)
        hover = FieldCandidate("hero_hover", "Sniper", BBox(10, 100, 100, 100), .99, "icon")
        gate.submit(frame(1, scene="hero", candidates=(hover,)))
        result = gate.submit(frame(2, scene="hero", candidates=(hover,)))
        self.assertEqual([obs.field for obs in result.observations], ["hero_hover"])

    def test_evaluation_refuses_synthetic_claim_and_counts_missing_fields(self):
        fixtures = Path(__file__).parent / "tests" / "fixtures"
        manifest = load_manifest(fixtures / "sample_manifest.json")
        annotations = load_annotations_jsonl(fixtures / "sample_annotations.jsonl")
        clip = "fixture_run01_shop"
        gate = RecognitionGate()
        gate.submit(frame(11, stream_id=clip))
        output = gate.submit(frame(12, stream_id=clip))
        samples = (TimedRecognition(output, 7.5),)
        excluded = evaluate_recognition(manifest, annotations, samples)
        self.assertEqual(excluded["sample_count"], 0)
        self.assertIsNone(excluded["precision"])
        included = evaluate_recognition(manifest, annotations, samples, include_synthetic=True)
        self.assertEqual(included["sample_count"], 6)
        self.assertEqual(included["field_wrong"], 1)
        self.assertGreater(included["field_refused"], 0)
        self.assertEqual(included["recall"], 0)
        self.assertEqual(included["p95_ms"], 7.5)


if __name__ == "__main__":
    unittest.main()
