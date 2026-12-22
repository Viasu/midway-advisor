import unittest
from random import Random

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage

from midway.vision.manifest import BBox
from midway.vision.recognition import DetectedFrame, RecognitionGate
from midway.vision.templates import AnchorTemplate, detect_anchors, _search_tolerant


def draw(image, x, y, color):
    image.setPixelColor(x, y, QColor(color))
    image.setPixelColor(x + 1, y + 1, QColor("white"))


class TemplateTests(unittest.TestCase):
    def setUp(self):
        self.frame = QImage(20, 12, QImage.Format.Format_RGB888)
        self.frame.fill(QColor("black"))
        draw(self.frame, 2, 2, "red")
        draw(self.frame, 12, 2, "green")
        self.templates = tuple(AnchorTemplate.from_crop(
            scene="shop", layout_id="synthetic", anchor_id=str(x), reference=self.frame,
            crop=BBox(x, 2, 2, 2), search_region=BBox(x - 2, 0, 10, 8)) for x in (2, 12))

    def test_exact_scaled_templates_and_gate(self):
        result = detect_anchors(self.frame, self.templates)
        self.assertEqual(len(result.anchors), 2)
        self.assertFalse(result.rejected)
        scaled = self.frame.scaled(40, 24, Qt.AspectRatioMode.IgnoreAspectRatio,
                                   Qt.TransformationMode.FastTransformation)
        anchors = detect_anchors(scaled, self.templates).anchors
        self.assertEqual([a.bbox for a in anchors], [BBox(4, 4, 4, 4), BBox(24, 4, 4, 4)])
        gate = RecognitionGate()
        self.assertTrue(gate.submit(DetectedFrame("test", 1, 40, 24, anchors)).hide_overlay)
        self.assertFalse(gate.submit(DetectedFrame("test", 2, 40, 24, anchors)).hide_overlay)

    def test_ambiguous_or_wrong_aspect_refuses_anchor(self):
        draw(self.frame, 6, 4, "red")
        result = detect_anchors(self.frame, self.templates)
        self.assertEqual(result.rejected, (("shop", "synthetic", "2", "ambiguous"),))
        bad = self.frame.scaled(20, 14)
        self.assertTrue(all(row[-1] == "unsupported_resolution" for row in detect_anchors(bad, self.templates).rejected))

    def test_near_aspect_ratio_rounding_is_supported(self):
        # 1440p-ish rounded screenshot dimensions (e.g. 2587x1456 vs 3840x2160, ~0.056% diff)
        ref = QImage(2587, 1456, QImage.Format.Format_RGB888)
        ref.fill(QColor("black"))
        ref.setPixelColor(100, 100, QColor("red"))
        ref.setPixelColor(101, 101, QColor("white"))
        tmpl = AnchorTemplate.from_crop(
            scene="shop", layout_id="near_16_9", anchor_id="a", reference=ref,
            crop=BBox(100, 100, 2, 2), search_region=BBox(96, 96, 12, 12))
        frame_4k = ref.scaled(3840, 2160, Qt.AspectRatioMode.IgnoreAspectRatio,
                              Qt.TransformationMode.FastTransformation)
        result = detect_anchors(frame_4k, (tmpl,), max_mad=4.0)
        self.assertEqual(len(result.anchors), 1)
        self.assertFalse(result.rejected)

    def test_coarse_filter_preserves_full_mad_search(self):
        rng = Random(8102)
        for width, height in ((3, 3), (7, 5), (8, 8), (17, 13)):
            with self.subTest(width=width, height=height):
                template = tuple(bytes(rng.randrange(256) for _ in range(width * 3))
                                 for _ in range(height))
                region = BBox(1, 1, 2 * width + 8, height + 8)
                rows = [bytearray(rng.randrange(256) for _ in range((2 * width + 10) * 3))
                        for _ in range(height + 10)]
                # Two equally good displaced matches are checked by the legacy scan order.
                positions = ((3, 3), (7, 3 + 2 * ((width + 1) // 2))) if width != 8 else ()
                for y, x in positions:
                    for dy, expected in enumerate(template):
                        rows[y + dy][x * 3:(x + width) * 3] = expected
                rows = tuple(map(bytes, rows))
                for threshold in (1.0, 16.0, 100.0):
                    candidates = []
                    for y in range(region.y, region.y + region.height - height + 1, 2):
                        for x in range(region.x, region.x + region.width - width + 1, 2):
                            sad = sum(abs(rows[y + dy][x * 3 + i] - value)
                                      for dy, row in enumerate(template) for i, value in enumerate(row))
                            mad = sad / (width * height * 3)
                            if mad <= threshold:
                                candidates.append((mad, -y, -x))
                    actual = _search_tolerant(rows, template, region, threshold)
                    if not candidates:
                        self.assertEqual(actual, (None, 0.0, "not_found"))
                    else:
                        mad, y, x = min(candidates)
                        self.assertEqual(actual, (BBox(-x, -y, width, height), 1.0 - mad / 255.0, ""))
