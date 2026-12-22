"""Public Miluan Tujian names and compact equipment image references."""

import json
from functools import lru_cache
from pathlib import Path

from .zh_cn_aliases import ITEM_ZH_TO_EN


_PATH = Path(__file__).with_suffix(".json")
ICON_WIDTH = 8
ICON_HEIGHT = 6


@lru_cache(maxsize=1)
def _read_catalog() -> dict:
    data = json.loads(_PATH.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1:
        raise ValueError("迷乱图鉴识别目录版本无效")
    return data


def _equipment_name(row: dict) -> str:
    if row["zh"] in ITEM_ZH_TO_EN:
        return ITEM_ZH_TO_EN[row["zh"]]
    name = row["en"]
    if not name.islower():
        return name
    particles = {"of", "and", "the"}
    return " ".join(w if i and w in particles else w[:1].upper() + w[1:]
                    for i, w in enumerate(name.split()))


def text_aliases(kind: str) -> tuple[tuple[str, str], ...]:
    """List candidates. The profile loader rejects normalization collisions."""
    if kind not in {"heroes", "equipment", "souvenirs"}:
        raise ValueError(f"未知迷乱图鉴名称类型：{kind}")
    pairs = []
    for row in _read_catalog()[kind]:
        if kind == "heroes":
            value = row["hero_key"]
        elif kind == "equipment":
            value = _equipment_name(row)
        else:
            value = row["zh"]
        pairs.append((row["zh"], value))
        if row.get("en"):
            pairs.append((row["en"], value))
    return tuple(pairs)


@lru_cache(maxsize=1)
def equipment_signatures() -> tuple[tuple[str, bytes], ...]:
    signatures = []
    for row in _read_catalog()["equipment"]:
        signature = bytes.fromhex(row["image_signature"])
        if len(signature) != ICON_WIDTH * ICON_HEIGHT * 3:
            raise ValueError(f"装备图像参考大小无效：{row['id']}")
        signatures.append((_equipment_name(row), signature))
    return tuple(signatures)
