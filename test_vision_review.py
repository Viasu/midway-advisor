import threading
import time
import unittest

from PySide6.QtGui import QImage

from midway.domain import Observation
from midway.ui.vision_review import VisionReview
from midway.vision.recognition import RecognitionResult


class FakePipeline:
    def __init__(self):
        self.last_errors = ()
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = []

    def reset(self):
        pass

    def submit(self, image, stream, ordinal):
        self.calls.append((stream, ordinal))
        self.started.set()
        if not self.release.wait(3):
            raise RuntimeError("test timeout")
        obs = (Observation(ordinal, "shop", "gold", 1900),)
        return RecognitionResult(stream, ordinal, "shop", "layout", obs if ordinal > 1 else (),
                                 () if ordinal > 1 else obs, (), ordinal == 1)


class VisionReviewTests(unittest.TestCase):
    def test_shop_group_totals_stay_in_review_evidence(self):
        worker = VisionReview()
        self.addCleanup(worker.close)
        confirmed = (Observation(1, "shop", "shop_group.s1.entity_id", "魔鬼意志"),
                     Observation(1, "shop", "shop_group.s1.price", 1100))
        pending = (Observation(1, "shop", "shop_group.s2.entity_id", "漩涡"),
                   Observation(1, "shop", "offer.s1.entity_id", "秘银锤"))
        worker.result = RecognitionResult("shop", 1, "shop", "layout", confirmed, pending, (), False), 2, ()
        data, evidence = worker.draft()
        self.assertEqual(data["offers"], [{"slot_id": "s1", "entity_id": "秘银锤", "price": None}])
        self.assertEqual(data["stage"], "shop")
        self.assertFalse(data["shop_complete"])
        self.assertNotIn("shop_groups", data)
        self.assertEqual(evidence["shop_groups"], [
            {"slot_id": "s1", "entity_id": "魔鬼意志", "total": 1100},
            {"slot_id": "s2", "entity_id": "漩涡", "total": None},
        ])
        self.assertIn("魔鬼意志 · 合计 1,100 金", evidence["shop_group_summary"])
        self.assertIn("漩涡 · 合计 待核对", evidence["shop_group_summary"])

    def test_source_change_discards_running_result_and_does_not_queue(self):
        worker = VisionReview()
        self.addCleanup(worker.close)
        pipeline = FakePipeline()
        worker.configure(pipeline)
        image = QImage(8, 8, QImage.Format.Format_RGB32)
        worker.feed(image, "old", 1)
        self.assertTrue(pipeline.started.wait(1))
        worker.feed(image, "new", 2)
        self.assertEqual(pipeline.calls, [("old", 1)])
        pipeline.release.set()
        deadline = time.monotonic() + 2
        while worker.future and time.monotonic() < deadline:
            worker.poll()
            time.sleep(.01)
        self.assertIsNone(worker.result)
        worker.feed(image, "new", 2)
        deadline = time.monotonic() + 2
        while worker.future and time.monotonic() < deadline:
            worker.poll()
            time.sleep(.01)
        data, evidence = worker.draft()
        self.assertEqual(evidence["source"], 2)
        self.assertEqual(data["gold"], 1900)
        self.assertIsNone(data["hero"])
        self.assertFalse(data["shop_complete"])
