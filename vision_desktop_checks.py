"""Exercise genuine Windows OCR, Qt playback, confirmation dialog and advice rendering."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox

from desktop import Preview


@unittest.skipUnless(os.name == "nt" and os.getenv("MIDWAY_NATIVE") == "1", "requires local Windows OCR and Qt")
class VisionDesktopChecks(unittest.TestCase):
    def test_ocr_review_and_replay(self):
        qt = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window = Preview("", settings_path=root / "settings.json")
            self.addCleanup(window.close)
            window.setWindowTitle("Midway Advisor · OCR 实机验证")
            window.show()
            window.activateWindow()
            window.vision_demo_button.click()
            self.assertIsNotNone(window.vision.pipeline)
            self.assertIn("合成 OCR 示例", window.info.text())

            def wait_for_result(frame):
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    qt.processEvents()
                    if window.vision.result and window.vision.result[1] == frame:
                        return window.vision.result[0]
                    QTest.qWait(30)
                self.fail(window.vision.summary())

            first = wait_for_result(1)
            self.assertFalse(first.observations)
            self.assertTrue(first.pending)
            window.step()
            second = wait_for_result(2)
            self.assertEqual({item.field: item.value for item in second.observations}, {
                "gold": 1900, "room": 6, "free_slots": 2, "difficulty": 5,
                "offer.s1.entity_id": "Ballista", "offer.s1.price": 1800})

            # Hero identity is deliberately missing in this synthetic shop image.
            # Exercise the real confirmation dialog to supply it manually.
            def confirm():
                dialog = qt.activeModalWidget()
                hero = dialog.findChild(QComboBox, "vision_hero")
                hero.setCurrentIndex(hero.findData("sniper"))
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

            QTimer.singleShot(100, confirm)
            window.vision_review.click()
            self.assertTrue(window.reviewed_result["reviewed_vision"])
            self.assertEqual(window.reviewed_result["advice"]["balance"], 100)
            window.raise_()
            window.activateWindow()
            overlay = window.replay_overlay
            deadline = time.monotonic() + 3
            while not overlay.isVisible() and time.monotonic() < deadline:
                QTest.qWait(50)
            self.assertTrue(overlay.isVisible(),
                            f"active={window.isActiveWindow()} area={window.area.size()} card={overlay.size()}")
            self.assertIn("已核对识别画面", overlay.labels[3].text())
            self.assertIn("Ballista", overlay.labels[0].text())
            evidence_dir = os.getenv("MIDWAY_TEST_EVIDENCE_DIR")
            if evidence_dir:
                output = Path(evidence_dir)
                output.mkdir(parents=True, exist_ok=True)
                self.assertTrue(window.grab().save(str(output / "ocr-reviewed-window.png")))
                self.assertTrue(overlay.grab().save(str(output / "ocr-reviewed-advice.png")))
            window.step()
            self.assertIsNone(window.reviewed_result)
            self.assertFalse(overlay.isVisible())
            window.close()


if __name__ == "__main__":
    unittest.main()
