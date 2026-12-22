import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QColor, QImage
from midway.vision.manifest import BBox
from midway.vision.miluantujian import equipment_signatures, text_aliases
from midway.vision.ocr_pipeline import OCRPipeline, OCRUnavailable, Region, load_profile


def box(x,y,w,h):
    return dict(x=x,y=y,width=w,height=h)


class FixtureOCR:
    def __init__(self):
        self.values = ["1900", "Ballista", "1800"]
        self.calls = 0

    def recognize(self, images, language):
        self.calls += 1
        return self.values[:len(images)]


class OCRPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.image = QImage(120, 80, QImage.Format.Format_RGB32)
        self.image.fill(QColor("white"))
        for x, y, c in ((2, 2, "red"), (10, 2, "green"), (30, 30, "blue")):
            self.image.setPixelColor(x, y, QColor(c))
            self.image.setPixelColor(x + 1, y + 1, QColor("black"))
        self.image.save(str(root / "ref.png"))
        def anchor(name,x,y,search):
            return dict(anchor_id=name,crop=box(x,y,2,2),search_region=search)
        profile = dict(reference="ref.png",language="en-US",layouts=[dict(
            scene="shop",layout_id="test",
            anchors=[anchor("a",2,2,box(0,0,9,9)),anchor("b",10,2,box(9,0,9,9))],
            fields=[dict(field="gold",box=box(20,10,20,8),minimum=0,maximum=50000)],
            slots=[dict(slot_id="offer.s1",anchor=anchor("slot",30,30,box(28,28,45,12)),
                        box=box(29,29,50,26),
                        fields=[dict(field="entity_id",box=box(32,32,30,8),aliases={"Ballista":"Ballista"}),
                                dict(field="price",box=box(32,43,30,8),minimum=0,maximum=50000)])])])
        self.path = root / "profile.json"
        self.path.write_text(json.dumps(profile),encoding="utf8")
        self.backend = FixtureOCR()
        self.pipeline = OCRPipeline(load_profile(self.path), self.backend)

    def test_catalog_aliases_expand_known_fields_without_retyping_shop_groups(self):
        profile = json.loads(self.path.read_text(encoding="utf8"))
        layout = profile["layouts"][0]
        layout["fields"].append(dict(field="hero_locked", box=box(40, 10, 20, 8), catalog_aliases="heroes"))
        slot = layout["slots"][0]
        slot["slot_id"] = "shop_group.s1"
        slot["fields"][0]["catalog_aliases"] = "equipment"
        self.path.write_text(json.dumps(profile), encoding="utf8")
        self.backend.values = ["1900", "风行者", "锻星炉", "1800"]
        pipeline = OCRPipeline(load_profile(self.path), self.backend)
        pipeline.submit(self.image, "source", 1)
        observed = {o.field: o.value for o in pipeline.submit(self.image, "source", 2).observations}
        self.assertEqual(observed, {"gold": 1900, "hero_locked": "windranger",
                                    "shop_group.s1.entity_id": "Starforge", "shop_group.s1.price": 1800})

    def test_catalog_image_rejects_flat_or_ambiguous_icon(self):
        region = Region("shop_group.s1.entity_id", BBox(0, 0, 8, 6), {}, None, None, catalog_image=True)
        art = QImage(8, 6, QImage.Format.Format_RGB32)
        art.fill(QColor("black"))
        self.assertIsNone(region.catalog_image_match(art))
        art.setPixelColor(0, 0, QColor("red"))
        signature = bytes([255, 0, 0] + [0, 0, 0] * 47)
        alternate = bytes([255, 255, 255] * 48)
        with patch("midway.vision.ocr_pipeline.equipment_signatures",
                   return_value=(("First", signature), ("Different", alternate))):
            self.assertEqual(region.catalog_image_match(art), "First")
        with patch("midway.vision.ocr_pipeline.equipment_signatures",
                   return_value=(("First", signature), ("Second", signature))):
            self.assertIsNone(region.catalog_image_match(art))
        self.assertEqual(len(equipment_signatures()), 183)
        self.assertEqual(len(text_aliases("souvenirs")), 186)

    def test_actual_anchors_and_fixture_ocr_two_frame_gate(self):
        first = self.pipeline.submit(self.image,"source",1)
        self.assertTrue(first.hide_overlay)
        self.assertEqual(len(first.pending),3)
        second = self.pipeline.submit(self.image,"source",2)
        self.assertEqual({o.field:o.value for o in second.observations},
                         {"gold":1900,"offer.s1.entity_id":"Ballista","offer.s1.price":1800})
        self.backend.values = ["19O0","Ballistx","1800"]
        third = self.pipeline.submit(self.image,"source",3)
        self.assertEqual({o.field:o.value for o in third.observations},{"offer.s1.price":1800})
        self.assertIn("gold:ocr_unmatched",self.pipeline.last_errors)

    def test_missing_slot_not_reused(self):
        self.pipeline.submit(self.image,"source",1)
        self.pipeline.submit(self.image,"source",2)
        self.image.setPixelColor(30,30,QColor("white"))
        self.image.setPixelColor(31,31,QColor("white"))
        result = self.pipeline.submit(self.image,"source",3)
        self.assertEqual({o.field for o in result.observations},{"gold"})

    def test_anchor_loss_hides_without_ocr(self):
        self.pipeline.submit(self.image,"source",1)
        self.image.setPixelColor(2,2,QColor("white"))
        before = self.backend.calls
        self.assertTrue(self.pipeline.submit(self.image,"source",2).hide_overlay)
        self.assertEqual(before,self.backend.calls)

    def test_layout_with_own_reference_uses_own_field_geometry(self):
        raw = json.loads(self.path.read_text())
        image = QImage(150, 80, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        for x in (110, 130):
            image.setPixelColor(x, 2, QColor("red"))
            image.setPixelColor(x + 1, 3, QColor("black"))
        image.save(str(self.path.parent / "secondary.png"))
        raw["layouts"].append(dict(
            scene="shop", layout_id="secondary", reference="secondary.png",
            anchors=[dict(anchor_id=str(x), crop=box(x, 2, 2, 2), search_region=box(x, 2, 2, 2))
                     for x in (110, 130)],
            fields=[dict(field="gold", box=box(125, 20, 20, 10), minimum=0, maximum=5000)],
        ))
        self.path.write_text(json.dumps(raw))
        pipeline = OCRPipeline(load_profile(self.path), self.backend)
        result = pipeline.submit(image, "secondary", 1, single_frame=True)
        self.assertEqual(result.layout_id, "secondary")
        self.assertEqual([(obs.value, obs.bbox) for obs in result.pending], [(1900, (125, 20, 20, 10))])

    def test_alias_conflict_rejected(self):
        raw = json.loads(self.path.read_text())
        raw["layouts"][0]["slots"][0]["fields"][0]["aliases"] = {"Ballista":"Ballista","ballista":"other"}
        self.path.write_text(json.dumps(raw))
        with self.assertRaises(ValueError):
            load_profile(self.path)

    def test_real_icon_match_conflicts_with_ocr(self):
        self.image.setPixelColor(70, 49, QColor("purple"))
        self.image.setPixelColor(71, 50, QColor("black"))
        self.image.copy(70, 49, 2, 2).save(str(self.path.parent / "icon.png"))
        raw = json.loads(self.path.read_text())
        fields = raw["layouts"][0]["slots"][0]["fields"]
        fields.append(dict(field="entity_id", box=box(70, 49, 2, 2),
                           icons=[dict(image="icon.png", value="Other")]))
        self.path.write_text(json.dumps(raw))
        pipeline = OCRPipeline(load_profile(self.path), self.backend)
        pipeline.submit(self.image, "source", 1)
        result = pipeline.submit(self.image, "source", 2)
        self.assertIn("offer.s1.entity_id", result.rejected)
        self.assertNotIn("offer.s1.entity_id", {o.field for o in result.observations})
        fields[-1]["icons"][0]["value"] = "Ballista"
        self.path.write_text(json.dumps(raw))
        pipeline = OCRPipeline(load_profile(self.path), self.backend)
        pipeline.submit(self.image, "source", 1)
        result = pipeline.submit(self.image, "source", 2)
        self.assertEqual({o.field:o.value for o in result.observations}["offer.s1.entity_id"], "Ballista")
