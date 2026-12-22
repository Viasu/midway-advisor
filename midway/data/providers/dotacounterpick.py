"""DotaCounterPick public HTML adapter."""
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

SOURCE = "dotacounterpick"
KEY = "dp"
PARSER_VERSION = "dp-v2"
SAMPLE_DEFINITION = "30+ minute runs via OpenDota (DotaCounterPick)"

_ITEM_RE = re.compile(r"^(.+?) +[\d.]+% have it · ([\d,]+) runs ([\d.]+)%", re.M)
_PAIR_RE = re.compile(r"^(.+?) +([\d.]+)%", re.M)
# Strips fallback initial-letter icon badges (e.g. "C Curse Whistle" -> "Curse Whistle")
# while preserving real phrases whose first letter differs from the next word ("X Marks the Spot").
_BADGE_PREFIX_RE = re.compile(r"^([A-Z]) (?=\1[a-z])")


def normalize_souvenir_name(name: str) -> str:
    """Normalize souvenir/item names by removing stray single-letter fallback icon prefixes."""
    cleaned = " ".join(name.split())
    return _BADGE_PREFIX_RE.sub("", cleaned)


def _parse_synergy_table(section_text: str, section_name: str) -> dict[str, float]:
    rows: dict[str, float] = {}
    for hero_name, win_rate in _PAIR_RE.findall(section_text):
        win = float(win_rate)
        if not (0.0 <= win <= 100.0):
            raise ValueError(f"DotaCounterPick {section_name} 胜率越界: {hero_name} ({win})")
        rows[hero_name.strip()] = win
    return rows


def parse_hero(text: str) -> dict:
    """Parse cleaned DotaCounterPick hero text into a validated record with provenance metadata."""
    date = extract_field(r"Numbers updated on ([^.]+)", text, field_name="dotacounterpick.date").strip()
    parse_provider_date(SOURCE, date)

    base = float(
        extract_field(r"wins ([\d.]+)% of runs that long", text, field_name="dotacounterpick.base")
    )
    sample = int(
        extract_field(r"From ([\d,]+) runs of 30\+", text, field_name="dotacounterpick.sample").replace(",", "")
    )
    if not (0.0 <= base <= 100.0) or sample <= 0:
        raise ValueError(f"DotaCounterPick 基础胜率或样本量异常: base={base}, sample={sample}")

    start = [
        normalize_souvenir_name(line)
        for line in nonempty_lines(extract_block(text, "To start with", "Later in the run"))[:3]
    ]
    later = [
        normalize_souvenir_name(line)
        for line in nonempty_lines(extract_block(text, "Later in the run", "All "))[:3]
    ]

    items: dict[str, list[int | float]] = {}
    for raw_name, runs_str, win_str in _ITEM_RE.findall(text):
        item_name = normalize_souvenir_name(raw_name).removesuffix(" Event").strip()
        runs = int(runs_str.replace(",", ""))
        win = float(win_str)
        if runs <= 0 or not (0.0 <= win <= 100.0):
            raise ValueError(f"DotaCounterPick 物品数据异常: {item_name} ({runs}, {win})")
        items[item_name] = [runs, win]

    good = _parse_synergy_table(
        extract_block(text, "Wins the most with", "Wins the least with"),
        "good",
    )
    bad = _parse_synergy_table(
        extract_block(text, "Wins the least with", "Best teams with"),
        "bad",
    )

    if len(items) < 3 or not start or not later or not good or not bad:
        raise ValueError(
            f"DotaCounterPick 页面结构异常: items={len(items)}, start={len(start)}, "
            f"later={len(later)}, good={len(good)}, bad={len(bad)}"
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
        "start": start,
        "later": later,
        "items": items,
        "good": good,
        "bad": bad,
        **meta.to_dict(),
    }
    return record


def parse_html(html: str) -> dict:
    """Clean raw DotaCounterPick HTML and parse into a hero record."""
    return parse_hero(clean(html))


def extract_meta(record: dict) -> ProviderMeta:
    """Reconstruct ProviderMeta from a parsed DotaCounterPick hero record."""
    return ProviderMeta(
        source=record.get("source", SOURCE),
        parser_version=record.get("parser_version", PARSER_VERSION),
        sample_definition=record.get("sample_definition", SAMPLE_DEFINITION),
        page_date=record.get("page_date", record["date"]),
        patch=record.get("patch"),
    )
