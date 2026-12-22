"""Tests for automatic Dota 2 process detection and hero Build recommendations."""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import app
from desktop import Preview
from midway.capture.geometry import Rect, WindowState
from midway.capture.windows import Target, find_dota2_target, is_dota2_target
from midway.ui.overlay import lines
from midway.ui.settings import Settings, load_settings, save_settings
from midway.ui.vision_review import VisionReview
from midway.vision.recognition import RecognitionResult

_qt = QApplication.instance() or QApplication([])


class FakeDotaTarget:
    def __init__(self, hwnd: int, pid: int, title: str, process: str, width: int = 1920, height: int = 1080, visible: bool = True):
        self.hwnd = hwnd
        self.identity = (pid, 1, "SDL_app")
        self.title = title
        self.process = process
        self._width = width
        self._height = height
        self._visible = visible

    def inspect(self):
        rect = Rect(0, 0, self._width, self._height)
        return WindowState(rect, rect, rect, 96, True, self._visible)


class FakeProbePipeline:
    def __init__(self, hero_sequence: list[str | None], scene_sequence: list[str] | None = None):
        self.hero_sequence = list(hero_sequence)
        self.scene_sequence = list(scene_sequence or [])
        self.last_errors = ()
        self._idx = 0

    def reset(self):
        pass

    def submit(self, image, stream, ordinal):
        scene = self.scene_sequence[self._idx] if self._idx < len(self.scene_sequence) else "unknown"
        return RecognitionResult(stream, ordinal, scene, "layout" if scene != "unknown" else None, (), (), (), scene == "unknown")

    def probe_hero(self, image):
        hero = self.hero_sequence[self._idx] if self._idx < len(self.hero_sequence) else None
        self._idx += 1
        return hero


class DotaProcessDetectionTests(unittest.TestCase):
    def test_is_dota2_target_case_insensitive_basename(self):
        self.assertTrue(is_dota2_target(FakeDotaTarget(1, 100, "Dota 2", "dota2.exe")))
        self.assertTrue(is_dota2_target(FakeDotaTarget(2, 101, "Dota 2", r"C:\Steam\dota 2 beta\game\bin\win64\DOTA2.EXE")))
        self.assertFalse(is_dota2_target(FakeDotaTarget(3, 102, "Dota 2 - Chrome", "chrome.exe")))
        self.assertFalse(is_dota2_target(FakeDotaTarget(4, 103, "Notepad", "")))

    def test_find_dota2_target_prefers_largest_visible_client_area(self):
        other = FakeDotaTarget(1, 10, "Dota 2", "chrome.exe", 2560, 1440, True)
        small = FakeDotaTarget(2, 20, "Dota 2 Launcher", "dota2.exe", 400, 300, True)
        hidden = FakeDotaTarget(3, 20, "Dota 2", "dota2.exe", 3840, 2160, False)
        main = FakeDotaTarget(4, 20, "Dota 2", "dota2.exe", 2560, 1440, True)
        chosen = find_dota2_target([other, small, hidden, main])
        self.assertIs(chosen, main)
        self.assertIsNone(find_dota2_target([other]))


class AutoAttachSettingsTests(unittest.TestCase):
    def test_auto_attach_dota2_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            # Default True is omitted for backwards compatibility with existing schema checks.
            save_settings(Settings(toggle_hotkey="Ctrl+Alt+H", auto_attach_dota2=True), path)
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("auto_attach_dota2", raw)
            self.assertTrue(load_settings(path).auto_attach_dota2)

            # Explicit False is persisted and loaded back.
            save_settings(Settings(toggle_hotkey="Ctrl+Alt+H", auto_attach_dota2=False), path)
            raw2 = json.loads(path.read_text(encoding="utf-8"))
            self.assertIs(raw2.get("auto_attach_dota2"), False)
            self.assertFalse(load_settings(path).auto_attach_dota2)


class PreviewAutoDotaAndBuildTests(unittest.TestCase):
    def test_auto_attach_respects_manual_release_and_reattaches_new_hwnd(self):
        with tempfile.TemporaryDirectory() as folder:
            settings_path = Path(folder) / "settings.json"
            current = {"target": FakeDotaTarget(1001, 4242, "Dota 2", "dota2.exe", 1920, 1080)}
            w = Preview(
                "",
                settings_path=settings_path,
                auto_detect=True,
                dota_finder=lambda: current["target"],
                vision_profile_path=Path(folder) / "missing_profile.json",
            )
            self.addCleanup(w.close)
            class FakeWorker:
                def __init__(self, target, run_id):
                    self.target = target
                    self.run_id = run_id
                    self.error = None
                    self._alive = False
                    self.thread = self

                def start(self):
                    self._alive = True

                def stop(self):
                    self._alive = False

                def is_alive(self):
                    return self._alive

                def take(self):
                    return None

                def join(self):
                    self._alive = False

            with patch("midway.ui.external.Capture", FakeWorker):
                w.check_dota2_process()
                self.assertIs(w.pages.currentWidget(), w.external)
                self.assertIs(w.external.target, current["target"])
                self.assertTrue(w.external.capture.isChecked())
                self.assertIn("自动识别 Dota 2", w.external.name.text())

                # Manual release ignores the same HWND.
                w.release_external()
                self.assertIs(w.pages.currentWidget(), w.playback)
                self.assertEqual(w._ignored_dota_hwnd, 1001)
                w.check_dota2_process()
                self.assertIs(w.pages.currentWidget(), w.playback)

                # A new Dota 2 HWND attaches again.
                current["target"] = FakeDotaTarget(2002, 5353, "Dota 2", "dota2.exe", 1920, 1080)
                w.check_dota2_process()
                self.assertIs(w.pages.currentWidget(), w.external)
                self.assertEqual(w.external.target.hwnd, 2002)

    def test_hero_selector_produces_build_recommendation_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            w = Preview("", settings_path=Path(folder) / "settings.json")
            self.addCleanup(w.close)
            idx = w.hero_selector.findData("sniper")
            self.assertGreater(idx, 0)
            w.hero_selector.setCurrentIndex(idx)
            self.assertIsNotNone(w.auto_build_result)
            title, action, detail, footer = lines(w.auto_build_result)
            self.assertIn("狙击手", title)
            self.assertIn("推荐 Build ·", action)
            self.assertIn("开局纪念品：", detail)
            self.assertIn("核心成装", detail)
            self.assertIn("过渡组件", detail)
            self.assertIn("加点/技能", detail)
            self.assertIn("英雄 Build 推荐", footer)

            # Clearing selection clears the build recommendation.
            w.hero_selector.setCurrentIndex(0)
            self.assertIsNone(w.auto_build_result)

    def test_vision_probe_confirms_hero_in_two_frames_and_hides_in_combat(self):
        worker = VisionReview()
        self.addCleanup(worker.close)
        pipeline = FakeProbePipeline(["sniper", "sniper", None], ["unknown", "unknown", "combat"])
        worker.configure(pipeline)
        img = QImage(32, 32, QImage.Format.Format_RGB32)

        def feed_and_wait(frame_id: int):
            worker.feed(img, "dota2", frame_id)
            deadline = time.monotonic() + 2
            while worker.future is not None and time.monotonic() < deadline:
                worker.poll()
                time.sleep(0.01)

        feed_and_wait(1)
        self.assertIsNone(worker.hero)
        feed_and_wait(2)
        self.assertEqual(worker.hero, "sniper")

        with tempfile.TemporaryDirectory() as folder:
            w = Preview("", settings_path=Path(folder) / "settings.json")
            self.addCleanup(w.close)
            w.show()
            w.activateWindow()
            QTest.qWait(50)
            w.vision.hero = "sniper"
            w.refresh()
            self.assertEqual(w._auto_hero_id, "sniper")
            self.assertIsNotNone(w.auto_build_result)
            self.assertTrue(w.auto_build_result.get("auto_vision"))
            self.assertIn("自动识别英雄", lines(w.auto_build_result)[3])
            self.assertTrue(w.replay_overlay.isVisible())

            # Combat scene hides the auto build overlay card.
            w.vision.result = (RecognitionResult("dota2", 3, "combat", "layout", (), (), (), True), 3, ())
            w.refresh()
            self.assertFalse(w.replay_overlay.isVisible())


if __name__ == "__main__":
    unittest.main()
