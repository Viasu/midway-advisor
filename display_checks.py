"""Exercise real Qt windows on three simulated displays without changing Windows."""
import unittest
from dataclasses import replace
from pathlib import Path

from PySide6.QtWidgets import QApplication

from desktop import Preview, demo
from midway.capture.geometry import Rect, WindowState
from midway.ui.overlay import TEST_CARD


class MultiDisplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Qt uses ':' to separate platform arguments, including a Windows drive colon.
        config = Path("tests/displays.json")
        if not config.is_file():
            raise FileNotFoundError("请在 MidwayAdvisor 目录运行 display_checks")
        cls.qt = QApplication(["display_checks", "-platform", f"offscreen:configfile={config.as_posix()}"])

    def setUp(self):
        self.w = Preview("")
        self.w.pages.setCurrentWidget(self.w.external)
        self.w.show()
        self.addCleanup(self.w.close)
        self.qt.processEvents()
        self.overlay = self.w.overlay

    def draw(self, client, advice=TEST_CARD):
        state = WindowState(client,client,client,96,True,True)
        self.overlay.external(state,advice)
        self.qt.processEvents()
        return state

    def test_transition(self):
        self.assertEqual({s.name(): s.devicePixelRatio() for s in self.qt.screens()},
                         {"main":1.25,"left":1.5,"above":1.0})
        trajectory = [
            (150,130,"main",900,116),
            (-2300,-100,"left",-1793,-155),
            (50,-980,"above",1110,-968),
            (-1000,0,"left",-1193,-88),
            (210,150,"main",948,132),
        ]
        card = self.overlay
        for x,y,name,left,top in trajectory * 3:
            for _ in range(2):
                self.draw(Rect(x,y,1400,750))
                self.assertTrue(card.isVisible())
                self.assertEqual(card.screen().name(), name)
                self.assertEqual((card.x(),card.y(),card.width()),(left,top,328))
                self.assertGreaterEqual(card.height(),sum(label.heightForWidth(296) for label in card.labels))

    def test_small_hidden_and_content_change(self):
        self.draw(Rect(-800,0,320,200))
        self.assertFalse(self.overlay.isVisible())
        samples = list(demo())
        for index, width in [(0,328),(1,304),(2,304),(4,328)]:
            state = self.draw(Rect(-2200,-100,1400,750), samples[index][0])
            self.assertTrue(self.overlay.isVisible())
            self.assertEqual(self.overlay.width(),width)
            self.assertLessEqual(self.overlay.x()+width,-1399)
            for label in self.overlay.labels:
                self.assertGreaterEqual(label.height(),label.heightForWidth(label.width()))
        for state in (replace(state,focused=False),replace(state,visible=False)):
            self.overlay.external(state,TEST_CARD)
            self.assertFalse(self.overlay.isVisible())


if __name__ == "__main__":
    unittest.main()
