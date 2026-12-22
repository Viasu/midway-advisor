"""Offline, exact RGB anchor matching against explicitly annotated templates.

Uses the desktop dependency PySide6 only. Templates are user-supplied crops,
with a bounded region in a known reference resolution. Same-aspect scaling is
supported by nearest-neighbor resampling; other aspect ratios, animation,
antialiasing changes, color shifts and unmatched layouts require new templates.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from operator import sub
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from .manifest import BBox, VALID_SCENES
from .recognition import AnchorMatch, DetectedFrame, RecognitionGate


def _inside(box: BBox, width: int, height: int) -> bool:
    return box.x + box.width <= width and box.y + box.height <= height


def _rgb_rows(image: QImage) -> tuple[bytes, ...]:
    rgb = image.convertToFormat(QImage.Format.Format_RGB888)
    data = bytes(rgb.constBits())
    stride = rgb.bytesPerLine()
    length = rgb.width() * 3
    return tuple(data[y * stride:y * stride + length] for y in range(rgb.height()))


def _varied_pixels(rows: tuple[bytes, ...]) -> bool:
    first = rows[0][:3]
    return any(row != first * (len(row) // 3) for row in rows)


@dataclass(frozen=True)
class AnchorTemplate:
    scene: str
    layout_id: str
    anchor_id: str
    image: QImage
    reference_width: int
    reference_height: int
    search_region: BBox
    crop_x: int | None = None
    crop_y: int | None = None

    def __post_init__(self) -> None:
        if self.scene not in VALID_SCENES - {"unknown"} or not self.layout_id or not self.anchor_id:
            raise ValueError("模板必须标注已知场景、布局及锚点名称")
        if self.image.isNull() or min(self.image.width(), self.image.height()) < 2:
            raise ValueError("锚点模板尺寸过小或无法读取")
        if type(self.reference_width) is not int or type(self.reference_height) is not int or min(self.reference_width, self.reference_height) <= 0:
            raise ValueError("参考画面尺寸无效")
        if (not _inside(self.search_region, self.reference_width, self.reference_height)
                or self.image.width() > self.search_region.width or self.image.height() > self.search_region.height):
            raise ValueError("锚点模板或搜索区域超出参考画面")
        # Own a detached crop, independent of a decoder's mutable frame buffer.
        crop = self.image.convertToFormat(QImage.Format.Format_RGB888).copy()
        if not _varied_pixels(_rgb_rows(crop)):
            raise ValueError("纯色模板不包含可区分的锚点")
        object.__setattr__(self, "image", crop)

    @classmethod
    def from_crop(cls, *, scene: str, layout_id: str, anchor_id: str, reference: QImage,
                  crop: BBox, search_region: BBox) -> AnchorTemplate:
        if reference.isNull() or not _inside(crop, reference.width(), reference.height()):
            raise ValueError("模板裁剪超出参考画面")
        if (crop.x < search_region.x or crop.y < search_region.y
                or crop.x + crop.width > search_region.x + search_region.width
                or crop.y + crop.height > search_region.y + search_region.height):
            raise ValueError("模板裁剪不在指定搜索区域内")
        return cls(scene, layout_id, anchor_id,
                   reference.copy(crop.x, crop.y, crop.width, crop.height),
                   reference.width(), reference.height(), search_region,
                   crop_x=crop.x, crop_y=crop.y)


@dataclass(frozen=True)
class TemplateResult:
    anchors: tuple[AnchorMatch, ...]
    rejected: tuple[tuple[str, str, str, str], ...]


ASPECT_RATIO_TOLERANCE = 0.005


def _scaled_template(template: AnchorTemplate, frame_width: int, frame_height: int) -> tuple[QImage, BBox] | None:
    expected_ratio = template.reference_width / template.reference_height
    actual_ratio = frame_width / frame_height
    if abs(actual_ratio - expected_ratio) / expected_ratio > ASPECT_RATIO_TOLERANCE:
        return None
    scale = frame_width / template.reference_width
    region = template.search_region
    x, y = round(region.x * scale), round(region.y * scale)
    right = round((region.x + region.width) * scale)
    bottom = round((region.y + region.height) * scale)
    width = round(template.image.width() * scale)
    height = round(template.image.height() * scale)
    if min(width, height) < 2 or width > right - x or height > bottom - y:
        return None
    image = template.image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                                  Qt.TransformationMode.FastTransformation)
    return image, BBox(x, y, right - x, bottom - y)


def _search(rows: tuple[bytes, ...], template: tuple[bytes, ...], region: BBox,
            budget: int) -> tuple[BBox | None, str]:
    height, width_bytes = len(template), len(template[0])
    width = width_bytes // 3
    if not _varied_pixels(template):
        return None, "flat_after_scaling"
    # The most varied row cheaply eliminates candidates before full verification.
    probe_index = max(range(height), key=lambda i: len(set(template[i][x:x + 3]
                                                          for x in range(0, width_bytes, 3))))
    probe = template[probe_index]
    match = None
    checks = 0
    for y in range(region.y, region.y + region.height - height + 1):
        row = rows[y + probe_index]
        cursor = region.x * 3
        end = (region.x + region.width) * 3
        while (offset := row.find(probe, cursor, end)) >= 0:
            cursor = offset + 1
            if offset % 3:
                continue
            checks += 1
            if checks > budget:
                return None, "search_budget"
            if all(rows[y + dy][offset:offset + width_bytes] == expected
                   for dy, expected in enumerate(template)):
                if match is not None:
                    return None, "ambiguous"
                match = BBox(offset // 3, y, width, height)
    return (match, "") if match is not None else (None, "not_found")


def _lane_abs_difference(actual: int, expected: int, mask: int, guard: int) -> int:
    """Compute unsigned byte differences in independent 16-bit integer lanes."""
    delta = (actual | guard) - expected
    negative = (guard ^ (delta & guard)) >> 8
    return ((delta & mask) ^ (negative * 255)) + negative


def _mad(rows: tuple[bytes, ...], template: tuple[int, ...], width_bytes: int,
         mask: int, x: int, y: int, limit: float) -> float:
    height = len(template)
    total_channels = height * width_bytes
    max_diff = limit * total_channels
    diff = 0
    ox = x * 3
    guard = mask << 8
    for dy, expected in enumerate(template):
        actual = int.from_bytes(rows[y + dy][ox:ox + width_bytes], "little")
        # Split alternate bytes to leave a guard byte between independent lanes.
        even = _lane_abs_difference(actual & mask, expected & mask, mask, guard)
        odd = _lane_abs_difference((actual >> 8) & mask, (expected >> 8) & mask, mask, guard)
        diff += sum((even | (odd << 8)).to_bytes(width_bytes, "little"))
        if diff > max_diff:
            return diff / total_channels
    return diff / total_channels


def _pooled_rows(rows: tuple[bytes, ...], region: BBox, step: int) -> tuple[tuple[int, ...], ...]:
    """Sum complete 4x4 RGB blocks at each legal grid position in the region."""
    if min(region.width, region.height) < 4:
        return ()
    horizontal = [tuple(sum(row[x * 3:(x + 4) * 3])
                        for x in range(region.x, region.x + region.width - 3, step))
                  for row in rows[region.y:region.y + region.height]]
    return tuple(tuple(a + b + c + d for a, b, c, d in zip(*horizontal[y:y + 4]))
                 for y in range(0, region.height - 3, step))


def _coarse_difference(pooled: tuple[tuple[int, ...], ...],
                       template: tuple[tuple[int, ...], ...],
                       x: int, y: int, limit: float) -> int:
    """Lower bound on full SAD by the triangle inequality within each block."""
    total = 0
    for dy, expected in enumerate(template):
        candidate = pooled[y + 2 * dy][x:x + 2 * len(expected):2]
        total += sum(map(abs, map(sub, candidate, expected)))
        if total > limit:
            break
    return total


def _search_tolerant(rows: tuple[bytes, ...], template: tuple[bytes, ...], region: BBox,
                     max_mad: float, expected_x: int | None = None,
                     expected_y: int | None = None) -> tuple[BBox | None, float, str]:
    height, width_bytes = len(template), len(template[0])
    width = width_bytes // 3
    if not _varied_pixels(template):
        return None, 0.0, "flat_after_scaling"
    packed = tuple(int.from_bytes(row, "little") for row in template)
    mask = int.from_bytes(b"\xff\x00" * ((width_bytes + 1) // 2), "little")
    # Check the nominal reference position first (fast path for static HUD anchors).
    if (expected_x is not None and expected_y is not None
            and region.x <= expected_x <= region.x + region.width - width
            and region.y <= expected_y <= region.y + region.height - height):
        d = _mad(rows, packed, width_bytes, mask, expected_x, expected_y, max_mad)
        if d <= max_mad:
            return BBox(expected_x, expected_y, width, height), max(0.0, 1.0 - d / 255.0), ""
    best_box = None
    best_mad = max_mad
    step = 2
    coarse_template = _pooled_rows(template, BBox(0, 0, width, height), 4)
    coarse_frame = _pooled_rows(rows, region, step) if coarse_template else ()
    channels = height * width_bytes
    for y in range(region.y, region.y + region.height - height + 1, step):
        for x in range(region.x, region.x + region.width - width + 1, step):
            if coarse_template:
                lower = _coarse_difference(coarse_frame, coarse_template,
                                           (x - region.x) // step, (y - region.y) // step,
                                           best_mad * channels)
                if lower / channels > best_mad:
                    continue
            d = _mad(rows, packed, width_bytes, mask, x, y, best_mad)
            if d <= best_mad:
                best_mad = d
                best_box = BBox(x, y, width, height)
    if best_box is not None:
        return best_box, max(0.0, 1.0 - best_mad / 255.0), ""
    return None, 0.0, "not_found"


def detect_anchors(frame: QImage, templates: tuple[AnchorTemplate, ...], *,
                   max_candidates: int = 20_000,
                   max_mad: float = 0.0) -> TemplateResult:
    """Find at most one unique exact match (or MAD <= max_mad when specified) in each region.

    A score of 1.0 records pixel equality only, not calibrated confidence in
    game semantics. Duplicate declarations for one anchor are rejected, since
    they otherwise could produce misleading corroboration.
    """
    if frame.isNull() or type(max_candidates) is not int or max_candidates < 1 or max_mad < 0:
        raise ValueError("画面或搜索预算无效")
    rows = _rgb_rows(frame)
    keys = [(template.scene, template.layout_id, template.anchor_id) for template in templates]
    if len(keys) != len(set(keys)):
        raise ValueError("同一场景和布局内包含重复锚点模板")
    anchors = []
    rejected = []
    for key, template in zip(keys, templates):
        scaled = _scaled_template(template, frame.width(), frame.height())
        if scaled is None:
            rejected.append((*key, "unsupported_resolution"))
            continue
        image, region = scaled
        if max_mad > 0.0:
            scale = frame.width() / template.reference_width
            ex = round(template.crop_x * scale) if template.crop_x is not None else None
            ey = round(template.crop_y * scale) if template.crop_y is not None else None
            match, score, reason = _search_tolerant(rows, _rgb_rows(image), region, max_mad, ex, ey)
            if match is None:
                rejected.append((*key, reason))
            else:
                anchors.append(AnchorMatch(*key, match, score))
        else:
            match, reason = _search(rows, _rgb_rows(image), region, max_candidates)
            if match is None:
                rejected.append((*key, reason))
            else:
                anchors.append(AnchorMatch(*key, match, 1.0))
    return TemplateResult(tuple(anchors), tuple(rejected))


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线核对画面场景锚点")
    parser.add_argument("--templates", required=True, type=Path, help="模板裁剪及搜索区域 JSON")
    parser.add_argument("frames", nargs="+", type=Path, help="按原顺序提供截图或相邻视频帧")
    args = parser.parse_args(argv)
    rows = json.loads(args.templates.read_text(encoding="utf8"))
    if not isinstance(rows, list) or not rows:
        parser.error("模板文件必须包含至少一个模板")
    images = {}
    templates = []
    try:
        for row in rows:
            path = args.templates.parent / row["reference"]
            if path not in images:
                images[path] = QImage(str(path))
            templates.append(AnchorTemplate.from_crop(
                scene=row["scene"], layout_id=row["layout_id"], anchor_id=row["anchor_id"],
                reference=images[path], crop=BBox(**row["crop"]), search_region=BBox(**row["search_region"])))
        gate = RecognitionGate()
        results = []
        for number, path in enumerate(args.frames):
            frame = QImage(str(path))
            detected = detect_anchors(frame, tuple(templates))
            recognized = gate.submit(DetectedFrame("offline", number, frame.width(), frame.height(), detected.anchors),
                                     single_frame=len(args.frames) == 1)
            results.append(dict(frame=str(path), detection=asdict(detected), recognition=asdict(recognized)))
    except (KeyError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
