"""Real-time Windows OCR bounding-box detector for shop items and safe badge anchoring."""

from __future__ import annotations

import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path

_SCRIPT = Path(__file__).with_name("windows_ocr_boxes.ps1")
_CATALOG = Path(__file__).with_name("miluantujian.json")


def _clean_ocr_text(text: str) -> str:
    return re.sub(r"[\s·•:：,，.。!！?？()（）\-_]+", "", text).strip().lower()


@lru_cache(maxsize=1)
def _item_zh_catalog() -> list[tuple[str, str, str]]:
    """Return (clean_zh, zh_display, english_display) sorted longest-first."""
    data = json.loads(_CATALOG.read_text(encoding="utf-8"))
    rows = []
    seen = set()
    for row in data.get("equipment", ()):
        zh = (row.get("zh") or "").strip()
        en = (row.get("en") or "").strip()
        if not zh or len(zh) < 2:
            continue
        clean = _clean_ocr_text(zh)
        if not clean or clean in seen:
            continue
        seen.add(clean)
        disp_en = en if not en.islower() else " ".join(
            w if i and w in {"of", "and", "the"} else w[:1].upper() + w[1:]
            for i, w in enumerate(en.split())
        )
        rows.append((clean, zh, disp_en))
    rows.sort(key=lambda r: -len(r[0]))
    return rows


def run_ocr_boxes(image_path: str | Path, language: str = "zh-Hans-CN", timeout: int = 20) -> dict:
    """Invoke Windows OCR and return {width, height, lines: [{text, x, y, w, h}, ...]}."""
    cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(_SCRIPT),
        "-ImagePath",
        str(Path(image_path).resolve()),
        "-Language",
        language,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=timeout, check=True)
    raw = proc.stdout.strip()
    if not raw:
        return {"width": 0, "height": 0, "lines": []}
    return json.loads(raw)


def _match_item(text: str) -> tuple[str, str] | None:
    clean = _clean_ocr_text(text)
    if len(clean) < 2:
        return None
    for clean_zh, zh, en in _item_zh_catalog():
        if clean == clean_zh:
            return zh, en
    # Allow slight OCR trailing/leading noise for names >= 3 chars
    for clean_zh, zh, en in _item_zh_catalog():
        if len(clean_zh) >= 3 and clean_zh in clean and len(clean) <= len(clean_zh) + 3:
            return zh, en
    return None


def _looks_like_price(text: str) -> int | None:
    digits = re.sub(r"[^\d]", "", text)
    if not digits:
        return None
    val = int(digits)
    if 50 <= val <= 15000:
        return val
    return None


def detect_shop_items(ocr_result: dict) -> list[dict]:
    """Locate visible shop items from OCR lines and compute non-overlapping badge anchors.

    Returns a list of dicts:
        {zh, en, name_box: {x, y, w, h}, price_box: {...}|None,
         badge_x, badge_y, in_column: bool}
    """
    img_w = int(ocr_result.get("width") or 0)
    img_h = int(ocr_result.get("height") or 0)
    lines = ocr_result.get("lines") or []

    # Shop area vertical band: exclude top HUD (hero bar / stage banner) and bottom hero panel
    y_min = int(img_h * 0.14) if img_h else 0
    y_max = int(img_h * 0.78) if img_h else 10**6

    matches = []
    seen_keys = set()
    for ln in lines:
        x, y, w, h = int(ln["x"]), int(ln["y"]), int(ln["w"]), int(ln["h"])
        if y < y_min or y > y_max:
            continue
        matched = _match_item(ln["text"])
        if not matched:
            continue
        zh, en = matched
        # Deduplicate same item at nearly the same position
        bucket = (zh, x // 80, y // 40)
        if bucket in seen_keys:
            continue
        seen_keys.add(bucket)

        # Find nearest price line directly below this item name (same column, within 70px vertically)
        price_box = None
        for other in lines:
            ox, oy, ow, oh = int(other["x"]), int(other["y"]), int(other["w"]), int(other["h"])
            if oy <= y or oy - (y + h) > max(48, int(img_h * 0.04)):
                continue
            if abs(ox - x) > max(90, int(img_w * 0.045)):
                continue
            if _looks_like_price(other["text"]) is not None:
                price_box = {"x": ox, "y": oy, "w": ow, "h": oh, "text": other["text"]}
                break

        # Skip column header titles (top row around y ~ 0.15..0.21 of height with no immediate price below)
        if img_h and y < img_h * 0.22 and price_box is None:
            continue

        # Compute non-overlapping badge anchor strictly to the RIGHT of both name and price text,
        # sitting neatly inside the card's empty right gutter.
        text_right = max(x + w, (price_box["x"] + price_box["w"]) if price_box else 0)
        # Keep a clean 14px breathing gap from text so we never touch name or gold price digits.
        badge_x = text_right + 14
        badge_y = y - 2

        matches.append({
            "zh": zh,
            "en": en,
            "name_box": {"x": x, "y": y, "w": w, "h": h},
            "price_box": price_box,
            "badge_x": badge_x,
            "badge_y": badge_y,
        })

    matches.sort(key=lambda m: (m["name_box"]["x"] // 300, m["name_box"]["y"]))
    return matches


def assign_badge_anchors(detected: list[dict], img_w: int, img_h: int) -> list[dict]:
    """Compute right-aligned non-overlapping badge anchors inside each shop column gutter."""
    if not detected or img_w <= 0:
        return []
    col_step = img_w * 0.157
    first_col_right = img_w * 0.251
    anchored = []
    for item in detected:
        nb = item["name_box"]
        col_idx = max(0, min(4, int((nb["x"] - img_w * 0.08) // col_step)))
        right_x = int(first_col_right + col_idx * col_step) - 10
        row = dict(item)
        row["col_idx"] = col_idx
        row["right_x"] = right_x
        row["badge_y"] = max(0, int(nb["y"]) - 5)
        anchored.append(row)
    return anchored
