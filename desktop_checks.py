"""Run separately with the desktop dependencies. Set MIDWAY_NATIVE=1 for Windows checks."""
import ctypes
import json
import os
import tempfile
import unittest
import av
import urllib.request
from ctypes import wintypes
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

import app
from desktop import Preview, ThreadingHTTPServer, demo
from midway.capture.geometry import Rect, WindowState
from midway.capture.wgc import Capture
from midway.service import Run
from midway.ui.overlay import lines

qt = QApplication.instance() or QApplication([])


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.w = Preview("")
        self.w.show()
        self.w.activateWindow()
        QTest.qWait(100)
        self.addCleanup(self.w.close)

    def test_sequence(self):
        def replay():
            return [lines(result) if result else None for result, _ in demo()]
        first = replay()
        self.assertEqual(first, replay())
        self.assertIn("余 100", first[1][1])
        self.assertIn("余 1100", first[2][1])
        self.assertIn("差 700", first[2][2])
        self.assertIsNone(first[3])
        self.assertNotEqual(first[0][0], first[4][0])
        self.w.step()
        self.w.step()
        self.w.step()
        self.assertFalse(self.w.replay_overlay.isVisible())
        self.w.step()
        self.w.step()
        self.assertTrue(self.w.ended)
        self.w.toggle()
        self.assertEqual(self.w.index, 1)
        self.assertTrue(self.w.timer.isActive())

    def test_images(self):
        with tempfile.TemporaryDirectory() as folder:
            image = QImage(50, 40, QImage.Format.Format_RGB32)
            for i in (10, 2):
                image.fill(i)
                self.assertTrue(image.save(str(Path(folder)/f"{i}.png")))
            self.w.load(Path(folder))
            self.assertEqual(self.w.picture.toImage().pixel(0,0) & 255, 2)
            self.w.toggle()
            self.w.speed.setCurrentText("4×")
            self.assertEqual(self.w.timer.interval(), 250)
            self.w.toggle()
            self.assertFalse(self.w.timer.isActive())
            self.w.step()
            self.assertEqual(self.w.picture.toImage().pixel(0,0) & 255, 10)
            self.w.step()
            self.assertTrue(self.w.ended)
            self.w.load(Path(folder)/"missing.mp4")
            self.assertTrue(self.w.ended)
            self.assertIsNone(self.w.picture)
            self.assertFalse(self.w.replay_overlay.isVisible())

    def test_video(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"sample.mp4"
            with av.open(str(path), "w") as output:
                stream = output.add_stream("mpeg4", rate=25)
                stream.width, stream.height = 64, 48
                for i in range(4):
                    frame = av.VideoFrame(64, 48, "yuv420p")
                    for plane in frame.planes:
                        plane.update(bytes([60+i*20])*plane.buffer_size)
                    output.mux(stream.encode(frame))
                output.mux(stream.encode())
            self.w.load(path)
            self.assertEqual(self.w.index, 1)
            self.assertEqual(self.w.duration, 40)
            self.w.step()
            self.assertEqual(self.w.index, 2)
            self.w.toggle()
            QTest.qWait(350)
            self.assertTrue(self.w.ended)
            self.assertEqual(self.w.index, 4)
            self.assertFalse(self.w.playing)

    def test_http_binding(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with ThreadingHTTPServer(("127.0.0.1",0), app.Handler) as server:
            server.desktop_key = "test"
            server.bind_run = self.w.bound.emit
            Thread(target=server.serve_forever, daemon=True).start()

            def post(path, data):
                req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/{path}",
                    json.dumps(data).encode(), {"Content-Type":"application/json"})
                with opener.open(req, timeout=2) as response:
                    return json.load(response)

            try:
                other = post("run", {"desktop":"wrong"})
                QTest.qWait(60)
                self.assertIsNone(self.w.run)
                run = post("run", {"desktop":"test"})
                post("plan", dict(run,revision=1,hero="sniper",room=6,gold=1900,offers={"Ballista":1800}))
                QTest.qWait(100)
                self.assertEqual(self.w.run.id, run["run_id"])
                self.assertIn("余 100", self.w.replay_overlay.labels[1].text())
                post("plan", dict(run,revision=2,clear=True))
                QTest.qWait(100)
                self.assertFalse(self.w.replay_overlay.isVisible())
                post("end", other)
                post("end", run)
                QTest.qWait(100)
                self.assertIn("已断开", self.w.info.text())
                self.assertIn("手动控制台已关闭", self.w.area.text())
            finally:
                server.shutdown()

    def test_v05_fixes(self):
        # overlay.lines() safe fallback when target_id is missing from choices
        missing_target = {
            "hero": "狙击手",
            "room": 6,
            "revision": 1,
            "shop_revision": 1,
            "choices": [],
            "targets": ["Ballista"],
            "advice": {
                "scene": "shop",
                "target_id": "missing_slot",
                "action": "留钱",
                "reason": "测试原因",
                "cost": 1800,
                "balance": None,
            },
        }
        title, action, detail, footer = lines(missing_target)
        self.assertEqual(title, "狙击手 · R6")
        self.assertIn("1800 金", action)
        self.assertEqual(detail, "测试原因")

        # ExternalView recovery from capture failure via back_manual button and new manual revision
        class FakeTarget:
            hwnd = 12345
            identity = (9999, 1, "FakeWindow")
            title = "Fake Game Window"

            def inspect(self):
                rect = Rect(0, 0, 800, 600)
                return WindowState(rect, rect, rect, 96, True, True)

        self.w.attach(FakeTarget())
        run = Run(app.state)
        run.submit(dict(hero="sniper", room=6, revision=1, gold=1900, offers={"Ballista": 1800}))
        self.w.bind(run)

        def fail_capture():
            with patch.object(Capture, "_capture", side_effect=PermissionError()):
                self.w.external.capture.click()
                for _ in range(50):
                    QTest.qWait(20)
                    if self.w.external.failure:
                        break

        fail_capture()
        self.assertTrue(self.w.external.failure)
        self.assertTrue(self.w.external.back_manual.isVisible())
        self.assertFalse(self.w.external.capture.isChecked())
        self.assertFalse(self.w.overlay.isVisible())
        # Same manual revision keeps failure visible until user acts
        self.w.refresh()
        self.assertTrue(self.w.external.failure)
        self.assertTrue(self.w.external.back_manual.isVisible())
        # Recovery via back_manual button
        self.w.external.back_manual.click()
        self.assertIsNone(self.w.external.failure)
        self.assertFalse(self.w.external.back_manual.isVisible())

        # Recovery via new manual revision
        fail_capture()
        self.assertTrue(self.w.external.failure)
        self.assertTrue(self.w.external.back_manual.isVisible())
        run.submit(dict(hero="sniper", room=6, revision=2, gold=2100, offers={"Ballista": 1800}))
        self.w.refresh()
        self.assertIsNone(self.w.external.failure)
        self.assertFalse(self.w.external.back_manual.isVisible())

    @unittest.skipUnless(os.getenv("MIDWAY_NATIVE")=="1", "requires interactive Windows desktop")
    def test_native(self):
        user = ctypes.windll.user32
        user.WindowFromPoint.argtypes = [wintypes.POINT]
        user.WindowFromPoint.restype = wintypes.HWND
        user.GetForegroundWindow.restype = wintypes.HWND
        overlay = self.w.replay_overlay
        self.w.raise_()
        self.w.activateWindow()
        self.w.setWindowTitle("Midway Advisor · 点击激活以测试穿透")
        for _ in range(900):
            if overlay.isVisible() and user.GetForegroundWindow() == int(self.w.winId()):
                break
            QTest.qWait(100)
        QTest.qWait(1200)
        self.assertTrue(overlay.isVisible())
        self.assertEqual(user.GetForegroundWindow(), int(self.w.winId()))
        user.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        ratio = self.w.devicePixelRatioF()
        for y in (20, overlay.height()-20):
            local = overlay.mapTo(self.w, QPoint(30, y))
            self.assertIs(self.w.childAt(local), self.w.area)
            point = wintypes.POINT(round(local.x()*ratio), round(local.y()*ratio))
            self.assertTrue(user.ClientToScreen(int(self.w.winId()), ctypes.byref(point)))
            hit = user.WindowFromPoint(point)
            self.assertEqual(hit, int(self.w.winId()))
        old = overlay.mapToGlobal(QPoint())
        self.w.move(self.w.pos()+QPoint(25,10))
        QTest.qWait(100)
        self.assertEqual(overlay.mapToGlobal(QPoint())-old, QPoint(25,10))
        QTest.keyClick(self.w, Qt.Key.Key_H)
        self.assertFalse(overlay.isVisible())
        QTest.keyClick(self.w, Qt.Key.Key_H)
        self.assertTrue(overlay.isVisible())
        other = QWidget()
        self.addCleanup(other.close)
        other.show()
        other.activateWindow()
        QTest.qWait(150)
        self.assertFalse(overlay.isVisible())
        self.w.activateWindow()
        QTest.qWait(150)
        self.assertTrue(overlay.isVisible())
        self.w.showMinimized()
        QTest.qWait(100)
        self.assertFalse(overlay.isVisible())


if __name__ == "__main__":
    unittest.main()
