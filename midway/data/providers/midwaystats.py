"""MidwayStats public HTML adapter."""
from __future__ import annotations

import re

from .base import (
    ProviderMeta,
    clean,
    extract_block,
    extract_field,
    extract_patch,
    nonempty_lines,
    parse_provider_date,
)

SOURCE = "midwaystats"
KEY = "ms"
PARSER_VERSION = "ms-v2"
SAMPLE_DEFINITION = "30+ minute sampled runs via OpenDota (MidwayStats)"

_ROW_RE = re.compile(r"^(.+?) +([\d.]+)% +([\d.]+)%", re.M)
_LITERAL_NEWLINE_RE = re.compile(r":?\\N\b")


def normalize_label(label: str) -> str:
    """Clean upstream literal '\\N' artifacts and collapse excess whitespace."""
    cleaned = _LITERAL_NEWLINE_RE.sub("", label)
    return " ".join(cleaned.split())


def _parse_stat_table(section_text: str, section_name: str) -> dict[str, list[float]]:
    rows: dict[str, list[float]] = {}
    for name, pick_rate, win_rate in _ROW_RE.findall(section_text):
        clean_name = normalize_label(name)
        pick = float(pick_rate)
        win = float(win_rate)
        if not (0.0 <= pick <= 100.0) or not (0.0 <= win <= 100.0):
            raise ValueError(f"MidwayStats {section_name} 百分比越界: {clean_name} ({pick}, {win})")
        if clean_name:
            rows[clean_name] = [pick, win]
    return rows


def parse_hero(text: str) -> dict:
    """Parse cleaned MidwayStats hero text into a validated record with provenance metadata."""
    date = extract_field(r"Updated (.+?)\. Items", text, field_name="midwaystats.date").strip()
    parse_provider_date(SOURCE, date)

    base = float(extract_field(r"30\+ minutes it wins ([\d.]+)%", text, field_name="midwaystats.base"))
    sample = int(
        extract_field(r"([\d,]+) sampled runs", text, field_name="midwaystats.sample").replace(",", "")
    )
    if not (0.0 <= base <= 100.0) or sample <= 0:
        raise ValueError(f"MidwayStats 基础胜率或样本量异常: base={base}, sample={sample}")

    items = _parse_stat_table(extract_block(text, "Final Items", "Augments"), "items")
    aug = _parse_stat_table(extract_block(text, "Augments", "Skill Order"), "aug")
    skills = [
        " ".join(line.split())
        for line in nonempty_lines(extract_block(text, "Skill Order", "Starting Souvenirs"))
    ]
    start = _parse_stat_table(extract_block(text, "Starting Souvenirs", "Updated"), "start")

    if len(items) < 5 or len(aug) < 3 or len(start) < 3 or len(skills) < 6:
        raise ValueError(
            f"MidwayStats 页面结构异常: items={len(items)}, aug={len(aug)}, "
            f"start={len(start)}, skills={len(skills)}"
        )

    meta = ProviderMeta(
        source=SOURCE,
        parser_version=PARSER_VERSION,
        sample_definition=SAMPLE_DEFINITION,
        page_date=date,
        patch=extract_patch(text),
    )
    record: dict = {
        "date": date,
        "base": base,
        "sample": sample,
        "items": items,
        "aug": aug,
        "start": start,
        "skills": skills,
        **meta.to_dict(),
    }
    return record


def parse_html(html: str) -> dict:
    """Clean raw MidwayStats HTML and parse into a hero record."""
    return parse_hero(clean(html))


def extract_meta(record: dict) -> ProviderMeta:
    """Reconstruct ProviderMeta from a parsed MidwayStats hero record."""
    return ProviderMeta(
        source=record.get("source", SOURCE),
        parser_version=record.get("parser_version", PARSER_VERSION),
        sample_definition=record.get("sample_definition", SAMPLE_DEFINITION),
        page_date=record.get("page_date", record["date"]),
        patch=record.get("patch"),
    )
