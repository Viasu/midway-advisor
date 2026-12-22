"""Explicit Windows OCR smoke check on a generated, non-game shop image."""
import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

from PySide6.QtGui import QImage, QColor
from .ocr_pipeline import OCRPipeline, load_profile


def box(x, y, width, height):
    return dict(x=x, y=y, width=width, height=height)


def create_fixture(root: Path):
    """Create synthetic calibration input; never represent this as game footage."""
    image_path = root / "synthetic_shop.png"
    powershell = """
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Drawing
$b=New-Object Drawing.Bitmap(1000,400)
$g=[Drawing.Graphics]::FromImage($b)
$f=New-Object Drawing.Font('Arial',36)
try {
 $g.Clear([Drawing.Color]::White)
 $g.DrawString('1900',$f,[Drawing.Brushes]::Black,20,20)
 $g.DrawString('Ballista',$f,[Drawing.Brushes]::Black,20,120)
 $g.DrawString('1800',$f,[Drawing.Brushes]::Black,20,220)
 $g.DrawString('06',$f,[Drawing.Brushes]::Black,550,20)
 $g.DrawString('02',$f,[Drawing.Brushes]::Black,550,120)
 $g.DrawString('05',$f,[Drawing.Brushes]::Black,550,220)
 $b.Save($env:MIDWAY_SYNTHETIC_IMAGE,[Drawing.Imaging.ImageFormat]::Png)
} finally {$f.Dispose();$g.Dispose();$b.Dispose()}
"""
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", powershell],
                   env=dict(os.environ, MIDWAY_SYNTHETIC_IMAGE=str(image_path.resolve())),
                   capture_output=True, check=True, timeout=12,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    image = QImage(str(image_path))
    for x, y, color in ((500, 5, "red"), (530, 5, "green"), (5, 100, "blue")):
        image.setPixelColor(x, y, QColor(color))
        image.setPixelColor(x+1, y+1, QColor("black"))
    if not image.save(str(image_path)):
        raise RuntimeError("无法保存合成 OCR 测试图")
    def anchor(name, x, y):
        return dict(anchor_id=name, crop=box(x,y,2,2), search_region=box(x-2,y-2,8,8))
    profile = dict(reference=image_path.name, language="en-US", layouts=[dict(
        scene="shop", layout_id="synthetic", anchors=[anchor("a",500,5),anchor("b",530,5)],
        fields=[dict(field="gold",box=box(0,0,400,90),minimum=0,maximum=50000),
                dict(field="room",box=box(540,10,200,80),minimum=0,maximum=16),
                dict(field="free_slots",box=box(540,110,200,80),minimum=0,maximum=24),
                dict(field="difficulty",box=box(540,210,200,80),minimum=1,maximum=10)],
        slots=[dict(slot_id="offer.s1",anchor=anchor("slot",5,100),box=box(0,95,400,220),
                    fields=[dict(field="entity_id",box=box(0,110,400,95),aliases={"Ballista":"Ballista"}),
                            dict(field="price",box=box(0,210,400,95),minimum=0,maximum=50000)])])])
    profile_path = root / "synthetic_profile.json"
    profile_path.write_text(json.dumps(profile, indent=2), encoding="utf8")
    return image_path, profile_path


def main():
    parser = argparse.ArgumentParser(description="使用合成画面实测本地 Windows OCR 与两帧确认")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="midway-ocr-check-") as folder:
        image_path, profile_path = create_fixture(Path(folder))
        pipeline = OCRPipeline(load_profile(profile_path))
        first = pipeline.submit(QImage(str(image_path)), "synthetic", 0)
        second = pipeline.submit(QImage(str(image_path)), "synthetic", 1)
        data = {obs.field: obs.value for obs in second.observations}
        expected = {"gold":1900, "room":6, "free_slots":2, "difficulty":5,
                    "offer.s1.entity_id":"Ballista", "offer.s1.price":1800}
        if first.observations or not first.hide_overlay or first.pending == () or data != expected:
            raise RuntimeError(f"合成 OCR 测试未通过：{data!r}，{pipeline.last_errors!r}")
        print(json.dumps(dict(first_pending=len(first.pending), accepted=data, synthetic=True)))


if __name__ == "__main__":
    main()
