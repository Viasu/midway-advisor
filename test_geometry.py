import unittest

from midway.capture.geometry import Display, Rect, WindowState, placement


class PlacementTests(unittest.TestCase):
    def setUp(self):
        self.screens = [
            Display(Rect(0,0,3840,2160), 1.25),
            Display(Rect(-2560,-300,2560,1440), 1.5),
            Display(Rect(0,-1080,1920,1080), 1.0),
        ]

    def test_negative_and_mixed_dpi(self):
        self.assertEqual(placement(Rect(-2300,-210,1500,950), self.screens, (304,200)),
                         (1,-1703,-228))
        self.assertEqual(placement(Rect(100,-920,1280,720), self.screens, (304,200)),
                         (2,1064,-908))
        self.assertEqual(placement(Rect(125,250,1000,600), self.screens, (304,200)),
                         (0,584,212))

    def test_spanning_clipping_and_hot_unplug(self):
        target = Rect(-1100, 120, 1900, 660)
        self.assertEqual(placement(target,self.screens,(328,200)), (1,-1193,-8))
        self.assertEqual(placement(target,self.screens[:1],(328,200)), (0,300,108))
        self.assertIsNone(placement(Rect(-400,300,200,600),self.screens,(328,200)))
        self.assertIsNone(placement(Rect(4000,300,1500,600),self.screens,(328,200)))
        # The visible right edge and top are clipped to the display.
        self.assertEqual(placement(Rect(2900,-90,2100,1300),self.screens,(328,200)),
                         (0,2732,12))

    def test_placement_keeps_card_on_client_and_one_screen(self):
        for ratio in (1,1.25,1.5,1.75,2):
            for x in range(-3100,3600,137):
                screens = [Display(Rect(-2560,-400,2560,1440),ratio), self.screens[0]]
                client = Rect(x,-35,1150,700)
                pos = placement(client,screens,(304,220))
                if pos is None:
                    continue
                idx, left, top = pos
                display = screens[idx]
                origin, scale = display.bounds, display.scale
                card = Rect(origin.x+round((left-origin.x)*scale), origin.y+round((top-origin.y)*scale),
                            round(304*scale),round(220*scale))
                self.assertEqual(card.intersection(client),card)
                self.assertEqual(card.intersection(origin),card)

    def test_crop_requires_matching_dimensions(self):
        state = WindowState(Rect(-1400,-50,800,600), Rect(-1401,-88,802,639),
                            Rect(-1410,-88,820,648),120,True,True)
        self.assertEqual(state.crop((802,639)),Rect(1,38,800,600))
        self.assertEqual(state.crop((820,648)),Rect(10,38,800,600))
        self.assertEqual(state.crop((800,600)),Rect(0,0,800,600))
        self.assertIsNone(state.crop((777,500)))
