"""Offline region OCR using an explicit, user-calibrated layout profile."""
from __future__ import annotations

import argparse
import atexit
import json
import os
import re
import subprocess
import tempfile
import threading
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage

from .manifest import BBox, NON_NEGATIVE_INT_FIELDS
from .miluantujian import ICON_HEIGHT, ICON_WIDTH, equipment_signatures, text_aliases
from .recognition import (
    DetectedFrame, FieldCandidate, RecognitionGate, RecognitionResult, SlotRegion,
)
from .templates import AnchorTemplate, detect_anchors, _rgb_rows, _varied_pixels


class OCRUnavailable(RuntimeError):
    pass


class WindowsOCR:
    """Batch local OCR through a persistent Windows PowerShell 5.1 WinRT worker.

    Keeping one worker process warm avoids paying PowerShell/WinRT cold-start
    overhead (~350-450 ms) on every frame and every OCR language switch.
    """

    def __init__(self, *, persistent: bool = True):
        self._persistent = persistent
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        if persistent:
            atexit.register(self.close)

    def _start_worker(self) -> subprocess.Popen[bytes]:
        worker_script = Path(__file__).with_name("windows_ocr_worker.ps1")
        try:
            return subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(worker_script),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as error:
            raise OCRUnavailable(f"Windows OCR 无法启动：{error}") from error

    def close(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write(b'{"quit":true}\n')
                proc.stdin.flush()
                proc.stdin.close()
                proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _recognize_persistent(self, paths: list[str], language: str) -> list[str]:
        payload = (json.dumps({"language": language, "paths": paths}) + "\n").encode("utf8")
        with self._lock:
            for attempt in range(2):
                if self._proc is None or self._proc.poll() is not None:
                    self._proc = self._start_worker()
                proc = self._proc
                assert proc.stdin is not None and proc.stdout is not None
                try:
                    proc.stdin.write(payload)
                    proc.stdin.flush()
                    raw_line = proc.stdout.readline()
                except OSError as error:
                    self._proc = None
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    if attempt == 0:
                        continue
                    raise OCRUnavailable(f"Windows OCR 工作进程中断：{error}") from error
                if not raw_line:
                    stderr_text = ""
                    try:
                        if proc.stderr is not None:
                            stderr_text = proc.stderr.read().decode("utf8", errors="replace").strip()
                    except Exception:
                        pass
                    self._proc = None
                    if attempt == 0:
                        continue
                    raise OCRUnavailable(stderr_text or "Windows OCR 工作进程已退出")
                try:
                    resp = json.loads(raw_line.decode("utf-8-sig"))
                except (UnicodeError, ValueError) as error:
                    raise OCRUnavailable("OCR 返回格式无效") from error
                if not isinstance(resp, dict) or not resp.get("ok"):
                    raise OCRUnavailable(str(resp.get("error") if isinstance(resp, dict) else "Windows OCR 失败"))
                values = resp.get("texts")
                if not isinstance(values, list) or len(values) != len(paths) or not all(isinstance(v, str) for v in values):
                    raise OCRUnavailable("OCR 返回的区域数量不一致")
                return values
        raise OCRUnavailable("Windows OCR 不可用")

    def recognize(self, images: list[QImage], language: str) -> list[str]:
        if not images:
            return []
        with tempfile.TemporaryDirectory(prefix="midway-ocr-") as folder:
            root = Path(folder)
            paths = []
            for index, image in enumerate(images):
                path = root / f"{index}.png"
                if not image.save(str(path), "PNG"):
                    raise OCRUnavailable("无法编码本地 OCR 区域")
                paths.append(str(path))
            if self._persistent and Path(__file__).with_name("windows_ocr_worker.ps1").is_file():
                return self._recognize_persistent(paths, language)
            input_file = root / "regions.json"
            input_file.write_text(json.dumps(paths), encoding="utf8")
            try:
                script = Path(__file__).with_name("windows_ocr.ps1").read_text(encoding="utf-8-sig")
                env = dict(os.environ, MIDWAY_OCR_INPUT=str(input_file), MIDWAY_OCR_LANGUAGE=language)
                result = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                     "& {" + script + "} $env:MIDWAY_OCR_INPUT $env:MIDWAY_OCR_LANGUAGE"],
                    capture_output=True, timeout=12, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                raise OCRUnavailable(f"Windows OCR 无法运行：{error}") from error
            if result.returncode:
                raise OCRUnavailable(result.stderr.decode("utf8", errors="replace").strip() or "Windows OCR 失败")
            try:
                values = json.loads(result.stdout.decode("utf-8-sig"))
            except (UnicodeError, ValueError) as error:
                raise OCRUnavailable("OCR 返回格式无效") from error
            if not isinstance(values, list) or len(values) != len(images) or not all(isinstance(v, str) for v in values):
                raise OCRUnavailable("OCR 返回的区域数量不一致")
            return values

def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0x3000 <= code <= 0x303F
        or 0xFF00 <= code <= 0xFFEF
    )


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _normalize_cjk(text: str) -> str:
    """Collapse whitespace around CJK characters while keeping English word gaps."""
    base = _normalize(text)
    if not any(_is_cjk(ch) for ch in base):
        return base
    out = []
    for i, ch in enumerate(base):
        if ch == " ":
            prev_ch = base[i - 1] if i > 0 else ""
            next_ch = base[i + 1] if i + 1 < len(base) else ""
            if _is_cjk(prev_ch) or _is_cjk(next_ch):
                continue
        out.append(ch)
    return "".join(out)


def _preprocess_crop(image: QImage, mode: str | None) -> QImage:
    if not mode or image.isNull():
        return image
    if mode == "upscale":
        return image.scaled(
            image.width() * 2,
            image.height() * 2,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    if mode == "text_dark_bg":
        scaled = image.scaled(
            image.width() * 2,
            image.height() * 2,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ).convertToFormat(QImage.Format.Format_RGB32)
        scaled.invertPixels()
        return scaled
    if mode == "gold_number":
        scaled = image.scaled(
            image.width() * 2,
            image.height() * 2,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ).convertToFormat(QImage.Format.Format_RGB32)
        w, h = scaled.width(), scaled.height()
        out = QImage(w, h, QImage.Format.Format_RGB32)
        for y in range(h):
            for x in range(w):
                c = scaled.pixelColor(x, y)
                lum = int(0.45 * c.red() + 0.45 * c.green() + 0.10 * c.blue())
                val = 0 if lum >= 115 else 255
                out.setPixelColor(x, y, QColor(val, val, val))
        return out
    return image


VALID_PREPROCESS_MODES = frozenset({"upscale", "text_dark_bg", "gold_number"})
VALID_NUMBER_MODES = frozenset({"strict", "gold"})


def _parse_gold_int(text: str, minimum: int, maximum: int) -> int | None:
    """Extract a single comma/period-grouped integer when surrounded by coin-icon noise."""
    cleaned = unicodedata.normalize("NFKC", text)
    # Remove spaces between digits and separators introduced by CJK OCR models.
    cleaned = re.sub(r"(?<=[0-9,.])\s+(?=[0-9,.])", "", cleaned)
    matches = re.findall(r"[0-9]{1,3}(?:[,.][0-9]{3})+|[0-9]+", cleaned)
    if len(matches) != 1:
        return None
    raw_digits = matches[0].replace(",", "").replace(".", "")
    if len(raw_digits) > len(str(maximum)):
        return None
    value = int(raw_digits)
    return value if minimum <= value <= maximum else None


@dataclass(frozen=True)
class Region:
    field: str
    box: BBox
    aliases: dict[str, object]
    minimum: int | None
    maximum: int | None
    icons: tuple[tuple[object, QImage], ...] = ()
    preprocess: str | None = None
    number_mode: str = "strict"
    strip_cjk_spaces: bool = False
    language: str | None = None
    catalog_image: bool = False

    def parse(self, text: str):
        normalized = _normalize(text)
        if self.aliases:
            if normalized in self.aliases:
                return self.aliases[normalized]
            if self.strip_cjk_spaces or any(_is_cjk(ch) for ch in normalized):
                cjk_key = _normalize_cjk(text)
                if cjk_key in self.aliases:
                    return self.aliases[cjk_key]
            return None
        if self.field.split(".")[-1] in NON_NEGATIVE_INT_FIELDS | {"price", "socket_capacity"}:
            if self.number_mode == "gold":
                return _parse_gold_int(text, self.minimum, self.maximum)
            if not re.fullmatch(r"[0-9]+", normalized) or len(normalized) > len(str(self.maximum)):
                return None
            value = int(normalized)
            if self.minimum <= value <= self.maximum:
                return value
        return None

    def icon_matches(self, image):
        if min(image.width(), image.height()) < 2:
            return
        pixels = _rgb_rows(image)
        for value, reference in self.icons:
            if image.width()*reference.height() != image.height()*reference.width():
                continue
            scaled = reference.scaled(image.width(), image.height(), Qt.AspectRatioMode.IgnoreAspectRatio,
                                      Qt.TransformationMode.FastTransformation)
            expected = _rgb_rows(scaled)
            if _varied_pixels(expected) and pixels == expected:
                yield value

    def catalog_image_match(self, image):
        if image.width() < ICON_WIDTH or image.height() < ICON_HEIGHT:
            return None
        small = image.scaled(ICON_WIDTH, ICON_HEIGHT, Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        if not _varied_pixels(_rgb_rows(small)):
            return None
        pixels = [channel for y in range(ICON_HEIGHT) for x in range(ICON_WIDTH)
                  for channel in small.pixelColor(x, y).getRgb()[:3]]
        scores = {}
        for name, signature in equipment_signatures():
            distance = sum(abs(a - b) for a, b in zip(pixels, signature)) / len(pixels)
            scores[name] = min(distance, scores.get(name, float("inf")))
        ranked = sorted((distance, name) for name, distance in scores.items())
        if len(ranked) < 2:
            return None
        distance, name = ranked[0]
        # Calibrated for the 1440p shop header crops. Similar art must abstain.
        if distance > 17 or ranked[1][0] - distance < 7:
            return None
        return name


@dataclass(frozen=True)
class Slot:
    slot_id: str
    anchor: AnchorTemplate
    crop: BBox
    box: BBox
    fields: tuple[Region, ...]


@dataclass(frozen=True)
class Layout:
    scene: str
    layout_id: str
    anchors: tuple[AnchorTemplate, ...]
    fields: tuple[Region, ...]
    slots: tuple[Slot, ...]


@dataclass(frozen=True)
class RecognitionProfile:
    reference_width: int
    reference_height: int
    language: str
    layouts: tuple[Layout, ...]
    anchor_max_mad: float = 0.0


def _inside(box, area):
    return (box.x >= area.x and box.y >= area.y and box.x + box.width <= area.x + area.width
            and box.y + box.height <= area.y + area.height)


def load_profile(path: str | Path) -> RecognitionProfile:
    path = Path(path)
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    image = QImage(str(path.parent / raw["reference"]))
    if image.isNull():
        raise ValueError("参考图无法读取")
    language = raw["language"]
    if not isinstance(language, str) or not re.fullmatch(r"[A-Za-z0-9-]+", language):
        raise ValueError("无效 OCR 语言")
    def field(row, prefix="", *, area):
        name = prefix + row["field"]
        box = BBox.from_dict(row["box"])
        if not _inside(box, area):
            raise ValueError(f"字段 ROI 超出区域：{name}")
        aliases = {}
        strip_cjk = bool(row.get("strip_cjk_spaces", False))
        for key, value in row.get("aliases", {}).items():
            normalized = _normalize_cjk(key) if (strip_cjk or any(_is_cjk(ch) for ch in key)) else _normalize(key)
            if not normalized or normalized in aliases:
                raise ValueError(f"重复或空 OCR 别名：{name}")
            if isinstance(value, list):
                value = tuple(value)
            aliases[normalized] = value
        kind = row.get("catalog_aliases")
        catalog_image = row.get("catalog_image", False)
        if type(catalog_image) is not bool or (catalog_image and not (
                name.startswith("shop_group.") and name.endswith(".entity_id"))):
            raise ValueError(f"图鉴图像只用于已标定的商店组标题：{name}")
        if kind is not None:
            expected_kind = (
                "heroes" if name in {"hero_locked", "hero_hover"} else
                "souvenirs" if name in {"reward_1", "reward_2", "reward_3"} else
                "equipment" if name.endswith(".entity_id") else None
            )
            if kind != expected_kind:
                raise ValueError(f"图鉴名称类型与 OCR 字段不匹配：{name}")
            candidates = {}
            ambiguous = set()
            for key, value in text_aliases(kind):
                normalized = _normalize_cjk(key) if (strip_cjk or any(_is_cjk(ch) for ch in key)) else _normalize(key)
                if normalized in candidates and candidates[normalized] != value:
                    ambiguous.add(normalized)
                candidates[normalized] = value
            aliases = {**{key: value for key, value in candidates.items() if key and key not in ambiguous}, **aliases}
        minimum, maximum = row.get("minimum"), row.get("maximum")
        preprocess = row.get("preprocess")
        if preprocess is not None and preprocess not in VALID_PREPROCESS_MODES:
            raise ValueError(f"无效预处理模式：{name}")
        number_mode = row.get("number_mode", "strict")
        if number_mode not in VALID_NUMBER_MODES:
            raise ValueError(f"无效数值模式：{name}")
        region_language = row.get("language")
        if region_language is not None and (not isinstance(region_language, str) or not re.fullmatch(r"[A-Za-z0-9-]+", region_language)):
            raise ValueError(f"无效区域 OCR 语言：{name}")
        icons = []
        for spec in row.get("icons", []):
            template = QImage(str(path.parent / spec["image"]))
            if (template.isNull() or min(template.width(), template.height()) < 2 or
                    not _varied_pixels(_rgb_rows(template)) or template.width()*box.height != template.height()*box.width):
                raise ValueError(f"图标模板无效或宽高比不匹配：{name}")
            value = spec["value"]
            icons.append((tuple(value) if isinstance(value, list) else value, template.copy()))
        if ((icons or catalog_image) and aliases) or (icons and catalog_image):
            raise ValueError(f"图标区域与 OCR 文字区域需分别配置：{name}")
        if not aliases and not icons and not catalog_image and (name.rsplit(".", 1)[-1] not in NON_NEGATIVE_INT_FIELDS | {"price", "socket_capacity"}
                            or type(minimum) is not int or type(maximum) is not int or not 0 <= minimum <= maximum):
            raise ValueError(f"字段需要确切别名或显式数值范围：{name}")
        return Region(name, box, aliases, minimum, maximum, tuple(icons), preprocess, number_mode, strip_cjk,
                      region_language, catalog_image)
    layouts = []
    keys = set()
    for row in raw["layouts"]:
        scene, layout_id = row["scene"], row["layout_id"]
        if (scene, layout_id) in keys:
            raise ValueError("重复布局")
        keys.add((scene, layout_id))
        layout_ref = image
        if "reference" in row:
            layout_ref = QImage(str(path.parent / row["reference"]))
            if layout_ref.isNull():
                raise ValueError(f"布局参考图无效：{layout_id}")
        layout_bounds = BBox(0, 0, layout_ref.width(), layout_ref.height())
        def anchor(spec):
            return AnchorTemplate.from_crop(
                scene=scene, layout_id=layout_id, anchor_id=spec["anchor_id"],
                reference=layout_ref, crop=BBox.from_dict(spec["crop"]),
                search_region=BBox.from_dict(spec["search_region"]))
        anchors = tuple(anchor(spec) for spec in row["anchors"])
        if len({a.anchor_id for a in anchors}) < 2 or len({a.anchor_id for a in anchors}) != len(anchors):
            raise ValueError("每个布局需要两个及以上独立场景锚点")
        fields = tuple(field(spec, area=layout_bounds) for spec in row.get("fields", []))
        slots = []
        slot_ids = set()
        for spec in row.get("slots", []):
            slot_id = spec["slot_id"]
            if not re.fullmatch(r"(?:offer|shop_group|inventory\.(?:main|backpack))\.[A-Za-z0-9_-]+", slot_id) or slot_id in slot_ids:
                raise ValueError(f"无效或重复货位：{slot_id}")
            slot_ids.add(slot_id)
            box = BBox.from_dict(spec["box"])
            crop = BBox.from_dict(spec["anchor"]["crop"])
            if not _inside(box, layout_bounds) or not _inside(crop, box):
                raise ValueError(f"货位锚点不在货位框内：{slot_id}")
            slots.append(Slot(slot_id, anchor(spec["anchor"]), crop, box,
                              tuple(field(f, slot_id + ".", area=box) for f in spec["fields"])))
        if not fields and not slots and scene not in {"combat", "summary"}:
            raise ValueError(f"没有配置任何字段：{layout_id}")
        layouts.append(Layout(scene, layout_id, anchors, fields, tuple(slots)))
    if not layouts:
        raise ValueError("没有布局")
    anchor_max_mad = float(raw.get("anchor_max_mad", 0.0))
    if anchor_max_mad < 0.0:
        raise ValueError("无效锚点容差")
    return RecognitionProfile(image.width(), image.height(), language, tuple(layouts), anchor_max_mad)


def _scaled(box, scale, dx=0, dy=0):
    x = round(box.x * scale) + dx
    y = round(box.y * scale) + dy
    return BBox(x, y, round((box.x + box.width)*scale) + dx - x,
                round((box.y + box.height)*scale) + dy - y)


class OCRPipeline:
    """Synchronous detector; callers should run it off the GUI thread.

    No backend confidence is invented: score 1 means exact alias/range match.
    RecognitionGate still requires distinct adjacent frames and stable geometry.
    """

    def __init__(self, profile: RecognitionProfile, backend=None):
        self.profile = profile
        self.backend = backend or WindowsOCR()
        self.gate = RecognitionGate()
        self.last_errors: tuple[str, ...] = ()

    def reset(self):
        self.gate.reset()
        self.last_errors = ()

    def probe_hero(self, image: QImage) -> str | None:
        """Lightweight single-ROI OCR probe for ``hero_locked`` when full anchors don't match."""
        if image.isNull():
            return None
        target = None
        for layout in self.profile.layouts:
            if not layout.anchors:
                continue
            for field in layout.fields:
                if field.field == "hero_locked":
                    target = (layout, field)
                    break
            if target is not None:
                break
        if target is None:
            return None
        layout, field = target
        ref_w = layout.anchors[0].reference_width
        ref_h = layout.anchors[0].reference_height
        if ref_w <= 0 or ref_h <= 0:
            return None
        sx = image.width() / ref_w
        sy = image.height() / ref_h
        box = field.box
        scaled = BBox(
            round(box.x * sx),
            round(box.y * sy),
            max(1, round(box.width * sx)),
            max(1, round(box.height * sy)),
        )
        if not _inside(scaled, BBox(0, 0, image.width(), image.height())):
            return None
        crop = _preprocess_crop(
            image.copy(scaled.x, scaled.y, scaled.width, scaled.height),
            field.preprocess,
        )
        lang = field.language or self.profile.language
        try:
            texts = self.backend.recognize([crop], lang)
        except OCRUnavailable:
            return None
        if not texts:
            return None
        value = field.parse(texts[0])
        if isinstance(value, str) and value.strip():
            return value.strip()
        return None

    def submit(self, image: QImage, stream_id: str, frame_id: int, *, single_frame=False) -> RecognitionResult:
        if image.isNull():
            raise ValueError("识别画面无效")
        w, h = image.width(), image.height()
        bounds = BBox(0, 0, w, h)
        templates = tuple(a for layout in self.profile.layouts for a in layout.anchors)
        detection = detect_anchors(image, templates, max_mad=self.profile.anchor_max_mad)
        errors = [" / ".join(row) for row in detection.rejected]
        base = DetectedFrame(stream_id, frame_id, w, h, detection.anchors)
        key = self.gate._scene(base, bounds)
        layout = next((l for l in self.profile.layouts if (l.scene, l.layout_id) == key), None)
        if not layout or layout.scene in {"combat", "summary"}:
            self.last_errors = tuple(errors)
            return self.gate.submit(base, single_frame=single_frame)
        scale = w / layout.anchors[0].reference_width
        regions = [(field, _scaled(field.box, scale)) for field in layout.fields]
        slots = []
        for slot in layout.slots:
            matched = detect_anchors(image, (slot.anchor,), max_mad=self.profile.anchor_max_mad)
            if not matched.anchors:
                errors.append(slot.slot_id + ":anchor_missing_or_ambiguous")
                continue
            found = matched.anchors[0].bbox
            dx = found.x - round(slot.crop.x * scale)
            dy = found.y - round(slot.crop.y * scale)
            try:
                box = _scaled(slot.box, scale, dx, dy)
                if not _inside(box, bounds):
                    raise ValueError("outside")
                fields = [(field, _scaled(field.box, scale, dx, dy)) for field in slot.fields]
            except ValueError:
                errors.append(slot.slot_id + ":outside_frame")
                continue
            slots.append(SlotRegion(slot.slot_id, box))
            regions.extend(fields)
        regions = [(field, box) for field, box in regions if _inside(box, bounds)]
        candidates = []
        ocr_regions = []
        for field, box in regions:
            if not field.icons and not field.catalog_image:
                ocr_regions.append((field, box))
                continue
            crop = image.copy(box.x, box.y, box.width, box.height)
            if field.catalog_image:
                match = field.catalog_image_match(crop)
                if match is not None:
                    candidates.append(FieldCandidate(field.field, match, box, 1.0, "catalog_image"))
                continue
            matches = list(field.icon_matches(crop))
            if not matches:
                errors.append(field.field + ":icon_unmatched")
            for value in matches:
                candidates.append(FieldCandidate(field.field, value, box, 1.0, "icon_exact"))
        # Group crops by effective OCR language so mixed CJK/numeric profiles work in one call.
        texts: list[str] = [""] * len(ocr_regions)
        groups: dict[str, list[int]] = {}
        for idx, (field, _) in enumerate(ocr_regions):
            lang = field.language or self.profile.language
            groups.setdefault(lang, []).append(idx)
        try:
            for lang, indices in groups.items():
                crops = [
                    _preprocess_crop(
                        image.copy(ocr_regions[i][1].x, ocr_regions[i][1].y, ocr_regions[i][1].width, ocr_regions[i][1].height),
                        ocr_regions[i][0].preprocess,
                    )
                    for i in indices
                ]
                batch = self.backend.recognize(crops, lang)
                if len(batch) != len(indices):
                    raise OCRUnavailable("OCR 返回数量不一致")
                for i, value in zip(indices, batch):
                    texts[i] = value
        except OCRUnavailable as error:
            self.gate.reset()
            self.last_errors = (*errors, str(error))
            raise
        for (field, box), text in zip(ocr_regions, texts):
            value = field.parse(text)
            if value is None:
                errors.append(field.field + ":ocr_unmatched")
            else:
                candidates.append(FieldCandidate(field.field, value, box, 1.0, "ocr_exact"))
        self.last_errors = tuple(errors)
        return self.gate.submit(DetectedFrame(stream_id, frame_id, w, h, detection.anchors,
                                              tuple(slots), tuple(candidates)), single_frame=single_frame)


def main(argv=None):
    parser = argparse.ArgumentParser(description="通过已标注的配置文件运行离线区域 OCR")
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("frames", type=Path, nargs="+")
    args = parser.parse_args(argv)
    try:
        pipeline = OCRPipeline(load_profile(args.profile))
        for number, path in enumerate(args.frames):
            result = pipeline.submit(QImage(str(path)), "offline", number, single_frame=len(args.frames) == 1)
            print(json.dumps({"frame": str(path), "recognition": asdict(result), "errors": pipeline.last_errors}))
    except (OSError, ValueError, OCRUnavailable) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
