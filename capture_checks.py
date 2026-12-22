"""External capture integration tests. Only captures a solid-color child process."""
import ctypes as ct
import multiprocessing
import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from ctypes import wintypes as wt

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QLabel

from desktop import Preview
from midway.capture.wgc import Capture, black_frame
from midway.service import Run
from midway.ui.external import save_png
from sync_data import read


def fixture(pipe):
    qt = QApplication([])
    w = QLabel()
    other = QLabel("Focus test")
    w.setWindowTitle("Midway WGC test target")
    w.setStyleSheet("background:#19735a")
    w.setGeometry(80, 100, 860, 525)
    w.show()

    def command():
        try:
            while pipe.poll():
                name, *args = pipe.recv()
                if name == "color":
                    w.setStyleSheet("background:"+args[0])
                elif name == "geometry":
                    w.setGeometry(*args)
                elif name == "minimize":
                    w.showMinimized()
                elif name == "maximize":
                    w.showMaximized()
                elif name == "restore":
                    w.showNormal()
                    w.activateWindow()
                elif name == "blur":
                    other.show()
                    other.activateWindow()
                elif name == "borderless":
                    other.setText("")
                    other.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
                    other.setWindowTitle(w.windowTitle())
                    other.setStyleSheet("background:#763f97")
                    other.setGeometry(110,190,640,480)
                    other.show()
                    pipe.send(int(other.winId()))
                elif name == "close":
                    other.close()
                    w.close()
                    return
        except (EOFError, BrokenPipeError):
            timer.stop()
            other.close()
            w.close()

    timer = QTimer()
    timer.timeout.connect(command)
    timer.start(15)
    pipe.send(int(w.winId()))
    qt.exec()


class ImageTests(unittest.TestCase):
    def test_black_and_png(self):
        image = QImage(681,387,QImage.Format.Format_RGB32)
        image.fill(0)
        self.assertTrue(black_frame(image))
        image.fill(0xff19735a)
        self.assertFalse(black_frame(image))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"回放.png"
            save_png(image, path)
            self.assertEqual(QImage(str(path)), image)
            with self.assertRaises(OSError):
                save_png(image, Path(folder)/"missing"/"image.png")


@unittest.skipUnless(os.getenv("MIDWAY_NATIVE") == "1" and os.name == "nt", "Windows + MIDWAY_NATIVE=1")
class WindowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def wait(self, predicate, seconds=7):
        deadline = time.monotonic()+seconds
        while time.monotonic() < deadline:
            self.qt.processEvents()
            if predicate():
                return
            time.sleep(.012)
        self.fail(f"Timeout: {self.view.info.text()} / {self.view.area.text()}")

    def setUp(self):
        from midway.capture.windows import candidates
        self.w = Preview("")
        self.view = self.w.external
        self.w.show()
        self.addCleanup(self.w.close)
        self.pipe, child = multiprocessing.Pipe()
        self.proc = multiprocessing.Process(target=fixture, args=(child,))
        self.proc.start()
        child.close()
        self.addCleanup(self.cleanup_target)
        self.assertTrue(self.pipe.poll(12))
        handle = self.pipe.recv()
        choices = candidates()
        self.assertNotIn(int(self.w.winId()), [t.hwnd for t in choices])
        self.target = next(t for t in choices if t.hwnd == handle and t.identity[0] == self.proc.pid)
        def pick():
            picker = self.qt.activeModalWidget()
            picker.query.setText(f"PID {self.proc.pid} / {handle:X}")
            if picker.selected() == self.target:
                picker.confirm.click()
            else:
                picker.reject()

        QTimer.singleShot(60, pick)
        self.w.choose()
        self.assertEqual(self.view.target,self.target)
        self.assertIsNone(self.view.worker)
        self.assertIsNone(self.view.frame)
        self.assertFalse(self.view.save.isEnabled())

    def cleanup_target(self):
        if self.proc.is_alive():
            try:
                self.pipe.send(("close",))
            except BrokenPipeError:
                pass
        self.pipe.close()
        self.proc.join(3)
        if self.proc.is_alive():
            self.proc.terminate()
            self.proc.join(3)
            self.fail("Test target did not shut down")

    def wait_color(self, color, **kw):
        def ready():
            f = self.view.frame
            if f is None:
                return False
            return f.image.pixelColor(f.image.width()//2, f.image.height()//2).name() == color
        self.wait(ready, **kw)
        frame = self.view.frame
        self.assertEqual(frame.window_id, self.target.hwnd)
        self.assertEqual(frame.client.size, self.target.inspect().client.size)
        self.assertEqual(frame.client.size,(frame.image.width(),frame.image.height()))
        self.assertTrue(self.view.save.isEnabled())
        self.assertEqual(self.view.area.pixmap().devicePixelRatio(),self.view.area.devicePixelRatioF())
        return frame

    def test_capture(self):
        self.assertIsNone(replace(self.target,identity=(0,0,"invalid")).inspect())
        self.view.capture.click()
        first = self.wait_color("#19735a")
        for y in (0,first.image.height()-1):
            self.assertEqual(first.image.pixelColor(50,y).name(), "#19735a")
        print("client",first.client,first.dpi,"DPI",flush=True)
        self.pipe.send(("geometry", 200,170,711,428))
        self.wait(lambda: self.view.frame and self.view.frame.client.size != first.client.size)
        changed = self.wait_color("#19735a")
        self.assertGreater(changed.frame_id, first.frame_id)
        self.pipe.send(("color","#000000"))
        self.wait(lambda: self.view.frame is None and "黑帧" in self.view.area.text())
        self.assertFalse(self.view.save.isEnabled())
        self.pipe.send(("color","#2854ac"))
        self.wait_color("#2854ac")
        with tempfile.TemporaryDirectory() as folder:
            saved = Path(folder)/"sample.png"
            with patch("midway.ui.external.QFileDialog.getSaveFileName",return_value=(str(saved),"")):
                self.view.save.click()
            self.assertEqual(QImage(str(saved)), self.view.frame.image)
        worker = self.view.worker
        self.pipe.send(("minimize",))
        self.wait(lambda: not worker.thread.is_alive() and self.view.worker is None)
        self.assertIsNone(self.view.frame)
        self.assertFalse(self.w.overlay.isVisible())
        self.pipe.send(("restore",))
        after = self.wait_color("#2854ac")
        self.assertNotEqual(first.run_id, after.run_id)
        worker = self.view.worker
        self.pipe.send(("close",))
        self.wait(lambda: self.view.target is None and not worker.thread.is_alive())
        self.assertIsNone(self.view.frame)
        self.assertFalse(self.w.overlay.isVisible())
        self.assertFalse(self.view.save.isEnabled())

    def test_denied_and_rebind(self):
        QTimer.singleShot(60, lambda: self.qt.activeModalWidget().reject())
        self.w.choose()
        self.assertEqual(self.view.target,self.target)
        with patch.object(Capture, "_capture", side_effect=PermissionError()):
            self.view.capture.click()
            self.wait(lambda: self.view.failure)
            self.assertIn("拒绝",self.view.area.text())
            self.assertFalse(self.view.capture.isChecked())
            self.assertIsNone(self.view.frame)
        self.view.capture.click()
        self.wait_color("#19735a")
        worker = self.view.worker
        self.w.attach(self.target)
        self.assertIsNone(self.view.frame)
        self.wait(lambda: not worker.thread.is_alive())
        self.assertIsNone(worker.take())
        self.view.capture.click()
        self.wait_color("#19735a")
        worker = self.view.worker
        self.view.release.click()
        self.wait(lambda: not worker.thread.is_alive())
        self.assertIsNone(self.view.target)
        self.assertIs(self.w.pages.currentWidget(), self.w.playback)

    def test_maximize_and_same_title(self):
        from midway.capture.windows import candidates
        self.view.capture.click()
        initial = self.wait_color("#19735a")
        self.pipe.send(("maximize",))
        self.wait(lambda: self.view.frame and self.view.frame.client.size != initial.client.size)
        large = self.wait_color("#19735a")
        print("maximized",large.client,flush=True)
        self.pipe.send(("restore",))
        self.wait(lambda: self.view.frame and self.view.frame.client.size == initial.client.size)
        self.pipe.send(("borderless",))
        self.wait(lambda: self.pipe.poll())
        handle = self.pipe.recv()
        other = next(t for t in candidates() if t.hwnd == handle and t.identity[0] == self.proc.pid)
        self.assertEqual(other.title, self.target.title)
        self.assertNotEqual(other.hwnd, self.target.hwnd)
        first = self.view.worker
        self.w.attach(other)
        self.assertIsNone(self.view.frame)
        self.assertFalse(self.view.capture.isChecked())
        self.view.capture.click()
        self.target = other
        frame = self.wait_color("#763f97")
        self.assertFalse(first.thread.is_alive())
        self.assertNotEqual(initial.run_id, frame.run_id)
        self.assertEqual(frame.image.pixelColor(0,0).name(), "#763f97")
        self.view.capture.click()
        self.assertIsNone(self.view.frame)
        self.assertFalse(self.view.save.isEnabled())

    def test_repeated_stop_and_host_close(self):
        kernel = ct.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wt.HANDLE
        proc = wt.HANDLE(kernel.GetCurrentProcess())
        counts = []
        for _ in range(12):
            self.view.capture.click()
            self.wait_color("#19735a")
            worker = self.view.worker
            self.view.capture.click()
            self.wait(lambda: not worker.thread.is_alive())
            self.assertIsNone(worker.take())
            self.assertIsNone(worker.error)
            self.assertIsNone(self.view.frame)
            count = wt.DWORD()
            self.assertTrue(kernel.GetProcessHandleCount(proc,ct.byref(count)))
            counts.append(count.value)
        print("handles after stops",counts,flush=True)
        # Ignore initial Qt/driver warmup, but reject a per-session leak.
        self.assertLess(counts[-1]-counts[2], 8)
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, {self.proc.pid})
        self.view.capture.click()
        self.wait(lambda: self.view.worker is not None)
        worker = self.view.worker
        self.w.close()
        self.assertFalse(worker.thread.is_alive())

    @unittest.skipUnless(os.getenv("MIDWAY_ENDURANCE_SECONDS"), "set MIDWAY_ENDURANCE_SECONDS for a timed capture run")
    def test_endurance(self):
        seconds = float(os.environ["MIDWAY_ENDURANCE_SECONDS"])
        self.assertGreaterEqual(seconds, 10)
        kernel = ct.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wt.HANDLE
        proc = wt.HANDLE(kernel.GetCurrentProcess())
        psapi = ct.WinDLL("psapi")

        class Counters(ct.Structure):
            _fields_ = [("cb", wt.DWORD), ("faults", wt.DWORD)] + [(name, ct.c_size_t) for name in
                        ("peak_working", "working", "quota_peak_paged", "quota_paged", "quota_peak_nonpaged",
                         "quota_nonpaged", "pagefile", "peak_pagefile")]

        def resources():
            count = wt.DWORD()
            self.assertTrue(kernel.GetProcessHandleCount(proc, ct.byref(count)))
            counter = Counters()
            counter.cb = ct.sizeof(counter)
            self.assertTrue(psapi.GetProcessMemoryInfo(proc, ct.byref(counter), counter.cb))
            return count.value, round(counter.working/1024**2, 1), round(counter.pagefile/1024**2, 1)

        self.view.capture.click()
        self.wait_color("#19735a")
        worker = self.view.worker
        run = Run(read())
        self.w.bind(run)
        start = time.monotonic()
        latency, samples = [], []
        colors = ("#1675ab", "#19735a")
        revision = 0
        while time.monotonic() - start < seconds:
            color = colors[revision % 2]
            revision += 1
            changed = time.monotonic()
            self.pipe.send(("color", color))
            frame = self.wait_color(color, seconds=5)
            latency.append((time.monotonic()-changed)*1000)
            self.assertEqual(frame.run_id, worker.run_id)
            result = run.submit(dict(hero="sniper", room=6, gold=1900, free_slots=2,
                                     offers={"Ballista":1800}, revision=revision))
            self.assertEqual(result["advice"]["balance"], 100)
            if revision % 10 == 1:
                samples.append(resources())
            self.qt.processEvents()
            time.sleep(.30)
        elapsed = time.monotonic()-start
        samples.append(resources())
        self.assertIsNone(worker.error)
        self.view.capture.click()
        self.wait(lambda: not worker.thread.is_alive())
        self.assertFalse(worker.thread.is_alive())
        percentile = sorted(latency)[max(0, round(len(latency)*.95)-1)]
        peaks = tuple(max(sample[column] for sample in samples) for column in range(3))
        print(f"Endurance {elapsed:.1f}s, {len(latency)} updates, color-to-preview p95 {percentile:.1f} ms, "
              f"(handles, working MiB, committed MiB) first={samples[0]} peak={peaks} last={samples[-1]}", flush=True)

    def test_focus_and_exclusion(self):
        self.view.test.click()
        self.view.capture.click()
        self.wait_color("#19735a")
        overlay = self.w.overlay
        print("Activate 'Midway WGC test target' if it is in the background.",flush=True)
        self.wait(lambda: overlay.isVisible() and self.target.inspect().focused, 75)

        def card_rect():
            from midway.capture.geometry import Rect
            raw = wt.RECT()
            self.assertTrue(ct.windll.user32.GetWindowRect(wt.HWND(int(overlay.winId())), ct.byref(raw)))
            return Rect(raw.left,raw.top,raw.right-raw.left,raw.bottom-raw.top)

        def check_position():
            card = card_rect()
            c = self.target.inspect().client
            self.assertEqual(c.intersection(card), card)
            gap = round(12*overlay.devicePixelRatioF())
            self.assertAlmostEqual(card.y-c.y, gap, delta=2)
            self.assertAlmostEqual(c.x+c.width-card.x-card.width, gap, delta=2)
            return card

        before = check_position()
        self.pipe.send(("geometry", 140,175,970,600))
        self.wait(lambda: card_rect().x != before.x and self.view.frame and
                  self.view.frame.client == self.target.inspect().client)
        self.assertTrue(overlay.isVisible())
        card = check_position()
        self.pipe.send(("color","#1675ab"))
        f = self.wait_color("#1675ab")
        self.assertTrue(overlay.isVisible())
        # The entire region behind the on-screen advice must still be the fixture color.
        x,y = card.x-f.client.x, card.y-f.client.y
        area = f.image.copy(x,y,card.width,card.height)
        expected = QImage(area.size(),area.format())
        expected.fill(0xff1675ab)
        self.assertEqual(area,expected)
        run = Run(read())
        run.submit(dict(hero="sniper",room=6,gold=1900,offers={"Ballista":1800},revision=1))
        self.w.bind(run)
        self.wait(lambda: overlay.isVisible() and "余 100" in overlay.labels[1].text())
        self.assertFalse(self.view.test.isChecked())
        check_position()
        run.submit(dict(revision=2,clear=True))
        self.wait(lambda: not overlay.isVisible())
        run.submit(dict(hero="sniper",room=13,gold=1900,missing=True,life=800,
                        offers={"Ballista":1800},revision=3))
        self.wait(lambda: overlay.isVisible() and "差 700" in overlay.labels[2].text())
        self.pipe.send(("color","#000000"))
        self.wait(lambda: "黑帧" in self.view.area.text())
        self.assertFalse(overlay.isVisible())
        # Minimizing the controller must not minimize the target's tool window.
        self.w.showMinimized()
        self.pipe.send(("color","#892d60"))
        self.wait_color("#892d60")
        self.assertTrue(overlay.isVisible())
        self.assertTrue(self.w.isMinimized())
        self.assertTrue(self.target.inspect().focused)
        self.assertTrue(ct.windll.user32.IsWindowVisible(wt.HWND(int(overlay.winId()))))
        times = []
        for _ in range(20):
            start = time.monotonic()
            self.pipe.send(("blur",))
            self.wait(lambda: not self.target.inspect().focused and not overlay.isVisible(), 2)
            times.append((time.monotonic()-start)*1000)
            self.pipe.send(("restore",))
            self.wait(lambda: self.target.inspect().focused and overlay.isVisible(), 2)
        p95 = sorted(times)[18]
        print("20 focus switches, command to hidden p95 (ms)",round(p95), flush=True)
        self.assertLessEqual(p95,150)
        worker = self.view.worker
        self.w.close()
        self.assertFalse(worker.thread.is_alive())


if __name__ == "__main__":
    unittest.main()
